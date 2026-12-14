"""Integration tests for Telegram bot handlers, HTML UX, inline keyboards, and callbacks."""

import asyncio
from types import SimpleNamespace

import httpx
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import CommandHandler

from shillscore.bot import (
    SERVICE_KEY,
    ShillScoreService,
    build_application,
    check_command,
    handle_text_message,
    leaderboard_command,
    start_or_help_command,
    stats_command,
    view_callback_handler,
)
from shillscore.coingecko import CoinGeckoClient
from shillscore.config import Config
from shillscore.db import Database
from shillscore.formatting import ATTRIBUTION_LINE

BONK_ADDR = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
USDC_ADDR = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


class FakeMessage:
    def __init__(self, text: str, message_id: int = 1):
        self.text = text
        self.caption = None
        self.message_id = message_id
        self.sender_chat = None
        self.replies: list[str] = []
        self.reply_calls: list[dict] = []
        self.photo_calls: list[dict] = []

    async def reply_text(
        self,
        text: str,
        parse_mode: str | None = None,
        disable_web_page_preview: bool = False,
        reply_markup=None,
    ):
        self.replies.append(text)
        self.reply_calls.append(
            {
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": disable_web_page_preview,
                "reply_markup": reply_markup,
            }
        )

    async def reply_photo(
        self,
        photo: bytes,
        caption: str | None = None,
        parse_mode: str | None = None,
        reply_markup=None,
    ):
        self.photo_calls.append(
            {
                "photo": photo,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )


class FakeChat:
    def __init__(self, chat_id: int, chat_type: str = "supergroup"):
        self.id = chat_id
        self.type = chat_type
        self.actions: list[str] = []

    async def send_action(self, action: str):
        self.actions.append(action)


class FakeCallbackQuery:
    def __init__(self, data: str, *, raise_not_modified: bool = False):
        self.data = data
        self.raise_not_modified = raise_not_modified
        self.answered_with: list[str | None] = []
        self.edited_calls: list[dict] = []

    async def answer(self, text: str | None = None):
        self.answered_with.append(text)

    async def edit_message_text(
        self,
        text: str,
        parse_mode: str | None = None,
        disable_web_page_preview: bool = False,
        reply_markup=None,
    ):
        if self.raise_not_modified:
            raise BadRequest("Message is not modified")
        self.edited_calls.append(
            {
                "text": text,
                "parse_mode": parse_mode,
                "disable_web_page_preview": disable_web_page_preview,
                "reply_markup": reply_markup,
            }
        )


def _make_update(*, chat_id: int, user_id: int, username: str, full_name: str, text: str):
    msg = FakeMessage(text=text)
    user = SimpleNamespace(id=user_id, username=username, full_name=full_name, is_bot=False)
    chat = FakeChat(chat_id=chat_id, chat_type="supergroup")
    return SimpleNamespace(
        effective_message=msg,
        effective_user=user,
        effective_chat=chat,
        callback_query=None,
    )


def _make_context(service: ShillScoreService, args: list[str] | None = None):
    app = SimpleNamespace(bot_data={SERVICE_KEY: service})
    return SimpleNamespace(application=app, args=args or [])


def _mock_coingecko(
    *,
    mint_authority="no",
    freeze_authority="no",
    name="Bonk",
    pool_address: str | None = None,
    ohlcv_list: list | None = None,
):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/ohlcv/" in path:
            if ohlcv_list is None:
                return httpx.Response(404)
            return httpx.Response(200, json={"data": {"attributes": {"ohlcv_list": ohlcv_list}}})
        if path.endswith("/info"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": name,
                            "symbol": "BONK",
                            "holders": {
                                "count": 5000,
                                "distribution_percentage": {"top_10": "20.0"},
                            },
                            "mint_authority": mint_authority,
                            "freeze_authority": freeze_authority,
                        }
                    }
                },
            )
        if path.endswith("/top_holders"):
            return httpx.Response(200, json={"data": {"attributes": {"holders": []}}})
        if path.endswith("/pools"):
            pool_attrs = {
                "name": "BONK / SOL",
                "reserve_in_usd": "120000",
                "pool_created_at": "2025-01-01T00:00:00Z",
                "volume_usd": {"h24": "90000"},
            }
            if pool_address is not None:
                pool_attrs["address"] = pool_address
            return httpx.Response(200, json={"data": [{"attributes": pool_attrs}]})
        return httpx.Response(
            200,
            json={
                "data": {
                    "attributes": {
                        "name": name,
                        "symbol": "BONK",
                        "price_usd": "0.00002",
                        "total_reserve_in_usd": "120000",
                        "volume_usd": {"h24": "90000"},
                    }
                }
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return http_client, CoinGeckoClient("test-key", client=http_client)


def test_group_message_detection_and_commands(tmp_path):
    db = Database(str(tmp_path / "bot.db"))

    async def run():
        http_client, cg = _mock_coingecko()
        try:
            service = ShillScoreService(db, cg)

            # 1. /help uses HTML, attaches quick-nav buttons, and includes CoinGecko attribution
            help_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/help"
            )
            await start_or_help_command(help_upd, _make_context(service))
            assert len(help_upd.effective_message.replies) == 1
            help_call = help_upd.effective_message.reply_calls[0]
            assert help_call["parse_mode"] == ParseMode.HTML
            assert help_call["reply_markup"] is not None
            assert len(help_call["reply_markup"].inline_keyboard[0]) == 2
            assert "Verdict Rules" in help_call["text"]
            assert "BotFather" not in help_call["text"]
            assert ATTRIBUTION_LINE in help_call["text"]

            # 2. Normal group chat without Solana address does not reply
            chat_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="gm everyone!"
            )
            await handle_text_message(chat_upd, _make_context(service))
            assert chat_upd.effective_message.replies == []

            # 3. Group message containing a Solana token address replies with HTML + explorer buttons
            shill_upd = _make_update(
                chat_id=-100,
                user_id=1,
                username="alice",
                full_name="Alice",
                text=f"Look at https://dexscreener.com/solana/{BONK_ADDR}",
            )
            await handle_text_message(shill_upd, _make_context(service))
            assert len(shill_upd.effective_message.replies) == 1
            assert len(shill_upd.effective_chat.actions) == 1
            call = shill_upd.effective_message.reply_calls[0]
            reply = call["text"]
            assert call["parse_mode"] == ParseMode.HTML
            assert call["disable_web_page_preview"] is True
            assert call["reply_markup"] is not None
            assert len(call["reply_markup"].inline_keyboard[0]) == 3
            assert "Verdict: PASS" in reply
            assert "Primary Pool: <b>BONK / SOL</b>" in reply
            assert "<b>Token Liquidity (Total Reserve):</b>" in reply
            assert "First group call" in reply
            assert "Alice" in reply
            assert ATTRIBUTION_LINE in reply

            # 4. Second share by Bob in same group is NOT counted as first call
            dup_upd = _make_update(
                chat_id=-100,
                user_id=2,
                username="bob",
                full_name="Bob",
                text=f"/check {BONK_ADDR}",
            )
            await check_command(dup_upd, _make_context(service, args=[BONK_ADDR]))
            dup_reply = dup_upd.effective_message.replies[0]
            assert "Already called in this group by <b>Alice</b>" in dup_reply
            assert ATTRIBUTION_LINE in dup_reply

            # 5. /stats and /leaderboard are per group and attach interactive keyboards
            stats_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/stats"
            )
            await stats_command(stats_upd, _make_context(service))
            stats_call = stats_upd.effective_message.reply_calls[0]
            stats_reply = stats_call["text"]
            assert "Checks: <b>2</b>" in stats_reply
            assert "Unique calls: <b>1 call</b>" in stats_reply
            assert stats_call["reply_markup"] is not None
            assert ATTRIBUTION_LINE in stats_reply

            lb_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/leaderboard"
            )
            await leaderboard_command(lb_upd, _make_context(service))
            lb_call = lb_upd.effective_message.reply_calls[0]
            lb_reply = lb_call["text"]
            assert "ShillScore Leaderboard" in lb_reply
            assert "Alice" in lb_reply
            assert lb_call["reply_markup"] is not None
            assert ATTRIBUTION_LINE in lb_reply

            # Callback query switches from stats to leaderboard and handles no-op refresh
            cb_query = FakeCallbackQuery("view:leaderboard")
            cb_upd = SimpleNamespace(
                callback_query=cb_query,
                effective_chat=FakeChat(chat_id=-100),
            )
            await view_callback_handler(cb_upd, _make_context(service))
            assert len(cb_query.edited_calls) == 1
            assert "ShillScore Leaderboard" in cb_query.edited_calls[0]["text"]
            assert cb_query.answered_with == ["Updated"]

            cb_noop = FakeCallbackQuery("view:stats", raise_not_modified=True)
            cb_noop_upd = SimpleNamespace(
                callback_query=cb_noop,
                effective_chat=FakeChat(chat_id=-100),
            )
            await view_callback_handler(cb_noop_upd, _make_context(service))
            assert cb_noop.answered_with == ["Already up to date"]

            # Group -200 should still have 0 calls
            other_lb_upd = _make_update(
                chat_id=-200, user_id=9, username="zoe", full_name="Zoe", text="/leaderboard"
            )
            await leaderboard_command(other_lb_upd, _make_context(service))
            assert "No first-share token calls recorded in this group yet." in other_lb_upd.effective_message.replies[0]

            # 6. Multi-address message in group -200 checks both addresses
            multi_upd = _make_update(
                chat_id=-200,
                user_id=9,
                username="zoe",
                full_name="Zoe",
                text=f"Compare {BONK_ADDR} vs {USDC_ADDR}",
            )
            await handle_text_message(multi_upd, _make_context(service))
            assert len(multi_upd.effective_message.replies) == 2
            assert all(ATTRIBUTION_LINE in r for r in multi_upd.effective_message.replies)
        finally:
            await http_client.aclose()

    asyncio.run(run())
    db.close()


def test_active_authority_caps_bot_reply_at_caution_and_escapes_html(tmp_path):
    db = Database(str(tmp_path / "auth_bot.db"))

    async def run():
        http_client, cg = _mock_coingecko(
            mint_authority="no",
            freeze_authority="yes",
            name="Bonk <Pro & Safe>",
        )
        try:
            service = ShillScoreService(db, cg)
            upd = _make_update(
                chat_id=-300,
                user_id=7,
                username="eve",
                full_name="Eve <Admin>",
                text=f"/check {BONK_ADDR}",
            )
            await check_command(upd, _make_context(service, args=[BONK_ADDR]))
            reply = upd.effective_message.replies[0]
            assert "Verdict: CAUTION" in reply
            assert "Freeze Authority" in reply
            assert "Bonk &lt;Pro &amp; Safe&gt;" in reply
            assert "Eve &lt;Admin&gt;" in reply
            assert ATTRIBUTION_LINE in reply
        finally:
            await http_client.aclose()

    asyncio.run(run())
    db.close()


def test_short_and_long_commands_registered_and_work(tmp_path):
    db = Database(str(tmp_path / "short_cmds.db"))

    async def run():
        http_client, cg = _mock_coingecko()
        try:
            app = build_application(
                Config(telegram_bot_token="123456:TESTTOKEN", coingecko_api_key="test-key"),
                db=db,
                coingecko=cg,
            )
            cmd_handlers = [h for h in app.handlers[0] if isinstance(h, CommandHandler)]
            registered = {cmd: h.callback for h in cmd_handlers for cmd in h.commands}

            assert registered["start"] is start_or_help_command
            assert registered["help"] is start_or_help_command
            assert registered["h"] is start_or_help_command
            assert registered["check"] is check_command
            assert registered["c"] is check_command
            assert registered["stats"] is stats_command
            assert registered["s"] is stats_command
            assert registered["leaderboard"] is leaderboard_command
            assert registered["lb"] is leaderboard_command

            service = app.bot_data[SERVICE_KEY]

            h_upd = _make_update(chat_id=-400, user_id=1, username="alice", full_name="Alice", text="/h")
            await registered["h"](h_upd, _make_context(service))
            assert "Verdict Rules" in h_upd.effective_message.replies[0]
            assert "/c" in h_upd.effective_message.replies[0]

            c_upd = _make_update(
                chat_id=-400, user_id=1, username="alice", full_name="Alice", text=f"/c {BONK_ADDR}"
            )
            await registered["c"](c_upd, _make_context(service, args=[BONK_ADDR]))
            assert "Verdict: PASS" in c_upd.effective_message.replies[0]

            s_upd = _make_update(chat_id=-400, user_id=1, username="alice", full_name="Alice", text="/s")
            await registered["s"](s_upd, _make_context(service))
            assert "Checks: <b>1</b>" in s_upd.effective_message.replies[0]

            lb_upd = _make_update(chat_id=-400, user_id=1, username="alice", full_name="Alice", text="/lb")
            await registered["lb"](lb_upd, _make_context(service))
            assert "ShillScore Leaderboard" in lb_upd.effective_message.replies[0]
        finally:
            await http_client.aclose()

    asyncio.run(run())
    db.close()


def test_verdict_sends_photo_chart_with_caption_and_falls_back_when_missing(tmp_path):
    db = Database(str(tmp_path / "chart_bot.db"))
    candles = [
        [1765411200, "0.000020", "0.000024", "0.000019", "0.000023", "15000"],
        [1765412100, "0.000023", "0.000026", "0.000022", "0.000025", "22000"],
        [1765413000, "0.000025", "0.000027", "0.000024", "0.000026", "18000"],
    ]

    async def run():
        # 1. With primary pool OHLCV data -> sends photo + HTML caption
        http_client, cg = _mock_coingecko(pool_address="PoolBonkSol", ohlcv_list=candles)
        try:
            service = ShillScoreService(db, cg)
            upd = _make_update(
                chat_id=-500, user_id=1, username="alice", full_name="Alice", text=f"/c {BONK_ADDR}"
            )
            await check_command(upd, _make_context(service, args=[BONK_ADDR]))
            msg = upd.effective_message
            assert msg.replies == []
            assert len(msg.photo_calls) == 1
            photo_call = msg.photo_calls[0]
            assert photo_call["photo"].startswith(b"\x89PNG\r\n\x1a\n")
            assert photo_call["parse_mode"] == ParseMode.HTML
            assert photo_call["reply_markup"] is not None
            assert len(photo_call["reply_markup"].inline_keyboard[0]) == 3
            assert len(photo_call["caption"]) <= 1024
            assert "Verdict: PASS" in photo_call["caption"]
            assert ATTRIBUTION_LINE in photo_call["caption"]
        finally:
            await http_client.aclose()

        # 2. Missing OHLCV data -> falls back to text-only reply without image
        http_client2, cg2 = _mock_coingecko(pool_address="PoolBonkSol", ohlcv_list=None)
        try:
            service2 = ShillScoreService(db, cg2)
            upd2 = _make_update(
                chat_id=-501, user_id=2, username="bob", full_name="Bob", text=f"/c {BONK_ADDR}"
            )
            await check_command(upd2, _make_context(service2, args=[BONK_ADDR]))
            msg2 = upd2.effective_message
            assert msg2.photo_calls == []
            assert len(msg2.replies) == 1
            assert "Verdict: PASS" in msg2.replies[0]
            assert ATTRIBUTION_LINE in msg2.replies[0]
        finally:
            await http_client2.aclose()

    asyncio.run(run())
    db.close()

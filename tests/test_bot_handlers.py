"""Integration tests for Telegram bot handlers, group detection, /stats, and /leaderboard."""

import asyncio
from types import SimpleNamespace

import httpx

from shillscore.bot import (
    SERVICE_KEY,
    ShillScoreService,
    check_command,
    handle_text_message,
    leaderboard_command,
    start_or_help_command,
    stats_command,
)
from shillscore.coingecko import CoinGeckoClient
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

    async def reply_text(self, text: str, disable_web_page_preview: bool = False):  # noqa: ARG002
        self.replies.append(text)


def _make_update(*, chat_id: int, user_id: int, username: str, full_name: str, text: str):
    msg = FakeMessage(text=text)
    user = SimpleNamespace(id=user_id, username=username, full_name=full_name, is_bot=False)
    chat = SimpleNamespace(id=chat_id, type="supergroup")
    return SimpleNamespace(
        effective_message=msg,
        effective_user=user,
        effective_chat=chat,
    )


def _make_context(service: ShillScoreService, args: list[str] | None = None):
    app = SimpleNamespace(bot_data={SERVICE_KEY: service})
    return SimpleNamespace(application=app, args=args or [])


def _mock_coingecko():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/info"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "name": "Bonk",
                            "symbol": "BONK",
                            "holders": {
                                "count": 5000,
                                "distribution_percentage": {"top_10": "20.0"},
                            },
                        }
                    }
                },
            )
        if path.endswith("/top_holders"):
            return httpx.Response(200, json={"data": {"attributes": {"holders": []}}})
        if path.endswith("/pools"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "name": "BONK / SOL",
                                "reserve_in_usd": "120000",
                                "pool_created_at": "2025-01-01T00:00:00Z",
                                "volume_usd": {"h24": "90000"},
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "attributes": {
                        "name": "Bonk",
                        "symbol": "BONK",
                        "price_usd": "0.00002",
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

            # 1. /help includes CoinGecko attribution
            help_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/help"
            )
            await start_or_help_command(help_upd, _make_context(service))
            assert len(help_upd.effective_message.replies) == 1
            assert ATTRIBUTION_LINE in help_upd.effective_message.replies[0]

            # 2. Normal group chat without Solana address does not reply
            chat_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="gm everyone!"
            )
            await handle_text_message(chat_upd, _make_context(service))
            assert chat_upd.effective_message.replies == []

            # 3. Group message containing a Solana token address replies with verdict
            shill_upd = _make_update(
                chat_id=-100,
                user_id=1,
                username="alice",
                full_name="Alice",
                text=f"Look at https://dexscreener.com/solana/{BONK_ADDR}",
            )
            await handle_text_message(shill_upd, _make_context(service))
            assert len(shill_upd.effective_message.replies) == 1
            reply = shill_upd.effective_message.replies[0]
            assert "Verdict: PASS" in reply
            assert "Call recorded for Alice" in reply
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
            assert "Already called in this group by Alice" in dup_upd.effective_message.replies[0]
            assert ATTRIBUTION_LINE in dup_upd.effective_message.replies[0]

            # 5. /stats and /leaderboard are per group
            stats_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/stats"
            )
            await stats_command(stats_upd, _make_context(service))
            stats_reply = stats_upd.effective_message.replies[0]
            assert "Total checks: 2 | Unique token calls: 1" in stats_reply
            assert ATTRIBUTION_LINE in stats_reply

            lb_upd = _make_update(
                chat_id=-100, user_id=1, username="alice", full_name="Alice", text="/leaderboard"
            )
            await leaderboard_command(lb_upd, _make_context(service))
            lb_reply = lb_upd.effective_message.replies[0]
            assert "ShillScore Leaderboard" in lb_reply
            assert "Alice" in lb_reply
            assert ATTRIBUTION_LINE in lb_reply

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

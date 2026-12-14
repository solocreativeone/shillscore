"""Telegram bot handlers and lifecycle management for ShillScore."""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Any

from telegram import BotCommand, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, NetworkError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from shillscore.chart import render_price_chart
from shillscore.coingecko import CoinGeckoAPIError, CoinGeckoClient
from shillscore.config import Config
from shillscore.db import Database
from shillscore.dexscreener import DexScreenerClient, extract_dexscreener_pair_ids
from shillscore.formatting import (
    ATTRIBUTION_LINE,
    MAX_TELEGRAM_CAPTION_LEN,
    build_help_keyboard,
    build_leaderboard_keyboard,
    build_stats_keyboard,
    build_token_keyboard,
    format_help_message,
    format_leaderboard_reply,
    format_stats_reply,
    format_usage_check_message,
    format_verdict_reply,
)
from shillscore.rechecker import RecheckRunner
from shillscore.rules import evaluate_snapshot
from shillscore.solana import extract_solana_addresses

logger = logging.getLogger(__name__)

MAX_ADDRESSES_PER_MESSAGE = 3
DAILY_GROUP_CALL_LIMIT = 5
SERVICE_KEY = "shillscore_service"
RECHECKER_KEY = "recheck_runner"


def _extract_sharer_identity(update: Update) -> tuple[int, str | None, str]:
    """Return (user_id, username, display_name) for a message sender."""
    user = update.effective_user
    if user is not None:
        display_name = (user.full_name or "").strip()
        if not display_name and user.username:
            display_name = f"@{user.username}"
        if not display_name:
            display_name = f"User {user.id}"
        return int(user.id), user.username, display_name

    msg = update.effective_message
    if msg is not None and msg.sender_chat is not None:
        sc = msg.sender_chat
        name = (sc.title or sc.username or f"Chat {sc.id}").strip()
        return int(sc.id), sc.username, name

    chat = update.effective_chat
    chat_id = int(chat.id) if chat is not None else 0
    return chat_id, None, "Anonymous"


@dataclass(frozen=True)
class VerdictReplyPayload:
    """Formatted verdict text/caption and optional price chart PNG bytes."""

    text: str
    caption: str
    chart_png: bytes | None = None


class ShillScoreService:
    """Core token check, logging, stats, and leaderboard orchestration."""

    def __init__(
        self,
        db: Database,
        coingecko: CoinGeckoClient,
        dexscreener: DexScreenerClient | None = None,
    ) -> None:
        self.db = db
        self.coingecko = coingecko
        self.dexscreener = dexscreener

    async def resolve_addresses(self, text: str, *, include_programs: bool = False) -> list[str]:
        """Extract token addresses and resolve Dexscreener pair URLs when configured."""
        addresses = extract_solana_addresses(text, include_programs=include_programs)
        if not self.dexscreener or not addresses:
            return addresses

        for pair_id in extract_dexscreener_pair_ids(text)[:MAX_ADDRESSES_PER_MESSAGE]:
            if pair_id not in addresses:
                continue
            try:
                token_address = await self.dexscreener.resolve_solana_pair_token(pair_id)
            except Exception:
                logger.warning("Failed to resolve Dexscreener pair %s", pair_id, exc_info=True)
                token_address = None
            if token_address:
                addresses = [
                    token_address if address == pair_id else address
                    for address in addresses
                ]

        return list(dict.fromkeys(addresses))

    async def check_and_record_with_chart(
        self,
        *,
        chat_id: int,
        chat_type: str,
        message_id: int | None,
        sharer_user_id: int,
        sharer_username: str | None,
        sharer_display_name: str,
        token_address: str,
    ) -> VerdictReplyPayload:
        """Fetch CoinGecko data, evaluate rules, log to SQLite, and render chart if available."""
        snapshot = await self.coingecko.fetch_token_snapshot(token_address)
        verdict_result = evaluate_snapshot(snapshot)
        logged = self.db.log_token_check(
            chat_id=chat_id,
            chat_type=chat_type,
            message_id=message_id,
            sharer_user_id=sharer_user_id,
            sharer_username=sharer_username,
            sharer_display_name=sharer_display_name,
            token_address=token_address,
            token_symbol=snapshot.symbol,
            token_name=snapshot.name,
            gt_score=snapshot.gt_score,
            verdict=verdict_result.verdict,
            reasons=verdict_result.reasons,
            liquidity_usd=snapshot.liquidity_usd,
            volume_24h_usd=snapshot.volume_24h_usd,
            pool_age_hours=snapshot.pool_age_hours,
            top10_holders_pct=snapshot.top10_holders_pct,
            entry_price_usd=snapshot.price_usd,
            mint_authority=snapshot.mint_authority,
            freeze_authority=snapshot.freeze_authority,
        )
        text = format_verdict_reply(snapshot, verdict_result, logged, sharer_display_name)
        caption = format_verdict_reply(
            snapshot,
            verdict_result,
            logged,
            sharer_display_name,
            max_length=MAX_TELEGRAM_CAPTION_LEN,
        )

        chart_png: bytes | None = None
        if snapshot.found and snapshot.primary_pool_address:
            try:
                candles = await self.coingecko.fetch_pool_ohlcv(
                    snapshot.primary_pool_address,
                    token_address=token_address,
                )
                if len(candles) >= 2:
                    chart_png = render_price_chart(
                        candles,
                        verdict=verdict_result.verdict,
                        symbol=snapshot.symbol,
                        pool_name=snapshot.primary_pool_name,
                        token_address=token_address,
                        price_change_24h_pct=snapshot.price_change_24h_pct,
                    )
            except Exception:
                logger.warning("Failed to render price chart for %s", token_address, exc_info=True)
                chart_png = None

        return VerdictReplyPayload(text=text, caption=caption, chart_png=chart_png)

    async def check_and_record(
        self,
        *,
        chat_id: int,
        chat_type: str,
        message_id: int | None,
        sharer_user_id: int,
        sharer_username: str | None,
        sharer_display_name: str,
        token_address: str,
    ) -> str:
        """Fetch CoinGecko data, evaluate rules, log to SQLite, and format text reply."""
        payload = await self.check_and_record_with_chart(
            chat_id=chat_id,
            chat_type=chat_type,
            message_id=message_id,
            sharer_user_id=sharer_user_id,
            sharer_username=sharer_username,
            sharer_display_name=sharer_display_name,
            token_address=token_address,
        )
        return payload.text


def _get_service(context: ContextTypes.DEFAULT_TYPE) -> ShillScoreService:
    return context.application.bot_data[SERVICE_KEY]


async def _reply(
    message: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    await message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )


async def _application_error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Log uncaught update errors without dumping expected network timeouts."""
    error = context.error
    update_id = getattr(update, "update_id", None)
    if isinstance(error, NetworkError):
        logger.warning(
            "Telegram network request failed while processing update %s: %s",
            update_id if update_id is not None else "unknown",
            error.__class__.__name__,
        )
        return

    logger.error(
        "Unhandled error while processing update %s",
        update_id if update_id is not None else "unknown",
        exc_info=(type(error), error, error.__traceback__) if error is not None else None,
    )


async def _reply_photo(
    message: Message,
    photo: bytes,
    caption: str,
    *,
    fallback_text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    try:
        await message.reply_photo(
            photo=photo,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
        )
    except Exception:
        logger.warning("Failed to send verdict photo, falling back to text", exc_info=True)
        await _reply(message, fallback_text, reply_markup=reply_markup)


async def _send_typing(update: Update) -> None:
    chat = update.effective_chat
    if chat is not None and hasattr(chat, "send_action"):
        try:
            await chat.send_action(ChatAction.TYPING)
        except Exception:
            logger.debug("Failed to send typing indicator", exc_info=True)


async def start_or_help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,  # noqa: ARG001
) -> None:
    """Handle /start, /help, and /h."""
    msg = update.effective_message
    if msg is None:
        return
    await _reply(msg, format_help_message(), reply_markup=build_help_keyboard())


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /check and /c <solana_token_address>."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    raw_arg = " ".join(context.args).strip() if context.args else ""
    service = _get_service(context)
    found = await service.resolve_addresses(raw_arg, include_programs=True)
    address = found[0] if found else None

    if not address:
        await _reply(msg, format_usage_check_message())
        return

    await _process_addresses(update, context, [address])


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stats and /s for the current chat/group."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    service = _get_service(context)
    stats = service.db.get_group_stats(int(chat.id))
    await _reply(msg, format_stats_reply(stats), reply_markup=build_stats_keyboard())


async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /leaderboard and /lb (ShillScore) for the current chat/group."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    service = _get_service(context)
    lb = service.db.get_group_leaderboard(int(chat.id))
    await _reply(msg, format_leaderboard_reply(lb), reply_markup=build_leaderboard_keyboard())


async def view_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline Refresh / switch buttons on /stats and /leaderboard messages."""
    query = update.callback_query
    chat = update.effective_chat
    if query is None or chat is None:
        return

    data = query.data or ""
    service = _get_service(context)

    if data == "view:stats":
        text = format_stats_reply(service.db.get_group_stats(int(chat.id)))
        markup = build_stats_keyboard()
    elif data == "view:leaderboard":
        text = format_leaderboard_reply(service.db.get_group_leaderboard(int(chat.id)))
        markup = build_leaderboard_keyboard()
    else:
        await query.answer()
        return

    try:
        await query.edit_message_text(
            text=text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=markup,
        )
        await query.answer("Updated")
    except BadRequest as exc:
        if "message is not modified" in str(exc).lower():
            await query.answer("Already up to date")
        else:
            logger.warning("Failed to edit callback message: %s", exc)
            await query.answer("Could not update message")


async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Detect Solana token addresses posted in group or private messages."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    user = update.effective_user
    if user is not None and user.is_bot:
        return

    text = msg.text or msg.caption or ""
    addresses = await _get_service(context).resolve_addresses(text)
    if not addresses:
        return

    await _process_addresses(update, context, addresses)


async def _process_addresses(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    addresses: list[str],
) -> None:
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    service = _get_service(context)
    sharer_id, sharer_username, sharer_name = _extract_sharer_identity(update)
    capped = addresses[:MAX_ADDRESSES_PER_MESSAGE]

    daily_limit_skipped = 0
    if str(chat.type) in {"group", "supergroup"} and capped:
        accepted, _remaining = service.db.reserve_daily_call_slots(
            chat_id=int(chat.id),
            user_id=sharer_id,
            requested=len(capped),
            limit=DAILY_GROUP_CALL_LIMIT,
        )
        daily_limit_skipped = len(capped) - accepted
        capped = capped[:accepted]

    if capped:
        await _send_typing(update)

    for addr in capped:
        escaped_addr = html.escape(addr, quote=False)
        markup: InlineKeyboardMarkup | None = None
        try:
            payload = await service.check_and_record_with_chart(
                chat_id=int(chat.id),
                chat_type=str(chat.type),
                message_id=int(msg.message_id) if msg.message_id is not None else None,
                sharer_user_id=sharer_id,
                sharer_username=sharer_username,
                sharer_display_name=sharer_name,
                token_address=addr,
            )
            markup = build_token_keyboard(addr)
        except CoinGeckoAPIError as exc:
            logger.error("CoinGecko API error checking %s: %s", addr, exc)
            err_text = (
                f"⚠️ Could not check token <code>{escaped_addr}</code>: CoinGecko API authentication "
                f"or plan error (HTTP {exc.status_code}).\n\n<i>{ATTRIBUTION_LINE}</i>"
            )
            payload = VerdictReplyPayload(text=err_text, caption=err_text)
        except Exception:
            logger.exception("Unexpected error checking token %s", addr)
            err_text = (
                f"⚠️ Unexpected error while checking token <code>{escaped_addr}</code>. "
                f"Please try again shortly.\n\n<i>{ATTRIBUTION_LINE}</i>"
            )
            payload = VerdictReplyPayload(text=err_text, caption=err_text)

        if payload.chart_png is not None and hasattr(msg, "reply_photo"):
            await _reply_photo(
                msg,
                payload.chart_png,
                payload.caption,
                fallback_text=payload.text,
                reply_markup=markup,
            )
        else:
            await _reply(msg, payload.text, reply_markup=markup)

    notices: list[str] = []
    if len(addresses) > MAX_ADDRESSES_PER_MESSAGE:
        notices.append(
            f"<i>Checked the first {MAX_ADDRESSES_PER_MESSAGE} addresses "
            f"({len(addresses) - MAX_ADDRESSES_PER_MESSAGE} skipped).</i>"
        )
    if daily_limit_skipped:
        notices.append(
            f"⏳ <i>Daily group limit: {DAILY_GROUP_CALL_LIMIT} token checks per person. "
            f"{daily_limit_skipped} address(es) skipped; the limit resets at 00:00 UTC.</i>"
        )
    if notices:
        await _reply(msg, "\n\n".join([*notices, f"<i>{ATTRIBUTION_LINE}</i>"]))


def build_application(
    config: Config,
    *,
    db: Database | None = None,
    coingecko: CoinGeckoClient | None = None,
    dexscreener: DexScreenerClient | None = None,
) -> Application[Any, Any, Any, Any, Any, Any]:
    """Build and configure the python-telegram-bot Application."""
    database = db or Database(config.database_path)
    cg_client = coingecko or CoinGeckoClient(
        api_key=config.coingecko_api_key,
        base_url=config.coingecko_base_url,
        timeout_seconds=config.http_timeout_seconds,
    )
    dex_client = dexscreener or DexScreenerClient(
        timeout_seconds=config.http_timeout_seconds,
    )
    service = ShillScoreService(database, cg_client, dex_client)
    rechecker = RecheckRunner(
        database,
        cg_client,
        poll_seconds=config.recheck_poll_seconds,
    )

    async def post_init(app: Application) -> None:
        app.bot_data[RECHECKER_KEY].start()
        try:
            await app.bot.set_my_commands(
                [
                    BotCommand("check", "Check a Solana token address (or /c)"),
                    BotCommand("c", "Shortcut for /check"),
                    BotCommand("stats", "Group verdicts & 1h/24h stats (or /s)"),
                    BotCommand("s", "Shortcut for /stats"),
                    BotCommand("leaderboard", "Group ShillScore rankings (or /lb)"),
                    BotCommand("lb", "Shortcut for /leaderboard"),
                    BotCommand("help", "Show rules & commands (or /h)"),
                    BotCommand("h", "Shortcut for /help"),
                ]
            )
        except Exception:
            logger.warning("Could not register Telegram bot commands", exc_info=True)

    async def post_shutdown(app: Application) -> None:
        await app.bot_data[RECHECKER_KEY].stop()
        await app.bot_data[SERVICE_KEY].coingecko.close()
        await app.bot_data[SERVICE_KEY].dexscreener.close()
        app.bot_data[SERVICE_KEY].db.close()

    app = (
        ApplicationBuilder()
        .token(config.telegram_bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.bot_data[SERVICE_KEY] = service
    app.bot_data[RECHECKER_KEY] = rechecker

    app.add_handler(CommandHandler(["start", "help", "h"], start_or_help_command))
    app.add_handler(CommandHandler(["check", "c"], check_command))
    app.add_handler(CommandHandler(["stats", "s"], stats_command))
    app.add_handler(CommandHandler(["leaderboard", "lb"], leaderboard_command))
    app.add_handler(CallbackQueryHandler(view_callback_handler, pattern=r"^view:(stats|leaderboard)$"))
    app.add_handler(
        MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, handle_text_message)
    )
    app.add_error_handler(_application_error_handler)

    return app

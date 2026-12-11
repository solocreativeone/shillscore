"""Telegram bot handlers and lifecycle management for ShillScore."""

from __future__ import annotations

import logging
from typing import Any

from telegram import Message, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from shillscore.coingecko import CoinGeckoAPIError, CoinGeckoClient
from shillscore.config import Config
from shillscore.db import Database
from shillscore.formatting import (
    ATTRIBUTION_LINE,
    format_help_message,
    format_leaderboard_reply,
    format_stats_reply,
    format_verdict_reply,
)
from shillscore.rechecker import RecheckRunner
from shillscore.rules import evaluate_snapshot
from shillscore.solana import extract_solana_addresses, is_valid_solana_address

logger = logging.getLogger(__name__)

MAX_ADDRESSES_PER_MESSAGE = 3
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


class ShillScoreService:
    """Core token check, logging, stats, and leaderboard orchestration."""

    def __init__(self, db: Database, coingecko: CoinGeckoClient) -> None:
        self.db = db
        self.coingecko = coingecko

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
        """Fetch CoinGecko data, evaluate rules, log to SQLite, and format reply."""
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
            verdict=verdict_result.verdict,
            reasons=verdict_result.reasons,
            liquidity_usd=snapshot.liquidity_usd,
            volume_24h_usd=snapshot.volume_24h_usd,
            pool_age_hours=snapshot.pool_age_hours,
            top10_holders_pct=snapshot.top10_holders_pct,
            entry_price_usd=snapshot.price_usd,
        )
        return format_verdict_reply(snapshot, verdict_result, logged, sharer_display_name)


def _get_service(context: ContextTypes.DEFAULT_TYPE) -> ShillScoreService:
    return context.application.bot_data[SERVICE_KEY]


async def _reply(message: Message, text: str) -> None:
    await message.reply_text(text, disable_web_page_preview=True)


async def start_or_help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,  # noqa: ARG001
) -> None:
    """Handle /start and /help."""
    msg = update.effective_message
    if msg is None:
        return
    await _reply(msg, format_help_message())


async def check_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /check <solana_token_address>."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    raw_arg = " ".join(context.args).strip() if context.args else ""
    address: str | None = None
    if is_valid_solana_address(raw_arg):
        address = raw_arg
    else:
        found = extract_solana_addresses(raw_arg, include_programs=True)
        if found:
            address = found[0]

    if not address:
        await _reply(
            msg,
            "Usage: /check <solana_token_address>\n"
            "Example: /check DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263\n\n"
            f"{ATTRIBUTION_LINE}",
        )
        return

    await _process_addresses(update, context, [address])


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stats for the current chat/group."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    service = _get_service(context)
    stats = service.db.get_group_stats(int(chat.id))
    await _reply(msg, format_stats_reply(stats))


async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /leaderboard (ShillScore) for the current chat/group."""
    msg = update.effective_message
    chat = update.effective_chat
    if msg is None or chat is None:
        return

    service = _get_service(context)
    lb = service.db.get_group_leaderboard(int(chat.id))
    await _reply(msg, format_leaderboard_reply(lb))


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
    addresses = extract_solana_addresses(text)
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

    for addr in capped:
        try:
            reply_text = await service.check_and_record(
                chat_id=int(chat.id),
                chat_type=str(chat.type),
                message_id=int(msg.message_id) if msg.message_id is not None else None,
                sharer_user_id=sharer_id,
                sharer_username=sharer_username,
                sharer_display_name=sharer_name,
                token_address=addr,
            )
        except CoinGeckoAPIError as exc:
            logger.error("CoinGecko API error checking %s: %s", addr, exc)
            reply_text = (
                f"Could not check token {addr}: CoinGecko API authentication or plan error "
                f"(HTTP {exc.status_code}).\n\n{ATTRIBUTION_LINE}"
            )
        except Exception:
            logger.exception("Unexpected error checking token %s", addr)
            reply_text = (
                f"Unexpected error while checking token {addr}. Please try again shortly.\n\n"
                f"{ATTRIBUTION_LINE}"
            )
        await _reply(msg, reply_text)

    if len(addresses) > MAX_ADDRESSES_PER_MESSAGE:
        await _reply(
            msg,
            f"Checked the first {MAX_ADDRESSES_PER_MESSAGE} addresses "
            f"({len(addresses) - MAX_ADDRESSES_PER_MESSAGE} skipped).\n\n{ATTRIBUTION_LINE}",
        )


def build_application(
    config: Config,
    *,
    db: Database | None = None,
    coingecko: CoinGeckoClient | None = None,
) -> Application[Any, Any, Any, Any, Any, Any]:
    """Build and configure the python-telegram-bot Application."""
    database = db or Database(config.database_path)
    cg_client = coingecko or CoinGeckoClient(
        api_key=config.coingecko_api_key,
        base_url=config.coingecko_base_url,
        timeout_seconds=config.http_timeout_seconds,
    )
    service = ShillScoreService(database, cg_client)
    rechecker = RecheckRunner(
        database,
        cg_client,
        poll_seconds=config.recheck_poll_seconds,
    )

    async def post_init(app: Application) -> None:
        app.bot_data[RECHECKER_KEY].start()

    async def post_shutdown(app: Application) -> None:
        await app.bot_data[RECHECKER_KEY].stop()
        await app.bot_data[SERVICE_KEY].coingecko.close()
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

    app.add_handler(CommandHandler(["start", "help"], start_or_help_command))
    app.add_handler(CommandHandler("check", check_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("leaderboard", leaderboard_command))
    app.add_handler(
        MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, handle_text_message)
    )

    return app

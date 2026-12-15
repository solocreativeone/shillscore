# ShillScore

A Python Telegram bot tested on Android through Termux with Python 3.13. It creates transparent Solana token risk snapshots from the **CoinGecko Analyst API (Onchain)**, returns a `PASS`, `CAUTION`, or `AVOID` verdict with explicit reasons, rechecks token prices at **1h** and **24h** in SQLite, and tracks per-group **ShillScore** leaderboards. A verdict describes these checks and thresholds only; it is not a safety guarantee or contract audit.

## Try it

Live bot: https://t.me/shillscore_bot (may be offline outside the judging period). Send `/c` followed by a Solana token address, or add it to a group.

Demo video:[ (link to be added)](https://x.com/solocreativeone/status/2132966263773167699?a=cpr2XcoocoXIzo9yOzw&s=19)

Built during the hackathon from 1 Dec 2026.

---

## Features

- **Automatic Group & DM Detection**: Detects Solana token addresses pasted in messages or DEX/explorer URLs (up to 3 unique addresses per message) as well as `/check <address>` (`/c`). Dexscreener Solana pair links are resolved to their token mint before checking.
- **Daily Group Call Limit**: Each person can submit up to 5 token checks per group per UTC day. Every submitted address counts, including repeats; direct messages are not capped.
- **Transparent Risk Snapshot**: Evaluates **Token Liquidity (Total Reserve)**, **Token 24h Volume**, **Oldest Pool Age**, **Top-10 Holders (% Supply)**, **Mint Authority**, and **Freeze Authority** against fixed thresholds. Missing data never counts as `PASS`.
- **CoinGecko GT Score**: Shows the token's GT Score in the risk snapshot when available and stores it with the check in SQLite. It is display only and does not affect the verdict.
- **Persistent 1h & 24h Rechecks**: All checks, entry prices, and pending 1h/24h recheck deadlines are stored in SQLite (`data/shillscore.db` by default) and automatically resume after bot restarts.
- **Per-Group `/stats` & `/leaderboard` (ShillScore)**: Every group/chat has isolated statistics and a **ShillScore** leaderboard.
- **Price Chart Photo & Verdict Stamp**: Fetches primary-pool OHLCV candles from CoinGecko, renders a candlestick/price chart via Pillow with a large semi-transparent `PASS` / `CAUTION` / `AVOID` stamp and a `Data by CoinGecko API` footer strip, and sends it with the verdict as the caption (falling back to text-only if chart data is missing).
- **CoinGecko Attribution**: All bot replies and chart images include `Data by CoinGecko API`.

---

## Supported Platforms

ShillScore requires **Python 3.10 or newer** and an internet connection. It is tested on Android through Termux with Python 3.13. It uses Python's built-in SQLite support and Pillow for chart images. Pillow is installed with the project dependencies; on Termux, install it from the Termux package manager if pip cannot provide a compatible build.

The bot must keep running to receive messages and perform scheduled rechecks. A laptop or phone is suitable for development and demos; for a continuously available bot, run it on an always-on machine or server. Keep the database file on persistent storage so checks and pending rechecks survive restarts.

## Setup

### 1. Install Python

Install Python 3.10+ for your operating system. On Termux, install it with `pkg install python`; install Git if you need to clone the repository.

### 2. Create a virtual environment and install dependencies

Run these commands from the project directory.

**Linux, macOS, or Termux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

**Windows PowerShell:**

```powershell
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

If PowerShell blocks environment activation, use `.venv\Scripts\python.exe -m pip install -e ".[dev]"` and `.venv\Scripts\python.exe -m shillscore` without activating it.

**Termux note:** If Pillow installation fails, install the Termux build with `pkg install python-pillow`, create the virtual environment with `python -m venv --system-site-packages .venv`, activate it, then run `python -m pip install -e ".[dev]"`.

### 3. Configure `.env`

Copy `.env.example` to `.env` (`.env` is gitignored) and fill in your keys:

```bash
cp .env.example .env
```

```env
TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
COINGECKO_API_KEY=your_coingecko_api_key_here
COINGECKO_BASE_URL=https://pro-api.coingecko.com/api/v3
DATABASE_PATH=data/shillscore.db
RECHECK_POLL_SECONDS=30
HTTP_TIMEOUT_SECONDS=15
```

### 4. Configure Telegram Bot & Turn Off Privacy Mode in BotFather

To allow the bot to detect Solana token addresses posted in regular Telegram group messages (not just `/commands`):

1. Open `@BotFather` in Telegram.
2. Create a bot with `/newbot` (or select your existing bot via `/mybots`).
3. Copy the bot token into `TELEGRAM_BOT_TOKEN` in `.env`.
4. **Turn off Privacy Mode**:
   - Send `/setprivacy` to `@BotFather`
   - Select your bot
   - Choose **`Disable`**
5. Add the bot to your Telegram group(s). *(If the bot was already in a group before disabling privacy mode, remove and re-add it so Telegram applies the updated permission.)*

### 5. Run Tests & Start the Bot

```bash
python -m pytest -v
python -m shillscore
```

---

## How Coingecko API is used

ShillScore queries the **CoinGecko Pro / Onchain API** (`https://pro-api.coingecko.com/api/v3`) for network `solana`, authenticating with the `x-cg-pro-api-key` HTTP header:

1. `GET /onchain/networks/solana/tokens/{address}`  
   Fetches token `name`, `symbol`, `price_usd`, `total_reserve_in_usd` (used for **Token Liquidity (Total Reserve)**), and `volume_usd.h24` (used for **Token 24h Volume**). Both liquidity and 24h volume share the same token-level scope.
2. `GET /onchain/networks/solana/tokens/{address}/info`  
   Fetches `gt_score`, `holders.count`, `holders.distribution_percentage.top_10`, `mint_authority`, and `freeze_authority` (from `data.attributes`). The optional GT Score is shown as a rounded whole number out of 100 in Safety Checks and does not affect verdict evaluation.
3. `GET /onchain/networks/solana/tokens/{address}/top_holders?holders=10` *(Analyst plan+)*  
   Fallback source to sum top-10 holder percentages if `distribution_percentage.top_10` is absent.
4. `GET /onchain/networks/solana/tokens/{address}/pools?page=1`  
   Fetches liquidity pools (`reserve_in_usd`, `pool_created_at`, `name`, `address`, `price_change_percentage.h24`) to compute **Oldest Pool Age** (using the earliest `pool_created_at` across returned pools) and identify the highest-reserve **Primary Pool** name/address for display and charting (plus fallback `price_usd` if absent on `/tokens/{address}`). The chart shows that primary pool's 24h percentage change beside its price, labelled `Pool 24h`; the percentage is hidden if missing and is never calculated from OHLCV candles.
5. `GET /onchain/networks/solana/pools/{pool_address}/ohlcv/minute?aggregate=15&limit=96&currency=usd&token={address}&include_empty_intervals=true`  
   Fetches 15-minute OHLCV candles for the primary pool to draw the price chart image sent with the verdict caption (falls back to text-only if unavailable).

For scheduled **1h** and **24h** price rechecks, the background worker only calls `GET /onchain/networks/solana/tokens/{address}` (and caches prices per token within each polling batch) to conserve API credits.

## Dexscreener URL Resolution

Dexscreener Solana URLs contain a pair address, which can differ from the token mint. When a Dexscreener URL is posted or passed to `/check`, ShillScore looks up that pair through Dexscreener's public `GET /latest/dex/pairs/solana/{pairId}` endpoint and checks the pair's token mint with CoinGecko. If the URL uses normalized address casing, it can fall back to Dexscreener's search endpoint and only accepts an exact case-insensitive pair-address match. This lookup does not require another API key. If Dexscreener cannot resolve the pair, ShillScore falls back to the address in the URL.

---

## How Solana is used

### Address Validation & Extraction
- Candidates are matched from plain text or URLs (e.g. `solscan.io/token/<ADDR>`, `dexscreener.com/solana/<ADDR>`, `pump.fun/.../<ADDR>`) as Base58 strings of length 32–44.
- Every candidate is Base58-decoded in pure Python and verified to be **exactly 32 bytes** (an Ed25519 Solana public key).
- Well-known Solana system/program IDs (e.g. System Program, SPL Token Program) are ignored during passive message scanning.

### Bot Commands & Telegram UX
- `/start`, `/help`, `/h`: Show usage and fixed threshold rules.
- `/check <solana_address>`, `/c <solana_address>`: Check a specific Solana token address.
- `/stats`, `/s`: Show this group's verdict counts, 1h/24h recheck counts, median returns, and any unresolved 24h tokens (with inline **Refresh** / **ShillScore** buttons).
- `/leaderboard`, `/lb`: Show this group's **ShillScore** rankings (with inline **Refresh** / **Group Stats** buttons).
- Unresolved totals can differ between `/stats` and `/leaderboard` because `/stats` counts repeat shares while `/leaderboard` counts first shares only.
- Verdict replies use Telegram HTML with tap-to-copy mint addresses, status badges, and quick inline links to **GeckoTerminal**, **Solscan**, and **DexScreener**. When primary-pool OHLCV data is available, the verdict is sent as the photo caption on a Pillow-rendered price chart with a semi-transparent verdict stamp (`PASS`, `CAUTION`, or `AVOID`) and a `Data by CoinGecko API` footer strip; otherwise it falls back to a text-only reply. Bot commands (including `/c`, `/s`, `/lb`, `/h`) are automatically registered in Telegram's `/` menu on startup.

In groups, each person can submit up to **5 token checks per UTC day**. Every submitted address counts, including duplicate token addresses, and the limit resets at **00:00 UTC**. The existing per-message limit remains **3 unique addresses**. Private chats are not subject to the group cap.

---

## Verdict Rules & Fixed Thresholds

Each token gets a risk snapshot from four token/pool/holder metrics plus two Solana authority checks. `PASS` means only that all six checks have known data and meet the listed thresholds; it does not guarantee that a token is safe:

| Metric | PASS | CAUTION | AVOID | Missing / Unknown Data |
| :--- | :--- | :--- | :--- | :--- |
| **Token Liquidity (Total Reserve)** (`total_reserve_in_usd` from token endpoint) | `>= $50,000` | `$10,000 – $49,999` | `< $10,000` | `MISSING` |
| **Token 24h Volume** (`volume_usd.h24` from token endpoint) | `>= $25,000` | `$5,000 – $24,999` | `< $5,000` | `MISSING` |
| **Oldest Pool Age** (hours since oldest pool's `pool_created_at`) | `>= 72h` (3 days) | `24h – 71.9h` | `< 24h` | `MISSING` |
| **Top-10 Holders (% Supply)** (% of total supply) | `<= 30%` | `30.1% – 50%` | `> 50%` | `MISSING` |
| **Mint Authority** (`mint_authority`) | `"no"` (revoked, or `"false"` / `"disabled"`) | `"yes"` (or `"true"` / `"active"` / `"enabled"`) or active address (capped at `CAUTION`) | - | `null` / `"unknown"` (`MISSING`) |
| **Freeze Authority** (`freeze_authority`) | `"no"` (revoked, or `"false"` / `"disabled"`) | `"yes"` (or `"true"` / `"active"` / `"enabled"`) or active address (capped at `CAUTION`) | - | `null` / `"unknown"` (`MISSING`) |

### Verdict Aggregation
- **AVOID**: If the token is not found on CoinGecko, all 4 market/holder metrics are `MISSING`, or **any** metric is `AVOID`.
- **CAUTION**: If no metric is `AVOID`, and at least one metric is `CAUTION` (including active `mint_authority` or `freeze_authority`) or `MISSING`/`unknown`.
- **PASS**: Only if **all 6 checks** (4 market/holder metrics + revoked mint & freeze authorities) are present/known and meet `PASS` criteria.

**Missing or unknown data never counts as `PASS`.**

---

## How ShillScore Is Calculated (`/leaderboard`)

`/leaderboard` reports **ShillScore** independently **per group** (`chat_id`):

1. **First-Share Rule**: For each `(chat_id, token_address)`, **only the first share** is counted as a call toward a user's ShillScore. Subsequent shares of the same token in the same group still receive a verdict reply, but are logged with `is_first_group_call = 0` and attributed to the original sharer. Sharing the same token in a *different* group counts as a first share in that other group.
2. **24h Price Return Formula**: When a call's 24h recheck runs (`created_at + 24 hours`), if both `entry_price_usd > 0` and `price_24h_usd > 0` are available:
   `return_24h_pct = ((price_24h_usd - entry_price_usd) / entry_price_usd) * 100`
3. **ShillScore Formula**: A user's **ShillScore** in a group is the **median** (`statistics.median`) of `return_24h_pct` across their resolved first-share calls in that group. A `0.0%` return means no price movement was observed; for very illiquid tokens, no trades may have occurred, so it is not a safety signal.
4. **Minimum Calls to Rank**: Every user's total call count (`resolved`, `pending`, `unresolved`) is shown, and **only users with 3 or more resolved 24h calls are ranked** (`#1`, `#2`, ...), sorted by `ShillScore` descending (tie-breakers: more resolved calls, more total calls, alphabetical name). Users with fewer than 3 resolved calls are listed separately under `Unranked`.
5. **Unresolved Tokens**: If a token has no valid `entry_price_usd` or cannot be priced within 3 hours after its 24h due time, its 24h status is recorded as `unresolved`, **never silently dropped**, and those unresolved tokens are explicitly listed in both `/leaderboard` and `/stats`.
6. **Restart Persistence**: Pending 1h and 24h recheck timestamps (`recheck_1h_due_at`, `recheck_24h_due_at`, `status = 'pending'`) are stored in SQLite. On startup, the background worker immediately picks up any overdue rechecks and resumes scheduling remaining ones.

---

## Limitations

- **Solana only**: Address validation and CoinGecko queries target Solana (`network = "solana"`).
- **Per-message address cap**: Passive message scanning processes at most 3 unique token addresses per message (`MAX_ADDRESSES_PER_MESSAGE = 3`).
- **CoinGecko API dependency**: All price, pool, holder, and authority data comes from CoinGecko's Analyst/Pro Onchain API (no direct Solana RPC fallback). Missing or unindexed tokens cannot score `PASS`.
- **Logging and credentials**: `httpx`, `httpcore`, and `telegram` logs are limited to `WARNING`; log output redacts Telegram bot tokens and CoinGecko API key values.
- **Token-level liquidity & page-1 pools**: **Token Liquidity (Total Reserve)** (`total_reserve_in_usd`) and **Token 24h Volume** (`volume_usd.h24`) come from the token endpoint, while **Oldest Pool Age** and the **Primary Pool** display name/chart pool are derived from the pools returned on page 1 of `/tokens/{address}/pools`.
- **Chart availability**: Price charts require at least 2 OHLCV candles from the primary pool; if OHLCV data is missing or unavailable, the bot sends the text verdict without an image.
- **Recheck timing & retries**: 1h and 24h rechecks run only while the bot is running (polling SQLite every `RECHECK_POLL_SECONDS`, up to 50 due tasks per pass). Failed price fetches retry every 10 minutes for up to 3 hours after the due time; a price is accepted only when fetched between the due time and the end of that 3-hour window. Tokens without a valid entry price, or without a valid fetched price by the window deadline, are marked `unresolved`. Failed attempts log only the HTTP status or error type, never request URLs or API keys. The actual successful price fetch time is stored with each recheck.
- **Risk snapshot only**: Fixed thresholds summarize basic liquidity, volume, pool age, holder concentration, and authority flags from CoinGecko data. A `PASS` is not a safety guarantee, financial advice, or a full contract audit.

---

## Screenshots

![Verdict reply with price chart and stamp](docs/verdict-chart.jpg)

Verdict with its price chart and verdict stamp.

![Safety checks](docs/verdict-checks.jpg)

Safety checks included in a token verdict.

![ShillScore leaderboard](docs/leaderboard.jpg)

ShillScore leaderboard with the ranked section.

![Group stats](docs/stats.jpg)

Group verdict and recheck statistics.

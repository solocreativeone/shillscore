# ShillScore

A lightweight Python Telegram bot (built for **Termux** with pure-Python dependencies—no Rust or C compilation required) that checks Solana token addresses using the **CoinGecko Analyst API (Onchain)**, returns a `PASS`, `CAUTION`, or `AVOID` verdict with explicit reasons, rechecks token prices at **1h** and **24h** in SQLite, and tracks per-group **ShillScore** leaderboards.

---

## Features

- **Automatic Group & DM Detection**: Detects Solana token addresses pasted in messages or DEX/explorer URLs (up to 3 unique addresses per message) as well as `/check <address>`.
- **Fixed, Transparent Rules**: Evaluates **Liquidity**, **24h Volume**, **Pool Age**, and **Top-10 Holder Concentration**. Missing data never counts as `PASS`.
- **Persistent 1h & 24h Rechecks**: All checks, entry prices, and pending 1h/24h recheck deadlines are stored in SQLite (`data/shillscore.db` by default) and automatically resume after bot restarts.
- **Per-Group `/stats` & `/leaderboard` (ShillScore)**: Every group/chat has isolated statistics and a **ShillScore** leaderboard.
- **CoinGecko Attribution**: All bot replies include `Data by CoinGecko API`.

---

## Setup (Termux)

### 1. Install Python & Certificates in Termux

```bash
pkg update && pkg upgrade
pkg install python git ca-certificates
```

### 2. Initialize Repo & Virtual Environment

```bash
cd ~/shillscore
git init
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Dependencies in `requirements.txt` (`python-telegram-bot`, `httpx`, `python-dotenv`, `pytest`) are pure Python and require no Rust or C compiler.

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
source .venv/bin/activate
pytest -v
python -m shillscore
```

---

## CoinGecko Analyst API Usage

ShillScore queries the **CoinGecko Pro / Onchain API** (`https://pro-api.coingecko.com/api/v3`) for network `solana`, authenticating with the `x-cg-pro-api-key` HTTP header:

1. `GET /onchain/networks/solana/tokens/{address}`  
   Fetches token `name`, `symbol`, `price_usd`, `volume_usd.h24`, and `total_reserve_in_usd`.
2. `GET /onchain/networks/solana/tokens/{address}/info`  
   Fetches `holders.count` and `holders.distribution_percentage.top_10`.
3. `GET /onchain/networks/solana/tokens/{address}/top_holders?holders=10` *(Analyst plan+)*  
   Fallback source to sum top-10 holder percentages if `distribution_percentage.top_10` is absent.
4. `GET /onchain/networks/solana/tokens/{address}/pools?page=1`  
   Fetches liquidity pools (`reserve_in_usd`, `pool_created_at`, `volume_usd.h24`) to measure primary pool liquidity and pool age.

For scheduled **1h** and **24h** price rechecks, the background worker only calls `GET /onchain/networks/solana/tokens/{address}` (and caches prices per token within each polling batch) to conserve API credits.

---

## Solana Usage & Commands

### Address Validation & Extraction
- Candidates are matched from plain text or URLs (e.g. `solscan.io/token/<ADDR>`, `dexscreener.com/solana/<ADDR>`, `pump.fun/.../<ADDR>`) as Base58 strings of length 32–44.
- Every candidate is Base58-decoded in pure Python and verified to be **exactly 32 bytes** (an Ed25519 Solana public key).
- Well-known Solana system/program IDs (e.g. System Program, SPL Token Program) are ignored during passive message scanning.

### Bot Commands
- `/start`, `/help` — Show usage and fixed threshold rules.
- `/check <solana_address>` — Check a specific Solana token address.
- `/stats` — Show this group's verdict counts, 1h/24h recheck counts, median returns, and any unresolved 24h tokens.
- `/leaderboard` — Show this group's **ShillScore** rankings.

---

## Verdict Rules & Fixed Thresholds

Each token is evaluated on four metrics:

| Metric | PASS | CAUTION | AVOID | Missing Data |
| :--- | :--- | :--- | :--- | :--- |
| **Liquidity** (`reserve_in_usd` of primary pool) | `>= $50,000` | `$10,000 – $49,999` | `< $10,000` | `MISSING` |
| **24h Volume** (`volume_usd.h24`) | `>= $25,000` | `$5,000 – $24,999` | `< $5,000` | `MISSING` |
| **Pool Age** (hours since primary pool creation) | `>= 72h` (3 days) | `24h – 71.9h` | `< 24h` | `MISSING` |
| **Top-10 Holders** (% of total supply) | `<= 30%` | `30.1% – 50%` | `> 50%` | `MISSING` |

### Verdict Aggregation
- **AVOID**: If the token is not found on CoinGecko, all 4 metrics are `MISSING`, or **any** metric is `AVOID`.
- **CAUTION**: If no metric is `AVOID`, and at least one metric is `CAUTION` or `MISSING`.
- **PASS**: Only if **all 4 metrics are present** and **all 4 meet `PASS` thresholds**.

**Missing data never counts as `PASS`.**

---

## How ShillScore Is Calculated (`/leaderboard`)

`/leaderboard` reports **ShillScore** independently **per group** (`chat_id`):

1. **First-Share Rule**: For each `(chat_id, token_address)`, **only the first share** is counted as a call toward a user's ShillScore. Subsequent shares of the same token in the same group still receive a verdict reply, but are logged with `is_first_group_call = 0` and attributed to the original sharer. Sharing the same token in a *different* group counts as a first share in that other group.
2. **24h Price Return Formula**: When a call's 24h recheck runs (`created_at + 24 hours`), if both `entry_price_usd > 0` and `price_24h_usd > 0` are available:
   $$\text{return\_24h\_pct} = \frac{\text{price\_24h\_usd} - \text{entry\_price\_usd}}{\text{entry\_price\_usd}} \times 100$$
3. **ShillScore Formula**: A user's **ShillScore** in a group is the **median** (`statistics.median`) of `return_24h_pct` across their resolved first-share calls in that group.
4. **Minimum Calls to Rank**: Every user's total call count (`resolved`, `pending`, `unresolved`) is shown, and **only users with 3 or more resolved 24h calls are ranked** (`#1`, `#2`, ...), sorted by `ShillScore` descending (tie-breakers: more resolved calls, more total calls, alphabetical name). Users with fewer than 3 resolved calls are listed separately under `Unranked`.
5. **Unresolved Tokens**: If a token has no valid `entry_price_usd` or cannot be priced at 24h (after up to 3 recheck attempts), its 24h status is recorded as `unresolved`—**never silently dropped**—and those unresolved tokens are explicitly listed in both `/leaderboard` and `/stats`.
6. **Restart Persistence**: Pending 1h and 24h recheck timestamps (`recheck_1h_due_at`, `recheck_24h_due_at`, `status = 'pending'`) are stored in SQLite. On startup, the background worker immediately picks up any overdue rechecks and resumes scheduling remaining ones.

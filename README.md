# Telegram AI Auto Chat Assistant

An AI-powered **personal Telegram account** assistant built with **Python 3.11+**, **Telethon**, **asyncio**, **OpenAI API**, **SQLite**, and a local **FastAPI** web dashboard.

It connects to your **personal Telegram account** (not a Telegram Bot API token), sends natural, varied, human-like messages to a selected authorized group at configurable intervals (default: 5 minutes), optionally replies contextually to group conversations, and tracks history & daily safety limits in SQLite.

---

## 1. Project Folder Structure

```text
Bot/
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI + asyncio lifespan entrypoint
│   ├── config.py                # Secure .env settings loader (pydantic-settings)
│   ├── logging_config.py        # Console & rotating file logger with secret redaction
│   ├── database.py              # Async SQLite initialization, settings & history CRUD
│   ├── models.py                # Pydantic request/response & domain schemas
│   ├── services/
│   │   ├── __init__.py
│   │   ├── ai_service.py        # OpenAI generation (uz/ru/en), persona & anti-repetition
│   │   ├── telegram_service.py  # Telethon personal account client & safe messaging
│   │   └── scheduler_service.py # Periodic sender, auto-reply handler & daily limit guard
│   └── web/
│       ├── __init__.py
│       ├── routes.py            # Web dashboard HTML & REST API endpoints
│       ├── templates/
│       │   └── index.html       # Responsive local dashboard UI
│       └── static/
│           ├── css/style.css    # Dashboard styles
│           └── js/app.js        # Dashboard client logic
├── scripts/
│   ├── init_db.py               # Standalone SQLite schema initialization script
│   └── telegram_login.py        # Interactive CLI login for Telethon personal session
├── tests/
│   ├── __init__.py
│   ├── test_ai_service.py
│   ├── test_database.py
│   ├── test_scheduler.py
│   └── test_web_api.py
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## 2. Step-by-Step Windows Installation Instructions

### Prerequisites
- **Python 3.11 or newer** (download from [python.org](https://www.python.org/downloads/windows/) — make sure **"Add python.exe to PATH"** is checked during installation).
- An **OpenAI API key** ([platform.openai.com/api-keys](https://platform.openai.com/api-keys)).
- A **Telegram account** and API credentials (`api_id` and `api_hash`).

### Installation Steps (PowerShell)

1. Open **PowerShell** and navigate to the project folder:
   ```powershell
   cd C:\Users\abror\Desktop\Bot
   ```

2. Verify Python 3.11+ is installed:
   ```powershell
   python --version
   ```

3. Create a virtual environment:
   ```powershell
   python -m venv .venv
   ```

4. Activate the virtual environment:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and retry.)*

5. Upgrade `pip` and install dependencies:
   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

6. Create your `.env` file from `.env.example`:
   ```powershell
   Copy-Item .env.example .env
   ```

7. Open `.env` in Notepad or VS Code and fill in `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_PHONE` (optional convenience), and `OPENAI_API_KEY`.

8. Initialize the SQLite database:
   ```powershell
   python scripts\init_db.py
   ```

---

## 3. Obtaining Telegram API Credentials

To connect via Telethon using your personal Telegram account:

1. Open [https://my.telegram.org](https://my.telegram.org) in your browser.
2. Enter your **phone number** in international format (e.g., `+998901234567`) and click **Next**.
3. Check your **Telegram app** (service notification from Telegram) for the confirmation code, enter it on the website, and sign in.
4. Click **API development tools**.
5. Fill out the short form (if you haven't created an app yet):
   - **App title**: `PersonalChatAssistant` (any descriptive name)
   - **Short name**: `personalchat`
   - **Platform**: `Desktop`
   - **Description**: `Personal Telegram group assistant`
6. Click **Create application**.
7. Copy:
   - **App `api_id`** (a numeric ID) -> paste into `TELEGRAM_API_ID=` in `.env`
   - **App `api_hash`** (a 32-character hex string) -> paste into `TELEGRAM_API_HASH=` in `.env`

> **Security Warning:** Never share your `api_hash`, `.env` file, or anything inside the `sessions/` directory. The `.gitignore` file excludes `.env`, `sessions/`, `data/`, and `logs/` by default.

---

## 4. Running the Application

### Step 1: Sign in to Your Personal Telegram Account (First-Time Setup)
You can sign in either from the terminal **or** directly from the web dashboard. Terminal login is recommended for first-time setup:

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\telegram_login.py
```

Enter your phone number (if not set in `.env`), the verification code sent to Telegram, and your 2FA cloud password if enabled. This saves an encrypted-access local session file in `sessions/`.

### Step 2: Start the Application & Web Dashboard
```powershell
.\.venv\Scripts\Activate.ps1
python -m app.main
```

Or using Uvicorn directly:
```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Step 3: Configure and Start via Web Dashboard
1. Open your browser to: **http://127.0.0.1:8000**
2. Confirm **Telegram Account** shows **Connected** (or click **Login Personal Account** to sign in from the browser).
3. Under **Target Telegram Group**, pick a group from the dropdown and click **Authorize & Select Group**.
4. Configure **Message Interval** (default `5` minutes), **Messages per Interval** (`1` or `2`), **Language** (`uz` Uzbek primary, `ru` Russian, or `en` English), **Max Daily Messages**, **Automatic Replies ON/OFF**, and **AI Personality**, then click **Save Settings**.
5. Optionally click **Preview AI** to test generated messages before sending anything.
6. Click **Start Assistant** to begin!

---

## 5. Security & Rate-Limit Safeguards Built In

- **No hardcoded secrets:** All keys live in `.env` (loaded via `pydantic-settings`). Log filters automatically redact `sk-...` and key patterns.
- **Session file protection:** Telegram `.session` files stay in `sessions/` and are never served over HTTP or exposed via any API endpoint.
- **Local-only dashboard:** Defaults to `WEB_HOST=127.0.0.1`.
- **Explicit group authorization:** Will never send messages until you select a group, authorize it, and Telethon verifies membership and send permissions.
- **Rate-limit & group-rule compliance:** Handles `FloodWaitError` and `SlowModeWaitError` with automatic cooldowns; stops and de-authorizes if write permission is revoked (`ChatWriteForbiddenError`, `UserBannedInChannelError`).
- **Anti-spam & daily quota:** Checks similarity against recent SQLite message history to avoid repetitive text, enforces a reply cooldown, and stops sending once `max_daily_messages` is reached.

---

## 6. Running Tests

```powershell
.\.venv\Scripts\Activate.ps1
pytest -v
```

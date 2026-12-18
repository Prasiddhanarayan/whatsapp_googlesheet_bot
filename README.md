# Charter Royale · Voice-to-Google-Sheets AI Assistant (PWA)

A **100% free-forever, zero-extra-app** mobile voice assistant that lets you tap a home-screen icon on your iPhone or Android, speak naturally in **English, Hindi, or Hinglish**, and automatically update the exact right tab, section, and cell of a complex multi-tab Google Sheet (**Charter Royale**).

Unlike rigid single-table trackers or paid WhatsApp/Twilio sandboxes, this assistant:
- Runs as a sleek **Mobile Voice Web App (PWA)** — just open your Render URL in Safari/Chrome and tap **Add to Home Screen** (zero extra apps, zero monthly fees, zero 72-hour sandbox expiry).
- **Introspects your live workbook schema on the fly** (`Task Layout`, `Money Mgmg + Audit`, `Therapy`, `Goa Plan`).
- **Full Structural + Content Control:** Append/remove tasks, update balances, insert rows above/below any row, reorder rows (`moveDimension`), delete rows, create/rename tabs, add columns, and clear cells — all backed by **1-tap Undo** via `_Bot_Log`.
- **Protects live spreadsheet formulas** (`FormulaProtectedError`) so `SUM` / `Net Worth` / `Available Limit` cells can never be overwritten.
- Computes all financial totals **deterministically in Python** (never LLM arithmetic).
- Supports **1-tap Undo** (multi-step rollback via `_Bot_Log`) and **multi-turn clarification** when an instruction is ambiguous.
- Keeps an optional `/webhook` adapter ready if you ever want WhatsApp/Twilio later, and exposes `/api/message` for hands-free **iPhone Siri Shortcuts**.

---

## Architecture

```mermaid
flowchart LR
    U["Phone Browser / Home-Screen PWA (Voice or Text)"] -->|"POST /api/voice or /api/message (X-Access-Pin)"| F["FastAPI Server (src/main.py)"]
    F -->|"Audio Blob (webm/mp4/ogg)"| A["Gemini Flash Audio (src/transcribe.py)"]
    A --> O["BotOrchestrator (src/handlers.py)"]
    F -->|"Plain Text"| O
    O <-->|"5-min TTL Context"| C["ClarificationStore"]
    O -->|"Live Workbook Schema + Today's Date"| R["Gemini Structured Router (src/router.py)"]
    R -->|"Validated SheetAction JSON"| O
    O -->|"QUERY (Exact Python Math)"| Q["Query Engine (src/query_engine.py)"]
    O -->|"Write / Remove / Undo + Formula Guard"| S["Google Sheets Client (src/sheets_client.py)"]
    S <--> G["Google Sheet (Charter Royale + _Bot_Log)"]
    O -->|"Receipt + 1-Tap Undo Button"| U
```

---

## Project Structure

```text
whatsapp-sheets-bot/
├── src/
│   ├── static/
│   │   ├── index.html             # Mobile Voice Web App (PWA) with big Mic button & 1-tap Undo
│   │   ├── manifest.webmanifest   # PWA manifest for "Add to Home Screen"
│   │   └── icon.svg               # Home screen app icon
│   ├── config.py                  # Environment config loader (.env)
│   ├── models.py                  # Strict Pydantic v2 SheetAction & AuditLogEntry schemas
│   ├── sheets_client.py           # Lazy gspread client + live schema reader + Formula Guard
│   ├── router.py                  # Dynamic schema-aware Gemini structured JSON router
│   ├── handlers.py                # Layout-aware writes, _Bot_Log undo, 5-min ClarificationStore
│   ├── query_engine.py            # Deterministic Python math & multi-tab query engine
│   ├── digest.py                  # Weekly Life-OS Digest (Tasks + Net Worth + Credit Utilization)
│   ├── security.py                # Private PIN verification + optional WhatsApp whitelist/HMAC
│   ├── transcribe.py              # Browser audio & Twilio .ogg -> Gemini Flash Hinglish ASR
│   └── main.py                    # FastAPI server (/, /api/*, /health, optional /webhook)
├── tests/
│   ├── test_bot_e2e.py            # 16 core routing, formula guard, undo, math & security tests
│   ├── test_pwa_api.py            # 5 FastAPI PWA HTTP, PIN auth & voice upload tests
│   └── eval_cases.md              # 15-case live multi-tab stress test checklist
├── requirements.txt               # Python dependencies
├── render.yaml                    # One-click Render free-tier deployment blueprint
└── .env.example                   # Environment variable template
```

---

## Quick Start (100% Free Forever)

### 1. Local Setup (Already Ready!)
```bash
source .venv/bin/activate
pip install -r requirements.txt
```
Set only **two things** in `.env`:
- `GEMINI_API_KEY` (free key from [Google AI Studio](https://aistudio.google.com/apikey))
- `APP_ACCESS_PIN` (any private PIN like `4829` to protect your deployed URL)
*(Your `GOOGLE_SHEET_ID` and `credentials/service_account.json` are already configured and verified!)*

### 2. Run Locally & Try Right Now
```bash
.venv/bin/uvicorn src.main:app --reload --port 8000
```
Open **`http://localhost:8000`** in Chrome or Safari on your Mac — tap the glowing **Mic** button, speak in English/Hinglish, and watch your cloned **Charter Royale** Google Sheet update live!

### 3. Deploy Free 24/7 on Render & Add to Phone Home Screen
1. Push this repo to GitHub (`.env` and `credentials/` are gitignored).
2. On [render.com](https://render.com), click **New → Blueprint**, select this repo (`render.yaml` configures everything automatically).
3. Add 3 secret env vars in Render:
   - `GOOGLE_SERVICE_ACCOUNT_JSON` (paste the full contents of `credentials/service_account.json`)
   - `GEMINI_API_KEY`
   - `APP_ACCESS_PIN` (your private PIN)
4. Open `https://<your-app>.onrender.com` on your phone:
   - **iPhone (Safari):** Tap the **Share** button → **Add to Home Screen**.
   - **Android (Chrome):** Tap **⋮ menu** → **Add to Home screen**.
5. Enter your PIN once — now you have a **1-tap Voice-to-Sheets app** on your phone for ₹0/month forever!

---

## Test Results

- **Automated Suite (`pytest`):** **24 / 24 passing** (`tests/test_bot_e2e.py` + `tests/test_pwa_api.py`, covering schema routing, phonetic voice matching, structural row/tab/column edits, Formula Guard, deterministic Python INR math, PIN auth, voice upload, and multi-step Undo).
- **Live 15-Case Multi-Tab Stress Test:** Ready to log in [`tests/eval_cases.md`](tests/eval_cases.md).

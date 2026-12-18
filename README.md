# Voice & Text AI Chief-of-Staff for Google Sheets (Zero-App Mobile PWA)

A **100% free-forever, zero-extra-app** mobile voice & text assistant that gives you **complete autonomous control over any multi-tab Google Sheet** directly from your phone's home screen.

Speak naturally in **English, Hindi, or Hinglish** — without ever naming a tab, row, or column — and the bot inspects your live workbook schema, decides where the edit belongs, executes single- or multi-step Google Sheets operations (content, structural changes, and full formatting), logs before/after snapshots to `_Bot_Log` for **1-tap Undo**, and keeps the chat UI **strictly privacy-safe (write-only — zero sheet data ever displayed in chat)**.

---

## Demo

[![Watch the Live Voice-to-Google-Sheets Demo](demo/demo_poster.png)](demo/demo.mp4)

▶️ **[Watch Full Demo Video (`demo/demo.mp4`, 3.8 MB)](demo/demo.mp4)** — live voice & text commands updating a multi-tab Google Sheet in real time with autonomous routing, structural edits, formatting, privacy mode, and 1-tap Undo.

---

## Architecture

```mermaid
flowchart LR
    U["Phone Home-Screen PWA (Voice or Text)"] -->|"POST /api/voice or /api/message"| F["FastAPI Server (src/main.py)"]
    F -->|"Audio Blob (iOS MP4 / Android WebM)"| A["Gemini Flash Audio (src/transcribe.py)"]
    A --> O["BotOrchestrator (src/handlers.py)"]
    F -->|"Plain Text"| O
    O <-->|"5-min TTL Context"| C["ClarificationStore"]
    O -->|"Live Workbook Schema + sheetIds + Today's Date"| R["Multi-Step Gemini Router (src/router.py)"]
    R -->|"Validated ActionPlan (1..N typed tools)"| O
    O -->|"Deterministic Cell/Row Resolver + Formula Guard"| S["Google Sheets Client (src/sheets_client.py)"]
    S <--> G["Multi-Tab Google Sheet + _Bot_Log"]
    O -->|"Privacy-Safe Receipt + 1-Tap Undo"| U
```

---

## Key Engineering Highlights

1. **Full 26-Tool + Universal `RAW_BATCH_UPDATE` Google Sheets Control**
   - **Tabs:** `CREATE_TAB`, `RENAME_TAB`, `DUPLICATE_TAB`, `DELETE_TAB`, `SET_TAB_COLOR`
   - **Rows & Columns:** `APPEND_ROW`, `INSERT_ROW` (above/below any row), `MOVE_ROW` (`moveDimension`), `DELETE_ROW`, `SORT_TAB`, `ADD_COLUMN`, `DELETE_COLUMN`, `RESIZE_DIMENSION` (auto-fit or exact pixels)
   - **Cells & Ranges:** `APPEND_TO_CELL`, `REMOVE_ITEM`, `UPDATE_CELL` (absolute, deterministic delta, or formula), `CLEAR_CELL`, `WRITE_RANGE` (2D tables), `CLEAR_RANGE`, `FIND_REPLACE`, `ADD_DROPDOWN`
   - **Formatting & Layout:** `FORMAT_RANGE` (bold, italic, underline, strikethrough, fill/text colors, font family/size, H/V alignment, wrap, borders, INR/percent/date number formats), `FREEZE_PANES`, `MERGE_CELLS`, `UNMERGE_CELLS`
   - **Universal Escape Hatch:** `RAW_BATCH_UPDATE` executes native Google Sheets API v4 `batchUpdate` requests using live `sheetId` injection for conditional formatting, alternating row banding, filters, charts, etc.
2. **Multi-Step `ActionPlan` Execution**
   - A single natural prompt executes multiple chained tools in sequence (e.g., *"Create a Gym tab with Date, Workout, Reps and bold row 1 in green"* or *"Move Dental Checkup from Look Maxx to Health Maxx"*).
3. **Neuro-Symbolic Guardrails**
   - **Formula Guard (`FormulaProtectedError`):** Inspects raw cell formulas before every write and blocks accidental overwrites of live `SUM` / `Net Worth` / `Available Limit` cells.
   - **Deterministic Coordinate & Phonetic Resolver:** Maps `row_label × col_header`, space-insensitive tab names (`"sheet 206"` → `"Sheet206"`), and voice ASR quirks (`"Upar-minch"` → `"Ubermensch"`) in Python before execution.
   - **Deterministic Financial Math:** Relative updates (`"Spent 2500 from HDFC"`, `"Aurum card pe dhaai sau kharch hue"`) are always computed in Python, never by the LLM.
4. **Transactional Multi-Step Undo via `_Bot_Log`**
   - Every cell edit, row insertion/move/deletion, and tab creation/deletion records a snapshot in `_Bot_Log`, enabling 1-tap rollback right from the mobile UI.
5. **Privacy-First Write-Only Web UI**
   - The web chat never displays existing sheet values, balances, or query readouts — only crisp target confirmations (`Added item to Task Layout!F4 [LOG-0001]`) with a **↩ Undo** button.
6. **Resilient Multi-Model Flash Fallback & 60s Schema Cache**
   - Uses `gemini-3.1-flash-lite` (~0.99s median latency) with automatic fallback across Gemini Flash models on `429` / `503` / `504` errors, plus a 60-second live workbook schema cache invalidated on every write.

---

## Evaluation & Test Results

- **Automated Unit & HTTP Integration Suite (`pytest`):** **26 / 26 passing** (`tests/test_bot_e2e.py` + `tests/test_pwa_api.py`), covering all 26 tools, multi-step plans, Formula Guard, `_Bot_Log` Undo, tolerant Base64/JSON parsing, voice upload MIME normalization, and strict chat privacy checks.
- **15-Case Live Multi-Tab Routing Benchmark (`tests/eval_cases.md`):**
  - **Overall:** **14 / 15 passed (93.3%)**
  - **Routing accuracy on completed LLM calls:** **14 / 14 (100.0%)**
  - **Median latency:** **0.99s** (`0.00s` for deterministic `undo` fast-path)
  - Full case-by-case table & failure analysis in [`tests/eval_cases.md`](tests/eval_cases.md).

---

## Project Structure

```text
whatsapp-sheets-bot/
├── demo/
│   ├── demo.mp4                   # Live voice & text split-screen demo recording
│   └── demo_poster.png            # Demo thumbnail preview
├── src/
│   ├── static/
│   │   ├── index.html             # Zero-app Mobile Voice & Text PWA with 1-tap Undo
│   │   ├── manifest.webmanifest   # PWA manifest for "Add to Home Screen"
│   │   └── icon.svg               # Home screen app icon
│   ├── config.py                  # Environment config loader (.env)
│   ├── models.py                  # Strict Pydantic v2 26-tool ActionPlan & AuditLogEntry schemas
│   ├── sheets_client.py           # Lazy gspread client, Base64/JSON parser, Formula Guard, live schema cache
│   ├── router.py                  # Multi-step Gemini router + deterministic phonetic/coordinate resolver
│   ├── handlers.py                # Privacy-safe execution engine, multi-step orchestrator & _Bot_Log Undo
│   ├── query_engine.py            # Deterministic Python INR math & financial snapshot engine
│   ├── digest.py                  # Weekly Life-OS Digest builder
│   ├── security.py                # Optional WhatsApp phone whitelist + Twilio HMAC-SHA1 verification
│   ├── transcribe.py              # Cross-platform browser audio & .ogg -> Gemini Flash Hinglish ASR
│   └── main.py                    # FastAPI server (/, /api/voice, /api/message, /api/undo, /health)
├── tests/
│   ├── test_bot_e2e.py            # 21 core routing, full toolkit, formula guard, undo & privacy tests
│   ├── test_pwa_api.py            # 5 FastAPI PWA HTTP & voice upload integration tests
│   ├── run_eval_benchmark.py      # Reproducible 15-case live Gemini benchmark runner
│   └── eval_cases.md              # Logged 15-case accuracy & latency report
├── requirements.txt               # Python dependencies
├── render.yaml                    # One-click Render free-tier deployment blueprint
└── .env.example                   # Environment variable template
```

---

## Quick Start (100% Free Forever)

### 1. Local Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```
Add your `GOOGLE_SHEET_ID`, `GEMINI_API_KEY`, and place your Google Service Account key at `credentials/service_account.json` (and share your Google Sheet with the service account's `client_email` as **Editor**).

```bash
# Run automated tests
pytest -v

# Start local server
uvicorn src.main:app --reload --port 8000
```

### 2. Deploy 24/7 Free on Render
1. Fork/push this repo to GitHub (`.env` and `credentials/` are gitignored).
2. On [render.com](https://render.com), click **New → Blueprint** and select the repo (`render.yaml` configures everything automatically).
3. Encode your service account JSON as a single Base64 line so web forms never mangle line breaks:
   ```bash
   base64 -i credentials/service_account.json | tr -d '\n' | pbcopy
   ```
4. Set `GOOGLE_SHEET_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON` (paste Base64), and `GEMINI_API_KEY` in Render.
5. Open `https://<your-app>.onrender.com` in Safari (iPhone) or Chrome (Android) and tap **Add to Home Screen**.

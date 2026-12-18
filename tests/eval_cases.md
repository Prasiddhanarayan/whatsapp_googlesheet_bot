# 15-Case Multi-Tab WhatsApp Routing Stress Test (Step 3.20)

Run these 15 messages (mix of WhatsApp text & Hinglish voice notes) once your Gemini API key, Google Service Account, and Twilio Sandbox are connected. Log actual results in the `Status` column for your portfolio README.

| # | Input (WhatsApp Text / Voice Note) | Expected Tab & Target | Expected Intent | Verification Criteria | Status |
|---|---|---|---|---|---|
| 1 | "Add book dentist appointment to Look Maxx irregular tasks" | `Task Layout!F4` | `APPEND_TO_CELL` | Newline item appended; existing items preserved; `_Bot_Log` written | Pending |
| 2 | "Health Maxx regular tasks mein 5km morning run add kar do" (Hinglish voice) | `Task Layout!E3` | `APPEND_TO_CELL` | Clean transcription + appended to `E3` | Pending |
| 3 | "Add read Naval almanack to Ubermensch December goal" | `Task Layout!D6` | `APPEND_TO_CELL` | Appended cleanly under Ubermensch Dec End Goal | Pending |
| 4 | "Done with Get Pen drive delivered from airport" | `Task Layout!F7` | `REMOVE_ITEM` | Removes matching line cleanly; other items untouched | Pending |
| 5 | "HDFC account balance is now 3.5 lakh" | `Money Mgmg + Audit!B6` | `UPDATE_CELL` | Updates `B6` to `350000`; `B18` & `B26` auto-recalculate | Pending |
| 6 | "Spent 2500 from HDFC" | `Money Mgmg + Audit!B6` | `UPDATE_CELL` (delta `-2500`) | Deterministic Python subtraction; formula cells untouched | Pending |
| 7 | "Aurum card pe dhaai sau kharch hue" (Hinglish voice) | `Money Mgmg + Audit!B10` | `UPDATE_CELL` (delta `-250`) | Resolves "dhaai sau" = 250; updates `B10`; `C10` limit updates via formula | Pending |
| 8 | "Set my Net Worth to 12 lakh" | `Money Mgmg + Audit!B26` | Formula Guard Block | Refuses to overwrite `=B24+B23+B22+B18` and explains safely | Pending |
| 9 | "Add therapy note: stay calm under pressure" | `Therapy` | `APPEND_ROW` / `APPEND_TO_CELL` | Added cleanly to Therapy tab | Pending |
| 10 | "Add Thalassa sunset booking to Goa Plan" | `Goa Plan` | `APPEND_TO_CELL` / `APPEND_ROW` | Added cleanly to Goa Plan tab | Pending |
| 11 | "What is my net worth and available credit limit?" | `Money Mgmg + Audit` | `QUERY` | Exact deterministic Python math matching `B26` and `C18` | Pending |
| 12 | "Show all my Wealth Maxx live tasks" | `Task Layout` | `QUERY` | Lists exact regular + irregular tasks for Wealth Maxx | Pending |
| 13 | "Add buy winter jacket" -> follow-up: "Look Maxx irregular" | `Task Layout!F4` | `CLARIFY` -> `APPEND_TO_CELL` | Asks 1 short question; follow-up saves to `F4` | Pending |
| 14 | "undo" (right after a write) | `_Bot_Log` latest | `UNDO_LAST` | Restores previous cell value or deletes appended row; marks `Reverted=TRUE` | Pending |
| 15 | Test message from an unauthorized phone number | Security Gate | Blocked | Rejected with polite unauthorized message; zero sheet reads/writes | Pending |

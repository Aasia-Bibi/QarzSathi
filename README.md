# QarzSaathi — Har Hisaab Ka Saathi

WhatsApp-native AI assistant that converts informal financial data into an
explainable Trust Score, matches unbanked Pakistanis to real microfinance
schemes, and protects them from exploitative informal lending.

Built for **Bano Qabil AI Hackathon 2026** — Financial Inclusion Track.

---

## ⚠️ Build Environment Note (read this first)

This project was built in a sandboxed dev environment with restricted
network access — **Alibaba Cloud (Qwen/OCR) and Twilio APIs are not
reachable from that sandbox.** To keep every module genuinely testable
end-to-end anyway, two functional stand-ins were used:

| Production dependency | Stand-in used here | Why |
|---|---|---|
| Alibaba Cloud Qwen | Anthropic Claude API | Both are LLMs behind a simple `messages` call — swap point isolated in one method |
| Alibaba Cloud OCR | Tesseract OCR (real, installed, actually tested) | Tesseract is genuinely present in this sandbox; Alibaba OCR is expected to perform meaningfully better on Urdu handwriting specifically |
| Twilio WhatsApp | Flask webhook, logic fully tested via simulated conversation | Twilio's API domain isn't reachable here; webhook code is complete and production-shaped |

**Every swap point is isolated to a single method**, clearly marked in
each file with a `SWAP POINT` comment. Dropping in real API keys for
Alibaba Cloud Qwen/OCR and Twilio requires editing only those methods —
no architectural changes.

Everything else — Trust Score engine, Scheme Matching engine, Fair Deal
Check rule layer, database, FastAPI backend, React dashboard — was built
and **actually run and tested** in this environment, not just written.

---

## Architecture

```
WhatsApp User
     │
     ▼
Twilio Webhook (Flask) ──────────┐
     │                            │
     ▼                            ▼
FastAPI Backend ◄───────── React Dashboard (judge/demo view)
     │
     ├── OCR Pipeline (Tesseract → swap to Alibaba OCR)
     ├── Trust Score Engine (rule-weighted, explainable)
     ├── Scheme Matching Engine (Akhuwat/NRSP curated data)
     ├── Fair Deal Check (rule layer + LLM explanation layer)
     └── SQLite Database (users, transactions, scores, matches)
```

### Design principle: two-layer safety on Fair Deal Check
The Fair Deal Check never depends solely on an LLM call succeeding. A
deterministic rule-based verdict (implied interest rate vs. benchmark,
crop-tying flags) always runs first; the LLM only adds natural-language
phrasing on top. If the LLM call fails, the user still gets a correct,
safe verdict — this was tested by running with `use_llm=True` and no API
key present, which correctly degrades to the rule-based explanation.

### Design principle: explainability over black-box accuracy
Every Trust Score component (payment regularity, income consistency,
transaction frequency, data completeness) is individually visible with
its raw value, weight, and a plain-language reason — never just a
single opaque number.

### Design principle: explicit cold-start handling
A user with zero documents still gets a provisional score from simple
conversational questions (income estimate, years of experience), but
it's capped low and clearly flagged `is_cold_start: true` / low
confidence — never silently presented as equivalent to a data-backed
score.

---

## Project Structure

```
qarzsaathi/
├── backend/
│   ├── scoring/            # Trust Score engine (tested, zero deps)
│   ├── matching/            # Scheme matching engine (tested, zero deps)
│   ├── fair_deal_check/     # Exploitative deal detection (rule + LLM layers)
│   ├── ocr_integration/     # Tesseract OCR pipeline (swap-ready for Alibaba)
│   ├── whatsapp/            # Twilio webhook (delegates to shared conversation engine)
│   ├── core/                # Shared conversation engine (state machine)
│   ├── database/            # SQLite schema + data access
│   ├── data/                # schemes.json — curated Akhuwat/NRSP eligibility data
│   └── api/main.py          # FastAPI orchestration layer (the glue)
├── dashboard/
│   ├── index.html           # React judge-facing dashboard (CDN React, no build step)
│   ├── chat.html            # WhatsApp-style browser chat (vanilla JS, no build step)
│   └── landing.html         # Public demo landing page
├── sample_data/
│   └── sample_utility_bill.png   # Real test image used for OCR pipeline testing
├── Dockerfile               # Production container
├── render.yaml              # One-click Render.com deploy config
├── requirements.txt         # Python dependencies
└── README.md
```

---

## How to Run

### 1. Backend API
```bash
cd backend/api
pip install fastapi uvicorn python-multipart pytesseract pillow requests
uvicorn main:app --reload --port 8000
```
Visit `http://localhost:8000/health` — should return `{"status": "ok"}`.  
Visit `http://localhost:8000/` — redirects to the public demo landing page (`/dashboard/landing.html`).

### 2. Dashboard
```bash
cd dashboard
python3 -m http.server 5500
```
Open `http://localhost:5500/index.html` in a browser (backend must be running).

### 2b. Chat Interface
`dashboard/chat.html` is a WhatsApp-style browser chat for end-users to interact with QarzSaathi without Twilio.
Serve it the same way: `python -m http.server 5500` from the `dashboard/` directory, then open `http://localhost:5500/chat.html`.
Do not open the file directly by double-clicking — the browser blocks API calls from `file://` origins.

### 3. WhatsApp Webhook (requires real Twilio credentials to go live)
```bash
cd backend/whatsapp
pip install flask twilio requests
export TWILIO_ACCOUNT_SID="your_sid"
export TWILIO_AUTH_TOKEN="your_token"
export QARZSAATHI_API_BASE="http://localhost:8000"
python3 whatsapp_webhook.py
```
Point your Twilio WhatsApp Sandbox webhook URL to `POST /webhook` on this
server's public address (use ngrok or similar for local testing).

### 4. Swap in real Alibaba Cloud / Qwen credentials
- **Qwen**: edit `backend/fair_deal_check/fair_deal_check.py`, method `_call_llm()`
- **Alibaba OCR**: edit `backend/ocr_integration/ocr_pipeline.py`, method `_extract_raw_text()`

---

## What Was Actually Tested (not just written)

- ✅ Trust Score engine: 3 scenarios (strong farmer pattern, weak vendor pattern, cold-start) — scored 83, 47, 18 respectively, correctly differentiated
- ✅ Scheme Matching engine: real eligibility logic against Akhuwat/NRSP data, including near-miss reasoning
- ✅ Fair Deal Check: exploitative case (120% implied rate, crop-tied) correctly flagged; fair case (12% implied rate) correctly passed
- ✅ OCR pipeline: real Tesseract OCR run on a generated sample utility bill image — extracted amounts (Rs 2100, Rs 1950) and dates correctly after a date-format bug was found and fixed mid-build
- ✅ Full HTTP API: user creation → document upload → OCR → transaction storage → score computation → scheme matching, all verified via live curl requests against a running server
- ✅ WhatsApp conversation logic: full onboarding-to-score conversation simulated end-to-end against the live backend

## Dataset, Model & Explainability

QarzSaathi is intentionally **not** a black-box ML model trained on a large
labelled dataset. For a hackathon targeting low-literacy, financially excluded
users, explainability and trust matter more than a complex model:

- **Trust Score engine**: rule-based. It scores payment regularity, income
  consistency, transaction frequency, and data completeness with visible weights
  and plain-language reasons. Every score can be traced back to the inputs.
- **Fair Deal Check**: a deterministic rule layer runs first (implied APR vs.
  benchmark, crop-tying flags). An optional LLM layer only adds natural-language
  phrasing; if the LLM fails, the rule-based verdict still works.
- **OCR**: Tesseract OCR is used as a functional stand-in for Alibaba Cloud OCR
  because Alibaba's API is not reachable from the build sandbox. Only the
  `_extract_raw_text()` method needs to change to swap providers.
- **Schemes**: a small curated JSON file (`backend/data/schemes.json`) with real
  Akhuwat/NRSP-style eligibility rules, not a generic scraped list.

This design is production-valid for an MVP, but a live deployment can later add
ML on top of the rule layer once enough labelled repayment data is collected.

## Database & Data Security

All user state is persisted in **SQLite** (`backend/database/qarzsaathi.db`):

- `users` — profile (occupation, age, region, gender)
- `transactions` — structured entries from OCR or self-report
- `trust_scores` — every score snapshot with full breakdown
- `scheme_matches` — which schemes were shown and why
- `fair_deal_checks` — lender-term evaluations

**Important (hackathon honesty):** encryption-at-rest, field-level encryption,
and full access-control are **not implemented**. The database is created locally
at runtime and is not committed to git. Do not upload real user data or deploy
publicly without first adding encryption and compliance review.

## Language & Target Audience

The chatbot speaks **Roman Urdu** (Urdu written in English letters) with simple
numbers and options. This is deliberate: many low-literacy Pakistanis can read
basic Roman Urdu on WhatsApp even if they struggle with Urdu script or long
English sentences. The judge dashboard is in English for hackathon judges.

## Real Photo Acceptance

Yes — the OCR pipeline accepts real photos of:

- Handwritten khata / ledger pages
- Utility bills
- Mandi / market receipts
- Mobile recharge history screenshots

**Current limitation:** the Tesseract stand-in works reliably on printed/typed
documents. Handwritten Urdu will get lower confidence and ask the user for a
better photo until the Alibaba Cloud OCR swap is made.

## Deploy a Public Demo

The project is containerized and includes a one-click Render config:

```bash
# Option 1: Docker
docker build -t qarzsaathi .
docker run -p 8000:8000 -e ANTHROPIC_API_KEY=optional_key qarzsaathi
# Open http://localhost:8000

# Option 2: Render.com
# 1. Push this repo to GitHub
# 2. In Render, New Web Service → Connect repo → select "Docker"
# 3. Render reads render.yaml and gives you a public URL like https://qarzsaathi.onrender.com
# 4. Share that URL — visitors land on the chat demo automatically
```

**Note for the judge dashboard:** `dashboard/index.html` auto-detects the API
base the same way `chat.html` does — it uses `http://localhost:8000` during local
development and falls back to the current origin when deployed. If you ever serve
the dashboard from a different host than the API, set
`window.QARZSAATHI_API_BASE = "https://your-api-url"` before the dashboard script
runs.

## Known Gaps / Next Steps (be upfront with judges about these)

1. **Data privacy**: no encryption-at-rest implemented for the hackathon
   build; production version needs this before handling real user data.
2. **Fraud detection**: currently no duplicate-image or inconsistency
   detection — noted as a real limitation, not silently ignored.
3. **In-memory WhatsApp session state**: fine for a demo, needs a
   Redis/DB-backed store before multi-instance production deployment.
4. **Scheme database**: only 4 sample schemes; real deployment needs a
   maintained, larger dataset with live eligibility rule updates.
5. **Regulatory**: no SBP/SECP compliance review has been done — flagged
   as a pre-launch requirement, not addressed in this hackathon build.

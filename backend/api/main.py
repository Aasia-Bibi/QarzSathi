"""
QarzSaathi Backend API
--------------------------
Orchestration layer connecting: OCR pipeline -> Trust Score engine ->
Scheme Matching engine -> Fair Deal Check -> Database.

This is the layer the WhatsApp webhook (Twilio) calls into, and the
layer the React dashboard reads from. Run with:
    uvicorn main:app --reload --port 8000
"""

import sys
import os
import json
import shutil
import tempfile

sys.path.append(os.path.join(os.path.dirname(__file__), "..", "scoring"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "matching"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "fair_deal_check"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "ocr_integration"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "database"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "core"))

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, FileResponse
from pydantic import BaseModel
from dataclasses import asdict
from typing import Optional
import base64
import os

from trust_score_engine import TrustScoreEngine, Transaction as ScoreTransaction
from scheme_matcher import SchemeMatcher, UserProfile
from fair_deal_check import FairDealChecker, LenderTerms
from ocr_pipeline import OCRPipeline
from conversation_engine import handle_conversation_turn
import db as database

app = FastAPI(title="QarzSaathi API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tightened in production
    allow_methods=["*"],
    allow_headers=["*"],
)

database.init_db()
score_engine = TrustScoreEngine()
matcher = SchemeMatcher()
fair_deal_checker = FairDealChecker(use_llm=True)
ocr_pipeline = OCRPipeline()


# ---------------------------------------------------------------------------
# Static UI (dashboard + chat + landing page)
# ---------------------------------------------------------------------------

@app.get("/")
def root():
    """Redirect root to the public demo landing page."""
    return RedirectResponse(url="/dashboard/landing.html")


# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------

class UserProfileIn(BaseModel):
    user_id: str
    occupation: str
    age: int
    gender: str = ""
    region: str = "nationwide"


class TransactionIn(BaseModel):
    date: str
    amount: float
    type: str
    source: str
    counterparty: str = ""


class ComputeScoreIn(BaseModel):
    user_id: str
    self_reported_income: Optional[float] = None
    self_reported_years: Optional[float] = None


class MatchSchemesIn(BaseModel):
    user_id: str
    loan_amount_needed: float
    loan_purpose: str = ""


class FairDealIn(BaseModel):
    user_id: str
    principal_amount: float
    total_repayment_amount: float
    repayment_period_months: float
    crop_tied: bool = False
    forces_sale_to_lender: bool = False
    description_raw: str = ""


class ChatMessageIn(BaseModel):
    session_id: str
    message: str
    image_base64: Optional[str] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok", "service": "QarzSaathi API"}


@app.post("/users")
def create_or_update_user(profile: UserProfileIn):
    database.upsert_user(profile.user_id, profile.occupation, profile.age, profile.gender, profile.region)
    return {"status": "saved", "user_id": profile.user_id}


@app.post("/users/{user_id}/transactions")
def add_transaction(user_id: str, tx: TransactionIn):
    database.add_transaction(user_id, tx.date, tx.amount, tx.type, tx.source, tx.counterparty)
    return {"status": "added"}


@app.post("/users/{user_id}/upload-document")
async def upload_document(user_id: str, source_type: str = Form(...), file: UploadFile = File(...)):
    """User sends a photo (khata/bill/receipt) - OCR extracts + structures it,
    and results are stored as transactions (pending confirmation if low confidence)."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name

    try:
        result = ocr_pipeline.process_image(tmp_path, source_type=source_type)
        for entry in result.structured_entries:
            database.add_transaction(
                user_id, entry.get("date") or "", entry["amount"], "credit",
                source_type, ocr_confidence=result.confidence,
            )
        return {
            "confidence": result.confidence,
            "needs_user_confirmation": result.needs_user_confirmation,
            "entries_extracted": len(result.structured_entries),
            "structured_entries": result.structured_entries,
            "raw_text_preview": result.raw_text[:200],
        }
    finally:
        os.unlink(tmp_path)


@app.post("/users/{user_id}/compute-score")
def compute_score(user_id: str, body: ComputeScoreIn):
    from datetime import datetime as _dt

    txs = database.get_transactions(user_id)
    score_transactions = []
    for t in txs:
        if not t["date"]:
            continue
        try:
            _dt.fromisoformat(t["date"])  # validates ISO format before it reaches the engine
        except ValueError:
            continue  # skip malformed dates rather than crashing the whole score computation
        score_transactions.append(
            ScoreTransaction(date=t["date"], amount=t["amount"], type=t["type"], source=t["source"])
        )

    self_reported = None
    if body.self_reported_income is not None:
        self_reported = {
            "monthly_income_estimate": body.self_reported_income,
            "years_in_occupation": body.self_reported_years or 0,
        }

    result = score_engine.compute_score(score_transactions, self_reported=self_reported)

    breakdown_serializable = [asdict(b) for b in result.breakdown]
    score_id = database.save_trust_score(
        user_id, result.score, result.confidence_band, result.is_cold_start, breakdown_serializable
    )

    return {
        "score_id": score_id,
        "score": result.score,
        "confidence_band": result.confidence_band,
        "confidence_note_ur": result.confidence_note_ur,
        "is_cold_start": result.is_cold_start,
        "data_sources_used": result.data_sources_used,
        "breakdown": breakdown_serializable,
    }


@app.post("/users/{user_id}/match-schemes")
def match_schemes(user_id: str, body: MatchSchemesIn):
    with database.get_connection() as conn:
        user_row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    if not user_row:
        raise HTTPException(status_code=404, detail="User not found - create profile first")

    latest_score = database.get_latest_trust_score(user_id)
    if not latest_score:
        raise HTTPException(status_code=400, detail="No trust score computed yet - call compute-score first")

    profile = UserProfile(
        occupation=user_row["occupation"], age=user_row["age"],
        loan_amount_needed=body.loan_amount_needed, loan_purpose=body.loan_purpose,
        gender=user_row["gender"] or "", region=user_row["region"] or "nationwide",
    )
    matches = matcher.find_matches(latest_score["score"], profile)

    for m in matches:
        database.save_scheme_match(
            user_id, latest_score["id"], m.scheme_id, m.name, m.is_eligible, m.match_reasons, m.unmet_criteria
        )

    return {"matches": [asdict(m) for m in matches]}


@app.post("/users/{user_id}/fair-deal-check")
def fair_deal_check(user_id: str, body: FairDealIn):
    terms = LenderTerms(
        principal_amount=body.principal_amount,
        total_repayment_amount=body.total_repayment_amount,
        repayment_period_months=body.repayment_period_months,
        crop_tied=body.crop_tied,
        forces_sale_to_lender=body.forces_sale_to_lender,
        description_raw=body.description_raw,
    )
    verdict = fair_deal_checker.evaluate(terms)

    database.save_fair_deal_check(
        user_id, body.principal_amount, body.total_repayment_amount, body.repayment_period_months,
        body.crop_tied, body.forces_sale_to_lender, verdict.verdict, verdict.implied_annual_rate_pct,
    )

    return asdict(verdict)


@app.get("/dashboard/users-summary")
def dashboard_users_summary():
    return {"users": database.get_all_users_summary()}


@app.get("/dashboard/schemes")
def dashboard_schemes():
    return {"schemes": matcher.schemes}


@app.post("/chat/message")
def chat_message(body: ChatMessageIn):
    image_bytes = None
    if body.image_base64:
        image_bytes = base64.b64decode(body.image_base64)
    return handle_conversation_turn(body.session_id, body.message, image_bytes=image_bytes)


# ---------------------------------------------------------------------------
# Static UI (dashboard + chat + landing page)
# Serve the dashboard folder at /dashboard so the chat UI and judge dashboard
# are available from the same origin as the API when deployed.
# IMPORTANT: mount this AFTER all API routes so /dashboard/* API endpoints
# (e.g. /dashboard/users-summary) are not shadowed by StaticFiles.
# ---------------------------------------------------------------------------
DASHBOARD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "dashboard")
app.mount("/dashboard", StaticFiles(directory=DASHBOARD_DIR), name="dashboard")

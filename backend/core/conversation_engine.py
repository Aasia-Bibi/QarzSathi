"""
QarzSaathi Conversation Engine
-----------------------------------
Shared conversational state machine used by both the WhatsApp webhook
(Twilio) and the browser-based chat interface. Calls Trust Score, Scheme
Matcher, Fair Deal Check, OCR, and database modules directly as Python
objects — never via self-referential HTTP calls.
"""

import os
import sys
import re
import shutil
import tempfile
from dataclasses import asdict
from datetime import datetime

# ---------------------------------------------------------------------------
# Path setup — same pattern as backend/api/main.py so sibling modules resolve
# regardless of which caller (Flask webhook or FastAPI) imports this file.
# ---------------------------------------------------------------------------
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.join(_CORE_DIR, "..")
for _rel in ("scoring", "matching", "fair_deal_check", "ocr_integration", "database"):
    _p = os.path.normpath(os.path.join(_BACKEND_DIR, _rel))
    if _p not in sys.path:
        sys.path.append(_p)

from trust_score_engine import TrustScoreEngine, Transaction as ScoreTransaction
from scheme_matcher import SchemeMatcher, UserProfile
from fair_deal_check import FairDealChecker, LenderTerms
from ocr_pipeline import OCRPipeline
import db as database

# ---------------------------------------------------------------------------
# Singletons — one per process, shared across all chat sessions
# ---------------------------------------------------------------------------
database.init_db()
score_engine = TrustScoreEngine()
matcher = SchemeMatcher()
fair_deal_checker = FairDealChecker(use_llm=True)
ocr_pipeline = OCRPipeline()

# ---------------------------------------------------------------------------
# In-memory conversation state (see whatsapp_webhook.py for same limitation)
# ---------------------------------------------------------------------------
SESSION_STATE = {}

STATE_NEW = "new"
STATE_ASK_OCCUPATION = "ask_occupation"
STATE_ASK_AGE = "ask_age"
STATE_ASK_NEED = "ask_loan_need"
STATE_COLLECTING_DATA = "collecting_data"
STATE_MENU = "menu"
STATE_FAIR_DEAL_FLOW = "fair_deal_flow"


def _get_session(session_id: str) -> dict:
    if session_id not in SESSION_STATE:
        SESSION_STATE[session_id] = {"state": STATE_NEW, "profile": {}}
    return SESSION_STATE[session_id]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def handle_conversation_turn(session_id: str, message: str, image_bytes: bytes = None) -> dict:
    """
    Drive one turn of the conversation state machine.

    Returns a dict with at minimum:
        reply       — plain text for the user
        reply_type  — one of "text", "score_result", "scheme_match",
                      "fair_deal_verdict", "ocr_result"
    Additional keys are included for structured reply types.
    """
    session = _get_session(session_id)
    state = session["state"]
    body = (message or "").strip()
    body_lower = body.lower()

    # -------- New user: greet and ask occupation --------
    if state == STATE_NEW:
        session["state"] = STATE_ASK_OCCUPATION
        return _text(
            "Assalam-o-Alaikum! Main QarzSaathi hoon 🌱\n"
            "Aapki madad karunga apna Trust Score banane aur sahi loan scheme dhoondne mein.\n\n"
            "Pehle ye batayein - aap kya karte hain?\n"
            "1. Kisan (Farmer)\n"
            "2. Dukaan/Thela (Vendor)\n"
            "3. Ghar se kaam (Home-based entrepreneur)"
        )

    # -------- Occupation --------
    if state == STATE_ASK_OCCUPATION:
        occ_map = {"1": "farmer", "2": "vendor", "3": "home_based_entrepreneur"}
        occupation = occ_map.get(body)
        if not occupation:
            return _text("Maaf kijiye, sirf 1, 2, ya 3 likhein.")
        session["profile"]["occupation"] = occupation
        session["state"] = STATE_ASK_AGE
        return _text("Shukriya! Ab apni age batayein (sirf number likhein, jaise 35):")

    # -------- Age --------
    if state == STATE_ASK_AGE:
        if not body.isdigit():
            return _text("Sirf number likhein, jaise 35.")
        session["profile"]["age"] = int(body)
        session["state"] = STATE_ASK_NEED
        database.upsert_user(
            session_id,
            session["profile"]["occupation"],
            session["profile"]["age"],
        )
        return _text(
            "Theek hai. Ab apna khata (ledger), utility bill, ya mandi receipt ki photo bhejein - "
            "jo bhi aapke paas ho. Jitna zyada data utna behtar Trust Score banega.\n\n"
            "Agar aapke paas koi photo nahi hai, to 'skip' likh dein."
        )

    # -------- Waiting for document or skip --------
    if state == STATE_ASK_NEED:
        if body_lower == "skip":
            session["state"] = STATE_MENU
            return _text(_build_menu())
        if image_bytes:
            result = _process_image(session_id, image_bytes, "khata")
            session["state"] = STATE_MENU
            return result
        return _text("Photo bhejein ya 'skip' likhein agar koi data nahi hai.")

    # -------- Menu / collecting more data --------
    if state in (STATE_COLLECTING_DATA, STATE_MENU):
        if image_bytes:
            return _process_image(session_id, image_bytes, "khata")
        if body_lower in ("score", "1"):
            return _compute_score(session_id)
        if body_lower in ("schemes", "2"):
            return _match_schemes(session_id)
        if body_lower in ("fair deal", "3", "deal check"):
            session["state"] = STATE_FAIR_DEAL_FLOW
            return _text(
                "Fair Deal Check 🔍\n"
                "Mujhe batayein: kitna paisa liya, kitna wapas karna hai, kitne mahine mein, "
                "aur kya crop bechna zaroori hai lender ko?\n"
                "Example: '20000 liye, 32000 wapas, 6 mahine, crop tied haan'"
            )
        session["state"] = STATE_MENU
        return _text(_build_menu())

    # -------- Fair deal flow --------
    if state == STATE_FAIR_DEAL_FLOW:
        session["state"] = STATE_MENU
        return _fair_deal_check(session_id, body)

    session["state"] = STATE_MENU
    return _text(_build_menu())


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _text(msg: str) -> dict:
    return {"reply": msg, "reply_type": "text"}


def _build_menu() -> str:
    return (
        "Ab aap ye kar sakte hain:\n"
        "1. Trust Score dekhein\n"
        "2. Eligible loan schemes dekhein\n"
        "3. Fair Deal Check (lender ke terms check karein)\n"
        "Ya koi aur photo bhej dein taake score behtar ho."
    )


def _process_image(session_id: str, image_bytes: bytes, source_type: str) -> dict:
    suffix = ".jpg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(image_bytes)
        tmp_path = tmp.name
    try:
        result = ocr_pipeline.process_image(tmp_path, source_type=source_type)
        for entry in result.structured_entries:
            database.add_transaction(
                session_id, entry.get("date") or "", entry["amount"], "credit",
                source_type, ocr_confidence=result.confidence,
            )
        entries = len(result.structured_entries)
        if result.needs_user_confirmation:
            reply = (
                "Photo mil gayi lekin thori si unclear hai. Behtar roshni mein dobara photo bhej sakte hain, "
                "ya 'skip' likh kar aage barhein."
            )
        else:
            reply = (
                f"✅ Photo se {entries} entries mil gayi hain.\n"
                "Ek aur document bhej sakte hain, ya 'score' likh kar apna Trust Score dekhein."
            )
        return {
            "reply": reply,
            "reply_type": "ocr_result",
            "confidence": result.confidence,
            "entries_extracted": entries,
            "structured_entries": result.structured_entries,
            "needs_user_confirmation": result.needs_user_confirmation,
        }
    finally:
        os.unlink(tmp_path)


def _compute_score(session_id: str) -> dict:
    txs = database.get_transactions(session_id)
    score_transactions = []
    for t in txs:
        if not t["date"]:
            continue
        try:
            datetime.fromisoformat(t["date"])
        except ValueError:
            continue
        score_transactions.append(
            ScoreTransaction(date=t["date"], amount=t["amount"], type=t["type"], source=t["source"])
        )

    session = _get_session(session_id)
    self_reported = None
    if "occupation" in session["profile"]:
        self_reported = {
            "monthly_income_estimate": 25000,
            "years_in_occupation": max(1, session["profile"].get("age", 25) - 20),
        }

    result = score_engine.compute_score(score_transactions, self_reported=self_reported)
    breakdown_serializable = [asdict(b) for b in result.breakdown]
    score_id = database.save_trust_score(
        session_id, result.score, result.confidence_band, result.is_cold_start, breakdown_serializable
    )

    lines = [f"📊 Aapka Trust Score: {result.score}/100 (confidence: {result.confidence_band})",
             result.confidence_note_ur, ""]
    for b in breakdown_serializable:
        lines.append(f"- {b['explanation_ur']}")
    lines.append("\n'schemes' likhein eligible loan options dekhne ke liye.")

    return {
        "reply": "\n".join(lines),
        "reply_type": "score_result",
        "score_id": score_id,
        "score": result.score,
        "confidence_band": result.confidence_band,
        "is_cold_start": result.is_cold_start,
        "breakdown": breakdown_serializable,
    }


def _match_schemes(session_id: str) -> dict:
    with database.get_connection() as conn:
        user_row = conn.execute("SELECT * FROM users WHERE user_id=?", (session_id,)).fetchone()
    if not user_row:
        return _text("Pehle apna profile banayein (occupation aur age batayein).")

    latest_score = database.get_latest_trust_score(session_id)
    if not latest_score:
        return _text("Pehle 'score' likhein apna Trust Score banane ke liye.")

    profile = UserProfile(
        occupation=user_row["occupation"], age=user_row["age"],
        loan_amount_needed=30000, loan_purpose="",
        gender=user_row["gender"] or "", region=user_row["region"] or "nationwide",
    )
    matches = matcher.find_matches(latest_score["score"], profile)
    for m in matches:
        database.save_scheme_match(
            session_id, latest_score["id"], m.scheme_id, m.name,
            m.is_eligible, m.match_reasons, m.unmet_criteria,
        )

    eligible = [asdict(m) for m in matches if m.is_eligible]
    near_miss = [asdict(m) for m in matches if not m.is_eligible]

    if not eligible:
        reply = "Abhi koi scheme match nahi hui. Aur data share karein taake score behtar ho."
    else:
        lines = ["✅ Aapke liye eligible schemes:\n"]
        for m in eligible:
            lines.append(f"• {m['name']} ({m['institution']})")
        reply = "\n".join(lines)

    return {
        "reply": reply,
        "reply_type": "scheme_match",
        "eligible": eligible,
        "near_miss": near_miss,
    }


def _fair_deal_check(session_id: str, text: str) -> dict:
    numbers = re.findall(r'\d+', text)
    crop_tied = "crop" in text.lower() and ("haan" in text.lower() or "yes" in text.lower())

    if len(numbers) < 3:
        return _text("Thori confusion hui. Format: '20000 liye, 32000 wapas, 6 mahine'")

    principal, total_repay, months = float(numbers[0]), float(numbers[1]), float(numbers[2])
    terms = LenderTerms(
        principal_amount=principal,
        total_repayment_amount=total_repay,
        repayment_period_months=months,
        crop_tied=crop_tied,
        forces_sale_to_lender=crop_tied,
        description_raw=text,
    )
    verdict = fair_deal_checker.evaluate(terms)

    database.save_fair_deal_check(
        session_id, principal, total_repay, months,
        crop_tied, crop_tied, verdict.verdict, verdict.implied_annual_rate_pct,
    )

    reply = f"{verdict.plain_language_explanation_ur}\n\n{verdict.fair_alternative_note_ur}"
    return {
        "reply": reply,
        "reply_type": "fair_deal_verdict",
        "verdict": verdict.verdict,
        "implied_annual_rate_pct": verdict.implied_annual_rate_pct,
        "flags": verdict.flags,
    }

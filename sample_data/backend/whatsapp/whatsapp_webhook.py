"""
QarzSaathi WhatsApp Webhook (Twilio)
----------------------------------------
Receives incoming WhatsApp messages/media via Twilio, drives a simple
conversational state machine, and calls the QarzSaathi backend API
(main.py) for OCR, scoring, matching, and Fair Deal Check.

IMPORTANT - SANDBOX LIMITATION:
This module cannot be LIVE-tested in this build environment because
Twilio's API domain is not reachable from this sandbox's network
allowlist. The code below is complete and production-shaped; to go
live you only need to:
  1. `pip install twilio`
  2. Set TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WHATSAPP_NUMBER
  3. Deploy this Flask app somewhere reachable, and point the Twilio
     WhatsApp Sandbox (or approved number) webhook URL at POST /webhook

Conversational state is stored in-memory per user for MVP simplicity;
swap SESSION_STATE for a Redis/DB-backed store before production use
(in-memory state will not survive a server restart or scale past one
process, which is fine for a hackathon demo, not for production).
"""

import os
import requests
from flask import Flask, request

try:
    from twilio.twiml.messaging_response import MessagingResponse
    TWILIO_AVAILABLE = True
except ImportError:
    TWILIO_AVAILABLE = False

app = Flask(__name__)

BACKEND_API_BASE = os.environ.get("QARZSAATHI_API_BASE", "http://localhost:8000")

# In-memory conversation state per WhatsApp number (see docstring note above)
SESSION_STATE = {}

# Conversational states
STATE_NEW = "new"
STATE_ASK_OCCUPATION = "ask_occupation"
STATE_ASK_AGE = "ask_age"
STATE_ASK_NEED = "ask_loan_need"
STATE_COLLECTING_DATA = "collecting_data"
STATE_MENU = "menu"
STATE_FAIR_DEAL_FLOW = "fair_deal_flow"


def get_session(user_id: str) -> dict:
    if user_id not in SESSION_STATE:
        SESSION_STATE[user_id] = {"state": STATE_NEW, "profile": {}}
    return SESSION_STATE[user_id]


@app.route("/webhook", methods=["POST"])
def whatsapp_webhook():
    from_number = request.form.get("From", "").replace("whatsapp:", "").replace("+", "")
    body = (request.form.get("Body") or "").strip()
    num_media = int(request.form.get("NumMedia", 0))
    media_url = request.form.get("MediaUrl0") if num_media > 0 else None

    session = get_session(from_number)
    reply_text = handle_message(from_number, session, body, media_url)

    resp = MessagingResponse() if TWILIO_AVAILABLE else None
    if resp:
        resp.message(reply_text)
        return str(resp)
    return reply_text  # fallback plain text if twilio SDK not installed


def handle_message(user_id: str, session: dict, body: str, media_url: str = None) -> str:
    state = session["state"]
    body_lower = body.lower()

    # -------- Onboarding flow --------
    if state == STATE_NEW:
        session["state"] = STATE_ASK_OCCUPATION
        return (
            "Assalam-o-Alaikum! Main QarzSaathi hoon 🌱\n"
            "Aapki madad karunga apna Trust Score banane aur sahi loan scheme dhoondne mein.\n\n"
            "Pehle ye batayein - aap kya karte hain?\n"
            "1. Kisan (Farmer)\n"
            "2. Dukaan/Thela (Vendor)\n"
            "3. Ghar se kaam (Home-based entrepreneur)"
        )

    if state == STATE_ASK_OCCUPATION:
        occ_map = {"1": "farmer", "2": "vendor", "3": "home_based_entrepreneur"}
        occupation = occ_map.get(body.strip(), None)
        if not occupation:
            return "Maaf kijiye, sirf 1, 2, ya 3 likhein."
        session["profile"]["occupation"] = occupation
        session["state"] = STATE_ASK_AGE
        return "Shukriya! Ab apni age batayein (sirf number likhein, jaise 35):"

    if state == STATE_ASK_AGE:
        if not body.strip().isdigit():
            return "Sirf number likhein, jaise 35."
        session["profile"]["age"] = int(body.strip())
        session["state"] = STATE_ASK_NEED

        # Register user in backend
        try:
            requests.post(f"{BACKEND_API_BASE}/users", json={
                "user_id": user_id,
                "occupation": session["profile"]["occupation"],
                "age": session["profile"]["age"],
            }, timeout=5)
        except requests.RequestException:
            pass  # backend down shouldn't block the conversation flow

        return (
            "Theek hai. Ab apna khata (ledger), utility bill, ya mandi receipt ki photo bhejein - "
            "jo bhi aapke paas ho. Jitna zyada data utna behtar Trust Score banega.\n\n"
            "Agar aapke paas koi photo nahi hai, to 'skip' likh dein."
        )

    if state == STATE_ASK_NEED:
        if body_lower == "skip":
            session["state"] = STATE_MENU
            return build_menu_message()
        if media_url:
            return process_document_upload(user_id, media_url)
        return "Photo bhejein ya 'skip' likhein agar koi data nahi hai."

    if state == STATE_COLLECTING_DATA or state == STATE_MENU:
        if media_url:
            return process_document_upload(user_id, media_url)
        if body_lower in ("score", "1"):
            return compute_and_show_score(user_id)
        if body_lower in ("schemes", "2"):
            return show_scheme_matches(user_id)
        if body_lower in ("fair deal", "3", "deal check"):
            session["state"] = STATE_FAIR_DEAL_FLOW
            return (
                "Fair Deal Check 🔍\n"
                "Mujhe batayein: kitna paisa liya, kitna wapas karna hai, kitne mahine mein, "
                "aur kya crop bechna zaroori hai lender ko?\n"
                "Example: '20000 liye, 32000 wapas, 6 mahine, crop tied haan'"
            )
        session["state"] = STATE_MENU
        return build_menu_message()

    if state == STATE_FAIR_DEAL_FLOW:
        session["state"] = STATE_MENU
        return run_fair_deal_check_from_text(user_id, body)

    session["state"] = STATE_MENU
    return build_menu_message()


def build_menu_message() -> str:
    return (
        "Ab aap ye kar sakte hain:\n"
        "1. Trust Score dekhein\n"
        "2. Eligible loan schemes dekhein\n"
        "3. Fair Deal Check (lender ke terms check karein)\n"
        "Ya koi aur photo bhej dein taake score behtar ho."
    )


def process_document_upload(user_id: str, media_url: str) -> str:
    """Downloads media from Twilio's URL and forwards to backend OCR endpoint.
    NOTE: Twilio media URLs require HTTP Basic Auth with Account SID/Token."""
    try:
        account_sid = os.environ.get("TWILIO_ACCOUNT_SID", "")
        auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "")
        media_resp = requests.get(media_url, auth=(account_sid, auth_token), timeout=15)
        files = {"file": ("upload.jpg", media_resp.content, "image/jpeg")}
        data = {"source_type": "khata"}  # could be inferred from conversation context
        r = requests.post(f"{BACKEND_API_BASE}/users/{user_id}/upload-document",
                           files=files, data=data, timeout=20)
        result = r.json()
        if result.get("needs_user_confirmation"):
            return (
                "Photo mil gayi lekin thori si unclear hai. Behtar roshni mein dobara photo bhej sakte hain, "
                "ya 'skip' likh kar aage barhein."
            )
        entries = result.get("entries_extracted", 0)
        return (
            f"✅ Photo se {entries} entries mil gayi hain.\n"
            "Ek aur document bhej sakte hain, ya 'score' likh kar apna Trust Score dekhein."
        )
    except Exception as e:
        return f"Maaf kijiye, photo process nahi ho saki. Dobara koshish karein. ({e})"


def compute_and_show_score(user_id: str) -> str:
    try:
        r = requests.post(f"{BACKEND_API_BASE}/users/{user_id}/compute-score",
                           json={"user_id": user_id}, timeout=10)
        result = r.json()
        score = result.get("score")
        band = result.get("confidence_band")
        note = result.get("confidence_note_ur", "")
        lines = [f"📊 Aapka Trust Score: {score}/100 (confidence: {band})", note, ""]
        for b in result.get("breakdown", []):
            lines.append(f"- {b['explanation_ur']}")
        lines.append("\n'schemes' likhein eligible loan options dekhne ke liye.")
        return "\n".join(lines)
    except Exception as e:
        return f"Score nikalne mein masla hua. Dobara koshish karein. ({e})"


def show_scheme_matches(user_id: str) -> str:
    try:
        r = requests.post(f"{BACKEND_API_BASE}/users/{user_id}/match-schemes",
                           json={"user_id": user_id, "loan_amount_needed": 30000}, timeout=10)
        result = r.json()
        eligible = [m for m in result.get("matches", []) if m["is_eligible"]]
        if not eligible:
            return "Abhi koi scheme match nahi hui. Aur data share karein taake score behtar ho."
        lines = ["✅ Aapke liye eligible schemes:\n"]
        for m in eligible:
            lines.append(f"• {m['name']} ({m['institution']})")
        return "\n".join(lines)
    except Exception as e:
        return f"Schemes nikalne mein masla hua. ({e})"


def run_fair_deal_check_from_text(user_id: str, text: str) -> str:
    """MVP: very simple number extraction from free text. Production version
    would use the Qwen conversational layer for robust slot-filling."""
    import re
    numbers = re.findall(r'\d+', text)
    crop_tied = "crop" in text.lower() and ("haan" in text.lower() or "yes" in text.lower())

    if len(numbers) < 3:
        return "Thori confusion hui. Format: '20000 liye, 32000 wapas, 6 mahine'"

    principal, total_repay, months = float(numbers[0]), float(numbers[1]), float(numbers[2])
    try:
        r = requests.post(f"{BACKEND_API_BASE}/users/{user_id}/fair-deal-check", json={
            "user_id": user_id,
            "principal_amount": principal,
            "total_repayment_amount": total_repay,
            "repayment_period_months": months,
            "crop_tied": crop_tied,
            "forces_sale_to_lender": crop_tied,
            "description_raw": text,
        }, timeout=15)
        result = r.json()
        return f"{result['plain_language_explanation_ur']}\n\n{result['fair_alternative_note_ur']}"
    except Exception as e:
        return f"Deal check mein masla hua. ({e})"


if __name__ == "__main__":
    app.run(port=5000, debug=True)

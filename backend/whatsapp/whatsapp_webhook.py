"""
QarzSaathi WhatsApp Webhook (Twilio)
----------------------------------------
Receives incoming WhatsApp messages/media via Twilio and delegates to the
shared conversation engine. The ONLY Twilio-specific logic here is
downloading photo bytes from Twilio's MediaUrl0 (which requires Twilio
HTTP Basic Auth) before handing those bytes to the engine.

IMPORTANT - SANDBOX LIMITATION:
This module cannot be LIVE-tested in this build environment because
Twilio's API domain is not reachable from this sandbox's network
allowlist. The code below is complete and production-shaped; to go
live you only need to:
  1. `pip install twilio`
  2. Set TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WHATSAPP_NUMBER
  3. Deploy this Flask app somewhere reachable, and point the Twilio
     WhatsApp Sandbox (or approved number) webhook URL at POST /webhook
"""

import os
import sys
import requests
from flask import Flask, request

# Make the shared conversation engine importable from this file's location
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))

from conversation_engine import handle_conversation_turn

try:
    from twilio.twiml.messaging_response import MessagingResponse
    TWILIO_AVAILABLE = True
except ImportError:
    TWILIO_AVAILABLE = False

app = Flask(__name__)


@app.route("/webhook", methods=["POST"])
def whatsapp_webhook():
    from_number = request.form.get("From", "").replace("whatsapp:", "").replace("+", "")
    body = (request.form.get("Body") or "").strip()
    num_media = int(request.form.get("NumMedia", 0))
    media_url = request.form.get("MediaUrl0") if num_media > 0 else None

    # Twilio-specific: download image bytes using Twilio auth credentials
    image_bytes = None
    if media_url:
        account_sid = os.environ.get("TWILIO_ACCOUNT_SID", "")
        auth_token = os.environ.get("TWILIO_AUTH_TOKEN", "")
        try:
            media_resp = requests.get(media_url, auth=(account_sid, auth_token), timeout=15)
            image_bytes = media_resp.content
        except requests.RequestException:
            pass

    result = handle_conversation_turn(from_number, body, image_bytes=image_bytes)
    reply_text = result["reply"]

    if TWILIO_AVAILABLE:
        resp = MessagingResponse()
        resp.message(reply_text)
        return str(resp)
    return reply_text


if __name__ == "__main__":
    app.run(port=5000, debug=True)

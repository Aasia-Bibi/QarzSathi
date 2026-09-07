"""
QarzSaathi Demo Script
------------------------
Runs 3 realistic sample users through the FULL pipeline against the live
backend API: onboarding -> data -> score -> match -> fair deal check.

Run this AFTER starting the backend:
    cd backend/api && uvicorn main:app --port 8000

Then:
    python3 demo_script.py
"""

import requests

BASE = "http://localhost:8000"


def run_profile(user_id, occupation, age, gender, transactions, loan_amount, fair_deal=None):
    print(f"\n{'='*70}\nDEMO USER: {user_id} ({occupation}, {age}, {gender})\n{'='*70}")

    requests.post(f"{BASE}/users", json={
        "user_id": user_id, "occupation": occupation, "age": age, "gender": gender,
    })

    for tx in transactions:
        requests.post(f"{BASE}/users/{user_id}/transactions", json=tx)
    print(f"Added {len(transactions)} transaction(s).")

    score_resp = requests.post(f"{BASE}/users/{user_id}/compute-score", json={"user_id": user_id}).json()
    print(f"Trust Score: {score_resp['score']}/100 ({score_resp['confidence_band']} confidence)")
    for b in score_resp["breakdown"]:
        print(f"   - {b['explanation_en']}")

    match_resp = requests.post(f"{BASE}/users/{user_id}/match-schemes", json={
        "user_id": user_id, "loan_amount_needed": loan_amount,
    }).json()
    eligible = [m for m in match_resp["matches"] if m["is_eligible"]]
    print(f"Eligible schemes ({len(eligible)}):")
    for m in eligible:
        print(f"   - {m['name']} ({m['institution']})")

    if fair_deal:
        fd_resp = requests.post(f"{BASE}/users/{user_id}/fair-deal-check", json={
            "user_id": user_id, **fair_deal,
        }).json()
        print(f"Fair Deal Check verdict: {fd_resp['verdict']} (implied rate ~{fd_resp['implied_annual_rate_pct']}%)")


if __name__ == "__main__":
    # Profile 1: Farmer with strong regular mandi income
    run_profile(
        "923001111111", "farmer", 38, "male",
        transactions=[
            {"date": "2026-01-05", "amount": 15000, "type": "credit", "source": "mandi_receipt", "counterparty": "Faisalabad Mandi"},
            {"date": "2026-02-04", "amount": 14500, "type": "credit", "source": "mandi_receipt", "counterparty": "Faisalabad Mandi"},
            {"date": "2026-03-06", "amount": 15200, "type": "credit", "source": "mandi_receipt", "counterparty": "Faisalabad Mandi"},
            {"date": "2026-01-15", "amount": 2100, "type": "debit", "source": "utility_bill"},
        ],
        loan_amount=40000,
        fair_deal={
            "principal_amount": 20000, "total_repayment_amount": 32000, "repayment_period_months": 6,
            "crop_tied": True, "forces_sale_to_lender": True, "description_raw": "Arthi offer",
        },
    )

    # Profile 2: Vendor with irregular khata income
    run_profile(
        "923002222222", "vendor", 29, "male",
        transactions=[
            {"date": "2026-01-02", "amount": 3000, "type": "credit", "source": "khata"},
            {"date": "2026-01-20", "amount": 9000, "type": "credit", "source": "khata"},
            {"date": "2026-02-25", "amount": 1500, "type": "credit", "source": "khata"},
        ],
        loan_amount=25000,
    )

    # Profile 3: Home-based woman entrepreneur, cold-start (no documents)
    print(f"\n{'='*70}\nDEMO USER: 923003333333 (home_based_entrepreneur, 27, female) — COLD START\n{'='*70}")
    requests.post(f"{BASE}/users", json={
        "user_id": "923003333333", "occupation": "home_based_entrepreneur", "age": 27, "gender": "female",
    })
    score_resp = requests.post(f"{BASE}/users/923003333333/compute-score", json={
        "user_id": "923003333333", "self_reported_income": 18000, "self_reported_years": 3,
    }).json()
    print(f"Trust Score (cold-start): {score_resp['score']}/100 ({score_resp['confidence_band']} confidence)")
    print(f"Note: {score_resp['confidence_note_ur']}")

    print("\n\nDemo complete. All 3 profiles ran through the full pipeline successfully.")

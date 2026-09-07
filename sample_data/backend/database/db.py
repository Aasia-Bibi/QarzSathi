"""
QarzSaathi Database Layer
----------------------------
SQLite for hackathon scale. Schema is normalized enough to migrate to
Postgres/MySQL later without redesign - just swap the connection layer.

Tables:
  users            - core profile per WhatsApp number
  transactions     - structured financial data points (from OCR or self-report)
  trust_scores     - historical score snapshots (not just latest - useful for
                      showing score improvement over time, which is a nice
                      user-facing feature and a nice judge-facing metric)
  scheme_matches   - which schemes were shown to which user, and when
  fair_deal_checks - log of lender-term evaluations requested
"""

import sqlite3
import os
import json
from contextlib import contextmanager
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "qarzsaathi.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,           -- WhatsApp number (or hashed ID in production)
    occupation TEXT,                    -- farmer | vendor | home_based_entrepreneur | small_business
    age INTEGER,
    gender TEXT,
    region TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    date TEXT,
    amount REAL,
    type TEXT,                          -- credit | debit
    source TEXT,                        -- khata | utility_bill | recharge | mandi_receipt | self_reported
    counterparty TEXT,
    raw_ocr_confidence REAL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS trust_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    score INTEGER,
    confidence_band TEXT,
    is_cold_start INTEGER,              -- 0/1
    breakdown_json TEXT,                -- serialized ScoreBreakdown list
    generated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS scheme_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    trust_score_id INTEGER,
    scheme_id TEXT,
    scheme_name TEXT,
    is_eligible INTEGER,                -- 0/1
    match_reasons_json TEXT,
    unmet_criteria_json TEXT,
    shown_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS fair_deal_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    principal_amount REAL,
    total_repayment_amount REAL,
    repayment_period_months REAL,
    crop_tied INTEGER,
    forces_sale_to_lender INTEGER,
    verdict TEXT,                       -- fair | borderline | exploitative
    implied_annual_rate_pct REAL,
    checked_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);
"""


@contextmanager
def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_connection() as conn:
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# Data access functions
# ---------------------------------------------------------------------------

def upsert_user(user_id: str, occupation: str, age: int, gender: str = "", region: str = "nationwide"):
    with get_connection() as conn:
        existing = conn.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE users SET occupation=?, age=?, gender=?, region=? WHERE user_id=?",
                (occupation, age, gender, region, user_id),
            )
        else:
            conn.execute(
                "INSERT INTO users (user_id, occupation, age, gender, region, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, occupation, age, gender, region, datetime.utcnow().isoformat()),
            )


def add_transaction(user_id: str, date: str, amount: float, type_: str, source: str,
                     counterparty: str = "", ocr_confidence: float = None):
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO transactions (user_id, date, amount, type, source, counterparty,
               raw_ocr_confidence, created_at) VALUES (?,?,?,?,?,?,?,?)""",
            (user_id, date, amount, type_, source, counterparty, ocr_confidence, datetime.utcnow().isoformat()),
        )


def get_transactions(user_id: str) -> list:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM transactions WHERE user_id = ? ORDER BY date", (user_id,)).fetchall()
        return [dict(r) for r in rows]


def save_trust_score(user_id: str, score: int, confidence_band: str, is_cold_start: bool, breakdown: list):
    with get_connection() as conn:
        cur = conn.execute(
            """INSERT INTO trust_scores (user_id, score, confidence_band, is_cold_start,
               breakdown_json, generated_at) VALUES (?,?,?,?,?,?)""",
            (user_id, score, confidence_band, int(is_cold_start), json.dumps(breakdown), datetime.utcnow().isoformat()),
        )
        return cur.lastrowid


def get_latest_trust_score(user_id: str) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM trust_scores WHERE user_id = ? ORDER BY generated_at DESC LIMIT 1", (user_id,)
        ).fetchone()
        return dict(row) if row else None


def get_score_history(user_id: str) -> list:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT score, generated_at FROM trust_scores WHERE user_id = ? ORDER BY generated_at", (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def save_scheme_match(user_id: str, trust_score_id: int, scheme_id: str, scheme_name: str,
                       is_eligible: bool, match_reasons: list, unmet_criteria: list):
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO scheme_matches (user_id, trust_score_id, scheme_id, scheme_name,
               is_eligible, match_reasons_json, unmet_criteria_json, shown_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (user_id, trust_score_id, scheme_id, scheme_name, int(is_eligible),
             json.dumps(match_reasons), json.dumps(unmet_criteria), datetime.utcnow().isoformat()),
        )


def save_fair_deal_check(user_id: str, principal: float, total_repayment: float, period_months: float,
                          crop_tied: bool, forces_sale: bool, verdict: str, implied_rate_pct: float):
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO fair_deal_checks (user_id, principal_amount, total_repayment_amount,
               repayment_period_months, crop_tied, forces_sale_to_lender, verdict,
               implied_annual_rate_pct, checked_at) VALUES (?,?,?,?,?,?,?,?,?)""",
            (user_id, principal, total_repayment, period_months, int(crop_tied), int(forces_sale),
             verdict, implied_rate_pct, datetime.utcnow().isoformat()),
        )


def get_all_users_summary() -> list:
    """For dashboard: latest score + occupation per user."""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT u.user_id, u.occupation, u.age, u.region,
                   ts.score, ts.confidence_band, ts.generated_at
            FROM users u
            LEFT JOIN trust_scores ts ON ts.id = (
                SELECT id FROM trust_scores WHERE user_id = u.user_id ORDER BY generated_at DESC LIMIT 1
            )
        """).fetchall()
        return [dict(r) for r in rows]

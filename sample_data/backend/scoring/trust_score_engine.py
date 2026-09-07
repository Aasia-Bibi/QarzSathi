"""
QarzSaathi Trust Score Engine
------------------------------
Rule-weighted, EXPLAINABLE scoring model (MVP for hackathon).
Converts structured informal financial data into a Trust Score (0-100)
with a full human-readable breakdown of why the score was produced.

Design principle: explainability > black-box accuracy. Every number in
the output must be traceable to a reason a low-literacy user (or a judge)
can understand in plain language.

This module has ZERO external dependencies and ZERO network calls, so it
can be unit tested completely offline.
"""

from dataclasses import dataclass, field
from datetime import datetime
from statistics import mean, pstdev
from typing import Optional


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Transaction:
    """A single structured financial data point extracted from any source
    (OCR'd khata entry, utility bill, mandi receipt, recharge history row)."""
    date: str                      # ISO format "YYYY-MM-DD"
    amount: float
    type: str                      # "credit" or "debit"
    source: str                    # "khata" | "utility_bill" | "recharge" | "mandi_receipt" | "self_reported"
    counterparty: Optional[str] = None


@dataclass
class ScoreBreakdown:
    """Every component that contributed to the final score, in plain language."""
    component: str
    weight: float
    raw_value: float               # 0.0 - 1.0 normalized sub-score
    weighted_contribution: float
    explanation_en: str
    explanation_ur: str


@dataclass
class TrustScoreResult:
    score: int                          # 0-100
    confidence_band: str                # "low" | "medium" | "high"
    confidence_note_ur: str
    breakdown: list = field(default_factory=list)
    data_sources_used: list = field(default_factory=list)
    is_cold_start: bool = False
    generated_at: str = ""


# ---------------------------------------------------------------------------
# Configurable weights (NOT hardcoded magic numbers scattered through logic)
# ---------------------------------------------------------------------------

DEFAULT_WEIGHTS = {
    "payment_regularity": 0.35,
    "income_consistency": 0.30,
    "transaction_frequency": 0.20,
    "data_completeness": 0.15,
}

# Minimum number of transactions before we trust regularity/consistency math
MIN_TX_FOR_FULL_CONFIDENCE = 6
COLD_START_THRESHOLD = 2  # fewer than this -> cold start fallback


class TrustScoreEngine:
    def __init__(self, weights: dict = None):
        self.weights = weights or DEFAULT_WEIGHTS
        assert abs(sum(self.weights.values()) - 1.0) < 1e-6, "Weights must sum to 1.0"

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def compute_score(self, transactions: list[Transaction],
                       self_reported: dict = None) -> TrustScoreResult:
        """
        transactions: list of Transaction objects from any combination of
            sources (khata, utility bill, recharge, mandi receipt).
        self_reported: optional dict used ONLY for cold-start fallback, e.g.
            {"monthly_income_estimate": 25000, "years_in_occupation": 4,
             "household_size": 5}
        """
        sources_used = sorted(set(t.source for t in transactions))

        if len(transactions) < COLD_START_THRESHOLD:
            return self._cold_start_score(self_reported, sources_used)

        regularity = self._score_payment_regularity(transactions)
        consistency = self._score_income_consistency(transactions)
        frequency = self._score_transaction_frequency(transactions)
        completeness = self._score_data_completeness(transactions)

        components = [regularity, consistency, frequency, completeness]
        final_score = round(sum(c.weighted_contribution for c in components) * 100)
        final_score = max(0, min(100, final_score))

        confidence_band, confidence_note = self._confidence_band(transactions, sources_used)

        return TrustScoreResult(
            score=final_score,
            confidence_band=confidence_band,
            confidence_note_ur=confidence_note,
            breakdown=components,
            data_sources_used=sources_used,
            is_cold_start=False,
            generated_at=datetime.utcnow().isoformat(),
        )

    # ------------------------------------------------------------------
    # Cold-start handling (explicit, not an afterthought)
    # ------------------------------------------------------------------
    def _cold_start_score(self, self_reported: dict, sources_used: list) -> TrustScoreResult:
        """
        When a user has NO usable transaction data at all, we still produce
        a provisional score from simple conversational answers, but we
        clearly flag it as low-confidence rather than silently pretending
        it's equivalent to a data-backed score.
        """
        self_reported = self_reported or {}
        income = self_reported.get("monthly_income_estimate", 0)
        years = self_reported.get("years_in_occupation", 0)

        # Very conservative provisional formula - intentionally capped low
        income_component = min(income / 50000, 1.0) * 0.5
        tenure_component = min(years / 10, 1.0) * 0.5
        provisional = round((income_component + tenure_component) * 55)  # capped ceiling ~55

        breakdown = [ScoreBreakdown(
            component="provisional_self_reported",
            weight=1.0,
            raw_value=provisional / 100,
            weighted_contribution=provisional / 100,
            explanation_en=(
                "No khata, bill, receipt, or recharge data was available. "
                "This score is based only on self-reported income and years "
                "of experience, and is capped low until real data is added."
            ),
            explanation_ur=(
                "Koi khata, bill, receipt ya recharge data available nahi tha. "
                "Ye score sirf aapke bataye gaye income aur tajurba par mabni hai "
                "aur jab tak real data add nahi hota, jaan boojh kar kam rakha gaya hai."
            ),
        )]

        return TrustScoreResult(
            score=provisional,
            confidence_band="low",
            confidence_note_ur="Ye ek proti score hai - apna khata ya bill share karein taake asli score ban sake.",
            breakdown=breakdown,
            data_sources_used=sources_used or ["self_reported"],
            is_cold_start=True,
            generated_at=datetime.utcnow().isoformat(),
        )

    # ------------------------------------------------------------------
    # Scoring components
    # ------------------------------------------------------------------
    def _score_payment_regularity(self, txs: list[Transaction]) -> ScoreBreakdown:
        """Lower variance in inter-transaction gaps = more regular = higher score."""
        dates = sorted(datetime.fromisoformat(t.date) for t in txs)
        if len(dates) < 2:
            raw = 0.3
        else:
            gaps = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]
            avg_gap = mean(gaps) if gaps else 30
            gap_std = pstdev(gaps) if len(gaps) > 1 else 0
            # normalize: lower relative std deviation -> higher regularity
            variability_ratio = gap_std / avg_gap if avg_gap > 0 else 1
            raw = max(0.0, min(1.0, 1 - variability_ratio))

        w = self.weights["payment_regularity"]
        return ScoreBreakdown(
            component="payment_regularity",
            weight=w,
            raw_value=raw,
            weighted_contribution=raw * w,
            explanation_en=f"Transactions occur at fairly {'regular' if raw > 0.6 else 'irregular'} intervals.",
            explanation_ur=f"Transactions ka fasla {'regular' if raw > 0.6 else 'irregular'} hai.",
        )

    def _score_income_consistency(self, txs: list[Transaction]) -> ScoreBreakdown:
        credits = [t.amount for t in txs if t.type == "credit"]
        if len(credits) < 2:
            raw = 0.3
        else:
            avg = mean(credits)
            std = pstdev(credits)
            cv = std / avg if avg > 0 else 1  # coefficient of variation
            raw = max(0.0, min(1.0, 1 - cv))

        w = self.weights["income_consistency"]
        return ScoreBreakdown(
            component="income_consistency",
            weight=w,
            raw_value=raw,
            weighted_contribution=raw * w,
            explanation_en=f"Income amounts are {'consistent' if raw > 0.6 else 'variable'} across records.",
            explanation_ur=f"Income ki raqam {'consistent' if raw > 0.6 else 'variable'} hai.",
        )

    def _score_transaction_frequency(self, txs: list[Transaction]) -> ScoreBreakdown:
        count = len(txs)
        raw = max(0.0, min(1.0, count / MIN_TX_FOR_FULL_CONFIDENCE))
        w = self.weights["transaction_frequency"]
        return ScoreBreakdown(
            component="transaction_frequency",
            weight=w,
            raw_value=raw,
            weighted_contribution=raw * w,
            explanation_en=f"{count} transaction record(s) found; more records improve confidence.",
            explanation_ur=f"{count} transaction records mile; jitna zyada data utna behtar score.",
        )

    def _score_data_completeness(self, txs: list[Transaction]) -> ScoreBreakdown:
        distinct_sources = len(set(t.source for t in txs))
        raw = max(0.0, min(1.0, distinct_sources / 3))  # 3+ distinct sources = full marks
        w = self.weights["data_completeness"]
        return ScoreBreakdown(
            component="data_completeness",
            weight=w,
            raw_value=raw,
            weighted_contribution=raw * w,
            explanation_en=f"Data drawn from {distinct_sources} distinct source type(s) (khata/bill/recharge/receipt).",
            explanation_ur=f"Data {distinct_sources} mukhtalif zaraye se liya gaya hai.",
        )

    # ------------------------------------------------------------------
    def _confidence_band(self, txs: list[Transaction], sources: list) -> tuple[str, str]:
        if len(txs) >= MIN_TX_FOR_FULL_CONFIDENCE and len(sources) >= 2:
            return "high", "Score kaafi data par mabni hai aur reliable hai."
        if len(txs) >= COLD_START_THRESHOLD:
            return "medium", "Score theek data par mabni hai; aur data add karne se accuracy barhegi."
        return "low", "Score mahdood data par mabni hai."

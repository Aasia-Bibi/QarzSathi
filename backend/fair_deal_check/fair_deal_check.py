"""
QarzSaathi Fair Deal Check
----------------------------
Evaluates informal lender terms (interest rate, repayment structure,
crop-tied conditions) against fair-market and Shariah-compliant
microfinance benchmarks, and issues a plain-language Urdu/Roman Urdu
verdict.

DESIGN NOTE - LLM PROVIDER SWAP POINT:
This module is built against the Anthropic Claude API as a FUNCTIONAL
STAND-IN for Alibaba Cloud Qwen (Qwen is not reachable from this build
sandbox). The call signature is isolated in `_call_llm()` - to switch to
Qwen in production, only that one method needs to change; nothing else
in this file, or any file that imports FairDealChecker, needs to change.

Two layers, deliberately:
  1. RULE-BASED benchmark check (deterministic, explainable, works even
     if the LLM call fails or is unavailable)
  2. LLM-GENERATED plain-language explanation (natural Urdu/Roman Urdu
     wording on top of the rule-based verdict)
This means the verdict itself is never solely dependent on an LLM call
succeeding - important for a financial-inclusion product.
"""

import os
import json
from dataclasses import dataclass, field

# Benchmark rates - would be sourced from SBP microfinance guidelines /
# Shariah-compliant benchmark in production. Kept simple + explicit for MVP.
FAIR_MARKET_ANNUAL_RATE_MAX = 0.36     # 36% APR ceiling considered "fair" microfinance range
BORDERLINE_ANNUAL_RATE_MAX = 0.60      # 36-60% = borderline / caution
# anything above 60% APR = flagged exploitative


@dataclass
class LenderTerms:
    principal_amount: float
    total_repayment_amount: float
    repayment_period_months: float
    crop_tied: bool = False
    forces_sale_to_lender: bool = False
    description_raw: str = ""   # free-text description user typed, for LLM context


@dataclass
class FairDealVerdict:
    verdict: str                # "fair" | "borderline" | "exploitative"
    implied_annual_rate_pct: float
    flags: list = field(default_factory=list)
    plain_language_explanation_ur: str = ""
    fair_alternative_note_ur: str = ""


class FairDealChecker:
    def __init__(self, llm_api_key: str = None, use_llm: bool = True):
        self.use_llm = use_llm
        self.api_key = llm_api_key or os.environ.get("ANTHROPIC_API_KEY", "")

    # ------------------------------------------------------------------
    def evaluate(self, terms: LenderTerms) -> FairDealVerdict:
        # LAYER 1: deterministic rule-based verdict (always runs, no network needed)
        rule_verdict, implied_rate, flags = self._rule_based_check(terms)

        # LAYER 2: LLM explanation on top (optional, degrades gracefully)
        explanation = self._rule_based_explanation(rule_verdict, implied_rate, flags)
        if self.use_llm:
            try:
                llm_explanation = self._call_llm(terms, rule_verdict, implied_rate, flags)
                if llm_explanation:
                    explanation = llm_explanation
            except Exception as e:
                # Never let an LLM/network failure break the core safety feature
                explanation += f"\n(Hint: AI explanation service unavailable, using rule-based summary. [{e}])"

        alt_note = (
            "QarzSaathi ke through verified microfinance schemes (jaise Akhuwat Qarz-e-Hasna) "
            "check karein - ye fair, transparent terms deti hain."
        )

        return FairDealVerdict(
            verdict=rule_verdict,
            implied_annual_rate_pct=round(implied_rate * 100, 1),
            flags=flags,
            plain_language_explanation_ur=explanation,
            fair_alternative_note_ur=alt_note,
        )

    # ------------------------------------------------------------------
    def _rule_based_check(self, terms: LenderTerms):
        flags = []

        # Implied annual interest rate from principal, total repayment, and period
        if terms.principal_amount <= 0 or terms.repayment_period_months <= 0:
            implied_annual_rate = 0
            flags.append("Incomplete terms provided - rate could not be calculated.")
        else:
            total_interest = terms.total_repayment_amount - terms.principal_amount
            period_years = terms.repayment_period_months / 12
            implied_annual_rate = (total_interest / terms.principal_amount) / period_years if period_years > 0 else 0

        if terms.crop_tied:
            flags.append("Crop-tied condition: aapko future crop bhi isi lender ko bechni parh sakti hai, jo market price se kam ho sakta hai.")
        if terms.forces_sale_to_lender:
            flags.append("Forced sale-back clause: ye aapko lender par permanently dependent bana deta hai.")

        if implied_annual_rate > BORDERLINE_ANNUAL_RATE_MAX:
            verdict = "exploitative"
            flags.append(f"Implied annual rate ~{implied_annual_rate*100:.0f}% hai - ye fair microfinance range se kaafi zyada hai.")
        elif implied_annual_rate > FAIR_MARKET_ANNUAL_RATE_MAX:
            verdict = "borderline"
            flags.append(f"Implied annual rate ~{implied_annual_rate*100:.0f}% hai - thora zyada hai, savdhaani se dekhein.")
        else:
            verdict = "fair"

        if terms.crop_tied or terms.forces_sale_to_lender:
            # Structural exploitation flags override a merely "fair" rate verdict
            if verdict == "fair":
                verdict = "borderline"

        return verdict, implied_annual_rate, flags

    def _rule_based_explanation(self, verdict, implied_rate, flags) -> str:
        header = {
            "fair": "Ye deal fair lagti hai.",
            "borderline": "Ye deal thori savdhaani talab karti hai.",
            "exploitative": "⚠️ Ye deal exploitative hai - is se bachein.",
        }[verdict]
        body = "\n".join(f"- {f}" for f in flags) if flags else "Koi major red flag nahi mili."
        return f"{header}\n{body}"

    # ------------------------------------------------------------------
    # SWAP POINT: replace this method's internals to call Qwen instead of Claude.
    # Everything else in this file/module is provider-agnostic.
    # ------------------------------------------------------------------
    def _call_llm(self, terms: LenderTerms, rule_verdict: str, implied_rate: float, flags: list) -> str:
        """Calls an LLM to phrase the rule-based verdict in natural,
        empathetic Roman Urdu. Falls back silently if unavailable."""
        if not self.api_key:
            return ""

        import urllib.request

        prompt = f"""Tum QarzSaathi ke Fair Deal Check assistant ho. Ek user ne apne informal lender ka deal share kiya hai.

Deal details: {terms.description_raw or 'N/A'}
Principal: Rs {terms.principal_amount}
Total repayment: Rs {terms.total_repayment_amount}
Period: {terms.repayment_period_months} months
Crop-tied: {terms.crop_tied}
Forces resale to lender: {terms.forces_sale_to_lender}

Rule-based verdict already computed: {rule_verdict} (implied annual rate ~{implied_rate*100:.0f}%)
Flags already identified: {flags}

Likho 3-4 sentences mein, Roman Urdu mein, simple low-literacy-friendly zaban mein,
is verdict ko explain karo aur user ko practical advice do. Judgmental mat bano,
sirf clear aur supportive raho."""

        payload = json.dumps({
            "model": "claude-sonnet-4-6",
            "max_tokens": 300,
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            texts = [b["text"] for b in data.get("content", []) if b.get("type") == "text"]
            return "\n".join(texts).strip()

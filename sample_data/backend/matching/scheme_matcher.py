"""
QarzSaathi Scheme Matching Engine
-----------------------------------
Matches a user's Trust Score + profile against a curated database of real
microfinance schemes with real eligibility rules. Users only see schemes
they can realistically qualify for, with the reasoning shown - not a
generic "here are all microfinance options in Pakistan" dump.

Zero external dependencies - fully offline-testable.
"""

import json
import os
from dataclasses import dataclass, field


@dataclass
class UserProfile:
    occupation: str          # "farmer" | "vendor" | "home_based_entrepreneur" | "small_business"
    age: int
    loan_amount_needed: float
    loan_purpose: str = ""
    gender: str = ""         # optional, only used for gender-specific schemes
    region: str = "nationwide"


@dataclass
class SchemeMatch:
    scheme_id: str
    name: str
    institution: str
    match_reasons: list = field(default_factory=list)
    unmet_criteria: list = field(default_factory=list)
    required_documents: list = field(default_factory=list)
    is_eligible: bool = True


class SchemeMatcher:
    def __init__(self, schemes_path: str = None):
        if schemes_path is None:
            schemes_path = os.path.join(os.path.dirname(__file__), "..", "data", "schemes.json")
        with open(schemes_path, "r", encoding="utf-8") as f:
            self.schemes = json.load(f)

    def find_matches(self, trust_score: int, profile: UserProfile,
                      include_near_misses: bool = True) -> list[SchemeMatch]:
        """
        Returns schemes ranked: fully eligible first, then near-misses
        (useful for showing "you're close, here's what's missing" rather
        than a hard wall of rejection).
        """
        eligible, near_misses = [], []

        for scheme in self.schemes:
            match = self._evaluate_scheme(scheme, trust_score, profile)
            if match.is_eligible:
                eligible.append(match)
            elif include_near_misses and len(match.unmet_criteria) <= 1:
                near_misses.append(match)

        return eligible + near_misses

    def _evaluate_scheme(self, scheme: dict, trust_score: int, profile: UserProfile) -> SchemeMatch:
        reasons, unmet = [], []

        # Occupation check
        if profile.occupation in scheme["eligible_occupations"]:
            reasons.append(f"Aapka occupation ({profile.occupation}) is scheme ke liye eligible hai.")
        else:
            unmet.append(f"Ye scheme {', '.join(scheme['eligible_occupations'])} ke liye hai, {profile.occupation} ke liye nahi.")

        # Trust score check
        if trust_score >= scheme["min_trust_score"]:
            reasons.append(f"Aapka Trust Score ({trust_score}) required minimum ({scheme['min_trust_score']}) se zyada hai.")
        else:
            unmet.append(f"Trust Score kam hai - {scheme['min_trust_score']} chahiye, aapka {trust_score} hai.")

        # Age check
        if scheme["min_age"] <= profile.age <= scheme["max_age"]:
            reasons.append(f"Age requirement ({scheme['min_age']}-{scheme['max_age']}) poori hoti hai.")
        else:
            unmet.append(f"Age {scheme['min_age']}-{scheme['max_age']} ke darmiyan honi chahiye.")

        # Amount range check
        if scheme["min_amount"] <= profile.loan_amount_needed <= scheme["max_amount"]:
            reasons.append(f"Requested amount (Rs {profile.loan_amount_needed:,.0f}) scheme ki range mein hai.")
        else:
            unmet.append(f"Amount range Rs {scheme['min_amount']:,} - Rs {scheme['max_amount']:,} hai.")

        # Gender-specific check (only if scheme requires it)
        if "gender_specific" in scheme:
            if profile.gender == scheme["gender_specific"]:
                reasons.append("Gender-specific eligibility poori hoti hai.")
            else:
                unmet.append(f"Ye scheme sirf {scheme['gender_specific']} applicants ke liye hai.")

        return SchemeMatch(
            scheme_id=scheme["scheme_id"],
            name=scheme["name"],
            institution=scheme["institution"],
            match_reasons=reasons,
            unmet_criteria=unmet,
            required_documents=scheme["required_documents"],
            is_eligible=(len(unmet) == 0),
        )

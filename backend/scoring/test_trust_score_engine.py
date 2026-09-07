"""Quick functional test - run directly with: python3 test_trust_score_engine.py"""
from trust_score_engine import TrustScoreEngine, Transaction

engine = TrustScoreEngine()

print("=" * 60)
print("TEST 1: Farmer with regular mandi receipts (good pattern)")
print("=" * 60)
farmer_txs = [
    Transaction("2026-01-05", 15000, "credit", "mandi_receipt", "Faisalabad Mandi"),
    Transaction("2026-02-04", 14500, "credit", "mandi_receipt", "Faisalabad Mandi"),
    Transaction("2026-03-06", 15200, "credit", "mandi_receipt", "Faisalabad Mandi"),
    Transaction("2026-04-05", 14800, "credit", "mandi_receipt", "Faisalabad Mandi"),
    Transaction("2026-01-15", -2000, "debit", "utility_bill"),
    Transaction("2026-02-15", -2100, "debit", "utility_bill"),
    Transaction("2026-03-15", -1950, "debit", "utility_bill"),
]
result = engine.compute_score(farmer_txs)
print(f"Score: {result.score}/100  |  Confidence: {result.confidence_band}")
for b in result.breakdown:
    print(f"  - {b.component}: {b.raw_value:.2f} raw -> {b.weighted_contribution*100:.1f} pts | {b.explanation_en}")
print(f"Sources used: {result.data_sources_used}")

print()
print("=" * 60)
print("TEST 2: Vendor with irregular, inconsistent income (weak pattern)")
print("=" * 60)
vendor_txs = [
    Transaction("2026-01-02", 3000, "credit", "khata"),
    Transaction("2026-01-20", 9000, "credit", "khata"),
    Transaction("2026-02-25", 1500, "credit", "khata"),
]
result2 = engine.compute_score(vendor_txs)
print(f"Score: {result2.score}/100  |  Confidence: {result2.confidence_band}")
for b in result2.breakdown:
    print(f"  - {b.component}: {b.raw_value:.2f} raw -> {b.weighted_contribution*100:.1f} pts | {b.explanation_en}")

print()
print("=" * 60)
print("TEST 3: Cold-start - home-based entrepreneur, zero documents")
print("=" * 60)
result3 = engine.compute_score([], self_reported={
    "monthly_income_estimate": 18000,
    "years_in_occupation": 3,
})
print(f"Score: {result3.score}/100  |  Confidence: {result3.confidence_band}  |  Cold start: {result3.is_cold_start}")
print(f"Note (UR): {result3.confidence_note_ur}")
for b in result3.breakdown:
    print(f"  - {b.explanation_en}")

print()
print("All tests ran without errors.")

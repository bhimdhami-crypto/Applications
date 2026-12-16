"""Current Kenyan statutory rates, ready to load into a database.

Checked December 2026 against:
  * KRA public notice 2157 (Tax Laws (Amendment) Act 2024, PAYE from December 2024): SHIF and the
    Affordable Housing Levy are deductible before PAYE; pension relief up to 30,000 a month; mortgage
    interest up to 30,000 a month; Affordable Housing Relief removed.
  * PAYE bands and the 2,400 personal relief in force since 1 July 2023; the Finance Act 2026 left them unchanged.
  * SHIF 2.75% of gross, minimum 300 (Social Health Insurance Act 2023, from 1 October 2024).
  * Affordable Housing Levy 1.5% of gross, employer matches (Affordable Housing Act 2024).
  * NSSF year 4 from February 2026: 6% employee + 6% employer; Tier I up to 9,000, Tier II up to 108,000.
  * Insurance relief 15% of premiums, up to 5,000 a month.
  * KRA deemed interest rate for low-interest staff loans: 8% (fringe benefit notice, to December 2026).
Update them here, or on the Monthly constants and P.A.Y.E. rates screens, when the law changes.
"""
from __future__ import annotations

AS_OF = "December 2026"

PAYE_BANDS = [  # monthly, KES
    (0, 24000, 10), (24000.01, 32333, 25), (32333.01, 500000, 30), (500000.01, 800000, 32.5),
    (800000.01, 999999999, 35),
]
# Bands before 1 July 2023 (used to tax gratuity spread over older years).
PAYE_BANDS_PRE_JULY_2023 = [(0, 24000, 10), (24000.01, 32333, 25), (32333.01, 999999999, 30)]

SETTINGS = dict(
    nssf_rate=6, nssf_tier1_limit=9000, nssf_tier2_limit=108000, max_nssf=6480,
    shif_rate=2.75, shif_min=300, housing_levy_rate=1.5,
    mpr=2400, pension_perc=30, max_pension=30000,
    max_hosp=0,          # Home Ownership Savings Plan deduction: not available under current rules
    max_ooi=30000,       # mortgage (owner-occupier) interest, per month
    insurance_rate=15, max_insurance=5000,
    std_loan_int=8,      # KRA deemed interest rate for low-interest staff loans, Oct-Dec 2026 (set quarterly)
    round_down=0,
)


def apply(conn) -> None:
    """Load the current rates into an open database connection (does not commit)."""
    cols = ", ".join(f"{k} = ?" for k in SETTINGS)
    conn.execute(f"UPDATE settings SET {cols} WHERE id = 1", list(SETTINGS.values()))
    conn.execute("DELETE FROM paye_rates")
    for f, t, r in PAYE_BANDS:
        conn.execute("INSERT INTO paye_rates (band_from, band_to, rate) VALUES (?,?,?)", (f, t, r))
    conn.execute("DELETE FROM paye_rates_history")
    for years_back in range(1, 6):
        bands = PAYE_BANDS if years_back <= 3 else PAYE_BANDS_PRE_JULY_2023
        for f, t, r in bands:
            conn.execute("INSERT INTO paye_rates_history (years_back, band_from, band_to, rate) VALUES (?,?,?,?)",
                         (years_back, f, t, r))
    conn.execute("DELETE FROM mpr_history")
    for years_back in range(1, 6):
        conn.execute("INSERT INTO mpr_history VALUES (?, 2400)", (years_back,))

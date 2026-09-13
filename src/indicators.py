from __future__ import annotations

"""
Shared indicator functions for the OLC Pine Ridge hydrology series.

All indicator functions follow the same pattern:
  - Accept a DataFrame or Series
  - Return a DataFrame or Series with indicator columns added
  - Missing data remain unknown; invalid inputs raise explicit errors
  - Document what the indicator means and how it is computed

Used in both analysis notebooks and the operations pipeline.
"""

import warnings
import numpy as np
import pandas as pd
from math import erfc, sqrt


# Groundwater indicators





def groundwater_percentile_rank(
    current_level: float,
    historical_levels: pd.Series,
) -> float:
    """
    Return the percentile rank of a current water level vs. historical record.
    For depth to water: higher percentile = deeper water = worse conditions.

    Returns
    Percentile rank (0–100). 90th percentile = deeper than 90% of historical obs.
    """
    from scipy.stats import percentileofscore
    return percentileofscore(historical_levels.dropna(), current_level, kind="rank")


# Streamflow indicators







# Water quality indicators



# Compound Water Stress Index





def classify_stress_level(cwsi: pd.Series) -> pd.Series:
    """
    Classify CWSI values into named stress categories.
    Returns
    Series of stress category strings
    """
    return pd.cut(
        cwsi,
        bins=[-np.inf, 0.25, 0.50, 0.75, np.inf],
        labels=["Low", "Moderate", "High", "Critical"],
    )


# Trend analysis

def theilsen_trend(
    values: np.ndarray,
    years:  np.ndarray,
) -> dict:
    """
    Compute a Theil-Sen slope and approximate Mann-Kendall p-value.

    The implementation is NumPy-only so the screening workflow does not depend
    on platform-specific compiled statistics routines. The normal approximation
    applies a tie correction but not serial-correlation correction; p-values are exploratory.

    Returns
    Dict with: slope, slope_per_decade, p_value, significant, direction
    """
    values, years = np.asarray(values, dtype=float), np.asarray(years, dtype=float)
    mask = np.isfinite(values) & np.isfinite(years)
    ordered = pd.DataFrame({'year':years[mask], 'value':values[mask]}).groupby('year').value.median().sort_index()
    yrs, vals = ordered.index.to_numpy(), ordered.to_numpy()

    if len(vals) < 5:
        return {
            "slope":            np.nan,
            "slope_per_decade": np.nan,
            "p_value":          np.nan,
            "significant":      False,
            "direction":        "Insufficient data",
        }

    slopes = [
        (vals[j] - vals[i]) / (yrs[j] - yrs[i])
        for i in range(len(vals) - 1)
        for j in range(i + 1, len(vals))
        if yrs[j] != yrs[i]
    ]
    slope = float(np.median(slopes)) if slopes else np.nan

    s_stat = sum(
        np.sign(vals[j] - vals[i])
        for i in range(len(vals) - 1)
        for j in range(i + 1, len(vals))
    )
    _, ties = np.unique(vals, return_counts=True)
    variance = (len(vals)*(len(vals)-1)*(2*len(vals)+5) - np.sum(ties*(ties-1)*(2*ties+5)))/18
    if s_stat > 0:
        z_score = (s_stat - 1) / sqrt(variance)
    elif s_stat < 0:
        z_score = (s_stat + 1) / sqrt(variance)
    else:
        z_score = 0.0
    p = erfc(abs(z_score) / sqrt(2))

    return {
        "slope":            round(slope, 6),
        "slope_per_decade": round(slope * 10, 4),
        "p_value":          round(p, 3),
        "significant":      p < 0.05,
        "direction":        "Increasing" if slope > 0 else "Decreasing" if slope < 0 else "Stable",
    }

from src.metrics import (
    compute_groundwater_trend,
    classify_groundwater_status,
    compute_baseflow,
    classify_drought_stage,
    compute_flow_reliability,
    flag_water_quality_exceedances,
    normalize_0_1,
    compute_compound_stress_index
)

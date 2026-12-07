"""Finite descriptive sample statistics. No scores, thresholds or anomaly labels."""
import math
import numpy as np
import pandas as pd


STATISTICS = ("mean", "median", "std_ddof0", "p50", "p90", "p95", "p99", "min", "max")


def describe(values, null_mask=None, nonnegative=False):
    if hasattr(values, "to_numpy"):
        x = pd.to_numeric(values, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    else:
        x = np.asarray([np.nan if v is None else v for v in values], dtype=float)
    null = np.asarray(null_mask if null_mask is not None else [v is None for v in values], dtype=bool)
    valid = ~null & np.isfinite(x)
    if nonnegative:
        valid &= x >= 0
    invalid = ~null & ~valid
    stats = {k: None for k in STATISTICS}
    failed = []
    finite = x[valid]
    if len(finite):
        # Value order does not affect identity; use fixed numeric ordering for sums.
        finite = np.sort(finite)
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            candidates = dict(mean=np.mean(finite), median=np.median(finite), std_ddof0=np.std(finite, ddof=0),
                min=np.min(finite), max=np.max(finite),
                **{f"p{q}": np.quantile(finite, q / 100, method="linear") for q in [50, 90, 95, 99]})
        for key, value in candidates.items():
            if math.isfinite(float(value)):
                stats[key] = float(value)
            else:
                failed.append(key)
    return dict(n_rows=len(x), n_valid=int(valid.sum()), n_null=int(null.sum()), n_invalid=int(invalid.sum()),
                statistics=stats, statistic_not_computable=failed)


def changes(pre, post):
    result = {}
    for name in STATISTICS:
        a, b = pre["statistics"][name], post["statistics"][name]
        if a is None or b is None:
            continue
        absolute = b - a
        if not math.isfinite(absolute):
            continue
        item = dict(reference_value=a, analysis_value=b, absolute_change=absolute)
        if a != 0 and math.isfinite(absolute / abs(a)):
            item["relative_change"] = absolute / abs(a)
        else:
            item["relative_change_status"] = "not_assessable_zero_or_nonfinite_reference"
        result[name] = item
    return result

"""Zero-dependency statistical regression and LLM-judge calibration utilities for TraceGuard."""

from __future__ import annotations

import math
from typing import Sequence


def wilson_interval(passes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    """Compute the 95% Wilson score confidence interval for a binomial pass rate."""
    if trials <= 0:
        return (0.0, 0.0)
    p = passes / trials
    denom = 1.0 + (z * z) / trials
    center = (p + (z * z) / (2.0 * trials)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) / trials) + (z * z) / (4.0 * trials * trials))
    return (max(0.0, round(center - half, 4)), min(1.0, round(center + half, 4)))


def two_proportion_z_test(passes_a: int, n_a: int, passes_b: int, n_b: int) -> tuple[float, float]:
    """Compute a two-sided z-statistic and p-value comparing baseline A vs candidate B pass rates."""
    if n_a <= 0 or n_b <= 0:
        return (0.0, 1.0)
    p_a = passes_a / n_a
    p_b = passes_b / n_b
    pooled = (passes_a + passes_b) / (n_a + n_b)
    se = math.sqrt(max(pooled * (1.0 - pooled) * (1.0 / n_a + 1.0 / n_b), 0.0))
    if se == 0.0:
        return (0.0, 1.0)
    z_stat = (p_b - p_a) / se
    p_val = math.erfc(abs(z_stat) / math.sqrt(2.0))
    return (round(z_stat, 4), round(p_val, 6))


def required_sample_size(
    baseline_rate: float,
    min_detectable_drop: float,
    z_alpha: float = 1.96,
    z_beta: float = 0.84,
) -> int:
    """Estimate minimum trials per arm needed for 80% statistical power at alpha=0.05."""
    p1 = max(0.05, min(0.95, baseline_rate))
    p2 = max(0.001, min(0.999, p1 - min_detectable_drop))
    if abs(p1 - p2) < 1e-9:
        raise ValueError("min_detectable_drop must be > 0")
    p_bar = (p1 + p2) / 2.0
    num = (
        z_alpha * math.sqrt(2.0 * p_bar * (1.0 - p_bar))
        + z_beta * math.sqrt(p1 * (1.0 - p1) + p2 * (1.0 - p2))
    ) ** 2
    return math.ceil(num / ((p1 - p2) ** 2))


def judge_calibration_metrics(
    human_labels: Sequence[bool],
    judge_labels: Sequence[bool],
) -> dict[str, object]:
    """Measure agreement and Cohen's Kappa between human golden labels and an LLM-as-a-Judge."""
    if len(human_labels) != len(judge_labels) or not human_labels:
        raise ValueError("human_labels and judge_labels must be non-empty and equal length")
    n = len(human_labels)
    tp = sum(1 for h, j in zip(human_labels, judge_labels) if h and j)
    tn = sum(1 for h, j in zip(human_labels, judge_labels) if not h and not j)
    fp = sum(1 for h, j in zip(human_labels, judge_labels) if not h and j)
    fn = sum(1 for h, j in zip(human_labels, judge_labels) if h and not j)

    p_o = (tp + tn) / n
    p_e = ((tp + fn) / n) * ((tp + fp) / n) + ((tn + fp) / n) * ((tn + fn) / n)
    kappa = 1.0 if abs(1.0 - p_e) < 1e-9 else (p_o - p_e) / (1.0 - p_e)
    fail_catch_rate = tn / max(tn + fp, 1)
    return {
        "n": n,
        "agreement": round(p_o, 4),
        "cohens_kappa": round(kappa, 4),
        "failure_catch_rate": round(fail_catch_rate, 4),
        "calibrated": kappa >= 0.80 and fail_catch_rate >= 0.85,
    }

"""Custom risk-based sampling calculations, not standard-table lookups."""

from __future__ import annotations

import math
import statistics
from decimal import Decimal
from typing import Any

from scipy.special import betainc, betaincinv
from scipy.stats import binom, hypergeom, nct, norm

MAX_SAMPLE_SIZE = 10_000


class InfeasibleSamplingPlan(ValueError):
    """The configured risks cannot be met within the available sample size."""


def evaluate_attribute(
    *, sample_size: int, acceptance_number: int, nonconforming: int,
) -> dict[str, Any]:
    """Evaluate the number of nonconforming sampled units."""
    if sample_size < 1 or not 0 <= acceptance_number <= sample_size:
        raise ValueError("Invalid sample size or acceptance number")
    if not 0 <= nonconforming <= sample_size:
        raise ValueError("Nonconforming count must be between zero and the sample size")
    return {"passed": nonconforming <= acceptance_number, "nonconforming": nonconforming}


def evaluate_variable(
    *, sample_size: int, acceptability_constant: float, measurements: list[float],
    limit: float, direction: str,
) -> dict[str, Any]:
    """Evaluate a one-sided unknown-sigma plan."""
    mean, deviation = _measurement_stats(sample_size, measurements)
    return evaluate_variable_statistics(
        mean=mean, standard_deviation=deviation, limit=limit, direction=direction,
        acceptability_constant=acceptability_constant,
    )


def evaluate_variable_statistics(
    *, mean: float, standard_deviation: float, limit: float,
    direction: str, acceptability_constant: float,
) -> dict[str, Any]:
    """Evaluate one-sided limits using sample statistics."""
    if direction not in ("upper", "lower"):
        raise ValueError("Limit direction must be upper or lower")
    if not all(math.isfinite(x) for x in (mean, standard_deviation, limit, acceptability_constant)) or standard_deviation <= 0:
        raise ValueError("Mean, standard deviation, limit, and acceptability constant must be finite; standard deviation must be positive")
    quality_index = (limit - mean if direction == "upper" else mean - limit) / standard_deviation
    if not math.isfinite(quality_index):
        raise ValueError("Unable to calculate a finite quality index")
    return {
        "passed": quality_index >= acceptability_constant,
        "mean": mean,
        "standard_deviation": standard_deviation,
        "quality_index": quality_index,
    }


def _measurement_stats(sample_size: int, measurements: list[float]) -> tuple[float, float]:
    if len(measurements) != sample_size:
        raise ValueError(f"Exactly {sample_size} measurements are required")
    if not all(math.isfinite(value) for value in measurements):
        raise ValueError("Measurements must be finite")
    if sample_size < 2:
        raise ValueError("At least two measurements are required")
    try:
        mean = statistics.mean(measurements)
        deviation = statistics.stdev(measurements)
    except OverflowError as exc:
        raise ValueError("Measurements are too large to evaluate") from exc
    if not math.isfinite(mean) or not math.isfinite(deviation) or deviation == 0:
        raise ValueError("Measurements must have a finite, nonzero sample standard deviation")
    return mean, deviation


def _estimated_tail(sample_size: int, index: float) -> float:
    shape = (sample_size - 2) / 2
    scale = math.sqrt(sample_size) / (sample_size - 1)
    x = max(0.0, min(1.0, (1 - index * scale) / 2))
    return float(betainc(shape, shape, x))


def one_sided_m_producer_risk(*, sample_size: int, max_nonconforming: float, aql: float) -> float:
    """Estimate rejection probability at AQL for the manual one-sided criterion."""
    if sample_size < 3 or not 0 <= max_nonconforming <= 1 or not 0 < aql < 1:
        raise ValueError("Invalid parameters for one-sided producer risk")
    if max_nonconforming == 1:
        return 0.0
    shape = (sample_size - 2) / 2
    scale = math.sqrt(sample_size)
    threshold = (1 - 2 * betaincinv(shape, shape, max_nonconforming)) * (sample_size - 1)
    risk = float(nct.cdf(threshold, sample_size - 1, scale * norm.isf(aql)))
    if not math.isfinite(risk):
        raise ValueError("Unable to calculate one-sided producer risk")
    return risk


def evaluate_one_sided_m_statistics(
    *, sample_size: int, mean: float, standard_deviation: float,
    limit: float, direction: str, max_nonconforming: float,
) -> dict[str, Any]:
    if sample_size < 3 or direction not in ("upper", "lower"):
        raise ValueError("A one-sided estimate requires a valid direction and at least three measurements")
    if not all(math.isfinite(x) for x in (mean, standard_deviation, limit, max_nonconforming)):
        raise ValueError("Mean, standard deviation, limit, and maximum nonconforming must be finite")
    if standard_deviation <= 0 or not 0 <= max_nonconforming <= 1:
        raise ValueError("Standard deviation must be positive and maximum nonconforming must be between 0 and 1")
    quality_index = (limit - mean if direction == "upper" else mean - limit) / standard_deviation
    if not math.isfinite(quality_index):
        raise ValueError("Unable to calculate a finite quality index")
    fraction = _estimated_tail(sample_size, quality_index)
    return {
        "passed": fraction <= max_nonconforming, "mean": mean, "standard_deviation": standard_deviation,
        "quality_index": quality_index, "estimated_nonconforming": fraction, "max_nonconforming": max_nonconforming,
    }


def evaluate_one_sided_m_variable(
    *, sample_size: int, measurements: list[float], limit: float,
    direction: str, max_nonconforming: float,
) -> dict[str, Any]:
    mean, deviation = _measurement_stats(sample_size, measurements)
    return evaluate_one_sided_m_statistics(
        sample_size=sample_size, mean=mean, standard_deviation=deviation,
        limit=limit, direction=direction, max_nonconforming=max_nonconforming,
    )


def evaluate_two_sided_variable(
    *, sample_size: int, measurements: list[float], lower_limit: float,
    upper_limit: float, max_nonconforming: float,
) -> dict[str, Any]:
    """Estimate both normal-population tails from the sample mean and sample deviation."""
    mean, deviation = _measurement_stats(sample_size, measurements)
    return evaluate_two_sided_statistics(
        sample_size=sample_size, mean=mean, standard_deviation=deviation,
        lower_limit=lower_limit, upper_limit=upper_limit, max_nonconforming=max_nonconforming,
    )


def evaluate_two_sided_statistics(
    *, sample_size: int, mean: float, standard_deviation: float,
    lower_limit: float, upper_limit: float, max_nonconforming: float,
) -> dict[str, Any]:
    """Estimate both normal-population tails using sample statistics."""
    if sample_size < 3 or not all(math.isfinite(x) for x in (lower_limit, upper_limit, max_nonconforming)):
        raise ValueError("Two-sided plans require finite limits, a finite maximum, and at least three measurements")
    if lower_limit >= upper_limit or not 0 <= max_nonconforming <= 1:
        raise ValueError("Lower limit must be below upper limit and maximum nonconforming must be between 0 and 1")
    if not math.isfinite(mean) or not math.isfinite(standard_deviation) or standard_deviation <= 0:
        raise ValueError("Mean and standard deviation must be finite; standard deviation must be positive")
    lower_index = (mean - lower_limit) / standard_deviation
    upper_index = (upper_limit - mean) / standard_deviation
    if not math.isfinite(lower_index) or not math.isfinite(upper_index):
        raise ValueError("Unable to calculate finite quality indices")
    lower_fraction = _estimated_tail(sample_size, lower_index)
    upper_fraction = _estimated_tail(sample_size, upper_index)
    total = lower_fraction + upper_fraction
    return {
        "passed": total <= max_nonconforming,
        "mean": mean,
        "standard_deviation": standard_deviation,
        "lower_quality_index": lower_index,
        "upper_quality_index": upper_index,
        "lower_nonconforming": lower_fraction,
        "upper_nonconforming": upper_fraction,
        "total_nonconforming": total,
        "max_nonconforming": max_nonconforming,
    }


def _probability(n: int, c: int, lot_size: int, fraction: float) -> float:
    if n / lot_size <= 0.1:
        return float(binom.cdf(c, n, fraction))
    defects = math.floor(lot_size * fraction)
    return float(hypergeom.cdf(c, lot_size, defects, n))


def sampling_unit_count(quantity: float, unit_size: float) -> int:
    if not math.isfinite(quantity) or not math.isfinite(unit_size) or quantity <= 0 or unit_size <= 0:
        raise ValueError("Lot quantity and sampling unit size must be finite and positive")
    quantity_decimal, unit_decimal = Decimal(str(quantity)), Decimal(str(unit_size))
    if quantity_decimal < unit_decimal or quantity_decimal >= unit_decimal * 9_007_199_254_740_992:
        raise ValueError("The lot must contain at least one sampling unit within the supported size")
    return int(quantity_decimal // unit_decimal)


def _minimum_samples(lot_size: int, c: int, fraction: float, risk: float) -> list[int]:
    boundary = lot_size // 10
    maximum = min(lot_size, MAX_SAMPLE_SIZE)
    samples: list[int] = []
    for lower, upper in ((1, min(boundary, maximum)), (boundary + 1, maximum)):
        if lower > upper or _probability(upper, c, lot_size, fraction) > risk:
            continue
        while lower < upper:
            mid = (lower + upper) // 2
            if _probability(mid, c, lot_size, fraction) <= risk:
                upper = mid
            else:
                lower = mid + 1
        samples.append(lower)
    return samples


def calculate_attribute(
    *, lot_size: int, aql: float, limiting_quality: float, alpha: float, beta: float,
) -> dict[str, Any]:
    """Find the smallest acceptance number meeting both risk constraints."""
    max_acceptance = min(
        MAX_SAMPLE_SIZE, max(lot_size // 10, math.floor(lot_size * limiting_quality)),
    )
    for acceptance in range(max_acceptance):
        samples = _minimum_samples(lot_size, acceptance, limiting_quality, beta)
        if not samples:
            break
        for sample in samples:
            producer_probability = _probability(sample, acceptance, lot_size, aql)
            if producer_probability >= 1 - alpha:
                return {
                    "sample_size": sample,
                    "acceptance_number": acceptance,
                    "rejection_number": acceptance + 1,
                    "producer_acceptance_probability": producer_probability,
                    "consumer_acceptance_probability": _probability(
                        sample, acceptance, lot_size, limiting_quality,
                    ),
                    "distribution": "binomial" if sample / lot_size <= 0.1 else "hypergeometric",
                }
    raise InfeasibleSamplingPlan("No feasible plan within the lot and maximum sample size of 10000")


def calculate_zero_acceptance(
    *, lot_size: int, limiting_quality: float, beta: float,
) -> dict[str, Any]:
    """Find the smallest finite-lot zero-acceptance sample meeting consumer risk."""
    samples = _minimum_samples(lot_size, 0, limiting_quality, beta)
    if not samples:
        raise InfeasibleSamplingPlan("No feasible zero-acceptance plan within the lot and maximum sample size of 10000")
    sample = samples[0]
    return {
        "sample_size": sample,
        "acceptance_number": 0,
        "rejection_number": 1,
        "consumer_acceptance_probability": _probability(
            sample, 0, lot_size, limiting_quality,
        ),
        "distribution": "binomial" if sample / lot_size <= 0.1 else "hypergeometric",
    }


def calculate_attribute_risks(
    *, lot_size: int, sample_size: int, acceptance_number: int, limiting_quality: float,
    aql: float | None = None,
) -> dict[str, float]:
    """Find tight risk thresholds and verify they reproduce the requested design."""
    beta = _probability(sample_size, acceptance_number, lot_size, limiting_quality)
    if not math.isfinite(beta) or beta >= 1:
        raise ValueError("The requested plan does not yield a representable consumer risk below 1")
    beta = max(beta, math.nextafter(0.0, 1.0))
    if aql is None:
        result = calculate_zero_acceptance(lot_size=lot_size, limiting_quality=limiting_quality, beta=beta)
        risks = {"limiting_quality": limiting_quality, "beta": beta}
    else:
        producer_probability = _probability(sample_size, acceptance_number, lot_size, aql)
        if not math.isfinite(producer_probability):
            raise ValueError("Unable to calculate producer risk for the requested plan")
        alpha = max(math.nextafter(1 - producer_probability, 1.0), 1e-12)
        if alpha >= 1:
            raise ValueError("The requested plan does not yield a representable producer risk below 1")
        result = calculate_attribute(
            lot_size=lot_size, aql=aql, limiting_quality=limiting_quality, alpha=alpha, beta=beta,
        )
        risks = {"limiting_quality": limiting_quality, "alpha": alpha, "beta": beta}
    if result["sample_size"] != sample_size or result["acceptance_number"] != acceptance_number:
        raise ValueError("The requested plan cannot be reproduced with this limiting quality")
    return risks


def calculate_variable(
    *, lot_size: int, aql: float | None = None, limiting_quality: float | None = None,
    alpha: float | None = None, beta: float | None = None, sample_size: int | None = None,
    lower_limit: float | None = None, upper_limit: float | None = None,
    max_nonconforming: float | None = None, method: str | None = None,
) -> dict[str, Any]:
    """Design a risk-based or manually configured variable plan."""
    if method is not None:
        if (
            method != "manual-m" or sample_size is None or isinstance(sample_size, bool)
            or not isinstance(sample_size, int) or not 3 <= sample_size <= MAX_SAMPLE_SIZE
            or max_nonconforming is None or not math.isfinite(max_nonconforming)
            or not 0 <= max_nonconforming <= 1 or lower_limit is not None or upper_limit is not None
            or limiting_quality is not None or alpha is not None or beta is not None
        ):
            raise ValueError("Invalid manually configured one-sided variable plan")
        if sample_size > lot_size:
            raise ValueError("Configured sample size exceeds the number of sampling units in the lot")
        return {
            "sample_size": sample_size, "max_nonconforming": max_nonconforming,
            "limits": "one-sided", "method": "manual-m",
            "sigma": "unknown", "distribution": "normal_beta_estimate",
        }
    if sample_size is not None or lower_limit is not None or upper_limit is not None or max_nonconforming is not None:
        if (
            sample_size is None or isinstance(sample_size, bool) or not isinstance(sample_size, int)
            or not 3 <= sample_size <= MAX_SAMPLE_SIZE
            or lower_limit is None or upper_limit is None or max_nonconforming is None
            or not all(math.isfinite(x) for x in (lower_limit, upper_limit, max_nonconforming))
            or lower_limit >= upper_limit or not 0 <= max_nonconforming <= 1
            or limiting_quality is not None or alpha is not None or beta is not None
        ):
            raise ValueError("Invalid two-sided variable plan configuration")
        if sample_size > lot_size:
            raise ValueError("Configured sample size exceeds the number of sampling units in the lot")
        return {
            "sample_size": sample_size, "lower_limit": lower_limit, "upper_limit": upper_limit,
            "max_nonconforming": max_nonconforming, "limits": "two-sided",
            "sigma": "unknown", "distribution": "normal_beta_estimate",
        }
    if aql is None or limiting_quality is None or alpha is None or beta is None:
        raise ValueError("One-sided variable plans require AQL, limiting quality, alpha, and beta")
    z1 = float(norm.isf(aql))
    z2 = float(norm.isf(limiting_quality))
    for sample in range(2, min(lot_size, MAX_SAMPLE_SIZE) + 1):
        scale = math.sqrt(sample)
        threshold = float(nct.ppf(alpha, sample - 1, scale * z1))
        if not math.isfinite(threshold):
            raise ValueError("Unable to calculate variable-plan acceptance constant")
        k = threshold / scale
        consumer_probability = float(nct.sf(threshold, sample - 1, scale * z2))
        if not math.isfinite(consumer_probability):
            raise ValueError("Unable to calculate variable-plan consumer risk")
        if consumer_probability <= beta:
            return {
                "sample_size": sample,
                "acceptability_constant": k,
                "producer_acceptance_probability": 1 - alpha,
                "consumer_acceptance_probability": consumer_probability,
                "distribution": "noncentral_t",
                "limits": "one-sided",
                "sigma": "unknown",
            }
    raise InfeasibleSamplingPlan("No feasible variable plan within the lot and maximum sample size of 10000")

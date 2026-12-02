"""Small honest statistics: Wilson interval and a minimum-evidence rule."""
import math

MINIMUM = 30


def wilson(successes, n, z=1.96):
    """95% Wilson interval for a share. Returns (low, high)."""
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def rate_text(successes, n):
    """Text for a share. Below MINIMUM cases we refuse to give a conclusion."""
    if n < MINIMUM:
        return f"{successes}/{n}: not enough evidence"
    low, high = wilson(successes, n)
    return f"{successes}/{n} = {successes / n:.1%} (95% interval {low:.1%} to {high:.1%})"


def percentile(values, p):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return ordered[max(0, math.ceil(len(ordered) * p / 100) - 1)]

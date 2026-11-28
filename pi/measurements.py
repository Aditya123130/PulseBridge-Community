"""Population-labelled measurement summaries, independent of transport."""
import math
if __package__:
    from .engine import percentile
else:
    from engine import percentile


def summarize(values):
    """Exact linear-interpolated quantiles for a bounded supplied population."""
    data = list(values)
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or
           not math.isfinite(x) or x < 0 for x in data):
        raise ValueError("Measurements must be finite non-negative numbers")
    data.sort()
    return dict(n=len(data), avg=math.fsum(data) / len(data) if data else None,
                min=data[0] if data else None, max=data[-1] if data else None,
                p50=percentile(data, .5), p95=percentile(data, .95),
                p99=percentile(data, .99),
                p999=percentile(data, .999) if len(data) >= 10000 else None)

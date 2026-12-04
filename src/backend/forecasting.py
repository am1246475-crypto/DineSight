"""
Occupancy forecasting module for DineSight (Data-2).

Baseline model: historical room counts grouped by (weekday, hour_of_day),
with fallback to hour_of_day and global average when buckets are sparse.
Includes MAE evaluation against a held-out test period.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple


def _parse_iso(ts_val: Any) -> datetime:
    if isinstance(ts_val, datetime):
        dt = ts_val
    elif isinstance(ts_val, str):
        dt = datetime.fromisoformat(ts_val.replace("Z", "+00:00"))
    else:
        raise ValueError(f"Invalid timestamp: {ts_val!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_count(record: Dict[str, Any]) -> Optional[float]:
    val = record.get("customer_count")
    if val is None:
        val = record.get("people")
    if val is None:
        return None
    return max(0.0, float(val))


def _mean_and_margin(
    values: Sequence[float],
    min_margin: float = 1.0,
) -> Tuple[float, float]:
    """Return the sample mean and a 95% prediction interval margin.

    The margin is derived from the observed spread of the matching
    historical bucket (sample standard deviation, n-1). ``min_margin``
    only prevents a zero-width band for a single observation or a
    perfectly constant bucket; it is not used as the forecast value.
    """
    n = len(values)
    if n == 0:
        return 0.0, 0.0

    mean = sum(values) / n
    if n == 1:
        # One observation: use a conservative relative band, because
        # there is no observed spread to estimate.
        return mean, max(min_margin, round(mean * 0.25, 2))

    variance = sum((v - mean) ** 2 for v in values) / (n - 1)
    std = math.sqrt(variance)

    # 95% prediction interval for a new hourly observation.
    margin = max(min_margin, 1.96 * std * math.sqrt(1.0 + 1.0 / n))
    return mean, margin


class OccupancyForecaster:
    """Weekday + hour baseline occupancy forecaster."""

    def __init__(self, records: Sequence[Dict[str, Any]]) -> None:
        self.weekday_hour: Dict[Tuple[int, int], List[float]] = defaultdict(list)
        self.by_hour: Dict[int, List[float]] = defaultdict(list)
        self.all_values: List[float] = []

        for rec in records:
            count = _extract_count(rec)
            ts_raw = rec.get("timestamp") or rec.get("ts")
            if count is None or ts_raw is None:
                continue
            dt = _parse_iso(ts_raw)
            self.weekday_hour[(dt.weekday(), dt.hour)].append(count)
            self.by_hour[dt.hour].append(count)
            self.all_values.append(count)

    def predict_at(self, target_dt: datetime) -> Dict[str, Any]:
        target_utc = target_dt.astimezone(timezone.utc).replace(
            minute=0, second=0, microsecond=0
        )
        key = (target_utc.weekday(), target_utc.hour)

        if self.weekday_hour.get(key):
            mean, margin = _mean_and_margin(self.weekday_hour[key])
        elif self.by_hour.get(target_utc.hour):
            mean, margin = _mean_and_margin(self.by_hour[target_utc.hour])
        elif self.all_values:
            mean, margin = _mean_and_margin(self.all_values)
        else:
            mean, margin = 0.0, 0.0

        predicted = max(0, int(round(mean)))
        lower = max(0, int(math.floor(mean - margin)))
        upper = max(predicted, int(math.ceil(mean + margin)))

        return {
            "ts": target_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "predicted": predicted,
            "lower": lower,
            "upper": upper,
        }

    def forecast(
        self,
        hours: int = 3,
        start_time: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        if hours < 1 or hours > 24:
            raise ValueError("hours must be between 1 and 24")

        base = (start_time or datetime.now(timezone.utc)).astimezone(timezone.utc)
        next_hour = base.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)

        return [
            self.predict_at(next_hour + timedelta(hours=offset))
            for offset in range(hours)
        ]


def generate_occupancy_forecast(
    records: Sequence[Dict[str, Any]],
    hours: int = 3,
    start_time: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    forecaster = OccupancyForecaster(records)
    return forecaster.forecast(hours=hours, start_time=start_time)


def evaluate_mae(
    records: Sequence[Dict[str, Any]],
    test_ratio: float = 0.2,
    is_synthetic: bool = False,
) -> Dict[str, Any]:
    """Evaluate baseline forecaster MAE on a chronological held-out test split."""
    if not (0.0 < test_ratio < 1.0):
        raise ValueError("test_ratio must be between 0 and 1")

    parsed: List[Tuple[datetime, Dict[str, Any], float]] = []
    for rec in records:
        count = _extract_count(rec)
        ts_raw = rec.get("timestamp") or rec.get("ts")
        if count is None or ts_raw is None:
            continue
        parsed.append((_parse_iso(ts_raw), rec, count))

    parsed.sort(key=lambda item: item[0])
    if len(parsed) < 2:
        return {
            "mae": None,
            "train_samples": len(parsed),
            "test_samples": 0,
            "is_synthetic": is_synthetic,
            "note": "Insufficient data for train/test MAE evaluation",
        }

    split_idx = max(1, min(len(parsed) - 1, int(len(parsed) * (1.0 - test_ratio))))
    train_records = [item[1] for item in parsed[:split_idx]]
    test_items = parsed[split_idx:]

    forecaster = OccupancyForecaster(train_records)
    abs_errors = [
        abs(forecaster.predict_at(dt)["predicted"] - actual)
        for dt, _, actual in test_items
    ]
    mae = round(sum(abs_errors) / len(abs_errors), 3)

    return {
        "mae": mae,
        "train_samples": len(train_records),
        "test_samples": len(test_items),
        "is_synthetic": is_synthetic,
        "note": (
            "Evaluated on synthetic data (not real restaurant accuracy)"
            if is_synthetic
            else "Evaluated on real historical restaurant data"
        ),
    }

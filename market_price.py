"""Market price statistics and mileage-based valuation utilities for Encar listings."""

from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any

DEFAULT_MILEAGE_BUCKETS: list[tuple[str, int, int | None]] = [
    ("0~5만km", 0, 50_000),
    ("5~8만km", 50_000, 80_000),
    ("8~12만km", 80_000, 120_000),
    ("12만km+", 120_000, None),
]


@dataclass(frozen=True)
class PriceSummary:
    """Summary statistics for vehicle prices (unit: 만원)."""

    count: int
    mean: float | None = None
    median: float | None = None
    min_price: float | None = None
    max_price: float | None = None
    p25: float | None = None
    p75: float | None = None
    stdev: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    return result


def _normalize_form_year(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        if value.is_integer():
            return str(int(value))
    text = str(value).strip()
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def _extract_reg_year(car: dict[str, Any]) -> int | None:
    raw = car.get("Year")
    val = _to_float(raw)
    if val is None or val <= 0:
        return None
    year_month = int(val)
    if year_month >= 100000:
        return year_month // 100
    if 1900 <= year_month <= 2999:
        return year_month
    return None


def _percentile(sorted_values: list[float], p: float) -> float:
    """Linear-interpolated percentile (p in [0.0, 1.0]) on a non-empty sorted list."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * p
    lower = math.floor(k)
    upper = math.ceil(k)
    if lower == upper:
        return sorted_values[int(k)]
    return sorted_values[lower] * (upper - k) + sorted_values[upper] * (k - lower)


def filter_market_cars(
    cars: Sequence[dict[str, Any]],
    *,
    form_year: int | str | None = None,
    reg_year: int | str | None = None,
    mileage_min: int | float | None = None,
    mileage_max: int | float | None = None,
    sell_type: str | None = "일반",
    min_price: float = 1,
) -> list[dict[str, Any]]:
    """Filter Encar car listings for clean market-price analysis."""
    target_form_year = str(form_year).strip() if form_year is not None else None
    target_reg_year = int(reg_year) if reg_year is not None else None

    filtered: list[dict[str, Any]] = []
    for car in cars:
        price = _to_float(car.get("Price"))
        if price is None or price < min_price:
            continue

        if sell_type is not None:
            if str(car.get("SellType") or "").strip() != sell_type:
                continue

        if target_form_year is not None:
            car_form_year = _normalize_form_year(car.get("FormYear"))
            if car_form_year != target_form_year:
                continue

        if target_reg_year is not None:
            car_reg_year = _extract_reg_year(car)
            if car_reg_year != target_reg_year:
                continue

        if mileage_min is not None or mileage_max is not None:
            mileage = _to_float(car.get("Mileage"))
            if mileage is None:
                continue
            if mileage_min is not None and mileage < mileage_min:
                continue
            if mileage_max is not None and mileage > mileage_max:
                continue

        filtered.append(car)

    return filtered


def summarize_prices(cars: Sequence[dict[str, Any]]) -> PriceSummary:
    """Compute price statistics (mean, median, min, max, P25, P75, stdev) in 만원."""
    prices: list[float] = []
    for car in cars:
        price = _to_float(car.get("Price"))
        if price is not None and price > 0:
            prices.append(price)

    if not prices:
        return PriceSummary(count=0)

    prices.sort()
    count = len(prices)
    return PriceSummary(
        count=count,
        mean=round(statistics.fmean(prices), 1),
        median=round(statistics.median(prices), 1),
        min_price=round(prices[0], 1),
        max_price=round(prices[-1], 1),
        p25=round(_percentile(prices, 0.25), 1),
        p75=round(_percentile(prices, 0.75), 1),
        stdev=round(statistics.stdev(prices), 1) if count >= 2 else None,
    )


def summarize_by_mileage_buckets(
    cars: Sequence[dict[str, Any]],
    buckets: Sequence[tuple[str, int, int | None]] | None = None,
) -> dict[str, PriceSummary]:
    """Group cars into mileage buckets `[low, high)` and summarize prices for each bucket."""
    active_buckets = list(buckets) if buckets is not None else DEFAULT_MILEAGE_BUCKETS
    grouped: dict[str, list[dict[str, Any]]] = {label: [] for label, _, _ in active_buckets}

    for car in cars:
        mileage = _to_float(car.get("Mileage"))
        if mileage is None or mileage < 0:
            continue
        for label, low, high in active_buckets:
            if mileage >= low and (high is None or mileage < high):
                grouped[label].append(car)
                break

    return {label: summarize_prices(items) for label, items in grouped.items()}


def summarize_by_trim(cars: Sequence[dict[str, Any]]) -> dict[str, PriceSummary]:
    """Group cars by trim (`Badge`) and summarize prices, ordered by listing count descending."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for car in cars:
        trim = str(car.get("Badge") or "").strip() or "미분류"
        grouped[trim].append(car)

    ordered = sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return {trim: summarize_prices(items) for trim, items in ordered}


def summarize_by_year(cars: Sequence[dict[str, Any]]) -> dict[str, PriceSummary]:
    """Group cars by model year (`FormYear`) and summarize prices, ordered newest numeric first."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for car in cars:
        year = _normalize_form_year(car.get("FormYear")) or "미분류"
        grouped[year].append(car)

    def _year_sort_key(kv: tuple[str, list[dict[str, Any]]]) -> tuple[int, int, str]:
        label = kv[0]
        if label.isdigit():
            return (0, -int(label), label)
        return (1, 0, label)

    ordered = sorted(grouped.items(), key=_year_sort_key)
    return {year: summarize_prices(items) for year, items in ordered}


def estimate_price_at_mileage(
    cars: Sequence[dict[str, Any]],
    target_mileage_km: int,
) -> float | None:
    """Estimate market price at `target_mileage_km` via OLS linear regression on (Mileage, Price)."""
    pairs: list[tuple[float, float]] = []
    for car in cars:
        mileage = _to_float(car.get("Mileage"))
        price = _to_float(car.get("Price"))
        if mileage is not None and price is not None and mileage >= 0 and price > 0:
            pairs.append((mileage, price))

    if len(pairs) < 2:
        return None

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)

    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return None

    slope = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / denom
    intercept = mean_y - slope * mean_x
    return max(0.0, round(intercept + slope * float(target_mileage_km), 1))


def analyze_market(
    cars: Sequence[dict[str, Any]],
    *,
    target_mileage_km: int | None = None,
    mileage_window_km: int = 20_000,
    buckets: Sequence[tuple[str, int, int | None]] | None = None,
) -> dict[str, Any]:
    """Produce a comprehensive market-price analysis dictionary."""
    overall = summarize_prices(cars)
    by_mileage_bucket = summarize_by_mileage_buckets(cars, buckets=buckets)
    by_trim = summarize_by_trim(cars)
    by_year = summarize_by_year(cars)

    target_windows: dict[str, PriceSummary] = {}
    estimated_price: float | None = None

    if target_mileage_km is not None:
        window_10k = [
            c
            for c in cars
            if (m := _to_float(c.get("Mileage"))) is not None
            and m >= 0
            and (target_mileage_km - 10_000) <= m <= (target_mileage_km + 10_000)
        ]
        window_20k = [
            c
            for c in cars
            if (m := _to_float(c.get("Mileage"))) is not None
            and m >= 0
            and (target_mileage_km - 20_000) <= m <= (target_mileage_km + 20_000)
        ]
        window_custom = [
            c
            for c in cars
            if (m := _to_float(c.get("Mileage"))) is not None
            and m >= 0
            and (target_mileage_km - mileage_window_km) <= m <= (target_mileage_km + mileage_window_km)
        ]
        at_or_above = [
            c
            for c in cars
            if (m := _to_float(c.get("Mileage"))) is not None
            and m >= 0
            and m >= target_mileage_km
        ]

        target_windows = {
            "plus_minus_10k": summarize_prices(window_10k),
            "plus_minus_20k": summarize_prices(window_20k),
            "custom_window": summarize_prices(window_custom),
            "at_or_above_target": summarize_prices(at_or_above),
        }
        estimated_price = estimate_price_at_mileage(cars, target_mileage_km)

    return {
        "total_count": len(cars),
        "overall": overall,
        "by_mileage_bucket": by_mileage_bucket,
        "by_trim": by_trim,
        "by_year": by_year,
        "target_mileage_km": target_mileage_km,
        "mileage_window_km": mileage_window_km,
        "target_windows": target_windows,
        "estimated_price": estimated_price,
    }


def _fmt_price(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:,.1f}만원"


def _fmt_summary_line(summary: PriceSummary) -> str:
    if summary.count == 0:
        return "매물 없음 (0대)"
    stdev_str = f", 표준편차 {summary.stdev:,.1f}" if summary.stdev is not None else ""
    return (
        f"{summary.count}대 | "
        f"평균 {_fmt_price(summary.mean)} | "
        f"중앙값 {_fmt_price(summary.median)} | "
        f"최소~최대 {_fmt_price(summary.min_price)} ~ {_fmt_price(summary.max_price)} | "
        f"P25~P75 {_fmt_price(summary.p25)} ~ {_fmt_price(summary.p75)}"
        f"{stdev_str}"
    )


def format_market_report(
    analysis: dict[str, Any],
    title: str = "중고차 시세 분석",
) -> str:
    """Format an `analyze_market` result into a readable Korean summary report."""
    lines: list[str] = [
        f"=== {title} ===",
        f"전체 시세: {_fmt_summary_line(analysis['overall'])}",
    ]

    target_km = analysis.get("target_mileage_km")
    if target_km is not None:
        lines.append("")
        lines.append(f"[목표 주행거리 {target_km:,}km 기준]")
        windows: dict[str, PriceSummary] = analysis.get("target_windows") or {}
        if "plus_minus_10k" in windows:
            lines.append(f"  - ±1만km 구간: {_fmt_summary_line(windows['plus_minus_10k'])}")
        if "plus_minus_20k" in windows:
            lines.append(f"  - ±2만km 구간: {_fmt_summary_line(windows['plus_minus_20k'])}")
        custom_km = analysis.get("mileage_window_km")
        if custom_km not in (None, 10_000, 20_000) and "custom_window" in windows:
            lines.append(f"  - ±{custom_km:,}km 구간: {_fmt_summary_line(windows['custom_window'])}")
        if "at_or_above_target" in windows:
            lines.append(f"  - {target_km:,}km 이상: {_fmt_summary_line(windows['at_or_above_target'])}")
        est = analysis.get("estimated_price")
        lines.append(f"  - 선형회귀 추정가: {_fmt_price(est)}")

    by_bucket: dict[str, PriceSummary] = analysis.get("by_mileage_bucket") or {}
    if by_bucket:
        lines.append("")
        lines.append("[주행거리 구간별 시세]")
        for label, summary in by_bucket.items():
            lines.append(f"  - {label}: {_fmt_summary_line(summary)}")

    by_trim: dict[str, PriceSummary] = analysis.get("by_trim") or {}
    if by_trim:
        lines.append("")
        lines.append("[트림(Badge)별 시세]")
        for trim, summary in by_trim.items():
            lines.append(f"  - {trim}: {_fmt_summary_line(summary)}")

    by_year: dict[str, PriceSummary] = analysis.get("by_year") or {}
    if len(by_year) > 1:
        lines.append("")
        lines.append("[연식(FormYear)별 시세]")
        for year, summary in by_year.items():
            label = f"{year}년형" if str(year).isdigit() else str(year)
            lines.append(f"  - {label}: {_fmt_summary_line(summary)}")

    return "\n".join(lines)

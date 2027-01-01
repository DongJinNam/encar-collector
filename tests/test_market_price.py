"""Unit tests for market_price filtering, statistics, regression, and report formatting."""

from __future__ import annotations

import math

import pytest

from market_price import (
    PriceSummary,
    analyze_market,
    estimate_price_at_mileage,
    filter_market_cars,
    format_market_report,
    summarize_by_mileage_buckets,
    summarize_by_trim,
    summarize_by_year,
    summarize_prices,
)


def _sample_cars() -> list[dict[str, object]]:
    return [
        {
            "Id": "1",
            "FormYear": "2022",
            "Year": 202203.0,
            "Mileage": 30_000,
            "Price": 1700,
            "SellType": "일반",
            "Badge": "2.0 LPe RE 시그니처",
        },
        {
            "Id": "2",
            "FormYear": "2022",
            "Year": 202208.0,
            "Mileage": 60_000,
            "Price": 1500,
            "SellType": "일반",
            "Badge": "2.0 LPe LE 시그니처",
        },
        {
            "Id": "3",
            "FormYear": "2022",
            "Year": 202111.0,
            "Mileage": 95_000,
            "Price": 1300,
            "SellType": "일반",
            "Badge": "2.0 LPe RE 시그니처",
        },
        {
            "Id": "4",
            "FormYear": "2022",
            "Year": 202206.0,
            "Mileage": 130_000,
            "Price": 1100,
            "SellType": "일반",
            "Badge": "2.0 LPe SE",
        },
        # Excluded by default: 0 price
        {
            "Id": "5",
            "FormYear": "2022",
            "Year": 202205.0,
            "Mileage": 50_000,
            "Price": 0,
            "SellType": "일반",
            "Badge": "2.0 LPe RE 시그니처",
        },
        # Excluded by default: lease
        {
            "Id": "6",
            "FormYear": "2022",
            "Year": 202205.0,
            "Mileage": 50_000,
            "Price": 1400,
            "SellType": "리스",
            "Badge": "2.0 LPe RE 시그니처",
        },
        # Excluded by default: rent
        {
            "Id": "7",
            "FormYear": "2022",
            "Year": 202205.0,
            "Mileage": 50_000,
            "Price": 1450,
            "SellType": "렌트",
            "Badge": "2.0 LPe LE 시그니처",
        },
        # Different FormYear
        {
            "Id": "8",
            "FormYear": "2021",
            "Year": 202107.0,
            "Mileage": 80_000,
            "Price": 1200,
            "SellType": "일반",
            "Badge": "2.0 LPe LE 시그니처",
        },
    ]


class TestFilterMarketCars:
    def test_excludes_zero_price_lease_and_rent_by_default(self) -> None:
        filtered = filter_market_cars(_sample_cars())
        assert [c["Id"] for c in filtered] == ["1", "2", "3", "4", "8"]

    def test_sell_type_none_includes_lease_and_rent(self) -> None:
        filtered = filter_market_cars(_sample_cars(), sell_type=None)
        assert [c["Id"] for c in filtered] == ["1", "2", "3", "4", "6", "7", "8"]

    def test_form_year_and_reg_year_filtering(self) -> None:
        by_form = filter_market_cars(_sample_cars(), form_year=2022)
        assert [c["Id"] for c in by_form] == ["1", "2", "3", "4"]

        by_reg = filter_market_cars(_sample_cars(), reg_year=2022)
        assert [c["Id"] for c in by_reg] == ["1", "2", "4"]

        by_both = filter_market_cars(_sample_cars(), form_year="2022", reg_year="2022")
        assert [c["Id"] for c in by_both] == ["1", "2", "4"]

    def test_mileage_and_min_price_bounds(self) -> None:
        filtered = filter_market_cars(
            _sample_cars(),
            mileage_min=50_000,
            mileage_max=100_000,
            min_price=1250,
        )
        assert [c["Id"] for c in filtered] == ["2", "3"]

    def test_handles_invalid_price_year_and_missing_mileage(self) -> None:
        edge_cars = [
            {"Id": "a", "Price": math.nan, "SellType": "일반", "Mileage": 10_000},
            {"Id": "b", "Price": math.inf, "SellType": "일반", "Mileage": 10_000},
            {"Id": "c", "Price": "bad", "SellType": "일반", "Mileage": 10_000},
            {"Id": "d", "Price": 1000, "SellType": "일반", "Mileage": None, "Year": 2022},
            {"Id": "e", "Price": 1000, "SellType": "일반", "Mileage": 10_000, "Year": 2022},
        ]
        assert [c["Id"] for c in filter_market_cars(edge_cars, mileage_min=0, reg_year=2022)] == ["e"]


class TestSummarizePrices:
    def test_empty_list(self) -> None:
        summary = summarize_prices([])
        assert summary == PriceSummary(count=0)
        assert summary.to_dict()["count"] == 0
        assert summary.to_dict()["mean"] is None

    def test_single_item(self) -> None:
        summary = summarize_prices([{"Price": 1500}])
        assert summary.count == 1
        assert summary.mean == 1500.0
        assert summary.median == 1500.0
        assert summary.min_price == 1500.0
        assert summary.max_price == 1500.0
        assert summary.p25 == 1500.0
        assert summary.p75 == 1500.0
        assert summary.stdev is None

    def test_multiple_items_quartiles_and_stdev(self) -> None:
        cars = [
            {"Price": 1000},
            {"Price": 1200},
            {"Price": 1400},
            {"Price": 1600},
            {"Price": 0},  # ignored
            {"Price": None},  # ignored
        ]
        summary = summarize_prices(cars)
        assert summary.count == 4
        assert summary.mean == 1300.0
        assert summary.median == 1300.0
        assert summary.min_price == 1000.0
        assert summary.max_price == 1600.0
        assert summary.p25 == 1150.0
        assert summary.p75 == 1450.0
        assert summary.stdev == pytest.approx(258.2, abs=0.1)


class TestGroupedSummaries:
    def test_summarize_by_mileage_buckets_boundaries(self) -> None:
        cars = [
            {"Mileage": 0, "Price": 2000},
            {"Mileage": 49_999, "Price": 1800},
            {"Mileage": 50_000, "Price": 1600},  # exact lower bound -> 5~8만km
            {"Mileage": 80_000, "Price": 1400},  # exact lower bound -> 8~12만km
            {"Mileage": 120_000, "Price": 1200},  # exact lower bound -> 12만km+
            {"Mileage": -100, "Price": 999},  # skipped
            {"Mileage": None, "Price": 999},  # skipped
        ]
        buckets = summarize_by_mileage_buckets(cars)
        assert list(buckets.keys()) == ["0~5만km", "5~8만km", "8~12만km", "12만km+"]
        assert buckets["0~5만km"].count == 2
        assert buckets["0~5만km"].mean == 1900.0
        assert buckets["5~8만km"].count == 1
        assert buckets["5~8만km"].mean == 1600.0
        assert buckets["8~12만km"].count == 1
        assert buckets["8~12만km"].mean == 1400.0
        assert buckets["12만km+"].count == 1
        assert buckets["12만km+"].mean == 1200.0

    def test_summarize_by_custom_mileage_buckets(self) -> None:
        cars = [{"Mileage": 15_000, "Price": 1900}, {"Mileage": 45_000, "Price": 1500}]
        buckets = summarize_by_mileage_buckets(
            cars,
            buckets=[("저주행", 0, 30_000), ("고주행", 30_000, None)],
        )
        assert buckets["저주행"].mean == 1900.0
        assert buckets["고주행"].mean == 1500.0

    def test_summarize_by_trim_ordering_and_fallback(self) -> None:
        cars = [
            {"Badge": "RE", "Price": 1500},
            {"Badge": "RE", "Price": 1600},
            {"Badge": "LE", "Price": 1400},
            {"Badge": "", "Price": 1300},
            {"Price": 1200},
        ]
        trims = summarize_by_trim(cars)
        # RE: 2, 미분류: 2 (tie broken alphabetically: "RE" < "미분류"), LE: 1
        assert list(trims.keys()) == ["RE", "미분류", "LE"]
        assert trims["RE"].count == 2
        assert trims["RE"].mean == 1550.0
        assert trims["미분류"].count == 2
        assert trims["LE"].count == 1

    def test_summarize_by_year_newest_first(self) -> None:
        cars = [
            {"FormYear": "2020", "Price": 1000},
            {"FormYear": "2023", "Price": 1800},
            {"FormYear": 2022.0, "Price": 1500},
            {"FormYear": "2022", "Price": 1600},
            {"FormYear": None, "Price": 900},
        ]
        by_year = summarize_by_year(cars)
        assert list(by_year.keys()) == ["2023", "2022", "2020", "미분류"]
        assert by_year["2022"].count == 2
        assert by_year["2022"].mean == 1550.0
        assert by_year["미분류"].count == 1


class TestEstimatePriceAtMileage:
    def test_exact_linear_regression(self) -> None:
        # True line: price = 2000 - 0.005 * mileage
        cars = [
            {"Mileage": 20_000, "Price": 1900},
            {"Mileage": 60_000, "Price": 1700},
            {"Mileage": 100_000, "Price": 1500},
            {"Mileage": 140_000, "Price": 1300},
        ]
        assert estimate_price_at_mileage(cars, 100_000) == 1500.0
        assert estimate_price_at_mileage(cars, 80_000) == 1600.0

    def test_edge_cases_return_none(self) -> None:
        assert estimate_price_at_mileage([], 100_000) is None
        assert estimate_price_at_mileage([{"Mileage": 50_000, "Price": 1500}], 100_000) is None
        # Zero mileage variance
        same_mileage = [
            {"Mileage": 50_000, "Price": 1500},
            {"Mileage": 50_000, "Price": 1600},
        ]
        assert estimate_price_at_mileage(same_mileage, 100_000) is None
        # Only one valid pair after skipping invalid price/mileage
        only_one_valid = [
            {"Mileage": 50_000, "Price": 1500},
            {"Mileage": -10, "Price": 1400},
            {"Mileage": 80_000, "Price": 0},
        ]
        assert estimate_price_at_mileage(only_one_valid, 100_000) is None


class TestAnalyzeAndFormatReport:
    def test_analyze_market_with_and_without_target(self) -> None:
        clean = filter_market_cars(_sample_cars(), form_year=2022)

        no_target = analyze_market(clean)
        assert no_target["total_count"] == 4
        assert no_target["overall"].mean == 1400.0
        assert no_target["target_windows"] == {}
        assert no_target["estimated_price"] is None

        with_target = analyze_market(clean, target_mileage_km=100_000, mileage_window_km=15_000)
        assert with_target["target_mileage_km"] == 100_000
        assert with_target["target_windows"]["plus_minus_10k"].count == 1  # 95k
        assert with_target["target_windows"]["plus_minus_20k"].count == 1  # 95k
        assert with_target["target_windows"]["custom_window"].count == 1  # 85k..115k
        assert with_target["target_windows"]["at_or_above_target"].count == 1  # 130k
        assert with_target["estimated_price"] is not None

        report = format_market_report(with_target, title="QM6 2022년형 시세")
        assert "=== QM6 2022년형 시세 ===" in report
        assert "[목표 주행거리 100,000km 기준]" in report
        assert "±1만km 구간" in report
        assert "±2만km 구간" in report
        assert "±15,000km 구간" in report
        assert "100,000km 이상" in report
        assert "선형회귀 추정가" in report
        assert "[주행거리 구간별 시세]" in report
        assert "[트림(Badge)별 시세]" in report
        # Only 1 FormYear -> year breakdown omitted
        assert "[연식(FormYear)별 시세]" not in report

    def test_format_market_report_multi_year_and_empty(self) -> None:
        clean_all_years = filter_market_cars(_sample_cars())
        clean_all_years.append({"FormYear": None, "Mileage": 50_000, "Price": 1200, "SellType": "일반"})
        analysis = analyze_market(clean_all_years)
        report = format_market_report(analysis)
        assert "[연식(FormYear)별 시세]" in report
        assert "2022년형" in report
        assert "2021년형" in report
        assert "  - 미분류:" in report
        assert "미분류년형" not in report

        empty_report = format_market_report(analyze_market([]), title="빈 결과")
        assert "매물 없음 (0대)" in empty_report

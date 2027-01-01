"""Command-line interface for Encar vehicle collection, 1-owner filtering, and market-price analysis."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

import constants
from encar_crawler import (
    EncarAPIError,
    EncarClient,
    build_search_filter,
    extract_vehicle_id,
    remove_unused_field,
)
from market_price import (
    PriceSummary,
    analyze_market,
    filter_market_cars,
    format_market_report,
)


def _serialize_analysis(obj: Any) -> Any:
    if isinstance(obj, PriceSummary):
        return obj.to_dict()
    if isinstance(obj, dict):
        return {k: _serialize_analysis(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize_analysis(v) for v in obj]
    return obj


def _parse_fuel_args(fuel_args: Sequence[str] | None) -> list[str] | None:
    if not fuel_args:
        return None
    fuels: list[str] = []
    for item in fuel_args:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                fuels.append(cleaned)
    return fuels or None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="encar-collector",
        description="엔카 중고차 매물 조회, 1인 신조 보험이력 필터링 및 시세 분석 CLI",
    )
    parser.add_argument("--manufacturer", help="제조사 (예: 현대, 기아, 르노, 쌍용, 쉐보레)")
    parser.add_argument("--model", help="모델 그룹 (예: QM6, 그랜저, 쏘렌토)")
    parser.add_argument(
        "--fuel",
        action="append",
        help="연료 (반복 지정 또는 쉼표 구분 가능, 예: LPG, 'LPG(일반인 구입)', 가솔린)",
    )
    parser.add_argument("--year", type=int, help="조회 연식/등록연도 (YYYY, 예: 2022)")
    parser.add_argument(
        "--year-mode",
        choices=("form", "reg", "both"),
        default="form",
        help="연도 필터 기준: form=형식연도(FormYear), reg=최초등록연도(Year), both=둘 다 일치 (기본: form)",
    )
    parser.add_argument("--mileage-target", type=int, help="시세 기준 목표 주행거리 (km, 예: 100000)")
    parser.add_argument(
        "--mileage-window",
        type=int,
        default=20_000,
        help="목표 주행거리 기준 비교 구간 ±km (기본: 20000)",
    )
    parser.add_argument("--mileage-min", type=int, help="최소 주행거리 (km)")
    parser.add_argument("--mileage-max", type=int, help="최대 주행거리 (km)")

    owner_group = parser.add_mutually_exclusive_group()
    owner_group.add_argument(
        "--one-owner",
        action="store_true",
        help="보험이력 조회 후 1인 신조 차량만 필터링",
    )
    owner_group.add_argument(
        "--all-owners",
        action="store_true",
        help="소유자 변경 횟수와 무관하게 전체 매물 시세 조회 (기본)",
    )
    owner_group.add_argument(
        "--rent",
        action="store_true",
        help="1인 장기렌트 이력 차량 필터링 (보험이력 조회 수행)",
    )
    parser.add_argument(
        "--sell-type",
        default="일반",
        help="판매유형 필터 (기본: 일반, 전체 조회 시 'all')",
    )
    parser.add_argument(
        "--endpoint",
        choices=("premium", "general"),
        default="premium",
        help="엔카 검색 API 엔드포인트 (기본: premium)",
    )
    parser.add_argument(
        "--car-type",
        default="Y",
        help="차량 구분 (Y=국산, N=수입, 기본: Y)",
    )
    parser.add_argument("--output", help="결과 저장 경로 (.xlsx 또는 .json)")
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="보험이력 병렬 조회 워커 수 (기본: 2, 엔카 요청 제한 방지 권장 1~3)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.15,
        help="보험이력 요청 간 대기 시간(초, 기본: 0.15)",
    )
    parser.add_argument(
        "--sort",
        default="ModifiedDate",
        help="정렬 키 (기본: ModifiedDate)",
    )
    parser.add_argument(
        "--limit-pages",
        type=int,
        default=None,
        help="최대 조회 페이지 수 (미지정 시 전체 페이지 자동 조회)",
    )
    parser.add_argument(
        "--raw-filter",
        help="엔카 검색 API 원본 q 필터 문자열 (지정 시 자동 필터 생성 대신 사용)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="상세 로그 출력",
    )
    return parser


def _build_report_title(args: argparse.Namespace) -> str:
    parts: list[str] = []
    if args.manufacturer:
        parts.append(args.manufacturer)
    if args.model:
        parts.append(args.model)
    fuels = _parse_fuel_args(args.fuel)
    if fuels:
        parts.append("/".join(fuels))
    if args.year:
        parts.append(f"{args.year}({args.year_mode})")
    if args.rent:
        parts.append("1인 장기렌트")
    elif args.one_owner:
        parts.append("1인 신조")
    else:
        parts.append("전체 매물")
    return " ".join(parts) + " 시세 분석"


def _ensure_basic_enrichment(cars: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for car in cars:
        item = dict(car)
        car_id = str(item.get("Id") or "")
        if "VehicleId" not in item:
            try:
                item["VehicleId"] = extract_vehicle_id(item)
            except ValueError:
                item["VehicleId"] = car_id
        if "Detail" not in item and (car_id or item.get("VehicleId")):
            item["Detail"] = f"{constants.CAR_DETAIL_URL}{car_id or item['VehicleId']}"
        enriched.append(remove_unused_field(item))
    return enriched


def _export_results(
    output_path: str,
    *,
    cars: Sequence[dict[str, Any]],
    analysis: dict[str, Any],
    search_filter: str,
) -> Path:
    path = Path(output_path)
    suffix = path.suffix.lower()
    if suffix not in {".json", ".xlsx"}:
        raise ValueError(f"Unsupported output extension {suffix!r}; use '.xlsx' or '.json'")

    path.parent.mkdir(parents=True, exist_ok=True)

    if suffix == ".json":
        payload = {
            "search_filter": search_filter,
            "analysis": _serialize_analysis(analysis),
            "cars": list(cars),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    cars_df = pd.DataFrame(cars)
    summary_rows: list[dict[str, Any]] = [
        {"구분": "전체", "항목": "전체 시세", **analysis["overall"].to_dict()}
    ]
    target_km = analysis.get("target_mileage_km")
    if target_km is not None:
        window_labels = {
            "plus_minus_10k": f"{target_km:,}km ±1만km",
            "plus_minus_20k": f"{target_km:,}km ±2만km",
            "custom_window": f"{target_km:,}km ±{analysis.get('mileage_window_km', 0):,}km",
            "at_or_above_target": f"{target_km:,}km 이상",
        }
        for key, summary in (analysis.get("target_windows") or {}).items():
            summary_rows.append(
                {
                    "구분": "목표 주행거리",
                    "항목": window_labels.get(key, key),
                    **summary.to_dict(),
                }
            )
        est = analysis.get("estimated_price")
        if est is not None:
            summary_rows.append(
                {
                    "구분": "목표 주행거리",
                    "항목": f"{target_km:,}km 선형회귀 추정가",
                    "count": analysis["overall"].count,
                    "mean": est,
                }
            )
    for label, summary in (analysis.get("by_mileage_bucket") or {}).items():
        summary_rows.append({"구분": "주행거리 구간", "항목": label, **summary.to_dict()})
    for trim, summary in (analysis.get("by_trim") or {}).items():
        summary_rows.append({"구분": "트림", "항목": trim, **summary.to_dict()})
    for year, summary in (analysis.get("by_year") or {}).items():
        year_label = f"{year}년형" if str(year).isdigit() else str(year)
        summary_rows.append({"구분": "연식", "항목": year_label, **summary.to_dict()})
    summary_df = pd.DataFrame(summary_rows)

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        cars_df.to_excel(writer, sheet_name="cars", index=False)
        summary_df.to_excel(writer, sheet_name="summary", index=False)
    return path


def main(argv: Sequence[str] | None = None, *, client: EncarClient | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.year is not None and not (1900 <= args.year <= 2100):
        parser.error("--year 는 4자리 연도(예: 2022)여야 합니다.")
    if args.mileage_window < 0:
        parser.error("--mileage-window 는 0 이상이어야 합니다.")

    if args.raw_filter:
        search_filter = args.raw_filter
    else:
        if not any([args.manufacturer, args.model, args.fuel, args.year, args.mileage_min, args.mileage_max]):
            parser.error("검색 조건(--manufacturer, --model 등) 또는 --raw-filter 를 지정해주세요.")

        api_year_from: int | None = None
        api_year_to: int | None = None
        if args.year is not None:
            if args.year_mode in ("reg", "both"):
                api_year_from = args.year
                api_year_to = args.year
            else:
                # FormYear vehicles can be registered in late (year-1) or early (year+1)
                api_year_from = args.year - 1
                api_year_to = args.year + 1

        search_filter = build_search_filter(
            manufacturer=args.manufacturer,
            model_group=args.model,
            fuel_type=_parse_fuel_args(args.fuel),
            year_from=api_year_from,
            year_to=api_year_to,
            mileage_min=args.mileage_min,
            mileage_max=args.mileage_max,
            car_type=args.car_type,
        )

    endpoint_path = (
        constants.SEARCH_CAR_LIST_URL_PREMIUM
        if args.endpoint == "premium"
        else constants.SEARCH_CAR_LIST_URL
    )
    search_url = constants.API_ENCAR_URL + endpoint_path

    owns_client = client is None
    active_client = client if client is not None else EncarClient(request_delay=args.delay)
    try:
        raw_cars = active_client.get_car_list(
            search_url,
            search_filter,
            sort_key=args.sort,
            limit=constants.ENCAR_MAX_LIMIT,
            pages=args.limit_pages,
            deduplicate=True,
        )

        sell_type = None if str(args.sell_type).lower() in ("", "all", "none") else args.sell_type
        form_year = args.year if (args.year is not None and args.year_mode in ("form", "both")) else None
        reg_year = args.year if (args.year is not None and args.year_mode in ("reg", "both")) else None

        filtered_cars = filter_market_cars(
            raw_cars,
            form_year=form_year,
            reg_year=reg_year,
            mileage_min=args.mileage_min,
            mileage_max=args.mileage_max,
            sell_type=sell_type,
        )

        if args.one_owner or args.rent:
            final_cars = active_client.get_used_car_alone(
                filtered_cars,
                is_rent=bool(args.rent),
                max_workers=args.workers,
            )
        else:
            final_cars = _ensure_basic_enrichment(filtered_cars)
    except EncarAPIError as exc:
        print(f"[오류] 엔카 API 호출 실패: {exc}", file=sys.stderr)
        return 1
    finally:
        if owns_client:
            active_client.close()

    analysis = analyze_market(
        final_cars,
        target_mileage_km=args.mileage_target,
        mileage_window_km=args.mileage_window,
    )
    title = _build_report_title(args)
    print(format_market_report(analysis, title=title))

    if args.output:
        try:
            saved_path = _export_results(
                args.output,
                cars=final_cars,
                analysis=analysis,
                search_filter=search_filter,
            )
            print(f"\n저장 완료: {saved_path} ({len(final_cars)}건)")
        except (ValueError, OSError) as exc:
            print(f"[오류] 파일 저장 실패: {exc}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

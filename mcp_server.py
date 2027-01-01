"""Model Context Protocol (MCP) server for encar-collector.

Exposes Encar used-car search, 1-owner insurance record lookup, and market-price
analytics as MCP tools, resources, and prompts over Stdio or Streamable HTTP.
"""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import math
import sys
from collections.abc import Sequence
from typing import Any

import constants
from carhistory import CarHistory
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

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - mcp 1.x fallback or missing extra
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except ImportError as exc:
        raise ImportError(
            "MCP SDK is required to run encar-collector-mcp. "
            "Install it with: pip install 'encar-collector[mcp]' (or uv pip install -e '.[mcp]')"
        ) from exc

logger = logging.getLogger(__name__)

_COMPACT_CAR_FIELDS: tuple[str, ...] = (
    "Id",
    "VehicleId",
    "Manufacturer",
    "Model",
    "Badge",
    "BadgeDetail",
    "FormYear",
    "Year",
    "Mileage",
    "Price",
    "FuelType",
    "Transmission",
    "SellType",
    "OfficeCityState",
    "OfficeName",
    "ModifiedDate",
    "Detail",
    "insuranceCheckedAt",
    "OwnerChangeCnt",
    "CarNoChangeCnt",
    "CarUsed",
    "MyAccidentCnt",
    "MyAccidentCost",
    "OtherAccidentCnt",
    "OtherAccidentCost",
)

_PRESET_FILTER_NAMES: tuple[str, ...] = (
    "QM6_LPG_FILTER",
    "QM6_COOL_SEAT_FILTER",
    "QM6_WHITE_COOL_SEAT_FILTER",
    "SM6_COOL_SEAT_FILTER",
    "GRANDEUR_COOL_SEAT_FILTER",
    "SONATA_COOL_SEAT_FILTER",
    "AVANTE_COOL_SEAT_FILTER",
    "TUCSON_COOL_SEAT_FILTER",
    "SANTAFE_COOL_SEAT_FILTER",
    "K7_COOL_SEAT_FILTER",
    "K5_COOL_SEAT_FILTER",
    "K3_COOL_SEAT_FILTER",
    "SORENTO_COOL_SEAT_FILTER",
    "SPORTAGE_COOL_SEAT_FILTER",
    "SELTOS_COOL_SEAT_FILTER",
    "NIRO_COOL_SEAT_FILTER",
    "RAY_FILTER",
    "MORNING_FILTER",
    "KORANDO_COOL_SEAT_FILTER",
    "CHEVROLET_COOL_SEAT_FILTER",
    "MALIBU_COOL_SEAT_FILTER",
    "SUV_COOL_SEAT_FILTER",
    "LPG_COOLSEAT_FILTER",
    "HYBRID_COOLSEAT_FILTER",
)


def _serialize_value(obj: Any) -> Any:
    if isinstance(obj, PriceSummary):
        return obj.to_dict()
    if isinstance(obj, dict):
        return {k: _serialize_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize_value(v) for v in obj]
    return obj


def _parse_fuel(fuel: str | None) -> list[str] | None:
    if not fuel or not fuel.strip():
        return None
    parts = [p.strip() for p in fuel.split(",") if p.strip()]
    return parts or None


def _resolve_search_url(endpoint: str) -> str:
    if endpoint == "premium":
        return constants.API_ENCAR_URL + constants.SEARCH_CAR_LIST_URL_PREMIUM
    if endpoint == "general":
        return constants.API_ENCAR_URL + constants.SEARCH_CAR_LIST_URL
    raise ValueError(f"Unsupported endpoint {endpoint!r}; expected 'premium' or 'general'")


def _mileage_distance_key(car: dict[str, Any], target_mileage: int) -> float:
    raw = car.get("Mileage")
    if raw is None or raw == "":
        return math.inf
    try:
        mileage = float(raw)
    except (TypeError, ValueError):
        return math.inf
    if math.isnan(mileage) or math.isinf(mileage) or mileage < 0:
        return math.inf
    return abs(mileage - float(target_mileage))


def _compact_car(car: dict[str, Any]) -> dict[str, Any]:
    item = dict(car)
    car_id = str(item.get("Id") or "")
    if "VehicleId" not in item:
        try:
            item["VehicleId"] = extract_vehicle_id(item)
        except ValueError:
            item["VehicleId"] = car_id
    if "Detail" not in item and (car_id or item.get("VehicleId")):
        item["Detail"] = f"{constants.CAR_DETAIL_URL}{car_id or item['VehicleId']}"
    remove_unused_field(item)
    return {k: item[k] for k in _COMPACT_CAR_FIELDS if k in item and item[k] is not None}


def _resolve_query_and_year_filters(
    *,
    manufacturer: str | None,
    model: str | None,
    fuel: str | None,
    year: int | None,
    year_mode: str,
    mileage_min: int | None,
    mileage_max: int | None,
    car_type: str,
    raw_filter: str | None,
) -> tuple[str, int | None, int | None]:
    if year_mode not in ("form", "reg", "both"):
        raise ValueError(f"Invalid year_mode {year_mode!r}; expected 'form', 'reg', or 'both'")
    if year is not None and not (1900 <= year <= 2100):
        raise ValueError(f"Invalid year {year!r}; expected 4-digit year (e.g., 2022)")

    if raw_filter and raw_filter.strip():
        search_filter = raw_filter.strip()
    else:
        if not any([manufacturer, model, fuel, year, mileage_min is not None, mileage_max is not None]):
            raise ValueError(
                "At least one search filter (manufacturer, model, fuel, year, mileage_min, "
                "mileage_max) or raw_filter must be provided."
            )
        api_year_from: int | None = None
        api_year_to: int | None = None
        if year is not None:
            if year_mode in ("reg", "both"):
                api_year_from = year
                api_year_to = year
            else:
                api_year_from = year - 1
                api_year_to = year + 1

        search_filter = build_search_filter(
            manufacturer=manufacturer,
            model_group=model,
            fuel_type=_parse_fuel(fuel),
            year_from=api_year_from,
            year_to=api_year_to,
            mileage_min=mileage_min,
            mileage_max=mileage_max,
            car_type=car_type,
        )

    form_year = year if (year is not None and year_mode in ("form", "both")) else None
    reg_year = year if (year is not None and year_mode in ("reg", "both")) else None
    return search_filter, form_year, reg_year


def count_encar_cars_impl(
    *,
    manufacturer: str | None = None,
    model: str | None = None,
    fuel: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    mileage_min: int | None = None,
    mileage_max: int | None = None,
    car_type: str = "Y",
    endpoint: str = "premium",
    raw_filter: str | None = None,
    client: EncarClient | None = None,
) -> dict[str, Any]:
    """Return total Encar listing count matching the provided criteria."""
    search_url = _resolve_search_url(endpoint)
    if raw_filter and raw_filter.strip():
        search_filter = raw_filter.strip()
    else:
        search_filter = build_search_filter(
            manufacturer=manufacturer,
            model_group=model,
            fuel_type=_parse_fuel(fuel),
            year_from=year_from,
            year_to=year_to,
            mileage_min=mileage_min,
            mileage_max=mileage_max,
            car_type=car_type,
        )

    owns_client = client is None
    active_client = client if client is not None else EncarClient()
    try:
        total = active_client.get_car_count(search_url, search_filter)
    finally:
        if owns_client:
            active_client.close()

    return {
        "count": total,
        "endpoint": endpoint,
        "search_filter": search_filter,
    }


def search_encar_cars_impl(
    *,
    manufacturer: str | None = None,
    model: str | None = None,
    fuel: str | None = None,
    year: int | None = None,
    year_mode: str = "form",
    mileage_min: int | None = None,
    mileage_max: int | None = None,
    one_owner: bool = False,
    rent_only: bool = False,
    sell_type: str = "일반",
    car_type: str = "Y",
    endpoint: str = "premium",
    sort: str = "ModifiedDate",
    limit: int = 20,
    max_pages: int = 2,
    workers: int = 2,
    delay: float = 0.15,
    raw_filter: str | None = None,
    client: EncarClient | None = None,
) -> dict[str, Any]:
    """Search Encar listings with optional 1-owner or 1-user-rent insurance filtering."""
    if one_owner and rent_only:
        raise ValueError("one_owner and rent_only are mutually exclusive")
    if limit <= 0 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    if max_pages <= 0 or max_pages > 10:
        raise ValueError("max_pages must be between 1 and 10")

    search_url = _resolve_search_url(endpoint)
    search_filter, form_year, reg_year = _resolve_query_and_year_filters(
        manufacturer=manufacturer,
        model=model,
        fuel=fuel,
        year=year,
        year_mode=year_mode,
        mileage_min=mileage_min,
        mileage_max=mileage_max,
        car_type=car_type,
        raw_filter=raw_filter,
    )

    owns_client = client is None
    active_client = client if client is not None else EncarClient(request_delay=max(0.0, delay))
    try:
        raw_cars = active_client.get_car_list(
            search_url,
            search_filter,
            sort_key=sort,
            limit=constants.ENCAR_MAX_LIMIT,
            pages=max_pages,
            deduplicate=True,
        )
        effective_sell_type = (
            None if str(sell_type).strip().lower() in ("", "all", "none") else sell_type
        )
        filtered = filter_market_cars(
            raw_cars,
            form_year=form_year,
            reg_year=reg_year,
            mileage_min=mileage_min,
            mileage_max=mileage_max,
            sell_type=effective_sell_type,
        )
        if one_owner or rent_only:
            matched = active_client.get_used_car_alone(
                filtered,
                is_rent=rent_only,
                max_workers=max(1, min(workers, 4)),
            )
        else:
            matched = filtered
    finally:
        if owns_client:
            active_client.close()

    compact_cars = [_compact_car(c) for c in matched[:limit]]
    return {
        "total_fetched": len(raw_cars),
        "total_matched": len(matched),
        "returned_count": len(compact_cars),
        "one_owner_filtered": one_owner,
        "rent_only_filtered": rent_only,
        "search_filter": search_filter,
        "cars": compact_cars,
    }


def get_car_insurance_record_impl(
    *,
    vehicle_id: str,
    client: EncarClient | None = None,
) -> dict[str, Any]:
    """Fetch vehicle insurance/ownership history from Encar v1 Readside Record API."""
    cleaned_id = str(vehicle_id).strip()
    if not cleaned_id:
        raise ValueError("vehicle_id must be non-empty")

    owns_client = client is None
    active_client = client if client is not None else EncarClient()
    try:
        record = active_client.get_car_record(cleaned_id)
    finally:
        if owns_client:
            active_client.close()

    if record is None:
        return {
            "found": False,
            "vehicle_id": cleaned_id,
            "detail_url": f"{constants.CAR_DETAIL_URL}{cleaned_id}",
            "message": "보험이력이 공개되지 않았거나 존재하지 않는 vehicle_id입니다.",
        }

    history = CarHistory.from_record_json(cleaned_id, cleaned_id, record)
    return {
        "found": True,
        "vehicle_id": cleaned_id,
        "detail_url": f"{constants.CAR_DETAIL_URL}{cleaned_id}",
        "is_one_owner": history.is_one_owner(),
        "is_single_rent": history.is_single_rent(),
        "summary": history.to_summary_dict(),
    }


def analyze_used_car_market_impl(
    *,
    manufacturer: str | None = None,
    model: str | None = None,
    fuel: str | None = None,
    year: int | None = None,
    year_mode: str = "form",
    mileage_target: int | None = None,
    mileage_window: int = 20_000,
    mileage_min: int | None = None,
    mileage_max: int | None = None,
    one_owner: bool = False,
    rent_only: bool = False,
    sell_type: str = "일반",
    car_type: str = "Y",
    endpoint: str = "premium",
    max_pages: int = 2,
    workers: int = 2,
    delay: float = 0.15,
    include_sample_cars: int = 5,
    raw_filter: str | None = None,
    client: EncarClient | None = None,
) -> dict[str, Any]:
    """Compute market-price statistics (overall, mileage buckets, trims, regression) for Encar cars."""
    if one_owner and rent_only:
        raise ValueError("one_owner and rent_only are mutually exclusive")
    if mileage_window < 0:
        raise ValueError("mileage_window must be >= 0")
    if max_pages <= 0 or max_pages > 10:
        raise ValueError("max_pages must be between 1 and 10")
    if include_sample_cars < 0 or include_sample_cars > 50:
        raise ValueError("include_sample_cars must be between 0 and 50")

    search_url = _resolve_search_url(endpoint)
    search_filter, form_year, reg_year = _resolve_query_and_year_filters(
        manufacturer=manufacturer,
        model=model,
        fuel=fuel,
        year=year,
        year_mode=year_mode,
        mileage_min=mileage_min,
        mileage_max=mileage_max,
        car_type=car_type,
        raw_filter=raw_filter,
    )

    owns_client = client is None
    active_client = client if client is not None else EncarClient(request_delay=max(0.0, delay))
    try:
        raw_cars = active_client.get_car_list(
            search_url,
            search_filter,
            sort_key="ModifiedDate",
            limit=constants.ENCAR_MAX_LIMIT,
            pages=max_pages,
            deduplicate=True,
        )
        effective_sell_type = (
            None if str(sell_type).strip().lower() in ("", "all", "none") else sell_type
        )
        filtered = filter_market_cars(
            raw_cars,
            form_year=form_year,
            reg_year=reg_year,
            mileage_min=mileage_min,
            mileage_max=mileage_max,
            sell_type=effective_sell_type,
        )
        if one_owner or rent_only:
            matched = active_client.get_used_car_alone(
                filtered,
                is_rent=rent_only,
                max_workers=max(1, min(workers, 4)),
            )
        else:
            matched = filtered
    finally:
        if owns_client:
            active_client.close()

    title_parts = [p for p in (manufacturer, model, fuel) if p]
    if year is not None:
        title_parts.append(f"{year}({year_mode})")
    if rent_only:
        title_parts.append("1인 장기렌트")
    elif one_owner:
        title_parts.append("1인 신조")
    else:
        title_parts.append("전체 매물")
    title = " ".join(title_parts) + " 시세 분석"

    analysis = analyze_market(
        matched,
        target_mileage_km=mileage_target,
        mileage_window_km=mileage_window,
    )
    report_text = format_market_report(analysis, title=title)

    sample_pool = matched
    if mileage_target is not None:
        sample_pool = sorted(
            matched,
            key=lambda c: _mileage_distance_key(c, mileage_target),
        )
    sample_cars = [_compact_car(c) for c in sample_pool[:include_sample_cars]]

    return {
        "title": title,
        "search_filter": search_filter,
        "total_fetched": len(raw_cars),
        "total_analyzed": len(matched),
        "report_text": report_text,
        "analysis": _serialize_value(analysis),
        "sample_cars": sample_cars,
    }


def get_aliases_resource() -> str:
    """Return supported Encar manufacturer and fuel aliases as JSON."""
    payload = {
        "manufacturer_aliases": constants.MANUFACTURER_ALIASES,
        "fuel_type_aliases": constants.FUEL_TYPE_ALIASES,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def get_presets_resource() -> str:
    """Return built-in Encar search filter presets as JSON."""
    presets = {name: getattr(constants, name) for name in _PRESET_FILTER_NAMES}
    return json.dumps(presets, ensure_ascii=False, indent=2)


def create_mcp_server() -> Any:
    """Create and configure the encar-collector MCP server instance."""
    server = MCPServer(
        name="encar-collector",
        instructions=(
            "엔카(Encar) 중고차 매물 조회, 1인 신조 보험이력 검증, 주행거리/트림/연식별 시세 분석을 "
            "제공하는 MCP 서버입니다. 가격 단위는 만원, 주행거리 단위는 km입니다. "
            "대량 조회 시 엔카 요청 제한(HTTP 407/429)을 피하기 위해 먼저 count_encar_cars로 "
            "매물 수를 확인하고, one_owner=True 조회 시 workers=2, delay=0.15 이상을 유지하세요."
        ),
    )

    @server.tool()
    def count_encar_cars(
        manufacturer: str | None = None,
        model: str | None = None,
        fuel: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        mileage_min: int | None = None,
        mileage_max: int | None = None,
        car_type: str = "Y",
        endpoint: str = "premium",
        raw_filter: str | None = None,
    ) -> dict[str, Any]:
        """엔카 검색 조건에 일치하는 전체 매물 수를 빠르게 조회합니다.

        Args:
            manufacturer: 제조사 (예: 현대, 기아, 르노, 쌍용, 쉐보레).
            model: 모델 그룹 (예: QM6, 그랜저, 쏘렌토, 아반떼).
            fuel: 연료 (쉼표 구분 가능. 예: LPG, 가솔린, 하이브리드).
            year_from: 최초등록 시작 연도 (YYYY 또는 YYYYMM).
            year_to: 최초등록 종료 연도 (YYYY 또는 YYYYMM).
            mileage_min: 최소 주행거리 (km).
            mileage_max: 최대 주행거리 (km).
            car_type: 차량 구분 (Y=국산, N=수입).
            endpoint: 검색 엔드포인트 ('premium' 또는 'general').
            raw_filter: 엔카 원본 q 필터 문자열 (지정 시 자동 필터 생성 대체).
        """
        try:
            return count_encar_cars_impl(
                manufacturer=manufacturer,
                model=model,
                fuel=fuel,
                year_from=year_from,
                year_to=year_to,
                mileage_min=mileage_min,
                mileage_max=mileage_max,
                car_type=car_type,
                endpoint=endpoint,
                raw_filter=raw_filter,
            )
        except (EncarAPIError, ValueError) as exc:
            raise RuntimeError(f"엔카 매물 수 조회 실패: {exc}") from exc

    @server.tool()
    def search_encar_cars(
        manufacturer: str | None = None,
        model: str | None = None,
        fuel: str | None = None,
        year: int | None = None,
        year_mode: str = "form",
        mileage_min: int | None = None,
        mileage_max: int | None = None,
        one_owner: bool = False,
        rent_only: bool = False,
        sell_type: str = "일반",
        car_type: str = "Y",
        endpoint: str = "premium",
        sort: str = "ModifiedDate",
        limit: int = 20,
        max_pages: int = 2,
        workers: int = 2,
        delay: float = 0.15,
        raw_filter: str | None = None,
    ) -> dict[str, Any]:
        """엔카 중고차 매물 목록을 조회합니다. 필요 시 1인 신조 또는 1인 장기렌트 보험이력 필터링을 수행합니다.

        Args:
            manufacturer: 제조사 (예: 르노, 현대, 기아, KGM, 쉐보레).
            model: 모델 그룹 (예: QM6, 그랜저, 쏘렌토).
            fuel: 연료 (예: LPG, 가솔린, 하이브리드).
            year: 조회 연도 (4자리 YYYY, 예: 2022).
            year_mode: 'form'(형식연도 FormYear), 'reg'(최초등록연도 Year), 'both'.
            mileage_min: 최소 주행거리 (km).
            mileage_max: 최대 주행거리 (km).
            one_owner: True 시 보험이력을 조회하여 1인 신조 차량만 반환 (타임아웃/요청제한 방지를 위해 year·mileage로 범위를 좁히거나 max_pages=1 권장).
            rent_only: True 시 1인 장기렌트 차량만 반환 (one_owner와 동시 사용 불가, 범위 축소 권장).
            sell_type: 판매유형 ('일반' 기본, 리스/렌트 포함 시 'all').
            car_type: 차량 구분 ('Y'=국산, 'N'=수입).
            endpoint: 'premium' 또는 'general'.
            sort: 정렬 키 (기본: 'ModifiedDate').
            limit: 반환할 최대 매물 개수 (1~100, 기본: 20).
            max_pages: 검색 API 최대 페이지 수 (1~10, 기본: 2).
            workers: 보험이력 병렬 워커 수 (1~4, 기본: 2).
            delay: 보험이력 요청 간 대기 시간 초 (기본: 0.15).
            raw_filter: 엔카 원본 q 필터 문자열.
        """
        try:
            return search_encar_cars_impl(
                manufacturer=manufacturer,
                model=model,
                fuel=fuel,
                year=year,
                year_mode=year_mode,
                mileage_min=mileage_min,
                mileage_max=mileage_max,
                one_owner=one_owner,
                rent_only=rent_only,
                sell_type=sell_type,
                car_type=car_type,
                endpoint=endpoint,
                sort=sort,
                limit=limit,
                max_pages=max_pages,
                workers=workers,
                delay=delay,
                raw_filter=raw_filter,
            )
        except (EncarAPIError, ValueError) as exc:
            raise RuntimeError(f"엔카 매물 검색 실패: {exc}") from exc

    @server.tool()
    def get_car_insurance_record(vehicle_id: str) -> dict[str, Any]:
        """특정 엔카 차량의 원본 vehicle_id로 보험이력 및 1인 신조 여부를 조회합니다.

        Args:
            vehicle_id: 엔카 원본 차량 ID (검색 결과의 VehicleId 필드, 8자리 이상 숫자 문자열).
        """
        try:
            return get_car_insurance_record_impl(vehicle_id=vehicle_id)
        except (EncarAPIError, ValueError) as exc:
            raise RuntimeError(f"보험이력 조회 실패: {exc}") from exc

    @server.tool()
    def analyze_used_car_market(
        manufacturer: str | None = None,
        model: str | None = None,
        fuel: str | None = None,
        year: int | None = None,
        year_mode: str = "form",
        mileage_target: int | None = None,
        mileage_window: int = 20_000,
        mileage_min: int | None = None,
        mileage_max: int | None = None,
        one_owner: bool = False,
        rent_only: bool = False,
        sell_type: str = "일반",
        car_type: str = "Y",
        endpoint: str = "premium",
        max_pages: int = 2,
        workers: int = 2,
        delay: float = 0.15,
        include_sample_cars: int = 5,
        raw_filter: str | None = None,
    ) -> dict[str, Any]:
        """엔카 매물을 수집해 평균/중앙값/분위수/주행거리 구간별/트림별 시세와 목표 주행거리 추정가를 분석합니다.

        Args:
            manufacturer: 제조사 (예: 르노, 현대, 기아).
            model: 모델 그룹 (예: QM6, 그랜저, 쏘렌토).
            fuel: 연료 (예: LPG, 가솔린, 하이브리드).
            year: 연도 (YYYY, 예: 2022).
            year_mode: 'form'(형식연도), 'reg'(최초등록연도), 'both'.
            mileage_target: 목표 주행거리 (km, 예: 100000). ±1만/±2만 구간 통계 및 선형회귀 추정가 산출.
            mileage_window: 목표 주행거리 비교 구간 ±km (기본: 20000).
            mileage_min: 최소 주행거리 (km).
            mileage_max: 최대 주행거리 (km).
            one_owner: True 시 1인 신조 매물만으로 시세 산출.
            rent_only: True 시 1인 장기렌트 매물만으로 시세 산출.
            sell_type: 판매유형 (기본: '일반', 전체: 'all').
            car_type: 차량 구분 ('Y'=국산, 'N'=수입).
            endpoint: 'premium' 또는 'general'.
            max_pages: 검색 최대 페이지 수 (1~10, 기본: 2).
            workers: 보험이력 병렬 워커 수 (1~4, 기본: 2).
            delay: 보험이력 요청 간 대기 시간 초 (기본: 0.15).
            include_sample_cars: 목표 주행거리와 가장 가까운 대표 매물 샘플 수 (0~50, 기본: 5).
            raw_filter: 엔카 원본 q 필터 문자열.
        """
        try:
            return analyze_used_car_market_impl(
                manufacturer=manufacturer,
                model=model,
                fuel=fuel,
                year=year,
                year_mode=year_mode,
                mileage_target=mileage_target,
                mileage_window=mileage_window,
                mileage_min=mileage_min,
                mileage_max=mileage_max,
                one_owner=one_owner,
                rent_only=rent_only,
                sell_type=sell_type,
                car_type=car_type,
                endpoint=endpoint,
                max_pages=max_pages,
                workers=workers,
                delay=delay,
                include_sample_cars=include_sample_cars,
                raw_filter=raw_filter,
            )
        except (EncarAPIError, ValueError) as exc:
            raise RuntimeError(f"중고차 시세 분석 실패: {exc}") from exc

    @server.resource("encar://aliases")
    def encar_aliases() -> str:
        """지원하는 엔카 제조사 및 연료 별칭 목록(JSON)."""
        return get_aliases_resource()

    @server.resource("encar://presets")
    def encar_presets() -> str:
        """encar-collector 내장 차종별 검색 필터 프리셋 목록(JSON)."""
        return get_presets_resource()

    @server.prompt()
    def market_price_brief(
        manufacturer: str,
        model: str,
        year: int,
        mileage_target: int = 100_000,
        fuel: str = "",
        one_owner: bool = True,
    ) -> str:
        """특정 차종의 적정 중고차 구매 시세 브리핑을 요청하는 프롬프트 템플릿."""
        fuel_part = f" {fuel}" if fuel.strip() else ""
        owner_part = "1인 신조 한정" if one_owner else "전체 매물 기준"
        return (
            f"엔카(Encar) 실매물 데이터를 조회해서 {manufacturer} {model} {year}년식{fuel_part} "
            f"({owner_part}, 주행거리 {mileage_target:,}km 기준)의 시세를 분석해줘.\n\n"
            "1. 먼저 `analyze_used_car_market` 도구를 호출해 전체/주행거리 구간별/트림별 시세와 "
            "목표 주행거리 기준 평균·중앙값·선형회귀 추정가를 확인해.\n"
            "2. 대표 매물 샘플의 사고이력(내차피해 금액)과 트림을 비교해 합리적인 구매 가격대(만원)를 제시해줘."
        )

    return server


mcp = create_mcp_server()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="encar-collector-mcp",
        description="encar-collector MCP (Model Context Protocol) 서버 실행기",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP 전송 방식 (기본: stdio, 원격 HTTP 연동 시 streamable-http)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="streamable-http 바인딩 호스트 (기본: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="streamable-http 바인딩 포트 (기본: 8000)",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="WARNING",
        help="stderr 로그 레벨 (기본: WARNING)",
    )
    return parser


def _run_server(server: Any, *, transport: str, host: str, port: int) -> None:
    if transport != "streamable-http":
        server.run(transport="stdio")
        return

    run_params = inspect.signature(server.run).parameters
    accepts_kwargs = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in run_params.values()
    )
    if accepts_kwargs or ("host" in run_params and "port" in run_params):
        server.run(transport="streamable-http", host=host, port=port)
    else:
        # mcp 1.x FastMCP configures host/port via server.settings
        settings = getattr(server, "settings", None)
        if settings is not None:
            settings.host = host
            settings.port = port
        server.run(transport="streamable-http")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # IMPORTANT: Stdio MCP servers must NEVER write logs to stdout.
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, args.log_level),
        format="%(levelname)s %(name)s: %(message)s",
    )

    _run_server(mcp, transport=args.transport, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Encar Search API & v1 Readside Record API client and query builder."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests
from requests.adapters import HTTPAdapter

import constants
from carhistory import CarHistory

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

UNUSED_CAR_FIELDS: tuple[str, ...] = (
    "Hotmark",
    "AdWords",
    "Lease",
    "LeaseType",
    "MonthLeasePrice",
    "Deposit",
    "ResidualValue",
    "Powerpack",
    "SalesStatus",
    "HomeServiceProgress",
    "HomeServiceVerification",
)


class EncarAPIError(RuntimeError):
    """Raised when an Encar API request fails or returns an invalid payload."""


def escape_filter_value(value: str) -> str:
    """Escape closing parentheses for Encar query strings: `)` -> `_)` (idempotent)."""
    return re.sub(r"(?<!_)\)", "_)", value)


_MANUFACTURER_ALIASES_LOWER = {k.lower(): v for k, v in constants.MANUFACTURER_ALIASES.items()}
_FUEL_TYPE_ALIASES_LOWER = {k.lower(): v for k, v in constants.FUEL_TYPE_ALIASES.items()}


def resolve_manufacturer(manufacturer: str) -> str:
    """Resolve common manufacturer aliases to Encar's canonical manufacturer name."""
    cleaned = manufacturer.strip()
    return _MANUFACTURER_ALIASES_LOWER.get(cleaned.lower(), cleaned)


def resolve_fuel_type(fuel_type: str) -> str:
    """Resolve common fuel aliases (e.g., LPG) to Encar's canonical fuel name."""
    cleaned = fuel_type.strip()
    return _FUEL_TYPE_ALIASES_LOWER.get(cleaned.lower(), cleaned)


def _normalize_year_bound(year: int | str | None, *, is_end: bool) -> str:
    if year is None:
        return ""
    text = str(year).strip()
    if not text:
        return ""
    if len(text) == 4 and text.isdigit():
        return f"{text}{'12' if is_end else '01'}"
    if len(text) == 6 and text.isdigit():
        return text
    raise ValueError(f"Invalid year bound {year!r}; expected YYYY or YYYYMM")


def build_search_filter(
    *,
    manufacturer: str | None = None,
    model_group: str | None = None,
    fuel_type: str | Sequence[str] | None = None,
    year_from: int | str | None = None,
    year_to: int | str | None = None,
    mileage_min: int | None = None,
    mileage_max: int | None = None,
    colors: Sequence[str] | None = None,
    options: Sequence[str] | None = None,
    require_inspection: bool = False,
    require_record: bool = False,
    car_type: str | None = "Y",
) -> str:
    """Build an Encar search API `q` filter string.

    Note: Encar's `Year.range(YYYYMM..YYYYMM)` filters by registration year-month (`Year`),
    not model year (`FormYear`). Filter `FormYear` client-side via `market_price.filter_market_cars`.
    """
    clauses: list[str] = ["Hidden.N."]

    resolved_mfr = (
        escape_filter_value(resolve_manufacturer(manufacturer))
        if manufacturer and manufacturer.strip()
        else None
    )
    resolved_model = (
        escape_filter_value(model_group.strip())
        if model_group and model_group.strip()
        else None
    )

    if resolved_mfr and resolved_model:
        inner = f"(C.Manufacturer.{resolved_mfr}._.ModelGroup.{resolved_model}.)"
        if car_type:
            clauses.append(f"(C.CarType.{car_type}._.{inner})")
        else:
            clauses.append(inner)
    elif resolved_mfr:
        if car_type:
            clauses.append(f"(C.CarType.{car_type}._.Manufacturer.{resolved_mfr}.)")
        else:
            clauses.append(f"Manufacturer.{resolved_mfr}.")
    else:
        if car_type:
            clauses.append(f"CarType.{car_type}.")
        if resolved_model:
            clauses.append(f"ModelGroup.{resolved_model}.")

    if require_inspection:
        clauses.append("Condition.Inspection.")
    if require_record:
        clauses.append("Condition.Record.")

    if fuel_type is not None:
        fuels_raw = [fuel_type] if isinstance(fuel_type, str) else list(fuel_type)
        fuels = [escape_filter_value(resolve_fuel_type(f)) for f in fuels_raw if str(f).strip()]
        if len(fuels) == 1:
            clauses.append(f"FuelType.{fuels[0]}.")
        elif len(fuels) > 1:
            clauses.append("(Or." + "_.".join(f"FuelType.{f}." for f in fuels) + ")")

    if colors:
        clean_colors = [escape_filter_value(c.strip()) for c in colors if str(c).strip()]
        if len(clean_colors) == 1:
            clauses.append(f"Color.{clean_colors[0]}.")
        elif len(clean_colors) > 1:
            clauses.append("(Or." + "_.".join(f"Color.{c}." for c in clean_colors) + ")")

    if options:
        for opt in options:
            cleaned_opt = str(opt).strip()
            if cleaned_opt:
                clauses.append(f"Options.{escape_filter_value(cleaned_opt)}.")

    start_ym = _normalize_year_bound(year_from, is_end=False)
    end_ym = _normalize_year_bound(year_to, is_end=True)
    if start_ym or end_ym:
        clauses.append(f"Year.range({start_ym}..{end_ym}).")

    if mileage_min is not None or mileage_max is not None:
        low = "" if mileage_min is None else str(int(mileage_min))
        high = "" if mileage_max is None else str(int(mileage_max))
        clauses.append(f"Mileage.range({low}..{high}).")

    return "(And." + "_.".join(clauses) + ")"


def extract_vehicle_id(car: dict[str, Any]) -> str:
    """Extract the original Encar vehicle ID from `Photo` (falling back to `Id`).

    Encar's `/v1/readside/record/vehicle/{vehicle_id}/open` requires the original vehicle ID
    rather than a `DUPLICATION` copy ID. The original vehicle ID is embedded in `Photo`
    (e.g., `/carpicture08/pic4328/43281234_` -> `43281234`).
    """
    photo = car.get("Photo")
    if isinstance(photo, str) and photo.strip():
        filename = photo.strip().rstrip("/").split("/")[-1]
        candidate = filename.split("_")[0]
        if candidate.isdigit():
            return candidate

    car_id = car.get("Id")
    if car_id is not None and str(car_id).strip():
        return str(car_id).strip()

    raise ValueError("Cannot extract vehicle ID: car dict is missing both 'Photo' and 'Id'")


def remove_unused_field(car: dict[str, Any]) -> dict[str, Any]:
    """Remove noisy/unused advertising and lease fields from a car dict in place."""
    for field in UNUSED_CAR_FIELDS:
        car.pop(field, None)
    return car


def _deduplicate_cars(cars: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate cars by original vehicle_id, preferring `ServiceCopyCar == 'ORIGINAL'`."""
    by_vid: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for car in cars:
        try:
            vid = extract_vehicle_id(car)
        except ValueError:
            vid = f"__anon_{id(car)}"
        if vid not in by_vid:
            by_vid[vid] = car
            order.append(vid)
        elif (
            by_vid[vid].get("ServiceCopyCar") != "ORIGINAL"
            and car.get("ServiceCopyCar") == "ORIGINAL"
        ):
            by_vid[vid] = car
    return [by_vid[vid] for vid in order]


class EncarClient:
    """HTTP client for Encar Search and Readside Record Open APIs."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        request_delay: float = 0.0,
        headers: dict[str, str] | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.backoff_factor = max(0.0, float(backoff_factor))
        self.request_delay = max(0.0, float(request_delay))
        self._throttle_lock = threading.Lock()
        self._last_request_monotonic = 0.0
        self._owns_session = session is None
        self.session = session if session is not None else requests.Session()
        if self._owns_session:
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
            self.session.mount("https://", adapter)
            self.session.mount("http://", adapter)

        merged_headers = dict(constants.DEFAULT_HEADERS)
        if headers:
            merged_headers.update(headers)
        self.session.headers.update(merged_headers)

    def __enter__(self) -> EncarClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def _request_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        allow_not_found: bool = False,
    ) -> dict[str, Any] | None:
        last_error: Exception | None = None
        total_attempts = self.max_retries + 1

        for attempt in range(total_attempts):
            try:
                response = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                )
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.backoff_factor * (2**attempt)
                    logger.warning(
                        "Transient network error on %s (attempt %d/%d): %s. Retrying in %.2fs",
                        url,
                        attempt + 1,
                        total_attempts,
                        exc,
                        delay,
                    )
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise EncarAPIError(f"Network error requesting {url}: {exc}") from exc
            except requests.RequestException as exc:
                raise EncarAPIError(f"Request error for {url}: {exc}") from exc

            if response.status_code == 404 and allow_not_found:
                return None

            if response.status_code in _RETRYABLE_STATUS_CODES:
                last_error = EncarAPIError(f"HTTP {response.status_code} for {url}")
                if attempt < self.max_retries:
                    delay = self.backoff_factor * (2**attempt)
                    logger.warning(
                        "Retryable HTTP %d on %s (attempt %d/%d). Retrying in %.2fs",
                        response.status_code,
                        url,
                        attempt + 1,
                        total_attempts,
                        delay,
                    )
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise last_error

            if response.status_code >= 400:
                snippet = (response.text or "")[:200]
                raise EncarAPIError(f"HTTP {response.status_code} for {url}: {snippet}")

            try:
                payload = response.json()
            except ValueError as exc:
                raise EncarAPIError(f"Invalid JSON response from {url}: {exc}") from exc

            if not isinstance(payload, dict):
                raise EncarAPIError(
                    f"Unexpected JSON type from {url}: expected dict, got {type(payload).__name__}"
                )
            return payload

        raise EncarAPIError(f"Failed request to {url}: {last_error}")

    def get_car_count(self, url: str, search_filter: str) -> int:
        """Return the total number of listings matching `search_filter`."""
        data = self._request_json(url, params={"count": "true", "q": search_filter})
        if not data or "Count" not in data:
            raise EncarAPIError(f"Missing 'Count' field in response from {url}")
        return int(data["Count"])

    def get_car_list(
        self,
        url: str,
        search_filter: str,
        sort_key: str = "ModifiedDate",
        limit: int = constants.ENCAR_MAX_LIMIT,
        pages: int | None = None,
        *,
        deduplicate: bool = True,
    ) -> list[dict[str, Any]]:
        """Fetch paginated search results from Encar Search API."""
        if limit <= 0 or limit > constants.ENCAR_MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {constants.ENCAR_MAX_LIMIT}, got {limit}")

        if pages is None:
            total_count = self.get_car_count(url, search_filter)
            if total_count <= 0:
                return []
            pages = math.ceil(total_count / limit)
        elif pages <= 0:
            return []

        car_list: list[dict[str, Any]] = []
        for page in range(pages):
            params = {
                "count": "true",
                "q": search_filter,
                "sr": f"|{sort_key}|{page * limit}|{limit}",
            }
            data = self._request_json(url, params=params)
            if not data:
                break
            results = data.get("SearchResults") or []
            if not results:
                break
            car_list.extend(results)
            if len(results) < limit:
                break

        if deduplicate:
            return _deduplicate_cars(car_list)
        return car_list

    def get_car_record(self, vehicle_id: str | int) -> dict[str, Any] | None:
        """Fetch vehicle insurance record JSON from Encar v1 Readside Record API."""
        cleaned_id = str(vehicle_id).strip()
        if not cleaned_id:
            raise ValueError("vehicle_id must be a non-empty string or integer")
        url = constants.RECORD_OPEN_API_URL.format(vehicle_id=cleaned_id)
        return self._request_json(
            url,
            headers=constants.RECORD_API_HEADERS,
            allow_not_found=True,
        )

    def _throttle_request(self) -> None:
        if self.request_delay <= 0:
            return
        with self._throttle_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_monotonic
            if self._last_request_monotonic > 0 and elapsed < self.request_delay:
                time.sleep(self.request_delay - elapsed)
            self._last_request_monotonic = time.monotonic()

    def _inspect_single_car(
        self,
        car: dict[str, Any],
        *,
        is_rent: bool,
        allow_special_accident: bool,
    ) -> dict[str, Any] | None:
        try:
            vehicle_id = extract_vehicle_id(car)
        except ValueError as exc:
            logger.debug("Skipping car without valid ID: %s", exc)
            return None

        self._throttle_request()

        try:
            record = self.get_car_record(vehicle_id)
        except EncarAPIError as exc:
            logger.warning("Failed to fetch insurance record for vehicle %s: %s", vehicle_id, exc)
            return None

        if record is None:
            logger.debug("Insurance record not found (404) for vehicle %s", vehicle_id)
            return None

        car_id = str(car.get("Id") or vehicle_id)
        history = CarHistory.from_record_json(car_id, vehicle_id, record)

        matched = (
            history.is_single_rent(allow_special_accident=allow_special_accident)
            if is_rent
            else history.is_one_owner(allow_special_accident=allow_special_accident)
        )
        if not matched:
            return None

        enriched = dict(car)
        enriched["Detail"] = f"{constants.CAR_DETAIL_URL}{car_id}"
        enriched["VehicleId"] = vehicle_id
        enriched["insuranceCheckedAt"] = history.checked_at
        enriched["OwnerChangeCnt"] = history.car_owner_changed
        enriched["CarNoChangeCnt"] = history.car_num_changed
        enriched["CarUsed"] = history.car_used
        enriched["MyAccidentCnt"] = history.my_accident_cnt
        enriched["MyAccidentCost"] = history.my_accident_cost
        enriched["OtherAccidentCnt"] = history.other_accident_cnt
        enriched["OtherAccidentCost"] = history.other_accident_cost
        return remove_unused_field(enriched)

    def get_used_car_alone(
        self,
        car_list: Sequence[dict[str, Any]],
        is_rent: bool = False,
        *,
        max_workers: int = 2,
        allow_special_accident: bool = False,
    ) -> list[dict[str, Any]]:
        """Filter cars by 1인 신조 (or single-user rent when `is_rent=True`) via Record API."""
        if not car_list:
            return []

        workers = max(1, int(max_workers))
        if workers == 1:
            results = [
                self._inspect_single_car(
                    car,
                    is_rent=is_rent,
                    allow_special_accident=allow_special_accident,
                )
                for car in car_list
            ]
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                results = list(
                    executor.map(
                        lambda c: self._inspect_single_car(
                            c,
                            is_rent=is_rent,
                            allow_special_accident=allow_special_accident,
                        ),
                        car_list,
                    )
                )

        return [item for item in results if item is not None]


def get_car_count(
    url: str,
    filter: str,
    *,
    client: EncarClient | None = None,
) -> int:
    """Backward-compatible wrapper around `EncarClient.get_car_count`."""
    if client is not None:
        return client.get_car_count(url, filter)
    with EncarClient() as default_client:
        return default_client.get_car_count(url, filter)


def get_car_list(
    url: str,
    filter: str,
    sort_key: str = "ModifiedDate",
    limit: int = constants.ENCAR_MAX_LIMIT,
    pages: int | None = None,
    *,
    deduplicate: bool = True,
    client: EncarClient | None = None,
) -> list[dict[str, Any]]:
    """Backward-compatible wrapper around `EncarClient.get_car_list`."""
    if client is not None:
        return client.get_car_list(
            url,
            filter,
            sort_key=sort_key,
            limit=limit,
            pages=pages,
            deduplicate=deduplicate,
        )
    with EncarClient() as default_client:
        return default_client.get_car_list(
            url,
            filter,
            sort_key=sort_key,
            limit=limit,
            pages=pages,
            deduplicate=deduplicate,
        )


def get_used_car_alone(
    car_list: Sequence[dict[str, Any]],
    is_rent: bool = False,
    *,
    max_workers: int = 2,
    allow_special_accident: bool = False,
    client: EncarClient | None = None,
) -> list[dict[str, Any]]:
    """Backward-compatible wrapper around `EncarClient.get_used_car_alone`."""
    if client is not None:
        return client.get_used_car_alone(
            car_list,
            is_rent=is_rent,
            max_workers=max_workers,
            allow_special_accident=allow_special_accident,
        )
    with EncarClient() as default_client:
        return default_client.get_used_car_alone(
            car_list,
            is_rent=is_rent,
            max_workers=max_workers,
            allow_special_accident=allow_special_accident,
        )

"""Unit tests for constants module."""

from __future__ import annotations

import constants


def test_urls_use_https() -> None:
    assert constants.API_ENCAR_URL.startswith("https://")
    assert constants.CAR_DETAIL_URL.startswith("https://")
    assert constants.RECORD_OPEN_API_URL.startswith("https://")
    assert constants.VEHICLE_DETAIL_API_URL.startswith("https://")


def test_headers_use_https_origins_and_referers() -> None:
    assert constants.DEFAULT_HEADERS["Referer"].startswith("https://")
    assert constants.DEFAULT_HEADERS["Origin"].startswith("https://")
    assert constants.RECORD_API_HEADERS["Referer"] == "https://fem.encar.com/"
    assert constants.RECORD_API_HEADERS["Origin"] == "https://fem.encar.com"
    assert "User-Agent" in constants.RECORD_API_HEADERS


def test_endpoint_templates_format_vehicle_id() -> None:
    assert (
        constants.RECORD_OPEN_API_URL.format(vehicle_id="43281234")
        == "https://api.encar.com/v1/readside/record/vehicle/43281234/open"
    )
    assert (
        constants.VEHICLE_DETAIL_API_URL.format(vehicle_id="43281234")
        == "https://api.encar.com/v1/readside/vehicle/43281234"
    )


def test_korando_filter_uses_kg_mobility() -> None:
    assert "Manufacturer.KG모빌리티(쌍용_)." in constants.KORANDO_COOL_SEAT_FILTER
    assert "ModelGroup.코란도." in constants.KORANDO_COOL_SEAT_FILTER


def test_qm6_lpg_filter() -> None:
    assert (
        constants.QM6_LPG_FILTER
        == "(And.Hidden.N._.(C.CarType.Y._.(C.Manufacturer.르노코리아(삼성_)._.ModelGroup.QM6.))_.FuelType.LPG(일반인 구입_).)"
    )


def test_manufacturer_aliases() -> None:
    assert constants.MANUFACTURER_ALIASES["르노"] == "르노코리아(삼성)"
    assert constants.MANUFACTURER_ALIASES["르노삼성"] == "르노코리아(삼성)"
    assert constants.MANUFACTURER_ALIASES["르노코리아"] == "르노코리아(삼성)"
    assert constants.MANUFACTURER_ALIASES["쌍용"] == "KG모빌리티(쌍용)"
    assert constants.MANUFACTURER_ALIASES["KGM"] == "KG모빌리티(쌍용)"
    assert constants.MANUFACTURER_ALIASES["kgm"] == "KG모빌리티(쌍용)"
    assert constants.MANUFACTURER_ALIASES["KG모빌리티"] == "KG모빌리티(쌍용)"
    assert constants.MANUFACTURER_ALIASES["쉐보레"] == "쉐보레(GM대우)"
    assert constants.MANUFACTURER_ALIASES["GM대우"] == "쉐보레(GM대우)"
    assert constants.MANUFACTURER_ALIASES["대우"] == "쉐보레(GM대우)"


def test_fuel_type_aliases() -> None:
    assert constants.FUEL_TYPE_ALIASES["LPG"] == "LPG(일반인 구입)"
    assert constants.FUEL_TYPE_ALIASES["lpg"] == "LPG(일반인 구입)"
    assert constants.FUEL_TYPE_ALIASES["하이브리드"] == "가솔린+전기"
    assert constants.FUEL_TYPE_ALIASES["HEV"] == "가솔린+전기"
    assert constants.FUEL_TYPE_ALIASES["hev"] == "가솔린+전기"


def test_max_limit_constant() -> None:
    assert constants.ENCAR_MAX_LIMIT == 400

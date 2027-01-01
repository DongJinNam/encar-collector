"""Unit tests for encar_crawler query builder, helpers, and mocked EncarClient."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

import constants
import encar_crawler
from encar_crawler import (
    UNUSED_CAR_FIELDS,
    EncarAPIError,
    EncarClient,
    build_search_filter,
    escape_filter_value,
    extract_vehicle_id,
    remove_unused_field,
    resolve_fuel_type,
    resolve_manufacturer,
)


def _mock_response(
    status_code: int = 200,
    json_data: Any = None,
    text: str = "",
    json_error: Exception | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = json_data
    return resp


def _clean_record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "openData": True,
        "regDate": "2026-04-01T12:00:00",
        "loan": 0,
        "business": 0,
        "government": 0,
        "carNoChangeCnt": 0,
        "ownerChangeCnt": 1,
        "myAccidentCnt": 0,
        "myAccidentCost": 0,
        "otherAccidentCnt": 0,
        "otherAccidentCost": 0,
        "totalLossCnt": 0,
        "floodTotalLossCnt": 0,
        "floodPartLossCnt": 0,
        "robberCnt": 0,
        "accidents": [],
    }
    record.update(overrides)
    return record


class TestQueryHelpers:
    def test_escape_filter_value_and_idempotency(self) -> None:
        assert escape_filter_value("르노코리아(삼성)") == "르노코리아(삼성_)"
        assert escape_filter_value("르노코리아(삼성_)") == "르노코리아(삼성_)"
        assert escape_filter_value("LPG(일반인 구입)") == "LPG(일반인 구입_)"
        assert escape_filter_value("현대") == "현대"
        assert escape_filter_value("A(1) B(2_)") == "A(1_) B(2_)"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("르노", "르노코리아(삼성)"),
            (" 르노삼성 ", "르노코리아(삼성)"),
            ("쌍용", "KG모빌리티(쌍용)"),
            ("KGM", "KG모빌리티(쌍용)"),
            ("kgm", "KG모빌리티(쌍용)"),
            ("Kgm", "KG모빌리티(쌍용)"),
            ("쉐보레", "쉐보레(GM대우)"),
            ("현대", "현대"),
        ],
    )
    def test_resolve_manufacturer(self, raw: str, expected: str) -> None:
        assert resolve_manufacturer(raw) == expected

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("LPG", "LPG(일반인 구입)"),
            ("lpg", "LPG(일반인 구입)"),
            ("Lpg", "LPG(일반인 구입)"),
            ("하이브리드", "가솔린+전기"),
            ("HEV", "가솔린+전기"),
            ("hev", "가솔린+전기"),
            ("가솔린", "가솔린"),
        ],
    )
    def test_resolve_fuel_type(self, raw: str, expected: str) -> None:
        assert resolve_fuel_type(raw) == expected

    def test_build_search_filter_matches_qm6_lpg_preset(self) -> None:
        q = build_search_filter(
            manufacturer="르노",
            model_group="QM6",
            fuel_type="LPG",
        )
        assert q == constants.QM6_LPG_FILTER

    def test_build_search_filter_full_combinations(self) -> None:
        q = build_search_filter(
            manufacturer="쌍용",
            model_group="코란도",
            fuel_type=["가솔린", "LPG"],
            year_from=2021,
            year_to="202206",
            mileage_min=30_000,
            mileage_max=120_000,
            colors=["흰색", "검은색"],
            options=["선루프", "통풍시트(운전석)"],
            require_inspection=True,
            require_record=True,
            car_type="Y",
        )
        assert q.startswith("(And.Hidden.N._.")
        assert "(C.CarType.Y._.(C.Manufacturer.KG모빌리티(쌍용_)._.ModelGroup.코란도.))" in q
        assert "Condition.Inspection." in q
        assert "Condition.Record." in q
        assert "(Or.FuelType.가솔린._.FuelType.LPG(일반인 구입_).)" in q
        assert "(Or.Color.흰색._.Color.검은색.)" in q
        assert "Options.선루프." in q
        assert "Options.통풍시트(운전석_)." in q
        assert "Year.range(202101..202206)." in q
        assert "Mileage.range(30000..120000)." in q

    def test_build_search_filter_partial_combinations(self) -> None:
        # Manufacturer only, no car_type
        q_mfr = build_search_filter(manufacturer="현대", car_type=None)
        assert q_mfr == "(And.Hidden.N._.Manufacturer.현대.)"

        # Manufacturer only with car_type
        q_mfr_ct = build_search_filter(manufacturer="현대", car_type="Y")
        assert q_mfr_ct == "(And.Hidden.N._.(C.CarType.Y._.Manufacturer.현대.))"

        # Model only with single color and half-open mileage/year
        q_model = build_search_filter(
            model_group="그랜저",
            colors=["흰색"],
            year_from=2020,
            mileage_max=80_000,
            car_type="N",
        )
        assert "CarType.N." in q_model
        assert "ModelGroup.그랜저." in q_model
        assert "Color.흰색." in q_model
        assert "Year.range(202001..)." in q_model
        assert "Mileage.range(..80000)." in q_model

        # Manufacturer + model without car_type
        q_no_ct = build_search_filter(manufacturer="기아", model_group="K5", car_type=None)
        assert q_no_ct == "(And.Hidden.N._.(C.Manufacturer.기아._.ModelGroup.K5.))"

    def test_build_search_filter_invalid_year_raises(self) -> None:
        with pytest.raises(ValueError, match="Invalid year bound"):
            build_search_filter(manufacturer="현대", year_from="22")


class TestVehicleIdAndCleanup:
    def test_extract_vehicle_id_from_normal_photo(self) -> None:
        car = {"Id": "99999999", "Photo": "/carpicture08/pic4328/43281234_"}
        assert extract_vehicle_id(car) == "43281234"

    def test_extract_vehicle_id_nine_digit_photo(self) -> None:
        car = {"Id": "88888888", "Photo": "/carpicture09/pic12345/123456789_001.jpg"}
        assert extract_vehicle_id(car) == "123456789"

    def test_extract_vehicle_id_missing_or_invalid_photo_falls_back_to_id(self) -> None:
        assert extract_vehicle_id({"Id": "41234567"}) == "41234567"
        assert extract_vehicle_id({"Id": 41234567, "Photo": None}) == "41234567"
        assert extract_vehicle_id({"Id": "41234567", "Photo": "/img/no_digits_here.jpg"}) == "41234567"

    def test_extract_vehicle_id_missing_both_raises(self) -> None:
        with pytest.raises(ValueError, match="missing both 'Photo' and 'Id'"):
            extract_vehicle_id({"Photo": "", "Id": ""})

    def test_remove_unused_field_pops_only_unused_keys(self) -> None:
        car: dict[str, Any] = {
            "Id": "12345678",
            "Price": 1500,
            "Badge": "2.0 LPe RE",
            **{field: "noise" for field in UNUSED_CAR_FIELDS},
        }
        returned = remove_unused_field(car)
        assert returned is car
        for field in UNUSED_CAR_FIELDS:
            assert field not in car
        assert car == {"Id": "12345678", "Price": 1500, "Badge": "2.0 LPe RE"}


class TestEncarClient:
    def test_context_manager_closes_owned_session_only(self) -> None:
        external_session = MagicMock(spec=requests.Session)
        external_session.headers = {}
        with EncarClient(session=external_session) as client:
            assert client.session is external_session
        external_session.close.assert_not_called()

        with EncarClient() as owned_client:
            owned_client.session.close = MagicMock()
            close_spy = owned_client.session.close
        close_spy.assert_called_once()

    def test_get_car_count_success_and_errors(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        session.get.return_value = _mock_response(200, {"Count": 145})

        client = EncarClient(session=session)
        assert client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)") == 145

        session.get.return_value = _mock_response(200, {"SearchResults": []})
        with pytest.raises(EncarAPIError, match="Missing 'Count'"):
            client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")

        session.get.return_value = _mock_response(200, json_error=ValueError("bad json"))
        with pytest.raises(EncarAPIError, match="Invalid JSON"):
            client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")

        session.get.return_value = _mock_response(200, [1, 2, 3])
        with pytest.raises(EncarAPIError, match="Unexpected JSON type"):
            client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")

    def test_get_car_list_auto_pagination_and_deduplication(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}

        # Count = 5 with limit = 2 -> 3 pages
        page0 = [
            {"Id": "9001", "Photo": "/p/1001_", "ServiceCopyCar": "DUPLICATION", "Price": 1500},
            {"Id": "1002", "Photo": "/p/1002_", "ServiceCopyCar": "ORIGINAL", "Price": 1600},
        ]
        page1 = [
            {"Id": "1001", "Photo": "/p/1001_", "ServiceCopyCar": "ORIGINAL", "Price": 1500},
            {"Id": "9002", "Photo": "/p/1002_", "ServiceCopyCar": "DUPLICATION", "Price": 1600},
        ]
        page2 = [
            {"Id": "1003", "Photo": "/p/1003_", "ServiceCopyCar": "ORIGINAL", "Price": 1700},
        ]
        session.get.side_effect = [
            _mock_response(200, {"Count": 5}),
            _mock_response(200, {"SearchResults": page0}),
            _mock_response(200, {"SearchResults": page1}),
            _mock_response(200, {"SearchResults": page2}),
        ]

        client = EncarClient(session=session)
        cars = client.get_car_list("https://api.encar.com/search", "(And.Hidden.N.)", limit=2)

        assert len(cars) == 3
        # Order preserved from first seen (1001, 1002, 1003) and ORIGINAL preferred for both 1001 and 1002
        assert [c["Id"] for c in cars] == ["1001", "1002", "1003"]
        assert all(c["ServiceCopyCar"] == "ORIGINAL" for c in cars)
        assert session.get.call_count == 4

    def test_get_car_list_without_deduplicate_and_edge_cases(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        session.get.return_value = _mock_response(
            200,
            {
                "SearchResults": [
                    {"Id": "9001", "Photo": "/p/1001_", "ServiceCopyCar": "DUPLICATION"},
                    {"Id": "1001", "Photo": "/p/1001_", "ServiceCopyCar": "ORIGINAL"},
                ]
            },
        )
        client = EncarClient(session=session)
        raw = client.get_car_list(
            "https://api.encar.com/search",
            "(And.Hidden.N.)",
            limit=10,
            pages=1,
            deduplicate=False,
        )
        assert len(raw) == 2

        assert client.get_car_list("https://api.encar.com/search", "(And.Hidden.N.)", pages=0) == []

        session.get.return_value = _mock_response(200, {"Count": 0})
        assert client.get_car_list("https://api.encar.com/search", "(And.Hidden.N.)") == []

        with pytest.raises(ValueError, match="limit must be between"):
            client.get_car_list("https://api.encar.com/search", "(And.Hidden.N.)", limit=0)

        with pytest.raises(ValueError, match="limit must be between"):
            client.get_car_list("https://api.encar.com/search", "(And.Hidden.N.)", limit=401)

    def test_get_car_record_200_404_500_and_400(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=2, backoff_factor=0.1)

        # 200 OK
        expected = _clean_record()
        session.get.return_value = _mock_response(200, expected)
        assert client.get_car_record("43281234") == expected
        _, kwargs = session.get.call_args
        assert kwargs["headers"] == constants.RECORD_API_HEADERS

        # 404 returns None
        session.get.return_value = _mock_response(404, text="Not Found")
        assert client.get_car_record("43281234") is None

        # 500 retries then raises EncarAPIError
        session.get.reset_mock()
        session.get.return_value = _mock_response(500, text="Internal Server Error")
        with patch("encar_crawler.time.sleep") as mock_sleep:
            with pytest.raises(EncarAPIError, match="HTTP 500"):
                client.get_car_record("43281234")
        assert session.get.call_count == 3
        assert [c.args[0] for c in mock_sleep.call_args_list] == [0.1, 0.2]

        # 400 fails immediately without retry
        session.get.reset_mock()
        session.get.return_value = _mock_response(400, text="Bad Request")
        with patch("encar_crawler.time.sleep") as mock_sleep:
            with pytest.raises(EncarAPIError, match="HTTP 400"):
                client.get_car_record("43281234")
        assert session.get.call_count == 1
        mock_sleep.assert_not_called()

    def test_retry_backoff_on_transient_429_503_and_timeout(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=3, backoff_factor=0.5)

        session.get.side_effect = [
            _mock_response(429, text="Too Many Requests"),
            _mock_response(503, text="Service Unavailable"),
            requests.Timeout("read timed out"),
            _mock_response(200, {"Count": 7}),
        ]

        with patch("encar_crawler.time.sleep") as mock_sleep:
            count = client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")

        assert count == 7
        assert session.get.call_count == 4
        assert [c.args[0] for c in mock_sleep.call_args_list] == [0.5, 1.0, 2.0]

    def test_exhausted_network_error_and_non_retryable_request_error(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=1, backoff_factor=0.0)

        session.get.side_effect = requests.ConnectionError("connection reset")
        with pytest.raises(EncarAPIError, match="Network error"):
            client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")
        assert session.get.call_count == 2

        session.get.reset_mock()
        session.get.side_effect = requests.RequestException("invalid url")
        with pytest.raises(EncarAPIError, match="Request error"):
            client.get_car_count("https://api.encar.com/search", "(And.Hidden.N.)")
        assert session.get.call_count == 1

    def test_get_used_car_alone_enrichment_filtering_and_graceful_errors(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=0, backoff_factor=0.0)

        cars = [
            # 1) Clean 1-owner car with unused fields
            {
                "Id": "90000001",
                "Photo": "/carpicture08/pic4100/41000001_",
                "Price": 1500,
                "Hotmark": "HOT",
                "Lease": "N",
            },
            # 2) 2-owner car (should be filtered out)
            {
                "Id": "41000002",
                "Photo": "/carpicture08/pic4100/41000002_",
                "Price": 1400,
            },
            # 3) 404 record (should be skipped gracefully)
            {
                "Id": "41000003",
                "Photo": "/carpicture08/pic4100/41000003_",
                "Price": 1300,
            },
            # 4) 500 error (should be skipped gracefully)
            {
                "Id": "41000004",
                "Photo": "/carpicture08/pic4100/41000004_",
                "Price": 1200,
            },
            # 5) Missing Photo and Id (should be skipped gracefully)
            {
                "Price": 1100,
            },
            # 6) Special accident car
            {
                "Id": "41000006",
                "Photo": "/carpicture08/pic4100/41000006_",
                "Price": 1000,
            },
        ]

        records_by_vid = {
            "41000001": _mock_response(
                200,
                _clean_record(
                    ownerChangeCnt=1,
                    carNoChangeCnt=0,
                    myAccidentCnt=1,
                    myAccidentCost=300_000,
                    otherAccidentCnt=0,
                    otherAccidentCost=0,
                ),
            ),
            "41000002": _mock_response(200, _clean_record(ownerChangeCnt=3)),
            "41000003": _mock_response(404, text="not found"),
            "41000004": _mock_response(500, text="server error"),
            "41000006": _mock_response(200, _clean_record(totalLossCnt=1)),
        }

        def fake_get(url: str, **_kwargs: Any) -> MagicMock:
            for vid, resp in records_by_vid.items():
                if f"/{vid}/open" in url:
                    return resp
            raise AssertionError(f"Unexpected URL: {url}")

        session.get.side_effect = fake_get

        # Empty input
        assert client.get_used_car_alone([]) == []

        # Sequential mode
        matched = client.get_used_car_alone(cars, max_workers=1)
        assert len(matched) == 1
        item = matched[0]
        assert item["VehicleId"] == "41000001"
        assert item["Detail"] == f"{constants.CAR_DETAIL_URL}90000001"
        assert item["insuranceCheckedAt"] == "2026-04-01T12:00:00"
        assert item["OwnerChangeCnt"] == 1
        assert item["CarNoChangeCnt"] == 0
        assert item["CarUsed"] is False
        assert item["MyAccidentCnt"] == 1
        assert item["MyAccidentCost"] == 300_000
        assert "Hotmark" not in item
        assert "Lease" not in item
        # Original input dict must not be mutated
        assert "Hotmark" in cars[0]

        # Parallel mode with allow_special_accident=True includes car 6 too
        matched_with_special = client.get_used_car_alone(
            cars,
            max_workers=4,
            allow_special_accident=True,
        )
        assert [c["VehicleId"] for c in matched_with_special] == ["41000001", "41000006"]

    def test_get_used_car_alone_rent_mode(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=0)

        cars = [
            {"Id": "5001", "Photo": "/p/5001_", "Price": 1500},
            {"Id": "5002", "Photo": "/p/5002_", "Price": 1400},
        ]

        def fake_get(url: str, **_kwargs: Any) -> MagicMock:
            if "/5001/open" in url:
                return _mock_response(200, _clean_record(loan=0, carNoChangeCnt=0, ownerChangeCnt=1))
            if "/5002/open" in url:
                return _mock_response(200, _clean_record(loan=1, carNoChangeCnt=1, ownerChangeCnt=1))
            raise AssertionError(url)

        session.get.side_effect = fake_get

        rent_cars = client.get_used_car_alone(cars, is_rent=True, max_workers=1)
        assert [c["VehicleId"] for c in rent_cars] == ["5002"]
        assert rent_cars[0]["CarUsed"] is True

    def test_request_delay_invokes_sleep_per_record(self) -> None:
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        session.get.return_value = _mock_response(200, _clean_record())
        client = EncarClient(session=session, max_retries=0, request_delay=0.1)

        cars = [
            {"Id": "1", "Photo": "/p/1_"},
            {"Id": "2", "Photo": "/p/2_"},
        ]
        # Simulate monotonic clock advancing by 0.02s between request 1 and 2
        with (
            patch("encar_crawler.time.monotonic", side_effect=[10.0, 10.0, 10.02, 10.1]),
            patch("encar_crawler.time.sleep") as mock_sleep,
        ):
            matched = client.get_used_car_alone(cars, max_workers=1)

        assert len(matched) == 2
        assert mock_sleep.call_count == 1
        assert mock_sleep.call_args.args[0] == pytest.approx(0.08)

    def test_resolve_manufacturer_case_insensitive_and_empty_record_id(self) -> None:
        assert encar_crawler.resolve_manufacturer("gm대우") == "쉐보레(GM대우)"
        assert encar_crawler.resolve_manufacturer("kg모빌리티") == "KG모빌리티(쌍용)"
        session = MagicMock(spec=requests.Session)
        session.headers = {}
        client = EncarClient(session=session, max_retries=0)
        with pytest.raises(ValueError, match="non-empty"):
            client.get_car_record("   ")


class TestBackwardCompatWrappers:
    def test_module_wrappers_with_injected_client(self) -> None:
        mock_client = MagicMock(spec=EncarClient)
        mock_client.get_car_count.return_value = 42
        mock_client.get_car_list.return_value = [{"Id": "1"}]
        mock_client.get_used_car_alone.return_value = [{"Id": "1", "VehicleId": "1"}]

        assert encar_crawler.get_car_count("https://api.encar.com/x", "q", client=mock_client) == 42
        mock_client.get_car_count.assert_called_once_with("https://api.encar.com/x", "q")

        res_list = encar_crawler.get_car_list(
            "https://api.encar.com/x",
            "q",
            sort_key="PriceAsc",
            limit=50,
            pages=2,
            deduplicate=False,
            client=mock_client,
        )
        assert res_list == [{"Id": "1"}]
        mock_client.get_car_list.assert_called_once_with(
            "https://api.encar.com/x",
            "q",
            sort_key="PriceAsc",
            limit=50,
            pages=2,
            deduplicate=False,
        )

        res_alone = encar_crawler.get_used_car_alone(
            [{"Id": "1"}],
            True,
            max_workers=2,
            allow_special_accident=True,
            client=mock_client,
        )
        assert res_alone == [{"Id": "1", "VehicleId": "1"}]
        mock_client.get_used_car_alone.assert_called_once_with(
            [{"Id": "1"}],
            is_rent=True,
            max_workers=2,
            allow_special_accident=True,
        )

    def test_module_wrappers_default_client_path(self) -> None:
        fake_client = MagicMock(spec=EncarClient)
        fake_client.__enter__.return_value = fake_client
        fake_client.get_car_count.return_value = 10
        fake_client.get_car_list.return_value = []
        fake_client.get_used_car_alone.return_value = []

        with patch("encar_crawler.EncarClient", return_value=fake_client):
            assert encar_crawler.get_car_count("https://api.encar.com/x", "q") == 10
            assert encar_crawler.get_car_list("https://api.encar.com/x", "q") == []
            assert encar_crawler.get_used_car_alone([]) == []

        assert fake_client.__exit__.call_count == 3

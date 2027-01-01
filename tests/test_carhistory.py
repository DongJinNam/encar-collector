"""Unit tests for CarHistory insurance record parsing and 1-owner filtering."""

from __future__ import annotations

from typing import Any

import pytest

from carhistory import CarHistory


def _base_record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "openData": True,
        "regDate": "2026-04-01T10:00:00",
        "carNo": "123가4567",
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


class TestFromRecordJson:
    @pytest.mark.parametrize("owner_change_cnt", [0, 1])
    def test_clean_one_owner_returns_true(self, owner_change_cnt: int) -> None:
        history = CarHistory.from_record_json(
            "41000001",
            "41000001",
            _base_record(ownerChangeCnt=owner_change_cnt),
        )
        assert history.open_data is True
        assert history.car_used is False
        assert history.car_num_changed == 0
        assert history.car_owner_changed == owner_change_cnt
        assert history.has_unconfirmed_damage is False
        assert history.has_special_accident is False
        assert history.is_one_owner() is True
        assert history.is_single_rent() is False

    def test_owner_change_cnt_two_fails_default_one_owner(self) -> None:
        history = CarHistory.from_record_json(
            "41000002",
            "41000002",
            _base_record(ownerChangeCnt=2),
        )
        assert history.is_one_owner() is False
        assert history.is_one_owner(max_owner_changes=2) is True

    def test_car_no_change_cnt_positive_fails_one_owner(self) -> None:
        history = CarHistory.from_record_json(
            "41000003",
            "41000003",
            _base_record(carNoChangeCnt=1, ownerChangeCnt=0),
        )
        assert history.car_num_changed == 1
        assert history.is_one_owner() is False
        assert history.is_one_owner(max_num_changes=1) is True

    def test_open_data_false_rejected(self) -> None:
        history = CarHistory.from_record_json(
            "41000004",
            "41000004",
            _base_record(openData=False),
        )
        assert history.open_data is False
        assert history.is_one_owner() is False
        assert history.is_single_rent() is False

    def test_open_data_missing_defaults_false(self) -> None:
        record = _base_record()
        record.pop("openData")
        history = CarHistory.from_record_json("41000005", "41000005", record)
        assert history.open_data is False
        assert history.is_one_owner() is False

    @pytest.mark.parametrize("field", ["loan", "business", "government"])
    def test_special_usage_marks_car_used_and_fails_one_owner(self, field: str) -> None:
        history = CarHistory.from_record_json(
            "41000006",
            "41000006",
            _base_record(**{field: 1}),
        )
        assert history.car_used is True
        assert history.is_one_owner() is False

    def test_confirmed_accident_still_passes_one_owner(self) -> None:
        history = CarHistory.from_record_json(
            "41000007",
            "41000007",
            _base_record(
                myAccidentCnt=1,
                myAccidentCost=850_000,
                accidents=[
                    {
                        "type": "2",
                        "date": "2024-03-10",
                        "insuranceBenefit": 850_000,
                        "partCost": 300_000,
                        "laborCost": 250_000,
                        "paintingCost": 300_000,
                    }
                ],
            ),
        )
        assert history.has_unconfirmed_damage is False
        assert history.is_one_owner() is True
        assert "미확정" not in history.my_car_damage

    def test_unconfirmed_damage_via_accidents_array(self) -> None:
        history = CarHistory.from_record_json(
            "41000008",
            "41000008",
            _base_record(
                myAccidentCnt=2,
                myAccidentCost=500_000,
                accidents=[
                    {
                        "insuranceBenefit": 500_000,
                        "partCost": 200_000,
                        "laborCost": 100_000,
                        "paintingCost": 200_000,
                    },
                    {
                        "insuranceBenefit": 0,
                        "partCost": 0,
                        "laborCost": 0,
                        "paintingCost": 0,
                    },
                ],
            ),
        )
        assert history.has_unconfirmed_damage is True
        assert history.is_one_owner() is False
        assert history.is_one_owner(allow_unconfirmed=True) is True

    def test_unconfirmed_damage_via_my_cnt_and_zero_cost(self) -> None:
        history = CarHistory.from_record_json(
            "41000009",
            "41000009",
            _base_record(myAccidentCnt=1, myAccidentCost=0),
        )
        assert history.has_unconfirmed_damage is True
        assert "(미확정)" in history.my_car_damage
        assert history.is_one_owner() is False
        assert history.is_one_owner(allow_unconfirmed=True) is True

    def test_unconfirmed_damage_via_other_cnt_and_zero_cost(self) -> None:
        history = CarHistory.from_record_json(
            "41000010",
            "41000010",
            _base_record(otherAccidentCnt=2, otherAccidentCost=0),
        )
        assert history.has_unconfirmed_damage is True
        assert "(미확정)" in history.other_car_damage
        assert history.is_one_owner() is False
        assert history.is_one_owner(allow_unconfirmed=True) is True

    @pytest.mark.parametrize(
        "field",
        ["totalLossCnt", "floodTotalLossCnt", "floodPartLossCnt", "robberCnt"],
    )
    def test_special_accidents_rejected_by_default(self, field: str) -> None:
        history = CarHistory.from_record_json(
            "41000011",
            "41000011",
            _base_record(**{field: 1}),
        )
        assert history.has_special_accident is True
        assert history.is_one_owner() is False
        assert history.is_one_owner(allow_special_accident=True) is True

    def test_is_single_rent_true_and_false_cases(self) -> None:
        valid_rent = CarHistory.from_record_json(
            "41000012",
            "41000012",
            _base_record(loan=1, carNoChangeCnt=1, ownerChangeCnt=1),
        )
        assert valid_rent.is_single_rent() is True
        assert valid_rent.is_one_owner() is False

        too_many_plate_changes = CarHistory.from_record_json(
            "41000013",
            "41000013",
            _base_record(loan=1, carNoChangeCnt=2, ownerChangeCnt=1),
        )
        assert too_many_plate_changes.is_single_rent() is False

        too_many_owners = CarHistory.from_record_json(
            "41000014",
            "41000014",
            _base_record(loan=1, carNoChangeCnt=1, ownerChangeCnt=2),
        )
        assert too_many_owners.is_single_rent() is False

        unconfirmed_rent = CarHistory.from_record_json(
            "41000015",
            "41000015",
            _base_record(loan=1, myAccidentCnt=1, myAccidentCost=0),
        )
        assert unconfirmed_rent.is_single_rent() is False
        assert unconfirmed_rent.is_single_rent(allow_unconfirmed=True) is True

        flooded_rent = CarHistory.from_record_json(
            "41000016",
            "41000016",
            _base_record(loan=1, floodPartLossCnt=1),
        )
        assert flooded_rent.is_single_rent() is False
        assert flooded_rent.is_single_rent(allow_special_accident=True) is True

        # Taxi (business) and government cars must not pass as 1인 장기렌트
        taxi = CarHistory.from_record_json(
            "41000017",
            "41000017",
            _base_record(loan=0, business=1, carNoChangeCnt=0, ownerChangeCnt=1),
        )
        assert taxi.car_used is True
        assert taxi.is_single_rent() is False

        gov = CarHistory.from_record_json(
            "41000018",
            "41000018",
            _base_record(loan=0, government=1, carNoChangeCnt=0, ownerChangeCnt=1),
        )
        assert gov.car_used is True
        assert gov.is_single_rent() is False

        loan_and_business = CarHistory.from_record_json(
            "41000019",
            "41000019",
            _base_record(loan=1, business=1, carNoChangeCnt=0, ownerChangeCnt=1),
        )
        assert loan_and_business.is_single_rent() is False

    def test_to_summary_dict_contains_expected_fields(self) -> None:
        history = CarHistory.from_record_json(
            "99900001",
            "41000099",
            _base_record(
                myAccidentCnt=1,
                myAccidentCost=450_000,
                otherAccidentCnt=2,
                otherAccidentCost=1_200_000,
            ),
        )
        summary = history.to_summary_dict()
        assert summary == {
            "OriginalCarId": "99900001",
            "VehicleId": "41000099",
            "OpenData": True,
            "insuranceCheckedAt": "2026-04-01T10:00:00",
            "CarUsed": False,
            "CarNoChangeCnt": 0,
            "OwnerChangeCnt": 1,
            "MyAccidentCnt": 1,
            "MyAccidentCost": 450_000,
            "OtherAccidentCnt": 2,
            "OtherAccidentCost": 1_200_000,
            "TotalLossCnt": 0,
            "FloodTotalLossCnt": 0,
            "FloodPartLossCnt": 0,
            "RobberCnt": 0,
            "HasUnconfirmedDamage": False,
            "HasSpecialAccident": False,
        }

    def test_handles_none_and_non_numeric_fields_safely(self) -> None:
        history = CarHistory.from_record_json(
            123,
            456,
            {
                "openData": True,
                "loan": None,
                "business": "",
                "government": "invalid",
                "carNoChangeCnt": None,
                "ownerChangeCnt": "1",
                "accidents": ["not-a-dict"],
            },
        )
        assert history.original_car_id == "123"
        assert history.car_id == "456"
        assert history.car_used is False
        assert history.car_owner_changed == 1
        assert history.accidents == []
        assert history.is_one_owner() is True


class TestLegacyInit:
    def test_legacy_double_digit_changes(self) -> None:
        history = CarHistory(
            "10001",
            "10001",
            car_spec="QM6",
            car_used="없음",
            num_changed="12회 / 10회",
            emergency_accident="전손 0회 / 침수 0회 / 도난 0회",
            my_car_damage="0회 / 0원",
            other_car_damage="0회 / 0원",
        )
        assert history.car_num_changed == 12
        assert history.car_owner_changed == 10
        assert history.car_used is False
        assert history.has_special_accident is False
        assert history.is_one_owner() is False

    def test_legacy_unconfirmed_text_detection(self) -> None:
        h_my = CarHistory(
            "10002",
            "10002",
            car_used="없음",
            num_changed="0회 / 1회",
            my_car_damage="1회 / 미확정",
            other_car_damage="0회 / 0원",
        )
        assert h_my.has_unconfirmed_damage is True
        assert h_my.is_one_owner() is False

        h_other = CarHistory(
            "10003",
            "10003",
            car_used="없음",
            num_changed="0회 / 0회",
            my_car_damage="0회 / 0원",
            other_car_damage="1회 / 미확정",
        )
        assert h_other.has_unconfirmed_damage is True
        assert h_other.is_one_owner() is False

    def test_legacy_car_used_string_and_emergency_text(self) -> None:
        rent_history = CarHistory(
            "10004",
            "10004",
            car_used="대여용도 있음",
            num_changed="1회 / 1회",
            emergency_accident="전손 0회",
        )
        assert rent_history.car_used is True
        assert rent_history.is_one_owner() is False
        assert rent_history.is_single_rent() is True

        damaged_history = CarHistory(
            "10005",
            "10005",
            car_used="없음",
            num_changed="0회 / 0회",
            emergency_accident="전손 1회",
        )
        assert damaged_history.has_special_accident is True
        assert damaged_history.is_one_owner() is False

    def test_str_and_repr_include_key_fields(self) -> None:
        history = CarHistory("100", "200", num_changed="0회 / 1회")
        text = str(history)
        assert "original_car_id=100" in text
        assert "car_id=200" in text
        assert repr(history) == text

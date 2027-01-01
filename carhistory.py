"""Vehicle insurance history model supporting Encar v1 Readside Record API and legacy HTML."""

from __future__ import annotations

import re
from typing import Any

_ACCIDENT_COST_FIELDS = ("insuranceBenefit", "partCost", "laborCost", "paintingCost")


def _extract_first_int(text: str, default: int = 0) -> int:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else default


def _to_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class CarHistory:
    """Parsed vehicle insurance & ownership history."""

    def __init__(
        self,
        original_car_id: str | int,
        car_id: str | int,
        car_spec: str = "",
        car_used: str | bool = "없음",
        num_changed: str = "0회 / 0회",
        emergency_accident: str = "",
        my_car_damage: str = "",
        other_car_damage: str = "",
        *,
        open_data: bool = True,
        checked_at: str | None = None,
        car_num_changed: int | None = None,
        car_owner_changed: int | None = None,
        loan_cnt: int = 0,
        business_cnt: int = 0,
        government_cnt: int = 0,
        my_accident_cnt: int = 0,
        my_accident_cost: int = 0,
        other_accident_cnt: int = 0,
        other_accident_cost: int = 0,
        total_loss_cnt: int = 0,
        flood_total_loss_cnt: int = 0,
        flood_part_loss_cnt: int = 0,
        robber_cnt: int = 0,
        accidents: list[dict[str, Any]] | None = None,
        has_unconfirmed_damage: bool | None = None,
    ) -> None:
        self.original_car_id = str(original_car_id)
        self.car_id = str(car_id)
        self.car_spec = car_spec
        if isinstance(car_used, bool):
            self.car_used = car_used
        else:
            cleaned_used = str(car_used).strip()
            self.car_used = bool(cleaned_used) and cleaned_used != "없음"

        self.num_changed = num_changed
        self.emergency_accident = emergency_accident
        self.my_car_damage = my_car_damage
        self.other_car_damage = other_car_damage

        self.open_data = bool(open_data)
        self.checked_at = checked_at
        self.loan_cnt = _to_int(loan_cnt)
        self.business_cnt = _to_int(business_cnt)
        self.government_cnt = _to_int(government_cnt)

        self.my_accident_cnt = _to_int(my_accident_cnt)
        self.my_accident_cost = _to_int(my_accident_cost)
        self.other_accident_cnt = _to_int(other_accident_cnt)
        self.other_accident_cost = _to_int(other_accident_cost)
        self.total_loss_cnt = _to_int(total_loss_cnt)
        self.flood_total_loss_cnt = _to_int(flood_total_loss_cnt)
        self.flood_part_loss_cnt = _to_int(flood_part_loss_cnt)
        self.robber_cnt = _to_int(robber_cnt)
        self.accidents: list[dict[str, Any]] = list(accidents) if accidents else []

        # Parse 자동차 번호 / 소유자 변경 횟수 safely (supports >=10 changes)
        if car_num_changed is None or car_owner_changed is None:
            parts = str(num_changed).split("/")
            parsed_num = _extract_first_int(parts[0]) if len(parts) >= 1 else 0
            parsed_owner = _extract_first_int(parts[1]) if len(parts) >= 2 else 0
            self.car_num_changed = parsed_num if car_num_changed is None else _to_int(car_num_changed)
            self.car_owner_changed = (
                parsed_owner if car_owner_changed is None else _to_int(car_owner_changed)
            )
        else:
            self.car_num_changed = _to_int(car_num_changed)
            self.car_owner_changed = _to_int(car_owner_changed)

        if has_unconfirmed_damage is None:
            self._has_unconfirmed_damage = (
                "미확정" in str(self.my_car_damage) or "미확정" in str(self.other_car_damage)
            )
        else:
            self._has_unconfirmed_damage = bool(has_unconfirmed_damage)

    @classmethod
    def from_record_json(
        cls,
        original_car_id: str | int,
        car_id: str | int,
        record: dict[str, Any],
    ) -> CarHistory:
        """Build a CarHistory instance from Encar v1 Readside Record API JSON."""
        open_data = bool(record.get("openData", False))
        checked_at = record.get("regDate")

        loan = _to_int(record.get("loan"))
        business = _to_int(record.get("business"))
        government = _to_int(record.get("government"))
        car_used = (loan > 0) or (business > 0) or (government > 0)

        car_num_changed = _to_int(record.get("carNoChangeCnt"))
        car_owner_changed = _to_int(record.get("ownerChangeCnt"))

        my_accident_cnt = _to_int(record.get("myAccidentCnt"))
        my_accident_cost = _to_int(record.get("myAccidentCost"))
        other_accident_cnt = _to_int(record.get("otherAccidentCnt"))
        other_accident_cost = _to_int(record.get("otherAccidentCost"))

        total_loss_cnt = _to_int(record.get("totalLossCnt"))
        flood_total_loss_cnt = _to_int(record.get("floodTotalLossCnt"))
        flood_part_loss_cnt = _to_int(record.get("floodPartLossCnt"))
        robber_cnt = _to_int(record.get("robberCnt"))

        raw_accidents = record.get("accidents")
        accidents = [acc for acc in raw_accidents if isinstance(acc, dict)] if isinstance(raw_accidents, list) else []

        accident_entry_unconfirmed = any(
            all(_to_int(acc.get(field)) == 0 for field in _ACCIDENT_COST_FIELDS)
            for acc in accidents
        )
        my_unconfirmed = my_accident_cnt > 0 and my_accident_cost == 0
        other_unconfirmed = other_accident_cnt > 0 and other_accident_cost == 0
        has_unconfirmed = accident_entry_unconfirmed or my_unconfirmed or other_unconfirmed

        my_damage_text = f"{my_accident_cnt}회 / {my_accident_cost:,}원"
        if my_unconfirmed:
            my_damage_text += " (미확정)"
        other_damage_text = f"{other_accident_cnt}회 / {other_accident_cost:,}원"
        if other_unconfirmed:
            other_damage_text += " (미확정)"

        emergency_text = (
            f"전손 {total_loss_cnt}회 / "
            f"침수(전손 {flood_total_loss_cnt}회, 분손 {flood_part_loss_cnt}회) / "
            f"도난 {robber_cnt}회"
        )

        return cls(
            original_car_id=original_car_id,
            car_id=car_id,
            car_spec=str(record.get("carNo") or ""),
            car_used=car_used,
            num_changed=f"{car_num_changed}회 / {car_owner_changed}회",
            emergency_accident=emergency_text,
            my_car_damage=my_damage_text,
            other_car_damage=other_damage_text,
            open_data=open_data,
            checked_at=checked_at,
            car_num_changed=car_num_changed,
            car_owner_changed=car_owner_changed,
            loan_cnt=loan,
            business_cnt=business,
            government_cnt=government,
            my_accident_cnt=my_accident_cnt,
            my_accident_cost=my_accident_cost,
            other_accident_cnt=other_accident_cnt,
            other_accident_cost=other_accident_cost,
            total_loss_cnt=total_loss_cnt,
            flood_total_loss_cnt=flood_total_loss_cnt,
            flood_part_loss_cnt=flood_part_loss_cnt,
            robber_cnt=robber_cnt,
            accidents=accidents,
            has_unconfirmed_damage=has_unconfirmed,
        )

    @property
    def has_unconfirmed_damage(self) -> bool:
        """True if any accident record has unconfirmed (0/missing) damage cost."""
        return self._has_unconfirmed_damage

    @property
    def has_special_accident(self) -> bool:
        """True if vehicle has total loss, flood (total or partial), or robbery history."""
        if (
            self.total_loss_cnt > 0
            or self.flood_total_loss_cnt > 0
            or self.flood_part_loss_cnt > 0
            or self.robber_cnt > 0
        ):
            return True
        if self.emergency_accident:
            return any(int(n) > 0 for n in re.findall(r"\d+", self.emergency_accident))
        return False

    def is_one_owner(
        self,
        *,
        max_owner_changes: int = 1,
        max_num_changes: int = 0,
        allow_unconfirmed: bool = False,
        allow_special_accident: bool = False,
    ) -> bool:
        """Return True if vehicle satisfies 1인 신조 criteria."""
        if not self.open_data:
            return False
        if self.car_used:
            return False
        if self.car_num_changed > max_num_changes:
            return False
        if self.car_owner_changed > max_owner_changes:
            return False
        if not allow_unconfirmed and self.has_unconfirmed_damage:
            return False
        if not allow_special_accident and self.has_special_accident:
            return False
        return True

    def is_single_rent(
        self,
        *,
        max_owner_changes: int = 1,
        max_num_changes: int = 1,
        allow_unconfirmed: bool = False,
        allow_special_accident: bool = False,
    ) -> bool:
        """Return True if vehicle satisfies 1인 장기렌트 criteria."""
        if not self.open_data:
            return False
        if not self.car_used:
            return False
        if self.business_cnt > 0 or self.government_cnt > 0:
            return False
        if self.car_num_changed > max_num_changes:
            return False
        if self.car_owner_changed > max_owner_changes:
            return False
        if not allow_unconfirmed and self.has_unconfirmed_damage:
            return False
        if not allow_special_accident and self.has_special_accident:
            return False
        return True

    def to_summary_dict(self) -> dict[str, Any]:
        """Return a structured dictionary summarizing key insurance history fields."""
        return {
            "OriginalCarId": self.original_car_id,
            "VehicleId": self.car_id,
            "OpenData": self.open_data,
            "insuranceCheckedAt": self.checked_at,
            "CarUsed": self.car_used,
            "CarNoChangeCnt": self.car_num_changed,
            "OwnerChangeCnt": self.car_owner_changed,
            "MyAccidentCnt": self.my_accident_cnt,
            "MyAccidentCost": self.my_accident_cost,
            "OtherAccidentCnt": self.other_accident_cnt,
            "OtherAccidentCost": self.other_accident_cost,
            "TotalLossCnt": self.total_loss_cnt,
            "FloodTotalLossCnt": self.flood_total_loss_cnt,
            "FloodPartLossCnt": self.flood_part_loss_cnt,
            "RobberCnt": self.robber_cnt,
            "HasUnconfirmedDamage": self.has_unconfirmed_damage,
            "HasSpecialAccident": self.has_special_accident,
        }

    def __str__(self) -> str:
        return (
            f"CarHistory(original_car_id={self.original_car_id}, car_id={self.car_id}, "
            f"open_data={self.open_data}, car_used={self.car_used}, "
            f"num_changed={self.num_changed!r}, my_car_damage={self.my_car_damage!r}, "
            f"other_car_damage={self.other_car_damage!r})"
        )

    def __repr__(self) -> str:
        return self.__str__()

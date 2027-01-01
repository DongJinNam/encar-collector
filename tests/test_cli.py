"""Unit tests for cli.py argument parsing, mocked end-to-end execution, and file exports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

import cli
import constants
import main as main_module
from encar_crawler import EncarAPIError, EncarClient


def _mock_search_cars() -> list[dict[str, Any]]:
    return [
        {
            "Id": "9001",
            "Photo": "/carpicture08/pic4100/41000001_",
            "FormYear": "2022",
            "Year": 202204.0,
            "Mileage": 95_000,
            "Price": 1350,
            "SellType": "일반",
            "Badge": "2.0 LPe RE 시그니처",
            "Hotmark": "HOT",
        },
        {
            "Id": "9002",
            "Photo": "/carpicture08/pic4100/41000002_",
            "FormYear": "2022",
            "Year": 202111.0,
            "Mileage": 105_000,
            "Price": 1250,
            "SellType": "일반",
            "Badge": "2.0 LPe LE 시그니처",
            "Lease": "N",
        },
        {
            "Id": "9003",
            "Photo": "/carpicture08/pic4100/41000003_",
            "FormYear": "2023",
            "Year": 202212.0,
            "Mileage": 40_000,
            "Price": 1650,
            "SellType": "일반",
            "Badge": "2.0 LPe RE 시그니처",
        },
        {
            "Id": "9004",
            "Photo": "/carpicture08/pic4100/41000004_",
            "FormYear": "2022",
            "Year": 202205.0,
            "Mileage": 80_000,
            "Price": 1400,
            "SellType": "리스",
            "Badge": "2.0 LPe RE 시그니처",
        },
    ]


class TestArgumentParsing:
    def test_defaults_and_options(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(
            [
                "--manufacturer",
                "르노",
                "--model",
                "QM6",
                "--fuel",
                "LPG,가솔린",
                "--fuel",
                "하이브리드",
                "--year",
                "2022",
                "--year-mode",
                "both",
                "--mileage-target",
                "100000",
                "--one-owner",
            ]
        )
        assert args.manufacturer == "르노"
        assert args.model == "QM6"
        assert cli._parse_fuel_args(args.fuel) == ["LPG", "가솔린", "하이브리드"]
        assert args.year == 2022
        assert args.year_mode == "both"
        assert args.mileage_target == 100_000
        assert args.one_owner is True
        assert args.all_owners is False
        assert args.sell_type == "일반"
        assert args.endpoint == "premium"

    @pytest.mark.parametrize(
        "flags",
        [
            ["--one-owner", "--all-owners"],
            ["--one-owner", "--rent"],
            ["--all-owners", "--rent"],
        ],
    )
    def test_owner_modes_mutually_exclusive(self, flags: list[str]) -> None:
        parser = cli.build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["--model", "QM6", *flags])
        assert exc_info.value.code == 2


class TestCliExecution:
    def test_stdout_report_and_all_owners_mode(self, capsys: pytest.CaptureFixture[str]) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()

        rc = cli.main(
            [
                "--manufacturer",
                "르노",
                "--model",
                "QM6",
                "--fuel",
                "LPG",
                "--year",
                "2022",
                "--mileage-target",
                "100000",
                "--all-owners",
            ],
            client=client,
        )

        assert rc == 0
        client.get_used_car_alone.assert_not_called()
        call_url, call_filter = client.get_car_list.call_args.args[:2]
        assert call_url == constants.API_ENCAR_URL + constants.SEARCH_CAR_LIST_URL_PREMIUM
        assert "Year.range(202101..202312)." in call_filter
        assert "Manufacturer.르노코리아(삼성_)." in call_filter

        out = capsys.readouterr().out
        assert "=== 르노 QM6 LPG 2022(form) 전체 매물 시세 분석 ===" in out
        # 2022 FormYear + SellType=="일반" -> 9001 (1350) and 9002 (1250) => mean 1300.0만원
        assert "2대 | 평균 1,300.0만원" in out
        assert "목표 주행거리 100,000km 기준" in out

    @pytest.mark.parametrize(
        ("year_mode", "expected_year_range", "expected_count_str"),
        [
            ("form", "Year.range(202101..202312).", "2대"),  # 9001, 9002
            ("reg", "Year.range(202201..202212).", "2대"),  # 9001, 9003
            ("both", "Year.range(202201..202212).", "1대"),  # 9001 only
        ],
    )
    def test_year_modes(
        self,
        year_mode: str,
        expected_year_range: str,
        expected_count_str: str,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()

        rc = cli.main(
            ["--model", "QM6", "--year", "2022", "--year-mode", year_mode],
            client=client,
        )
        assert rc == 0
        _, call_filter = client.get_car_list.call_args.args[:2]
        assert expected_year_range in call_filter
        out = capsys.readouterr().out
        assert f"전체 시세: {expected_count_str} |" in out

    def test_one_owner_and_rent_modes_invoke_record_filter(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()
        client.get_used_car_alone.return_value = [_mock_search_cars()[0]]

        rc1 = cli.main(
            ["--model", "QM6", "--year", "2022", "--one-owner", "--workers", "3"],
            client=client,
        )
        assert rc1 == 0
        assert client.get_used_car_alone.call_args.kwargs == {"is_rent": False, "max_workers": 3}

        rc2 = cli.main(
            ["--model", "QM6", "--year", "2022", "--rent", "--workers", "2"],
            client=client,
        )
        assert rc2 == 0
        assert client.get_used_car_alone.call_args.kwargs == {"is_rent": True, "max_workers": 2}

    def test_raw_filter_sell_type_all_and_general_endpoint(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()

        rc = cli.main(
            [
                "--raw-filter",
                constants.QM6_LPG_FILTER,
                "--sell-type",
                "all",
                "--endpoint",
                "general",
                "--limit-pages",
                "2",
            ],
            client=client,
        )
        assert rc == 0
        call_url, call_filter = client.get_car_list.call_args.args[:2]
        assert call_url == constants.API_ENCAR_URL + constants.SEARCH_CAR_LIST_URL
        assert call_filter == constants.QM6_LPG_FILTER
        assert client.get_car_list.call_args.kwargs["pages"] == 2

    def test_output_json_writes_to_tmp_path(self, tmp_path: Path) -> None:
        out_json = tmp_path / "nested" / "result.json"
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()

        rc = cli.main(
            [
                "--manufacturer",
                "르노",
                "--model",
                "QM6",
                "--year",
                "2022",
                "--mileage-target",
                "100000",
                "--output",
                str(out_json),
            ],
            client=client,
        )

        assert rc == 0
        assert out_json.exists()
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert "search_filter" in payload
        assert payload["analysis"]["overall"]["count"] == 2
        assert payload["analysis"]["overall"]["mean"] == 1300.0
        assert len(payload["cars"]) == 2
        # Basic enrichment & unused field removal occurred
        assert payload["cars"][0]["VehicleId"] == "41000001"
        assert payload["cars"][0]["Detail"] == f"{constants.CAR_DETAIL_URL}9001"
        assert "Hotmark" not in payload["cars"][0]

    def test_output_xlsx_writes_to_tmp_path(self, tmp_path: Path) -> None:
        out_xlsx = tmp_path / "market.xlsx"
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _mock_search_cars()

        rc = cli.main(
            [
                "--manufacturer",
                "르노",
                "--model",
                "QM6",
                "--year",
                "2022",
                "--mileage-target",
                "100000",
                "--output",
                str(out_xlsx),
            ],
            client=client,
        )

        assert rc == 0
        assert out_xlsx.exists()
        excel = pd.ExcelFile(out_xlsx, engine="openpyxl")
        assert set(excel.sheet_names) == {"cars", "summary"}
        cars_df = pd.read_excel(excel, sheet_name="cars")
        summary_df = pd.read_excel(excel, sheet_name="summary")
        assert len(cars_df) == 2
        items = summary_df["항목"].tolist()
        assert "전체 시세" in items
        assert "100,000km ±1만km" in items
        assert "100,000km 선형회귀 추정가" in items
        assert "2022년형" in items

    def test_error_exit_codes(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # 1) Missing required search conditions -> argparse SystemExit(2)
        with pytest.raises(SystemExit) as exc_info:
            cli.main([])
        assert exc_info.value.code == 2

        # 2) EncarAPIError -> returns 1 and writes error to stderr
        failing_client = MagicMock(spec=EncarClient)
        failing_client.get_car_list.side_effect = EncarAPIError("boom")
        rc_api = cli.main(["--model", "QM6"], client=failing_client)
        assert rc_api == 1
        assert "엔카 API 호출 실패" in capsys.readouterr().err

        # 3) Unsupported file extension -> returns 1, writes error, and does not create parent dir
        ok_client = MagicMock(spec=EncarClient)
        ok_client.get_car_list.return_value = _mock_search_cars()
        bad_dir = tmp_path / "should_not_exist"
        bad_output = bad_dir / "out.csv"
        rc_ext = cli.main(["--model", "QM6", "--output", str(bad_output)], client=ok_client)
        assert rc_ext == 1
        assert "파일 저장 실패" in capsys.readouterr().err
        assert not bad_output.exists()
        assert not bad_dir.exists()

        # 4) Invalid --year or negative --mileage-window -> argparse SystemExit(2)
        with pytest.raises(SystemExit) as exc_year:
            cli.main(["--model", "QM6", "--year", "22"], client=ok_client)
        assert exc_year.value.code == 2

        with pytest.raises(SystemExit) as exc_win:
            cli.main(["--model", "QM6", "--mileage-window", "-500"], client=ok_client)
        assert exc_win.value.code == 2

    def test_main_entrypoint_reexports_cli_main(self) -> None:
        assert main_module.main is cli.main

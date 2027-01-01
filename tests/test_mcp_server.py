"""Unit and real Stdio MCP protocol handshake tests for mcp_server.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import constants
import mcp_server
from encar_crawler import EncarClient

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sample_cars() -> list[dict[str, Any]]:
    return [
        {
            "Id": "9001",
            "Photo": "/carpicture08/pic4100/41000001_",
            "Manufacturer": "르노코리아(삼성)",
            "Model": "더 뉴 QM6",
            "Badge": "2.0 LPe RE 시그니처 2WD",
            "FormYear": "2022",
            "Year": 202204.0,
            "Mileage": 98_000,
            "Price": 1550,
            "FuelType": "LPG(일반인 구입)",
            "SellType": "일반",
            "Hotmark": "HOT",
        },
        {
            "Id": "9002",
            "Photo": "/carpicture08/pic4100/41000002_",
            "Manufacturer": "르노코리아(삼성)",
            "Model": "더 뉴 QM6",
            "Badge": "2.0 LPe LE 시그니처 2WD",
            "FormYear": "2022",
            "Year": 202111.0,
            "Mileage": 106_000,
            "Price": 1350,
            "FuelType": "LPG(일반인 구입)",
            "SellType": "일반",
        },
        {
            "Id": "9003",
            "Photo": "/carpicture08/pic4100/41000003_",
            "Manufacturer": "르노코리아(삼성)",
            "Model": "더 뉴 QM6",
            "Badge": "2.0 LPe 프리미에르 2WD",
            "FormYear": "2022",
            "Year": 202202.0,
            "Mileage": 45_000,
            "Price": 1850,
            "FuelType": "LPG(일반인 구입)",
            "SellType": "일반",
        },
        {
            "Id": "9004",
            "Photo": "/carpicture08/pic4100/41000004_",
            "FormYear": "2022",
            "Year": 202205.0,
            "Mileage": 80_000,
            "Price": 1400,
            "SellType": "리스",
        },
    ]


class TestMcpCoreImplementations:
    def test_count_encar_cars_impl(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_count.return_value = 138

        res = mcp_server.count_encar_cars_impl(
            manufacturer="르노",
            model="QM6",
            fuel="LPG",
            year_from=2022,
            year_to=2022,
            client=client,
        )
        assert res["count"] == 138
        assert res["endpoint"] == "premium"
        assert "Manufacturer.르노코리아(삼성_)." in res["search_filter"]
        assert "Year.range(202201..202212)." in res["search_filter"]

        with pytest.raises(ValueError, match="Unsupported endpoint"):
            mcp_server.count_encar_cars_impl(manufacturer="현대", endpoint="invalid", client=client)

    def test_search_encar_cars_impl_all_and_one_owner(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _sample_cars()

        res = mcp_server.search_encar_cars_impl(
            manufacturer="르노",
            model="QM6",
            fuel="LPG",
            year=2022,
            limit=2,
            client=client,
        )
        assert res["total_fetched"] == 4
        assert res["total_matched"] == 3  # excludes 리스
        assert res["returned_count"] == 2
        assert res["cars"][0]["VehicleId"] == "41000001"
        assert res["cars"][0]["Detail"] == f"{constants.CAR_DETAIL_URL}9001"
        assert "Hotmark" not in res["cars"][0]

        client.get_used_car_alone.return_value = [_sample_cars()[0]]
        res_oo = mcp_server.search_encar_cars_impl(
            manufacturer="르노",
            model="QM6",
            year=2022,
            one_owner=True,
            workers=2,
            client=client,
        )
        assert res_oo["one_owner_filtered"] is True
        assert res_oo["total_matched"] == 1
        client.get_used_car_alone.assert_called_once()

    def test_search_encar_cars_validation_errors(self) -> None:
        client = MagicMock(spec=EncarClient)
        with pytest.raises(ValueError, match="mutually exclusive"):
            mcp_server.search_encar_cars_impl(
                model="QM6", one_owner=True, rent_only=True, client=client
            )
        with pytest.raises(ValueError, match="limit"):
            mcp_server.search_encar_cars_impl(model="QM6", limit=500, client=client)
        with pytest.raises(ValueError, match="max_pages"):
            mcp_server.search_encar_cars_impl(model="QM6", max_pages=0, client=client)
        with pytest.raises(ValueError, match="At least one search filter"):
            mcp_server.search_encar_cars_impl(client=client)
        with pytest.raises(ValueError, match="Invalid year"):
            mcp_server.search_encar_cars_impl(model="QM6", year=22, client=client)

    def test_get_car_insurance_record_impl_found_and_not_found(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_record.return_value = {
            "openData": True,
            "regDate": "2026-12-01T10:00:00",
            "carNo": "12가3456",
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

        found = mcp_server.get_car_insurance_record_impl(vehicle_id="41000001", client=client)
        assert found["found"] is True
        assert found["is_one_owner"] is True
        assert found["is_single_rent"] is False
        assert found["summary"]["OwnerChangeCnt"] == 1

        client.get_car_record.return_value = None
        missing = mcp_server.get_car_insurance_record_impl(vehicle_id="99999999", client=client)
        assert missing["found"] is False

        with pytest.raises(ValueError, match="non-empty"):
            mcp_server.get_car_insurance_record_impl(vehicle_id="  ", client=client)

    def test_analyze_used_car_market_impl(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = _sample_cars()

        res = mcp_server.analyze_used_car_market_impl(
            manufacturer="르노",
            model="QM6",
            fuel="LPG",
            year=2022,
            mileage_target=100_000,
            include_sample_cars=2,
            client=client,
        )
        assert res["total_analyzed"] == 3
        assert res["analysis"]["overall"]["count"] == 3
        assert res["analysis"]["target_windows"]["plus_minus_10k"]["count"] == 2
        assert res["analysis"]["target_windows"]["plus_minus_10k"]["mean"] == 1450.0
        assert "100,000km" in res["report_text"]
        # Sample cars should be ordered closest to 100,000 km first (98k, then 106k)
        assert [c["Id"] for c in res["sample_cars"]] == ["9001", "9002"]

    def test_analyze_used_car_market_handles_malformed_mileage_safely(self) -> None:
        client = MagicMock(spec=EncarClient)
        client.get_car_list.return_value = [
            {"Id": "1", "Photo": "/p/1_", "FormYear": "2022", "Mileage": None, "Price": 1500, "SellType": "일반"},
            {"Id": "2", "Photo": "/p/2_", "FormYear": "2022", "Mileage": "N/A", "Price": 1400, "SellType": "일반"},
            {"Id": "3", "Photo": "/p/3_", "FormYear": "2022", "Mileage": 95_000, "Price": 1450, "SellType": "일반"},
        ]

        res = mcp_server.analyze_used_car_market_impl(
            model="QM6",
            year=2022,
            mileage_target=10_000,
            include_sample_cars=3,
            client=client,
        )
        # Valid mileage car must be ranked ahead of None / malformed mileages even for low target
        assert res["sample_cars"][0]["Id"] == "3"

    def test_run_server_supports_mcp_v2_and_v1_http_dispatch(self) -> None:
        # mcp 2.x style (accepts **kwargs)
        calls_v2: list[tuple[str, dict[str, Any]]] = []

        class V2Server:
            def run(self, transport: str = "stdio", **kwargs: Any) -> None:
                calls_v2.append((transport, kwargs))

        mcp_server._run_server(V2Server(), transport="streamable-http", host="0.0.0.0", port=9000)
        assert calls_v2 == [("streamable-http", {"host": "0.0.0.0", "port": 9000})]

        # mcp 1.x FastMCP style (no host/port kwargs; uses server.settings)
        calls_v1: list[str] = []

        class V1Settings:
            host = "127.0.0.1"
            port = 8000

        class V1Server:
            def __init__(self) -> None:
                self.settings = V1Settings()

            def run(self, transport: str = "stdio", mount_path: str | None = None) -> None:
                calls_v1.append(transport)

        srv_v1 = V1Server()
        mcp_server._run_server(srv_v1, transport="streamable-http", host="0.0.0.0", port=9001)
        assert srv_v1.settings.host == "0.0.0.0"
        assert srv_v1.settings.port == 9001
        assert calls_v1 == ["streamable-http"]

    def test_resources_return_valid_json(self) -> None:
        aliases = json.loads(mcp_server.get_aliases_resource())
        assert aliases["manufacturer_aliases"]["르노"] == "르노코리아(삼성)"
        assert aliases["fuel_type_aliases"]["LPG"] == "LPG(일반인 구입)"

        presets = json.loads(mcp_server.get_presets_resource())
        assert "QM6_LPG_FILTER" in presets
        assert "KG모빌리티(쌍용_)" in presets["KORANDO_COOL_SEAT_FILTER"]


class TestMcpStdioHandshake:
    def test_real_stdio_server_handshake_and_discovery(self) -> None:
        """Spawn the real MCP server over stdio and verify MCP protocol compliance."""

        async def _run_session() -> None:
            params = StdioServerParameters(
                command=sys.executable,
                args=[str(REPO_ROOT / "mcp_server.py")],
                cwd=str(REPO_ROOT),
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    init_result = await session.initialize()
                    server_info = getattr(init_result, "server_info", None) or getattr(
                        init_result, "serverInfo", None
                    )
                    assert server_info is not None
                    assert server_info.name == "encar-collector"

                    # 1) Tool discovery
                    tools_result = await session.list_tools()
                    tool_names = {t.name for t in tools_result.tools}
                    assert tool_names == {
                        "count_encar_cars",
                        "search_encar_cars",
                        "get_car_insurance_record",
                        "analyze_used_car_market",
                    }

                    # 2) Resource discovery & read
                    resources_result = await session.list_resources()
                    resource_uris = {str(r.uri) for r in resources_result.resources}
                    assert {"encar://aliases", "encar://presets"}.issubset(resource_uris)

                    alias_read = await session.read_resource("encar://aliases")
                    alias_data = json.loads(alias_read.contents[0].text)
                    assert alias_data["manufacturer_aliases"]["쌍용"] == "KG모빌리티(쌍용)"

                    preset_read = await session.read_resource("encar://presets")
                    preset_data = json.loads(preset_read.contents[0].text)
                    assert "QM6_LPG_FILTER" in preset_data

                    # 3) Prompt discovery & render
                    prompts_result = await session.list_prompts()
                    prompt_names = {p.name for p in prompts_result.prompts}
                    assert "market_price_brief" in prompt_names

                    prompt_res = await session.get_prompt(
                        "market_price_brief",
                        arguments={
                            "manufacturer": "르노",
                            "model": "QM6",
                            "year": "2022",
                            "mileage_target": "100000",
                            "fuel": "LPG",
                        },
                    )
                    assert len(prompt_res.messages) >= 1
                    assert "QM6" in prompt_res.messages[0].content.text

                    # 4) Validation error via tool call returns is_error cleanly without crashing server
                    err_res = await session.call_tool(
                        "search_encar_cars",
                        arguments={"model": "QM6", "one_owner": True, "rent_only": True},
                    )
                    is_err = getattr(err_res, "is_error", None)
                    if is_err is None:
                        is_err = getattr(err_res, "isError", False)
                    assert is_err is True

        anyio.run(_run_session)

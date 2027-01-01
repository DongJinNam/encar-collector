# `encar-collector` MCP (Model Context Protocol) 연동 가이드

`encar-collector`는 공식 Python MCP SDK 기반의 MCP 서버(`encar-collector-mcp`)를 제공합니다.
Antigravity, Claude Desktop, Claude Code, Cursor 등 MCP 호환 AI 클라이언트와 연결하면 자연어 질문만으로 엔카 실매물 검색, 1인 신조 보험이력 검증, 주행거리·트림별 중고차 시세 분석을 실행할 수 있습니다.

---

## 1. 아키텍처 개요

```text
[AI 클라이언트: Antigravity / Claude / Cursor]
        │  JSON-RPC 2.0 (Stdio 또는 Streamable HTTP)
        ▼
[encar-collector-mcp (mcp_server.py)]
        ├── Tools (4)
        │    ├── count_encar_cars          # 조건별 매물 수 빠른 조회
        │    ├── search_encar_cars         # 매물 목록 + 1인 신조/장기렌트 필터링
        │    ├── get_car_insurance_record  # 개별 차량 원본 ID 보험이력 조회
        │    └── analyze_used_car_market   # 시세 통계(평균/중앙값/분위수/구간/트림/선형회귀)
        ├── Resources (2)
        │    ├── encar://aliases           # 제조사/연료 별칭 목록
        │    └── encar://presets           # 내장 차종별 필터 프리셋
        └── Prompts (1)
             └── market_price_brief        # 적정 중고차 구매 시세 브리핑 템플릿
        │
        ▼  HTTPS (EncarClient: 브라우저 헤더 + 재시도 + 스레드 간 요청 간격 제어)
[Encar API: search/car/list/* & v1/readside/record/vehicle/{id}/open]
```

---

## 2. 설치

Python 3.10+ 환경에서 `[mcp]` 또는 `[dev]` 옵션을 포함해 설치합니다.

```shell
git clone https://github.com/DongJinNam/encar-collector.git
cd encar-collector

uv venv --python 3.12
source .venv/bin/activate
uv pip install -e ".[mcp]"
```

설치 후 실행 파일이 정상 생성되었는지 확인합니다:

```shell
which encar-collector-mcp
encar-collector-mcp --help
```

---

## 3. 클라이언트별 연동 설정

아래 예시의 `/ABSOLUTE/PATH/TO/encar-collector`는 실제 로컬 저장소 절대 경로(예: `/Users/dongjin/dongjin-github/encar-collector`)로 바꿔 입력하세요.

### 3-1. Antigravity (`mcp_config.json`)

Antigravity는 `~/.gemini/config/mcp_config.json`(전역) 또는 플러그인 내부 `plugins/<name>/mcp_config.json`에서 MCP 서버를 로드합니다.

#### 방식 A: Stdio 전송 (로컬 권장)

`~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "encar-collector": {
      "command": "/ABSOLUTE/PATH/TO/encar-collector/.venv/bin/encar-collector-mcp",
      "args": []
    }
  }
}
```

#### 방식 B: Streamable HTTP 전송 (로컬 데몬 / 원격 서버)

먼저 서버를 Streamable HTTP 모드로 실행합니다:

```shell
encar-collector-mcp --transport streamable-http --host 127.0.0.1 --port 8000
```

그다음 `~/.gemini/config/mcp_config.json`에 엔드포인트 URL을 등록합니다:

```json
{
  "mcpServers": {
    "encar-collector": {
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

> **연결 상태 확인**:
> - **Antigravity CLI**: `/mcp` 명령어로 연결 상태, 노출된 Tool 목록, 재시작/비활성화를 확인할 수 있습니다.
> - **Antigravity IDE / App**: Plugins > Installed > MCP Servers 메뉴에서 확인합니다.

---

### 3-2. Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
  "mcpServers": {
    "encar-collector": {
      "command": "/ABSOLUTE/PATH/TO/encar-collector/.venv/bin/encar-collector-mcp"
    }
  }
}
```

설정 저장 후 Claude Desktop을 재시작하면 망치(도구) 아이콘에서 `encar-collector`의 4개 도구를 확인할 수 있습니다.

---

### 3-3. Claude Code / Cursor

- **Claude Code CLI 등록**:
  ```shell
  claude mcp add encar-collector -- /ABSOLUTE/PATH/TO/encar-collector/.venv/bin/encar-collector-mcp
  ```
- **Cursor** (`.cursor/mcp.json` 또는 `~/.cursor/mcp.json`):
  ```json
  {
    "mcpServers": {
      "encar-collector": {
        "command": "/ABSOLUTE/PATH/TO/encar-collector/.venv/bin/encar-collector-mcp"
      }
    }
  }
  ```

---

## 4. 제공 Tool / Resource / Prompt 상세

### Tools

| Tool 이름 | 설명 | 주요 파라미터 |
| --- | --- | --- |
| `count_encar_cars` | 조건에 일치하는 전체 매물 수 빠른 조회 (1회 요청) | `manufacturer`, `model`, `fuel`, `year_from`, `year_to`, `mileage_min`, `mileage_max`, `car_type`, `raw_filter` |
| `search_encar_cars` | 매물 목록 조회 및 선택적 1인 신조/장기렌트 보험이력 필터링 | `manufacturer`, `model`, `fuel`, `year`, `year_mode`(`form`/`reg`/`both`), `one_owner`, `rent_only`, `limit`(기본 20, 최대 100), `workers`(기본 2), `delay`(기본 0.15) |
| `get_car_insurance_record` | 개별 차량 원본 `vehicle_id`의 보험이력·소유자변경·사고금액·1인 신조 여부 조회 | `vehicle_id` |
| `analyze_used_car_market` | 전체/주행거리 구간별/트림별/연식별 시세 통계, 목표 주행거리 기준 ±1만/±2만/선형회귀 추정가 및 대표 매물 샘플 반환 | `manufacturer`, `model`, `fuel`, `year`, `year_mode`, `mileage_target`, `mileage_window`, `one_owner`, `include_sample_cars`(기본 5) |

### Resources & Prompts

- **`encar://aliases`**: 지원하는 제조사(`르노`, `쌍용`, `KGM`, `쉐보레` 등) 및 연료(`LPG`, `하이브리드`, `HEV`) 별칭 JSON
- **`encar://presets`**: 내장 차종별 필터 프리셋(`QM6_LPG_FILTER`, `GRANDEUR_COOL_SEAT_FILTER`, `KORANDO_COOL_SEAT_FILTER` 등) JSON
- **`market_price_brief`**: 차종·연식·목표 주행거리 기준으로 적정 시세 브리핑을 요청하는 프롬프트 템플릿

---

## 5. 자연어 활용 예시

연동 후 AI 어시스턴트에게 아래와 같이 질문할 수 있습니다:

- *"엔카에서 2022년식 르노 QM6 LPG 1인 신조 차량의 주행거리 10만km 기준 평균 시세와 트림별 시세를 알려줘."*
- *"2023년식 기아 쏘렌토 하이브리드 매물이 몇 대인지 먼저 확인하고, 8만km 이하 1인 신조 매물 10대만 뽑아줘."*
- *"엔카 차량 ID `43298126`의 보험이력과 1인 신조 여부를 확인해줘."*

---

## 6. 연동 테스트 및 검증 방법

### 6-1. 자동화된 MCP 프로토콜 테스트 (`pytest`)

실제 `StdioServerParameters` + `stdio_client` + `ClientSession`으로 서브프로세스를 띄워 `initialize` → `list_tools` → `list_resources` → `list_prompts` → `read_resource` → `get_prompt` 핸드셰이크를 검증합니다.

```shell
pytest tests/test_mcp_server.py -v
```

### 6-2. 실제 Stdio 서버 + 엔카 라이브 호출 스모크 테스트

```shell
.venv/bin/python -c '
import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command=".venv/bin/encar-collector-mcp",
        args=[],
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("Tools:", [t.name for t in tools.tools])
            res = await session.call_tool(
                "count_encar_cars",
                {"manufacturer": "르노", "model": "QM6", "fuel": "LPG", "year_from": 2022, "year_to": 2022},
            )
            print("Result:", res.content[0].text)

asyncio.run(main())
'
```

---

## 7. 운영 및 트러블슈팅

1. **Stdio 통신 중 `stdout` 오염 주의**: `encar-collector-mcp`는 모든 로그를 `stderr`로만 출력하도록 구성되어 있습니다. 커스텀 수정 시 `print()` 대신 `logging`(`stderr`)을 사용해야 JSON-RPC 프레임이 깨지지 않습니다.
2. **엔카 CloudFront WAF 요청 제한(HTTP 407 / 429)**:
   - `one_owner=True` 또는 `rent_only=True`는 매물 수만큼 보험이력 API를 호출합니다.
   - 먼저 `count_encar_cars`로 대상 규모를 확인하고, `workers=2`, `delay=0.15` 이상의 완만한 간격을 유지하세요.
   - HTTP 407/429가 발생하면 잠시 대기 후 조회 범위를 좁혀(`year`, `mileage_min/max`, `max_pages=1`) 재시도하는 것을 권장합니다.
3. **Python 가상환경 경로 문제**: GUI 앱(Claude Desktop 등)은 쉘 `PATH`를 상속하지 않는 경우가 많으므로 `command`에는 반드시 `.venv/bin/encar-collector-mcp` 절대 경로를 지정하세요.

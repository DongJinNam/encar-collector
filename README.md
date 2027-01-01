# 엔카 1인 신조 차량 수집기 & 시세 분석기 (`encar-collector` v2.0)

엔카(Encar) 공개 검색 API와 **v1 Readside 보험이력 API**를 활용하여 중고차 매물을 조회하고, **1인 신조 / 1인 장기렌트** 차량을 필터링하며 **주행거리·트림·연식별 시세 통계**를 산출하는 Python 도구입니다.

## v2.0 주요 변경사항

- **보험이력 API 마이그레이션**: 폐기된 레거시 HTML(`kidiFirstPop`, HTTP 404) 대신 `https://api.encar.com/v1/readside/record/vehicle/{vehicle_id}/open` JSON API 사용
- **원본 차량 ID 추출**: `DUPLICATION` 복사 매물 ID로 인한 404 오류를 방지하기 위해 `Photo` 경로에서 원본 `vehicle_id` 자동 추출
- **안정적인 HTTP 클라이언트 (`EncarClient`)**: `requests.Session`, 브라우저 헤더, 타임아웃, 429/5xx 재시도(지수 백오프), `ThreadPoolExecutor` 병렬 조회 및 예외 처리(`EncarAPIError`) 적용
- **시세 분석 모듈 (`market_price.py`)**: 평균/중앙값/최소/최대/P25~P75/표준편차, 주행거리 구간별·트림별·연식별 통계, 목표 주행거리 기준 선형회귀 추정가 계산
- **CLI 지원 (`cli.py` / `encar-collector`)**: 제조사·모델·연료·연식·목표 주행거리·1인 신조 필터링 및 JSON/Excel 출력 지원
- **버그 수정**: `remove_unused_field`의 `delattr` 오류 수정, 소유자/번호 변경 10회 이상 파싱 오류 수정, 쌍용(`KG모빌리티(쌍용)`) 제조사명 변경 반영

## 요구 사항

- Python 3.10+

## 설치

### `uv` 사용 (권장)

```shell
git clone https://github.com/DongJinNam/encar-collector.git
cd encar-collector
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e ".[dev]"
```

### `pip` 사용

```shell
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# 또는 패키지 + CLI 설치
pip install -e ".[dev]"
```

## CLI 사용법

### 예시 1: 2022년형 르노 QM6 LPG 10만km 기준 1인 신조 시세 분석

```shell
encar-collector \
  --manufacturer 르노 \
  --model QM6 \
  --fuel "LPG(일반인 구입)" \
  --year 2022 \
  --year-mode form \
  --mileage-target 100000 \
  --one-owner
```

또는 패키지 설치 없이 `main.py`로 실행할 수 있습니다:

```shell
python3 main.py --manufacturer 르노 --model QM6 --fuel LPG --year 2022 --mileage-target 100000 --one-owner
```

### 예시 2: 전체 매물 시세 조회 및 JSON/Excel 저장

```shell
# 전체 매물 시세 조회 후 JSON 저장
encar-collector --manufacturer 현대 --model 그랜저 --year 2022 --all-owners --output result.json

# 1인 장기렌트 매물 필터링 후 Excel 저장
encar-collector --manufacturer 기아 --model 쏘렌토 --year 2023 --rent --workers 2 --delay 0.15 --output sorento_rent.xlsx
```

### 주요 옵션

| 옵션 | 설명 |
| --- | --- |
| `--manufacturer` | 제조사 (별칭 지원: `르노`, `르노삼성`, `쌍용`, `KGM`, `쉐보레` 등) |
| `--model` | 모델 그룹 (예: `QM6`, `그랜저`, `쏘렌토`, `코란도`) |
| `--fuel` | 연료 (예: `LPG`, `LPG(일반인 구입)`, `가솔린`, `하이브리드`) |
| `--year` | 조회 연도 (`YYYY`) |
| `--year-mode` | `form`(형식연도 `FormYear`, 기본), `reg`(최초등록연도 `Year`), `both` |
| `--mileage-target` | 시세 분석 목표 주행거리 (km, ±1만/±2만 구간 및 선형회귀 추정가 산출) |
| `--mileage-window` | 사용자 지정 비교 구간 ±km (기본: `20000`) |
| `--mileage-min` / `--mileage-max` | 주행거리 하한 / 상한 (km) |
| `--one-owner` / `--all-owners` / `--rent` | 1인 신조 필터링 / 전체 매물 조회(기본) / 1인 장기렌트 필터링 (상호 배타) |
| `--sell-type` | 판매유형 필터 (기본: `일반`, 리스/렌트 포함 시 `all`) |
| `--car-type` | 차량 구분 (`Y`=국산, `N`=수입, 기본: `Y`) |
| `--endpoint` | 엔카 검색 API 엔드포인트 (`premium` 또는 `general`, 기본: `premium`) |
| `--sort` | 정렬 키 (기본: `ModifiedDate`) |
| `--limit-pages` | 최대 조회 페이지 수 (미지정 시 전체 페이지 자동 조회) |
| `--output` | 결과 저장 경로 (`.xlsx` 또는 `.json`) |
| `--workers` | 보험이력 병렬 조회 워커 수 (기본: `2`, 엔카 CloudFront 요청 제한 방지를 위해 1~3 권장) |
| `--delay` | 보험이력 요청 간 대기 시간(초, 기본: `0.15`) |
| `--raw-filter` | 엔카 검색 API 원본 `q` 필터 직접 지정 |
| `-v` / `--verbose` | 상세 디버그 로그 출력 |

## Python API 사용 예시

```python
import constants
from encar_crawler import EncarClient, build_search_filter
from market_price import analyze_market, filter_market_cars, format_market_report

search_filter = build_search_filter(
    manufacturer="르노",
    model_group="QM6",
    fuel_type="LPG(일반인 구입)",
    year_from=2021,
    year_to=2023,
)

with EncarClient() as client:
    cars = client.get_car_list(
        constants.API_ENCAR_URL + constants.SEARCH_CAR_LIST_URL_PREMIUM,
        search_filter,
    )
    cars_2022 = filter_market_cars(cars, form_year=2022)
    one_owner_cars = client.get_used_car_alone(cars_2022, max_workers=2)

analysis = analyze_market(one_owner_cars, target_mileage_km=100_000)
print(format_market_report(analysis, title="2022 QM6 LPG 1인 신조 시세"))
```

## 테스트

기본 `pytest` 실행 시 실제 엔카 서버를 호출하는 `live` 테스트는 자동으로 제외됩니다(`pyproject.toml`의 `addopts = "-m 'not live'"`).

```shell
# 단위 테스트 실행 (네트워크 호출 없음)
pytest

# 라이브 엔카 API 통합 테스트 실행
pytest -m live test/test_count.py

# 코드 린트 검사
ruff check .
```

## MCP (Model Context Protocol) 연동

`encar-collector`는 Antigravity, Claude Desktop, Claude Code, Cursor 등과 바로 연동할 수 있는 MCP 서버(`encar-collector-mcp`)를 제공합니다.

```shell
uv pip install -e ".[mcp]"
encar-collector-mcp --help
```

- 제공 도구: `count_encar_cars`, `search_encar_cars`, `get_car_insurance_record`, `analyze_used_car_market`
- 리소스/프롬프트: `encar://aliases`, `encar://presets`, `market_price_brief`
- 상세 설정(`mcp_config.json`, Streamable HTTP, 연동 테스트 방법)은 [docs/MCP_GUIDE.md](./docs/MCP_GUIDE.md)를 참고하세요.

## 프로젝트 구조

- `constants.py`: API 엔드포인트, HTTP 헤더, 제조사/연료 별칭, 차종별 기본 필터
- `carhistory.py`: `CarHistory` 보험이력 파싱(`from_record_json`) 및 1인 신조/장기렌트 판정 로직
- `encar_crawler.py`: `EncarClient`, 검색 필터 빌더(`build_search_filter`), 원본 차량 ID 추출 및 병렬 조회
- `market_price.py`: `PriceSummary`, 구간별·트림별·연식별 시세 통계 및 주행거리 선형회귀 추정
- `cli.py` / `main.py`: CLI 진입점 및 JSON/Excel 내보내기
- `mcp_server.py`: MCP 서버 (`encar-collector-mcp`, Stdio / Streamable HTTP 지원)
- `docs/MCP_GUIDE.md`: Antigravity · Claude · Cursor MCP 연동 및 테스트 가이드
- `tests/`: 오프라인 단위 테스트 (mock 기반 + MCP Stdio 핸드셰이크 테스트)
- `test/`: `live` 마커가 부여된 차종별 실서버 수집 스크립트

> **참고 (Rate Limit)**: 엔카 API는 CloudFront WAF를 통해 단시간 과도한 요청 시 HTTP 407/429를 반환할 수 있습니다. 대량 조회 시 `--workers 2 --delay 0.15` 이상의 완만한 호출 간격을 유지하세요.

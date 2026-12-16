# 관계 기반 경쟁·집적 온톨로지 (v1.2)

카드 가맹점 간 **경쟁·보완·고객 공유** 관계를 온톨로지로 표현하고, 상권 × 업종별 시장 국면
(과열경쟁 / 집적 시너지 / 포화 정체 / 성장 / 과도기)을 판정하는 파이프라인입니다.
설계는 [DESIGN_v1.2.md](DESIGN_v1.2.md)를 기준으로 합니다.

## 샘플 데이터 구성

합성 데이터는 서울 1개 권역, 상권 10곳, 가맹점 505곳, 36개월(2023-12 ~ 2026-11)입니다.
국면 판정에는 15개월 이력이 필요하므로 2025-02부터 22개월이 판정 구간입니다.
기준선은 같은 권역의 나머지 9개 상권을 합친 값입니다(자기 상권 제외).

> 상권 이름은 알아보기 쉽도록 실제 지명을 빌려 썼을 뿐입니다. 점포·매출·고객 수치는 모두 합성이며 실제 상권과 관계없습니다.

| 상권 (ID) | 시나리오 | 기대 국면 |
| --- | --- | --- |
| 연남동 (YEONNAM) | 카페·한식·베이커리 집적 | 집적 시너지 |
| 강남역 (GANGNAM) | 카페 과열경쟁 | 과열경쟁 (경보 발동, 가끔 과도기 한두 달) |
| 가로수길 (GAROSU) | 디저트 과열경쟁 | 과열경쟁 (경보 발동) |
| 성수동 (SEONGSU) | 카페 국면 전환 | 집적 시너지 → 과도기 → 과열경쟁 (2026-01부터) |
| 신촌 (SINCHON) | 편의점·카페 포화 | 포화 정체 (카페는 과도기와 번갈아 나옴) |
| 마곡 (MAGOK) | 카페·한식 신규 수요 | 성장 (디저트·베이커리는 표본이 적어 중분류 롤업) |
| 합정 (HAPJEONG) | 메가샷 신규점 자기잠식 | 같은 브랜드 잠식 STRONG |
| 문정 (MUNJEONG) | 편의점 브랜드 신규점 자기잠식 | 같은 브랜드 잠식 STRONG |
| 망원동 (MANGWON) | 중립, 업종코드 수동 보정 사례 | 대부분 과도기·포화 |
| 잠실 (JAMSIL) | 중립 | 대부분 과도기·포화 |

숨은 업종 관계 2건(카페–편의점 대체, 베이커리–카페 보완)은 고객 공유 데이터로만 드러나며 규칙 5.4가 찾아냅니다.

## 상권 네트워크 지도

탐색기의 '상권 네트워크'는 서울 지도 위에 가맹점을 찍고, 고른 상권의 경쟁·시너지·고객 공유 관계를 선으로 그립니다.
Leaflet(dashboard/vendor/, BSD-2)으로 끌기·확대가 되고, 상권 이름표나 다른 상권 점포를 누르면 그 상권으로 날아갑니다.
아티팩트는 외부 지도 타일을 불러올 수 없어서 배경 지도는 구·동 경계를 벡터로 그립니다
(southkorea/seoul-maps의 통계청·행정안전부 경계, `python -m scripts.build_basemap` → dashboard/geo/seoul.json).
한강은 강북·강남 구가 맞닿은 경계선으로 근사한 것이라 실제 강 모양과 조금 다릅니다.

## 실행

Python 3.11 이상, pandas, numpy, pytest가 필요합니다. 아래 명령은 모두 이 디렉터리에서 실행합니다.

1. 시나리오 목업 데이터를 생성합니다. `--no-customers`를 붙이면 고객 데이터 없이 생성합니다.

```bash
python -m src.generate_sample_data --out data/raw
```

2. 지표를 계산하고, 온톨로지 객체·링크를 만들고, 규칙을 실행합니다.

```bash
python -m src.build_ontology --raw data/raw --out output
```

3. 질의 예제를 실행합니다. 국면 보드, 과열 원인 역추적, as-of 경쟁 구도, 앵커, 위험 점포, 공유 고객, 업종 관계 후보를 보여줍니다.

```bash
python -m src.query_examples --out output
```

4. 테스트를 실행합니다.

```bash
python -m pytest -q
```

5. 객체·링크 정의를 바꿨다면 `schemas/ontology_model.json`을 다시 생성합니다.

```bash
python -m scripts.export_ontology_model --out output
```

## 출력 (`output/`)

| 경로 | 내용 |
| :--- | :--- |
| `objects/*.csv` | TradeArea, Category, Brand, Merchant, MerchantPeriodSnapshot, AreaCategorySnapshot |
| `links/*.csv` | 구조 링크(SCD2 유효기간)와 관측 링크 `SHARES_CUSTOMERS_WITH`(기간 단위) |
| `alerts.csv` | 규칙 5.1~5.4 경보. 상세 내용은 `details` 열에 JSON으로 들어 있습니다 |
| `category_affinity_observed.csv` | 권역 × 업종 조합의 관측 친화도 |
| `summary.json` | 객체·링크·경보 건수와 업종 매핑 품질 보고 |

## 실제 데이터로 바꿀 때

- `schemas/raw_datasets.sql`의 테이블을 같은 이름의 CSV로 `--raw` 디렉터리에 넣습니다.
- 다음 세 개는 선택 항목입니다. 없으면 고객 조건 없이 판정하고 신뢰도를 할인합니다.
  - `raw_category_code_map`
  - `raw_area_category_customers`
  - `raw_merchant_pair_customer_overlap`
- 임계값은 모두 `src/config.py`에 있습니다.

## 상황판 (dashboard/)

합성 데이터로 만든 운영 상황판 프로토타입입니다. 네 화면이 브라우저 메모리의 상태 하나를 함께 씁니다.

- **데이터 흐름 상황판:** 원천 데이터 → 중간 지표 → 객체·링크 → 규칙이 매월 이어지는 모습을 재생합니다. 국면 보드에서 상권×업종을 고르면 계보를 추적합니다.
- **데이터 뷰어:** 흐름도 노드의 표 아이콘(또는 노드를 누른 뒤 "데이터 보기")을 누르면 그 단계의 실제 데이터를 엑셀처럼 표로 봅니다. 기준월 이동, 검색, 열 정렬, 선택한 상권×업종으로 거르기, CSV 내려받기를 지원합니다. 파란 ID를 누르면 탐색기로 이동합니다.
- **온톨로지 탐색기:** 객체 중심의 관계 그래프와 상권 네트워크 지도를 보여줍니다.
- **AI 에이전트:** 규칙 기반 시뮬레이션입니다. 쓰기 액션은 사람이 승인해야 반영됩니다.
- **스키마·아키텍처:** 객체·링크·액션 정의와 판정 트리를 정리했습니다.

1. 상황판 데이터를 다시 만듭니다. 합성 데이터 생성부터 수행합니다. `dashboard/data.json`과 데이터 뷰어용 표 파일 `dashboard/tables/`(약 40MB, 저장소에는 올리지 않음)를 함께 만듭니다.
   - 쌍 단위 월별 표(쌍 공유 고객, 공유 고객 lift, 고객 공유 링크)는 용량 때문에 월마다 공유 고객 수 상위 1,500행만 싣습니다.

```bash
python -m scripts.export_dashboard_data
```

2. 로컬 서버로 엽니다. 그다음 브라우저에서 http://localhost:8000 을 엽니다.

```bash
python -m http.server 8000 --directory dashboard
```

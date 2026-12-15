# 가맹점 집적 효과 및 과열경쟁 모니터링을 위한 관계 기반 경쟁 온톨로지 설계서 v1.2

> v1.1에 **가맹점 업종 정보**와 **고객 지표(고객 수, 가맹점 간 중복 구매)**를 보강한 개정판이다.
> v1.1을 구현하면서 바꾼 두 가지 판정 세부 사항도 반영했다.
> 이 문서는 단독으로 읽을 수 있도록 v1.1의 내용을 생략 없이 모두 담았다.

## 0. 변경 이력

### 0.1 v1.1 → v1.2

| # | 영역 | v1.1 상태 | v1.2 반영 | 위치 |
| :-- | :--- | :--- | :--- | :--- |
| A1 | 가맹점 업종 원천 | 분석용 `category_id`만 있음. 카드사·원천 업종코드와의 매핑이 없음 | 원천 업종코드·명 컬럼과 업종코드 매핑 마스터(`raw_category_code_map`) 추가 | §2.2, §2.6 |
| A2 | 가맹점 객체의 업종 | `Merchant`에 `category_id`(FK)만 있어 업종명·계층으로 바로 조회할 수 없음 | `Merchant`와 스냅샷에 업종 계층(대·중·소)과 대체 그룹을 비정규화해 둠 | §4.1 |
| A3 | 쌍 관계의 업종 | 쌍 관계·링크에 양쪽 점포의 업종이 기록되지 않음 | `category_id_i/j`, `category_pair_relation` 추가 | §3.1 |
| A4 | 업종 표본 부족 | 소분류 점포가 적으면 국면 판정 불가(`INSUFFICIENT_DATA`) | 중분류 롤업 판정(`category_level`) 추가 | §3.7 |
| B1 | 고객 수 | 원천에만 있고 지표·판정에 쓰이지 않음 | 점포·상권 고객 지표 추가. 국면 판정 보조 신호에 고객 기반 성장 포함 | §2.7, §3.4, §3.6, §3.7 |
| B2 | 상권 단위 고객 수 | 점포별 고객 수를 더하면 중복 고객이 과다 집계됨 | 상권(×업종) 중복 제거 고객 수 데이터셋 추가, 복수 점포 이용 지수 정의 | §2.8, §2.9, §3.7 |
| C1 | 가맹점 간 중복 구매 | 없음 | 점포 쌍 공유 고객 데이터셋 추가. 중복 구매 비중, Jaccard, 기대 대비 lift, 동일일 동반 이용 비중 정의 | §2.10, §3.2 |
| C2 | 관측 고객 네트워크 | 경쟁·시너지가 거리 + 업종 규칙으로만 정의됨 | 기간별 링크 `SHARES_CUSTOMERS_WITH` 추가. 경쟁 압력을 관측 중복 구매로 보정 | §3.5, §4.2 |
| C3 | 업종 관계 근거 | `affinity_score`를 어떻게 정할지 미정 (v1.1 이월 항목) | 동일일 동반 이용 lift로 관측 친화도 산출. 마스터 갱신 후보를 내는 규칙 5.4 추가 | §3.3, §5.4 |
| C4 | 경보 규칙 | 매출 지표만 사용 | 자기잠식 판정에 고객 이동 증거 수준, 앵커 판정에 관측 동반 이용 차수, 위험 판정에 고객 이탈 사유 추가 | §5 |

### 0.2 v1.1 구현 중 확정한 세부 사항 (v1.2에 반영)

| 항목 | 내용 | 이유 |
| :--- | :--- | :--- |
| 객단가 성장률 기준 | 상권 전체가 아니라 **동일점포 집합 기준**으로 계산한다 (기준선도 동일) | 신규 진입 점포의 가격대 구성이 바뀌면 상권 평균 객단가가 크게 흔들린다. 시뮬레이션에서 저가 브랜드 1곳이 진입하자 -9%p가 왜곡됐다 |
| 신뢰도 margin 계산 | 점포 순증감률은 margin 계산에서 제외한다 | 소수 점포의 개·폐업으로 정해지는 이산 지표다. 진입이 없는 포화 상권은 순증감 0이 정상인데, 경계값이라 신뢰도가 0이 되는 문제가 있었다 |

---

## 1. 목적 및 핵심 설계 철학

본 설계서는 특정 상권과 인접 공간 안에서 가맹점 사이의 **집적 효과(Agglomeration Synergy)**와 **과열경쟁 압력(Over-competition / Cannibalization)**을 구조적으로 진단·모니터링하기 위한 문서다. 데이터 파이프라인, 중간 집계 지표, 온톨로지 객체·관계 모델, 의사결정 액션을 정의한다.

1. **관계 중심 모델링:** 물리적 근접성, 업종 대체·보완성, 브랜드 중복, **고객 공유**를 1급 모델 요소로 다룬다.
2. **집적과 과열의 구조적 분리:** "점포 수가 늘 때 기존 점포의 매출과 상권의 **고유 고객 수**가 함께 오르는가, 같은 고객을 나눠 갖는가"로 구분한다.
3. **관측 주기와 스냅샷 분리:** 정적·준정적 마스터와 시계열 스냅샷을 분리한다.
4. **기준선 대비 판정:** 모든 성장률은 상위권역 동일 업종 기준선 대비 초과분(`excess`)으로 판정한다.
5. **시간 유효성:** 구조 링크는 유효기간을 가지며, 어느 시점을 조회해도 당시의 관계를 복원할 수 있다.
6. **성숙 점포 기준 비교:** 성과 비교와 위험 판정은 `MATURE` 점포와 동일점포 집합 기준으로 한다.
7. **(신규) 구조 관계와 관측 관계의 분리:**
   - 구조 관계(`COMPETES_WITH`, `SYNERGIZES_WITH`)는 거리·업종·브랜드 규칙으로 정의하며 천천히 변한다.
   - 관측 관계(`SHARES_CUSTOMERS_WITH`)는 실제 공유 고객으로 정의하며 매월 측정한다.
   - 두 관계를 결합해 압력·시너지를 보정하되, 각각은 따로 저장해 서로 검증할 수 있게 한다.

---

## 2. 필요 데이터셋 스키마 (Input Datasets)

**(v1.1)**과 **(v1.2)** 표시는 해당 버전에서 추가·변경된 항목이다.

### 2.1 `raw_trade_areas` (상권 및 공간 셀 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `area_id` | STRING (PK) | 상권 또는 공간 셀 ID (행정동/발달상권/H3 셀 등) |
| `area_name` | STRING | 상권명 |
| `area_type` | STRING | `commercial_core` / `residential` / `office` / `transit` / `mixed` |
| `parent_region_id` | STRING | 상위 자치구/광역권 ID. 기준선 산출 단위 |
| `area_sqkm` | DOUBLE | 면적 (km²) |
| `lat` / `lon` | DOUBLE | 중심 좌표 |

### 2.2 `raw_categories` (분석 업종 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `category_id` | STRING (PK) | 분석 업종 소분류 코드 |
| `category_major` | STRING | 대분류 (외식, 카페/디저트, 소매, 서비스 등) |
| `category_mid` | STRING | 중분류 (§3.7 롤업 판정 단위) |
| `category_minor` | STRING | 소분류명 |
| `substitute_group_id` | STRING | 직접 대체재(동일 수요 경합) 그룹 |
| `avg_lifespan_months` | DOUBLE | 업종 평균 영업 지속 개월 수 |

### 2.3 `raw_category_code_map` (원천 업종코드 → 분석 업종 매핑) — **(v1.2 신규)**
카드사 가맹점 업종코드처럼 원천 데이터의 업종 체계는 분석 업종과 다르다. 이 표로 매핑 기준을 관리한다.

| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `source_system` | STRING | 원천 체계 (예: `CARD_MCC`, `SBIZ_STD`) |
| `source_category_code` | STRING | 원천 업종코드 |
| `source_category_name` | STRING | 원천 업종명 |
| `category_id` | STRING (FK) | 매핑된 분석 업종 |
| `mapping_confidence` | STRING | `exact` / `many_to_one` / `ambiguous` (`ambiguous`는 가맹점별 수동 검수 대상) |

### 2.4 `raw_category_affinity` (업종 간 보완·대체 관계 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `source_category_id` | STRING (FK) | 기준 업종 |
| `target_category_id` | STRING (FK) | 연관 업종 |
| `relation_type` | STRING | `SUBSTITUTE` / `COMPLEMENTARY` |
| `affinity_score` | DOUBLE | 연관 강도 (0~1) |
| `score_source` | STRING | **(v1.2)** `EXPERT`(전문가 지정) / `OBSERVED`(관측값 승인, §5.4) |

### 2.5 `raw_brands` (브랜드 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `brand_id` | STRING (PK) | 브랜드 ID (비프랜차이즈는 `INDEPENDENT`) |
| `brand_name` | STRING | 브랜드명 |
| `category_id` | STRING (FK) | 주력 업종 |
| `price_tier` | STRING | `budget` / `mid` / `premium` (프랜차이즈만) |
| `is_franchise` | BOOLEAN | 프랜차이즈 여부 |
| `protection_radius_m` | DOUBLE | **(v1.1)** 가맹계약상 영업지역 반경. NULL이면 기본값 |

### 2.6 `raw_merchants` (가맹점 마스터 및 개·폐업 이력)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `merchant_id` | STRING (PK) | 가맹점 ID |
| `merchant_name` | STRING | 가맹점명 |
| `area_id` | STRING (FK) | 소속 상권 |
| `source_system` | STRING | **(v1.2)** 업종코드 원천 체계 |
| `source_category_code` | STRING | **(v1.2)** 원천 가맹점 업종코드 |
| `source_category_name` | STRING | **(v1.2)** 원천 가맹점 업종명 |
| `category_id` | STRING (FK) | 분석 업종. `raw_category_code_map`으로 매핑하고, 수동 보정이 있으면 그 값이 우선 |
| `category_assignment` | STRING | **(v1.2)** `MAPPED` / `MANUAL` / `UNMAPPED` (`UNMAPPED` 점포는 쌍 관계·판정에서 제외하고 품질 리포트에 집계) |
| `brand_id` | STRING (FK) | 브랜드 |
| `lat` / `lon` | DOUBLE | 좌표 |
| `opened_date` | DATE | 개업일 |
| `closed_date` | DATE | 폐업일 (영업 중이면 NULL) |
| `status` | STRING | `active` / `suspended` / `closed` |

> 이전·업종 전환·브랜드 전환 이력은 `raw_merchant_history`(`merchant_id`, `attr`, `value`, `valid_from`, `valid_to`)로 받는다. 이 이력은 링크 유효기간(§4.3)의 원천이다. 업종 전환이 일어나면 `BELONGS_TO_CATEGORY` 링크와 쌍 관계가 새 버전으로 갈린다.

### 2.7 `raw_merchant_period_metrics` (월별 가맹점 실적·고객)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `period_key` | STRING | `YYYY-MM` |
| `merchant_id` | STRING (FK) | 가맹점 ID |
| `sales_amount` | DOUBLE | 월 매출액 |
| `tx_count` | INT | 월 결제 건수 |
| `unique_customer_est` | INT | 월 고유 고객 수 (결제수단 식별자 기준 추정) |
| `new_customer_est` | INT | **(v1.2)** 직전 12개월 동안 이 점포를 이용하지 않은 신규 고객 수 |
| `repeat_customer_rate` | DOUBLE | 재방문 고객 비율 |
| `cross_shop_rate_competitor` | DOUBLE | **(v1.2)** 이 점포 고객 중, 같은 월에 반경 300m 안의 **동일·대체 업종** 다른 점포도 이용한 고객 비중 (중복 제거, 원천 기관이 산출) |
| `cross_shop_rate_complement` | DOUBLE | **(v1.2)** 이 점포 고객 중, 같은 날 반경 300m 안의 **보완 업종** 점포를 함께 이용한 고객 비중 |
| `active_days` | INT | **(v1.1)** 해당 월 실제 영업일 수 |

> **중복 제거 원칙:** 점포별 공유 비중은 쌍 데이터(§2.10)를 더해서 만들 수 없다. 한 고객이 여러 경쟁 점포를 이용하면 중복으로 집계되기 때문이다. 그래서 원천 기관이 고객 단위로 직접 계산한 값을 받는다. 이 값이 없으면 쌍 데이터의 최댓값을 하한 근사치로 쓰고 `cross_shop_source = 'PAIR_MAX_APPROX'`로 표시한다.

### 2.8 `raw_area_period_metrics` (상권 월별 환경 지표)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `area_id` | STRING (FK) | 상권 ID |
| `period_key` | STRING | `YYYY-MM` |
| `floating_pop_index` | DOUBLE | 월 유동인구 지수 |
| `area_unique_customers` | INT | **(v1.2)** 상권 전체(모든 업종) 월 고유 고객 수. 중복 제거, 쌍 lift 계산의 분모(§3.2) |
| `card_payment_share_est` | DOUBLE | (선택) 추정 카드결제 비중 |

### 2.9 `raw_area_category_customers` (상권 × 업종 고객 집계) — **(v1.2 신규)**
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `area_id` | STRING (FK) | 상권 |
| `category_id` | STRING (FK) | 업종 |
| `period_key` | STRING | `YYYY-MM` |
| `unique_customers_dedup` | INT | 해당 상권·업종 점포를 1곳 이상 이용한 고유 고객 수 (중복 제거) |
| `multi_store_customers` | INT | 해당 상권·업종 점포를 **2곳 이상** 이용한 고객 수 |
| `new_customers_dedup` | INT | 직전 12개월 동안 해당 상권·업종을 이용하지 않았던 고객 수 (외부 유입) |

### 2.10 `raw_merchant_pair_customer_overlap` (가맹점 쌍 공유 고객) — **(v1.2 신규)**
반경 `R_MAX_M` 안의 점포 쌍(`merchant_id_a < merchant_id_b`)에 대해 월별로 받는다.

| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `period_key` | STRING | `YYYY-MM` |
| `merchant_id_a` / `merchant_id_b` | STRING (FK) | 점포 쌍 |
| `shared_customers` | INT | 같은 월에 두 점포를 모두 이용한 고객 수 |
| `shared_customers_same_day` | INT | 같은 날 두 점포를 모두 이용한 고객 수 (동반 이용) |
| `a_then_b_same_day` / `b_then_a_same_day` | INT | (선택) 같은 날 방문 순서별 고객 수 (동선 방향) |
| `is_suppressed` | BOOLEAN | 개인정보 보호를 위한 소수 셀 마스킹 여부 (`shared_customers < MIN_SHARED_CUSTOMERS`) |

**개인정보 원칙:**
- 고객 단위 원장은 받지 않는다. 원천 기관이 집계한 수치만 받는다.
- 마스킹된 셀은 0이 아니라 **결측**으로 처리한다.

### 2.11 최소 이력 요건
YoY와 R3M을 계산하려면 15개월 이상의 실적 이력이 필요하다. 신규 고객 지표(`new_customer_est`, `new_customers_dedup`)는 직전 12개월 이력이 있어야 정의되므로, 원천 기관에 27개월 이상의 이력이 있어야 YoY 비교가 가능하다.

---

## 3. 중간 집계 지표 정의

### 3.0 기간·윈도우 규약
- `period_key`는 월(`YYYY-MM`) 단위다. 스냅샷도 월마다 생성한다.
- **R3M 윈도우:** 기준월 `t`를 포함한 최근 3개월 `[t-2, t]`.
- **YoY 비교:** R3M(t)와 전년 동기 R3M(t-12)를 비교한다. QoQ는 쓰지 않는다.
- **T12M 윈도우:** 개·폐업 집계는 최근 12개월 `[t-11, t]`로 한다.
- **고객 수의 R3M:** 월 고유 고객 수는 3개월을 더할 수 없다(같은 고객이 매월 다시 집계됨). 그래서 **3개월 평균**으로 정의한다 (`customers_r3m = mean(월 고유 고객)`). 공유 고객 지표도 같은 방식이다.
- 성장률은 `%`, 기준선 대비 차이는 `%p`, 비중은 0~1로 표기한다.

### 3.1 가맹점 쌍 구조 관계 (`agg_merchant_pair_relations`)
반경 `R_MAX_M` 안에 있으면서 영업기간이 겹치는 쌍이 대상이다. 무방향이며 `m_i < m_j`인 한 행만 저장한다. 업종이 `UNMAPPED`인 점포는 제외한다.

| 컬럼 | 정의 |
| :--- | :--- |
| `distance_m` | Haversine 거리 |
| `category_id_i` / `category_id_j` | **(v1.2)** 양쪽 점포의 분석 업종 (관계 유효 시점 기준) |
| `category_pair_relation` | **(v1.2)** `EXACT`(동일 업종) / `SUBSTITUTE_GROUP`(같은 대체 그룹) / `COMPLEMENTARY`(보완) / `OTHER`(그 외). 여러 개에 해당하면 앞의 것을 채택 |
| `is_exact_category` | `category_id` 동일 |
| `is_same_substitute_group` | `substitute_group_id` 동일이면서 `is_exact_category == false` |
| `is_complementary` | `raw_category_affinity`의 `COMPLEMENTARY` 쌍 (방향 무관) |
| `is_same_brand` | `brand_id` 동일이면서 `brand_id != 'INDEPENDENT'` |
| `is_franchise_pair` | 두 점포 모두 프랜차이즈 |
| `protection_radius_m` | 동일 브랜드일 때 해당 브랜드의 보호 반경 (NULL이면 기본값) |
| `within_protection_radius` | `is_same_brand AND distance_m <= protection_radius_m` |
| `price_tier_gap` | 두 점포 `effective_price_tier` 등급 차이 (0/1/2) |

- **파생 플래그:**
  - `is_competitor = is_exact_category OR is_same_substitute_group`
  - `is_cannibal_candidate = is_same_brand AND is_franchise_pair AND within_protection_radius`
- **구조 가중치:**
  - `competition_weight = exp(-d / DECAY_SCALE_M) × substitution_coef × price_overlap_coef`
    - `substitution_coef`: 동일 업종 1.0, 같은 대체 그룹 0.7
    - `price_overlap_coef`: 가격대 차이 0 → 1.0, 1 → 0.6, 2 → 0.3
  - `synergy_weight = exp(-d / DECAY_SCALE_M) × affinity_score`

### 3.2 가맹점 쌍 관측 고객 지표 (`agg_merchant_pair_customer_overlap`) — **(v1.2 신규)**
`raw_merchant_pair_customer_overlap`을 R3M 평균으로 집계한다. 각 점포의 월 고유 고객 수를 `u_i`, `u_j`, 상권 전체 고유 고객 수를 `U`, 공유 고객 수를 `s`라 한다.

| 지표 | 정의 | 해석 |
| :--- | :--- | :--- |
| `overlap_ratio_i` | `s / u_i` | **i 고객 중 j도 이용한 비중** (중복 구매 비중). 비대칭이다 |
| `overlap_ratio_j` | `s / u_j` | j 고객 중 i도 이용한 비중 |
| `jaccard` | `s / (u_i + u_j − s)` | 대칭적인 고객 중복도 |
| `expected_shared` | `u_i × u_j / U` | 두 점포 이용이 서로 무관할 때 기대되는 공유 고객 수 |
| `overlap_lift` | `s / expected_shared` | 1보다 크면 우연보다 고객을 더 많이 공유함. 점포 규모의 영향을 제거한 비교 지표 |
| `same_day_ratio` | `s_same_day / s` | 공유 고객 중 같은 날 함께 이용한 비중. 높으면 동반 소비(보완), 낮으면 날을 바꿔 번갈아 이용(대체) |
| `same_day_lift` | `s_same_day / (expected_shared × p_day)` | 동반 이용의 기대 대비 배수. `p_day = Σ s_same_day / Σ s` 를 같은 상권·월의 관측 쌍 전체로 풀링한 값(무작위로 공유된 고객이 같은 날 두 점포를 이용할 확률) |
| `nonsame_day_lift` | `(s − s_same_day) / (expected_shared − expected_same_day)` | 날을 바꿔 번갈아 이용하는 정도. 대체 관계의 관측 증거 |
| `overlap_change_yoy` | `jaccard(t) − jaccard(t−12)` (%p) | 고객 공유의 증가 여부 |
| `overlap_observed` | BOOLEAN | 마스킹 없이 관측됨 |

**관측 보정 계수** (§3.5에서 사용):
- `overlap_factor = clip(nonsame_day_lift / OVERLAP_LIFT_REF, OVERLAP_FACTOR_MIN, OVERLAP_FACTOR_MAX)`
  - 쌍이 관측되지 않았으면 1.0 (구조 가중치를 그대로 씀)
- `coshop_factor = clip(same_day_lift / COSHOP_LIFT_REF, OVERLAP_FACTOR_MIN, OVERLAP_FACTOR_MAX)`
  - 관측되지 않았으면 1.0

### 3.3 업종 간 관측 친화도 (`agg_category_affinity_observed`) — **(v1.2 신규)**
`(parent_region_id, category_a, category_b, period_key)`마다 계산한다. 같은 권역 안 해당 업종 조합의 모든 관측 쌍을 합산한다.

- `coshop_lift_cat = Σ s_same_day / Σ expected_same_day`
- `alternation_lift_cat = Σ (s − s_same_day) / Σ (expected_shared − expected_same_day)`
- `affinity_score_observed = 1 − exp(−max(coshop_lift_cat − 1, 0))` (0~1)
- `suggested_relation`:
  - `coshop_lift_cat ≥ COSHOP_LIFT_TH`이고 `alternation_lift_cat < ALTERNATION_LIFT_TH`이면 `COMPLEMENTARY`
  - `alternation_lift_cat ≥ ALTERNATION_LIFT_TH`이고 `coshop_lift_cat < COSHOP_LIFT_TH`이면 `SUBSTITUTE`
  - 그 외는 `NONE`
- 이 결과는 마스터를 **자동으로 덮어쓰지 않는다.** 규칙 5.4가 갱신 후보로 제시하고, 사람이 승인하면 `score_source = 'OBSERVED'`로 반영한다.

### 3.4 실효 가격대 (`effective_price_tier`) — (v1.1)
1. 프랜차이즈이고 브랜드 `price_tier`가 있으면 그 값을 쓴다 (`BRAND`).
2. 그 외에는 R3M 평균 객단가를 같은 `parent_region_id × category_id` 안에서 백분위로 매겨 정한다 (`DERIVED`).
   - P33 미만은 `budget`, P33~P67은 `mid`, P67 초과는 `premium`
3. R3M 거래 수가 `MIN_TX_FOR_TIER` 미만이면 `mid`로 둔다 (`DEFAULT`).

### 3.5 생애주기·동일점포·점포 성과 (`agg_merchant_exposure`)
`(merchant_id, period_key)`마다 산출하며, 결과는 `MerchantPeriodSnapshot`으로 적재한다. 기준 시점은 해당 월의 말일이다.

**생애주기·동일점포 (v1.1)**
- `tenure_months`: 개업일부터 기준월 말일까지의 개월 수
- `lifecycle_stage`: `tenure_months < RAMP_UP_MONTHS`이면 `RAMP_UP`, 아니면 `MATURE`
- **동일점포 집합 `S(t)`:** 아래 조건을 모두 만족하는 점포
  1. 현재 R3M과 전년 R3M의 6개월 모두 `active_days >= MIN_ACTIVE_DAYS`
  2. 전년 윈도우 시작월에 이미 `MATURE`

**구조 노출도 (v1.1)**
- `competitor_count_100m`, `competitor_count_300m`: 기준 시점에 유효한 경쟁 링크 수
- `new_competitors_90d`, `closed_competitors_90d`: 기준 시점 이전 90일 안에 반경 300m 내에서 개업·폐업한 경쟁 점포 수
- `structural_pressure_idx = Σ competition_weight`
- `structural_synergy_idx = Σ synergy_weight`
- `synergy_degree`: 유효한 시너지 링크 수

**관측 보정 노출도 (v1.2)**
- `competition_pressure_idx = Σ competition_weight × overlap_factor(t)`
- `complement_synergy_idx = Σ synergy_weight × coshop_factor(t)`
- `coshop_degree`: 이웃 중 `same_day_lift ≥ COSHOP_LIFT_TH`인 점포 수 (보완 업종 여부와 무관)
- `pressure_observed_share`: 압력 합계 중 관측 쌍에서 나온 비중 (관측 커버리지 품질 지표)

**매출 성과 (v1.1)**
- `relative_sales_ratio`: 같은 상권 × 업종 `MATURE` 점포 R3M 매출 중앙값 대비 비율 (`RAMP_UP`은 NULL)
- `sales_growth_yoy`, `sales_excess_yoy = sales_growth_yoy − base_same_store_growth` (동일점포만)
- `avg_ticket_yoy_pct`

**고객 성과 (v1.2)**
| 지표 | 정의 |
| :--- | :--- |
| `customers_r3m` | 월 고유 고객의 R3M 평균 |
| `customer_growth_yoy` | `customers_r3m` YoY (%). 동일점포만 |
| `customer_excess_yoy` | `customer_growth_yoy − base_same_store_customer_growth` |
| `relative_customer_ratio` | 같은 상권 × 업종 `MATURE` 점포 고객 수 중앙값 대비 비율 |
| `spend_per_customer` | R3M 매출 / R3M 고객 합 |
| `visits_per_customer` | R3M 결제 건수 / R3M 고객 합 |
| `new_customer_share` | `new_customer_est / unique_customer_est` (R3M 평균) |
| `repeat_customer_rate` | 원천 값의 R3M 평균 |
| `cross_shop_rate_competitor` | 원천 값(R3M 평균) 또는 쌍 최댓값 근사. `cross_shop_source`에 출처 표시 |
| `cross_shop_change_yoy` | `cross_shop_rate_competitor` YoY 변화 (%p). 내 고객이 경쟁점도 함께 쓰기 시작한 정도 |
| `cross_shop_rate_complement` | 원천 값의 R3M 평균 |

### 3.6 기준선과 초과 지표 (`agg_baseline_region_category`)
각 `(parent_region_id, category_id, period_key)`에 대해 대상 상권을 제외한(leave-one-out) 나머지 상권들의 합계로 계산한다. 비교 상권이 `MIN_BASELINE_AREAS` 미만이면 전국의 같은 `area_type`으로 폴백하고 `baseline_scope`에 기록한다.

| 기준선 | 정의 |
| :--- | :--- |
| `base_same_store_growth` | 동일점포 매출 합계 YoY |
| `base_demand_growth` | 업종 전체 매출 YoY |
| `base_closure_rate_12m` | 폐업 수 합 / 기초 점포 수 합 |
| `base_avg_ticket_growth` | **동일점포 기준** 객단가 YoY (v1.2 확정) |
| `base_floating_pop_growth` | 유동인구 YoY 평균 |
| `base_same_store_customer_growth` | **(v1.2)** 동일점포 고객 수 합 YoY |
| `base_customer_base_growth` | **(v1.2)** 중복 제거 고유 고객 수(`unique_customers_dedup`) 합 YoY |
| `base_multi_homing_change` | **(v1.2)** 복수 점포 이용률 YoY 변화 평균 (%p) |

- 초과 지표는 `x_excess = x_area − x_baseline` (%p)로 계산한다.
- 카드 비중 보정은 매출 합계를 해당 기간 카드 비중으로 나눈 뒤 성장률을 계산하는 방식이다. 고객 수에는 보정을 적용하지 않는다.

### 3.7 상권 × 업종 국면 판정 (`agg_area_category_regime`)

#### 3.7.1 입력 지표
| 지표 | 정의 |
| :--- | :--- |
| `category_level` | **(v1.2)** `minor`(소분류, 기본) / `mid`(중분류 롤업) |
| `active_store_count`, `same_store_count` | 영업 점포 수, 동일점포 수 |
| `store_density_per_sqkm`, `density_pctl` | 밀도와 권역 내 백분위 |
| `net_store_growth_12m` | `(개업_T12M − 폐업_T12M) / 기초 점포 수` |
| `closure_rate_12m` / `closure_excess` | 폐업률 / 기준선 대비 차이 |
| `ss_excess` | 동일점포 매출 성장률 − 기준선 |
| `demand_excess` | 업종 전체 매출 성장률 − 기준선 |
| `ticket_excess` | 동일점포 객단가 성장률 − 기준선 |
| `floating_pop_growth_yoy` | 유동인구 YoY |
| `customer_base_growth_yoy` / `customer_base_excess` | **(v1.2)** 중복 제거 고유 고객 수 YoY / 기준선 대비. 상권·업종이 **새 고객을 끌어오는지** |
| `customers_per_store_growth_yoy` | **(v1.2)** 고유 고객 수 / 영업 점포 수의 YoY |
| `multi_homing_rate` | **(v1.2)** `multi_store_customers / unique_customers_dedup`. 고객 중 2곳 이상을 이용하는 비중 |
| `multi_homing_index` | **(v1.2)** `Σ 점포별 고유 고객 / unique_customers_dedup` (≥ 1). 고객 1명이 평균 몇 곳을 쓰는지 |
| `multi_homing_change` / `multi_homing_excess` | **(v1.2)** 복수 이용률 YoY 변화(%p) / 기준선 대비 |
| `external_inflow_share` | **(v1.2)** `new_customers_dedup / unique_customers_dedup` |
| `customer_data_available` | **(v1.2)** 고객 지표 관측 여부 |

**과열과 집적을 고객 지표로 구분하는 핵심 신호:**
- **과열:** 고유 고객 수는 그대로인데 점포가 늘고 복수 이용률이 오른다. 같은 고객을 여러 점포가 나눠 갖는 **제로섬** 상태다.
- **집적:** 고유 고객 수와 외부 유입이 함께 늘어난다. 점포 집적이 **새 고객을 끌어오는** 상태다.

#### 3.7.2 결정 트리 (위에서부터 처음 만족하는 국면을 채택)

```text
G0. INSUFFICIENT_DATA
    active_store_count < MIN_STORES  OR  same_store_count < MIN_SAME_STORES
    OR 실적 이력 < 15개월  OR 기준선 산출 불가

G1. OVER_COMPETITION
    핵심 조건 (모두 만족):
      (net_store_growth_12m > 0  OR  density_pctl >= DENSITY_HIGH_PCTL)
      AND ss_excess <= SS_DECLINE_TH
    보조 신호:
      a) demand_excess <= 0                           # 총수요 정체
      b) ticket_excess < 0                            # 객단가 하락
      c) closure_excess >= CLOSURE_EXCESS_TH          # 폐업 증가
      d) customer_base_excess <= 0                    # (v1.2) 고유 고객 기반 정체
      e) multi_homing_excess >= MULTI_HOMING_RISE_TH  # (v1.2) 같은 고객을 나눠 가짐
    필요 개수: 고객 지표 관측 시 5개 중 OVER_MIN_SUPPORT_WITH_CUSTOMER(3)개 이상
              고객 지표 미관측 시 a~c 중 OVER_MIN_SUPPORT_SIGNALS(2)개 이상

G2. EMERGING_UNDER_SUPPLIED
    density_pctl <= DENSITY_LOW_PCTL
    AND demand_excess >= DEMAND_EMERGING_TH
    AND ss_excess >= SS_EMERGING_TH

G3. AGGLOMERATION_SYNERGY
    net_store_growth_12m > 0
    AND ss_excess >= 0
    AND demand_excess > 0
    AND closure_excess <= 0
    AND customer_base_excess > 0        # (v1.2) 고객 지표 미관측 시 이 조건은 생략하고 trace에 기록

G4. SATURATED_STAGNANT
    net_store_growth_12m <= 0
    AND SS_DECLINE_TH < ss_excess < 0
    AND (floating_pop_growth_yoy <= 0 OR demand_excess <= 0
         OR customer_base_excess <= 0)  # (v1.2) 대안 추가

G5. TRANSITIONAL
    위 조건 중 어느 것도 만족하지 않음
```

- **완전성·배타성:** G5가 나머지를 모두 받고 판정 순서가 고정되어 있으므로, 모든 스냅샷은 정확히 하나의 국면을 가진다.
- **보조 신호 개수의 근거:** 신호가 3개에서 5개로 늘었다. 필요 개수를 2개로 유지하면 판정이 느슨해지므로, 고객 지표를 관측한 경우에는 3개를 요구한다.

#### 3.7.3 업종 롤업 판정 — **(v1.2 신규)**
- 소분류 스냅샷이 `INSUFFICIENT_DATA`이고 사유가 표본 부족(점포 수·동일점포 수)이면, 같은 상권의 중분류(`category_mid`) 단위로 다시 판정한다.
- 롤업 스냅샷은 다음 경우에는 만들지 않는다 (구현 중 확정):
  - 부족 사유에 이력 부족(`history_months`)이나 기준선 부재가 포함된 경우. 중분류로 합쳐도 해소되지 않는다.
  - 중분류에 소분류가 하나뿐인 경우. 롤업 결과가 소분류와 같다.
- 롤업 스냅샷에는 고객 지표가 없다(`raw_area_category_customers`가 소분류 단위이고, 소분류 고객 수를 더하면 중복이 생긴다). 따라서 롤업 판정은 고객 조건 없이 이뤄지고 `customer_factor`가 함께 적용된다.
- 중분류 스냅샷의 키는 `{area_id}__MID:{category_mid}__{period_key}`이고 `category_level = 'mid'`이다.
- 중분류 안에 대체 그룹이 여러 개 있으면 경쟁 강도가 과대평가될 수 있다. 그래서 롤업 스냅샷의 국면 신뢰도에 `ROLLUP_CONFIDENCE_FACTOR`(기본 0.8)를 곱한다.
- 경보 규칙 5.1은 소분류 스냅샷을 우선 적용하고, 소분류가 판정 불가일 때만 롤업 스냅샷을 적용한다.

#### 3.7.4 신뢰도·연속성
- `data_factor = min(1, same_store_count / CONFIDENCE_FULL_SAME_STORES)`
- `margin_factor`: 채택된 국면의 연속형 조건마다 `|x − θ| / scale`을 구한다. OR 묶음은 충족된 대안 중 최댓값, G1 보조 신호는 충족된 신호 중 상위 N개를 쓴다. 이 값들의 최솟값을 [0, 1]로 자른다.
  - 점포 순증감률은 이산 지표이므로 margin 계산에서 제외한다 (§0.2).
- `customer_factor`: 고객 지표를 관측했으면 1.0, 아니면 `NO_CUSTOMER_CONFIDENCE_FACTOR`(기본 0.85)
- `regime_confidence = data_factor × margin_factor × customer_factor` (롤업 스냅샷은 추가로 × `ROLLUP_CONFIDENCE_FACTOR`)
- `nearest_regime`: G5일 때 조건 충족 비율이 가장 높은 국면 (G1은 핵심 조건 기준)
- `regime_streak`: 같은 국면이 연속된 기간 수
- `regime_rule_trace`: 각 조건의 충족 여부와 실제 값 (JSON)

---

## 4. 온톨로지 모델

### 4.1 객체 유형 (Object Types)

1. **`TradeArea`** — PK `area_id`. 속성: `area_name`, `area_type`, `parent_region_id`, `area_sqkm`, `lat`, `lon`
2. **`Category`** — PK `category_id`. 속성: `category_major`, `category_mid`, `category_minor`, `substitute_group_id`, `avg_lifespan_months`
3. **`Brand`** — PK `brand_id`. 속성: `brand_name`, `category_id`, `price_tier`, `is_franchise`, `protection_radius_m`
4. **`Merchant`**
   - PK `merchant_id`
   - 정적 속성: `merchant_name`, `area_id`, `brand_id`, `lat`, `lon`, `opened_date`, `closed_date`, `status`
   - **업종 속성 (v1.2):**
     - `category_id`
     - 업종 계층(비정규화): `category_major`, `category_mid`, `category_minor`, `substitute_group_id`
     - 원천 업종: `source_system`, `source_category_code`, `source_category_name`, `category_assignment`
   - 최신값 뷰(파생): `latest_snapshot_id`, `latest_risk_level`
5. **`MerchantPeriodSnapshot`**
   - PK `{merchant_id}__{period_key}`
   - 업종 **(v1.2)**: `category_id`, `category_mid`, `substitute_group_id` (해당 기간 기준. 업종 전환 시 기간별로 다를 수 있음)
   - 실적: `sales_amount`, `tx_count`, `avg_ticket`, `active_days`, `sales_r3m`
   - 생애주기: `tenure_months`, `lifecycle_stage`, `is_same_store`
   - 가격대: `effective_price_tier`, `price_tier_source`
   - 구조 노출도: `competitor_count_100m`, `competitor_count_300m`, `new_competitors_90d`, `closed_competitors_90d`, `structural_pressure_idx`, `structural_synergy_idx`, `synergy_degree`
   - 관측 보정 노출도 **(v1.2)**: `competition_pressure_idx`, `complement_synergy_idx`, `coshop_degree`, `pressure_observed_share`
   - 매출 성과: `relative_sales_ratio`, `sales_growth_yoy`, `sales_excess_yoy`, `avg_ticket_yoy_pct`
   - 고객 성과 **(v1.2)**: `unique_customer_est`, `customers_r3m`, `customer_growth_yoy`, `customer_excess_yoy`, `relative_customer_ratio`, `spend_per_customer`, `visits_per_customer`, `new_customer_share`, `repeat_customer_rate`, `cross_shop_rate_competitor`, `cross_shop_change_yoy`, `cross_shop_rate_complement`, `cross_shop_source`
   - 판정: `risk_level` (`not_evaluated` / `normal` / `watch` / `high_risk`), `risk_reasons`
6. **`AreaCategorySnapshot`**
   - PK `{area_id}__{category_id}__{period_key}`. 롤업이면 `{area_id}__MID:{category_mid}__{period_key}`
   - 업종 **(v1.2)**: `category_level`, `category_id`(소분류 스냅샷만), `category_mid`, `category_major`
   - 구조·매출 지표: §3.7.1 전체, 기준선 값, `baseline_scope`
   - 고객 지표 **(v1.2)**: `unique_customers_dedup`, `customer_base_growth_yoy`, `customer_base_excess`, `customers_per_store_growth_yoy`, `multi_homing_rate`, `multi_homing_index`, `multi_homing_change`, `multi_homing_excess`, `external_inflow_share`, `customer_data_available`
   - 판정: `market_regime`, `regime_confidence`, `nearest_regime`, `regime_streak`, `regime_rule_trace`, `alert_tags`

### 4.2 관계 유형 (Link Types)

| 관계명 | Source | Target | 주요 엣지 속성 | 시간 처리 | 비즈니스 해석 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `LOCATED_IN` | `Merchant` | `TradeArea` | – | 유효기간 | 소속 상권 |
| `BELONGS_TO_CATEGORY` | `Merchant` | `Category` | `source_category_code`, `category_assignment` | 유효기간 | 분석 업종. 업종 전환 시 새 버전 |
| `OPERATES_UNDER` | `Merchant` | `Brand` | `is_franchise` | 유효기간 | 브랜드 소속 |
| `BRAND_CATEGORY` | `Brand` | `Category` | – | – | 브랜드 주력 업종 |
| `COMPETES_WITH` | `Merchant` | `Merchant` | `distance_m`, `category_id_i/j`, `category_pair_relation`, `competition_weight`, `price_tier_gap`, `is_same_brand`, `within_protection_radius`, `is_cannibal_candidate` | 유효기간 (SCD2) | **구조적** 직접 경쟁 |
| `SYNERGIZES_WITH` | `Merchant` | `Merchant` | `distance_m`, `category_id_i/j`, `synergy_weight`, `affinity_score` | 유효기간 | **구조적** 보완 시너지 |
| `SHARES_CUSTOMERS_WITH` | `Merchant` | `Merchant` | `period_key`, `shared_customers`, `overlap_ratio_i/j`, `jaccard`, `overlap_lift`, `same_day_ratio`, `same_day_lift`, `nonsame_day_lift`, `overlap_change_yoy`, `category_pair_relation`, `has_structural_link` | **기간별 링크 (v1.2)** | **관측된** 고객 공유. 구조 링크가 없는 쌍도 포함 |
| `COMPLEMENTARY_TO` | `Category` | `Category` | `affinity_score`, `score_source`, `affinity_score_observed` | – | 업종 보완 관계 (전문가 지정 + 관측값) |
| `HAS_PERIOD_SNAPSHOT` | `Merchant` | `MerchantPeriodSnapshot` | `period_key` | – | 월별 상태 |
| `IN_MARKET_STATE` | `MerchantPeriodSnapshot` | `AreaCategorySnapshot` | `period_key`, `category_level` | – | 해당 월 소속 국면 (소분류 + 롤업) |
| `HAS_MARKET_STATE` | `TradeArea` | `AreaCategorySnapshot` | `period_key`, `market_regime` | – | 상권의 국면 |
| `OBSERVES_CATEGORY` | `AreaCategorySnapshot` | `Category` | `period_key` | – | 관측 업종 (롤업은 해당 중분류의 소분류 전체와 연결) |
| `ADJACENT_AREA` | `TradeArea` | `TradeArea` | `centroid_dist_m` | – | 인접 상권 |

- `COMPETES_WITH`, `SYNERGIZES_WITH`, `SHARES_CUSTOMERS_WITH`는 무방향이다. `merchant_id`가 작은 쪽을 Source로 하여 한 번만 저장한다.
- `SHARES_CUSTOMERS_WITH`는 매달 값이 바뀌므로 SCD2 버전을 만들지 않는다. 대신 기간마다 링크를 따로 생성한다. 구조 링크(SCD2)는 천천히 변하는 관계, 관측 링크(기간별)는 매월 측정하는 관계로 역할을 나눈다.
- `has_structural_link`: 같은 쌍에 `COMPETES_WITH` 또는 `SYNERGIZES_WITH` 링크가 있는지 여부. false인데 lift가 높으면 규칙 5.4의 관계 발견 대상이 된다.

### 4.3 링크 유효기간 규약 (SCD Type 2)
유효기간을 갖는 링크는 `link_id`, `valid_from`, `valid_to`(NULL이면 현재 유효)를 가진다.

- **가맹점 사이 구조 링크의 기본 유효기간:** `valid_from = max(개업일)`, `valid_to = min(폐업일)`
- **새 버전 생성:** 판정이나 가중치에 영향을 주는 속성(가격대, **업종**, 브랜드, 위치)이 바뀌면 기존 링크를 변경일로 닫고 새 버전을 연다. 가중치가 같으면 새 버전을 만들지 않는다.
- **휴업:** 링크는 유지한다. 대신 노출도를 집계할 때 해당 월 `active_days < MIN_ACTIVE_DAYS`인 상대 점포는 제외한다.
- **시점(as-of) 조회:** `valid_from <= d AND (valid_to IS NULL OR valid_to > d)`

---

## 5. 액션 및 진단 규칙

### 5.1 `Flag_OverCompetition_Zone` (과열경쟁 상권 경보)
- **조건:** `market_regime == 'OVER_COMPETITION'` AND `regime_streak >= ALERT_MIN_STREAK` AND `regime_confidence >= ALERT_MIN_CONFIDENCE`
  - 소분류 스냅샷이 우선이고, 소분류가 판정 불가일 때만 롤업 스냅샷을 쓴다.
- **액션:**
  1. 스냅샷에 `OVER_COMPETITION_ZONE` 태그를 붙인다.
  2. `IN_MARKET_STATE`로 연결된 `MATURE` 점포를 아래 기준으로 분류한다.
     - **수준 조건:** `relative_sales_ratio < 0.7`
     - **추세 조건:** `sales_excess_yoy < 0`
     - 두 조건 모두 만족하면 `high_risk`, 하나만 만족하면 `watch`
  3. 고객 증거 **(v1.2)**는 `risk_reasons`에 근거로 추가한다. 등급을 직접 올리지는 않는다.
     - `customer_excess_yoy < 0` → 고객 이탈
     - `cross_shop_change_yoy >= CROSS_SHOP_RISE_TH` → 내 고객이 경쟁점도 함께 이용하기 시작함
  4. `RAMP_UP` 점포는 `not_evaluated`로 두고 별도로 보고한다.
- **과열 전조:** `TRANSITIONAL`이면서 `nearest_regime == 'OVER_COMPETITION'`이면 `OVER_COMPETITION_PRECURSOR` 태그만 붙인다.

### 5.2 `Detect_SameBrand_Cannibalization` (동일 브랜드 자기잠식 탐지)
- **조건 (v1.1):**
  - `is_cannibal_candidate == true`인 쌍에서 늦게 개업한 점포가 최근 12개월 안에 개업했다.
  - 먼저 개업한 기존 점포가 그 시점에 `MATURE`였다.
  - 기존 점포의 개업 후 R3M 매출 YoY − 같은 상권 × 업종 동일점포 성장률 ≤ `CANNIBAL_EXCESS_TH`
- **고객 이동 증거와 증거 수준 (v1.2):**
  - `migration_ratio` = 개업 후 R3M 동안 두 점포의 공유 고객 수 / 기존 점포의 **전년 동기** R3M 고객 수
  - `evidence_level`:
    | 수준 | 조건 | 의미 |
    | :--- | :--- | :--- |
    | `STRONG` | `migration_ratio >= CANNIBAL_MIGRATION_TH` AND `customer_excess_yoy <= CANNIBAL_EXCESS_TH` | 고객이 실제로 신규 점포로 옮겨감 |
    | `SALES_ONLY` | 공유 고객 데이터가 관측되지 않음 | 매출 하락만 확인 |
    | `MODERATE` | 관측됐고 위 두 조건 모두에 해당하지 않음 (예: 이동 비중은 중간, 또는 이동은 크지만 고객 수 초과 감소가 약함) | 고객 이동이 일부 확인됨 (구현 중 추가) |
    | `WEAK` | 관측은 됐지만 `migration_ratio < CANNIBAL_MIGRATION_LOW` | 매출 하락이 고객 이동으로 설명되지 않음. 다른 원인 점검 필요 |
  - `customer_excess_yoy` = 기존 점포 고객 수 YoY − 같은 상권 × 업종 동일점포 고객 성장률 (%p)
- **액션:** 브랜드 본사·영업 담당자 대상 경고를 생성한다. 경고에는 두 점포, 거리, 보호 반경, 초과 하락폭, `migration_ratio`, `evidence_level`을 포함한다. `WEAK`는 경고 대신 참고 알림으로 분류한다.

### 5.3 `Identify_Agglomeration_Anchor` (집적 시너지 앵커 식별)
- **조건:** `market_regime == 'AGGLOMERATION_SYNERGY'` AND `regime_confidence >= ALERT_MIN_CONFIDENCE`
  - 대상: 해당 상권의 `MATURE` 점포 (해당 업종 및 보완 업종)
- **지표:**
  - 연결 차수: 관측 데이터가 있으면 `coshop_degree`, 없으면 `synergy_degree`
  - `neighbor_uplift`: 시너지 이웃 중 동일점포인 점포들의 `sales_excess_yoy`를, `synergy_weight × coshop_factor`로 가중평균한 값
  - `anchor_inflow` **(v1.2)**: 앵커 고객 중 같은 날 이웃 점포를 함께 이용한 비중 (`cross_shop_rate_complement`). 앵커가 동반 소비를 일으키는 정도
- **판정:** 연결 차수와 `neighbor_uplift`가 모두 상권 안 상위 10%인 점포를 앵커 후보로 뽑는다.
- **액션:** 앵커 후보와 추천 보완 업종 리스트를 도출한다.
  - 추천 보완 업종: 앵커 업종과 보완 관계인 업종(전문가 지정 + 관측 `COMPLEMENTARY` 후보) 중, 해당 상권의 밀도 백분위가 `ANCHOR_RECOMMEND_MAX_PCTL` 이하인 업종
- 상관관계 기반 후보이며, 인과 검증은 부록 B로 남긴다.

### 5.4 `Discover_Category_Relation` (업종 관계 발견) — **(v1.2 신규)**
- **조건:**
  - `agg_category_affinity_observed`의 `suggested_relation`이 마스터의 `relation_type`과 다르거나 마스터에 없다.
  - 최근 `RELATION_STABLE_MONTHS`(기본 3)개월 연속 같은 제안이 나왔다.
  - 관측 쌍 수가 `MIN_PAIRS_FOR_RELATION` 이상이다.
- **추가 탐지:** `SHARES_CUSTOMERS_WITH` 중 `has_structural_link == false`이면서 `nonsame_day_lift ≥ ALTERNATION_LIFT_TH`인 쌍이 많은 업종 조합은 "숨은 대체 관계"로 보고한다.
- **액션:** 업종 관계 마스터 갱신 후보 리포트를 생성한다 (자동 반영하지 않음).

---

## 6. 설정값 (`src/config.py`)

모든 값은 초기 가정이며, 실데이터로 보정해야 한다.

| 상수 | 기본값 | 용도 |
| :--- | :--- | :--- |
| `R_MAX_M` / `RADIUS_BANDS_M` | 500 / (100, 300, 500) | 쌍 관계 탐색 반경 |
| `DECAY_SCALE_M` | 200 | 거리 감쇠 스케일 |
| `SUBSTITUTION_COEF` | exact 1.0 / group 0.7 | 대체도 계수 |
| `PRICE_OVERLAP_COEF` | 1.0 / 0.6 / 0.3 | 가격대 중복 계수 |
| `DEFAULT_PROTECTION_RADIUS_M` | 250 | 보호 반경 기본값 |
| `MIN_TX_FOR_TIER` | 30 | 가격대 도출 최소 거래 수 |
| `RAMP_UP_MONTHS` / `MIN_ACTIVE_DAYS` | 6 / 20 | 생애주기, 정상영업 판정 |
| `MIN_STORES` / `MIN_SAME_STORES` / `MIN_BASELINE_AREAS` | 5 / 3 / 3 | 표본 요건 |
| `DENSITY_HIGH_PCTL` / `DENSITY_LOW_PCTL` | 0.8 / 0.4 | 밀도 기준 |
| `SS_DECLINE_TH` / `CLOSURE_EXCESS_TH` | −5.0%p / +2.0%p | 과열 기준 |
| `DEMAND_EMERGING_TH` / `SS_EMERGING_TH` | +10.0%p / +5.0%p | 성장 기준 |
| `OVER_MIN_SUPPORT_SIGNALS` | 2 | 보조 신호 필요 개수 (고객 지표 미관측 시, 3개 중) |
| `OVER_MIN_SUPPORT_WITH_CUSTOMER` | 3 | **(v1.2)** 보조 신호 필요 개수 (고객 지표 관측 시, 5개 중) |
| `MULTI_HOMING_RISE_TH` | +2.0%p | **(v1.2)** 복수 이용률 초과 상승 기준 |
| `MIN_SHARED_CUSTOMERS` | 5 | **(v1.2)** 공유 고객 마스킹 하한 |
| `OVERLAP_LIFT_REF` / `COSHOP_LIFT_REF` | 2.0 / 2.0 | **(v1.2)** 관측 보정 계수 정규화 기준 |
| `OVERLAP_FACTOR_MIN` / `OVERLAP_FACTOR_MAX` | 0.5 / 2.0 | **(v1.2)** 관측 보정 계수 범위 |
| `COSHOP_LIFT_TH` / `ALTERNATION_LIFT_TH` | 1.5 / 1.5 | **(v1.2)** 보완·대체 관계 제안 기준 |
| `CROSS_SHOP_RISE_TH` | +3.0%p | **(v1.2)** 경쟁점 교차 이용 증가 기준 |
| `CANNIBAL_EXCESS_TH` | −10.0%p | 자기잠식 초과 하락 기준 |
| `CANNIBAL_MIGRATION_TH` / `CANNIBAL_MIGRATION_LOW` | 0.15 / 0.05 | **(v1.2)** 고객 이동 증거 기준 |
| `ROLLUP_CONFIDENCE_FACTOR` | 0.8 | **(v1.2)** 중분류 롤업 신뢰도 할인 |
| `NO_CUSTOMER_CONFIDENCE_FACTOR` | 0.85 | **(v1.2)** 고객 지표 미관측 시 신뢰도 할인 |
| `RELATION_STABLE_MONTHS` / `MIN_PAIRS_FOR_RELATION` | 3 / 10 | **(v1.2)** 업종 관계 발견 요건 |
| `ALERT_MIN_CONFIDENCE` / `ALERT_MIN_STREAK` | 0.5 / 2 | 경보 요건 |
| `ANCHOR_TOP_PCTL` / `ANCHOR_RECOMMEND_MAX_PCTL` | 0.9 / 0.5 | 앵커 판정 |

---

## 7. 프로젝트 구조와 구현 현황

```text
merchant_competition_ontology/
├── DESIGN_v1.1.md / DESIGN_v1.2.md
├── README.md
├── schemas/
│   ├── raw_datasets.sql              # 원시 데이터셋 DDL (업종코드 매핑, 고객·공유 고객 포함)
│   ├── aggregated_metrics.sql        # 중간 집계 계약 (쌍 관측 지표, 업종 관측 친화도 포함)
│   └── ontology_model.json           # 객체·링크·액션 정의 (scripts/export_ontology_model.py 로 생성)
├── scripts/
│   └── export_ontology_model.py
├── src/
│   ├── config.py
│   ├── generate_sample_data.py       # 시나리오 목업 데이터 (--no-customers 로 고객 데이터 제외)
│   ├── compute_metrics.py            # §3.0, §3.1, §3.4~§3.7
│   ├── customer_overlap.py           # §3.2, §3.3
│   ├── regime.py                     # §3.7 결정 트리
│   ├── build_ontology.py             # §4 객체·링크, §5 규칙 4종
│   └── query_examples.py
└── tests/
    └── test_competition_ontology.py
```

**구현 현황:** v1.2 범위가 구현되어 있고 아래 테스트가 모두 통과한다. 샘플 데이터 기준 결과:
- 집적·과열·포화·성장 네 상권이 의도한 국면으로 판정된다. 과열 상권은 보조 신호 5개를 모두 충족한다(고객 기반 −6.8%p, 복수 이용 +17.8%p).
- 자기잠식 1건이 `STRONG`(migration_ratio 0.26, 고객 초과 감소 −21%p)으로 탐지된다.
- 마스터에 없는 업종 관계 2건(베이커리–카페 보완, 카페–편의점 대체)이 발견 후보로 보고된다.
- 고객 데이터를 빼고 돌리면 과열 상권은 그대로 과열로 판정되고, 신뢰도는 0.85 이하로 낮아지며, 자기잠식 증거는 `SALES_ONLY`가 된다.

### 필수 테스트 케이스
v1.1 항목:
1. 국면 완전성·배타성 (무작위 지표 10,000건)
2. 시나리오별 국면 판정
3. 거시 효과 분리
4. 램프업 왜곡 차단
5. as-of 조회
6. 플래그 중첩
7. 브랜드별 보호 반경
8. `RAMP_UP` 점포가 `high_risk`로 분류되지 않음

v1.2 추가 항목:

9. **제로섬 구분:** 점포 수와 매출 변화는 같지만, 고유 고객 수는 그대로이고 복수 이용률만 오르는 상권은 `OVER_COMPETITION`으로 판정되고, 고유 고객 수가 늘어나는 상권은 `OVER_COMPETITION`으로 판정되지 않는가 (단위 테스트는 동일점포 매출 하락을 고정하므로 `AGGLOMERATION_SYNERGY`까지는 요구하지 않는다)
10. **고객 지표 결측 폴백:** 고객 데이터를 빼면 보조 신호 필요 개수가 2개(3개 중)로 바뀌고, 신뢰도에 할인 계수가 적용되는가
11. **lift 계산:** 규모가 다른 두 쌍이 같은 `overlap_lift`를 가질 때 `overlap_ratio`는 달라지는가 (비대칭 비중과 규모 보정 지표가 구분되는지)
12. **마스킹:** 마스킹된 셀은 0이 아니라 결측으로 처리되어 `overlap_factor = 1.0`이 되는가
13. **자기잠식 증거 수준:** 고객 이동 유/중간/무/미관측 시나리오가 각각 `STRONG` / `MODERATE` / `WEAK` / `SALES_ONLY`로 분류되는가
14. **업종 롤업:** 소분류 표본이 부족한 상권이 중분류로 판정되고, 신뢰도 할인이 적용되는가
15. **업종 매핑:** `UNMAPPED` 점포가 쌍 관계와 판정에서 제외되는가
16. **업종 관계 발견:** 마스터에 없는 보완·대체 관계가 3개월 연속 관측되면 한 번 보고되고, 마스터와 일치하는 관계는 보고되지 않는가

---

## 부록 A. 국면별 해석 가이드

| 국면 | 매출 신호 | 고객 신호 (v1.2) | 권장 대응 |
| :--- | :--- | :--- | :--- |
| `AGGLOMERATION_SYNERGY` | 진입에도 기존 점포 매출이 권역보다 좋음 | 고유 고객·외부 유입 증가 | 앵커 식별, 보완 업종 유치 |
| `OVER_COMPETITION` | 기존 점포가 권역보다 뚜렷하게 부진 | 고유 고객 정체 + 복수 이용률 상승 (제로섬) | 경보, 고위험 점포 관리, 출점 억제 |
| `SATURATED_STAGNANT` | 진입 정지, 완만한 위축 | 고유 고객 정체·감소 | 업종 전환·리포지셔닝 |
| `EMERGING_UNDER_SUPPLIED` | 저밀도에서 수요 급성장 | 외부 유입 비중 높음 | 출점 기회 |
| `TRANSITIONAL` | 뚜렷한 국면 없음 | – | 모니터링 (과열 전조 주의) |
| `INSUFFICIENT_DATA` | 표본·이력 부족 | – | 판정 보류 (중분류 롤업 확인) |

## 부록 B. 이월 항목 (v1.3 이후)
- **상권 간 유출입:** `spillover_index`. 고객 거주지 → 방문지 흐름 데이터가 필요하다. §2.9의 `new_customers_dedup`를 유입 출처별로 나누면 확장할 수 있다.
- **경계 효과:** H3 셀 기반으로 국면 판정을 통일하거나 경계를 보정한다.
- **연산량:** 공간 인덱스(BallTree, H3 k-ring)를 도입한다. 현재 구현은 전체 쌍을 벡터화해 계산한다.
- **앵커 인과 검증:** 앵커 개업 전후 비교(event study). 공유 고객 데이터가 있으면 개업 전후의 동반 이용 변화로 검증할 수 있다.
- **신규 점포 평가:** 업종별 코호트 램프업 커브.

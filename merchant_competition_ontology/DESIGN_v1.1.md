# 가맹점 집적 효과 및 과열경쟁 모니터링을 위한 관계 기반 경쟁 온톨로지 설계서 v1.1

> v1.0 검토 결과 중 **구현 전 필수 보완 5개 항목**을 반영한 개정판이다. 나머지 보완 사항은 [부록 B. v1.2 이월 항목](#부록-b-v12-이월-항목)에 남겨 두었다.

## 0. 변경 이력 (v1.0 → v1.1)

| # | 항목 | v1.0 문제 | v1.1 반영 내용 | 반영 위치 |
| :-- | :--- | :--- | :--- | :--- |
| 1 | 국면 판정 로직 | 조건 사이에 빈 구간·중복이 있고 "고밀도·폐업률·유동인구"가 정의되지 않음. `regime_confidence` 산식 없음 | 순서가 고정된 결정 트리, `TRANSITIONAL`·`INSUFFICIENT_DATA` 국면 추가, 모든 임계치 수치화, 신뢰도·연속기간 산식 정의 | §3.5, §3.6 |
| 2 | 시계열 객체·링크 | `MerchantPeriodSnapshot`이 원칙에만 있고 객체 정의에서 누락. 링크에 유효기간이 없어 과거 경쟁 구도를 복원할 수 없음 | `MerchantPeriodSnapshot` 객체 추가, 가맹점 지표 이관, 링크 유효기간(`valid_from`/`valid_to`, SCD Type 2) 도입 | §4.1, §4.2, §4.3 |
| 3 | 거시 효과 분리 | 경기·계절성·업종 전체 추세를 과열로 오판할 수 있음. 월 단위 기간과 QoQ 비교가 섞여 있음 | 월 단위 `period_key` + 최근 3개월(R3M) 전년동기(YoY) 비교로 통일. 상위권역 동일 업종 기준선 대비 초과 성장률(`*_excess`)로 판정 | §3.4 |
| 4 | 신규 점포 램프업 왜곡 | 개업 초기 저매출 때문에 신규 진입이 많을수록 점포당 매출이 기계적으로 하락 | 생애주기 단계(`RAMP_UP`/`MATURE`) 도입, 동일점포(same-store) 성장률을 판정의 핵심 지표로 사용, 위험 판정 대상은 `MATURE` 점포로 한정 | §3.3, §3.5 |
| 5 | 쌍 관계 표현 | 단일 `pair_relation_type`의 값끼리 겹침. 상권 보호 반경과 개인 점포 가격대 데이터 없음 | 관계 플래그 분해, `raw_brands.protection_radius_m` 추가, 객단가 분위로 `effective_price_tier` 도출 | §2.4, §3.1, §3.2 |

부수 변경: 국면 판정에 시계열 유동인구가 필요해 `raw_area_period_metrics`를 추가했다(§2.7). 경보 규칙은 위 변경에 맞춰 다시 작성했다(§5).

---

## 1. 목적 및 핵심 설계 철학

본 설계서는 특정 상권과 인접 공간 안에서 가맹점 사이의 **집적 효과(Agglomeration Synergy)**와 **과열경쟁 압력(Over-competition / Cannibalization)**을 구조적으로 진단·모니터링하기 위한 문서다. 데이터 파이프라인, 중간 집계 지표, 온톨로지 객체·관계 모델, 의사결정 액션을 정의한다.

### 핵심 설계 철학
1. **관계 중심 모델링(Relation-First):** 물리적 근접성, 업종 대체·보완성, 브랜드 중복을 1급 모델 요소로 다룬다.
2. **집적과 과열의 구조적 분리:** "점포 수가 늘 때 **기존 점포**의 매출이 함께 오르는가, 희석되는가"로 구분한다.
3. **관측 주기와 스냅샷 분리:** 정적·준정적 마스터와 시계열 상태 스냅샷(`AreaCategorySnapshot`, `MerchantPeriodSnapshot`)을 분리한다.
4. **(신규) 기준선 대비 판정:** 모든 성장률 판정은 상위권역 동일 업종 기준선 대비 초과분(`excess`)으로 한다. 상권 고유의 변화와 거시·업종 공통 변화를 구분하기 위해서다.
5. **(신규) 시간 유효성:** 링크와 소속 관계는 유효기간을 가진다. 어느 시점(as-of)을 조회해도 당시의 경쟁 구도를 복원할 수 있어야 한다.
6. **(신규) 성숙 점포 기준 비교:** 매출 성과 비교와 위험 판정은 램프업을 마친 점포(`MATURE`)와 동일점포 집합을 기준으로 한다.

---

## 2. 필요 데이터셋 스키마 (Input Datasets)

v1.0 대비 변경된 컬럼은 **(v1.1)**으로 표시했다.

### 2.1 `raw_trade_areas` (상권 및 공간 셀 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `area_id` | STRING (PK) | 상권 또는 공간 셀 고유 ID (행정동/발달상권/H3 셀 등) |
| `area_name` | STRING | 상권/구역명 |
| `area_type` | STRING | `commercial_core` / `residential` / `office` / `transit` / `mixed` |
| `parent_region_id` | STRING | 상위 자치구/광역권 ID. **기준선 산출 단위** |
| `area_sqkm` | DOUBLE | 면적 (km²) |
| `lat` / `lon` | DOUBLE | 중심 좌표 |

> **(v1.1)** `floating_pop_index`는 기간에 따라 변하므로 `raw_area_period_metrics`(§2.7)로 옮겼다.

### 2.2 `raw_categories` (업종 마스터)
v1.0과 같다: `category_id`(PK), `category_major`, `category_mid`, `category_minor`, `substitute_group_id`, `avg_lifespan_months`.

### 2.3 `raw_category_affinity` (업종 간 보완·대체 관계)
v1.0과 같다: `source_category_id`, `target_category_id`, `relation_type`(`SUBSTITUTE`/`COMPLEMENTARY`), `affinity_score`(0~1).

### 2.4 `raw_brands` (브랜드 마스터)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `brand_id` | STRING (PK) | 브랜드 ID (비프랜차이즈는 `INDEPENDENT`) |
| `brand_name` | STRING | 브랜드명 |
| `category_id` | STRING (FK) | 주력 업종 ID |
| `price_tier` | STRING | `budget` / `mid` / `premium` (프랜차이즈만 유효, 개인 점포는 NULL) |
| `is_franchise` | BOOLEAN | 프랜차이즈 여부 |
| `protection_radius_m` | DOUBLE | **(v1.1)** 가맹계약상 영업지역(상권 보호) 반경(m). NULL이면 `config.DEFAULT_PROTECTION_RADIUS_M`을 적용 |

### 2.5 `raw_merchants` (가맹점 마스터 및 개·폐업 이력)
v1.0과 같다: `merchant_id`(PK), `merchant_name`, `area_id`, `category_id`, `brand_id`, `lat`, `lon`, `opened_date`, `closed_date`, `status`.

> 이전·업종 변경·브랜드 전환 이력이 있으면 `raw_merchant_history`(`merchant_id`, `attr`, `value`, `valid_from`, `valid_to`)로 따로 받는다. 이 이력은 링크 유효기간(§4.3)의 원천이 된다. 이력이 없으면 마스터 값을 개업일부터 폐업일까지 유효한 것으로 간주한다.

### 2.6 `raw_merchant_period_metrics` (월별 가맹점 실적)
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `period_key` | STRING | **(v1.1)** 월 단위 `YYYY-MM`으로 고정 (주 단위 폐지) |
| `merchant_id` | STRING (FK) | 가맹점 ID |
| `sales_amount` | DOUBLE | 월 매출액 |
| `tx_count` | INT | 월 결제 건수 |
| `unique_customer_est` | INT | 추정 이용 고객 수 |
| `repeat_customer_rate` | DOUBLE | 재방문 고객 비율 |
| `active_days` | INT | **(v1.1)** 해당 월의 실제 영업일 수 (휴업·부분월 판별용) |

### 2.7 `raw_area_period_metrics` (상권 월별 환경 지표) — **(v1.1 신규)**
| 컬럼명 | 타입 | 설명 |
| :--- | :--- | :--- |
| `area_id` | STRING (FK) | 상권 ID |
| `period_key` | STRING | `YYYY-MM` |
| `floating_pop_index` | DOUBLE | 월 유동인구 지수 |
| `card_payment_share_est` | DOUBLE | (선택) 추정 카드결제 비중. 있으면 매출 성장률 보정에 사용 |

**최소 이력 요건:** YoY와 R3M을 계산하려면 15개월 이상의 실적 이력이 필요하다.

---

## 3. 중간 집계 지표 정의 (Intermediate Aggregated Metrics)

### 3.0 기간·윈도우 규약 (공통)
- `period_key`는 월(`YYYY-MM`) 단위다. 스냅샷도 월마다 생성한다.
- **R3M 윈도우:** 기준월 `t`를 포함한 최근 3개월 `[t-2, t]`.
- **YoY 비교:** R3M(t)와 전년 동기 R3M(t-12)를 비교한다. 분기 대비(QoQ) 비교는 쓰지 않는다.
- **T12M 윈도우:** 개·폐업처럼 드물게 일어나는 사건은 최근 12개월 `[t-11, t]`로 집계한다.
- 성장률은 `%`, 기준선 대비 차이는 `%p`로 표기한다.

### 3.1 가맹점 쌍 관계 (`agg_merchant_pair_relations`) — 플래그 구조로 개편

반경 `R_max`(기본 500m) 안에 있는 두 가맹점 `(m_i, m_j)`에 대해 산출한다. 대상은 **두 점포의 영업기간이 겹치는 쌍**이다(§4.3). 이 표는 무방향이며 `m_i < m_j`인 한 행만 저장한다.

| 컬럼 | 정의 |
| :--- | :--- |
| `distance_m` | Haversine 거리(향후 도보 네트워크 거리로 교체 가능) |
| `is_exact_category` | `category_id` 동일 |
| `is_same_substitute_group` | `substitute_group_id` 동일이면서 `is_exact_category == false` |
| `is_complementary` | `raw_category_affinity`에 `COMPLEMENTARY` 쌍으로 등록 |
| `is_same_brand` | `brand_id` 동일이면서 `brand_id != 'INDEPENDENT'` |
| `is_franchise_pair` | 두 점포 모두 `is_franchise == true` |
| `protection_radius_m` | 동일 브랜드일 때 해당 브랜드의 `protection_radius_m`(NULL이면 기본값) |
| `within_protection_radius` | `is_same_brand AND distance_m <= protection_radius_m` |
| `price_tier_gap` | 두 점포 `effective_price_tier`(§3.2)의 등급 차이 (0/1/2) |

**파생 판정 (이전의 단일 `pair_relation_type`을 대체):**
- `is_competitor = is_exact_category OR is_same_substitute_group`
- `is_cannibal_candidate = is_same_brand AND is_franchise_pair AND within_protection_radius`
  (동일 브랜드 점포는 동일 업종이기도 하므로 `is_competitor`도 함께 true가 된다. 두 플래그는 배타적이지 않다.)

**가중치:**
- `substitution_coef` = 1.0 (`is_exact_category`) / 0.7 (`is_same_substitute_group`)
- `price_overlap_coef` = 1.0 (gap 0) / 0.6 (gap 1) / 0.3 (gap 2)
- `competition_weight = exp(-distance_m / DECAY_SCALE_M) × substitution_coef × price_overlap_coef` (`is_competitor`인 쌍만)
- `synergy_weight = exp(-distance_m / DECAY_SCALE_M) × affinity_score` (`is_complementary`인 쌍만)

### 3.2 실효 가격대 (`effective_price_tier`) — **(v1.1 신규)**
`MerchantPeriodSnapshot`마다 산출한다.
1. 브랜드가 프랜차이즈이고 `price_tier`가 있으면 그 값을 쓴다. `price_tier_source = 'BRAND'`
2. 그 외에는 R3M 평균 객단가(`sales_amount / tx_count`)를 **같은 `parent_region_id` × `category_id`** 안에서 백분위로 매긴다. P33 미만은 `budget`, P33~P67은 `mid`, P67 초과는 `premium`이다. `price_tier_source = 'DERIVED'`
3. R3M 거래가 `MIN_TX_FOR_TIER` 미만이면 `mid`로 두고 `price_tier_source = 'DEFAULT'`로 표시한다.

### 3.3 생애주기와 동일점포 집합 — **(v1.1 신규)**
- `tenure_months`: 개업일부터 기준월 말일까지의 개월 수
- `lifecycle_stage`: `tenure_months < RAMP_UP_MONTHS`(기본 6)이면 `RAMP_UP`, 아니면 `MATURE`
- **동일점포 집합 `S(t)`:** 아래 조건을 모두 만족하는 점포
  1. 현재 R3M(t)와 전년 R3M(t-12)의 6개월 모두 영업. 각 월 `active_days >= MIN_ACTIVE_DAYS`(기본 20)
  2. 전년 윈도우 시작 시점에 이미 `MATURE`
- `same_store_sales_growth_yoy = Σ_{S} sales_R3M(t) / Σ_{S} sales_R3M(t-12) − 1` (매출 가중 합계 방식)
- 보조 지표 `same_store_median_growth_yoy`: 점포별 성장률의 중앙값. 대형 점포 한두 곳이 합계를 좌우하는지 점검하는 데 쓴다.
- `all_store_sales_growth_yoy`: 신규·폐업을 포함한 점포당 평균 매출 성장률. 참고용이다.
- `dilution_gap = all_store_sales_growth_yoy − same_store_sales_growth_yoy`: 음수 폭이 크면 "신규 점포가 아직 작아서 평균이 떨어진 것"이다. 기존 점포가 잠식된 것과는 다르다.

### 3.4 기준선과 초과 지표 (`agg_baseline_region_category`) — **(v1.1 신규)**
각 `(parent_region_id, category_id, period_key)`에 대해 대상 상권을 **제외한(leave-one-out)** 나머지 상권들의 합계로 기준선을 계산한다.
- 기준선 지표: `base_same_store_growth`, `base_demand_growth`(업종 전체 매출 성장률), `base_closure_rate_12m`, `base_avg_ticket_growth`, `base_floating_pop_growth`
- **폴백:** 같은 권역의 비교 상권이 `MIN_BASELINE_AREAS`(기본 3) 미만이면, 전국의 같은 `area_type` × `category_id`를 기준선으로 쓴다. 이때 `baseline_scope`에 기록한다(`REGION` / `NATIONAL_AREA_TYPE`).
- **초과 지표:** `x_excess = x_area − x_baseline` (%p)
- **카드 비중 보정(선택):** `card_payment_share_est`가 있으면 매출 성장률을 `(1+g) / (share_t / share_{t-12}) − 1`로 보정한 뒤 초과 지표를 계산한다.

### 3.5 가맹점별 기간 노출도 (`agg_merchant_exposure`)
`(merchant_id, period_key)`마다 산출하며, 결과는 `MerchantPeriodSnapshot`으로 적재한다. 기준 시점은 해당 월의 말일이다.
- `competitor_count_100m`, `competitor_count_300m`: 기준 시점에 유효한 `is_competitor` 링크 수
- `new_competitors_90d`, `closed_competitors_90d`: 기준 시점 이전 90일 안에 반경 300m 내에서 개업·폐업한 경쟁 점포 수
- `competition_pressure_idx = Σ competition_weight`, `complement_synergy_idx = Σ synergy_weight` (기준 시점에 유효한 링크만 합산)
- `relative_sales_ratio`: 같은 상권 × 업종의 **`MATURE` 점포** R3M 매출 중앙값 대비 비율. `RAMP_UP` 점포는 NULL
- `sales_growth_yoy`: 점포의 R3M YoY 매출 성장률 (해당 점포가 `S(t)`에 속할 때만)
- `sales_excess_yoy = sales_growth_yoy − base_same_store_growth`
- `avg_ticket_yoy_pct`: R3M 평균 객단가 YoY 변화율 (v1.0의 QoQ를 대체)

### 3.6 상권 × 업종 국면 판정 (`agg_area_category_regime`)

#### 3.6.1 입력 지표
| 지표 | 정의 |
| :--- | :--- |
| `active_store_count` | 기준월 말일 기준 영업 중 점포 수 |
| `same_store_count` | 동일점포 집합 `S(t)`의 크기 |
| `store_density_per_sqkm` | `active_store_count / area_sqkm` |
| `density_pctl` | 같은 `parent_region_id` × `category_id` 상권들 안에서 매긴 밀도 백분위(0~1). 폴백 규칙은 §3.4와 같다 |
| `net_store_growth_12m` | `(개업_T12M − 폐업_T12M) / active_store_count(t-12)` |
| `ss_excess` | `same_store_sales_growth_yoy − base_same_store_growth` |
| `demand_excess` | 상권 × 업종 총매출 YoY 성장률 − `base_demand_growth` |
| `closure_rate_12m` / `closure_excess` | `폐업_T12M / active_store_count(t-12)` / 기준선 대비 차이 |
| `ticket_excess` | 상권 × 업종 R3M 평균 객단가 YoY 변화율 − `base_avg_ticket_growth` |
| `floating_pop_growth_yoy` | 상권 유동인구 지수의 R3M YoY 변화율 |

#### 3.6.2 결정 트리 (위에서부터 처음 만족하는 국면을 채택)

```text
G0. INSUFFICIENT_DATA
    active_store_count < MIN_STORES(5)  OR  same_store_count < MIN_SAME_STORES(3)
    OR 실적 이력 < 15개월

G1. OVER_COMPETITION
    핵심 조건 (모두 만족):
      (net_store_growth_12m > 0  OR  density_pctl >= DENSITY_HIGH_PCTL(0.8))
      AND ss_excess <= SS_DECLINE_TH(-5.0%p)
    보조 신호 (3개 중 2개 이상):
      a) demand_excess <= 0                         # 총수요 정체·둔화
      b) ticket_excess < 0                          # 객단가 하락
      c) closure_excess >= CLOSURE_EXCESS_TH(+2.0%p) # 폐업률 상승
    ※ 핵심 조건만 만족하고 보조 신호가 2개 미만이면 G1 불채택
      (G5에서 nearest_regime = OVER_COMPETITION으로 남아 '과열 전조'로 식별된다)

G2. EMERGING_UNDER_SUPPLIED
    density_pctl <= DENSITY_LOW_PCTL(0.4)
    AND demand_excess >= DEMAND_EMERGING_TH(+10.0%p)
    AND ss_excess >= SS_EMERGING_TH(+5.0%p)

G3. AGGLOMERATION_SYNERGY
    net_store_growth_12m > 0
    AND ss_excess >= 0
    AND demand_excess > 0
    AND closure_excess <= 0

G4. SATURATED_STAGNANT
    net_store_growth_12m <= 0                       # 신규 진입 정지 또는 순감
    AND SS_DECLINE_TH < ss_excess < 0               # 완만한 위축
    AND (floating_pop_growth_yoy <= 0 OR demand_excess <= 0)

G5. TRANSITIONAL
    위 조건 중 어느 것도 만족하지 않음
```

- **완전성:** G5가 나머지를 모두 받으므로 국면이 비는 경우가 없다.
- **배타성:** 판정 순서를 고정했으므로 한 스냅샷은 정확히 하나의 국면만 가진다.
- **판정 순서의 근거:** 경보 우선순위가 높은 과열(G1)을 먼저 본다. 저밀도 고성장(G2)은 점포가 늘어나는 집적(G3)과 겉으로 비슷하므로, 밀도 조건이 더 구체적인 G2를 먼저 판정한다.

#### 3.6.3 신뢰도·연속성
- `data_factor = min(1, same_store_count / 10)`
- `margin_factor`: 채택된 국면의 필수 조건 `i`마다 `m_i = |x_i − θ_i| / s_i`를 구하고, 그중 최솟값을 [0, 1]로 자른 값. `s_i`는 지표별 스케일(성장률 5%p, 백분위 0.1, 순증감률 0.05)
- `regime_confidence = data_factor × margin_factor` (G0·G5는 NULL)
- `nearest_regime`: G5일 때, 조건 충족 비율이 가장 높은 국면 (G1은 핵심 조건 기준)
- `regime_streak`: 같은 국면이 연속된 기간 수 (현재 기간 포함)
- `regime_rule_trace`: 각 조건의 충족 여부와 실제 값 (JSON). 원인 역추적에 쓴다.

---

## 4. 온톨로지 모델 (Object Types & Link Types)

### 4.1 객체 유형 (Object Types)

1. **`TradeArea` (상권)** — PK `area_id`. 속성: `area_name`, `area_type`, `parent_region_id`, `area_sqkm`, `lat`, `lon`
2. **`Category` (업종)** — PK `category_id`. 속성은 v1.0과 같다.
3. **`Brand` (브랜드)** — PK `brand_id`. 속성: `brand_name`, `category_id`, `price_tier`, `is_franchise`, **`protection_radius_m`**
4. **`Merchant` (가맹점) — 정적 속성 + 최신값 뷰**
   - PK `merchant_id`
   - 정적 속성: `merchant_name`, `area_id`, `category_id`, `brand_id`, `lat`, `lon`, `opened_date`, `closed_date`, `status`
   - 최신값 뷰(파생): `latest_snapshot_id`, `latest_risk_level`
   - **(v1.1)** 기간별 지표(`competitor_count_300m`, `competition_pressure_idx`, `complement_synergy_idx`, `relative_sales_ratio`, `risk_level`)는 `MerchantPeriodSnapshot`으로 옮겼다. `Merchant`에는 최신값의 사본만 둔다.
5. **`MerchantPeriodSnapshot` (가맹점 기간 스냅샷) — (v1.1 신규)**
   - PK `snapshot_id` = `{merchant_id}__{period_key}`
   - 실적: `sales_amount`, `tx_count`, `avg_ticket`, `unique_customer_est`, `repeat_customer_rate`, `active_days`
   - 생애주기: `tenure_months`, `lifecycle_stage`, `is_same_store`
   - 가격대: `effective_price_tier`, `price_tier_source`
   - 노출도: `competitor_count_100m`, `competitor_count_300m`, `new_competitors_90d`, `closed_competitors_90d`, `competition_pressure_idx`, `complement_synergy_idx`
   - 성과: `relative_sales_ratio`, `sales_growth_yoy`, `sales_excess_yoy`, `avg_ticket_yoy_pct`
   - 판정: `risk_level` (`not_evaluated` / `normal` / `watch` / `high_risk`), `risk_reasons` (ARRAY<STRING>)
6. **`AreaCategorySnapshot` (상권 × 업종 스냅샷)**
   - PK `snapshot_id` = `{area_id}__{category_id}__{period_key}`
   - 속성: §3.6.1의 입력 지표 전체, `baseline_scope`, `market_regime`, `regime_confidence`, `nearest_regime`, `regime_streak`, `regime_rule_trace`, `alert_tags`

### 4.2 관계 유형 (Link Types)

| 관계명 | Source | Target | 주요 엣지 속성 | 유효기간 | 비즈니스 해석 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `LOCATED_IN` | `Merchant` | `TradeArea` | – | ✅ | 가맹점이 속한 상권 (이전 시 새 버전) |
| `BELONGS_TO_CATEGORY` | `Merchant` | `Category` | – | ✅ | 주력 업종 (업종 변경 시 새 버전) |
| `OPERATES_UNDER` | `Merchant` | `Brand` | `is_franchise` | ✅ | 브랜드 소속 (브랜드 전환 시 새 버전) |
| `BRAND_CATEGORY` | `Brand` | `Category` | – | – | **(v1.1)** 브랜드의 주력 업종 |
| `COMPETES_WITH` | `Merchant` | `Merchant` | `distance_m`, `competition_weight`, `is_exact_category`, `is_same_substitute_group`, `is_same_brand`, `within_protection_radius`, `is_cannibal_candidate`, `price_tier_gap` | ✅ | 반경 내 직접 경쟁 (과열 압력 전파 경로) |
| `SYNERGIZES_WITH` | `Merchant` | `Merchant` | `distance_m`, `synergy_weight`, `affinity_score` | ✅ | 반경 내 보완·집적 시너지 |
| `COMPLEMENTARY_TO` | `Category` | `Category` | `affinity_score` | – | 업종 구조 차원의 보완 관계 |
| `HAS_PERIOD_SNAPSHOT` | `Merchant` | `MerchantPeriodSnapshot` | `period_key` | – | **(v1.1)** 가맹점의 월별 상태 |
| `IN_MARKET_STATE` | `MerchantPeriodSnapshot` | `AreaCategorySnapshot` | `period_key` | – | **(v1.1)** 해당 월에 이 점포가 속한 상권 × 업종 국면. 경보 규칙의 대상 점포를 찾는 경로 |
| `HAS_MARKET_STATE` | `TradeArea` | `AreaCategorySnapshot` | `period_key`, `market_regime` | – | 상권의 기간·업종별 국면 |
| `OBSERVES_CATEGORY` | `AreaCategorySnapshot` | `Category` | `period_key` | – | 스냅샷이 관측하는 업종 |
| `ADJACENT_AREA` | `TradeArea` | `TradeArea` | `centroid_dist_m` | – | 인접 상권 (`spillover_index`는 v1.2로 이월) |

`COMPETES_WITH`와 `SYNERGIZES_WITH`는 **무방향**이다. 저장은 `merchant_id`가 작은 쪽을 Source로 하여 한 번만 하고, 조회할 때 양방향으로 탐색한다.

### 4.3 링크 유효기간 규약 (SCD Type 2) — **(v1.1 신규)**
유효기간 표시가 있는 링크는 모두 `link_id`, `valid_from`(DATE), `valid_to`(DATE, NULL이면 현재 유효)를 가진다.

- **가맹점 사이 링크의 기본 유효기간:**
  `valid_from = max(opened_date_i, opened_date_j)`, `valid_to = min(closed_date_i, closed_date_j)` (둘 다 NULL이면 NULL)
- **속성 변경 시:** 링크 판정이나 가중치에 영향을 주는 속성(`effective_price_tier`, 업종, 브랜드, 위치)이 바뀌면 기존 링크를 변경일로 닫고, 새 값으로 계산한 링크를 연다. 가중치가 같은 값으로 다시 계산되면 새 버전을 만들지 않는다.
- **휴업(`suspended`):** 링크는 유지한다. 대신 해당 월의 노출도를 집계할 때 `active_days < MIN_ACTIVE_DAYS`인 상대 점포는 제외한다.
- **시점(as-of) 조회:** `valid_from <= d AND (valid_to IS NULL OR valid_to > d)`
- 노출도 집계(§3.5)와 경보 규칙(§5)은 모두 해당 기간 말일을 기준으로 as-of 조회를 한다.

---

## 5. 온톨로지 기반 액션 및 진단 규칙

모든 규칙은 월별 스냅샷을 만든 뒤 실행한다. 판정 결과는 `risk_reasons` 또는 `alert_tags`에 규칙 ID와 근거 값으로 남긴다.

### 5.1 `Flag_OverCompetition_Zone` (과열경쟁 상권 경보)
- **조건:** `AreaCategorySnapshot.market_regime == 'OVER_COMPETITION'`
  AND `regime_streak >= 2` AND `regime_confidence >= ALERT_MIN_CONFIDENCE`(기본 0.5)
- **액션:**
  1. 스냅샷에 `alert_tags += 'OVER_COMPETITION_ZONE'`를 부여한다.
  2. `IN_MARKET_STATE` 역방향으로 연결된 `MerchantPeriodSnapshot` 중 아래 조건을 만족하는 점포를 `risk_level = 'high_risk'`로 갱신한다.
     `lifecycle_stage == 'MATURE'` AND `relative_sales_ratio < 0.7` AND `sales_excess_yoy < 0`
     (수준 조건만 쓰면 원래부터 매출이 낮던 점포까지 잡히므로 **추세 조건을 함께 건다.**)
  3. 위 조건 중 수준 조건이나 추세 조건 하나만 만족하는 `MATURE` 점포는 `watch`로 둔다.
  4. `RAMP_UP` 점포는 `not_evaluated`로 두고 별도 목록으로 보고한다.
- **과열 전조 보고:** `market_regime == 'TRANSITIONAL'` AND `nearest_regime == 'OVER_COMPETITION'`이면 `alert_tags += 'OVER_COMPETITION_PRECURSOR'`만 부여하고, 점포 위험 등급은 바꾸지 않는다.

### 5.2 `Detect_SameBrand_Cannibalization` (동일 브랜드 자기잠식 탐지)
- **조건:**
  - `COMPETES_WITH` 링크 중 `is_cannibal_candidate == true`
  - 두 점포 중 늦게 개업한 점포(신규 점포)가 최근 12개월 안에 개업했다. 링크의 `valid_from`이 신규 점포 개업일과 같다.
  - 먼저 개업한 점포(기존 점포)가 신규 점포 개업 시점에 `MATURE`였다.
  - 기존 점포의 **개업 후 R3M 매출 YoY 성장률 − 같은 상권 × 업종의 동일점포 성장률 ≤ −10%p**
    (개업 후 R3M = 신규 점포 개업월 다음 달부터의 3개월. 상권 전체 추세를 빼서 잠식 효과만 남긴다.)
- **액션:** 브랜드 본사·영업 담당자 대상 경고를 생성한다. 경고에는 두 점포, 거리, 해당 브랜드의 `protection_radius_m`, 초과 하락폭을 포함한다.

### 5.3 `Identify_Agglomeration_Anchor` (집적 시너지 앵커 식별)
- **조건:**
  - `AreaCategorySnapshot.market_regime == 'AGGLOMERATION_SYNERGY'` AND `regime_confidence >= ALERT_MIN_CONFIDENCE`
  - 대상: 그 상권의 `MATURE` 점포 (해당 업종 및 `COMPLEMENTARY_TO`로 연결된 업종)
  - 다음 두 지표가 모두 상권 안에서 상위 10%인 점포
    - `synergy_degree`: 유효한 `SYNERGIZES_WITH` 링크 수
    - `neighbor_uplift`: `SYNERGIZES_WITH`로 연결된 이웃 중 동일점포 집합에 속한 점포들의 `sales_excess_yoy`를 `synergy_weight`로 가중평균한 값
- **액션:** 상권 활성화 앵커 후보와, 그 앵커의 `COMPLEMENTARY_TO` 업종 중 상권 안에 밀도가 낮은 업종을 추천 보완 업종 리스트로 도출한다.
- **해석 주의:** 이 규칙은 상관관계에 근거한 **후보 식별**이다. 앵커 개업 전후 비교로 인과를 확인하는 단계는 v1.2에서 다룬다.

---

## 6. 설정값 (`src/config.py`) 초기값

모든 값은 초기 가정이며, 실데이터로 보정해야 한다.

| 상수 | 기본값 | 용도 |
| :--- | :--- | :--- |
| `R_MAX_M` / `RADIUS_BANDS_M` | 500 / (100, 300, 500) | 쌍 관계 탐색 반경 |
| `DECAY_SCALE_M` | 200 | 거리 감쇠 스케일 |
| `SUBSTITUTION_COEF` | exact 1.0 / group 0.7 | 대체도 계수 |
| `PRICE_OVERLAP_COEF` | gap0 1.0 / gap1 0.6 / gap2 0.3 | 가격대 중복 계수 |
| `DEFAULT_PROTECTION_RADIUS_M` | 250 | 브랜드 보호 반경 기본값 |
| `MIN_TX_FOR_TIER` | 30 | 가격대 도출 최소 거래 수(R3M) |
| `RAMP_UP_MONTHS` | 6 | 램프업 기간 |
| `MIN_ACTIVE_DAYS` | 20 | 월 정상영업 판정 영업일 수 |
| `MIN_STORES` / `MIN_SAME_STORES` | 5 / 3 | 국면 판정 최소 표본 |
| `MIN_BASELINE_AREAS` | 3 | 권역 기준선 최소 비교 상권 수 |
| `DENSITY_HIGH_PCTL` / `DENSITY_LOW_PCTL` | 0.8 / 0.4 | 고밀도·저밀도 기준 |
| `SS_DECLINE_TH` | −5.0%p | 동일점포 초과 하락 기준 |
| `CLOSURE_EXCESS_TH` | +2.0%p | 폐업률 초과 상승 기준 |
| `DEMAND_EMERGING_TH` / `SS_EMERGING_TH` | +10.0%p / +5.0%p | 성장 국면 기준 |
| `ALERT_MIN_CONFIDENCE` | 0.5 | 경보 최소 신뢰도 |
| `CANNIBAL_EXCESS_TH` | −10.0%p | 자기잠식 초과 하락 기준 |

---

## 7. 권장 프로젝트 구조

```text
merchant_competition_ontology/
├── README.md
├── DESIGN_v1.1.md                    # 본 설계서
├── schemas/
│   ├── raw_datasets.sql              # 원시 데이터셋 DDL (raw_area_period_metrics, protection_radius_m 포함)
│   ├── aggregated_metrics.sql        # 쌍 관계, 기준선, 노출도, 국면 판정 SQL
│   └── ontology_model.json           # Object/Link Types, 유효기간 규약
├── src/
│   ├── config.py                     # §6 설정값
│   ├── generate_sample_data.py       # 집적·과열·포화·성장·전환·자기잠식 시나리오 목업 (15개월 이상)
│   ├── compute_metrics.py            # 거리·가중치, 가격대, 생애주기, 동일점포, 기준선, 노출도
│   ├── regime.py                     # §3.6 결정 트리, 신뢰도, streak, rule_trace
│   ├── build_ontology.py             # 객체·링크(SCD2) 생성, §5 규칙 실행
│   └── query_examples.py             # as-of 경쟁 구도 조회, 과열 원인 역추적, 앵커 분석
└── tests/
    └── test_competition_ontology.py
```

### 필수 테스트 케이스
1. **국면 완전성·배타성:** 무작위 지표 조합 10,000건이 모두 정확히 하나의 국면에 배정되는가
2. **시나리오별 국면:** 목업의 집적·과열·포화·성장 상권이 의도한 국면으로 판정되는가
3. **거시 효과 분리:** 권역 전체 매출이 −10%인 경기 하락 시나리오에서, 상권 고유의 하락이 없으면 `OVER_COMPETITION`이 나오지 않는가
4. **램프업 왜곡 차단:** 신규 점포가 대거 진입해 `all_store_sales_growth`는 하락했지만 기존 점포 매출은 유지된 상권이 과열로 판정되지 않는가
5. **as-of 조회:** 폐업한 경쟁 점포의 링크가 폐업일 이후 조회에서 제외되고, 폐업일 이전 조회에서는 포함되는가
6. **플래그 중첩:** 동일 브랜드 쌍에서 `is_competitor`와 `is_cannibal_candidate`가 동시에 true인가
7. **보호 반경:** 브랜드별 `protection_radius_m`이 다를 때 `within_protection_radius`가 브랜드 값을 따르는가 (NULL이면 기본값)
8. **위험 판정 범위:** `RAMP_UP` 점포가 `high_risk`로 분류되지 않는가

---

## 부록 A. 국면별 해석 가이드

| 국면 | 의미 | 권장 대응 |
| :--- | :--- | :--- |
| `AGGLOMERATION_SYNERGY` | 진입이 늘어도 기존 점포 매출이 권역보다 좋음 | 앵커 식별, 보완 업종 유치 |
| `OVER_COMPETITION` | 진입·고밀도 상태에서 기존 점포가 권역보다 뚜렷하게 부진 | 경보, 고위험 점포 관리, 출점 억제 |
| `SATURATED_STAGNANT` | 진입이 멈췄고 완만히 위축 | 업종 전환·리포지셔닝 검토 |
| `EMERGING_UNDER_SUPPLIED` | 저밀도에서 수요가 빠르게 성장 | 출점 기회 |
| `TRANSITIONAL` | 뚜렷한 국면 없음. `nearest_regime`으로 방향 확인 | 모니터링 (과열 전조면 주의) |
| `INSUFFICIENT_DATA` | 표본·이력 부족 | 판정 보류 |

## 부록 B. v1.2 이월 항목
- **상권 간 유출입:** `spillover_index`를 산출하려면 고객 거주지 → 방문지 흐름 데이터셋이 필요하다.
- **경계 효과:** 상권 경계 근처 점포의 이웃 상권 경쟁을 반영해야 한다. H3 셀 단위로 국면 판정을 통일하거나 경계를 보정하는 방안을 검토한다.
- **`affinity_score` 산출 방법:** 같은 고객이 같은 날 두 업종을 함께 결제한 비율로 추정하는 방안.
- **연산량 대응:** 쌍 관계 계산에 공간 인덱스(BallTree, H3 k-ring)를 쓰도록 명시한다.
- **앵커 인과 검증:** 앵커 개업 전후로 주변 점포 매출이 어떻게 변했는지 분석한다(event study).
- **신규 점포 평가:** 업종별 개업 후 매출 곡선(코호트 램프업 커브)을 만들어 `RAMP_UP` 점포도 평가할 수 있게 한다.

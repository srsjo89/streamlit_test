-- 설계서 v1.2 §3 중간 집계 테이블 정의.
-- 산출 로직의 기준 구현은 src/compute_metrics.py, src/customer_overlap.py 이며,
-- 여기서는 출력 테이블의 계약(컬럼·단위)을 정의한다.
-- 단위: *_growth*, *_pct, *_rate_12m 은 %, *_excess 는 %p, net_store_growth_12m 은 비율,
--       *_ratio_*, *_rate(고객 비중), jaccard 는 0~1, *_lift 는 배수(1 = 무작위 기대).
-- R3M 고객 수는 3개월 합이 아니라 3개월 평균이다(같은 고객이 매달 세어지는 중복을 피함).

-- §3.1 가맹점 쌍 관계 (무방향, merchant_id_i < merchant_id_j)
CREATE TABLE agg_merchant_pair_relations (
    pair_key                  VARCHAR,   -- {merchant_id_i}|{merchant_id_j}
    merchant_id_i             VARCHAR,
    merchant_id_j             VARCHAR,
    category_id_i             VARCHAR,   -- (v1.2)
    category_id_j             VARCHAR,   -- (v1.2)
    category_pair_relation    VARCHAR,   -- (v1.2) EXACT / SUBSTITUTE_GROUP / COMPLEMENTARY / OTHER
    distance_m                DOUBLE,
    valid_from                DATE,      -- max(opened_date_i, opened_date_j)
    valid_to                  DATE,      -- min(closed_date_i, closed_date_j), NULL = 현재
    is_exact_category         BOOLEAN,
    is_same_substitute_group  BOOLEAN,
    is_complementary          BOOLEAN,
    affinity_score            DOUBLE,
    is_same_brand             BOOLEAN,
    is_franchise_pair         BOOLEAN,
    protection_radius_m       DOUBLE,
    within_protection_radius  BOOLEAN,
    is_competitor             BOOLEAN,   -- is_exact_category OR is_same_substitute_group
    is_cannibal_candidate     BOOLEAN,   -- is_same_brand AND is_franchise_pair AND within_protection_radius
    substitution_coef         DOUBLE,
    decay                     DOUBLE,    -- exp(-distance_m / DECAY_SCALE_M)
    PRIMARY KEY (merchant_id_i, merchant_id_j)
);

-- §3.2 (v1.2) 점포 쌍 공유 고객 (R3M). 관측 링크 SHARES_CUSTOMERS_WITH 의 원천
CREATE TABLE agg_merchant_pair_overlap (
    pair_key                 VARCHAR,
    merchant_id_i            VARCHAR,
    merchant_id_j            VARCHAR,
    period_key               VARCHAR,
    shared_customers_r3m     DOUBLE,    -- 비식별 처리 달 제외 평균
    shared_same_day_r3m      DOUBLE,
    overlap_ratio_i          DOUBLE,    -- shared / u_i  (i 고객 중 j 도 이용한 비중)
    overlap_ratio_j          DOUBLE,
    jaccard                  DOUBLE,
    overlap_lift             DOUBLE,    -- shared / (u_i·u_j / U_area)
    same_day_ratio           DOUBLE,    -- same_day / shared
    same_day_lift            DOUBLE,    -- same_day / (expected_shared × p_day), p_day = 상권·월 풀링 동일일 비율
    nonsame_day_lift         DOUBLE,    -- 다른 날 공유 / 기대치. 대체(교차 이용) 신호
    overlap_change_yoy       DOUBLE,    -- overlap_lift 의 전년 대비 변화(배수 차)
    overlap_months_observed  INTEGER,   -- R3M 중 관측(비식별 아님) 달 수
    overlap_factor           DOUBLE,    -- clip(overlap_lift / 2.0, 0.5, 2.0), 미관측 1.0
    coshop_factor            DOUBLE,    -- clip(same_day_lift / 2.0, 0.5, 2.0), 미관측 1.0
    distance_m               DOUBLE,
    area_id_i                VARCHAR,
    parent_region_id         VARCHAR,
    category_id_i            VARCHAR,
    category_id_j            VARCHAR,
    category_pair_relation   VARCHAR,
    has_structural_link      BOOLEAN,   -- 해당 시점 COMPETES_WITH/SYNERGIZES_WITH 존재 여부
    PRIMARY KEY (pair_key, period_key)
);

-- §3.2 (v1.2) 업종 조합 관측 친화도 (권역·R3M 풀링, 서로 다른 업종만)
CREATE TABLE agg_category_affinity_observed (
    parent_region_id         VARCHAR,
    category_a               VARCHAR,   -- category_a < category_b
    category_b               VARCHAR,
    period_key               VARCHAR,
    n_pairs                  INTEGER,
    coshop_lift_cat          DOUBLE,
    alternation_lift_cat     DOUBLE,
    affinity_score_observed  DOUBLE,    -- 1 - exp(-max(coshop_lift_cat - 1, 0))
    suggested_relation       VARCHAR,   -- COMPLEMENTARY / SUBSTITUTE / NONE
    master_relation          VARCHAR,   -- raw_category_affinity 의 관계 (없으면 NULL)
    PRIMARY KEY (parent_region_id, category_a, category_b, period_key)
);

-- §3.4 권역 기준선 (leave-one-out, 폴백 시 baseline_scope = NATIONAL_AREA_TYPE)
CREATE TABLE agg_baseline_region_category (
    area_id                          VARCHAR,
    category_id                      VARCHAR,
    period_key                       VARCHAR,
    baseline_scope                   VARCHAR,   -- REGION / NATIONAL_AREA_TYPE / NULL
    base_same_store_growth           DOUBLE,
    base_demand_growth               DOUBLE,
    base_closure_rate_12m            DOUBLE,
    base_avg_ticket_growth           DOUBLE,    -- 동일점포 기준
    base_floating_pop_growth         DOUBLE,
    base_same_store_customer_growth  DOUBLE,    -- (v1.2)
    base_customer_base_growth        DOUBLE,    -- (v1.2)
    base_multi_homing_change         DOUBLE,    -- (v1.2) %p
    PRIMARY KEY (area_id, category_id, period_key)
);

-- §3.3, §3.5 가맹점 기간 노출도·성과 → MerchantPeriodSnapshot
CREATE TABLE agg_merchant_exposure (
    merchant_id                  VARCHAR,
    period_key                   VARCHAR,
    category_id                  VARCHAR,
    category_mid                 VARCHAR,   -- (v1.2)
    substitute_group_id          VARCHAR,   -- (v1.2)
    tenure_months                INTEGER,
    lifecycle_stage              VARCHAR,   -- RAMP_UP / MATURE
    is_same_store                BOOLEAN,
    effective_price_tier         VARCHAR,
    price_tier_source            VARCHAR,   -- BRAND / DERIVED / DEFAULT
    competitor_count_100m        INTEGER,
    competitor_count_300m        INTEGER,
    new_competitors_90d          INTEGER,
    closed_competitors_90d       INTEGER,
    structural_pressure_idx      DOUBLE,    -- (v1.2) 구조 링크 가중치만으로 계산
    structural_synergy_idx       DOUBLE,    -- (v1.2)
    competition_pressure_idx     DOUBLE,    -- (v1.2) 구조 가중치 × overlap_factor
    complement_synergy_idx       DOUBLE,    -- (v1.2) 구조 가중치 × coshop_factor
    pressure_observed_share      DOUBLE,    -- (v1.2) 관측 보정이 적용된 경쟁 링크 비중
    synergy_degree               INTEGER,
    coshop_degree                INTEGER,   -- (v1.2) same_day_lift ≥ 1.5 인 시너지 이웃 수
    sales_r3m                    DOUBLE,
    relative_sales_ratio         DOUBLE,    -- MATURE 동료 중앙값 대비, RAMP_UP 은 NULL
    sales_growth_yoy             DOUBLE,    -- 동일점포만
    sales_excess_yoy             DOUBLE,
    avg_ticket_yoy_pct           DOUBLE,
    unique_customer_est          INTEGER,   -- (v1.2)
    customers_r3m                DOUBLE,    -- (v1.2) 3개월 평균
    customer_growth_yoy          DOUBLE,    -- (v1.2) 동일점포만
    customer_excess_yoy          DOUBLE,    -- (v1.2) 상권 동일점포 고객 성장 대비 %p
    relative_customer_ratio      DOUBLE,    -- (v1.2)
    spend_per_customer           DOUBLE,    -- (v1.2)
    visits_per_customer          DOUBLE,    -- (v1.2)
    new_customer_share           DOUBLE,    -- (v1.2)
    repeat_customer_rate         DOUBLE,    -- (v1.2) R3M 평균
    cross_shop_rate_competitor   DOUBLE,    -- (v1.2) R3M 평균
    cross_shop_change_yoy        DOUBLE,    -- (v1.2) %p
    cross_shop_rate_complement   DOUBLE,    -- (v1.2)
    cross_shop_source            VARCHAR,   -- (v1.2) RAW / PAIR_MAX_APPROX
    PRIMARY KEY (merchant_id, period_key)
);

-- §3.6, §3.7 상권×업종 국면 판정 → AreaCategorySnapshot (소분류 + 중분류 롤업)
CREATE TABLE agg_area_category_regime (
    snapshot_id                     VARCHAR PRIMARY KEY,  -- {area_id}__{category_id}__{period_key}; 롤업은 category_id = 'MID:<중분류>'
    area_id                         VARCHAR,
    category_level                  VARCHAR,   -- (v1.2) minor / mid
    category_id                     VARCHAR,
    category_mid                    VARCHAR,   -- (v1.2)
    category_major                  VARCHAR,   -- (v1.2)
    period_key                      VARCHAR,
    active_store_count              INTEGER,
    same_store_count                INTEGER,
    store_density_per_sqkm          DOUBLE,
    density_pctl                    DOUBLE,
    opens_12m                       INTEGER,
    closes_12m                      INTEGER,
    net_store_growth_12m            DOUBLE,
    closure_rate_12m                DOUBLE,
    same_store_sales_growth_yoy     DOUBLE,
    same_store_median_growth_yoy    DOUBLE,
    all_store_sales_growth_yoy      DOUBLE,
    dilution_gap                    DOUBLE,
    area_cat_sales_growth_pct       DOUBLE,
    avg_ticket_growth_yoy           DOUBLE,    -- 동일점포 기준
    floating_pop_index              DOUBLE,
    floating_pop_growth_yoy         DOUBLE,
    unique_customers_dedup          DOUBLE,    -- (v1.2) 롤업은 NULL
    unique_customers_r3m            DOUBLE,    -- (v1.2)
    customer_base_growth_yoy        DOUBLE,    -- (v1.2)
    customers_per_store_growth_yoy  DOUBLE,    -- (v1.2)
    same_store_customer_growth_yoy  DOUBLE,    -- (v1.2)
    multi_homing_rate               DOUBLE,    -- (v1.2) multi_store_customers / unique_customers_dedup × 100
    multi_homing_index              DOUBLE,    -- (v1.2) Σ점포 고객 / 중복 제거 고객
    multi_homing_change             DOUBLE,    -- (v1.2) %p
    external_inflow_share           DOUBLE,    -- (v1.2)
    customer_data_available         BOOLEAN,   -- (v1.2) FALSE 면 고객 조건 없이 판정 (신뢰도 × 0.85)
    baseline_scope                  VARCHAR,
    base_same_store_growth          DOUBLE,
    base_demand_growth              DOUBLE,
    base_closure_rate_12m           DOUBLE,
    base_avg_ticket_growth          DOUBLE,
    base_floating_pop_growth        DOUBLE,
    base_same_store_customer_growth DOUBLE,
    base_customer_base_growth       DOUBLE,
    base_multi_homing_change        DOUBLE,
    ss_excess                       DOUBLE,
    demand_excess                   DOUBLE,
    closure_excess                  DOUBLE,
    ticket_excess                   DOUBLE,
    customer_base_excess            DOUBLE,    -- (v1.2)
    multi_homing_excess             DOUBLE,    -- (v1.2)
    market_regime                   VARCHAR,
    regime_confidence               DOUBLE,    -- 롤업은 × 0.8
    nearest_regime                  VARCHAR,
    regime_streak                   INTEGER,
    insufficient_reasons            VARCHAR,   -- (v1.2) 쉼표 구분
    regime_rule_trace               VARCHAR    -- JSON
);

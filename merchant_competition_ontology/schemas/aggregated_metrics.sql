-- 설계서 v1.1 §3 중간 집계 테이블 정의.
-- 산출 로직의 기준 구현은 src/compute_metrics.py 이며, 여기서는 출력 테이블의 계약(컬럼·단위)을 정의한다.
-- 단위: *_growth*, *_pct, *_rate_12m 은 %, *_excess 는 %p, net_store_growth_12m 은 비율.

-- §3.1 가맹점 쌍 관계 (무방향, merchant_id_i < merchant_id_j)
CREATE TABLE agg_merchant_pair_relations (
    merchant_id_i             VARCHAR,
    merchant_id_j             VARCHAR,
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

-- §3.4 권역 기준선 (leave-one-out, 폴백 시 baseline_scope = NATIONAL_AREA_TYPE)
CREATE TABLE agg_baseline_region_category (
    area_id                   VARCHAR,
    category_id               VARCHAR,
    period_key                VARCHAR,
    baseline_scope            VARCHAR,   -- REGION / NATIONAL_AREA_TYPE / NULL
    base_same_store_growth    DOUBLE,
    base_demand_growth        DOUBLE,
    base_closure_rate_12m     DOUBLE,
    base_avg_ticket_growth    DOUBLE,    -- 동일점포 기준
    base_floating_pop_growth  DOUBLE,
    PRIMARY KEY (area_id, category_id, period_key)
);

-- §3.3, §3.5 가맹점 기간 노출도·성과 → MerchantPeriodSnapshot
CREATE TABLE agg_merchant_exposure (
    merchant_id               VARCHAR,
    period_key                VARCHAR,
    tenure_months             INTEGER,
    lifecycle_stage           VARCHAR,   -- RAMP_UP / MATURE
    is_same_store             BOOLEAN,
    effective_price_tier      VARCHAR,
    price_tier_source         VARCHAR,   -- BRAND / DERIVED / DEFAULT
    competitor_count_100m     INTEGER,
    competitor_count_300m     INTEGER,
    new_competitors_90d       INTEGER,
    closed_competitors_90d    INTEGER,
    competition_pressure_idx  DOUBLE,
    complement_synergy_idx    DOUBLE,
    synergy_degree            INTEGER,
    sales_r3m                 DOUBLE,
    relative_sales_ratio      DOUBLE,    -- MATURE 동료 중앙값 대비, RAMP_UP 은 NULL
    sales_growth_yoy          DOUBLE,    -- 동일점포만
    sales_excess_yoy          DOUBLE,
    avg_ticket_yoy_pct        DOUBLE,
    PRIMARY KEY (merchant_id, period_key)
);

-- §3.6 상권×업종 국면 판정 → AreaCategorySnapshot
CREATE TABLE agg_area_category_regime (
    snapshot_id                   VARCHAR PRIMARY KEY,  -- {area_id}__{category_id}__{period_key}
    area_id                       VARCHAR,
    category_id                   VARCHAR,
    period_key                    VARCHAR,
    active_store_count            INTEGER,
    same_store_count              INTEGER,
    store_density_per_sqkm        DOUBLE,
    density_pctl                  DOUBLE,
    opens_12m                     INTEGER,
    closes_12m                    INTEGER,
    net_store_growth_12m          DOUBLE,
    closure_rate_12m              DOUBLE,
    same_store_sales_growth_yoy   DOUBLE,
    same_store_median_growth_yoy  DOUBLE,
    all_store_sales_growth_yoy    DOUBLE,
    dilution_gap                  DOUBLE,
    area_cat_sales_growth_pct     DOUBLE,
    avg_ticket_growth_yoy         DOUBLE,    -- 동일점포 기준
    floating_pop_growth_yoy       DOUBLE,
    ss_excess                     DOUBLE,
    demand_excess                 DOUBLE,
    closure_excess                DOUBLE,
    ticket_excess                 DOUBLE,
    market_regime                 VARCHAR,
    regime_confidence             DOUBLE,
    nearest_regime                VARCHAR,
    regime_streak                 INTEGER,
    regime_rule_trace             VARCHAR    -- JSON
);

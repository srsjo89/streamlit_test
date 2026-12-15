-- 설계서 v1.2 §2 원시 데이터셋 DDL (ANSI SQL 기준, 엔진에 맞게 타입 조정)

CREATE TABLE raw_trade_areas (
    area_id            VARCHAR PRIMARY KEY,
    area_name          VARCHAR,
    area_type          VARCHAR,          -- commercial_core / residential / office / transit / mixed
    parent_region_id   VARCHAR NOT NULL, -- 기준선 산출 단위
    area_sqkm          DOUBLE,
    lat                DOUBLE,
    lon                DOUBLE
);

CREATE TABLE raw_categories (
    category_id          VARCHAR PRIMARY KEY,
    category_major       VARCHAR,
    category_mid         VARCHAR,
    category_minor       VARCHAR,
    substitute_group_id  VARCHAR,
    avg_lifespan_months  DOUBLE
);

CREATE TABLE raw_category_affinity (
    source_category_id  VARCHAR REFERENCES raw_categories(category_id),
    target_category_id  VARCHAR REFERENCES raw_categories(category_id),
    relation_type       VARCHAR,          -- SUBSTITUTE / COMPLEMENTARY
    affinity_score      DOUBLE,           -- 0.0 ~ 1.0
    score_source        VARCHAR,          -- (v1.2) EXPERT / OBSERVED / HYBRID
    PRIMARY KEY (source_category_id, target_category_id)
);

CREATE TABLE raw_brands (
    brand_id             VARCHAR PRIMARY KEY,  -- 비프랜차이즈는 INDEPENDENT
    brand_name           VARCHAR,
    category_id          VARCHAR REFERENCES raw_categories(category_id),
    price_tier           VARCHAR,              -- budget / mid / premium (프랜차이즈만)
    is_franchise         BOOLEAN,
    protection_radius_m  DOUBLE                -- (v1.1) 가맹계약상 영업지역 반경. NULL → 기본값
);

-- (v1.2 신규) 원천 업종 코드 → 분석 업종 매핑. category_id NULL = 모호 코드(수동 지정 필요)
CREATE TABLE raw_category_code_map (
    source_system         VARCHAR,
    source_category_code  VARCHAR,
    source_category_name  VARCHAR,
    category_id           VARCHAR REFERENCES raw_categories(category_id),
    mapping_confidence    VARCHAR,            -- exact / approx / ambiguous
    PRIMARY KEY (source_system, source_category_code)
);

CREATE TABLE raw_merchants (
    merchant_id           VARCHAR PRIMARY KEY,
    merchant_name         VARCHAR,
    area_id               VARCHAR REFERENCES raw_trade_areas(area_id),
    source_system         VARCHAR,            -- (v1.2)
    source_category_code  VARCHAR,            -- (v1.2) 원천 업종 코드
    source_category_name  VARCHAR,            -- (v1.2)
    category_id           VARCHAR REFERENCES raw_categories(category_id),  -- 수동 지정 시에만 채움
    category_assignment   VARCHAR,            -- (v1.2) MANUAL 이면 category_id 우선. 그 외는 파이프라인이 MAPPED/UNMAPPED 부여
    brand_id       VARCHAR REFERENCES raw_brands(brand_id),
    lat            DOUBLE,
    lon            DOUBLE,
    opened_date    DATE NOT NULL,
    closed_date    DATE,                       -- 영업 중이면 NULL
    status         VARCHAR                     -- active / suspended / closed
);

-- (선택) 이전·업종 변경·브랜드 전환 이력. 링크 유효기간(§4.3)의 원천
CREATE TABLE raw_merchant_history (
    merchant_id  VARCHAR REFERENCES raw_merchants(merchant_id),
    attr         VARCHAR,                      -- area_id / category_id / brand_id / lat_lon
    value        VARCHAR,
    valid_from   DATE,
    valid_to     DATE
);

CREATE TABLE raw_merchant_period_metrics (
    period_key            VARCHAR,             -- (v1.1) YYYY-MM 고정
    merchant_id           VARCHAR REFERENCES raw_merchants(merchant_id),
    sales_amount          DOUBLE,
    tx_count              INTEGER,
    unique_customer_est   INTEGER,
    repeat_customer_rate  DOUBLE,
    active_days           INTEGER,             -- (v1.1) 휴업·부분월 판별
    new_customer_est            INTEGER,       -- (v1.2) 최근 12개월 미이용 고객
    cross_shop_rate_competitor  DOUBLE,        -- (v1.2) 같은 달 반경 내 경쟁점도 이용한 고객 비중
    cross_shop_rate_complement  DOUBLE,        -- (v1.2) 같은 달 반경 내 보완 업종도 이용한 고객 비중
    PRIMARY KEY (period_key, merchant_id)
);

-- (v1.1 신규) 상권 월별 환경 지표
CREATE TABLE raw_area_period_metrics (
    area_id                 VARCHAR REFERENCES raw_trade_areas(area_id),
    period_key              VARCHAR,
    floating_pop_index      DOUBLE,
    card_payment_share_est  DOUBLE,            -- (선택) 매출 성장률 보정용
    area_unique_customers   INTEGER,           -- (v1.2) 상권 전 업종 중복 제거 고객 수 (기대 공유 고객 분모)
    PRIMARY KEY (area_id, period_key)
);

-- (v1.2 신규) 상권·업종 월별 중복 제거 고객
CREATE TABLE raw_area_category_customers (
    area_id                 VARCHAR REFERENCES raw_trade_areas(area_id),
    category_id             VARCHAR REFERENCES raw_categories(category_id),
    period_key              VARCHAR,
    unique_customers_dedup  INTEGER,           -- 상권 내 해당 업종 이용 고객 (점포 간 중복 제거)
    multi_store_customers   INTEGER,           -- 같은 업종 2개 이상 점포 이용 고객
    new_customers_dedup     INTEGER,
    PRIMARY KEY (area_id, category_id, period_key)
);

-- (v1.2 신규) 점포 쌍 월별 공유 고객. merchant_id_a < merchant_id_b, 반경 R_MAX 이내 쌍만.
-- 5명 미만은 비식별 처리로 is_suppressed = TRUE, 값 NULL
CREATE TABLE raw_merchant_pair_customer_overlap (
    period_key                 VARCHAR,
    merchant_id_a              VARCHAR REFERENCES raw_merchants(merchant_id),
    merchant_id_b              VARCHAR REFERENCES raw_merchants(merchant_id),
    shared_customers           INTEGER,        -- 같은 달 두 점포 모두 이용
    shared_customers_same_day  INTEGER,        -- 같은 날 두 점포 모두 이용 (동반 구매)
    is_suppressed              BOOLEAN,
    PRIMARY KEY (period_key, merchant_id_a, merchant_id_b)
);

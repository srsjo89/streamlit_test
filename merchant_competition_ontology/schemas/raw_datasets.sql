-- 설계서 v1.1 §2 원시 데이터셋 DDL (ANSI SQL 기준, 엔진에 맞게 타입 조정)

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

CREATE TABLE raw_merchants (
    merchant_id    VARCHAR PRIMARY KEY,
    merchant_name  VARCHAR,
    area_id        VARCHAR REFERENCES raw_trade_areas(area_id),
    category_id    VARCHAR REFERENCES raw_categories(category_id),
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
    PRIMARY KEY (period_key, merchant_id)
);

-- (v1.1 신규) 상권 월별 환경 지표
CREATE TABLE raw_area_period_metrics (
    area_id                 VARCHAR REFERENCES raw_trade_areas(area_id),
    period_key              VARCHAR,
    floating_pop_index      DOUBLE,
    card_payment_share_est  DOUBLE,            -- (선택) 매출 성장률 보정용
    PRIMARY KEY (area_id, period_key)
);

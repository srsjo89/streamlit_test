"""SQLite 스키마와 헬퍼.

원칙: API가 준 brand/maker 값은 '원본(raw)'으로만 저장하고 신뢰하지 않는다.
사람이 손본 값은 entity_overrides 에 따로 두고, 분석 시에만 덮어쓴다.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import config

SCHEMA = """
PRAGMA journal_mode = WAL;

-- 검색어 큐: (검색어, 정렬) 단위로 진행 상태와 신규 발견율을 기록
CREATE TABLE IF NOT EXISTS queries (
    query        TEXT NOT NULL,
    sort         TEXT NOT NULL,
    source       TEXT NOT NULL,          -- seed | category | brand | brand_x_category
    parent       TEXT,                   -- 이 검색어를 만들어낸 값
    priority     REAL NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'pending', -- pending|active|saturated|exhausted|error
    next_start   INTEGER NOT NULL DEFAULT 1,
    total_hint   INTEGER,                -- API가 알려준 전체 결과 수
    calls        INTEGER NOT NULL DEFAULT 0,
    items        INTEGER NOT NULL DEFAULT 0,
    in_scope     INTEGER NOT NULL DEFAULT 0,
    new_brands   INTEGER NOT NULL DEFAULT 0,
    new_makers   INTEGER NOT NULL DEFAULT 0,
    new_products INTEGER NOT NULL DEFAULT 0,
    zero_streak  INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_run_at  TEXT,
    error        TEXT,
    PRIMARY KEY (query, sort)
);

-- 관측 원본: 어떤 검색어/정렬/순위에서 어떤 상품을 봤는지 (유사도 분석 재료)
CREATE TABLE IF NOT EXISTS observations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   TEXT NOT NULL,
    query        TEXT NOT NULL,
    sort         TEXT NOT NULL,
    rank         INTEGER NOT NULL,
    lprice       INTEGER,
    hprice       INTEGER,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_obs_product ON observations(product_id);
CREATE INDEX IF NOT EXISTS ix_obs_query ON observations(query, sort);

-- 상품 최신 상태
CREATE TABLE IF NOT EXISTS products (
    product_id   TEXT PRIMARY KEY,
    product_type INTEGER,
    title        TEXT,
    link         TEXT,
    image        TEXT,
    mall_name    TEXT,
    brand_raw    TEXT,
    maker_raw    TEXT,
    category1    TEXT, category2 TEXT, category3 TEXT, category4 TEXT,
    lprice       INTEGER,
    hprice       INTEGER,
    min_lprice   INTEGER,
    max_lprice   INTEGER,
    first_seen   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_seen    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    seen_count   INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_prod_brand ON products(brand_raw);
CREATE INDEX IF NOT EXISTS ix_prod_cat ON products(category1, category3, category4);

-- 브랜드/제조사 원본 문자열 사전 (kind = brand | maker)
CREATE TABLE IF NOT EXISTS entities (
    kind         TEXT NOT NULL,
    raw_value    TEXT NOT NULL,
    first_seen   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_seen    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    seen_count   INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (kind, raw_value)
);

-- 사람이 보정한 값. canonical 이 비어 있으면 '무효(브랜드 아님)'로 취급
CREATE TABLE IF NOT EXISTS entity_overrides (
    kind         TEXT NOT NULL,
    raw_value    TEXT NOT NULL,
    canonical    TEXT,
    is_valid     INTEGER NOT NULL DEFAULT 1,
    note         TEXT,
    updated_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (kind, raw_value)
);

-- 수집 실행 로그 (호출 수 대비 고유 브랜드 누적 = 포화 곡선)
CREATE TABLE IF NOT EXISTS run_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    query         TEXT, sort TEXT, start INTEGER,
    items         INTEGER, new_brands INTEGER, new_makers INTEGER, new_products INTEGER,
    total_brands  INTEGER, total_makers INTEGER, total_products INTEGER
);

-- 보정값을 반영한 상품 뷰 (분석은 이 뷰를 사용)
CREATE VIEW IF NOT EXISTS v_products AS
SELECT p.*,
       CASE WHEN ob.is_valid = 0 THEN NULL
            ELSE COALESCE(NULLIF(ob.canonical, ''), NULLIF(p.brand_raw, '')) END AS brand,
       CASE WHEN om.is_valid = 0 THEN NULL
            ELSE COALESCE(NULLIF(om.canonical, ''), NULLIF(p.maker_raw, '')) END AS maker
FROM products p
LEFT JOIN entity_overrides ob ON ob.kind = 'brand' AND ob.raw_value = p.brand_raw
LEFT JOIN entity_overrides om ON om.kind = 'maker' AND om.raw_value = p.maker_raw;
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn

"""schemas/ontology_model.json 을 빌더의 실제 출력 컬럼에서 다시 만든다.

실행: python -m scripts.export_ontology_model --out output
(먼저 python -m src.build_ontology 로 output/ 을 만들어 둘 것)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from src.build_ontology import ACS_COLUMNS, MPS_COLUMNS

LINK_ENDPOINTS = {
    "LOCATED_IN": ("Merchant", "TradeArea", True, True),
    "BELONGS_TO_CATEGORY": ("Merchant", "Category", True, True),
    "OPERATES_UNDER": ("Merchant", "Brand", True, True),
    "BRAND_CATEGORY": ("Brand", "Category", True, False),
    "COMPETES_WITH": ("Merchant", "Merchant", False, True),
    "SYNERGIZES_WITH": ("Merchant", "Merchant", False, True),
    "SHARES_CUSTOMERS_WITH": ("Merchant", "Merchant", False, "period"),
    "COMPLEMENTARY_TO": ("Category", "Category", False, False),
    "HAS_PERIOD_SNAPSHOT": ("Merchant", "MerchantPeriodSnapshot", True, False),
    "IN_MARKET_STATE": ("MerchantPeriodSnapshot", "AreaCategorySnapshot", True, False),
    "HAS_MARKET_STATE": ("TradeArea", "AreaCategorySnapshot", True, False),
    "OBSERVES_CATEGORY": ("AreaCategorySnapshot", "Category", True, False),
    "ADJACENT_AREA": ("TradeArea", "TradeArea", False, False),
}
SKIP = {"link_id", "link_type", "source_id", "target_id", "valid_from", "valid_to",
        "opened_date_i", "opened_date_j", "closed_date_i", "closed_date_j"}

ACTIONS = {
    "Flag_OverCompetition_Zone": {
        "section": "5.1",
        "reads": ["AreaCategorySnapshot", "IN_MARKET_STATE", "MerchantPeriodSnapshot"],
        "writes": ["AreaCategorySnapshot.alert_tags", "MerchantPeriodSnapshot.risk_level",
                   "MerchantPeriodSnapshot.risk_reasons", "alerts"],
        "note": "롤업(mid) 경보는 소분류 판정이 INSUFFICIENT_DATA 인 점포에만 적용",
    },
    "Detect_SameBrand_Cannibalization": {
        "section": "5.2",
        "reads": ["COMPETES_WITH", "SHARES_CUSTOMERS_WITH", "MerchantPeriodSnapshot", "AreaCategorySnapshot"],
        "writes": ["alerts"],
        "evidence_levels": ["STRONG", "MODERATE", "WEAK", "SALES_ONLY"],
    },
    "Identify_Agglomeration_Anchor": {
        "section": "5.3",
        "reads": ["AreaCategorySnapshot", "SYNERGIZES_WITH", "SHARES_CUSTOMERS_WITH", "MerchantPeriodSnapshot",
                  "COMPLEMENTARY_TO", "category_affinity_observed"],
        "writes": ["alerts"],
    },
    "Discover_Category_Relation": {
        "section": "5.4",
        "reads": ["category_affinity_observed", "SHARES_CUSTOMERS_WITH", "COMPLEMENTARY_TO"],
        "writes": ["alerts"],
        "note": "마스터 자동 갱신 없음. 검토 후보로만 보고",
    },
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output")
    ap.add_argument("--model", default="schemas/ontology_model.json")
    args = ap.parse_args()
    out = Path(args.out)
    cols = lambda p: list(pd.read_csv(p, nrows=0).columns)

    obj = {}
    for name, pk in [("TradeArea", "area_id"), ("Category", "category_id"), ("Brand", "brand_id"),
                     ("Merchant", "merchant_id")]:
        props = [c for c in cols(out / "objects" / f"{name}.csv") if c != pk]
        obj[name] = {"primary_key": pk, "properties": props}
    obj["Merchant"]["derived_latest_view"] = ["latest_snapshot_id", "latest_risk_level"]
    obj["Merchant"]["properties"] = [c for c in obj["Merchant"]["properties"] if not c.startswith("latest_")]
    obj["MerchantPeriodSnapshot"] = {
        "primary_key": "snapshot_id", "key_format": "{merchant_id}__{period_key}",
        "properties": [c for c in MPS_COLUMNS if c != "snapshot_id"],
        "enums": {"lifecycle_stage": ["RAMP_UP", "MATURE"],
                  "risk_level": ["not_evaluated", "normal", "watch", "high_risk"],
                  "cross_shop_source": ["RAW", "PAIR_MAX_APPROX"]},
    }
    obj["AreaCategorySnapshot"] = {
        "primary_key": "snapshot_id", "key_format": "{area_id}__{category_id}__{period_key}",
        "rollup_category_id_format": "MID:{category_mid}",
        "properties": [c for c in ACS_COLUMNS if c != "snapshot_id"],
        "enums": {"category_level": ["minor", "mid"],
                  "market_regime": ["INSUFFICIENT_DATA", "OVER_COMPETITION", "EMERGING_UNDER_SUPPLIED",
                                    "AGGLOMERATION_SYNERGY", "SATURATED_STAGNANT", "TRANSITIONAL"]},
    }

    links = {}
    for name, (src, tgt, directed, temporal) in LINK_ENDPOINTS.items():
        props = [c for c in cols(out / "links" / f"{name}.csv") if c not in SKIP]
        d = {"source": src, "target": tgt, "directed": directed, "properties": props}
        if temporal == "period":
            d["temporal"] = False
            d["period_scoped"] = True
        else:
            d["temporal"] = temporal
        links[name] = d

    model = {
        "version": "1.2",
        "temporal_link_convention": {
            "fields": ["link_id", "valid_from", "valid_to"],
            "as_of_predicate": "valid_from <= d AND (valid_to IS NULL OR valid_to > d)",
            "versioning": "SCD Type 2: 판정·가중치에 영향을 주는 속성이 바뀌면 기존 링크를 닫고 새 버전을 연다",
            "period_scoped": "관측 링크(SHARES_CUSTOMERS_WITH)는 유효기간 대신 period_key 로 조회한다",
        },
        "object_types": obj,
        "link_types": links,
        "actions": ACTIONS,
    }
    Path(args.model).write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n")
    print(f"wrote {args.model}")


if __name__ == "__main__":
    main()

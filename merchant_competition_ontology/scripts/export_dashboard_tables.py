"""상황판 데이터 뷰어가 읽는 표 파일(dashboard/tables/)을 만든다.

흐름도 노드(원천 → 중간 집계 → 객체·링크)마다 표 하나를 내보낸다. 상황판은 노드를 눌러 표를 열 때만
해당 파일을 불러온다 (첫 화면 용량에 영향 없음).

- static : 기간 구분 없는 표 (예: raw_merchants)
- monthly: 기준월로 거르는 표. 행이 많으면 월별 파일로 나눈다 (tables/<id>/<t>.json)
- scd    : 유효기간(valid_from, valid_to)이 있는 표. 기준월 말에 유효한 행만 보여 준다
쌍(pair) 단위 월별 표는 용량 때문에 월마다 공유 고객 수 상위 PAIR_CAP 행만 싣고, 전체 행 수를 함께 적는다.

실행: python -m scripts.export_dashboard_data 가 함께 호출한다.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

PAIR_CAP = 1500


def _cell(x, nd: int):
    if x is None or x is pd.NA or x is pd.NaT:
        return None
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        if math.isnan(x):
            return None
        return int(x) if float(x).is_integer() and abs(x) < 1e15 else round(float(x), nd)
    if isinstance(x, pd.Timestamp):
        return x.strftime("%Y-%m-%d")
    if isinstance(x, (list, tuple, np.ndarray)):
        return ", ".join(map(str, x)) if len(x) else None
    return str(x)


def _kind(s: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(s):
        return "bool"
    if pd.api.types.is_numeric_dtype(s):
        return "num"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "date"
    return "str"


def _rows(df: pd.DataFrame, cols: list[str], nd: int = 4) -> list[list]:
    vals = [df[c].tolist() for c in cols]
    return [[_cell(v[i], nd) for v in vals] for i in range(len(df))]


def export_tables(raw: dict, onto, out_dir: Path) -> dict:
    m, O, L = onto.metrics, onto.objects, onto.links
    months = m.months[["period_key", "t", "month_end"]]
    tmap = dict(zip(months["period_key"], months["t"]))
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    manifest = {}

    def with_t(df):
        if "t" in df.columns:
            return df
        return df.assign(t=df["period_key"].map(tmap))

    def put(tid, df, cols, *, kind="static", shard=False, cap_sort=None, layer, title, source, note=None,
            show=None):
        df = df.copy()
        for c in cols:
            if pd.api.types.is_datetime64_any_dtype(df[c]):
                df[c] = df[c].dt.strftime("%Y-%m-%d")
        entry = {"title": title, "layer": layer, "source": source, "kind": kind,
                 "cols": [[c, _kind(df[c])] for c in cols], "rows": int(len(df))}
        if note:
            entry["note"] = note
        if show:
            entry["show"] = show
        if shard:
            d = out_dir / tid
            d.mkdir()
            per = {}
            for t, g in df.groupby("t"):
                total = len(g)
                if cap_sort and total > PAIR_CAP:
                    g = g.sort_values(cap_sort, ascending=False).head(PAIR_CAP)
                (d / f"{int(t)}.json").write_text(json.dumps(
                    {"total": total, "rows": _rows(g, cols)}, ensure_ascii=False, separators=(",", ":")))
                per[int(t)] = total
            entry["shard"] = True
            entry["per_month"] = per
            if cap_sort:
                entry["cap"] = PAIR_CAP
        else:
            (out_dir / f"{tid}.json").write_text(json.dumps(
                {"total": len(df), "rows": _rows(df, cols)}, ensure_ascii=False, separators=(",", ":")))
        manifest[tid] = entry

    # ---- 원천 ---------------------------------------------------------------
    rm = raw["raw_merchants"]
    put("r_merch", rm, list(rm.columns), layer="원천", title="가맹점 마스터", source="raw_merchants")
    cm = raw["raw_category_code_map"]
    put("r_code", cm, list(cm.columns), layer="원천", title="업종코드 매핑표", source="raw_category_code_map")
    met = with_t(raw["raw_merchant_period_metrics"])
    put("r_metric", met, ["t", *raw["raw_merchant_period_metrics"].columns], kind="monthly", shard=True,
        layer="원천", title="월별 실적·고객", source="raw_merchant_period_metrics")
    ap = with_t(raw["raw_area_period_metrics"])
    put("r_area", ap, ["t", *raw["raw_area_period_metrics"].columns], kind="monthly",
        layer="원천", title="상권 환경", source="raw_area_period_metrics")
    acc = with_t(raw["raw_area_category_customers"])
    put("r_acc", acc, ["t", *raw["raw_area_category_customers"].columns], kind="monthly",
        layer="원천", title="상권×업종 고객", source="raw_area_category_customers")
    ov = with_t(raw["raw_merchant_pair_customer_overlap"])
    put("r_ov", ov, ["t", *raw["raw_merchant_pair_customer_overlap"].columns], kind="monthly", shard=True,
        cap_sort="shared_customers", layer="원천", title="쌍 공유 고객",
        source="raw_merchant_pair_customer_overlap",
        note="비식별(is_suppressed) 쌍은 공유 고객 수가 비어 있습니다.")

    # ---- 중간 집계 ----------------------------------------------------------
    allm = O["Merchant"].merge(cm[["source_category_code", "mapping_confidence"]], on="source_category_code",
                               how="left")
    put("m_map", allm, ["merchant_id", "merchant_name", "source_category_code", "source_category_name",
                        "mapping_confidence", "category_assignment", "category_id", "category_major",
                        "category_mid", "category_minor", "substitute_group_id"],
        layer="중간", title="업종 매핑", source="assign_categories",
        note="MANUAL 지정 우선, 그다음 코드 매핑. UNMAPPED 점포는 분석에서 빠집니다.")
    panel_cols = ["t", "period_key", "merchant_id", "area_id", "parent_region_id", "category_id", "brand_id",
                  "sales_amount", "tx_count", "unique_customer_est", "active_days", "tenure_months",
                  "lifecycle_stage", "ok_month", "sales_r3m", "sales_r3m_prev", "customers_r3m",
                  "customers_r3m_prev", "is_same_store", "sales_growth_yoy", "customer_growth_yoy", "avg_ticket",
                  "avg_ticket_yoy_pct", "effective_price_tier", "price_tier_source", "competitor_count_100m",
                  "competitor_count_300m", "structural_pressure_idx", "competition_pressure_idx",
                  "structural_synergy_idx", "complement_synergy_idx", "relative_sales_ratio",
                  "sales_excess_yoy", "customer_excess_yoy"]
    put("m_panel", m.panel, panel_cols, kind="monthly", shard=True, layer="중간", title="생애주기·동일점포",
        source="merchant_panel")
    pairs = m.pairs.copy()
    put("m_pair", pairs, ["pair_key", "merchant_id_i", "merchant_id_j", "distance_m", "valid_from", "valid_to",
                          "category_id_i", "category_id_j", "category_pair_relation", "is_competitor",
                          "is_complementary", "decay", "substitution_coef", "affinity_score", "is_same_brand",
                          "within_protection_radius", "is_cannibal_candidate"],
        kind="scd", layer="중간", title="구조 쌍 관계", source="agg_merchant_pair_relations",
        note="기준월 말에 두 점포가 함께 영업 중인 쌍만 보여 줍니다. 가격대 겹침은 경쟁 링크에서 곱합니다.")
    ovc = ["t", "period_key", "pair_key", "merchant_id_i", "merchant_id_j", "area_id_i", "category_id_i",
           "category_id_j", "category_pair_relation", "distance_m", "shared_customers_r3m", "shared_same_day_r3m",
           "overlap_ratio_i", "overlap_ratio_j", "jaccard", "overlap_lift", "same_day_lift", "nonsame_day_lift",
           "overlap_change_yoy", "overlap_months_observed", "overlap_factor", "coshop_factor",
           "has_structural_link"]
    put("m_ov", m.overlap, ovc, kind="monthly", shard=True, cap_sort="shared_customers_r3m", layer="중간",
        title="공유 고객 lift (R3M)", source="agg_merchant_pair_overlap")
    put("m_caff", m.cat_affinity, list(m.cat_affinity.columns), kind="monthly", layer="중간",
        title="업종 관측 친화도", source="agg_category_affinity_observed")
    base_cols = ["t", "period_key", "area_id", "category_id", "parent_region_id", "area_type", "baseline_scope",
                 "same_store_sales_growth_yoy", "base_same_store_growth", "ss_excess", "area_cat_sales_growth_pct",
                 "base_demand_growth", "demand_excess", "closure_rate_12m", "base_closure_rate_12m",
                 "closure_excess", "avg_ticket_growth_yoy", "base_avg_ticket_growth", "ticket_excess",
                 "customer_base_growth_yoy", "base_customer_base_growth", "customer_base_excess",
                 "multi_homing_change", "base_multi_homing_change", "multi_homing_excess"]
    put("m_base", m.area_cat, base_cols, kind="monthly", layer="중간", title="권역 기준선·초과",
        source="agg_baseline_region_category",
        note="기준선 = 같은 권역의 다른 상권 합산(자기 상권 제외). 상권이 부족하면 전국 같은 유형으로 대체합니다.")

    # ---- 객체·링크 ----------------------------------------------------------
    mo = O["Merchant"]
    put("o_merch", mo, list(mo.columns), layer="객체", title="가맹점 객체", source="Merchant")
    mps = O["MerchantPeriodSnapshot"]
    put("o_mps", mps, list(mps.columns), kind="monthly", shard=True, layer="객체", title="가맹점 월 스냅샷",
        source="MerchantPeriodSnapshot")
    acs = O["AreaCategorySnapshot"]
    put("o_acs", acs, [c for c in acs.columns if c != "regime_rule_trace"], kind="monthly", shard=True,
        layer="객체", title="상권×업종 스냅샷", source="AreaCategorySnapshot",
        note="판정 근거(regime_rule_trace)는 국면 보드의 계보 추적 패널에서 봅니다.")
    cw = L["COMPETES_WITH"]
    put("o_comp", cw, ["link_id", "version", "source_id", "target_id", "valid_from", "valid_to", "distance_m",
                       "category_id_i", "category_id_j", "category_pair_relation", "competition_weight",
                       "price_tier_gap", "is_same_brand", "within_protection_radius", "is_cannibal_candidate"],
        kind="scd", layer="링크", title="경쟁 링크", source="COMPETES_WITH",
        note="가중치 = 거리 감쇠 × 대체 계수 × 가격대 겹침. 가격대가 바뀌면 버전이 나뉩니다.")
    sw = L["SYNERGIZES_WITH"]
    put("o_syn", sw, ["link_id", "version", "source_id", "target_id", "valid_from", "valid_to", "distance_m",
                      "category_id_i", "category_id_j", "category_pair_relation", "synergy_weight",
                      "affinity_score"],
        kind="scd", layer="링크", title="시너지 링크", source="SYNERGIZES_WITH",
        note="가중치 = 거리 감쇠 × 보완 친화도.")
    # 고객 공유 링크는 중간 집계(m_ov)와 같은 행이라 파일을 공유하고 열만 고른다
    manifest["o_sh"] = {**manifest["m_ov"], "title": "고객 공유 링크", "layer": "링크",
                        "source": "SHARES_CUSTOMERS_WITH", "file": "m_ov",
                        "show": ["t", "period_key", "merchant_id_i", "merchant_id_j", "category_pair_relation",
                                 "distance_m", "shared_customers_r3m", "overlap_lift", "same_day_lift",
                                 "nonsame_day_lift", "has_structural_link"],
                        "note": "기간 단위 관측 링크. 같은 날 lift가 높으면 동반 이용, 다른 날 lift가 높으면 번갈아 이용입니다."}

    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
    return manifest

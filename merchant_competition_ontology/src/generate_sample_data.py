"""목업 데이터 생성기 (설계서 v1.1 §2 스키마).

시나리오 (기본 데이터셋, 2025-01 ~ 2026-09, 21개월):
  - A_AGG  : 카페 집적 시너지 (수요 성장 + 다수 진입, 잠식 없음)
  - A_OVER : 카페 과열경쟁 (수요 정체 + 다수 진입 + 고정 파이, 객단가 하락, 폐업 증가)
  - A_SAT  : 카페 포화 정체 (진입 정지, 완만한 위축, 유동인구 감소)
  - A_EMG  : 카페 성장/공급부족 (저밀도, 수요 급성장)
  - A_N01~ : 중립 상권 (권역 기준선 역할). A_N01 에는 동일 브랜드 자기잠식 이벤트 포함
  - B_N01~ : 비교 상권이 부족한 두 번째 권역 (전국 area_type 기준선 폴백 확인용)

매출 모델 (점포 i, 월 t):
  sales = base_i × (1+trend)^(t/12) × season(t) × ramp(tenure) × crowd(t)
          × cannibal_i(t) × noise × (active_days / days_in_month)
  crowd(t) = (Neff(0) / Neff(t)) ^ elasticity,  Neff = Σ ramp(활성 점포)
  elasticity 0 → 진입이 기존 점포를 잠식하지 않음, 1 → 고정된 수요 파이를 나눠 가짐
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_START = "2025-01"
DEFAULT_MONTHS = 21

CATEGORIES = pd.DataFrame(
    [
        ("CAFE", "카페/디저트", "커피", "커피전문점", "SG_COFFEE_DESSERT", 48.0),
        ("DESSERT", "카페/디저트", "디저트", "베이커리/디저트", "SG_COFFEE_DESSERT", 42.0),
        ("KOREAN", "외식", "한식", "한식 일반", "SG_MEAL", 54.0),
    ],
    columns=[
        "category_id", "category_major", "category_mid", "category_minor",
        "substitute_group_id", "avg_lifespan_months",
    ],
)

AFFINITY = pd.DataFrame(
    [
        ("KOREAN", "CAFE", "COMPLEMENTARY", 0.6),
        ("KOREAN", "DESSERT", "COMPLEMENTARY", 0.4),
        ("CAFE", "DESSERT", "SUBSTITUTE", 0.5),
    ],
    columns=["source_category_id", "target_category_id", "relation_type", "affinity_score"],
)

BRANDS = pd.DataFrame(
    [
        ("BR_STAR", "스타빈", "CAFE", "premium", True, 300.0),
        ("BR_MEGA", "메가샷", "CAFE", "budget", True, 200.0),
        ("BR_MID", "미드커피", "CAFE", "mid", True, None),  # NULL → 기본 보호 반경
        ("BR_BAP", "한솥밥상", "KOREAN", "mid", True, 250.0),
        ("INDEPENDENT", "개인 점포", None, None, False, None),
    ],
    columns=["brand_id", "brand_name", "category_id", "price_tier", "is_franchise", "protection_radius_m"],
)

# 업종별 (브랜드, 확률, 객단가 기준)
BRAND_POOL = {
    "CAFE": [("BR_STAR", 0.15, 6500), ("BR_MEGA", 0.2, 2500), ("BR_MID", 0.15, 4500), ("INDEPENDENT", 0.5, None)],
    "DESSERT": [("INDEPENDENT", 1.0, None)],
    "KOREAN": [("BR_BAP", 0.2, 9000), ("INDEPENDENT", 0.8, None)],
}
INDEPENDENT_TICKET = {"CAFE": (3000, 7000), "DESSERT": (4000, 9000), "KOREAN": (8000, 15000)}
BASE_SALES = {"CAFE": 30e6, "DESSERT": 22e6, "KOREAN": 45e6}


@dataclass
class CatSpec:
    n_initial: int
    trend: float = 0.03            # 연간 매출 추세
    elasticity: float = 0.5        # 진입에 따른 잠식 탄력성
    entries: list[int] = field(default_factory=list)   # 개업 월 인덱스 (중복 허용)
    closures: list[int] = field(default_factory=list)  # 폐업 월 인덱스 (가장 약한 성숙 점포)
    ticket_trend: float = 0.02


@dataclass
class AreaSpec:
    area_id: str
    area_name: str
    area_type: str
    parent_region_id: str
    lat: float
    lon: float
    categories: dict[str, CatSpec]
    area_sqkm: float = 0.5
    pop_trend: float = 0.01
    spread_m: float = 350.0


@dataclass
class CannibalEvent:
    area_id: str
    category_id: str
    brand_id: str
    open_t: int
    distance_m: float = 120.0
    incumbent_factor: float = 0.7


def default_area_specs(seed: int = 7, months: int = DEFAULT_MONTHS) -> tuple[list[AreaSpec], list[CannibalEvent]]:
    rng = np.random.default_rng(seed)
    last = months - 1
    specs: list[AreaSpec] = []

    def pos(i: int, region_lat: float) -> tuple[float, float]:
        return region_lat + (i // 5) * 0.03, 127.00 + (i % 5) * 0.035

    lat, lon = pos(0, 37.50)
    specs.append(AreaSpec("A_AGG", "먹자골목 집적상권", "commercial_core", "R1", lat, lon, {
        "CAFE": CatSpec(18, trend=0.08, elasticity=0.0, entries=list(range(4, last + 1, 2))),
        "KOREAN": CatSpec(14, trend=0.07, elasticity=0.0, entries=[6, 12, 18]),
        "DESSERT": CatSpec(4, trend=0.05, elasticity=0.3),
    }, pop_trend=0.05, spread_m=300.0))
    lat, lon = pos(1, 37.50)
    specs.append(AreaSpec("A_OVER", "카페 과밀 상권", "commercial_core", "R1", lat, lon, {
        "CAFE": CatSpec(16, trend=0.0, elasticity=1.0, entries=list(range(4, last + 1, 2)),
                        closures=[15, 17, 19], ticket_trend=-0.06),
        "KOREAN": CatSpec(8),
        "DESSERT": CatSpec(3),
    }, pop_trend=0.0))
    lat, lon = pos(2, 37.50)
    specs.append(AreaSpec("A_SAT", "정체 오피스 상권", "office", "R1", lat, lon, {
        "CAFE": CatSpec(13, trend=-0.005, elasticity=0.5),
        "KOREAN": CatSpec(8, trend=0.0),
        "DESSERT": CatSpec(2),
    }, pop_trend=-0.03))
    lat, lon = pos(3, 37.50)
    specs.append(AreaSpec("A_EMG", "신도시 성장 상권", "residential", "R1", lat, lon, {
        "CAFE": CatSpec(5, trend=0.30, elasticity=0.0, entries=[16]),
        "KOREAN": CatSpec(5, trend=0.15, elasticity=0.0),
        "DESSERT": CatSpec(2, trend=0.15),
    }, pop_trend=0.08))

    types = ["residential", "office", "mixed", "residential", "mixed",
             "office", "residential", "mixed", "residential", "office"]
    for k in range(10):
        lat, lon = pos(4 + k, 37.50)
        entries = sorted(rng.integers(2, last + 1, size=int(rng.integers(1, 3))).tolist())
        closures = sorted(rng.integers(2, last + 1, size=int(rng.integers(1, 3))).tolist())
        specs.append(AreaSpec(f"A_N{k + 1:02d}", f"중립 상권 {k + 1}", types[k], "R1", lat, lon, {
            "CAFE": CatSpec(int(rng.integers(7, 13)), trend=0.03, elasticity=0.5,
                            entries=entries, closures=closures),
            "KOREAN": CatSpec(int(rng.integers(6, 11)), trend=0.03,
                              entries=[int(rng.integers(2, last + 1))],
                              closures=[int(rng.integers(2, last + 1))]),
            "DESSERT": CatSpec(int(rng.integers(2, 4)), trend=0.03),
        }))

    for k in range(2):
        lat, lon = pos(k, 37.62)
        specs.append(AreaSpec(f"B_N{k + 1:02d}", f"외곽 주거 상권 {k + 1}", "residential", "R2", lat, lon, {
            "CAFE": CatSpec(int(rng.integers(7, 11)), trend=0.03, elasticity=0.5, entries=[10], closures=[12]),
            "KOREAN": CatSpec(int(rng.integers(6, 9)), trend=0.03),
        }))

    cannibal = [CannibalEvent("A_N01", "CAFE", "BR_MEGA", open_t=13, distance_m=120.0)]
    return specs, cannibal


# ---------------------------------------------------------------------------
# 생성 로직
# ---------------------------------------------------------------------------

def _offset_latlon(lat: float, lon: float, dx_m: float, dy_m: float) -> tuple[float, float]:
    dlat = dy_m / 111_320.0
    dlon = dx_m / (111_320.0 * math.cos(math.radians(lat)))
    return lat + dlat, lon + dlon


def _season(month: int) -> float:
    return 1.0 + 0.08 * math.sin(2 * math.pi * (month - 3) / 12)


def _ramp(tenure: int) -> float:
    return min(1.0, 0.4 + 0.1 * max(tenure, 0))


def generate_dataset(
    area_specs: list[AreaSpec],
    cannibal_events: list[CannibalEvent] | None = None,
    start: str = DEFAULT_START,
    months: int = DEFAULT_MONTHS,
    seed: int = 42,
    noise_sd: float = 0.03,
) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    periods = pd.period_range(start, periods=months, freq="M")
    cannibal_events = cannibal_events or []

    merchants: list[dict] = []
    seq = 0

    def new_merchant(spec: AreaSpec, cat: str, opened: pd.Timestamp, brand: str | None = None,
                     at: tuple[float, float] | None = None) -> dict:
        nonlocal seq
        seq += 1
        pool = BRAND_POOL[cat]
        if brand is None:
            probs = np.array([p for _, p, _ in pool])
            brand = pool[int(rng.choice(len(pool), p=probs / probs.sum()))][0]
        ticket = next((tk for b, _, tk in pool if b == brand), None)
        if ticket is None:
            lo, hi = INDEPENDENT_TICKET[cat]
            ticket = float(rng.uniform(lo, hi))
        if at is None:
            r = spec.spread_m * math.sqrt(rng.uniform())
            th = rng.uniform(0, 2 * math.pi)
            at = _offset_latlon(spec.lat, spec.lon, r * math.cos(th), r * math.sin(th))
        brand_name = BRANDS.set_index("brand_id").loc[brand, "brand_name"]
        m = {
            "merchant_id": f"M{seq:05d}",
            "merchant_name": f"{brand_name if brand != 'INDEPENDENT' else cat} {spec.area_name} {seq}",
            "area_id": spec.area_id,
            "category_id": cat,
            "brand_id": brand,
            "lat": at[0],
            "lon": at[1],
            "opened_date": opened,
            "closed_date": pd.NaT,
            "x_base": BASE_SALES[cat] * float(rng.lognormal(0, 0.3)),
            "x_ticket": ticket,
            "x_cannibal_t": -1,
            "x_cannibal_factor": 1.0,
        }
        merchants.append(m)
        return m

    def day_in(p: pd.Period, lo: int = 1, hi: int = 25) -> pd.Timestamp:
        return p.start_time + pd.Timedelta(days=int(rng.integers(lo - 1, hi)))

    spec_by_area = {s.area_id: s for s in area_specs}
    for spec in area_specs:
        for cat, cs in spec.categories.items():
            for _ in range(cs.n_initial):
                opened = periods[0].start_time - pd.Timedelta(days=int(rng.integers(400, 2200)))
                new_merchant(spec, cat, opened)
            for t in cs.entries:
                new_merchant(spec, cat, day_in(periods[t]))

    for ev in cannibal_events:
        spec = spec_by_area[ev.area_id]
        incumbents = [m for m in merchants if m["area_id"] == ev.area_id and m["category_id"] == ev.category_id
                      and m["brand_id"] == ev.brand_id and m["opened_date"] < periods[0].start_time]
        if not incumbents:
            opened = periods[0].start_time - pd.Timedelta(days=900)
            incumbents = [new_merchant(spec, ev.category_id, opened, brand=ev.brand_id)]
        inc = incumbents[0]
        th = rng.uniform(0, 2 * math.pi)
        at = _offset_latlon(inc["lat"], inc["lon"], ev.distance_m * math.cos(th), ev.distance_m * math.sin(th))
        new_merchant(spec, ev.category_id, day_in(periods[ev.open_t]), brand=ev.brand_id, at=at)
        inc["x_cannibal_t"] = ev.open_t
        inc["x_cannibal_factor"] = ev.incumbent_factor

    mdf = pd.DataFrame(merchants)

    # 폐업: 해당 월에 가장 약한 성숙 점포를 닫는다.
    for spec in area_specs:
        for cat, cs in spec.categories.items():
            for t in sorted(cs.closures):
                p = periods[t]
                cand = mdf[(mdf.area_id == spec.area_id) & (mdf.category_id == cat)
                           & (mdf.opened_date <= p.start_time - pd.DateOffset(months=6))
                           & mdf.closed_date.isna()
                           & (mdf.x_cannibal_t < 0)]  # 자기잠식 이벤트의 기존 점포는 폐업 대상에서 제외
                if cand.empty:
                    continue
                idx = cand["x_base"].idxmin()
                mdf.loc[idx, "closed_date"] = day_in(p, 10, 25)

    # 월별 실적
    rows = []
    for (area_id, cat), grp in mdf.groupby(["area_id", "category_id"]):
        cs = spec_by_area[area_id].categories[cat]
        opened = grp["opened_date"].to_numpy()
        closed = grp["closed_date"].to_numpy()
        neff = []
        active_masks = []
        for t, p in enumerate(periods):
            ms, me = p.start_time, p.end_time.normalize()
            start = np.maximum(opened, np.datetime64(ms))
            end_excl = np.where(pd.isna(closed), np.datetime64(me + pd.Timedelta(days=1)),
                                np.minimum(closed, np.datetime64(me + pd.Timedelta(days=1))))
            days = np.clip((end_excl - start).astype("timedelta64[D]").astype(int), 0, None)
            tenure = np.array([(p.year * 12 + p.month) - (o.year * 12 + o.month)
                               for o in pd.to_datetime(grp["opened_date"])])
            ramp = np.array([_ramp(x) for x in tenure])
            active_masks.append((days, tenure, ramp))
            neff.append(float((ramp * (days > 0)).sum()))
        for t, p in enumerate(periods):
            days, tenure, ramp = active_masks[t]
            crowd = (neff[0] / neff[t]) ** cs.elasticity if neff[t] > 0 else 1.0
            growth = (1 + cs.trend) ** (t / 12) * _season(p.month) * crowd
            tgrowth = (1 + cs.ticket_trend) ** (t / 12)
            for j, rec in enumerate(grp.itertuples()):
                if days[j] <= 0:
                    continue
                cann = rec.x_cannibal_factor if rec.x_cannibal_t >= 0 and t >= rec.x_cannibal_t else 1.0
                frac = days[j] / p.days_in_month
                sales = rec.x_base * growth * ramp[j] * cann * frac * float(rng.lognormal(0, noise_sd))
                ticket = rec.x_ticket * tgrowth * float(rng.lognormal(0, 0.01))
                tx = max(1, int(round(sales / ticket)))
                rows.append({
                    "period_key": str(p),
                    "merchant_id": rec.merchant_id,
                    "sales_amount": round(sales, 0),
                    "tx_count": tx,
                    "unique_customer_est": int(tx * 0.6),
                    "repeat_customer_rate": round(float(np.clip(rng.normal(0.35, 0.05), 0, 1)), 3),
                    "active_days": int(days[j]),
                })
    metrics = pd.DataFrame(rows)

    today = periods[-1].end_time.normalize()
    mdf["status"] = np.where(mdf["closed_date"].notna() & (mdf["closed_date"] <= today), "closed", "active")
    merchants_out = mdf[[
        "merchant_id", "merchant_name", "area_id", "category_id", "brand_id",
        "lat", "lon", "opened_date", "closed_date", "status",
    ]].copy()

    areas = pd.DataFrame([{
        "area_id": s.area_id, "area_name": s.area_name, "area_type": s.area_type,
        "parent_region_id": s.parent_region_id, "area_sqkm": s.area_sqkm, "lat": s.lat, "lon": s.lon,
    } for s in area_specs])

    area_rows = []
    for s in area_specs:
        for t, p in enumerate(periods):
            area_rows.append({
                "area_id": s.area_id,
                "period_key": str(p),
                "floating_pop_index": round(100 * (1 + s.pop_trend) ** (t / 12) * _season(p.month)
                                            * float(rng.lognormal(0, 0.005)), 3),
                "card_payment_share_est": round(0.90 + 0.005 * t / 12, 4),
            })

    return {
        "raw_trade_areas": areas,
        "raw_categories": CATEGORIES.copy(),
        "raw_category_affinity": AFFINITY.copy(),
        "raw_brands": BRANDS.copy(),
        "raw_merchants": merchants_out,
        "raw_merchant_period_metrics": metrics,
        "raw_area_period_metrics": pd.DataFrame(area_rows),
    }


def generate_default(seed: int = 42) -> dict[str, pd.DataFrame]:
    specs, cannibal = default_area_specs()
    return generate_dataset(specs, cannibal, seed=seed)


def save_raw(raw: dict[str, pd.DataFrame], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, df in raw.items():
        df.to_csv(out_dir / f"{name}.csv", index=False)


def main() -> None:
    ap = argparse.ArgumentParser(description="목업 원시 데이터셋 생성")
    ap.add_argument("--out", default="data/raw")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    raw = generate_default(seed=args.seed)
    save_raw(raw, Path(args.out))
    for name, df in raw.items():
        print(f"{name:32s} {len(df):>7,d} rows")


if __name__ == "__main__":
    main()

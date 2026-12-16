"""상황판 지도용 서울 배경 지도(dashboard/geo/seoul.json)를 만든다.

원천: southkorea/seoul-maps (GitHub)의 구 경계(통계청 2013)와 동 경계(행정안전부 도로명주소 2015).
아티팩트는 외부 지도 타일을 불러올 수 없으므로, 경계선을 벡터로 직접 그린다.

한강은 별도 데이터 없이 구 경계에서 근사한다. 서울의 강북 구와 강남 구는 한강으로만
나뉘므로, 두 쪽 구가 공유하는 경계선이 곧 한강 중심선이다. 화면에서는 이 선을 강폭(약 900m)
두께로 그린다.

사용:
    python -m scripts.build_basemap            # data/geo/ 에 원천이 없으면 내려받는다
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "geo"
OUT = ROOT / "dashboard" / "geo" / "seoul.json"
BASE = "https://raw.githubusercontent.com/southkorea/seoul-maps/master/"
FILES = {
    "seoul_gu_2013.geojson": BASE + "kostat/2013/json/seoul_municipalities_geo_simple.json",
    "seoul_dong_2015.geojson": BASE + "juso/2015/json/seoul_neighborhoods_geo_simple.json",
}
SOUTH = {"강서구", "양천구", "영등포구", "동작구", "서초구", "강남구", "송파구", "강동구", "구로구", "금천구", "관악구"}
ND = 5  # 소수 다섯째 자리 ≈ 1m


def _load(name: str) -> dict:
    p = SRC / name
    if not p.exists():
        SRC.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(FILES[name], p)
    return json.loads(p.read_text(encoding="utf-8"))


def _rings(geom: dict) -> list[list[list[float]]]:
    if geom["type"] == "Polygon":
        return geom["coordinates"]
    return [r for poly in geom["coordinates"] for r in poly]


def _ll(ring) -> list[list[float]]:
    """GeoJSON [lon, lat] → Leaflet [lat, lon], 반올림."""
    return [[round(y, ND), round(x, ND)] for x, y in ring]


def _centroid(ring) -> list[float]:
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        c = x1 * y2 - x2 * y1
        a += c
        cx += (x1 + x2) * c
        cy += (y1 + y2) * c
    a *= 0.5
    return [round(cy / (6 * a), ND), round(cx / (6 * a), ND)]


def build() -> dict:
    gu = _load("seoul_gu_2013.geojson")["features"]
    dong = _load("seoul_dong_2015.geojson")["features"]

    north_pts = set()
    for f in gu:
        if f["properties"]["name"] not in SOUTH:
            north_pts |= {(round(x, ND), round(y, ND)) for r in _rings(f["geometry"]) for x, y in r}

    river = []
    for f in gu:
        if f["properties"]["name"] not in SOUTH:
            continue
        for ring in _rings(f["geometry"]):
            run = []
            for x, y in ring:
                if (round(x, ND), round(y, ND)) in north_pts:
                    run.append([round(y, ND), round(x, ND)])
                else:
                    if len(run) >= 2:
                        river.append(run)
                    run = []
            if len(run) >= 2:
                river.append(run)

    out = {
        "source": "southkorea/seoul-maps: 구 경계(통계청 2013), 동 경계(행정안전부 2015). 한강은 구 경계에서 근사",
        "gu": [{"n": f["properties"]["name"], "c": _centroid(max(_rings(f["geometry"]), key=len)),
                "r": [_ll(r) for r in _rings(f["geometry"])]} for f in gu],
        "dong": [{"n": f["properties"]["EMD_KOR_NM"], "c": _centroid(max(_rings(f["geometry"]), key=len)),
                  "r": [_ll(r) for r in _rings(f["geometry"])]} for f in dong],
        "river": river,
    }
    return out


def main() -> None:
    out = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KB): "
          f"구 {len(out['gu'])}, 동 {len(out['dong'])}, 한강 선 {len(out['river'])}개")


if __name__ == "__main__":
    main()

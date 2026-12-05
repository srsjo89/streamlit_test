"""롯데쇼핑 점포별 층×브랜드 수집기.

흐름: /store/floor?cstrCd=XXXX (HTML) 에서 .floor-item[data-cstrTownCd] 목록을 읽고,
각 (동, 층)마다 /store/floorDetailAjax?cstrCd=&cstrTownCd=&flrCd= (HTML 조각) 를 요청해 파싱.
요청 간격은 기본 1.5초 이상.
사용: python collect.py stores.json out_dir 0013 0406 ...
"""
import csv, json, os, random, sys, time
import requests
from bs4 import BeautifulSoup

BASE = "https://www.lotteshopping.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
MIN_DELAY = 1.5

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
_last = [0.0]


def get(path, params, xhr=False, referer=None):
    wait = MIN_DELAY + random.uniform(0, 0.5) - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    h = {}
    if xhr:
        h["X-Requested-With"] = "XMLHttpRequest"
    if referer:
        h["Referer"] = referer
    for attempt in range(3):
        try:
            r = S.get(BASE + path, params=params, headers=h, timeout=30)
            _last[0] = time.time()
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            _last[0] = time.time()
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def txt(el):
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def floor_list(cstr):
    r = get("/store/floor", {"cstrCd": cstr})
    soup = BeautifulSoup(r.text, "html.parser")
    floors, seen = [], set()
    for el in soup.select(".floor-item[data-cstrtowncd]"):
        key = (el["data-cstrtowncd"], el["data-flrcd"])
        if key in seen:
            continue
        seen.add(key)
        floors.append({
            "cstrTownCd": el["data-cstrtowncd"], "cstrTownNm": el.get("data-cstrtownnm", ""),
            "flrCd": el["data-flrcd"], "floorIndex": el.get("floor-index", ""),
            "disabled": el.has_attr("disabled"),
        })
    title = txt(soup.title)
    return floors, title, r.url


def parse_fragment(frag):
    soup = BeautifulSoup(frag, "html.parser")
    ft = soup.select_one(".__floor-title")
    info = {
        "floorLabel": txt(ft.select_one("b")) if ft else "",
        "floorDesc": txt(ft.select_one(".__floor")) if ft else "",
    }
    ul = soup.select_one(".__category-list")
    if ul:
        info.update({k: ul.get(k.lower(), "") for k in ("data-shpgMapUseYn", "data-flrImgPathWeb", "data-flrImgNmWeb")})
    items = []
    for cat_div in soup.select(".__category-item > div[category-type]"):
        lcat = cat_div["category-type"]
        for wrap in cat_div.select(".__item-wrap"):
            mcat = txt(wrap.select_one(".__item-title"))
            for li in wrap.select("li.__item"):
                pin = li.select_one("button.__pin")
                items.append({
                    "lcat": lcat, "mcat": mcat,
                    "brand": txt(li.select_one(".__brand")),
                    "desc": txt(li.select_one(".__desc")),
                    "brndCd": li.get("data-brndcd", ""), "cstrShopNo": li.get("data-cstrshopno", ""),
                    "flrCd": li.get("data-flrcd", ""), "lrclsCd": li.get("data-lrclscd", ""),
                    "pin_cstrTownCd": pin.get("data-cstrtowncd", "") if pin else "",
                    "pin_cstrFlrCd": pin.get("data-cstrflrcd", "") if pin else "",
                    "li_attrs": sorted(li.attrs.keys()),
                })
    return info, items


def main():
    stores = {s["cstrCd"]: s for s in json.load(open(sys.argv[1], encoding="utf-8"))}
    out = sys.argv[2]
    codes = sys.argv[3:]
    os.makedirs(out + "/raw", exist_ok=True)
    rows, summary = [], []
    for cstr in codes:
        meta = stores.get(cstr, {"name": "", "type": "", "subtype": ""})
        try:
            floors, title, url = floor_list(cstr)
        except Exception as e:
            print(cstr, "floor page error", e)
            summary.append({"cstrCd": cstr, "error": str(e)})
            continue
        print(cstr, meta.get("name"), "| title:", title, "| floors:", len(floors), flush=True)
        ref = f"{BASE}/store/floor?cstrCd={cstr}"
        for f in floors:
            r = get("/store/floorDetailAjax",
                    {"cstrCd": cstr, "cstrTownCd": f["cstrTownCd"], "flrCd": f["flrCd"], "_": int(time.time() * 1000)},
                    xhr=True, referer=ref)
            open(f"{out}/raw/{cstr}_{f['cstrTownCd']}_{f['flrCd']}.html", "w", encoding="utf-8").write(r.text)
            info, items = parse_fragment(r.text)
            summary.append({"cstrCd": cstr, "name": meta.get("name"), "type": meta.get("type"), **f, **info, "brandCount": len(items)})
            print(f"   {f['cstrTownNm']:<8} {f['floorIndex']:>3}  {len(items):>4}  {info['floorDesc']}", flush=True)
            for it in items:
                rows.append({
                    "점포코드": cstr, "점포명": meta.get("name", ""),
                    "구분": meta.get("type", "") + (f"/{meta['subtype']}" if meta.get("subtype") and meta["subtype"] != meta.get("type") else ""),
                    "동": f["cstrTownNm"], "층": f["floorIndex"], "브랜드명": it["brand"],
                    "카테고리": it["lcat"], "세부카테고리": it["mcat"],
                    "브랜드코드": it["brndCd"], "매장번호": it["cstrShopNo"], "대분류코드": it["lrclsCd"], "연락처": it["desc"],
                })
            if items:
                json.dump(items[0], open(f"{out}/raw/_sample_item.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    cols = ["점포코드", "점포명", "구분", "동", "층", "브랜드명", "카테고리", "세부카테고리", "브랜드코드", "매장번호", "대분류코드", "연락처"]
    with open(f"{out}/lotte_store_brands.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        w.writerows(rows)
    json.dump(summary, open(f"{out}/floor_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("rows", len(rows))


if __name__ == "__main__":
    main()

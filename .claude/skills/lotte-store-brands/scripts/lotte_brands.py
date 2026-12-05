#!/usr/bin/env python3
"""롯데쇼핑(lotteshopping.com) 지점별 층×입점 브랜드 수집기.

하위 명령
  robots   robots.txt를 받아 저장하고, 수집에 쓰는 경로가 허용되는지 보고
  stores   /etc/sitemap 의 지점 목록 + 각 지점 메인 페이지의 하위 건물 탭(에비뉴엘·월드몰·캐슬플라자 등)
           을 모아 stores.json 생성
  collect  stores.json 의 지점(또는 지정한 코드)을 층별로 수집해 CSV 생성. 지점별로 저장해 두므로
           중간에 끊겨도 다시 실행하면 이어서 수집

예
  python lotte_brands.py robots  --out OUT
  python lotte_brands.py stores  --out OUT                 # 지점 57 + 하위 건물 탐색 (요청 ~60회)
  python lotte_brands.py collect --out OUT                 # stores.json 전체
  python lotte_brands.py collect --out OUT --codes 0013 0394
  python lotte_brands.py collect --out OUT --types 아울렛 쇼핑몰

출력은 지점당 한 줄만 찍는다(--verbose 로 층별 출력). 결과 파일:
  OUT/lotte_store_brands.csv, OUT/floor_brand_counts.csv, OUT/collect_report.json, OUT/per_store/*.csv
"""
import argparse, csv, json, os, random, re, sys, time
import requests
from bs4 import BeautifulSoup

BASE = "https://www.lotteshopping.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
DELAY = [1.5]
_last = [0.0]

COLS = ["점포코드", "점포명", "구분", "동", "층", "브랜드명", "카테고리", "세부카테고리",
        "브랜드코드", "매장번호", "대분류코드", "연락처", "편의시설여부"]


def get(path, params=None, xhr=False, referer=None):
    """요청 간격(DELAY~DELAY+0.5초)을 지키는 GET. 실패 시 5초·10초 쉬고 재시도."""
    h = {"X-Requested-With": "XMLHttpRequest"} if xhr else {}
    if referer:
        h["Referer"] = referer
    for attempt in range(3):
        wait = DELAY[0] + random.uniform(0, 0.5) - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = S.get(BASE + path, params=params, headers=h, timeout=30)
            _last[0] = time.time()
            if r.status_code in (429, 503):
                raise requests.HTTPError(f"{r.status_code} (서버가 속도 제한)")
            r.raise_for_status()
            return r
        except requests.RequestException:
            _last[0] = time.time()
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def txt(el):
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


# ---------------------------------------------------------------- robots
def cmd_robots(a):
    r = get("/robots.txt")
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "robots.txt"), "w", encoding="utf-8").write(r.text)
    dis = [l.split(":", 1)[1].strip() for l in r.text.splitlines() if l.lower().startswith("disallow:")]
    delay = [l for l in r.text.splitlines() if l.lower().startswith("crawl-delay")]
    used = ["/robots.txt", "/etc/sitemap", "/store/main", "/store/floor", "/store/floorDetailAjax"]

    def blocked(path):
        for d in dis:
            pat = "^" + re.escape(d).replace(r"\*", ".*").replace(r"\$", "$")
            if re.match(pat, path):
                return d
        return None

    print("Disallow 규칙:", *dis, sep="\n  ")
    print("Crawl-delay:", delay or "없음")
    bad = False
    for p in used:
        b = blocked(p)
        print(f"  {p:<26} {'차단: ' + b if b else '허용'}")
        bad |= bool(b)
    if bad:
        print("!! 수집 경로가 robots.txt 에 막혀 있다. 수집을 멈추고 사용자에게 알릴 것.")
        sys.exit(2)


# ---------------------------------------------------------------- stores
def parse_sitemap(src):
    i = src.index('m-title5-m">지점안내')
    seg = src[i:src.index("/contents/shpgInfo", i)]
    pat = re.compile(r'class="__left[^"]*">([^<]+)<|class="__tit[^"]*">([^<]+)<'
                     r'|href="/store/main\?cstrCd=(\d+)">([^<]+)<')
    out, left, tit = {}, None, None
    for m in pat.finditer(seg):
        if m.group(1):
            left, tit = m.group(1).strip(), None
        elif m.group(2):
            tit = m.group(2).strip()
        else:
            code, name = m.group(3), m.group(4).strip()
            if code in out:  # 같은 코드가 두 구분에 있으면(예: 0349 수원 백화점/타임빌라스) 구분을 합침
                if left not in out[code]["type"]:
                    out[code]["type"] += "/" + left
                continue
            out[code] = {"cstrCd": code, "name": name, "type": left, "subtype": tit or "",
                         "parentCd": "", "building": "", "source": "sitemap"}
    return out


def cmd_stores(a):
    os.makedirs(a.out, exist_ok=True)
    stores = parse_sitemap(get("/etc/sitemap").text)
    print(f"사이트맵 지점 {len(stores)}개. 하위 건물 탭 탐색 중…", flush=True)
    for code in list(stores):
        try:
            soup = BeautifulSoup(get("/store/main", {"cstrCd": code}).text, "html.parser")
        except Exception as e:
            print(f"  {code} 메인 페이지 실패: {e}")
            continue
        for b in soup.select("button[data-cstrcd][onclick^=goBranchInfo]"):
            sub, label = b["data-cstrcd"], txt(b)
            if sub == code:
                stores[code]["building"] = label
            elif sub not in stores:
                p = stores[code]
                stores[sub] = {"cstrCd": sub, "name": f"{p['name']} {label}", "type": p["type"],
                               "subtype": p["subtype"], "parentCd": code, "building": label,
                               "source": "main-tab"}
                print(f"  + {sub} {p['name']} {label}")
    lst = sorted(stores.values(), key=lambda s: (s["source"] != "sitemap", s["cstrCd"]))
    json.dump(lst, open(os.path.join(a.out, "stores.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    extra = sum(s["source"] == "main-tab" for s in lst)
    print(f"stores.json: 총 {len(lst)}개 (사이트맵 {len(lst) - extra}, 하위 건물 {extra})")


# ---------------------------------------------------------------- collect
def floor_list(code):
    soup = BeautifulSoup(get("/store/floor", {"cstrCd": code}).text, "html.parser")
    floors, seen = [], set()
    # data 속성 없는 .floor-item 이 다른 UI용으로 중복 존재하므로 반드시 [data-cstrtowncd] 로 거른다
    for el in soup.select(".floor-item[data-cstrtowncd]"):
        key = (el["data-cstrtowncd"], el["data-flrcd"])
        if key not in seen:
            seen.add(key)
            floors.append({"town": el["data-cstrtowncd"], "townNm": el.get("data-cstrtownnm", ""),
                           "flr": el["data-flrcd"], "label": el.get("floor-index", "")})
    return floors


def parse_floor(frag):
    soup = BeautifulSoup(frag, "html.parser")
    desc = txt(soup.select_one(".__floor-title .__floor"))
    items = []
    for cat in soup.select(".__category-item > div[category-type]"):
        for wrap in cat.select(".__item-wrap"):
            mcat = txt(wrap.select_one(".__item-title"))
            for li in wrap.select("li.__item"):
                items.append({"lcat": cat["category-type"], "mcat": mcat,
                              "brand": txt(li.select_one(".__brand")), "phone": txt(li.select_one(".__desc")),
                              "brndCd": li.get("data-brndcd", ""), "shopNo": li.get("data-cstrshopno", ""),
                              "lrclsCd": li.get("data-lrclscd", "")})
    return desc, items


def collect_store(s, out_dir, verbose):
    code = s["cstrCd"]
    kind = s["type"] + (f"/{s['subtype']}" if s.get("subtype") and s["subtype"] != s["type"] else "")
    floors = floor_list(code)
    ref = f"{BASE}/store/floor?cstrCd={code}"
    rows, counts = [], []
    for f in floors:
        r = get("/store/floorDetailAjax", {"cstrCd": code, "cstrTownCd": f["town"], "flrCd": f["flr"],
                                            "_": int(time.time() * 1000)}, xhr=True, referer=ref)
        desc, items = parse_floor(r.text)
        counts.append([code, s["name"], kind, f["townNm"], f["label"], desc, len(items),
                       sum(i["lcat"] != "편의시설" for i in items)])
        if verbose:
            print(f"     {f['townNm']:<10} {f['label']:>4} {len(items):>4}  {desc}", flush=True)
        for i in items:
            rows.append([code, s["name"], kind, f["townNm"], f["label"], i["brand"], i["lcat"], i["mcat"],
                         i["brndCd"], i["shopNo"], i["lrclsCd"], i["phone"], "Y" if i["lcat"] == "편의시설" else "N"])
    with open(os.path.join(out_dir, f"{code}.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        w.writerows(rows)
    with open(os.path.join(out_dir, f"{code}.floors.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(counts)
    return len(floors), sum(c[6] > 0 for c in counts), len(rows), sum(c[7] for c in counts)


def cmd_collect(a):
    stores = json.load(open(a.stores or os.path.join(a.out, "stores.json"), encoding="utf-8"))
    by = {s["cstrCd"]: s for s in stores}
    if a.codes:
        targets = [by.get(c) or {"cstrCd": c, "name": "", "type": "미등록", "subtype": ""} for c in a.codes]
    else:
        targets = [s for s in stores if not a.types or any(t in s["type"] or t in s.get("subtype", "") for t in a.types)]
    per = os.path.join(a.out, "per_store")
    os.makedirs(per, exist_ok=True)
    report = {"done": [], "skipped": [], "failed": []}
    t0 = time.time()
    print(f"대상 {len(targets)}개 지점, 요청 간격 {DELAY[0]}~{DELAY[0] + 0.5}초", flush=True)
    for n, s in enumerate(targets, 1):
        code = s["cstrCd"]
        if not a.force and os.path.exists(os.path.join(per, f"{code}.csv")):
            report["skipped"].append(code)
            continue
        try:
            nf, nfb, nr, nb = collect_store(s, per, a.verbose)
            report["done"].append(code)
            print(f"[{n}/{len(targets)}] {code} {s['name']} ({s['type']}) 층 {nf}(브랜드 있는 층 {nfb}) "
                  f"행 {nr} / 편의시설 제외 {nb}  [{(time.time() - t0) / 60:.1f}분]", flush=True)
            if nf == 0:
                print(f"   ! {code}: 층 목록이 비어 있음 (폐점·코드 오류·페이지 구조 변경 가능)")
        except Exception as e:
            report["failed"].append({"cstrCd": code, "error": str(e)[:200]})
            print(f"[{n}/{len(targets)}] {code} 실패: {str(e)[:120]}", flush=True)
    merge(a.out, [s["cstrCd"] for s in stores] + [c for c in (a.codes or []) if c not in by])
    report["elapsed_min"] = round((time.time() - t0) / 60, 1)
    print(f"이번 실행: 완료 {len(report['done'])}, 건너뜀(이미 있음) {len(report['skipped'])}, "
          f"실패 {len(report['failed'])}, {report['elapsed_min']}분")
    # 이어받기 실행에서도 누적 상태가 남도록 이전 보고서와 합친다
    rp = os.path.join(a.out, "collect_report.json")
    prev = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
    done = sorted(set(prev.get("collected", [])) | set(report["done"]) | set(report["skipped"]))
    failed = {f["cstrCd"]: f for f in prev.get("failed", []) if f["cstrCd"] not in done}
    failed.update({f["cstrCd"]: f for f in report["failed"]})
    json.dump({"collected": done, "failed": list(failed.values()),
               "last_run": {k: report[k] for k in ("done", "skipped", "elapsed_min")},
               "updated": time.strftime("%Y-%m-%d %H:%M")},
              open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if failed:
        print("누적 실패:", ", ".join(failed), "→ 같은 명령을 다시 실행하면 재시도")


def merge(out, order):
    per = os.path.join(out, "per_store")
    have = [c for c in dict.fromkeys(order) if os.path.exists(os.path.join(per, f"{c}.csv"))]
    total = 0
    with open(os.path.join(out, "lotte_store_brands.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        for c in have:
            rows = list(csv.reader(open(os.path.join(per, f"{c}.csv"), encoding="utf-8-sig")))[1:]
            w.writerows(rows)
            total += len(rows)
    with open(os.path.join(out, "floor_brand_counts.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["점포코드", "점포명", "구분", "동", "층", "층설명", "행수", "편의시설제외"])
        for c in have:
            p = os.path.join(per, f"{c}.floors.csv")
            if os.path.exists(p):
                w.writerows(csv.reader(open(p, encoding="utf-8-sig")))
    print(f"병합: 지점 {len(have)}개, {total}행 → lotte_store_brands.csv")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("robots", "stores", "collect"):
        p = sub.add_parser(name)
        p.add_argument("--out", required=True, help="출력 폴더")
        p.add_argument("--delay", type=float, default=1.5, help="최소 요청 간격(초), 1.0 미만 불가")
        if name == "collect":
            p.add_argument("--stores", help="stores.json 경로 (기본: OUT/stores.json)")
            p.add_argument("--codes", nargs="*", help="수집할 점포 코드")
            p.add_argument("--types", nargs="*", help="구분 필터: 백화점 아울렛 '프리미엄 아울렛' 쇼핑몰 타임빌라스")
            p.add_argument("--force", action="store_true", help="이미 수집한 지점도 다시 수집")
            p.add_argument("--verbose", action="store_true", help="층별로 출력")
    a = ap.parse_args()
    DELAY[0] = max(1.0, a.delay)
    {"robots": cmd_robots, "stores": cmd_stores, "collect": cmd_collect}[a.cmd](a)


if __name__ == "__main__":
    main()

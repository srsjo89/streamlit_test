#!/usr/bin/env python3
"""롯데쇼핑(lotteshopping.com) 지점별 층×입점 브랜드 수집기.

하위 명령
  robots   robots.txt를 받아 저장하고, 수집에 쓰는 경로가 허용되는지 보고
  check    사이트 구조가 스크립트가 기대하는 그대로인지 기준 지점으로 점검(요청 약 8회).
           전체 수집 전에, 그리고 결과가 이상할 때 실행. 실패하면 종료 코드 3
  stores   /etc/sitemap 의 지점 목록 + 각 지점 메인 페이지의 하위 건물 탭(에비뉴엘·월드몰·캐슬플라자 등)
           을 모아 stores.json 생성
  collect  stores.json 의 지점(또는 지정한 코드)을 층별로 수집해 CSV 생성. 지점별로 저장해 두므로
           중간에 끊겨도 다시 실행하면 이어서 수집. 구조 변경이 의심되는 지점이 연달아 나오면 중단

예
  python lotte_brands.py robots  --out OUT
  python lotte_brands.py check   --out OUT
  python lotte_brands.py stores  --out OUT
  python lotte_brands.py collect --out OUT [--codes 0013 0394] [--types 아울렛]

출력은 지점당 한 줄(--verbose 로 층별 출력). 결과 파일:
  OUT/lotte_store_brands.csv, OUT/floor_brand_counts.csv, OUT/collect_report.json, OUT/per_store/*.csv

구조가 바뀌어 고쳐야 할 때는 대부분 아래 SEL 과 URL 만 바꾸면 된다. 각 항목이 무엇을 가리키는지는
references/api.md 에 있다.
"""
import argparse, csv, json, os, random, re, sys, time
import requests
from bs4 import BeautifulSoup

BASE = "https://www.lotteshopping.com"

# ------------------------------------------------------------------ 사이트 구조 정의 (수리 지점)
URL = {
    "robots": "/robots.txt",
    "sitemap": "/etc/sitemap",
    "main": "/store/main",                # ?cstrCd=
    "floor": "/store/floor",              # ?cstrCd=
    "floor_ajax": "/store/floorDetailAjax",  # ?cstrCd=&cstrTownCd=&flrCd=
}
SEL = {
    # /etc/sitemap
    "sitemap_anchor": 'm-title5-m">지점안내',      # '지점안내' 영역 시작 (문자열 검색)
    "sitemap_end": "/contents/shpgInfo",           # 영역 끝 (문자열 검색)
    # /store/main
    "branch_tab": "button[data-cstrcd][onclick^=goBranchInfo]",
    # /store/floor
    "floor_item": ".floor-item[data-cstrtowncd]",   # 속성: data-cstrtowncd, data-cstrtownnm, data-flrcd, floor-index
    # floorDetailAjax 조각
    "floor_desc": ".__floor-title .__floor",
    "category": ".__category-item > div[category-type]",
    "item_wrap": ".__item-wrap",
    "item_title": ".__item-title",
    "item": "li.__item",                           # 속성: data-brndcd, data-cstrshopno, data-lrclscd
    "brand": ".__brand",
    "phone": ".__desc",
    # 파서와 무관하게 '매장이 있다'는 걸 원문에서 세는 신호 (파서가 0건인데 이게 있으면 선택자 문제)
    # 둘 중 큰 값을 쓴다(하나가 이름이 바뀌어도 다른 하나로 잡히도록). 2026-12 기준 data-brndCd 수 = 매장 수
    "raw_item_signals": [r"data-brndCd=", r"goDetail\("],
}
# 점검 기준값 (2026-12-05 관측치). 기준 지점은 층이 적어 요청이 적은 서울역 아울렛.
BASELINE = {"canary": "0343", "canary_floors": 4, "canary_rows": 92,
            "tab_parent": "0002", "tab_min": 3,          # 잠실점: 에비뉴엘·월드몰·캐슬플라자
            "sitemap_min": 50, "subbuildings": 6}
SHOPNO_RE = re.compile(r"^SHP\d{17}$")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
DELAY = [1.5]
_last = [0.0]

COLS = ["점포코드", "점포명", "구분", "동", "층", "브랜드명", "카테고리", "세부카테고리",
        "브랜드코드", "매장번호", "대분류코드", "연락처", "편의시설여부"]


class StructureSuspect(Exception):
    """응답은 정상(200)인데 기대한 요소를 찾지 못함 → 페이지 구조 변경 의심."""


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


# ------------------------------------------------------------------ 파서
def parse_sitemap(src):
    i = src.find(SEL["sitemap_anchor"])
    j = src.find(SEL["sitemap_end"], i) if i >= 0 else -1
    if i < 0 or j < 0:
        raise StructureSuspect("사이트맵에서 '지점안내' 영역을 찾지 못함 (SEL sitemap_anchor/sitemap_end)")
    pat = re.compile(r'class="__left[^"]*">([^<]+)<|class="__tit[^"]*">([^<]+)<'
                     r'|href="/store/main\?cstrCd=(\d+)">([^<]+)<')
    out, left, tit = {}, None, None
    for m in pat.finditer(src[i:j]):
        if m.group(1):
            left, tit = m.group(1).strip(), None
        elif m.group(2):
            tit = m.group(2).strip()
        else:
            code, name = m.group(3), m.group(4).strip()
            if code in out:  # 같은 코드가 두 구분에 있으면(예: 0349 수원 백화점/타임빌라스) 구분을 합침
                if left and left not in out[code]["type"]:
                    out[code]["type"] += "/" + left
                continue
            out[code] = {"cstrCd": code, "name": name, "type": left or "", "subtype": tit or "",
                         "parentCd": "", "building": "", "source": "sitemap"}
    return out


def branch_tabs(html):
    soup = BeautifulSoup(html, "html.parser")
    return [(b["data-cstrcd"], txt(b)) for b in soup.select(SEL["branch_tab"])]


def floor_list(code):
    soup = BeautifulSoup(get(URL["floor"], {"cstrCd": code}).text, "html.parser")
    floors, seen = [], set()
    # data 속성 없는 .floor-item 이 다른 UI용으로 중복 존재하므로 [data-cstrtowncd] 로 거른다
    for el in soup.select(SEL["floor_item"]):
        key = (el.get("data-cstrtowncd"), el.get("data-flrcd"))
        if key not in seen and all(key):
            seen.add(key)
            floors.append({"town": key[0], "townNm": el.get("data-cstrtownnm", ""),
                           "flr": key[1], "label": el.get("floor-index", "")})
    return floors


def parse_floor(frag):
    """층 조각 파싱. diag 에는 원문 신호와 파싱 결과를 대조할 수 있는 수치를 담는다."""
    soup = BeautifulSoup(frag, "html.parser")
    desc = txt(soup.select_one(SEL["floor_desc"]))
    items = []
    for cat in soup.select(SEL["category"]):
        for wrap in cat.select(SEL["item_wrap"]):
            mcat = txt(wrap.select_one(SEL["item_title"]))
            for li in wrap.select(SEL["item"]):
                items.append({"lcat": cat.get("category-type", ""), "mcat": mcat,
                              "brand": txt(li.select_one(SEL["brand"])), "phone": txt(li.select_one(SEL["phone"])),
                              "brndCd": li.get("data-brndcd", ""), "shopNo": li.get("data-cstrshopno", ""),
                              "lrclsCd": li.get("data-lrclscd", "")})
    diag = {"raw_items": max(len(re.findall(x, frag, flags=re.I)) for x in SEL["raw_item_signals"]),
            "parsed": len(items),
            "no_brand": sum(not i["brand"] for i in items),
            "bad_shopno": sum(not SHOPNO_RE.match(i["shopNo"]) for i in items),
            "no_category": sum(not i["lcat"] for i in items),
            "categories": len(soup.select(SEL["category"])),
            "item_li_anywhere": len(soup.select(SEL["item"]))}
    return desc, items, diag


def diagnose(diag):
    """파싱 결과가 원문과 어긋나는 곳을 사람이 읽을 문장으로. 문제 없으면 빈 목록."""
    p = []
    if diag["raw_items"] and not diag["parsed"]:
        if diag["item_li_anywhere"]:
            p.append(f"매장 li({SEL['item']})는 {diag['item_li_anywhere']}개 있으나 카테고리/묶음 경로에서 못 찾음 "
                     f"→ SEL category='{SEL['category']}' 또는 item_wrap='{SEL['item_wrap']}' 확인")
        else:
            p.append(f"원문에 매장 신호 {diag['raw_items']}개가 있으나 SEL item='{SEL['item']}' 로 0개 → 매장 선택자 확인")
    elif diag["raw_items"] and diag["parsed"] < diag["raw_items"] * 0.9:
        p.append(f"원문 매장 신호 {diag['raw_items']}개 중 {diag['parsed']}개만 파싱됨 → 일부 묶음 구조가 다름")
    if diag["parsed"]:
        if diag["no_brand"] > diag["parsed"] * 0.2:
            p.append(f"브랜드명 빈칸 {diag['no_brand']}/{diag['parsed']} → SEL brand='{SEL['brand']}' 확인")
        if diag["bad_shopno"] > diag["parsed"] * 0.2:
            p.append(f"매장번호 형식 이상 {diag['bad_shopno']}/{diag['parsed']} → li 의 data-cstrshopno 속성 확인")
        if diag["no_category"] > diag["parsed"] * 0.2:
            p.append(f"카테고리 빈칸 {diag['no_category']}/{diag['parsed']} → category-type 속성 확인")
    return p


# ------------------------------------------------------------------ robots
def cmd_robots(a):
    r = get(URL["robots"])
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "robots.txt"), "w", encoding="utf-8").write(r.text)
    dis = [l.split(":", 1)[1].strip() for l in r.text.splitlines() if l.lower().startswith("disallow:")]
    delay = [l for l in r.text.splitlines() if l.lower().startswith("crawl-delay")]

    def blocked(path):
        for d in dis:
            if d and re.match("^" + re.escape(d).replace(r"\*", ".*").replace(r"\$", "$"), path):
                return d
        return None

    print("Disallow 규칙:", *dis, sep="\n  ")
    print("Crawl-delay:", delay or "없음")
    bad = False
    for p in URL.values():
        b = blocked(p)
        print(f"  {p:<26} {'차단: ' + b if b else '허용'}")
        bad |= bool(b)
    if delay:
        print("!! Crawl-delay 가 지정됨. 그 값이 1.5초보다 크면 --delay 로 맞출 것.")
    if bad:
        print("!! 수집 경로가 robots.txt 에 막혀 있다. 수집을 멈추고 사용자에게 알릴 것.")
        sys.exit(2)


# ------------------------------------------------------------------ check
def cmd_check(a):
    """기준 지점으로 사이트 구조를 점검. 각 단계가 어떤 SEL/URL 에 의존하는지 함께 출력."""
    results = []

    def rec(name, ok, detail, fix=""):
        results.append({"check": name, "ok": ok, "detail": detail, "fix": fix})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}" + (f"\n         → {fix}" if fix and not ok else ""),
              flush=True)

    code = a.code or BASELINE["canary"]
    print(f"구조 점검 {time.strftime('%Y-%m-%d %H:%M')} (기준 지점 {code}, 기준값은 2026-12-05 관측치)")

    # 1. 사이트맵
    try:
        n = len(parse_sitemap(get(URL["sitemap"]).text))
        rec("사이트맵 지점 목록", n >= BASELINE["sitemap_min"], f"{n}개 (기준 57, 최소 {BASELINE['sitemap_min']})",
            "SEL sitemap_anchor/sitemap_end 와 parse_sitemap 의 링크 정규식 확인 (api.md §1)")
    except Exception as e:
        rec("사이트맵 지점 목록", False, str(e)[:150], "URL sitemap 또는 SEL sitemap_* 확인 (api.md §1)")

    # 2. 하위 건물 탭
    try:
        tabs = branch_tabs(get(URL["main"], {"cstrCd": BASELINE["tab_parent"]}).text)
        subs = [t for t in tabs if t[0] != BASELINE["tab_parent"]]
        rec("하위 건물 탭", len(subs) >= BASELINE["tab_min"],
            f"{BASELINE['tab_parent']} 탭 {tabs} (하위 {len(subs)}개, 최소 {BASELINE['tab_min']})",
            f"SEL branch_tab='{SEL['branch_tab']}' 확인. 틀리면 에비뉴엘·월드몰 등이 조용히 빠짐 (api.md §4)")
    except Exception as e:
        rec("하위 건물 탭", False, str(e)[:150], "URL main 확인 (api.md §4)")

    # 3. 층 목록
    floors = []
    try:
        floors = floor_list(code)
        exp = BASELINE["canary_floors"] if code == BASELINE["canary"] else None
        ok = len(floors) > 0 and (exp is None or abs(len(floors) - exp) <= 2)
        rec("층 목록", ok, f"{len(floors)}개 층 {[f['label'] for f in floors]}" + (f" (기준 {exp})" if exp else ""),
            f"SEL floor_item='{SEL['floor_item']}' 와 data-cstrtowncd/data-flrcd 속성 확인 (api.md §2)")
    except Exception as e:
        rec("층 목록", False, str(e)[:150], "URL floor 확인 (api.md §2)")

    # 4. 층 상세 파싱
    total, problems, nonempty = 0, [], 0
    for f in floors[: a.max_floors]:
        try:
            r = get(URL["floor_ajax"], {"cstrCd": code, "cstrTownCd": f["town"], "flrCd": f["flr"]},
                    xhr=True, referer=f"{BASE}{URL['floor']}?cstrCd={code}")
            _, items, diag = parse_floor(r.text)
            total += len(items)
            nonempty += bool(items)
            problems += [f"{f['label']}: {p}" for p in diagnose(diag)]
        except Exception as e:
            problems.append(f"{f['label']}: 요청 실패 {str(e)[:100]} → URL floor_ajax/파라미터 확인 (api.md §1)")
    if floors:
        rec("층 상세 파싱(원문 대조)", not problems, "; ".join(problems) or f"{nonempty}개 층에서 {total}건, 원문 신호와 일치")
        if code == BASELINE["canary"] and len(floors) <= a.max_floors:
            lo, hi = BASELINE["canary_rows"] * 0.5, BASELINE["canary_rows"] * 1.8
            rec("기준 지점 매장 수", lo <= total <= hi,
                f"{total}건 (2026-12-05 관측 {BASELINE['canary_rows']}, 허용 {lo:.0f}~{hi:.0f})",
                "매장 증감이 아니라면 파싱 누락. 층 하나를 --verbose 로 보고 원문과 대조")

    ok = all(r["ok"] for r in results)
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        json.dump({"ok": ok, "code": code, "time": time.strftime("%Y-%m-%d %H:%M"), "results": results},
                  open(os.path.join(a.out, "check_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("점검 통과: 수집해도 됨" if ok else
          "!! 점검 실패: 사이트 구조가 바뀐 것으로 보임. 수집하지 말고 SKILL.md '구조가 바뀌었을 때' 절차를 따를 것.")
    if not ok:
        sys.exit(3)


# ------------------------------------------------------------------ stores
def cmd_stores(a):
    os.makedirs(a.out, exist_ok=True)
    stores = parse_sitemap(get(URL["sitemap"]).text)
    if len(stores) < BASELINE["sitemap_min"]:
        print(f"!! 사이트맵에서 지점 {len(stores)}개만 찾음 (기준 57). 구조 변경 의심 → stores.json 을 쓰지 않음.")
        sys.exit(3)
    print(f"사이트맵 지점 {len(stores)}개. 하위 건물 탭 탐색 중…", flush=True)
    pages_ok = tabs_seen = 0
    for code in list(stores):
        try:
            tabs = branch_tabs(get(URL["main"], {"cstrCd": code}).text)
            pages_ok += 1
        except Exception as e:
            print(f"  {code} 메인 페이지 실패: {e}")
            continue
        tabs_seen += bool(tabs)
        for sub, label in tabs:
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
    if pages_ok and tabs_seen == 0:
        print(f"!! 메인 페이지 {pages_ok}개 어디에서도 건물 탭을 찾지 못함 (2026-12-05 기준 하위 건물 "
              f"{BASELINE['subbuildings']}개). SEL branch_tab 이 바뀌었을 가능성 → 에비뉴엘·월드몰 등이 빠졌을 수 있음.")
        sys.exit(3)
    if extra < BASELINE["subbuildings"]:
        print(f"!  하위 건물이 기준({BASELINE['subbuildings']}개)보다 적음. 폐점일 수도 있으니 "
              f"references/stores_20261205.json 과 비교해 빠진 코드를 사용자에게 알릴 것.")


# ------------------------------------------------------------------ collect
def collect_store(s, out_dir, verbose):
    code = s["cstrCd"]
    kind = s["type"] + (f"/{s['subtype']}" if s.get("subtype") and s["subtype"] != s["type"] else "")
    floors = floor_list(code)
    if not floors:
        raise StructureSuspect(f"층 목록 0개 (SEL floor_item) — 폐점·잘못된 코드일 수도 있음")
    ref = f"{BASE}{URL['floor']}?cstrCd={code}"
    rows, counts, problems = [], [], []
    for f in floors:
        r = get(URL["floor_ajax"], {"cstrCd": code, "cstrTownCd": f["town"], "flrCd": f["flr"],
                                    "_": int(time.time() * 1000)}, xhr=True, referer=ref)
        desc, items, diag = parse_floor(r.text)
        problems += [f"{f['townNm']} {f['label']}: {p}" for p in diagnose(diag)]
        counts.append([code, s["name"], kind, f["townNm"], f["label"], desc, len(items),
                       sum(i["lcat"] != "편의시설" for i in items)])
        if verbose:
            print(f"     {f['townNm']:<10} {f['label']:>4} {len(items):>4}  {desc}  {diag}", flush=True)
        for i in items:
            rows.append([code, s["name"], kind, f["townNm"], f["label"], i["brand"], i["lcat"], i["mcat"],
                         i["brndCd"], i["shopNo"], i["lrclsCd"], i["phone"], "Y" if i["lcat"] == "편의시설" else "N"])
    # 문제가 있으면 per_store 파일을 쓰지 않는다 → 고친 뒤 다시 실행하면 이 지점부터 재수집됨
    if problems:
        raise StructureSuspect("; ".join(problems[:3]) + (f" 외 {len(problems) - 3}건" if len(problems) > 3 else ""))
    if not rows:
        raise StructureSuspect(f"층 {len(floors)}개 모두 매장 0건 (원문에도 매장 신호 없음) — 응답 형식 변경 의심")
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
    t0, streak, aborted = time.time(), 0, False
    print(f"대상 {len(targets)}개 지점, 요청 간격 {DELAY[0]}~{DELAY[0] + 0.5}초", flush=True)
    for n, s in enumerate(targets, 1):
        code = s["cstrCd"]
        if not a.force and os.path.exists(os.path.join(per, f"{code}.csv")):
            report["skipped"].append(code)
            continue
        try:
            nf, nfb, nr, nb = collect_store(s, per, a.verbose)
            report["done"].append(code)
            streak = 0
            print(f"[{n}/{len(targets)}] {code} {s['name']} ({s['type']}) 층 {nf}(브랜드 있는 층 {nfb}) "
                  f"행 {nr} / 편의시설 제외 {nb}  [{(time.time() - t0) / 60:.1f}분]", flush=True)
        except StructureSuspect as e:
            streak += 1
            report["failed"].append({"cstrCd": code, "kind": "structure", "error": str(e)[:400]})
            print(f"[{n}/{len(targets)}] {code} {s.get('name', '')} 구조 의심: {str(e)[:200]}", flush=True)
            if streak >= a.max_structure_fail:
                print(f"!! 구조 의심 지점이 {streak}곳 연속 → 수집 중단. `check` 를 실행하고 "
                      f"SKILL.md '구조가 바뀌었을 때' 절차를 따를 것.", flush=True)
                aborted = True
                break
        except Exception as e:
            report["failed"].append({"cstrCd": code, "kind": "request", "error": str(e)[:200]})
            print(f"[{n}/{len(targets)}] {code} 요청 실패: {str(e)[:120]}", flush=True)
    merge(a.out, [s["cstrCd"] for s in stores] + [c for c in (a.codes or []) if c not in by])
    report["elapsed_min"] = round((time.time() - t0) / 60, 1)
    print(f"이번 실행: 완료 {len(report['done'])}, 건너뜀(이미 있음) {len(report['skipped'])}, "
          f"실패 {len(report['failed'])}, {report['elapsed_min']}분" + (" (중단됨)" if aborted else ""))
    # 이어받기 실행에서도 누적 상태가 남도록 이전 보고서와 합친다
    rp = os.path.join(a.out, "collect_report.json")
    prev = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
    done = sorted(set(prev.get("collected", [])) | set(report["done"]) | set(report["skipped"]))
    failed = {f["cstrCd"]: f for f in prev.get("failed", []) if f["cstrCd"] not in done}
    failed.update({f["cstrCd"]: f for f in report["failed"]})
    json.dump({"collected": done, "failed": list(failed.values()), "aborted": aborted,
               "last_run": {k: report[k] for k in ("done", "skipped", "elapsed_min")},
               "updated": time.strftime("%Y-%m-%d %H:%M")},
              open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if failed:
        print("누적 실패:", ", ".join(failed), "→ 원인을 고친 뒤 같은 명령을 다시 실행하면 그 지점부터 재수집")
    if aborted:
        sys.exit(3)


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
    for name in ("robots", "check", "stores", "collect"):
        p = sub.add_parser(name)
        p.add_argument("--out", required=name != "check", help="출력 폴더")
        p.add_argument("--delay", type=float, default=1.5, help="최소 요청 간격(초), 1.0 미만 불가")
        if name == "check":
            p.add_argument("--code", help=f"점검할 지점 코드 (기본 {BASELINE['canary']})")
            p.add_argument("--max-floors", type=int, default=6, help="점검할 최대 층 수")
        if name == "collect":
            p.add_argument("--stores", help="stores.json 경로 (기본: OUT/stores.json)")
            p.add_argument("--codes", nargs="*", help="수집할 점포 코드")
            p.add_argument("--types", nargs="*", help="구분 필터: 백화점 아울렛 '프리미엄 아울렛' 쇼핑몰 타임빌라스")
            p.add_argument("--force", action="store_true", help="이미 수집한 지점도 다시 수집")
            p.add_argument("--verbose", action="store_true", help="층별로 출력(진단 수치 포함)")
            p.add_argument("--max-structure-fail", type=int, default=3, help="구조 의심 연속 몇 곳에서 중단할지")
    a = ap.parse_args()
    DELAY[0] = max(1.0, a.delay)
    {"robots": cmd_robots, "check": cmd_check, "stores": cmd_stores, "collect": cmd_collect}[a.cmd](a)


if __name__ == "__main__":
    main()

import re, sys, json, html
src = open(sys.argv[1], encoding='utf-8').read()
start = src.index('m-title5-m">지점안내'); end = src.index('/contents/shpgInfo', start)
seg = src[start:end]
tokens = re.finditer(r'class="__left[^"]*">([^<]+)<|class="__tit[^"]*">([^<]+)<|href="/store/main\?cstrCd=(\d+)">([^<]+)<', seg)
stores = []; left = tit = None
for m in tokens:
    if m.group(1): left = m.group(1).strip(); tit = None
    elif m.group(2): tit = m.group(2).strip()
    else: stores.append({'cstrCd': m.group(3), 'name': html.unescape(m.group(4).strip()), 'type': left, 'subtype': tit})
json.dump(stores, open(sys.argv[2], 'w'), ensure_ascii=False, indent=1)
print(len(stores), len({s['cstrCd'] for s in stores}))
for s in stores: print(s['cstrCd'], s['type'], s['subtype'] or '', s['name'], sep='\t')

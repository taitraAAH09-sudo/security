# -*- coding: utf-8 -*-
"""
攤位圖選股台（bstock）雲端資料：把 etfdata/x/ 的行情與法人搬進 Firebase 的 kawei/days。

為什麼要這支：
  18:03 的 update_stock_x.py 已經把全市場收盤＋法人買賣超抓進 etfdata/x/YYYY-MM-DD.json，
  但攤位圖選股台讀的是 Firebase 的 kawei/days（本來只有「法人卡位選股台」開著網頁時才會寫）。
  這支只做格式轉換與上傳，不重新抓任何行情，所以又快又不會被證交所擋。

寫出去的格式（跟網頁 loadCloud() 讀的一模一樣）：
  kawei/days/YYYYMMDD = {"px": {代號: {"c": 收盤, "v": 成交股數, "n": 名稱}},
                         "ins": {代號: {"f": 外資買賣超, "t": 投信買賣超}}}
  名稱 n 只放在最新那天（網頁也只從最新那天取名稱），其他天不放，省下載量。
只用 Python 內建模組。
"""
import json, os, re, sys, time
import urllib.request, urllib.error

ROOT = os.path.join('etfdata', 'x')
FB = os.environ.get('BSTOCK_FB') or 'https://security-9481e-default-rtdb.asia-southeast1.firebasedatabase.app'
AUTH = os.environ.get('BSTOCK_FB_SECRET') or ''     # 規則需要驗證時才設
TECH_DAYS = 65        # 網頁算均線要 65 天
INST_DAYS = 35        # 法人只看近 30 天，多留 5 天緩衝
REDO_LAST = 3         # 最近幾天一定重傳（當天盤後資料可能被補齊）
PRUNE_KEEP = 0        # >0 才會刪掉 Firebase 上更舊的日子；預設不刪，免得動到別的工具的資料
STOCK = re.compile(r'^[1-9]\d{3}$')


def fb_url(path):
    q = ('?auth=' + AUTH) if AUTH else ''
    return f"{FB.rstrip('/')}/{path}.json{q}"


def fb(path, method='GET', data=None, timeout=60):
    body = None if data is None else json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    req = urllib.request.Request(fb_url(path), data=body, method=method,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'ignore') or 'null')


def day_payload(rec, names, with_names):
    """etfdata/x 的一天 → kawei/days 的一天"""
    px, ins = {}, {}
    for key in ('T', 'O'):                       # 上市、上櫃行情
        for code, v in (rec.get(key) or {}).items():
            if not STOCK.match(code) or not isinstance(v, list) or len(v) < 5:
                continue
            close, vol = v[3], v[4]
            if close is None:
                continue
            o = {'c': close, 'v': vol}
            if with_names and names.get(code):
                o['n'] = names[code]
            px[code] = o
    for key in ('I', 'J'):                       # 上市、上櫃法人
        for code, v in (rec.get(key) or {}).items():
            if not STOCK.match(code) or not isinstance(v, list) or len(v) < 2:
                continue
            f, t = v[0] or 0, v[1] or 0
            if f or t:
                ins[code] = {'f': f, 't': t}
    return {'px': px, 'ins': ins}


def main():
    if not os.path.isdir(ROOT):
        print(f'{ROOT} 不存在，先跑過「盤後篩選台」那一步才會有資料', flush=True)
        return
    names = {}
    try:
        names = json.load(open(os.path.join(ROOT, 'index.json'), encoding='utf-8')).get('names', {})
    except Exception as e:
        print(f'讀不到 index.json 的名稱對照（{e}），這次不帶名稱', flush=True)

    files = sorted(f[:-5] for f in os.listdir(ROOT) if re.match(r'\d{4}-\d{2}-\d{2}\.json$', f))
    days = files[-TECH_DAYS:]
    if not days:
        print('etfdata/x 裡沒有任何交易日檔案', flush=True)
        return
    newest = days[-1]
    print(f'本機有 {len(files)} 天，這次處理最近 {len(days)} 天（{days[0]} ～ {newest}）', flush=True)

    try:
        have = fb('kawei/days?shallow=true') or {}
    except Exception as e:
        print(f'讀不到 Firebase 現有日期（{e}），當成全部都要傳', flush=True)
        have = {}

    redo = set(days[-REDO_LAST:])
    todo = [d for d in days if d.replace('-', '') not in have or d in redo]
    print(f'Firebase 已有 {len(have)} 天，這次要傳 {len(todo)} 天', flush=True)

    ok = fail = 0
    for d in todo:
        d8 = d.replace('-', '')
        try:
            rec = json.load(open(os.path.join(ROOT, d + '.json'), encoding='utf-8'))
        except Exception as e:
            print(f'  {d} 讀檔失敗：{e}', flush=True)
            fail += 1
            continue
        keep_ins = d >= days[max(0, len(days) - INST_DAYS)]
        payload = day_payload(rec, names, with_names=(d == newest))
        if not keep_ins:
            payload['ins'] = {}
        if not payload['px']:
            print(f'  {d} 沒有行情，跳過', flush=True)
            continue
        try:
            fb(f'kawei/days/{d8}', 'PUT', payload)
            ok += 1
            print(f'  ✓ {d} 行情 {len(payload["px"])} 檔、法人 {len(payload["ins"])} 檔', flush=True)
        except urllib.error.HTTPError as e:
            fail += 1
            print(f'  ✗ {d} 上傳失敗 HTTP {e.code}：{e.read().decode("utf-8", "ignore")[:120]}', flush=True)
        except Exception as e:
            fail += 1
            print(f'  ✗ {d} 上傳失敗：{type(e).__name__} {e}', flush=True)
        time.sleep(0.2)

    if PRUNE_KEEP > 0:
        old = sorted(k for k in have if re.match(r'^\d{8}$', k))[:-PRUNE_KEEP]
        for k in old:
            try:
                fb(f'kawei/days/{k}', 'DELETE')
                print(f'  － 刪掉舊的 {k}', flush=True)
            except Exception:
                pass

    print(f'小結：上傳成功 {ok} 天、失敗 {fail} 天，最新一天 {newest}', flush=True)
    if ok == 0 and todo:
        print('::warning::一天都沒傳成功，攤位圖選股台會讀到舊資料。看上面的 HTTP 狀態碼。', flush=True)


if __name__ == '__main__':
    main()

# -*- coding: utf-8 -*-
"""
ETF 成分強弱台：每天收盤後把「全市場收盤價」存到 repo（給 GitHub Actions 跑）
- etfdata/index.json   加權指數＋可用的交易日清單（每天覆寫，很小）
- etfdata/names.json   代號→名稱（每天覆寫）
- etfdata/d/YYYY-MM-DD.json   那一天上市(T)＋上櫃(O)全部股票/ETF 的 [收盤, 官方漲跌]
  每天只新增一個小檔（約 40KB），舊的不改，repo 不會越長越肥；超過 KEEP 天的自動刪掉
網頁直接讀這些檔（同一個網站），換電腦也不用重抓。只用 Python 內建模組。
"""
import json, os, re, sys, time, html
import urllib.request
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
ROOT = 'etfdata'
DDIR = os.path.join(ROOT, 'd')
KEEP = 330            # 保留幾個交易日（網頁上限 320，多留一點）
GAP = 2.2             # 證交所／櫃買每次請求間隔秒數，太快會被擋
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
      'Accept': 'application/json,text/plain,*/*', 'Accept-Language': 'zh-TW,zh;q=0.9'}
_last = [0.0]


def get_json(url, tries=2):
    last = None
    for k in range(tries):
        wait = GAP - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
                return json.loads(r.read().decode('utf-8', 'ignore'))
        except Exception as e:  # noqa
            last = e
            time.sleep(3)
    raise last


def num(v):
    if v is None:
        return None
    s = re.sub(r'<[^>]*>', '', str(v)).replace(',', '').strip()
    try:
        x = float(s)
        return x if x == x else None
    except ValueError:
        return None


def clean(s):
    return html.unescape(re.sub(r'<[^>]*>', '', str(s))).strip()


# ---------- 加權指數＋交易日（FMTQIK，一個月一次） ----------
def months_back(n):
    now = datetime.now(TPE)
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append(f'{y}{m:02d}')
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def fetch_index(old_rows):
    have = {r[0][:7].replace('-', '') for r in old_rows}
    rows = {r[0]: r[1] for r in old_rows}
    months = months_back(17)
    for ym in months:
        if ym in have and ym not in months[-2:]:   # 舊月份抓過就不再抓；最近兩個月每次刷新
            continue
        try:
            j = get_json(f'https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ym}01&response=json')
        except Exception as e:  # noqa
            print(f'加權指數 {ym} 抓不到：{e}', file=sys.stderr)
            continue
        f = j.get('fields') or []
        fi = next((i for i, x in enumerate(f) if '加權股價指數' in x), -1)
        if fi < 0 or not j.get('data'):
            continue
        for r in j['data']:
            y, m, d = str(r[0]).strip().split('/')
            v = num(r[fi])
            if v:
                rows[f'{int(y) + 1911}-{m.zfill(2)}-{d.zfill(2)}'] = v
    return sorted([[d, v] for d, v in rows.items()])


# ---------- 每日全市場收盤 ----------
def parse_twse(j):
    F = D = None
    for t in (j.get('tables') or []):
        f = t.get('fields') or []
        if '證券代號' in f and any('收盤價' in x for x in f):
            F, D = f, t.get('data')
            break
    if not F:
        for i in range(12, -1, -1):
            f = j.get(f'fields{i}')
            if f and '證券代號' in f and any('收盤價' in x for x in f):
                F, D = f, j.get(f'data{i}')
                break
    if not F or not D:
        return None, {}
    iC, iN = F.index('證券代號'), F.index('證券名稱')
    iP = next(i for i, x in enumerate(F) if '收盤價' in x)
    iS = next((i for i, x in enumerate(F) if re.search(r'漲跌\((\+/-|±)\)', x)), -1)
    iD = next((i for i, x in enumerate(F) if '漲跌價差' in x), -1)
    px, nm = {}, {}
    for r in D:
        code = str(r[iC]).strip()
        c = num(r[iP])
        if c is None:
            continue
        dv = num(r[iD]) if iD >= 0 else None
        if dv is not None and iS >= 0 and '-' in str(r[iS]):
            dv = -abs(dv)
        px[code] = [c, dv]
        nm[code] = clean(r[iN])
    return px, nm


def parse_tpex(j):
    rows, F = None, None
    if isinstance(j, list):
        rows = j
    elif j.get('tables'):
        F, rows = j['tables'][0].get('fields'), j['tables'][0].get('data')
    else:
        rows = j.get('aaData') or j.get('data')
    if not rows:
        return None, {}
    px, nm = {}, {}
    if isinstance(rows[0], dict):
        for r in rows:
            code = str(r.get('SecuritiesCompanyCode') or r.get('Code') or '').strip()
            c = num(r.get('Close'))
            if code and c is not None:
                px[code] = [c, num(r.get('Change'))]
                nm[code] = clean(r.get('CompanyName') or '')
    else:
        iC, iN, iP, iS = 0, 1, 2, 3
        if F:
            iC = next((i for i, x in enumerate(F) if re.search('代號|代碼', x)), 0)
            iN = next((i for i, x in enumerate(F) if '名稱' in x), 1)
            iP = next((i for i, x in enumerate(F) if '收盤' in x), 2)
            iS = next((i for i, x in enumerate(F) if x.strip() == '漲跌'), 3)
        for r in rows:
            code = str(r[iC]).strip()
            c = num(r[iP])
            if code and c is not None:
                px[code] = [c, num(r[iS])]
                nm[code] = clean(r[iN])
    return px, nm


DOWN = {'T': 0, 'O': 0}   # 連續失敗次數；櫃買連續失敗就整次不再試，避免每天都卡住


def fetch_day(date):
    d8 = date.replace('-', '')
    T, nm = None, {}
    try:
        j = get_json(f'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d8}&type=ALLBUT0999&response=json')
        if not j.get('stat') or 'OK' in str(j.get('stat')).upper():
            T, nm = parse_twse(j)
        DOWN['T'] = 0 if T else DOWN['T'] + 1
    except Exception as e:  # noqa
        DOWN['T'] += 1
        print(f'{date} 證交所失敗：{e}', flush=True)
    O, nm2 = None, {}
    if DOWN['O'] < 3:
        try:
            O, nm2 = parse_tpex(get_json('https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date='
                                         + date.replace('-', '%2F') + '&response=json'))
            DOWN['O'] = 0 if O else DOWN['O'] + 1
        except Exception as e:  # noqa
            DOWN['O'] += 1
            print(f'{date} 櫃買失敗：{e}', flush=True)
        if DOWN['O'] == 3:
            print('⚠ 櫃買中心連續 3 天抓不到，這次先只抓上市（上櫃之後的排程會再補）', flush=True)
    nm.update(nm2)
    return T, O, nm


def main():
    os.makedirs(DDIR, exist_ok=True)
    idx_path = os.path.join(ROOT, 'index.json')
    old = {}
    if os.path.exists(idx_path):
        try:
            old = json.load(open(idx_path, encoding='utf-8'))
        except Exception:
            old = {}
    rows = fetch_index(old.get('rows', []))
    if len(rows) < 20:
        print('加權指數抓不到，這次不更新', file=sys.stderr)
        return
    days = [r[0] for r in rows][-KEEP:]

    names = {}
    np_ = os.path.join(ROOT, 'names.json')
    if os.path.exists(np_):
        try:
            names = json.load(open(np_, encoding='utf-8'))
        except Exception:
            names = {}

    have = {f[:-5] for f in os.listdir(DDIR) if f.endswith('.json')}
    recent = set(days[-10:])
    todo = []
    for d in days:
        if d not in have:
            todo.append(d)
        elif d in recent:   # 最近 10 天：之前櫃買沒抓到的再補一次
            try:
                if json.load(open(os.path.join(DDIR, d + '.json'), encoding='utf-8')).get('O') is None:
                    todo.append(d)
            except Exception:
                todo.append(d)
    print(f'交易日 {len(days)} 天，這次要抓 {len(todo)} 天（第一次會比較久）', flush=True)

    MAX_PER_RUN = 200   # 一次最多補 200 天，剩下的下一次排程接著補（不會卡到超時）
    todo = todo[-MAX_PER_RUN:] if len(todo) > MAX_PER_RUN else todo
    n_ok = 0
    t0 = time.time()
    for i, d in enumerate(todo):
        if DOWN['T'] >= 5:
            print('⚠ 證交所連續 5 天抓不到，這次先停，已抓到的會存起來', flush=True)
            break
        if time.time() - t0 > 40 * 60:
            print('⏱ 已經跑 40 分鐘，先存起來，剩下的下一次排程接著補', flush=True)
            break
        T, O, nm = fetch_day(d)
        if not T:
            continue
        names.update(nm)
        json.dump({'T': T, 'O': O}, open(os.path.join(DDIR, d + '.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, separators=(',', ':'))
        n_ok += 1
        if (i + 1) % 10 == 0:
            print(f'  {i + 1}/{len(todo)}（{time.time() - t0:.0f} 秒）', flush=True)

    keep = set(days)
    for f in os.listdir(DDIR):
        if f.endswith('.json') and f[:-5] not in keep:
            os.remove(os.path.join(DDIR, f))
    avail = sorted(f[:-5] for f in os.listdir(DDIR) if f.endswith('.json'))
    json.dump({'updated': datetime.now(TPE).isoformat(timespec='minutes'), 'rows': rows[-(KEEP + 30):], 'days': avail},
              open(idx_path, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    json.dump(names, open(np_, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(f'完成：新抓 {n_ok} 天，雲端共有 {len(avail)} 個交易日')


if __name__ == '__main__':
    main()

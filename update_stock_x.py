# -*- coding: utf-8 -*-
"""
盤後篩選台：每天收盤後把「完整行情＋法人買賣超」存到 repo（給 GitHub Actions 跑）
每個交易日一個小檔 etfdata/x/YYYY-MM-DD.json：
  T  上市  {代號: [開, 高, 低, 收, 成交股數, 官方漲跌(帶正負)]}
  O  上櫃  {代號: [開, 高, 低, 收, 成交股數, 漲跌]}
  I  上市法人（證交所 T86） {代號: [外資買賣超股數, 投信買賣超股數]}
  J  上櫃法人（櫃買三大法人） {代號: [外資買賣超股數, 投信買賣超股數]}
  X  大盤與各類股指數那張表（原樣保留欄位，只留需要的列）
etfdata/x/index.json：有哪些日子、代號→名稱、最後更新時間
只收一般股票（4 位數代號），權證、ETF 都不收，檔案小很多。網頁讀這些檔就不必自己連證交所。
"""
import json, os, re, sys, time, html
import urllib.request
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
ROOT = os.path.join('etfdata', 'x')
KEEP = 160            # 盤後篩選台最多用 145 天，多留一點
GAP = 2.2
RUN_LIMIT = 40 * 60   # 一次最多跑 40 分鐘，沒補完下次接著補
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
      'Accept': 'application/json,text/plain,*/*', 'Accept-Language': 'zh-TW,zh;q=0.9'}
STOCK = re.compile(r'^[1-9]\d{3}$')
_last = [0.0]
DOWN = {'T': 0, 'O': 0, 'I': 0, 'J': 0}


def get_json(url, tries=2):
    last = None
    for _ in range(tries):
        w = GAP - (time.time() - _last[0])
        if w > 0:
            time.sleep(w)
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


def bare(f):
    return re.sub(r'\s', '', re.sub(r'[（(][^）)]*[)）]', '', str(f)))


def r2(x):
    return None if x is None else (int(x) if float(x).is_integer() else round(x, 2))


# ---------- 上市行情＋指數（MI_INDEX） ----------
def twse_quotes(d8):
    j = get_json(f'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d8}&type=ALLBUT0999&response=json')
    if j.get('stat') and 'OK' not in str(j.get('stat')).upper():
        return None, None, {}
    tables = j.get('tables') or [{'fields': j.get(f'fields{i}'), 'data': j.get(f'data{i}')} for i in range(13) if j.get(f'fields{i}')]
    F = D = None
    idx_tables = []
    for t in tables:
        f = t.get('fields') or []
        if '證券代號' in f and any('收盤價' in x for x in f):
            F, D = f, t.get('data') or []
        elif any('指數' in str(x) for x in f):
            rows = [r for r in (t.get('data') or []) if re.search(r'類指數$|發行量加權股價指數', clean(r[0]) if r else '')]
            if rows:
                idx_tables.append({'title': t.get('title', ''), 'fields': f, 'data': rows})
    if not F:
        return None, None, {}
    i = {k: F.index(k) for k in ('證券代號', '證券名稱')}
    iV = next(k for k, x in enumerate(F) if '成交股數' in x)
    iO = next(k for k, x in enumerate(F) if '開盤價' in x)
    iH = next(k for k, x in enumerate(F) if '最高價' in x)
    iL = next(k for k, x in enumerate(F) if '最低價' in x)
    iP = next(k for k, x in enumerate(F) if '收盤價' in x)
    iS = next((k for k, x in enumerate(F) if re.search(r'漲跌\((\+/-|±)\)', x)), -1)
    iD = next((k for k, x in enumerate(F) if '漲跌價差' in x), -1)
    out, names = {}, {}
    for r in D:
        code = str(r[i['證券代號']]).strip()
        if not STOCK.match(code):
            continue
        c = num(r[iP])
        if c is None:
            continue
        dv = num(r[iD]) if iD >= 0 else None
        if dv is not None and iS >= 0 and '-' in str(r[iS]):
            dv = -abs(dv)
        out[code] = [r2(num(r[iO])), r2(num(r[iH])), r2(num(r[iL])), r2(c), int(num(r[iV]) or 0), r2(dv)]
        names[code] = clean(r[i['證券名稱']])
    return out, idx_tables, names


# ---------- 上櫃行情 ----------
def tpex_quotes(date):
    j = get_json('https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date=' + date.replace('-', '%2F') + '&response=json')
    t = (j.get('tables') or [{}])[0]
    F, rows = t.get('fields') or [], t.get('data') or []
    if not F or not rows:
        return None, {}
    fi = lambda pat: next((k for k, x in enumerate(F) if re.search(pat, x)), -1)
    iC, iN, iP, iO, iH, iL, iV = fi('代號|代碼'), fi('名稱'), fi('收盤'), fi('開盤'), fi('最高'), fi('最低'), fi('成交股數')
    iS = next((k for k, x in enumerate(F) if x.strip() == '漲跌'), -1)
    out, names = {}, {}
    for r in rows:
        code = str(r[iC]).strip()
        if not STOCK.match(code):
            continue
        c = num(r[iP])
        if c is None:
            continue
        out[code] = [r2(num(r[iO])), r2(num(r[iH])), r2(num(r[iL])), r2(c), int(num(r[iV]) or 0), r2(num(r[iS]) if iS >= 0 else None)]
        names[code] = clean(r[iN])
    return out, names


# ---------- 上市法人（T86） ----------
def twse_inst(d8):
    j = get_json(f'https://www.twse.com.tw/rwd/zh/fund/T86?date={d8}&selectType=ALLBUT0999&response=json')
    F, D = j.get('fields') or [], j.get('data') or []
    if not F or not D:
        return None
    iC = F.index('證券代號')
    iF = next((k for k, x in enumerate(F) if re.fullmatch(r'(外陸資|外資)買賣超股數', bare(x))), -1)
    if iF < 0:
        iF = next((k for k, x in enumerate(F) if '買賣超股數' in x and '外' in x and '自營商' not in bare(x)), -1)
    iI = next((k for k, x in enumerate(F) if re.fullmatch(r'投信買賣超股數', bare(x))), -1)
    out = {}
    for r in D:
        code = str(r[iC]).strip()
        if STOCK.match(code):
            out[code] = [int(num(r[iF]) or 0) if iF >= 0 else 0, int(num(r[iI]) or 0) if iI >= 0 else 0]
    return out


def real(m):
    """法人資料是不是真的有數字（全部是 0 代表沒抓對，不能當成有資料）"""
    return bool(m) and any(v[0] or v[1] for v in m.values())


# ---------- 上櫃法人 ----------
def tpex_inst(date):
    y, m, dd = date.split('-')
    out = {}
    try:   # 新版網站
        j = get_json(f'https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={y}%2F{m}%2F{dd}&response=json')
        t = (j.get('tables') or [{}])[0]
        F, rows = t.get('fields') or [], t.get('data') or []
        if F and rows:
            iC = next(k for k, x in enumerate(F) if re.search('代號|代碼', x))
            iF = next((k for k, x in enumerate(F) if re.search('外資', x) and re.search('買賣超', x) and '自營商' not in bare(x)), -1)
            iI = next((k for k, x in enumerate(F) if re.search('投信', x) and re.search('買賣超', x)), -1)
            # 12/23 修：新版網站的標題分兩層，欄位只剩「買進股數、賣出股數、買賣超股數」重複好幾組，
            # 用名稱找不到外資與投信，以前就一律填 0（160 天全是 0）。改用固定位置：
            # 2-4 外資、5-7 外資自營、8-10 外資合計、11-13 投信。位置對不對用「買－賣＝買賣超」驗算。
            if iF < 0 or iI < 0:
                chk = [r for r in rows if len(r) > 13 and STOCK.match(str(r[iC]).strip())]
                good = sum(1 for r in chk if all((num(r[a]) or 0) - (num(r[a + 1]) or 0) == (num(r[a + 2]) or 0) for a in (2, 8, 11)))
                if not chk or good < len(chk) * 0.95:
                    raise ValueError(f'欄位位置對不上（{good}/{len(chk)}）：{F[:16]}')
                iF, iI = 4, 13
            for r in rows:
                code = str(r[iC]).strip()
                if STOCK.match(code):
                    out[code] = [int(num(r[iF]) or 0), int(num(r[iI]) or 0)]
            if real(out):
                return out
            out = {}
    except Exception as e:  # noqa
        print(f'  {date} 櫃買法人（新版）失敗：{e}', flush=True)
    # 舊版網站：欄位固定 [代號,名稱, 外資(不含自營)買,賣,買賣超, 外資自營 買,賣,超, 外資合計 買,賣,超, 投信 買,賣,超, …]
    roc = f'{int(y) - 1911}/{m}/{dd}'
    j = get_json(f'https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&se=EW&t=D&d={roc}&o=json')
    for r in (j.get('aaData') or j.get('data') or []):
        code = str(r[0]).strip()
        if STOCK.match(code) and len(r) > 13:
            out[code] = [int(num(r[4]) or 0), int(num(r[13]) or 0)]
    return out if real(out) else None


def main():
    os.makedirs(ROOT, exist_ok=True)
    ip = os.path.join(ROOT, 'index.json')
    meta = {}
    if os.path.exists(ip):
        try:
            meta = json.load(open(ip, encoding='utf-8'))
        except Exception:
            meta = {}
    names = meta.get('names', {})

    # 交易日清單：直接沿用台股收盤那支程式已經抓好的加權指數日期
    days = []
    try:
        days = [r[0] for r in json.load(open(os.path.join('etfdata', 'index.json'), encoding='utf-8'))['rows']]
    except Exception:
        pass
    today = datetime.now(TPE).strftime('%Y-%m-%d')
    if today not in days and datetime.now(TPE).weekday() < 5:
        days.append(today)   # 今天的指數清單可能還沒更新，先試試看
    days = sorted(set(days))[-KEEP:]

    have = {f[:-5] for f in os.listdir(ROOT) if re.match(r'\d{4}-\d{2}-\d{2}\.json$', f)}
    recent = set(days[-5:])
    zero_j = set()
    for d in have:
        try:
            if not real(json.load(open(os.path.join(ROOT, d + '.json'), encoding='utf-8')).get('J')):
                zero_j.add(d)
        except Exception:
            pass
    todo = []
    for d in reversed(days):   # 先補最近的
        if d not in have:
            todo.append(d)
        elif d in zero_j:      # 上櫃法人全是 0 的舊檔，補一次
            todo.append(d)
        elif d in recent:      # 最近幾天：缺上櫃或法人的再補一次
            try:
                x = json.load(open(os.path.join(ROOT, d + '.json'), encoding='utf-8'))
                if not x.get('O') or not x.get('I') or not x.get('J'):
                    todo.append(d)
            except Exception:
                todo.append(d)
    print(f'交易日 {len(days)} 天，這次要抓 {len(todo)} 天', flush=True)

    t0, n_ok, fixed = time.time(), 0, set()
    for k, d in enumerate(todo):
        if time.time() - t0 > RUN_LIMIT:
            print('⏱ 已跑 40 分鐘，先存起來，剩下的下次接著補', flush=True)
            break
        if DOWN['T'] >= 5:
            print('⚠ 證交所連續 5 天抓不到，這次先停', flush=True)
            break
        p = os.path.join(ROOT, d + '.json')
        old = {}
        if os.path.exists(p):
            try:
                old = json.load(open(p, encoding='utf-8'))
            except Exception:
                old = {}
        d8 = d.replace('-', '')
        rec = dict(old)
        if not real(rec.get('J')):
            rec.pop('J', None)
        only_j = bool(old.get('T') and old.get('O') and old.get('I')) and 'J' not in rec   # 只缺上櫃法人就不用重抓其他的
        if only_j and DOWN['J'] >= 3:
            continue
        try:
            T, X, nm = (None, None, {}) if only_j else twse_quotes(d8)
            if only_j:
                pass
            elif T:
                rec['T'], rec['X'] = T, X
                names.update(nm)
                DOWN['T'] = 0
            else:
                DOWN['T'] += 1
        except Exception as e:  # noqa
            DOWN['T'] += 1
            print(f'  {d} 上市行情失敗：{e}', flush=True)
        if not rec.get('T'):
            continue
        if not rec.get('O') and DOWN['O'] < 3:
            try:
                O, nm = tpex_quotes(d)
                if O:
                    rec['O'] = O
                    names.update(nm)
                    DOWN['O'] = 0
                else:
                    DOWN['O'] += 1
            except Exception as e:  # noqa
                DOWN['O'] += 1
                print(f'  {d} 上櫃行情失敗：{e}', flush=True)
        if not rec.get('I') and DOWN['I'] < 3:
            try:
                I = twse_inst(d8)
                if I:
                    rec['I'] = I
                    DOWN['I'] = 0
                else:
                    DOWN['I'] += 1
            except Exception as e:  # noqa
                DOWN['I'] += 1
                print(f'  {d} 上市法人失敗：{e}', flush=True)
        if not rec.get('J') and DOWN['J'] < 3:
            try:
                J = tpex_inst(d)
                if J:
                    rec['J'] = J
                    if d in zero_j or d not in have:
                        fixed.add(d)
                    DOWN['J'] = 0
                else:
                    DOWN['J'] += 1
            except Exception as e:  # noqa
                DOWN['J'] += 1
                print(f'  {d} 上櫃法人失敗：{e}', flush=True)
        for key in ('O', 'I', 'J'):
            if DOWN[key] == 3:
                print(f'⚠ {"上櫃行情" if key == "O" else "上市法人" if key == "I" else "上櫃法人"}連續 3 天抓不到，這次先略過（之後的排程會補）', flush=True)
                DOWN[key] += 1
        json.dump(rec, open(p, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
        n_ok += 1
        if (k + 1) % 10 == 0:
            print(f'  {k + 1}/{len(todo)}（{time.time() - t0:.0f} 秒）', flush=True)

    keep = set(days)
    for f in os.listdir(ROOT):
        if re.match(r'\d{4}-\d{2}-\d{2}\.json$', f) and f[:-5] not in keep:
            os.remove(os.path.join(ROOT, f))
    jok = sum(1 for d in days if d in have and d not in zero_j) + len(fixed)
    avail = sorted(f[:-5] for f in os.listdir(ROOT) if re.match(r'\d{4}-\d{2}-\d{2}\.json$', f))
    json.dump({'updated': datetime.now(TPE).isoformat(timespec='minutes'), 'days': avail, 'names': names, 'jok': jok},
              open(ip, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(f'完成：這次存了 {n_ok} 天，雲端共有 {len(avail)} 個交易日', flush=True)


if __name__ == '__main__':
    main()

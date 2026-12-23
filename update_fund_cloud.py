# -*- coding: utf-8 -*-
"""
法人卡位選股台：每天自動抓「營收、財報、本益比、股本、外資持股」（給 GitHub Actions 跑）

瀏覽器抓不到證交所與櫃買的這幾支公開資料（對方沒開放網頁直接讀），
在 GitHub 上跑就沒有這個限制，所以不用代理。

寫出：
  funddata/fund.json  {at, data:{代號:{name,ind,mkt,rev,is,bs,val,co,foreignPct}}}
  funddata/hist.json  {期別:{代號:{gm,om,nm,eps,rv,gp,oi,ni}}}   每季累積，給三率三升用
  funddata/meta.json  {at, date, ok:{端點:筆數}, last_ok:{端點:時間}, fail:{端點:原因}}
  另外同步一份到 Firebase kawei/fund、kawei/hist（攤位圖選股台的營收、EPS 讀那裡）
哪一支抓失敗，就保留它上次的數字，不會清空。只用 Python 內建模組。
"""
import json, os, re, sys, time
import urllib.request
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
OUT = 'funddata'
FB = (os.environ.get('KAWEI_FB') or 'https://security-9481e-default-rtdb.asia-southeast1.firebasedatabase.app').rstrip('/')
AUTH = os.environ.get('BSTOCK_FB_SECRET') or ''
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
      'Accept': 'application/json,text/plain,*/*', 'Accept-Language': 'zh-TW,zh;q=0.9'}
STOCK = re.compile(r'^[1-9]\d{3}$')
TW, TP, RW = 'https://openapi.twse.com.tw/v1/', 'https://www.tpex.org.tw/openapi/v1/', 'https://www.twse.com.tw/rwd/zh/'
EPS = [   # (代號, 種類, 市場, 網址…依序試)
    ('rev_L', 'rev', '上市', TW + 'opendata/t187ap05_L'),
    ('rev_O', 'rev', '上櫃', TP + 'mopsfin_t187ap05_O'),
    ('is_L', 'is', '上市', TW + 'opendata/t187ap06_L_ci'),
    ('is_O', 'is', '上櫃', TP + 'mopsfin_t187ap06_O_ci'),
    ('bs_L', 'bs', '上市', TW + 'opendata/t187ap07_L_ci'),
    ('bs_O', 'bs', '上櫃', TP + 'mopsfin_t187ap07_O_ci'),
    ('val_L', 'val', '上市', RW + 'afterTrading/BWIBBU_d?date={D}&selectType=ALL&response=json', TW + 'exchangeReport/BWIBBU_ALL'),
    ('val_O', 'val', '上櫃', TP + 'tpex_mainboard_peratio_analysis'),
    ('co_L', 'co', '上市', TW + 'opendata/t187ap03_L'),
    ('co_O', 'co', '上櫃', TP + 'mopsfin_t187ap03_O'),
    ('shr_L', 'shr', '上市', RW + 'fund/MI_QFIIS?date={D}&selectType=ALLBUT0999&response=json'),
]
IND = {'01': '水泥工業', '02': '食品工業', '03': '塑膠工業', '04': '紡織纖維', '05': '電機機械', '06': '電器電纜', '08': '玻璃陶瓷',
       '09': '造紙工業', '10': '鋼鐵工業', '11': '橡膠工業', '12': '汽車工業', '14': '建材營造', '15': '航運業', '16': '觀光餐旅',
       '17': '金融保險', '18': '貿易百貨', '20': '其他業', '21': '化學工業', '22': '生技醫療業', '23': '油電燃氣業', '24': '半導體業',
       '25': '電腦及週邊設備業', '26': '光電業', '27': '通信網路業', '28': '電子零組件業', '29': '電子通路業', '30': '資訊服務業',
       '31': '其他電子業', '32': '文化創意業', '33': '農業科技業', '35': '綠能環保', '36': '數位雲端', '37': '運動休閒', '38': '居家生活'}


def http(url, data=None, method='GET', timeout=60):
    h = dict(UA)
    if data is not None:
        h = {'Content-Type': 'application/json'}
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout) as r:
        return r.read().decode('utf-8-sig', 'ignore')


def get_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            return json.loads(http(url))
        except Exception as e:  # noqa
            last = e
            time.sleep(4 * (i + 1))
    raise last


def K(row, *pats):
    keys = [(re.sub(r'\s', '', str(k)), k) for k in row]
    for p in pats:
        for flat, k in keys:
            if p in flat:
                return row[k]
    return None


def N(v):
    """各種寫法的數字。負號可能是半形、全形或括號；只剩符號代表沒有資料"""
    if v is None:
        return None
    s = re.sub(r'<[^>]*>|[,\s%]', '', str(v))
    if re.fullmatch(r'[-\u2010-\u2015\u2212\uFF0D]*', s) or s == 'N/A':
        return None
    m = re.fullmatch(r'\((.+)\)', s)
    if m:
        s = '-' + m.group(1).lstrip('-')
    s = re.sub(r'^[\u2010-\u2015\u2212\uFF0D]', '-', s)
    try:
        x = float(s)
    except ValueError:
        return None
    return None if x != x or abs(x) == float('inf') else x


def T(v):
    return '' if v is None else str(v).strip()


def pct(a, b):
    return None if a is None or not b else round(a / b * 100, 4)


def to_rows(j):
    if isinstance(j, list):
        return j
    out = []
    if isinstance(j, dict) and 'OK' in str(j.get('stat', 'OK')).upper():
        for t in j.get('tables') or [j]:
            f = t.get('fields') or []
            if any('證券代號' in str(x) or '公司代號' in str(x) for x in f):
                out += [dict(zip(map(str, f), r)) for r in t.get('data') or []]
    return out


def ingest(kind, mkt, rows, data):
    """把一支端點的內容寫進 data，回傳真的抓到數字的檔數"""
    n = 0
    for row in rows:
        code = re.sub(r'^="?|"$', '', T(K(row, '公司代號', '證券代號', 'SecuritiesCompanyCode', 'CompanyCode', 'Code')))
        if not STOCK.match(code):
            continue
        new, name, ind, hit = {}, T(K(row, '公司簡稱', '公司名稱', '證券名稱', 'CompanyName', 'Name')), '', False
        if kind == 'rev':
            ind = T(K(row, '產業別', 'Industry'))
            new['rev'] = {'period': T(K(row, '資料年月', 'DataYearMonth')), 'out': T(K(row, '出表日期', 'OutDate')),
                          'yoy': N(K(row, '去年同月增減')), 'mom': N(K(row, '上月比較增減')), 'cumYoY': N(K(row, '前期比較增減'))}
            hit = new['rev']['yoy'] is not None
        elif kind == 'is':
            rv, gp = N(K(row, '營業收入', 'OperatingRevenue')), N(K(row, '營業毛利', 'GrossProfit'))
            oi, ni = N(K(row, '營業利益', 'OperatingIncome')), N(K(row, '歸屬於母公司業主', '本期淨利', 'NetIncome'))
            yq = K(row, '年度_季度', '年度季度')
            per = T(yq) if yq else f"{T(K(row, '年度', 'Year'))}Q{T(K(row, '季別', '季度', 'Season'))}"
            new['is'] = {'period': '' if per == 'Q' else per, 'out': T(K(row, '出表日期', 'OutDate')), 'eps': N(K(row, '每股盈餘', 'EPS')),
                         'rv': rv, 'gp': gp, 'oi': oi, 'ni': ni, 'gm': pct(gp, rv), 'om': pct(oi, rv), 'nm': pct(ni, rv)}
            hit = new['is']['eps'] is not None
        elif kind == 'bs':
            new['bs'] = {'debt': pct(N(K(row, '負債總計', '負債總額', 'TotalLiabilities')), N(K(row, '資產總計', '資產總額', 'TotalAssets'))),
                         'cur': pct(N(K(row, '流動資產', 'CurrentAssets')), N(K(row, '流動負債', 'CurrentLiabilities'))),
                         'out': T(K(row, '出表日期', 'OutDate'))}
            hit = new['bs']['debt'] is not None
        elif kind == 'val':
            new['val'] = {'pe': N(K(row, 'PEratio', 'PERatio', 'PriceEarningRatio', '本益比')),
                          'pb': N(K(row, 'PBratio', 'PBRatio', 'PriceBookRatio', '股價淨值比', '淨值比')),
                          'dy': N(K(row, 'DividendYield', 'YieldRatio', '殖利率'))}
            hit = any(v is not None for v in new['val'].values())   # 虧損公司沒有本益比，但有淨值比
        elif kind == 'co':
            ind = T(K(row, '產業別', 'IndustryCode', 'Industry'))
            cap = N(K(row, '實收資本額', 'PaidInCapital', 'Paidin.Capital', 'CapitalStock'))
            m = re.search(r'[\d.]+', T(K(row, '普通股每股面額', 'ParValue')))
            par = float(m.group()) if m else 10.0
            if cap:
                new['co'] = {'cap': cap, 'par': par if par > 0 else 10.0}
                hit = True
        elif kind == 'shr':
            sh, fr = N(K(row, '發行股數', 'IssuedShares')), N(K(row, '全體外資及陸資持股比率', '外資及陸資持股比率', '持股比率'))
            if sh:
                new['co'] = {'shares': sh}
                hit = True
            if fr is not None:
                new['foreignPct'] = fr
        if not hit:
            continue
        n += 1
        d = data.setdefault(code, {'code': code, 'name': '', 'ind': '', 'mkt': mkt})
        d['mkt'] = mkt
        if name and not d.get('name'):
            d['name'] = name
        ind = IND.get(ind.zfill(2), ind) if ind.isdigit() else ind
        if ind and not ind.isdigit() and (kind == 'rev' or not d.get('ind')):
            d['ind'] = ind
        for k, v in new.items():
            d[k] = {**(d.get('co') or {}), **v} if k == 'co' else v
    return n


def load(p):
    try:
        return json.load(open(os.path.join(OUT, p), encoding='utf-8'))
    except Exception:
        return None


def save(p, o):
    json.dump(o, open(os.path.join(OUT, p), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))


def fb(path, body=None):
    u = f'{FB}/{path}.json' + (f'?auth={AUTH}' if AUTH else '')
    if body is None:
        return json.loads(http(u) or 'null')
    http(u, json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 'PUT', 120)


def main():
    os.makedirs(OUT, exist_ok=True)
    meta = load('meta.json') or {}
    try:
        day = json.load(open(os.path.join('etfdata', 'x', 'index.json'), encoding='utf-8'))['days'][-1]
    except Exception:
        day = datetime.now(TPE).strftime('%Y-%m-%d')
    age = (time.time() * 1000 - (meta.get('at') or 0)) / 3600e3
    manual = os.environ.get('EVENT') in ('workflow_dispatch', 'push')
    # 每小時排一次，但有新的交易日、或超過 20 小時才真的抓；上次有失敗的 3 小時後再試
    if not manual and not (meta.get('date', '') < day or age >= 20 or (meta.get('fail') and age >= 3)):
        print(f'已是最新（{meta.get("date")}，{age:.0f} 小時前），這次不用抓')
        return 0

    base, fb_ok = load('fund.json'), True
    if not base:
        try:
            base = fb('kawei/fund')
            print('第一次執行：以 Firebase 現有的基本面當底')
        except Exception as e:  # noqa
            fb_ok = False       # 不知道雲端原本有什麼，這次就不要覆蓋它
            print('Firebase 讀不到，從零開始：', e)
    data = {c: v for c, v in ((base or {}).get('data') or {}).items() if STOCK.match(c) and isinstance(v, dict)}

    now = datetime.now(TPE).isoformat(timespec='minutes')
    ok, fail, last_ok = {}, {}, dict(meta.get('last_ok') or {})
    for ep in EPS:
        eid, kind, mkt, urls = ep[0], ep[1], ep[2], ep[3:]
        err = ''
        for u in urls:
            try:
                rows = to_rows(get_json(u.replace('{D}', day.replace('-', ''))))
                n = ingest(kind, mkt, rows, data)
                if n:
                    ok[eid], last_ok[eid] = n, now
                    print(f'  ✓ {eid} {n} 檔', flush=True)
                    break
                err = f'收到 {len(rows)} 筆，但沒有抓到數字。欄位：{list(rows[0])[:8] if rows else "無"}'
            except Exception as e:  # noqa
                err = f'{type(e).__name__} {e}'
        if eid not in ok:
            fail[eid] = err[:200]
            print(f'  ✗ {eid} {err}', flush=True)
        time.sleep(2)

    if not ok:
        print('::error::全部都抓不到，保留原本的資料')
        return 1

    hist = load('hist.json')
    if hist is None:
        try:
            hist = fb('kawei/hist') or {}
        except Exception:
            hist = {}
    for c, d in data.items():
        i = d.get('is') or {}
        if i.get('period') and any(i.get(k) is not None for k in ('gm', 'om', 'nm')):
            hist.setdefault(i['period'], {})[c] = {k: i.get(k) for k in ('gm', 'om', 'nm', 'eps', 'rv', 'gp', 'oi', 'ni')}
    at = int(time.time() * 1000)
    save('fund.json', {'at': at, 'data': data})
    save('hist.json', hist)
    save('meta.json', {'at': at, 'date': day, 'ok': ok, 'fail': fail, 'last_ok': last_ok, 'url': os.environ.get('RUN_URL', '')})
    try:
        if not fb_ok:
            raise RuntimeError('一開始就讀不到，為了不蓋掉舊資料，這次不寫')
        fb('kawei/fund', {'at': at, 'data': data})
        fb('kawei/hist', hist)
        print('  ✓ 已同步到 Firebase')
    except Exception as e:  # noqa
        print('::warning::Firebase 沒寫成功（網頁讀的是 GitHub 檔案，不受影響）：', e)
    print(f'完成：{len(data)} 檔，成功 {len(ok)} 支、失敗 {len(fail)} 支')
    return 0


if __name__ == '__main__':
    sys.exit(main())

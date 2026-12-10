# -*- coding: utf-8 -*-
"""
ETF 成分強弱台：美股七巨頭資料（給 GitHub Actions 跑）
- 股價：Yahoo Finance（還原權息），抓不到改用 Stooq
- 季報：美國證管會 SEC 官方財報資料庫（companyfacts），營收／淨利／EPS
  第四季公司通常不單獨公布，用「全年 − 前三季」推算
輸出 etfdata/us/mag7.json（約 100KB，每天覆寫）。只用 Python 內建模組。
"""
import json, os, sys, time, csv, io, gzip, zlib
import urllib.request, urllib.parse
from datetime import datetime, date, timezone, timedelta

TPE = timezone(timedelta(hours=8))
OUT = os.path.join('etfdata', 'us', 'mag7.json')
KEEP_DAYS = 520

COS = [  # 代號, 中文名, SEC CIK
    ('AAPL', '蘋果', 320193), ('MSFT', '微軟', 789019), ('NVDA', '輝達', 1045810),
    ('GOOGL', 'Alphabet（Google）', 1652044), ('AMZN', '亞馬遜', 1018724),
    ('META', 'Meta', 1326801), ('TSLA', '特斯拉', 1318605),
]
# 只抓股價、不抓季報的母公司（給「台灣供應鏈」那張圖用）：代號, 中文名, Yahoo 代號, Stooq 代號, 市場
EXTRA = [('MU', '美光', 'MU', 'mu.us', 'US'), ('MURATA', '村田製作所', '6981.T', '6981.jp', 'JP')]
IDX = [('SPX', 'S&P 500', '^GSPC', '^spx'), ('NDX', '那斯達克綜合', '^IXIC', '^ndq'), ('SOX', '費城半導體', '^SOX', '^sox')]

UA_WEB = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'}
# SEC 規定 User-Agent 要寫「名稱 聯絡信箱」；可在 repo 的 Settings → Secrets → Actions 設 SEC_UA 換成自己的
UA_SEC = {'User-Agent': os.environ.get('SEC_UA') or 'TAITRA ETF Desk taitraaah09-sudo@users.noreply.github.com',
          'Accept-Encoding': 'gzip', 'Accept': 'application/json'}
UA_SEC2 = {**UA_WEB, 'Accept-Encoding': 'gzip', 'Accept': 'application/json'}   # 第一種被擋時改用


def get(url, headers, tries=2, timeout=60):
    '''SEC 的 companyfacts 原始檔有十幾 MB，所以逾時要夠長，而且要讓它壓縮傳輸。
       urllib 不會自動解壓，收到 gzip 要自己解。'''
    last = None
    for _ in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                raw = r.read()
                enc = (r.headers.get('Content-Encoding') or '').lower()
            if enc == 'gzip':
                raw = gzip.decompress(raw)
            elif enc == 'deflate':
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            return raw.decode('utf-8', 'ignore')
        except Exception as e:  # noqa
            last = e
            code = getattr(e, 'code', None)
            print(f'    取得失敗{f"（HTTP {code}）" if code else ""}：{type(e).__name__} {e}', flush=True)
            time.sleep(3)
    raise last


def get_sec(url):
    '''SEC：先用正式的 User-Agent，被擋（403）再換瀏覽器的試一次'''
    short = url.split('/')[-1]
    try:
        t = get(url, UA_SEC)
        print(f'  SEC {short} 取得 {len(t)/1024:.0f} KB', flush=True)
        return t
    except Exception as e:  # noqa
        code = getattr(e, 'code', None)
        print(f'  SEC {short} 第一次失敗{f"（HTTP {code}）" if code else ""}：{type(e).__name__} {e}；換瀏覽器 UA 再試', flush=True)
        time.sleep(5)
        t = get(url, UA_SEC2)
        print(f'  SEC {short} 第二次取得 {len(t)/1024:.0f} KB', flush=True)
        return t


NQ_HDR = {**UA_WEB, 'Accept': 'application/json, text/plain, */*', 'Origin': 'https://www.nasdaq.com', 'Referer': 'https://www.nasdaq.com/'}


def nasdaq_past(sym):
    '''備援：Nasdaq 的「最近 4 季財報公布日」'''
    try:
        j = json.loads(get(f'https://api.nasdaq.com/api/company/{sym}/earnings-surprise', NQ_HDR))
        rows = (((j.get('data') or {}).get('earningsSurpriseTable') or {}).get('rows')) or []
        out = []
        for r in rows:
            m, dd, y = (r.get('dateReported') or '').split('/') if (r.get('dateReported') or '').count('/') == 2 else (None, None, None)
            if y:
                out.append(date(int(y), int(m), int(dd)).isoformat())
        return sorted(set(out))
    except Exception as e:  # noqa
        print(f'  Nasdaq {sym} 歷次公布日抓不到：{e}', flush=True)
        return []


def yahoo_fin(sym):
    '''備援：Yahoo 的季營收／淨利／EPS（大約最近 5～6 季）'''
    types = 'quarterlyTotalRevenue,quarterlyNetIncome,quarterlyDilutedEPS'
    p2 = int(time.time())
    for host in ('query2', 'query1'):
        try:
            j = json.loads(get(f'https://{host}.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}'
                               f'?symbol={sym}&type={types}&period1=1500000000&period2={p2}', UA_WEB))
            by = {}
            for r in (j.get('timeseries') or {}).get('result') or []:
                t = ((r.get('meta') or {}).get('type') or [''])[0]
                for x in r.get(t) or []:
                    if not x or not x.get('asOfDate'):
                        continue
                    v = (x.get('reportedValue') or {}).get('raw')
                    k = {'quarterlyTotalRevenue': 'rev', 'quarterlyNetIncome': 'ni', 'quarterlyDilutedEPS': 'eps'}.get(t)
                    if k and v is not None:
                        by.setdefault(x['asOfDate'], {})[k] = round(v, 2) if k == 'eps' else v
            out = [{'end': e, 'rev': v.get('rev'), 'ni': v.get('ni'), 'eps': v.get('eps')} for e, v in sorted(by.items()) if v.get('rev')]
            if out:
                return out
        except Exception as e:  # noqa
            print(f'  Yahoo {sym} 季報失敗：{e}', flush=True)
    return []


def merge_fin(old, new):
    '''把新抓到的季別併進舊的，季末日差 10 天內視為同一季；保留最近 12 季'''
    allq = list(old or [])
    for q in new or []:
        same = [o for o in allq if abs((d(o['end']) - d(q['end'])).days) <= 10]
        if same:
            same[0].update({k: v for k, v in q.items() if v is not None and k != 'end'})
        else:
            allq.append(dict(q))
    return sorted(allq, key=lambda x: x['end'])[-12:]


# ---------- 股價 ----------
def yahoo(sym):
    for host in ('query1', 'query2'):
        try:
            j = json.loads(get(f'https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=2y&interval=1d', UA_WEB))
            r = j['chart']['result'][0]
            ts = r['timestamp']
            # 用交易所自己的時區換日期（日股用美東時間會變成前一天）
            tz = timezone(timedelta(seconds=int((r.get('meta') or {}).get('gmtoffset', -18000))))
            adj = ((r['indicators'].get('adjclose') or [{}])[0] or {}).get('adjclose') or r['indicators']['quote'][0]['close']
            out = {}
            for t, v in zip(ts, adj):
                if v is not None:
                    out[datetime.fromtimestamp(t, tz).strftime('%Y-%m-%d')] = round(v, 4)
            if len(out) > 50:
                return out
        except Exception as e:  # noqa
            print(f'  Yahoo {sym} 失敗：{e}', flush=True)
    return None


def stooq(sym):
    try:
        txt = get(f'https://stooq.com/q/d/l/?s={sym}&i=d', UA_WEB)
        rows = list(csv.DictReader(io.StringIO(txt)))
        out = {r['Date']: round(float(r['Close']), 4) for r in rows if r.get('Close') not in (None, '', 'null')}
        return out if len(out) > 50 else None
    except Exception as e:  # noqa
        print(f'  Stooq {sym} 失敗：{e}', flush=True)
        return None


# ---------- 季報（SEC companyfacts） ----------
REV_TAGS = ['RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet',
            'RevenueFromContractWithCustomerIncludingAssessedTax']


def d(s):
    return date.fromisoformat(s)


def quarterly(facts):
    """facts: SEC 的 [{start,end,val,filed,...}]；回傳 {季末日: 單季數字}，第四季用全年減前三季"""
    by = {}
    for f in facts:
        if 'start' not in f or 'end' not in f:
            continue
        k = (f['start'], f['end'])
        if k not in by or f.get('filed', '') > by[k].get('filed', ''):
            by[k] = f
    q, ann = {}, []
    for (s, e), f in by.items():
        n = (d(e) - d(s)).days
        if 80 <= n <= 100:
            q[e] = (s, f['val'])
        elif 350 <= n <= 380:
            ann.append((s, e, f['val']))
    for s, e, v in sorted(ann):
        if e in q:
            continue
        inside = [(qs, qv) for qe, (qs, qv) in q.items() if d(qs) >= d(s) - timedelta(days=7) and d(qe) < d(e)]
        if len(inside) == 3:
            last_end = max(qe for qe, (qs, qv) in q.items() if d(qs) >= d(s) - timedelta(days=7) and d(qe) < d(e))
            q[e] = ((d(last_end) + timedelta(days=1)).isoformat(), v - sum(x[1] for x in inside))
    return {e: v for e, (_, v) in q.items()}


def sec_fin(cik):
    j = json.loads(get_sec(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json'))
    g = j.get('facts', {}).get('us-gaap', {})
    rev = {}
    for tag in REV_TAGS:   # 公司換過會計科目名稱，依序補齊
        if tag in g:
            for e, v in quarterly(g[tag]['units'].get('USD', [])).items():
                rev.setdefault(e, v)
    ni = quarterly(g.get('NetIncomeLoss', {}).get('units', {}).get('USD', []))
    eps = quarterly(g.get('EarningsPerShareDiluted', {}).get('units', {}).get('USD/shares', []))
    ends = sorted(rev)[-12:]
    return [{'end': e, 'rev': rev.get(e), 'ni': ni.get(e), 'eps': round(eps[e], 2) if e in eps else None} for e in ends]


# ---------- 財報公布日 ----------
def sec_releases(cik):
    '''公司每次公布財報都要向 SEC 申報 8-K（Item 2.02），從這裡拿歷次公布日'''
    j = json.loads(get_sec(f'https://data.sec.gov/submissions/CIK{cik:010d}.json'))
    r = j.get('filings', {}).get('recent', {})
    out = []
    for form, fd, items in zip(r.get('form', []), r.get('filingDate', []), r.get('items', [])):
        if form == '8-K' and '2.02' in str(items):
            out.append(fd)
    return sorted(set(out))


MON = {m: i + 1 for i, m in enumerate(['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'])}


def nasdaq_date(sym):
    '''Nasdaq 的「下次財報日」（可能是公司已公告，也可能是 Nasdaq 預估）'''
    try:
        j = json.loads(get(f'https://api.nasdaq.com/api/analyst/{sym}/earnings-date', NQ_HDR, tries=3))
        txt = json.dumps(j.get('data') or {}, ensure_ascii=False)
        import re
        m = re.search(r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2}), (\d{4})', txt)
        if m:
            return date(int(m.group(3)), MON[m.group(1)], int(m.group(2))).isoformat()
    except Exception as e:  # noqa
        print(f'  Nasdaq {sym} 財報日抓不到：{e}', flush=True)
    return None


def estimate_next(rel, today):
    '''用去年同一季的公布日 + 364 天（同一個星期幾）推估下一次'''
    if not rel:
        return None
    last = d(rel[-1])
    guess = last + timedelta(days=91)
    near = [d(x) for x in rel if abs((d(x) - (guess - timedelta(days=364))).days) <= 25]
    nxt = (near[-1] + timedelta(days=364)) if near else guess
    if nxt <= last:
        nxt = guess
    return nxt.isoformat()


def main():
    old = {}
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding='utf-8'))
        except Exception:
            old = {}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)

    series, names = {}, {}
    for code, name, ysym, ssym in IDX:
        series[code] = yahoo(ysym) or stooq(ssym)
        names[code] = name
        time.sleep(1)
    for code, name, _ in COS:
        series[code] = yahoo(code) or stooq(code.lower() + '.us')
        names[code] = name
        print(f'{code} 股價 {len(series[code] or {})} 天', flush=True)
        time.sleep(1)

    for code, name, ysym, ssym, _ in EXTRA:
        series[code] = yahoo(ysym) or stooq(ssym)
        names[code] = name
        print(f'{code} 股價 {len(series[code] or {})} 天', flush=True)
        time.sleep(1)

    base = series.get('SPX') or next((v for v in series.values() if v), None)
    if not base:
        print('股價全部抓不到，這次不更新股價', flush=True)
        dates, px = old.get('dates', []), old.get('px', {})
    else:
        dates = sorted(base)[-KEEP_DAYS:]
        px = {}
        for code, s in series.items():
            if s:
                px[code] = [s.get(x) for x in dates]
            elif code in old.get('px', {}):   # 這檔這次抓不到：沿用舊的
                om = dict(zip(old.get('dates', []), old['px'][code]))
                px[code] = [om.get(x) for x in dates]

    fin = {}
    for code, name, cik in COS:
        prev = (old.get('fin') or {}).get(code) or []
        got, src = [], ''
        try:
            got, src = sec_fin(cik), 'SEC'
        except Exception as e:  # noqa
            print(f'{code} SEC 季報抓不到：{e}', flush=True)
        if not got:
            got, src = yahoo_fin(code), 'Yahoo'
        fin[code] = merge_fin(prev, got) if src == 'Yahoo' else (got or prev)
        last = fin[code][-1] if fin[code] else {}
        print(f'{code} 季報 {len(fin[code])} 季（{src or "沿用舊的"}），最新 {last.get("end")} 營收 {last.get("rev")}', flush=True)
        time.sleep(0.5)

    today = datetime.now(TPE).date()
    earn = {}
    for code, name, cik in COS:
        e = {'last': None, 'next': None, 'src': None, 'hist': []}
        pe = (old.get('earn') or {}).get(code) or {}
        rel = []
        try:
            rel = sec_releases(cik)
        except Exception as ex:  # noqa
            print(f'{code} SEC 公布紀錄抓不到：{ex}', flush=True)
        if not rel:
            rel = nasdaq_past(code)
        rel = sorted(set(rel) | set(pe.get('hist') or []))   # 跟以前存的合併，越存越完整
        if rel:
            e['hist'] = rel[-8:]
            e['last'] = rel[-1]
            e['next'] = estimate_next(rel, today)
            e['src'] = '預估'
        elif pe:
            e = dict(pe)
        nd = nasdaq_date(code)
        if nd and (not e.get('last') or nd > e['last']):
            e['next'], e['src'] = nd, 'Nasdaq'
        earn[code] = e
        print(f'{code} 上次公布 {e.get("last")}，下次 {e.get("next")}（{e.get("src")}）', flush=True)
        time.sleep(0.5)

    ok_fin = sum(1 for v in fin.values() if v)
    ok_earn = sum(1 for v in earn.values() if v.get('last') or v.get('next'))
    print(f'小結：季報 {ok_fin}/{len(COS)} 家有資料、財報日 {ok_earn}/{len(COS)} 家有資料', flush=True)
    if ok_fin == 0:
        print('::warning::七家季報全部是空的，網頁上「季報」那兩塊會是空白。看上面每一家的失敗原因。', flush=True)

    data = {'updated': datetime.now(TPE).isoformat(timespec='minutes'), 'names': names,
            'cos': [c for c, _, _ in COS], 'idx': [c for c, *_ in IDX],
            'extra': [c for c, *_ in EXTRA], 'mkt': {c: m for c, *_, m in EXTRA}, 'dates': dates, 'px': px, 'fin': fin, 'earn': earn}
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(f'完成：{len(dates)} 個交易日、{len(px)} 條線、{len(fin)} 家季報；{os.path.getsize(OUT) / 1024:.0f} KB', flush=True)


if __name__ == '__main__':
    main()

# -*- coding: utf-8 -*-
"""
ETF 成分強弱台：每天自動抓「全部上市 ETF」的成分股（給 GitHub Actions 跑）
1. 從證交所拿今天所有上市 ETF 的代號與名稱（MI_INDEX type=0099P）
2. 逐檔到 MoneyDJ 抓成分與權重；只保留台股成分（債券、海外 ETF 自動略過）
3. 跟上一份比對，有新增／剔除就記到 changes（網頁會跳黃色提示）
4. 寫出 etf_holdings.json；抓失敗的那檔沿用舊資料，不會把檔案寫壞
股價不在這裡抓——網頁會直接連證交所。只用 Python 內建模組。
"""
import json, os, re, sys, time, html
import urllib.request
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
OUT = 'etf_holdings.json'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
      'Accept-Language': 'zh-TW,zh;q=0.9'}


def get(url, tries=2):
    last = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
                raw = r.read()
            for enc in ('utf-8', 'big5', 'cp950'):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    pass
            return raw.decode('utf-8', 'ignore')
        except Exception as e:  # noqa
            last = e
            time.sleep(3)
    raise last


def strip_tags(s):
    return html.unescape(re.sub(r'<[^>]+>', ' ', s)).replace('\xa0', ' ').strip()


def list_etfs():
    """證交所 ETF 每日行情：往回找最近一個有資料的交易日"""
    now = datetime.now(TPE)
    for back in range(0, 10):
        d = (now - timedelta(days=back)).strftime('%Y%m%d')
        try:
            j = json.loads(get(f'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d}&type=0099P&response=json'))
        except Exception:
            continue
        tables = j.get('tables') or []
        for t in tables:
            f = t.get('fields') or []
            if '證券代號' in f and t.get('data'):
                ic, iname = f.index('證券代號'), f.index('證券名稱')
                out = [(str(r[ic]).strip(), strip_tags(str(r[iname]))) for r in t['data']]
                out = [(c, n) for c, n in out if re.fullmatch(r'\d{4,6}[A-Z]?', c) and not c.endswith(('B', 'U', 'K', 'R', 'L'))]
                if out:
                    print(f'證交所 {d}：上市 ETF {len(out)} 檔（已略過債券／槓桿反向／期貨型）')
                    return out
        time.sleep(1.5)
    return []


def parse_holdings(page):
    out, seen = [], set()
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S | re.I):
        tds = re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S | re.I)
        if len(tds) < 2:
            continue
        ci, m = -1, None
        for i, td in enumerate(tds):
            # 只認文字裡的「名稱(代號.TW)」；不看連結網址，免得把側欄熱門 ETF、期貨、海外股當成分股
            m = re.search(r'\((\d{4,6}[A-Z]?)\.(TWO|TW)\)', strip_tags(td))
            if m:
                ci = i
                break
        if ci < 0:
            continue
        code, mkt = m.group(1), m.group(2)
        if code in seen:
            continue
        w = None
        for td in tds[ci + 1:]:
            t = re.sub(r'[,\s%]', '', strip_tags(td))
            if re.fullmatch(r'\d+(\.\d+)?', t):
                x = float(t)
                if 0 < x <= 100:
                    w = x
                    break
        if w is None:
            continue
        name = re.sub(r'\(?\d{4,6}[A-Z]?\.TWO?\)?', '', strip_tags(tds[ci])).replace('*', '').strip() or code
        if name == code:
            continue
        seen.add(code)
        out.append([code, name, round(w, 2), mkt])
    m = re.search(r'資料日期[：:\s]*(\d{4}/\d{1,2}/\d{1,2})', page)
    return out, (m.group(1) if m else '')


def main():
    prev = {}
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT, encoding='utf-8')).get('etfs', {})
        except Exception:
            prev = {}

    etfs = list_etfs()
    # 額外指定的（例如上櫃 ETF），寫在 etf_list.txt
    if os.path.exists('etf_list.txt'):
        have = {c for c, _ in etfs}
        for line in open('etf_list.txt', encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#'):
                p = line.split(None, 1)
                if p[0].upper() not in have:
                    etfs.append((p[0].upper(), p[1] if len(p) > 1 else p[0]))
    if not etfs:  # 證交所也抓不到：至少把舊名單重跑一次
        etfs = [(c, e.get('name', c)) for c, e in prev.items()]
    print(f'這次要檢查 {len(etfs)} 檔 ETF')

    today = datetime.now(TPE).strftime('%Y-%m-%d')
    out, n_ok, n_skip, n_fail, n_chg = {}, 0, 0, 0, 0
    fails, t0 = 0, time.time()
    for i, (code, name) in enumerate(etfs):
        old = prev.get(code)
        if fails >= 6:
            print('⚠ MoneyDJ 連續 6 檔抓不到，這次先停（沿用舊資料）', flush=True)
            if old:
                out[code] = old
            continue
        if (i + 1) % 25 == 0:
            print(f'  成分股 {i + 1}/{len(etfs)}（{time.time() - t0:.0f} 秒）', flush=True)
        try:
            page = get(f'https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid={code}.TW')
            h, hdate = parse_holdings(page)
            total = sum(x[2] for x in h)
            if len(h) < 5 or total < 50:
                n_skip += 1   # 沒有台股成分（債券、海外、商品型）或表格殘缺
                if old:
                    out[code] = old
                continue
            changes = list((old or {}).get('changes', []))
            if old and old.get('h'):
                o = {x[0]: x[1] for x in old['h']}
                n = {x[0]: x[1] for x in h}
                added = [[c, n[c]] for c in n if c not in o]
                removed = [[c, o[c]] for c in o if c not in n]
                if added or removed:
                    changes.insert(0, {'date': hdate or today, 'added': added, 'removed': removed})
                    n_chg += 1
                    print(f'  ⚠ {code} 換股：新增 {[a[1] for a in added]} 剔除 {[r[1] for r in removed]}')
            out[code] = {'name': name, 'date': hdate, 'h': h, 'changes': changes[:12], 'ok': today}
            n_ok += 1
            fails = 0
        except Exception as e:  # noqa
            n_fail += 1
            fails += 1
            print(f'{code} 抓失敗：{e}', flush=True)
            if old:
                out[code] = old
        time.sleep(1.5)  # 對 MoneyDJ 客氣一點

    # 這次名單裡沒出現、但舊檔有的（例如暫時查不到），保留
    for c, e in prev.items():
        out.setdefault(c, e)

    if n_ok == 0 and prev:
        print('這次一檔都沒抓到，保留舊檔不覆蓋', file=sys.stderr)
        return
    data = {'updated': datetime.now(TPE).isoformat(timespec='minutes'), 'count': len(out), 'etfs': out}
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(f'完成：成功 {n_ok}、略過（非台股成分）{n_skip}、失敗 {n_fail}、換股 {n_chg} 檔；'
          f'檔案 {os.path.getsize(OUT) / 1024:.0f} KB')


if __name__ == '__main__':
    main()

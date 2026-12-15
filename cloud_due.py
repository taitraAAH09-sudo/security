# -*- coding: utf-8 -*-
"""
排程規劃器：看現有資料的日期，決定這一輪哪幾項「該跑」。

為什麼需要這支：
GitHub 的 schedule 不保證準時。原本四個 cron 各自對應一個步驟，用
`github.event.schedule == '3 23 * * 1-5'` 判斷該做哪件事。只要那一班被延遲或吞掉，
那件事今天就完全不會做——實測 12/10 早上四次排程全是前一天的班次遲到 12～15 小時，
07:03 的美股那班根本沒被派送，結果資料停在 12/08。

改法：每小時都排，但做不做事由「資料是不是已經最新」決定，而不是由哪個 cron 觸發。
這支只讀檔、不連網，幾百毫秒就跑完，把結果寫進 GITHUB_OUTPUT 給各步驟的 if 用。

輸出（true/false）：market / holdings / stockx / mag7，另外 any=有沒有任何一項要跑。
"""
import json, os, sys
from datetime import datetime, timedelta, timezone

TPE = timezone(timedelta(hours=8))
ET = timezone(timedelta(hours=-5))   # 美東標準時間；夏令時差一小時，這裡只用來抓日期，誤差無妨


def jload(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def prev_weekday(d):
    while d.weekday() >= 5:      # 5=六 6=日
        d -= timedelta(days=1)
    return d


def tw_expected():
    """台股最近一個應該收好盤的交易日（台北 16:00 後才算當天）。不處理國定假日。"""
    now = datetime.now(TPE)
    d = now.date() if now.hour >= 16 else (now - timedelta(days=1)).date()
    return prev_weekday(d).isoformat()


def us_expected():
    """美股最近一個應該收好盤的交易日（美東 16:30 後才算當天）。不處理美國假日。"""
    now = datetime.now(ET)
    d = now.date() if (now.hour > 16 or (now.hour == 16 and now.minute >= 30)) else (now - timedelta(days=1)).date()
    return prev_weekday(d).isoformat()


def main():
    only = (os.environ.get('ONLY') or '').strip()
    manual = (os.environ.get('EVENT') or '') == 'workflow_dispatch'

    tw, us = tw_expected(), us_expected()

    # ── 台股收盤＋加權指數 → etfdata/index.json 裡的交易日清單
    idx = jload(os.path.join('etfdata', 'index.json')) or {}
    days = idx.get('dates') or idx.get('days') or []
    market_have = days[-1] if isinstance(days, list) and days else ''

    # ── 盤後篩選台 → etfdata/x/index.json
    xi = jload(os.path.join('etfdata', 'x', 'index.json')) or {}
    xd = xi.get('dates') or xi.get('days') or []
    stockx_have = xd[-1] if isinstance(xd, list) and xd else ''

    # ── 美股七巨頭 → etfdata/us/mag7.json
    m7 = jload(os.path.join('etfdata', 'us', 'mag7.json')) or {}
    md = m7.get('dates') or []
    mag7_have = md[-1] if isinstance(md, list) and md else ''

    # ── ETF 成分股 → etf_holdings.json。成分股變動慢，一天一次就夠
    # 12/15 修：以前看「檔案修改時間」，但 GitHub 每次 checkout 都把檔案時間設成「現在」，
    # 所以永遠判成剛更新、永遠跳過（成分股卡在 12/10）。改看檔案裡寫的 updated。
    age_h = 1e9
    try:
        hu = (jload('etf_holdings.json') or {}).get('updated') or ''
        t = datetime.fromisoformat(hu)
        if t.tzinfo is None:
            t = t.replace(tzinfo=TPE)
        age_h = (datetime.now(TPE) - t).total_seconds() / 3600
    except Exception:
        pass

    due = {
        'market':   market_have < tw,
        'stockx':   stockx_have < tw,
        'mag7':     mag7_have < us,
        'holdings': age_h >= 20,
    }

    # 手動執行時照使用者選的來，不看資料新舊——按了就是要它跑
    if manual:
        pick = {'全部': None, '台股收盤': 'market', '盤後篩選台': 'stockx',
                '美股七巨頭': 'mag7', 'ETF成分股': 'holdings'}.get(only, None)
        due = {k: (pick is None or k == pick) for k in due}

    print(f'台股最近應有 {tw}｜美股最近應有 {us}')
    print(f'  台股收盤   現有 {market_have or "（無）"}  → {"要跑" if due["market"] else "已最新，跳過"}')
    print(f'  盤後篩選台 現有 {stockx_have or "（無）"}  → {"要跑" if due["stockx"] else "已最新，跳過"}')
    print(f'  美股七巨頭 現有 {mag7_have or "（無）"}  → {"要跑" if due["mag7"] else "已最新，跳過"}')
    print(f'  ETF 成分股 距上次 {age_h:.0f} 小時        → {"要跑" if due["holdings"] else "還新，跳過"}')
    if manual:
        print(f'（手動執行，only={only or "全部"}，不看資料新舊）')

    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            for k, v in due.items():
                f.write(f'{k}={"true" if v else "false"}\n')
            f.write(f'any={"true" if any(due.values()) else "false"}\n')


if __name__ == '__main__':
    sys.exit(main())

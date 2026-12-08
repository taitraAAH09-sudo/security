# -*- coding: utf-8 -*-
"""
雲端資料健康紀錄：每次排程跑完寫一筆到 etfdata/health.json（最多留 60 筆）
記錄：這次每個任務成功/失敗/沒跑、repo 大小、各類資料大小與最新日期。
監控頁 cloud-monitor.html 讀這個檔。只用 Python 內建模組。
"""
import json, os, urllib.request
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
OUT = os.path.join('etfdata', 'health.json')


def folder(path, pattern_json=True):
    n = size = 0
    if os.path.isdir(path):
        for f in os.listdir(path):
            p = os.path.join(path, f)
            if os.path.isfile(p) and (not pattern_json or f.endswith('.json')):
                n += 1
                size += os.path.getsize(p)
    return n, size


def last_day(path):
    try:
        fs = sorted(f[:-5] for f in os.listdir(path) if f[:4].isdigit() and f.endswith('.json'))
        return fs[-1] if fs else None
    except Exception:
        return None


def tree_size():
    t = 0
    for root, dirs, files in os.walk('.'):
        if '.git' in root.split(os.sep):
            continue
        for f in files:
            try:
                t += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return t


def main():
    old = {}
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding='utf-8'))
        except Exception:
            old = {}
    repo_kb = None
    try:   # GitHub 回報的整個 repo 大小（含歷史紀錄），單位 KB
        req = urllib.request.Request(f'https://api.github.com/repos/{os.environ.get("GITHUB_REPOSITORY", "")}',
                                     headers={'User-Agent': 'etf-bot', 'Authorization': f'Bearer {os.environ.get("GH_TOKEN", "")}'})
        repo_kb = json.loads(urllib.request.urlopen(req, timeout=15).read()).get('size')
    except Exception as e:  # noqa
        print('repo 大小查不到：', e)

    nd, sd = folder(os.path.join('etfdata', 'd'))
    nx, sx = folder(os.path.join('etfdata', 'x'))
    nu, su = folder(os.path.join('etfdata', 'us'))
    hold = os.path.getsize('etf_holdings.json') if os.path.exists('etf_holdings.json') else 0
    us_date = None
    try:
        us_date = json.load(open(os.path.join('etfdata', 'us', 'mag7.json'), encoding='utf-8'))['dates'][-1]
    except Exception:
        pass
    hold_date = None
    try:
        hold_date = json.load(open('etf_holdings.json', encoding='utf-8')).get('updated')
    except Exception:
        pass

    st = {k: os.environ.get(v, '') or 'skipped' for k, v in
          (('market', 'R_MARKET'), ('holdings', 'R_HOLD'), ('stockx', 'R_STOCK'), ('mag7', 'R_MAG7'))}
    now = datetime.now(TPE).isoformat(timespec='minutes')
    run = {'t': now, 'trigger': os.environ.get('TRIGGER', ''), 'sched': os.environ.get('SCHED', ''),
           'url': os.environ.get('RUN_URL', ''), **st}
    last_ok = dict(old.get('last_ok', {}))
    for k, v in st.items():
        if v == 'success':
            last_ok[k] = now
    data = {
        'updated': now,
        'repo_kb': repo_kb,
        'tree_bytes': tree_size(),
        'parts': {
            'd': {'files': nd, 'bytes': sd, 'last': last_day(os.path.join('etfdata', 'd'))},
            'x': {'files': nx, 'bytes': sx, 'last': last_day(os.path.join('etfdata', 'x'))},
            'us': {'files': nu, 'bytes': su, 'last': us_date},
            'holdings': {'files': 1 if hold else 0, 'bytes': hold, 'last': hold_date},
        },
        'last_ok': last_ok,
        'runs': ([run] + old.get('runs', []))[:60],
    }
    os.makedirs('etfdata', exist_ok=True)
    json.dump(data, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(f'健康紀錄：repo {repo_kb} KB、這次 {st}')


if __name__ == '__main__':
    main()

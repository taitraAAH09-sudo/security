# -*- coding: utf-8 -*-
"""
川普點名台：雲端自動抓（給 GitHub Actions 跑，台北 00/04/08/12/16/20 點各一次）
做的事跟網頁上按「更新」一樣，只是在雲端跑，不用開網頁：
  1. 讀 Firebase 後台的 config（AI key）、themes（概念股對照表）、sources（新聞來源）、seen（判讀過的）
  2. 抓川普 Truth Social 存檔（trumpstruth.org RSS）＋ sources 裡的新聞 RSS
  3. 還沒判讀過、最近 3 天內的，照名額挑出來，用 AI 判讀（沒有 key 就用關鍵詞比對）
  4. 寫回 Firebase：calls/<id>、seen/<id>、lastRun、autoRun
雲端直接連網站，沒有瀏覽器 CORS 的問題，所以不用代理。
"""
import json, os, re, sys, time, html
import urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

FB = os.environ.get('FB_URL', 'https://presskit-96e01-default-rtdb.asia-southeast1.firebasedatabase.app').rstrip('/')
PATH = os.environ.get('FB_PATH', 'PRESS_KIT/trumpcalls/trumpcalls')
TPE = timezone(timedelta(hours=8))
DAYS = 3
QUOTA = {'川普': 15, '馬斯克': 8, '黃仁勳': 8}
PER_OFFICIAL = 3
MEDIA_CAP = 8
RUN_LIMIT = 25 * 60
LEADS = ['川普', '馬斯克', '黃仁勳']
FEED = 'https://www.trumpstruth.org/feed'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
      'Accept': '*/*', 'Accept-Language': 'en-US,en;q=0.9'}
T0 = time.time()


def log(*a):
    print(datetime.now(TPE).strftime('%H:%M:%S'), *a, flush=True)


def http(url, data=None, method=None, headers=None, timeout=25):
    h = dict(UA)
    if 'sec.gov' in url:   # SEC 規定要寫聯絡方式，不然回 403
        h['User-Agent'] = 'trumpcalls-bot taitraaah09@users.noreply.github.com'
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def fb_url(sub):
    # 貼文 id 會有空白、中文、問號，要編碼，不然網址會壞掉寫不進去
    return f"{FB}/{urllib.parse.quote(PATH)}/{urllib.parse.quote(sub, safe='/')}.json"


def fb_get(sub):
    try:
        return json.loads(http(fb_url(sub)))
    except Exception as e:
        log('Firebase 讀取失敗', sub, e)
        return None


def fb_put(sub, val):
    http(fb_url(sub), data=json.dumps(val, ensure_ascii=False).encode('utf-8'),
         method='PUT', headers={'Content-Type': 'application/json'})


def safe_key(s):
    # Firebase 的 key 不能有 . # $ [ ] / 和換行、控制字元
    s = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(s))
    return re.sub(r'[.#$\[\]/]', '_', s).strip()[:160]


def strip_html(s):
    s = re.sub(r'<br\s*/?>|</p>', '\n', str(s or ''), flags=re.I)
    s = html.unescape(re.sub(r'<[^>]+>', ' ', s))
    return re.sub(r'[ \t]{2,}', ' ', s).strip()


def ts_of(s):
    try:
        return int(parsedate_to_datetime(s).timestamp() * 1000)
    except Exception:
        try:
            return int(datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp() * 1000)
        except Exception:
            return int(time.time() * 1000)


def parse_rss(txt):
    txt = re.sub(r'<\?xml[^>]*\?>', '', txt).strip()
    try:
        root = ET.fromstring(txt)
    except ET.ParseError:
        return []
    out = []
    for it in root.iter():
        tag = it.tag.split('}')[-1]
        if tag not in ('item', 'entry'):
            continue
        g = {}
        for c in it:
            t = c.tag.split('}')[-1]
            if t == 'link' and c.get('href'):
                g['link'] = c.get('href')
            elif c.text and t not in g:
                g[t] = c.text
        text = strip_html(g.get('description') or g.get('encoded') or g.get('content') or g.get('summary') or g.get('title') or '')
        link = g.get('link', '')
        if len(text) < 2:
            continue
        out.append({'guid': g.get('guid') or link, 'link': link, 'text': text, 'title': strip_html(g.get('title', '')),
                    'ts': ts_of(g.get('pubDate') or g.get('updated') or g.get('published') or '')})
    return out


def looks_real(p):
    t = p['text']
    if len(re.findall(r'[一-鿿]', t)) >= 30:
        return True
    if p.get('kind') == 'news':
        return len(re.findall(r'[A-Za-z]{2,}', t)) >= 5
    return len(re.findall(r'[A-Za-z]{2,}', t)) >= 12


# ---------------- 抓取 ----------------
def fetch_trump():
    try:
        items = parse_rss(http(FEED))
    except Exception as e:
        log('Truth Social 存檔抓不到', e)
        return []
    out = []
    for x in items:
        m = re.search(r'/statuses/(\d+)', x['link'] + ' ' + str(x['guid']))
        sid = m.group(1) if m else None
        text = re.sub(r'https?://\S+', ' ', x['text']).strip()
        p = {'id': safe_key('ts' + sid if sid else x['guid'] or text[:50]),
             'link': x['link'] or ('https://www.trumpstruth.org/statuses/' + sid if sid else FEED),
             'text': text[:4000], 'ts': x['ts'], 'person': '川普', 'note': '本人發文', 'kind': 'archive', 'group': 'lead'}
        if looks_real(p):
            out.append(p)
    return out


def parse_sources(raw):
    out = []
    for line in str(raw or '').split('\n'):
        if re.match(r'^\s*#', line):
            continue
        f = [x.strip() for x in line.split('|')] + ['', '', '', '', '']
        person, kind, note, url, group = f[:5]
        if not person or not url:
            continue
        out.append({'person': person, 'kind': kind if kind in ('news', 'trades') else 'archive', 'note': note, 'url': url,
                    'group': group if group in ('lead', 'fed', 'gov') else ('lead' if person in LEADS else '')})
    return out


def fetch_news(src):
    try:
        items = parse_rss(http(src['url']))
    except Exception as e:
        log(' ', src['person'], '抓不到', e)
        return []
    out = []
    for x in items:
        t = x['title'] or x['text']
        m = re.match(r'^(.*)\s[-–—]\s([^-–—]{2,40})$', t)
        p = {'id': safe_key('gn-' + t[:70]) if 'news.google' in src['url'] else safe_key(x['guid'] or x['link'] or t[:50]),
             'link': x['link'], 'text': (m.group(1).strip() if m else t)[:4000], 'outlet': m.group(2).strip() if m else '',
             'ts': x['ts'], 'person': src['person'], 'note': src['note'], 'kind': 'news', 'group': src['group']}
        if looks_real(p):
            out.append(p)
    return out


def group_of(person, sources):
    if person in LEADS:
        return 'lead'
    for s in sources:
        if s['person'] == person and s['group']:
            return s['group']
    return ''


def pick_by_quota(fresh, sources):
    by = {}
    for p in fresh:
        by.setdefault(p['person'], []).append(p)
    lead, off, media = [], [], []
    for who, lst in by.items():
        g = group_of(who, sources)
        if g == 'lead':
            lead += lst[:QUOTA.get(who, 8)]
        elif g in ('fed', 'gov'):
            off += lst[:PER_OFFICIAL]
        else:
            media += lst
    media.sort(key=lambda p: -p['ts'])
    return lead + off + media[:MEDIA_CAP]


# ---------------- 對照表 ----------------
RATE_THEME = '利率政策 | Fed,FOMC,Federal Reserve,interest rate,interest rates,rate cut,rate cuts,rate hike,inflation,Treasury yields,聯準會,降息,升息,利率,通膨 | 2882 國泰金;2881 富邦金;2891 中信金;2886 兆豐金'


def parse_themes(raw):
    out = []
    for line in str(raw or '').split('\n'):
        f = [x.strip() for x in line.split('|')] + ['', '']
        name, kw = f[0], f[1]
        if not name or name.startswith('#'):
            continue
        out.append({'name': name, 'kw': [k.strip().lower() for k in kw.split(',') if k.strip()]})
    if not any(t['name'] == '利率政策' for t in out):
        out += parse_themes(RATE_THEME)
    return out


# ---------------- 關鍵詞判讀（沒有 AI key 時） ----------------
BULL = ["buy", "buying", "purchas", "order", "invest", "boost", "expand", "build", "bring back", "bringing back", "support", "subsid", "protect",
        "deal", "signed", "approv", "record", "increas", "grow", "growth", "tax cut", "cut taxes", "lower rate", "rate cut", "drill", "dominance",
        "winning", "leading", "encourag", "made in america", "reshor", "incentiv", "contract"]
BEAR = ["tariff", "ban ", "banning", "banned", "investigat", "sanction", "halt", "cancel", "terminat", "lawsuit", "sue ", "penalt", "price gouging",
        "too expensive", "rip off", "cut off", "restrict", "block", "disaster", "replac", "reduc", "cutting", "curb", "crack down", "phase out"]
BULL_ZH = "利多 看好 調升 上修 擴產 加碼 買超 增產 訂單 補助 簽約 受惠 大漲 回補 轉單 復甦 創高 新高 投資 加持 樂觀 放寬 解禁 減稅".split()
BEAR_ZH = "利空 看壞 調降 下修 減產 砍單 賣超 關稅 課稅 禁令 制裁 調查 罰款 停產 衰退 下跌 暴跌 虧損 裁員 限制 管制 停擺 違約 降評".split()


def stem_re(w):
    return re.compile(r'\b' + re.escape(w.strip()) + (r'\b' if w.endswith(' ') else r'\w*'), re.I)


BULL_RE, BEAR_RE = [stem_re(w) for w in BULL], [stem_re(w) for w in BEAR]
RATE_RE = re.compile(r'\b(Fed|FOMC|Federal Reserve|interest rates?|rate (?:cut|hike)s?|inflation|monetary policy|Treasury yields?)\b|聯準會|利率|降息|升息|通膨|貨幣政策', re.I)
HAWK_RE = re.compile(r'\b(rate hikes?|hike rates|rais\w* rates|higher for longer|restrictive|hold\w* rates (?:steady|unchanged)|keep\w* rates|no rush|premature|patient|tighten\w*|hawkish)\b|升息|鷹派|緊縮|不急於降息|縮表', re.I)
DOVE_RE = re.compile(r'\b(rate cuts?|cut\w* rates|lower\w* rates|easing|ease policy|dovish|accommodat\w*|support the economy|room to cut)\b|降息|鴿派|寬鬆|就業轉弱', re.I)
NEG_CUT = re.compile(r'\b(?:no rush|premature|not (?:yet )?ready|too early|hold off|wait\w*|patient|in no hurry)\b[^.]{0,30}?\b(?:cut|cuts|cutting|eas\w*)\b|降息言之過早|不急於降息', re.I)


def tone_of(t):
    if not RATE_RE.search(t):
        return ''
    if NEG_CUT.search(t):
        return 'hawk'
    h, d = bool(HAWK_RE.search(t)), bool(DOVE_RE.search(t))
    return 'hawk' if h and not d else 'dove' if d and not h else ''


def score(t):
    up = sum(1 for r in BULL_RE if r.search(t)) + sum(1 for w in BULL_ZH if w in t)
    dn = sum(1 for r in BEAR_RE if r.search(t)) + sum(1 for w in BEAR_ZH if w in t)
    return up, dn


def stance_of(sent, whole):
    up, dn = score(sent)
    if up == dn:
        a, b = score(whole)
        up += a
        dn += b
    return 'bull' if up > dn else 'bear' if dn > up else 'neutral'


def sentences(t):
    return [x.strip() for x in re.split(r'(?<=[.!?。！？；])\s*|\n+', t) if len(x.strip()) > (6 if re.search(r'[一-鿿]', x) else 10)]


def base_call(p, cid):
    return {'id': safe_key(cid), 'postId': p['id'], 'ts': p['ts'], 'link': p['link'], 'person': p['person'], 'note': p.get('note', ''),
            'outlet': p.get('outlet', ''), 'group': p.get('group', ''), 'auto': True}


def local_analyze(p, themes):
    sents = sentences(p['text'])
    made, used = [], set()
    for t in themes:
        for kw in t['kw']:
            if len(kw) < 2:
                continue
            zh = re.search(r'[一-鿿]', kw)
            kre = None if zh else re.compile(r'\b' + re.escape(kw) + (r'\w*' if len(kw) > 3 else '') + r'\b', re.I)
            hit = next((s for s in sents if (kw in s if zh else kre.search(s))), None)
            if not hit:
                continue
            if t['name'] in used:
                break
            used.add(t['name'])
            c = base_call(p, p['id'] + '-' + t['name'])
            c.update({'target': t['name'], 'targetEn': kw, 'kind': '', 'stance': stance_of(hit, p['text']), 'quote': hit[:280], 'zh': '',
                      'why': '', 'theme': t['name'], 'related': [], 'local': True,
                      'tone': tone_of(hit + ' ' + p['text']) if t['name'] == '利率政策' else ''})
            made.append(c)
            break
    tone = tone_of(p['text'])
    if tone and not any(c['theme'] == '利率政策' for c in made):
        hit = next((s for s in sents if RATE_RE.search(s)), sents[0] if sents else p['text'])
        c = base_call(p, p['id'] + '-rate')
        c.update({'target': '利率路線', 'targetEn': 'rates', 'kind': '政策', 'stance': 'bull' if tone == 'dove' else 'bear', 'quote': hit[:280],
                  'zh': '', 'why': '偏向降息或寬鬆，對股市、成長股偏多。' if tone == 'dove' else '偏向利率維持高檔或緊縮，對股市、成長股偏空。',
                  'theme': '利率政策', 'related': [], 'local': True, 'tone': tone})
        made.append(c)
    return made


# ---------------- AI 判讀（跟網頁用同一套提示） ----------------
def news_prompt(text, p, themes):
    who, role = p['person'], p.get('note', '')
    return f"""You read one news item (headline, summary or speech excerpt). It was collected because it concerns {who}{' (' + role + ')' if role else ''}. Pull out only things a market watcher could act on.

ITEM:
<<<
{text[:4000]}
>>>

A "call" is a concrete named target that this person said, announced or did something about: a company, a product, a commodity, an industry or technology, a policy (tariffs, export controls, subsidies, interest rates), or a country/trade partner where goods or money move. A headline that only mentions the person with no tradable content gives an empty array — that is normal.

For each call give:
- "target": the thing, in Traditional Chinese, short.
- "targetEn": the same in English.
- "kind": one of 公司 / 原物料 / 產業 / 政策 / 國家.
- "stance": "bull" if it means more demand, spending, protection, subsidy, orders or easier money for that target; "bear" for tariffs, restrictions, price pressure, investigation, cancellation or tighter money; "neutral" when no direction.
- "tone": only when the item is about interest rates, inflation or monetary policy: "hawk" if it leans to higher-for-longer, hikes, holding, worry about inflation or balance-sheet shrinking; "dove" if it leans to cuts, easing, worry about jobs or growth. Otherwise "". For rate items use target 利率路線, kind 政策, theme 利率政策, and stance bull for dove, bear for hawk.
- "quote": the exact sentence from the item, verbatim, max 40 words.
- "zh": that sentence in natural Traditional Chinese, Taiwan usage.
- "why": one short Traditional Chinese sentence on why this is 多 or 空.
- "related": up to 4 US tickers or sector names. [] if none. No Taiwan stock codes.
- "theme": the single best match copied exactly from this list, or "":
{' / '.join(t['name'] for t in themes)}

Return JSON only, no prose, no code fences:
{{"calls":[{{"target":"","targetEn":"","kind":"","stance":"bull|bear|neutral","tone":"","quote":"","zh":"","why":"","related":[],"theme":""}}]}}"""


def trump_prompt(text, themes):
    return f"""You read one Truth Social post by Donald Trump (the text may be a video transcript or an image description) and pull out only the things he NAMES that a market watcher could act on.

POST:
<<<
{text[:4000]}
>>>

A "call" is a concrete named target: a company (Boeing, Nvidia), a commodity or material (magnets, rare earths, copper, potash, oil), an industry or technology (drones, shipbuilding, semiconductors, nuclear), a named product or programme, or a country/trade partner where he states a policy that moves goods or money.

NOT calls: attacks on media or individuals, election endorsements, poll numbers, legal complaints, self-praise, general patriotism, anything with no tradable consequence. A post with none of these returns an empty array — that is normal and common.

For each call give:
- "target": the thing he named, in Traditional Chinese, short (波音, 磁鐵, 無人機, 造船業).
- "targetEn": the same thing as he wrote it in English.
- "kind": one of 公司 / 原物料 / 產業 / 政策 / 國家.
- "stance": "bull" when what he said points to more demand, more spending, protection, subsidy, or a signed order for that target; "bear" when it points to tariffs on it, price pressure, substitution away from it, investigation or cancellation; "neutral" only when he named it with no direction at all.
- "quote": the exact sentence from the post containing the call, verbatim, max 40 words.
- "zh": that sentence in natural Traditional Chinese, Taiwan usage.
- "why": one short Traditional Chinese sentence on the mechanism — why this is 多 or 空 for that target.
- "related": up to 4 US tickers or sector names to watch (MP, BA, NVDA). [] if none. Do NOT put Taiwan stock codes here.
- Taiwan is a special case: any signal of Chinese military action, blockade or drills around Taiwan, or doubt over US defence commitments, is a call with target 動武訊號・台海, kind 國家, stance bear (systemic risk for Taiwanese equities), theme 台海.
- "tone": only when he talks about interest rates, the Fed or inflation: "dove" if he wants cuts or easier money, "hawk" if the opposite; otherwise "".
- If he threatens or signals military action against another country (strikes, invasion, blockade, troops, "take them out"), that counts as a call: target = 動武訊號・<國名 in Chinese>, kind = 國家, stance = bull (defence and oil benefit), theme = 地緣衝突.
- "theme": the single best match copied exactly from this list, or "" when none fits. Never invent a name outside the list:
{' / '.join(t['name'] for t in themes)}

Return JSON only, no prose, no code fences:
{{"calls":[{{"target":"","targetEn":"","kind":"","stance":"bull|bear|neutral","tone":"","quote":"","zh":"","why":"","related":[],"theme":""}}]}}"""


def call_ai(ai, prompt):
    if ai.get('provider', 'gemini') == 'gemini':
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(ai.get('model') or 'gemini-2.5-flash')}:generateContent?key={urllib.parse.quote(ai['key'])}"
        body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}], 'generationConfig': {'temperature': 0.2, 'responseMimeType': 'application/json'}}
        j = json.loads(http(url, data=json.dumps(body).encode(), method='POST', headers={'Content-Type': 'application/json'}, timeout=60))
        return ''.join(x.get('text', '') for x in j['candidates'][0]['content']['parts'])
    base = (ai.get('baseUrl') or 'https://api.openai.com/v1').rstrip('/')
    body = {'model': ai['model'], 'temperature': 0.2, 'response_format': {'type': 'json_object'}, 'messages': [{'role': 'user', 'content': prompt}]}
    j = json.loads(http(base + '/chat/completions', data=json.dumps(body).encode(), method='POST',
                        headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + ai['key']}, timeout=60))
    return j['choices'][0]['message']['content']


def parse_json(t):
    s = re.sub(r'```json|```', '', str(t)).strip()
    try:
        return json.loads(s)                       # 12/15：先整段直接解析（AI 有時回的是陣列）
    except Exception:
        pass
    a, b = s.find('{'), s.rfind('}')
    return json.loads(s[a:b + 1] if a >= 0 else s)


def calls_of(out):
    """12/15 修：AI 有時回 {"calls":[...]}，有時直接回 [...] 或 []，甚至 [{"calls":[...]}]。
    以前一律當成物件 .get('calls')，遇到陣列就整則失敗（'list' object has no attribute 'get'）。"""
    if isinstance(out, dict):
        lst = out.get('calls') or []
    elif isinstance(out, list):
        if len(out) == 1 and isinstance(out[0], dict) and 'calls' in out[0]:
            lst = out[0].get('calls') or []
        else:
            lst = out
    else:
        lst = []
    return [c for c in lst if isinstance(c, dict)]


def ai_analyze(p, ai, themes):
    is_trump = p['person'] == '川普' and p.get('kind') != 'news'
    out = parse_json(call_ai(ai, trump_prompt(p['text'], themes) if is_trump else news_prompt(p['text'], p, themes)))
    made = []
    for i, c in enumerate(calls_of(out)):
        target = str(c.get('target') or '').strip()
        if not target:
            continue
        x = base_call(p, f"{p['id']}-{i}")
        x.update({'target': target, 'targetEn': str(c.get('targetEn') or '').strip(), 'kind': str(c.get('kind') or '').strip(),
                  'stance': c.get('stance') if c.get('stance') in ('bull', 'bear', 'neutral') else 'neutral',
                  'quote': str(c.get('quote') or '').strip(), 'zh': str(c.get('zh') or '').strip(), 'why': str(c.get('why') or '').strip(),
                  'theme': str(c.get('theme') or '').strip(), 'tone': c.get('tone') if c.get('tone') in ('hawk', 'dove') else '',
                  'related': [str(r).lstrip('$').strip() for r in (c.get('related') or []) if str(r).strip()][:4]})
        made.append(x)
    return made


def translate(text):
    if not text or not re.search(r'[A-Za-z]', text):
        return ''
    try:
        u = 'https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-TW&dt=t&q=' + urllib.parse.quote(text)
        j = json.loads(http(u))
        return ''.join((x[0] or '') for x in j[0]).strip()
    except Exception:
        return ''


def main():
    # ── 排程補跑用的節流 ──────────────────────────────────────────
    # GitHub 的 schedule 不保證準時：這支設定每 4 小時跑一次，實測間隔卻是 12～14 小時，
    # 整班被吞掉是常態。對策是「每小時都排，但自己判斷該不該做事」：
    # 距離上次成功不到 MIN_GAP_MIN 分鐘就直接結束（幾秒鐘，不浪費額度），
    # 真的隔太久了才動手。這樣就算連續幾班被跳過，下一班照樣補得回來。
    gap_min = int(os.environ.get('MIN_GAP_MIN') or 0)
    if gap_min > 0:
        prev = fb_get('autoRun') or {}
        at = prev.get('at') or 0
        if at:
            mins = (time.time() * 1000 - at) / 60000
            if mins < gap_min:
                log(f'距離上次自動更新只有 {mins:.0f} 分鐘（門檻 {gap_min} 分），這次跳過。')
                return
            log(f'距離上次自動更新已 {mins:.0f} 分鐘，開始跑。')

    cfg = fb_get('config') or {}
    ai = {}
    if isinstance(cfg, dict) and cfg.get('key'):
        ai = dict(cfg)
        key = str(cfg['key']).strip().strip('"\'')
        # 設定頁留著佔位字串（例如「你的API」）時，Google 會回 400 API_KEY_INVALID，
        # 然後整支退回關鍵詞模式。與其每次都去撞一次，不如先擋下來並講清楚。
        if len(key) < 20 or not re.fullmatch(r'[A-Za-z0-9_\-.]+', key):
            log(f'⚠ config.key 看起來不是真的金鑰（長度 {len(key)}），先當成沒有 AI，改用關鍵詞模式。')
            log('   去 Google AI Studio 申請 Gemini 金鑰（AIza 開頭、39 字）貼回設定就會恢復。')
            print('::warning::Gemini 金鑰無效或仍是佔位字串，AI 判讀已停用')
            ai = {}
        else:
            ai['key'] = key
    themes = parse_themes(fb_get('themes') or '')
    sources = parse_sources(fb_get('sources') or '')
    seen = fb_get('seen') or {}
    log(f"對照表 {len(themes)} 個主題、來源 {len(sources)} 個、判讀過 {len(seen)} 則、{'AI ' + ai.get('model', '') if ai else '關鍵詞模式'}")

    items, report = fetch_trump(), []
    report.append(f'川普 {len(items)} 則')
    for s in [s for s in sources if s['kind'] == 'news']:
        more = fetch_news(s)
        items += more
        report.append(f"{s['person']} {len(more)} 則")
    cutoff = (time.time() - DAYS * 86400) * 1000
    fresh = sorted([p for p in items if p['ts'] >= cutoff and p['id'] not in seen], key=lambda p: -p['ts'])
    todo = pick_by_quota(fresh, sources)
    log(f'抓到 {len(items)} 則，新的 {len(fresh)} 則，這次判讀 {len(todo)} 則')

    hits = failed = done = 0
    use_ai = bool(ai)
    ai_note = '' if ai else '後台 /config 沒有 AI key'
    first_err = ''
    for p in todo:
        if time.time() - T0 > RUN_LIMIT:
            log('時間到，剩下的下次再跑')
            break
        try:
            if use_ai:
                made = None
                for attempt in (1, 2):
                    try:
                        made = ai_analyze(p, ai, themes)
                        break
                    except Exception as e:
                        msg = str(e)
                        if '429' in msg and attempt == 1:
                            log('  AI 太密集（429），等 60 秒再試一次')
                            time.sleep(60)
                            continue
                        log('  AI 失敗，這則改用關鍵詞：', msg[:120])
                        ai_note = ai_note or ('AI 失敗：' + msg[:160])
                        if '429' in msg or '403' in msg or '400' in msg:
                            use_ai = False   # 今天額度用完或 key 有問題，這次剩下的都改關鍵詞
                        break
                if made is None:
                    made = local_analyze(p, themes)
                time.sleep(7)    # 免費版每分鐘次數有限，一則隔 7 秒，一分鐘不到 10 次
            else:
                made = local_analyze(p, themes)
            for c in made:
                if not c.get('zh') and c.get('quote'):
                    c['zh'] = translate(c['quote'])
                fb_put('calls/' + c['id'], c)
                hits += 1
            fb_put('seen/' + p['id'], p['ts'])
        except Exception as e:
            failed += 1
            first_err = first_err or f"{p['id'][:40]}：{str(e)[:160]}"
            log('  判讀失敗', p['id'], e)
        done += 1

    now = datetime.now(TPE)
    last = now.strftime('%Y/%m/%d %H:%M')
    fb_put('lastRun', last + '（雲端自動）')
    fb_put('autoRun', {'at': int(time.time() * 1000), 'text': last, 'read': done, 'calls': hits, 'failed': failed,
                       'mode': ('AI ' + ai.get('model', '')) if use_ai else '關鍵詞', 'aiNote': ai_note, 'firstErr': first_err,
                       'sources': '、'.join(report)})
    log(f'完成：看了 {done} 則，挑出 {hits} 個點名' + (f'，{failed} 則失敗' if failed else ''))
    # 抓不到川普也不算整個失敗（新聞可能有），兩邊都 0 才回報錯誤
    if not items:
        sys.exit(1)


if __name__ == '__main__':
    main()

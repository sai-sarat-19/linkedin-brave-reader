"""Reads LinkedIn post searches in the owner's own signed-in Brave window, the way the collector reads job searches.

The window is the one in Brave's separate profile "LinkedIn Posts", where the owner signed in themselves
(2026-12-05). It is never the collector's window (research/.linkedin_state/window.json): that one stays signed
out. One visit: the window's reader tab is sent to one simple post search ("C2C", "C2C Java", ...) in one
order (recent: newest first; top: LinkedIn's "Top match"), the posts the page shows are read with the post
saver's reader (apps/extension/linkedin-post-saver/reader.js), and the page is scrolled on, as a person would,
until the list ends. A post's whole text is read even where LinkedIn shows "…more": mostly the rest is already in the page;
where the page holds only the beginning, "…more" is pressed on that post (the one thing this presses). Nothing is
posted, liked, followed or messaged, and no link is opened.

Where the posts go (owner's request 2026-12-05: in the database, apart from the jobs):
  research.linkedin_posts   a table in a schema of its own, not c2c_reqs and not anything the app or the collector reads
  auto.jsonl                the same posts as a file beside this script (add-only)

The page (seen 2026-12-05): each post is a list item "update-card-focus<card id>...", its number packed in an
inner id (reader.js cardNumber), its whole text in the page behind "…more"; the list scrolls inside main#workspace
and loads 6 more posts a scroll.

A visit's scrolling ends when: three scrolls in a row bring no new post (the end of the list); or, for the
recent order of a search whose list was read deep once, two reads in a row hold only posts already kept (caught
up with the last visit); or the most scrolls for one visit (30; 60 for a core search). What was read is kept
every 10 scrolls.
Pace (reader_settings.json, read again at every turn, so a change needs no restart; owner 2026-12-05: every
10 to 15 minutes, not 2 hours): a visit every 3 minutes (minutes_between_searches, never under 2); each core
search's recent posts every 15 minutes (core_minutes), which is the live stream; the visits they leave free go in
turn to a narrower search's recent posts (more_hours at best) and to another order that is due (top of the last
24 hours, of the last week, top, of the last month). At most scrolls_a_day scrolls (2,000), 400 of them held
back for the core searches. No visits from midnight to 6 in the morning; the first reads after 6 go back to the
last post kept. The messages reader (messages_reader.py) shares this window and takes one of these turns when its
read is due (turns.py): a visit waits while it has asked for a turn, and the two never visit at once. It stops for good, and says why in post_reader.log, when LinkedIn shows a sign-in page, a
security check or any warning: nothing on such a page is touched, and it must not be started again without
the owner's word.

Needs, once, in that window: Brave's View > Developer > "Allow JavaScript from Apple Events".

Usage:
  post_reader.py --probe                 read the page now showing in the reader tab, go nowhere, print what was found
  post_reader.py --once "C2C" [--order "top 24h"]    one visit to one search (recent unless another order is named)
  post_reader.py                         visits in turn, until stopped
  post_reader.py --wait                  the same, but first waits (asking LinkedIn nothing) until the owner has
                                         allowed JavaScript from Apple Events in that window, and waits again if it is taken away
  options: --window ID (a window for this run instead of the remembered one), --gap SECONDS, --max-scrolls N,
           --page URL (with --once: read this address instead of LinkedIn's search; for tests),
           --table NAME (another table; for tests)
"""
import datetime, json, os, random, re, secrets, subprocess, sys, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
APP = 'Brave Browser'
STATE = os.path.join(HERE, 'reader_state.json')
READER = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'apps', 'extension', 'linkedin-post-saver', 'reader.js'))
COLLECTOR = os.path.abspath(os.path.join(HERE, '..', '..', '.linkedin_state', 'window.json'))
ENV = os.path.abspath(os.path.join(HERE, '..', '..', '..', '.env'))
PROFILE = 'LinkedIn Posts'

def opt(name, default):
    return type(default)(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default
GAP, MAX_SCROLLS, TABLE = opt('--gap', 600), opt('--max-scrolls', 30), opt('--table', 'research.linkedin_posts')
ARGV, sys.argv = sys.argv, sys.argv[:1]              # the modules below read their own options from the command line
sys.path.insert(0, os.path.join(HERE, '..'))
import linkedin_posts as LP
sys.argv = ARGV
sys.path.insert(0, HERE)
import searches as SEARCHES
import turns as TURNS

OUT = os.path.join(HERE, 'auto.jsonl' if TABLE == 'research.linkedin_posts' else 'auto_selftest.jsonl')
CLICK = 'in the "LinkedIn Posts" window choose View > Developer > "Allow JavaScript from Apple Events"'

def gap():
    """Seconds from one visit's start to the next one's: --gap on the command line (tests), otherwise one round divided by the searches."""
    return GAP if '--gap' in ARGV else SEARCHES.slot_seconds(len(SEARCHES.load()[0]))
FAST = bool(os.environ.get('POST_READER_FAST'))      # tests only: no person's pauses
LATER_SCROLLS = 5              # a list read before: scrolls at most, and only while they bring posts not kept yet
MIN_SLOT = 9                   # seconds from one visit's start to the next one's, at least
STRIP = 48                     # points of the reader's window left on the screen when it is parked at the edge
HOUR = 3600
CORE_SCROLLS = 60              # a core search's list is long: scrolls in one visit, at most (the others: MAX_SCROLLS)
# The orders a search is read in. LinkedIn writes these filters into the address as lists (seen 2026-12-05 in the
# owner's own search: sortBy=["date_posted"]). `every`: seconds between two reads of that order for one search;
# recent has none, the recent searches simply take turns. The last two are the backfill: last week's and last
# month's posts, read once and then weekly and monthly.
ORDERS = {
    'recent':    dict(q='&sortBy=%5B%22date_posted%22%5D', every=0),                    # every round (searches.round_minutes)
    'top 24h':   dict(q='&datePosted=%5B%22past-24h%22%5D', every=HOUR),
    'top week':  dict(q='&datePosted=%5B%22past-week%22%5D', every=6 * HOUR),
    'top':       dict(q='', every=24 * HOUR),
    'top month': dict(q='&datePosted=%5B%22past-month%22%5D', every=7 * 24 * HOUR),
}

def every(s, w, order, core=None):
    """Seconds between two reads of that search in that order."""
    last = s.get('last', {}).get(f'{w}|{order}')
    if order == 'recent': return SEARCHES.recent_every(last)
    return SEARCHES.NONE_EVERY if SEARCHES.none(last) else ORDERS[order]['every']

def lists(s, searches, now):
    """Every list to read, as (search, order), filter by filter: all recent lists first, then the last 24 hours, the last
    week, top, the last month (owner, 2026-12-05: all filters, mostly recent, last 24 hours and last week). A search
    LinkedIn has no results for sits out 3 days."""
    done, last = s.setdefault('done', {}), s.get('last', {})
    out = lambda w: SEARCHES.none(last.get(f'{w}|recent')) and now - done.get(f'{w}|recent', 0) < SEARCHES.NONE_EVERY
    live = [w for w in searches if not out(w)]
    return [(w, o) for o in ORDERS for w in live]

def slot(s, searches, now):
    """Seconds from one visit's start to the next one's, so that every list is read as often as it should be."""
    an_hour = sum(HOUR / every(s, w, o) for w, o in lists(s, searches, now))
    return max(MIN_SLOT, HOUR / an_hour) if an_hour else 60

FILL_EVERY = 5                 # every fifth visit is not the live stream's: another filter's first read, a deep read, or another filter due again

def next_read(s, searches, core, now):
    """Which list has the next visit, and how: (search, order, deep), or (None, None, False) when nothing is due.
    - The live stream: a recent list whose round (15 minutes) has passed, or never read; the most overdue one. A short
      read: the newest posts, scrolled on only while they are not kept yet.
    - Every fifth visit, and any visit the live stream does not need, goes in turn to
        a deep read (to about 60 posts or the list's end) of a list not read deep yet: the last 24 hours and the last
        week of every search first, then the recent lists, then top and the last month (owner, 2026-12-05: every
        filter must fill, mostly recent, last 24 hours and last week; before this the recent lists took every visit
        and the other filters stayed "waiting");
        a short read of another filter's list that is due again (last 24 hours hourly, last week every 6 hours, top
        daily, last month weekly).
    Deep reads wait 10 minutes when the window was found not showing (a page that is not showing cannot be scrolled)."""
    done, deep = s.setdefault('done', {}), s.setdefault('deep', {})
    all_lists = lists(s, searches, now)
    key = lambda x: f'{x[0]}|{x[1]}'
    over = lambda x: float('inf') if key(x) not in done else (now - done[key(x)]) / every(s, x[0], x[1])
    live = [x for x in all_lists if x[1] == 'recent' and over(x) >= 1]
    rank = {'top 24h': 0, 'recent': 1, 'top week': 2, 'top': 3, 'top month': 4}
    todo = sorted((x for x in all_lists if not deep.get(key(x))), key=lambda x: rank[x[1]]) if now >= s.get('hidden_until', 0) else []      # sorted is stable: the file's order within a filter
    due = [x for x in all_lists if x[1] != 'recent' and key(x) in done and over(x) >= 1]
    def other():
        if todo: return (*todo[0], True)                 # a list's first deep read comes before another filter's turn to be read again
        if due: return (*max(due, key=over), False)
    nth = SEARCHES.other_every()
    pick = None if live and s.get('turn', 0) % nth != nth - 1 else other()
    if pick: return pick
    if live: return (*max(live, key=over), False)
    return other() or (None, None, False)

REFUSAL = re.compile(r'/checkpoint|/authwall|/uas/login|/login|/signup|/security|captcha', re.I)

def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)

class Off(Exception): pass      # JavaScript from Apple Events is not allowed in that window
class Stop(Exception): pass     # LinkedIn showed something that ends the run
class Hold(Exception): pass     # LinkedIn has paused search on the account ("Try again later"): no visits, one check an hour, until it is back
PAUSED = re.compile(r'unusual search traffic|search activity on your account has been paused', re.I)
class Poor(Exception): pass     # the page could not be read well enough to keep: the reader needs a fix first

def osa(script, timeout=40):
    r = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        e = r.stderr.strip()
        if 'JavaScript' in e and ('turned off' in e or 'Apple Events' in e): raise Off(e)
        raise RuntimeError(e[:300])
    return r.stdout.rstrip('\n')

def js(win, tab, code, timeout=40):
    esc = code.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
    return osa(f'tell application "{APP}" to execute tab id {tab} of window id {win} javascript "{esc}"', timeout)

def park(win, tab):
    """"window": "edge". The window is showing but out of the way: out of the Dock if it was there, and moved so that only
    a strip of it is on the screen, at the right edge. LinkedIn loads more posts only into a page that is showing, and
    a strip is enough (tried 2026-12-05). Nothing is brought to the front: when taking it out of the Dock moved the
    front, the app that was there is put back."""
    try:
        was = osa(f'tell application "{APP}" to get {{minimized of window id {win}, bounds of window id {win}}}')
        mini, box = was.startswith('true'), [int(x) for x in re.findall(r'-?\d+', was)]
        wide = int(float(js(win, tab, 'screen.availLeft + screen.availWidth') or 0)) or 1512
        if not mini and len(box) == 4 and abs(box[0] - (wide - STRIP)) <= 4: return
        front = osa('tell application "System Events" to get name of first application process whose frontmost is true') if mini else ''
        w, h = (box[2] - box[0], box[3] - box[1]) if len(box) == 4 and box[2] - box[0] >= 900 else (1100, 850)
        top = box[1] if len(box) == 4 and 20 <= box[1] <= 300 else 90
        osa(f'tell application "{APP}"\nif minimized of window id {win} then set minimized of window id {win} to false\n'
            f'set bounds of window id {win} to {{{wide - STRIP}, {top}, {wide - STRIP + max(w, 1100)}, {top + max(h, 800)}}}\nend tell')
        if front and front != APP:
            now_front = osa('tell application "System Events" to get name of first application process whose frontmost is true')
            if now_front != front: osa(f'tell application "System Events" to set frontmost of process "{front}" to true')
    except Off: raise
    except Exception as e: log('window not parked:', str(e)[:120])

def keep_back(win):
    """The reader's window stays minimized, as the collector's own window does (apps/crawler/src/c2c/linkedin-live.ts):
    minimizing through Brave brings nothing to the front, and a minimized window's page is read and scrolled all the same."""
    try: osa(f'tell application "{APP}" to if not minimized of window id {win} then set minimized of window id {win} to true')
    except Off: raise
    except Exception: pass

def go(win, tab, url):
    """Sends the tab to an address from inside the page, as the collector does: that leaves a minimized window
    minimized and Brave where it is among the apps. Setting the tab's URL would raise the window and bring Brave
    to the front; it is used only for a page that runs no JavaScript (an error page), and then all is put back."""
    try:
        js(win, tab, f'window.__postReaderLeaving = true; location.assign({json.dumps(url)}); "going"')
    except Off: raise
    except Exception:
        try: front = osa('tell application "System Events" to get name of first application process whose frontmost is true')
        except Exception: front = ''
        osa(f'tell application "{APP}" to set URL of tab id {tab} of window id {win} to "{url}"')
        keep_back(win)
        if front and front != APP:
            try: osa(f'tell application "System Events" to set frontmost of process "{front}" to true')
            except Exception: pass

def ensure_window(s, win, tab):
    """The reader's window, or a new one when it was closed (the owner closed it on 2026-12-05): opened on an empty page in
    Brave's profile "LinkedIn Posts", never in another profile, and remembered. -> (window, tab)"""
    try:
        if win in windows(): return win, tab
    except Exception: return win, tab
    try: front = osa('tell application "System Events" to get name of first application process whose frontmost is true')
    except Exception: front = ''
    before = set(windows())
    subprocess.Popen(['/Applications/Brave Browser.app/Contents/MacOS/Brave Browser', f'--profile-directory={PROFILE}', '--new-window', 'about:blank'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(10):
        time.sleep(1)
        new = [w for w in windows() if w not in before]
        if new: break
    else: raise RuntimeError('the reader\'s window was closed and a new one did not open')
    win = new[0]
    tab = [int(x) for x in re.findall(r'\d+', osa(f'tell application "{APP}" to get id of every tab of window id {win}'))][0]
    s.update(window=win, tab=tab); save(s)
    log(f'the reader\'s window was closed: a new one was opened in the "{PROFILE}" profile (window {win})')
    if front and front != APP:
        try: osa(f'tell application "System Events" to set frontmost of process "{front}" to true')
        except Exception: pass
    return win, tab

def windows():
    return [int(x) for x in re.findall(r'\d+', osa(f'tell application "{APP}" to get id of every window'))]

def state():
    return json.load(open(STATE)) if os.path.exists(STATE) else {}
def save(s):
    json.dump(s, open(STATE + '.new', 'w'), indent=1); os.replace(STATE + '.new', STATE)

def target(s):
    """The window and tab to read: the remembered ones, never the collector's."""
    win = opt('--window', 0) or s.get('window')
    theirs = json.load(open(COLLECTOR)).get('id') if os.path.exists(COLLECTOR) else None
    if not win or win not in windows():
        raise SystemExit(f'The "{PROFILE}" window (id {win}) is not open. Open it, then run again with --window ID.')
    if win == theirs: raise SystemExit("That is the collector's own window: it is never used for this.")
    tabs = [int(x) for x in re.findall(r'\d+', osa(f'tell application "{APP}" to get id of every tab of window id {win}'))]
    tab = s.get('tab') if s.get('tab') in tabs and not opt('--window', 0) else tabs[0]
    return win, tab

def where(win, tab):
    return osa(f'tell application "{APP}" to get URL of tab id {tab} of window id {win}')

READ = '''
(() => {
  const R = window.__postSaverReader, loc = R.whereAmI(location), out = [];
  for (const { el, urn, card } of R.findPosts(document)) { try { out.push(R.readPost(el, urn, loc, card)); } catch (e) {} }
  const text = (document.querySelector("main") || document.body).innerText || "";
  const more = [...document.querySelectorAll("button")].some((b) => /show more results|see more results|load more/i.test(b.innerText || ""));
  return JSON.stringify({ href: location.href, title: document.title, none: /No results found/i.test(text), more, hidden: document.visibilityState, leaving: !!window.__postReaderLeaving,
                          warning: (text.match(/unusual (?:search )?(?:activity|traffic)[^.]{0,80}|search activity on your account has been paused|(?:has|have) been (?:paused|limited|restricted)[^.]{0,60}|temporarily restricted|account (?:has been |is )?restricted|security verification|too many requests|quick security check|reached the (?:weekly |monthly |commercial use )?limit[^.]{0,60}/i) || [""])[0],
                          height: document.documentElement.scrollHeight, y: Math.round(window.scrollY), posts: out });
})()'''
LOOK = '''
(() => {
  const n = (s) => document.querySelectorAll(s).length;
  const attrs = {};
  for (const el of document.querySelectorAll("main *")) for (const a of el.getAttributeNames()) if (/urn|^data-(id|view-name|testid)$|^role$|componentkey/.test(a)) {
    const v = (el.getAttribute(a) || "").replace(/\\d{6,}/g, "N").slice(0, 60); const k = a + "=" + v; attrs[k] = (attrs[k] || 0) + 1; }
  const top = Object.entries(attrs).sort((a, b) => b[1] - a[1]).slice(0, 40);
  return JSON.stringify({ urnBoxes: n('[data-urn*="urn:li:"],[data-id*="urn:li:"],[data-chameleon-result-urn],[componentkey*="urn:li:"]'), articles: n('[role="article"],article'),
                          listitems: n('main [role="listitem"], main li'), postLinks: n('a[href*="urn:li:activity:"],a[href*="/posts/"]'), profileLinks: n('main a[href*="/in/"]'), attrs: top });
})()'''
# Opens "…more" on one post whose text the page holds only the beginning of (reader.js cutInPage), and says so.
# A post whose whole text is already in the page, only hidden by styling, is read as it is and never pressed.
MORE = '''
(() => {
  const R = window.__postSaverReader;
  for (const { el } of R.findPosts(document)) {
    if (el.__moreTried || !R.cutInPage(el)) continue;
    el.__moreTried = true;
    const b = R.moreControl(el);
    if (b) { b.click(); return "1"; }
  }
  return "0";
})()'''
MORE_A_READ = 12               # "…more" presses in one read of the page, at most
# Scrolls the list on: the search page scrolls inside its own box (main#workspace, seen 2026-12-05), older pages scroll the window.
SCROLL = '''
(() => {
  const part = 0.2 + Math.random() * 0.5;
  const m = document.querySelector("main#workspace") || document.querySelector("main");
  if (m && m.scrollHeight > m.clientHeight + 50 && /auto|scroll/.test(getComputedStyle(m).overflowY)) { m.scrollTo(0, Math.max(0, m.scrollHeight - Math.round(m.clientHeight * part))); return "list"; }
  window.scrollTo(0, Math.max(0, document.documentElement.scrollHeight - Math.round(window.innerHeight * part))); return "window";
})()'''

def read(win, tab, opened=None, timeout=40):
    """The posts now on the page. Posts cut in the page itself have their "…more" opened first, a person's pause apart."""
    js(win, tab, open(READER).read() + '\n"ok"', timeout)        # the reader's functions, put into the page
    n = 0
    while n < MORE_A_READ and js(win, tab, MORE) == '1':
        n += 1
        time.sleep(0.2 if FAST else random.uniform(0.6, 1.6))
    if opened is not None: opened[0] += n
    return json.loads(js(win, tab, READ))

def check(page):
    path = urllib.parse.urlparse(page['href']).path
    if page['href'].startswith('http') and REFUSAL.search(path): raise Stop(f'LinkedIn showed a sign-in or security page ({path})')
    if page.get('warning'):
        words = re.sub(r'\s+', ' ', page['warning'])
        if PAUSED.search(words) and not page.get('posts'): raise Hold(words)          # its own case since 2026-12-05: the owner asked for a check every hour until search is back
        raise Stop(f'LinkedIn showed a warning: "{words}"')

# ---- keeping the posts ---------------------------------------------------------------------------------------
def db_url():
    return re.search(r'^DATABASE_URL=(.*)$', open(ENV).read(), re.M).group(1).strip().strip('"')

def psql(sql):
    r = subprocess.run(['psql', db_url(), '-At', '-v', 'ON_ERROR_STOP=1'], input=sql, capture_output=True, text=True)
    if r.returncode: raise RuntimeError('database: ' + r.stderr.strip()[:300])
    return r.stdout

def make_table():
    schema = TABLE.split('.')[0]
    psql(f'''create schema if not exists {schema};
create table if not exists {TABLE} (
  key text primary key,                         -- the post's own number (urn), or the start of its text when the page gave none
  urn text, link text, posted_at timestamptz,
  author text, author_link text, author_headline text,
  text text, raw text,                          -- the post's text; the whole box as the page showed it
  emails text[] not null default '{{}}', phones text[] not null default '{{}}',
  found_by text[] not null default '{{}}',        -- the searches that showed it: "C2C Java (recent)"
  kind text, java_mentions int, says_c2c boolean, says_w2 boolean, years_min int, asks_f2f boolean, says_remote boolean,
  first_seen_at timestamptz not null default now(), last_seen_at timestamptz not null default now());
alter table {TABLE} add column if not exists text_cut boolean;       -- true: LinkedIn's page held only the beginning of the text when it was read
alter table {TABLE} add column if not exists posted_exact boolean;   -- true: posted_at comes from the post's number; false: worked out from the time the page showed ("3h")
alter table {TABLE} add column if not exists card text;              -- the search page's own id of the post's card
create index if not exists {TABLE.replace('.', '_')}_posted_idx on {TABLE} (posted_at desc);''')

FILED = set()                  # posts this run has written to the file: one visit keeps what it has read several times
LAST_READ = []                 # for the posts of the last visit: 1 where the post's number was found

def key_of(p):
    return p.get('urn') or ('card:' + p['card'] if p.get('card') else 'text:' + ((p.get('author') or '') + '|' + (p.get('text') or p.get('raw') or ''))[:200])

def known():
    return set(psql(f'select key from {TABLE}').split('\n')) - {''}

def keep(posts, label, seen):
    """Into the table (a longer reading of a post replaces a shorter one) and the file. -> how many were new."""
    rows = []
    for p in posts:
        text = (p.get('text') or p.get('raw') or '').replace('\x00', '')
        if not text: continue
        c = LP.classify(text)
        mails = LP.J.addresses(p.get('emails') or [], text + '\n' + (p.get('raw') or ''))
        rows.append(dict(key=key_of(p), urn=p.get('urn'), link=p.get('link'), posted_at=p.get('posted_at'), posted_exact=bool(p.get('posted_exact', bool(p.get('urn')))), card=p.get('card'), author=p.get('author') or '', author_link=p.get('author_link') or '',
                         author_headline=p.get('author_headline') or '', text=(p.get('text') or '').replace('\x00', ''), raw=(p.get('raw') or '').replace('\x00', ''),
                         emails=mails, phones=p.get('phones') or [], found_by=[label], kind=c['kind'], java_mentions=c['java'], says_c2c=c['c2c'], says_w2=c['w2'],
                         years_min=c['years'], asks_f2f=c['f2f'], says_remote=c['remote'], text_cut=bool(p.get('cut'))))
    if not rows: return 0
    with open(OUT, 'a') as f:
        for p in posts:
            k = key_of(p)
            if k not in seen and k not in FILED: f.write(json.dumps({**p, 'found_by': label}, ensure_ascii=False) + '\n'); FILED.add(k)
    tag = '$p' + secrets.token_hex(6) + '$'
    union = lambda c: f'(select coalesce(array_agg(distinct x), \'{{}}\') from unnest(t.{c} || excluded.{c}) x)'
    longer = 'length(coalesce(excluded.text, \'\')) + length(coalesce(excluded.raw, \'\')) > length(coalesce(t.text, \'\')) + length(coalesce(t.raw, \'\'))'
    cols = ['author', 'author_link', 'author_headline', 'text', 'raw', 'kind', 'java_mentions', 'says_c2c', 'says_w2', 'years_min', 'asks_f2f', 'says_remote', 'text_cut']    # the longer reading wins
    own = ['urn', 'link', 'posted_at', 'posted_exact', 'card']                                        # what names the post: once known, kept
    out = psql(f'''with ins as (
  insert into {TABLE} as t (key, {", ".join(own + cols)}, emails, phones, found_by)
  select key, {", ".join(own + cols)}, emails, phones, found_by
  from jsonb_to_recordset({tag}{json.dumps(rows, ensure_ascii=False)}{tag}::jsonb) as r(key text, urn text, link text, posted_at timestamptz, posted_exact boolean, card text, author text, author_link text,
       author_headline text, text text, raw text, kind text, java_mentions int, says_c2c boolean, says_w2 boolean, years_min int, asks_f2f boolean, says_remote boolean, text_cut boolean,
       emails text[], phones text[], found_by text[])
  on conflict (key) do update set
    {", ".join(f"{c} = case when {longer} then excluded.{c} else t.{c} end" for c in cols)},
    urn = coalesce(excluded.urn, t.urn), link = coalesce(excluded.link, t.link), card = coalesce(excluded.card, t.card),
    posted_at = case when excluded.posted_exact then excluded.posted_at when t.posted_at is not null then t.posted_at else excluded.posted_at end,
    posted_exact = coalesce(t.posted_exact, false) or coalesce(excluded.posted_exact, false),
    emails = {union("emails")}, phones = {union("phones")}, found_by = {union("found_by")}, last_seen_at = now()
  returning (xmax = 0) as fresh)
select count(*) filter (where fresh) from ins;''')
    return int(out.strip() or 0)

def poor(posts):
    """Why this reading must not be kept, or ''. A post without its number has no link and no exact time, and would
    be kept a second time under its number once the reader is fixed: so most posts must carry number, author and text."""
    if len(posts) < 8: return ''                     # a page that is not showing holds 3 posts: too few to judge the reader by
    share = lambda f: sum(1 for p in posts if f(p)) / len(posts)
    for what, f in (('the post\'s number', lambda p: p.get('urn')), ('who posted', lambda p: p.get('author')), ('the text', lambda p: len(p.get('text') or '') >= 30)):
        if share(f) < 0.5: return f'{what} was read on only {round(share(f) * 100)}% of {len(posts)} posts'
    return ''

# ---- one visit -----------------------------------------------------------------------------------------------
def visit(win, tab, words, order, seen, page_url=None, most=None, catch_up=True, scroll=True, mode='shown', enough=0):
    """One search, one order, read to the end of its list. -> (posts read, new, scrolls, why it ended, "none" if LinkedIn had no results)."""
    label = f'{words} ({order})'
    url = page_url or ('https://www.linkedin.com/search/results/content/?keywords=' + urllib.parse.quote(words) + '&origin=GLOBAL_SEARCH_HEADER' + ORDERS[order]['q'])
    if mode == 'minimized': keep_back(win)
    elif mode == 'edge': park(win, tab)
    go(win, tab, url)
    page, t0, opened = None, time.time(), [0]
    asked = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    while time.time() - t0 < 60:                       # until the results of this search, or "No results found", are on the page
        time.sleep(0.3 if FAST else (3 if page is None and time.time() - t0 < 1 else 2))
        here = where(win, tab)
        if here.startswith('http') and REFUSAL.search(urllib.parse.urlparse(here).path): raise Stop('LinkedIn showed a sign-in or security page')
        try: page = read(win, tab, opened, timeout=12)
        except Off: raise
        except (RuntimeError, subprocess.TimeoutExpired): page = None; continue      # the tab is between two pages: JavaScript sent then can hang, so it is given 12 seconds and asked again
        check(page)
        there = urllib.parse.parse_qs(urllib.parse.urlparse(page['href']).query)
        if page.get('leaving') or (not page_url and any(there.get(k) != asked.get(k) for k in ('keywords', 'sortBy', 'datePosted'))):
            page = None; continue                       # the page being left is still the one answering
        if page['posts'] or page['none']: break
    if page is None: raise RuntimeError(f'the search page for "{words}" ({order}) did not load in a minute')
    got, idle, old, scrolls, why, new, kept = {}, 0, 0, 0, '', 0, 0
    most = most or MAX_SCROLLS
    def keep_now(last=False):                          # what was read so far goes into the table: a long visit that is cut short loses nothing
        nonlocal new, kept
        bad = poor(list(got.values()))
        if bad: raise Poor(f'"{words}" ({order}): {bad}')
        if last or len(got) > kept: new += keep(list(got.values()), label, seen); kept = len(got)
    while True:
        fresh = [p for p in page['posts'] if key_of(p) not in got]
        for p in page['posts']: got[key_of(p)] = p
        if scrolls: idle = 0 if fresh else idle + 1
        if fresh: old = old + 1 if all(key_of(p) in seen for p in fresh) else 0      # reads in a row that brought only posts already kept
        if page['none'] and not got: why = SEARCHES.NO_RESULTS + ' for it'; break
        # A page that is not showing (a minimized window) is given only its newest posts by LinkedIn, and scrolling loads no more (seen 2026-12-05).
        if page.get('hidden') == 'hidden' and not page_url: why = 'in the background: the page holds only its newest posts'; break
        if not scroll: why = 'not scrolled: the day\'s scrolls are used'; break
        if idle >= 3: why = 'end of the list'; break
        if catch_up and old >= 1: why = 'nothing new: the posts on the page are already kept'; break       # a list read before: only what is new
        if enough and len(got) >= enough: why = f'{len(got)} posts read, enough for a first read'; break
        if scrolls >= most: why = f'{most} scrolls, the most for one visit'; break
        if scrolls and scrolls % 10 == 0: keep_now()
        time.sleep(0.3 if FAST else random.uniform(1.5, 3.5))           # a person looks before scrolling on
        js(win, tab, SCROLL)
        scrolls += 1
        time.sleep(1.2 if FAST else random.uniform(1.5, 2.5))
        page = read(win, tab, opened)
        check(page)
    LAST_READ[:] = [1 if p.get('urn') else 0 for p in got.values()]
    if not got and not why.startswith(SEARCHES.NO_RESULTS): why = 'no post could be read on the page'
    keep_now(last=True)
    seen.update(got)
    still = sum(1 for p in got.values() if p.get('cut'))
    log(f'"{words}" posts, {order}: {len(got)} read, {new} new, {scrolls} scrolls ({why}), page {page.get("hidden", "?")}' + (f', "…more" opened on {opened[0]}' if opened[0] else '') + (f', {still} still cut' if still else '') + (' | the page offers a "show more results" button, not pressed' if page.get('more') else ''))
    return len(got), new, scrolls, why

CRAWLER = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'apps', 'crawler'))
FEED_EVERY = 300               # seconds between two runs of the feed's intake

def feed():
    """The job posts that say C2C or W2 go into the contract feed too (c2c_reqs, origin "linkedin-post"), beside the
    jobs of the other sources: apps/crawler/src/c2c/linkedin-posts.ts stores the ones not stored yet. It never ends the run."""
    script = os.path.join(CRAWLER, 'src', 'c2c', 'linkedin-posts.ts')
    if not os.path.exists(script): return
    try:
        import shutil
        r = subprocess.run([shutil.which('node') or '/opt/homebrew/bin/node', '--env-file=../../.env', 'src/c2c/linkedin-posts.ts'], cwd=CRAWLER, capture_output=True, text=True, timeout=180)
        line = (r.stdout.strip().splitlines() or [r.stderr.strip()[:200]])[-1]
        if r.returncode or not re.search(r'\+0 stored', line): log('contract feed:', line[25:] if r.returncode == 0 else line)
    except Exception as e:
        log('contract feed not run:', str(e)[:160])

def status(s):
    """The status page beside this script, made again after every visit. It never ends the run."""
    try:
        import post_status, post_payload
        post_status.write(s)
        post_payload.write()
    except Exception as e:
        log('status page not written:', str(e)[:200])

def wait_until_readable(s, win, tab):
    """--wait: until Brave lets this window be read. Asks LinkedIn nothing: only the tab's own address is read."""
    told = False
    while True:
        try:
            js(win, tab, 'location.href')
            if told: log('the window can be read now')
            if s.pop('blocked', None): save(s)
            return
        except Off:
            if not told:
                log(f'waiting for the owner\'s click: {CLICK}. Checked every minute; LinkedIn is asked nothing meanwhile.')
                s['blocked'] = time.strftime('%Y-%m-%d %H:%M'); save(s); status(s); told = True
            time.sleep(60)

def structure(win, tab):
    """What the page is made of (no post text), kept beside this script for fixing the reader."""
    try:
        look = json.loads(js(win, tab, LOOK))
        with open(os.path.join(HERE, 'page_structure.txt'), 'w') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M') + ' ' + where(win, tab)[:160] + '\n' + json.dumps({k: v for k, v in look.items() if k != 'attrs'}) + '\n')
            for k, v in look['attrs']: f.write(f'{v}\t{k}\n')
    except Exception as e:
        log('page structure not written:', str(e)[:160])

def main():
    s = state()
    win, tab = target(s)
    if '--window' not in sys.argv: s.update(window=win, tab=tab); save(s)      # a window named for one run is not remembered
    try:
        if '--probe' in sys.argv:
            page = read(win, tab)
            look = json.loads(js(win, tab, LOOK))
            print('page:', page['title'], '|', page['href'][:110])
            print('posts found by the reader:', len(page['posts']), '| LinkedIn says no results:', page['none'], '| warning:', page['warning'] or 'none',
                  '| page is', page['hidden'], '| "show more" button:', page['more'])
            for p in page['posts'][:4]:
                print('  *', p['author'], '|', p['author_headline'][:50], '|', p['posted_at'], '|', p['emails'], '|', re.sub(r'\s+', ' ', p['text'])[:110])
            print('structure:', {k: v for k, v in look.items() if k != 'attrs'})
            for k, v in look['attrs'][:25]: print('   ', v, k)
            return
        if s.get('stopped') and '--once' not in sys.argv:
            raise SystemExit(f'Stopped earlier: {s["stopped"]}. Not started again without the owner\'s word (remove "stopped" from reader_state.json).')
        make_table()
        seen = known()
        if '--once' in sys.argv:
            visit(win, tab, sys.argv[sys.argv.index('--once') + 1], opt('--order', 'recent'), seen, opt('--page', '') or None); return
        searches, core = SEARCHES.load()
        s.pop('paused', None); s.pop('empty', None)
        s.update(pid=os.getpid(), started=time.strftime('%Y-%m-%d %H:%M')); save(s)
        if '--wait' in sys.argv: wait_until_readable(s, win, tab)
        log(f'post reader started: window {win} ({SEARCHES.window_mode()}), {len(searches)} searches in {len(ORDERS)} filters: recent every {SEARCHES.round_minutes():g} minutes, '
            f'last 24 hours hourly, last week every 6 hours, top daily, last month weekly; a first read goes to about {SEARCHES.first_posts()} posts, later reads take what is new; '
            f'at most {SEARCHES.day_scrolls()} scrolls a day, table {TABLE} ({len(seen)} posts kept so far)')
        status(s)
        paged = fed = 0
        while True:
            now = datetime.datetime.now()
            day = now.strftime('%Y-%m-%d')
            if s.get('day') != day: s.update(day=day, scrolls=0, visits=0)
            quiet = SEARCHES.quiet_hours()
            if quiet[0] <= now.hour < quiet[1]:
                s['waiting'] = f'quiet hours, until {quiet[1]} in the morning'
                save(s); status(s); time.sleep(300); continue
            hold = s.get('hold')
            if hold and time.time() < hold.get('until', 0):
                s['waiting'] = f'LinkedIn has paused search on the account; check {hold.get("checks", 0) + 1} at ' + time.strftime('%H:%M on %d %b', time.localtime(hold['until']))
                save(s)
                if time.time() - paged > 600: status(s); paged = time.time()
                time.sleep(60); continue
            if time.time() < SEARCHES.not_before():
                s['waiting'] = 'no visit before ' + time.strftime('%H:%M on %d %b', time.localtime(SEARCHES.not_before())) + ' (set after LinkedIn paused search on the account)'
                save(s)
                if time.time() - paged > 600: status(s); paged = time.time()
                time.sleep(60); continue
            s.pop('waiting', None)
            try: searches, core = SEARCHES.load()               # read again at every turn: a search added or removed needs no restart
            except Exception as e: log('searches.json could not be read, the list of the last turn is kept:', str(e)[:120])
            words, order, go_deep = next_read(s, searches, core, time.time())
            if words is None: time.sleep(30); continue
            try: win, tab = ensure_window(s, win, tab)
            except RuntimeError as e: log(str(e)); time.sleep(SEARCHES.visit_gap()); continue
            TURNS.wait_for_posts_turn(SEARCHES.visit_gap)      # the messages reader (messages_reader.py) takes a turn when its read is due
            s['now'] = dict(words=words, order=order, since=time.strftime('%H:%M:%S'), deep=go_deep); save(s)
            began = time.time()
            if order != 'recent' or go_deep: s['fill'] = s.get('fill', 0) + 1
            try:
                key = f'{words}|{order}'
                with TURNS.visit('posts'):                   # held for the whole visit: the two readers never have a page loading at once
                    n, new, scrolls, why = visit(win, tab, words, order, seen, most=(MAX_SCROLLS if go_deep else LATER_SCROLLS) if '--max-scrolls' not in ARGV else None,
                                                 catch_up=not go_deep, scroll=s['scrolls'] < SEARCHES.day_scrolls(), mode=SEARCHES.window_mode(),
                                                 enough=SEARCHES.first_posts() if go_deep else 0)
                if go_deep:
                    if why.startswith('in the background'): s['hidden_until'] = time.time() + 600       # the window is not showing: no deep read for 10 minutes
                    elif not why.startswith('not scrolled') and not why.startswith('no post'): s.setdefault('deep', {})[key] = True
            except Off:
                if '--wait' not in sys.argv: raise
                wait_until_readable(s, win, tab); continue
            except Hold as e:                               # search is paused on the account: nothing is read, the next look is in an hour
                hold = s.get('hold') or dict(since=time.strftime('%Y-%m-%d %H:%M'), checks=0)
                hold.update(checks=hold.get('checks', 0) + 1, last=time.strftime('%Y-%m-%d %H:%M'), until=time.time() + SEARCHES.check_minutes() * 60, message=str(e)[:200])
                s['hold'] = hold; s.pop('now', None); save(s)
                if hold['checks'] >= SEARCHES.checks_at_most(): raise Stop(f'LinkedIn still pauses search on the account after {hold["checks"]} checks since {hold["since"]}')
                log(f'search is still paused on the account (check {hold["checks"]}, "{words}" was the search): next check at ' + time.strftime('%H:%M', time.localtime(hold['until'])))
                status(s); paged = time.time()
                continue
            except (RuntimeError, subprocess.TimeoutExpired) as e:      # the page did not load, or Brave did not answer: this visit is skipped, the search has its turn in the next round
                log(f'"{words}" posts, {order}: not read ({str(e)[:160]})')
                s.pop('now', None); s['done'][f'{words}|{order}'] = time.time(); s['turn'] = s.get('turn', 0) + 1; save(s)
                time.sleep(SEARCHES.visit_gap()); continue
            s.pop('now', None)
            if s.get('hold') and n:                        # posts again: the pause is over
                log(f'search is back on the account (paused since {s["hold"].get("since")}, {s["hold"].get("checks", 0)} checks): reading goes on')
                s.setdefault('history', []).append(dict(at=time.strftime('%Y-%m-%d %H:%M'), back=True, hold=s.pop('hold')))
            recent_posts = (s.get('sample', []) + LAST_READ)[-40:]     # the last 40 posts read, whatever the visit: judged together
            s['sample'] = recent_posts
            if len(recent_posts) >= 40 and sum(recent_posts) < 20: raise Poor(f'the post\'s number was read on only {sum(recent_posts)} of the last 40 posts')
            s['empty'] = s.get('empty', 0) + 1 if why.startswith('no post could be read') else 0
            if s['empty'] >= 3: raise Poor('three visits in a row showed results but no post could be read')
            s['done'][f'{words}|{order}'] = time.time()
            before = (s.setdefault('last', {}).get(f'{words}|{order}') or {}).get('new')
            s['last'][f'{words}|{order}'] = dict(at=time.strftime('%Y-%m-%d %H:%M'), read=n, new=new, scrolls=scrolls, why=why, before=before)
            s.update(turn=s.get('turn', 0) + 1, scrolls=s['scrolls'] + scrolls, visits=s.get('visits', 0) + 1); save(s)
            if time.time() - paged > 60: status(s); paged = time.time()        # the pages are made again at most once a minute
            if time.time() - fed > FEED_EVERY: feed(); fed = time.time()
            # The slot runs from one visit's start to the next one's: evenly spread once every list has had its deep read, as short as allowed while deep reads wait for the time the live stream leaves free.
            waiting_deep = any(not s.get('deep', {}).get(f'{w}|{o}') for w, o in lists(s, searches, time.time()))
            time.sleep(max(2, max(SEARCHES.visit_gap(), MIN_SLOT if waiting_deep else slot(s, searches, time.time())) - (time.time() - began)) + random.uniform(0, 20))
    except Off:
        raise SystemExit(f'Brave does not let this window be read yet: {CLICK}, then run again.')
    except Poor as e:
        structure(win, tab)
        s['paused'] = f'{time.strftime("%Y-%m-%d %H:%M")} {e}'; save(s)
        log(f'PAUSED: {e}. Nothing from that reading was kept. The reader needs a fix (page_structure.txt); then it can be started again.')
        status(s)
    except Hold as e:                                       # --once: said, nothing is kept in the state
        log(f'search is paused on the account: "{e}". Nothing on that page was touched.')
    except Stop as e:
        s['stopped'] = f'{time.strftime("%Y-%m-%d %H:%M")} {e}'; save(s)
        log(f'STOPPED: {e}. Nothing on that page was touched. Not starting again without the owner\'s word.')
        status(s)

if __name__ == '__main__': main()

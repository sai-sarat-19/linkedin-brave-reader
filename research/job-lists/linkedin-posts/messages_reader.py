"""Reads the new LinkedIn messages of the owner's own signed-in account, the way post_reader.py reads post searches (brave.py),
and hands each one to Bridgelane, where it becomes a reply card on You > My day.

The window is the posts reader's: the one in Brave's separate profile "LinkedIn Posts", where the owner signed in
themselves. This reader makes a tab of its own in it and uses no other: the posts reader's tab and every other tab are
left as they are, and the tab that was showing keeps showing. Another LinkedIn account needs a Brave profile of its
own, signed in by its owner, and a line of its own in messages_settings.json; its window is opened in that profile.

One visit: the tab is sent to https://www.linkedin.com/messaging/, the conversation list is read, and each
conversation the list marks unread (at most threads_a_visit_at_most, 5) is opened by its address and read: who wrote
(name, profile address), each new message whole, and its time. Opening a conversation marks it read on LinkedIn, as it
does for a person. Nothing is sent, liked, clicked or typed: a conversation whose address the page does not hold is
not opened. After the visit the tab goes back to an empty page, so no message arriving later is marked read unseen.

Pace: a visit every minutes_between_message_reads (30, reader_settings.json), none in the quiet hours. A visit takes
one of the posts reader's turns (turns.py), so the two tabs never visit at once.

It stops for good, and says why, when LinkedIn shows a sign-in page, a security check or any warning: nothing on such
a page is touched, and it must not be started again without the owner's word (remove "stopped" from
messages_state.json). A page it cannot read (LinkedIn changed it) pauses it instead, with messages_structure.txt
written for the fix.

Where the replies go: Bridgelane's paste route, signed in as the account the settings line names (bridgelane.py).
Before LinkedIn is opened, the sign-in to Bridgelane is checked: while Bridgelane cannot take replies, no conversation
is opened. A reply is handed in once: the conversation's address, the message's time and its words are its key, kept
in messages_state.json after it was taken. A reply read but not yet taken waits in that file (which only its owner
can read) and goes first at the next visit.

Usage:
  messages_reader.py --probe             read the page now showing in the reader's tab, go nowhere, print what it is made of (no names, no text)
  messages_reader.py --once              one visit now, for every account
  messages_reader.py                     visits in turn, until stopped
  options: --dry-run (print each reply instead of sending it; nothing is remembered as sent)
           --settings FILE (instead of messages_settings.json beside this script)
           --site URL (read this in place of https://www.linkedin.com; for tests with saved pages)
"""
import collections, datetime, json, os, random, re, subprocess, sys, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ARGV = sys.argv
sys.path.insert(0, HERE)
import brave as B
import searches as SEARCHES
import messages_page as PAGE
import bridgelane as BL
import turns as TURNS

def opt(name, default):
    return type(default)(ARGV[ARGV.index(name) + 1]) if name in ARGV else default

LINKEDIN = 'https://www.linkedin.com'
SITE = opt('--site', LINKEDIN).rstrip('/')
SETTINGS = opt('--settings', os.path.join(HERE, 'messages_settings.json'))
STATE = os.path.join(os.path.dirname(os.path.abspath(SETTINGS)), 'messages_state.json') if '--settings' in ARGV else os.path.join(HERE, 'messages_state.json')
DRY = '--dry-run' in ARGV
SENT_KEPT = 5000               # keys of replies handed in, kept per account (the oldest go first)
POSTS_PROFILE = 'LinkedIn Posts'     # the Brave profile of the posts reader's window (post_reader.py PROFILE)
FAST = bool(os.environ.get('MESSAGES_READER_FAST'))      # tests only: no person's pauses
CLICK = 'in that window choose View > Developer > "Allow JavaScript from Apple Events"'
Off = B.Off
class Stop(Exception): pass     # LinkedIn showed something that ends the run
class Poor(Exception): pass     # the page could not be read well enough to act on: the reader needs a fix first

def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)

def pause(low, high):
    time.sleep(0.2 if FAST else random.uniform(low, high))

def every(): return SEARCHES.setting('minutes_between_message_reads', 30, 15) * 60

def settings():
    with open(SETTINGS) as f: d = json.load(f)
    out = []
    for a in d.get('accounts', []):
        missing = [k for k in ('name', 'brave_profile', 'bridgelane_api', 'bridgelane_site', 'bridgelane_account', 'password_file') if not str(a.get(k) or '').strip()]
        if missing: raise SystemExit(f'{SETTINGS}: the account "{a.get("name", "?")}" has no {", ".join(missing)}')
        out.append(a)
    if not out: raise SystemExit(f'{SETTINGS} names no account')
    if len({a['name'] for a in out}) < len(out) or len({a['brave_profile'] for a in out}) < len(out): raise SystemExit(f'{SETTINGS}: every account needs a name and a Brave profile of its own')
    return out, max(1, min(20, int(d.get('threads_a_visit_at_most', 5))))

def state():
    return TURNS._read(STATE)

def save(s):
    fd = os.open(STATE + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # it can hold replies not handed in yet
    with os.fdopen(fd, 'w') as f: json.dump(s, f, indent=1, ensure_ascii=False)
    os.replace(STATE + '.new', STATE)

# ---- the window and the tab ------------------------------------------------------------------------------------
def window_of(account, a):
    """(the window to read in, the tabs in it that are not this reader's to use). The posts reader's own window for its
    profile, as its state names it; that window is never opened from here, the posts reader does that."""
    if account['brave_profile'] == POSTS_PROFILE:
        posts = TURNS._read(TURNS.POSTS_STATE)
        win = posts.get('window')
        if not win or win not in B.windows(): raise RuntimeError(f'the "{POSTS_PROFILE}" window is not open (the posts reader opens it)')
        return win, {posts.get('tab')}
    if a.get('window') not in B.windows():
        a['window'] = B.new_window(account['brave_profile']); a.pop('tab', None)
        log(f'{account["name"]}: a window was opened in the Brave profile "{account["brave_profile"]}" (window {a["window"]})')
    return a['window'], set()

def own_tab(win, a, theirs):
    """This reader's own tab in that window: the remembered one, or a new one on an empty page. The tab that was
    showing in the window is put back, so the posts reader's page stays the one showing."""
    if a.get('tab') in B.tabs(win) and a.get('tab') not in theirs and a.get('tab_window') == win: return a['tab']
    a.update(tab=B.new_tab(win), tab_window=win)
    return a['tab']

# ---- reading ---------------------------------------------------------------------------------------------------
def READ(end):
    cut = 'h.slice(-2000000)' if end else 'h.slice(0, 2000000)'       # a conversation's newest messages are at its end, a list's newest at its start
    return ('(() => { const m = document.querySelector("main") || document.body; const h = (m && m.outerHTML) || ""; '
            'return JSON.stringify({ href: location.href, title: document.title, hidden: document.visibilityState, leaving: !!window.__readerLeaving, html: ' + cut + ' }); })()')

def load(win, tab, url, ready, end=False):
    """Sends the tab to an address and waits, a minute at most, until `ready(page)` says its content is there. Ends the run on a refusal."""
    B.go(win, tab, url)
    t0, page = time.time(), None
    while time.time() - t0 < 60:
        time.sleep(0.3 if FAST else 2)
        here = B.where(win, tab)
        if here.startswith('http') and PAGE.REFUSAL.search(urllib.parse.urlparse(here).path): raise Stop('LinkedIn showed a sign-in or security page')
        try: page = json.loads(B.js(win, tab, READ(end), timeout=12))
        except Off: raise
        except (RuntimeError, subprocess.TimeoutExpired, ValueError): page = None; continue      # the tab is between two pages
        why = PAGE.refusal(page['href'], page['html'])
        if why: raise Stop(why)
        if page.get('leaving') or not same_page(page['href'], url): page = None; continue
        if ready(page): return page
    if page is None: raise RuntimeError(f'the page {url.replace(SITE, "")} did not load in a minute')
    return page

def same_page(href, url):
    clean = lambda u: u.split('#')[0].split('?')[0].rstrip('/')
    return clean(href) == clean(url)

def visit(win, tab, a, most, today=None):
    """One look at the messages: the list, then each unread conversation. New replies are put in a['outbox']. -> (conversations, unread, opened, replies found)"""
    listed = lambda p: bool(PAGE.conversations(p['html'])) or not PAGE.why_poor([], p['html'])
    page = load(win, tab, SITE + '/messaging/', listed)
    convs = PAGE.conversations(page['html'])
    bad = PAGE.why_poor(convs, page['html'])
    if bad: raise Poor(bad)
    unread = [c for c in convs if c['unread'] and c['address']]
    known = set(a.get('sent', {})) | {r['key'] for r in a.get('outbox', [])}
    today, opened, found = today or datetime.date.today(), 0, 0
    for c in unread[:most]:
        pause(2, 6)                                        # a person reads the list before opening one
        thread = load(win, tab, c['address'].replace(LINKEDIN, SITE), lambda p: bool(PAGE.messages(p['html'], today)), end=True)
        opened += 1
        msgs = PAGE.messages(thread['html'], today)
        if not msgs: raise Poor('a conversation was opened but no message could be read in it')
        for m in PAGE.new_replies(msgs, c['count']):
            key = PAGE.key_of(c['address'], m)
            if key in known: continue
            known.add(key); found += 1
            a.setdefault('outbox', []).append(dict(key=key, conversation=c['address'], name=m['name'] or c['name'], profile=m['profile'], time=m['time'], text=m['text']))
        pause(3, 8)
    return len(convs), len(unread), opened, found

def deliver(account, a, bridgelane):
    """Hands in what waits, oldest first. A reply Bridgelane refuses is said and dropped; when Bridgelane is down the rest waits. -> how many were taken"""
    taken = 0
    for r in list(a.get('outbox', [])):
        if DRY:
            print(f'--- reply (dry run, not sent) for {account["bridgelane_account"]}\nfrom: {r["name"]}\nprofile: {r["profile"] or "not on the page"}\nconversation: {r["conversation"]}\ntime: {r["time"] or "not on the page"}\n{r["text"]}\n---', flush=True)
        else:
            try: bridgelane.paste(r['text'], r['name'])
            except BL.Refused as e: log(f'{account["name"]}: Bridgelane refused a reply of {r["time"] or "unknown time"} ({e}); it is not sent again')
            a.setdefault('sent', {})[r['key']] = int(time.time())
            taken += 1
        a['outbox'].remove(r)
    if DRY: a.pop('outbox', None)
    for k in sorted(a.get('sent', {}), key=a.get('sent', {}).get)[:-SENT_KEPT]: del a['sent'][k]
    return taken

def one_visit(s, account, most, sessions):
    """Bridgelane first, then LinkedIn under the turn's lock, then the hand-in. Raises Stop, Poor, Off as post_reader does."""
    a = s.setdefault('accounts', {}).setdefault(account['name'], {})
    bridgelane = sessions.setdefault(account['name'], BL.Account(account['bridgelane_api'], account['bridgelane_site'], account['bridgelane_account'], account['password_file']))
    if not DRY and not bridgelane.csrf: bridgelane.sign_in()      # nothing is opened on LinkedIn while Bridgelane cannot take what is read
    if not DRY and a.get('outbox'): deliver(account, a, bridgelane); save(s)
    win, theirs = window_of(account, a)
    tab = own_tab(win, a, theirs); save(s)
    with TURNS.visit('messages'):
        refused = False
        try: n, unread, opened, found = visit(win, tab, a, most)
        except Stop: refused = True; raise
        finally:
            save(s)
            if not refused:                                # a refusal's page is left as it is, for the owner to see
                try: B.go(win, tab, 'about:blank')         # an open conversation would mark what arrives later as read
                except Exception: pass
    a['last'] = dict(at=time.strftime('%Y-%m-%d %H:%M'), conversations=n, unread=unread, opened=opened, replies=found)
    said = f'{account["name"]} messages: {n} conversations on the page, {unread} unread, {opened} opened, {found} new replies'
    try:
        taken = deliver(account, a, bridgelane)
        log(said + (', printed, not sent (dry run)' if DRY else f', {taken} handed to Bridgelane'))
    except (BL.Down, BL.NoSignIn) as e:
        log(f'{said}; {len(a.get("outbox", []))} wait to be handed in ({e})')
    finally: save(s)

def structure(html):
    """What the page is made of (class names and counts; no name, no text), kept beside this script for fixing the reader."""
    root = PAGE.tree(html)
    count = collections.Counter(c for n in root.walk() for c in n.cls.split() if c.startswith('msg-'))
    convs = PAGE.conversations(html)
    lines = [f'conversations found: {len(convs)} | unread: {sum(1 for c in convs if c["unread"])} | with an address: {sum(1 for c in convs if c["address"])} | with a name: {sum(1 for c in convs if c["name"])}',
             f'messages found (when a conversation is showing): {len(PAGE.messages(html, datetime.date.today()))}',
             f'links to conversations: {sum(1 for n in root.walk() if n.tag == "a" and PAGE.THREAD.search(n.attrs.get("href", "")))}']
    return lines + [f'{v}\t{k}' for k, v in count.most_common(60)]

def held(e, s, account, word):
    a = s.setdefault('accounts', {}).setdefault(account['name'], {})
    a[word] = f'{time.strftime("%Y-%m-%d %H:%M")} {e}'; save(s)

def wait_for_turn(since):
    """Until the messages reader may visit: asks LinkedIn nothing meanwhile."""
    while True:
        now = time.time()
        posts_last, busy = TURNS.posts_reader(now)
        if TURNS.messages_may_start(now, since, TURNS.last_turn(), posts_last, busy, SEARCHES.visit_gap()): return
        time.sleep(1 if FAST else 5)

def unknown(argv):
    """The words on the command line that are no option of this reader: with one of them it does not start, so a
    mistyped option never begins a run of visits."""
    takes_value, alone = ('--settings', '--site'), ('--probe', '--once', '--dry-run')
    bad, i = [], 1
    while i < len(argv):
        if argv[i] in takes_value and i + 1 < len(argv): i += 2
        elif argv[i] in alone: i += 1
        else: bad.append(argv[i]); i += 1
    return bad

def main():
    bad = unknown(ARGV)
    if bad: sys.exit(f'messages_reader.py: no such option: {" ".join(bad)}. Nothing was started.\n' + __doc__[__doc__.index('Usage:'):])
    accounts, most = settings()
    s = state()
    sessions = {}
    if '--probe' in ARGV:
        for account in accounts:
            a = s.get('accounts', {}).get(account['name'], {})
            win, _ = window_of(account, dict(a))
            if a.get('tab') not in B.tabs(win): print(f'{account["name"]}: the reader has no tab yet; it makes one at its first visit'); continue
            page = json.loads(B.js(win, a['tab'], READ(False)))
            print(f'{account["name"]}: page {page["href"][:100]} | refusal: {PAGE.refusal(page["href"], page["html"]) or "none"} | page is {page["hidden"]}')
            for line in structure(page['html'])[:30]: print('  ', line)
        return
    def run(account):
        """One account's visit. -> False when the account is stopped or paused and waits for the owner."""
        a = s.setdefault('accounts', {}).setdefault(account['name'], {})
        try:
            one_visit(s, account, most, sessions)
        except Off:
            log(f'{account["name"]}: Brave does not let this window be read yet: {CLICK}')
        except Stop as e:
            held(e, s, account, 'stopped')
            log(f'{account["name"]}: STOPPED: {e}. Nothing on that page was touched. Not starting again without the owner\'s word.')
            return False
        except Poor as e:
            try:
                page = json.loads(B.js(a['tab_window'], a['tab'], READ(False)))
                with open(os.path.join(HERE, 'messages_structure.txt'), 'w') as f: f.write(time.strftime('%Y-%m-%d %H:%M') + '\n' + '\n'.join(structure(page['html'])) + '\n')
            except Exception: pass
            held(e, s, account, 'paused')
            log(f'{account["name"]}: PAUSED: {e}. The reader needs a fix (messages_structure.txt); then remove "paused" from messages_state.json.')
            return False
        except BL.NoSignIn as e: log(f'{account["name"]}: not read: {e}')
        except BL.Down as e: log(f'{account["name"]}: not read: {e}; LinkedIn was not opened')
        except (RuntimeError, subprocess.TimeoutExpired) as e: log(f'{account["name"]}: not read ({str(e)[:160]})')
        return True
    live = lambda: [x for x in accounts if not (s.get('accounts', {}).get(x['name'], {}).get('stopped') or s.get('accounts', {}).get(x['name'], {}).get('paused'))]
    for x in accounts:
        why = s.get('accounts', {}).get(x['name'], {})
        if why.get('stopped') or why.get('paused'): log(f'{x["name"]}: not read: {"stopped" if why.get("stopped") else "paused"} earlier ({why.get("stopped") or why.get("paused")}); remove that line from messages_state.json on the owner\'s word')
    if '--once' in ARGV:
        for account in live():
            wait_for_turn(TURNS.want('messages', time.time()))
            run(account)
        TURNS.want('messages')
        return
    log(f'messages reader started: {len(live())} of {len(accounts)} accounts, a read every {every() / 60:g} minutes, at most {most} conversations opened a visit' + (', dry run' if DRY else ''))
    due = {}
    while live():
        now = datetime.datetime.now()
        quiet = SEARCHES.quiet_hours()
        if quiet[0] <= now.hour < quiet[1] or time.time() < SEARCHES.not_before(): time.sleep(300); continue
        waiting = [x for x in live() if time.time() >= due.get(x['name'], 0)]
        if not waiting: time.sleep(30); continue
        account = waiting[0]
        wait_for_turn(TURNS.want('messages', time.time()))
        run(account)
        TURNS.want('messages')
        due[account['name']] = time.time() + every() + random.uniform(0, 120)
    log('every account is stopped or paused: the messages reader ends')

if __name__ == '__main__': main()

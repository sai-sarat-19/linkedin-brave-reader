"""Whose turn it is to visit LinkedIn: the posts reader's or the messages reader's. Both drive the same signed-in
Brave window, and the two must never have a page loading at once.

  turns.lock   held (flock) for the whole of a visit by whichever reader is visiting
  turns.json   when the last visit of either reader began, and whether the messages reader is waiting for a turn

The messages reader takes one of the posts reader's turns: when its read is due it says so (want), the posts reader
then lets its own next turn pass, and the messages reader visits once a whole gap (seconds_between_visits_at_least in
reader_settings.json) has passed since the last visit. A posts reader that does not read this file (a copy from before
this one) keeps visiting every gap; the messages reader sees that in reader_state.json and then visits halfway between
two of its visits instead, never while one is under way.
"""
import contextlib, fcntl, json, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
FILE, LOCK = os.path.join(HERE, 'turns.json'), os.path.join(HERE, 'turns.lock')
POSTS_STATE = os.path.join(HERE, 'reader_state.json')
WANT_LASTS = 20 * 60           # seconds a want stands when its reader has gone away without taking it back
BUSY_LASTS = 15 * 60           # seconds after which a posts visit still marked under way is taken for a reader that died

def _read(path):
    try:
        with open(path) as f: return json.load(f)
    except Exception: return {}

def _write(d):
    with open(FILE + '.new', 'w') as f: json.dump(d, f)
    os.replace(FILE + '.new', FILE)

def want(who, now=None):
    """Says that `who` waits for a turn (kept from its first asking), or with now=None takes it back."""
    d = _read(FILE)
    if now is None: d.pop('want', None)
    elif (d.get('want') or {}).get('who') != who or now - d['want'].get('since', 0) > WANT_LASTS: d['want'] = dict(who=who, since=now)
    else: return d['want']['since']
    _write(d)
    return now

def posts_reader(now):
    """(when the posts reader's last finished visit ended, is one under way) as reader_state.json says."""
    s = _read(POSTS_STATE)
    last = max([float(v) for v in (s.get('done') or {}).values() if isinstance(v, (int, float))] or [0])
    # The state is written when a visit starts ("now") and again when it ends, so the file's age is the visit's age.
    busy = bool(s.get('now')) and now - os.path.getmtime(POSTS_STATE) < BUSY_LASTS
    return last, busy

def messages_may_start(now, want_since, last_turn, posts_last, posts_busy, gap):
    """May the messages reader visit now? Never during a posts visit. After a whole gap since the last visit of either
    reader; or, when the posts reader visited after the want was said (so it does not give its turn away), after half a gap."""
    if posts_busy: return False
    since = now - max(last_turn, posts_last)
    if since >= gap: return True
    return posts_last > want_since and since >= gap / 2

def posts_may_start(now, last_turn, wanted_since, gap):
    """May the posts reader visit now? Not while the messages reader waits for a turn, and a whole gap after the last visit of either."""
    if wanted_since and now - wanted_since < WANT_LASTS: return False
    return now - last_turn >= gap

@contextlib.contextmanager
def visit(who):
    """Holds the lock for one visit and writes down when it began. Waits while the other reader holds it."""
    with open(LOCK, 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            d = _read(FILE); d['last'] = dict(who=who, at=time.time())
            if (d.get('want') or {}).get('who') == who: d.pop('want')
            _write(d)
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)

def last_turn():
    return float((_read(FILE).get('last') or {}).get('at') or 0)

def wanted_by_other(who):
    w = _read(FILE).get('want') or {}
    return float(w.get('since') or 0) if w.get('who') and w.get('who') != who else 0

def wait_for_posts_turn(gap, sleep=time.sleep):
    """The posts reader, before a visit: waits until the messages reader has had the turn it asked for."""
    while not posts_may_start(time.time(), last_turn(), wanted_by_other('posts'), gap()): sleep(5)

"""The post searches (searches.json) and how often each is read, for the reader and its pages."""
import json, os

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'searches.json')
HOUR = 3600
SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'reader_settings.json')
NONE_EVERY = 72 * HOUR         # a search LinkedIn has no results for (an OR search it does not take): tried again after this
NO_RESULTS = 'LinkedIn has no results'

def setting(name, default, least):
    """A number from reader_settings.json (read now, so a change needs no restart), never under `least`."""
    try: v = float(json.load(open(SETTINGS))[name])
    except Exception: v = default
    return max(least, v)

def round_minutes(): return setting('minutes_for_a_round', 15, 10)          # every search's recent posts are read once in this time, one search after another
def slot_seconds(n): return max(12.0, round_minutes() * 60 / max(1, n))   # from one visit's start to the next one's, for n searches in the round
def day_scrolls(): return int(setting('scrolls_a_day', 5000, 0))          # scrolls a day (only a window that is showing can be scrolled on)

def visit_gap(): return setting('seconds_between_visits_at_least', 300, 60)      # from one visit's start to the next one's, whatever is waiting

def check_minutes(): return setting('minutes_between_checks_while_paused', 60, 30)     # while LinkedIn pauses search on the account: one search this often, to see whether it is back
def checks_at_most(): return int(setting('checks_while_paused_at_most', 24, 1))     # after this many checks that still found the pause, the reader stops and waits for the owner

def other_every(): return int(setting('other_lists_every_nth_visit', 5, 2))      # every nth visit is not the live stream's: a deep read, or another filter due again

def not_before():
    """A moment before which no visit is made ("not_before": "2026-12-06 06:00" in the settings), as seconds since 1970; 0 for none."""
    import time
    try: return time.mktime(time.strptime(json.load(open(SETTINGS))['not_before'], '%Y-%m-%d %H:%M'))
    except Exception: return 0

def window_mode():
    """Where the reader's window is kept (the "window" setting):
    "edge" (default): showing, but parked at the right edge of the screen with only a thin strip on it; nothing comes
       to the front. LinkedIn loads more posts only into a page that is showing, so this is what lets a list be scrolled.
    "minimized": in the Dock, as the jobs collector's window; LinkedIn then gives only a search's 3 newest posts.
    "shown": left wherever it is, never moved."""
    try: m = json.load(open(SETTINGS)).get('window')
    except Exception: m = None
    return m if m in ('minimized', 'shown') else 'edge'

def first_posts(): return int(setting('posts_first_read', 100, 9))         # a list's first read goes on until about this many posts (or the list's end)

def quiet_hours():
    """(from, to) hours of the night with no visits, local time: "quiet_hours": [0, 6] in the settings; [0, 0] for none."""
    try:
        a, b = json.load(open(SETTINGS))['quiet_hours']
        return (int(a), int(b)) if 0 <= int(a) <= int(b) <= 12 else (0, 6)
    except Exception: return (0, 6)

def load():
    """-> (every search, core first, in the file's order; the set of core searches)."""
    d = json.load(open(FILE))
    if isinstance(d, list): return d, set(d[:1])
    core = [w for w in d.get('core', []) if isinstance(w, str) and w.strip()]
    more = [w for w in d.get('more', []) if isinstance(w, str) and w.strip() and w not in core]
    return list(dict.fromkeys(core + more)), set(core)

def none(last):
    """Did the last read of that list find that LinkedIn has no results for it?"""
    return str((last or {}).get('why', '')).startswith(NO_RESULTS)

def recent_every(last, is_core=False):
    """Seconds between two reads of a search's recent posts: one round (owner, 2026-12-05: every search every 15 minutes,
    not only the core ones); 3 days for a search LinkedIn has no results for."""
    return NONE_EVERY if none(last) else round_minutes() * 60

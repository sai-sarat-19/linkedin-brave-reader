"""The Brave window, driven with AppleScript the way post_reader.py drives it: every step is one osascript call, and
nothing brings Brave to the front. post_reader.py keeps its own copy of these steps, because it also loads the post
labels, which need files that are not in this repository."""
import json, re, subprocess

APP = 'Brave Browser'
BINARY = '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser'

class Off(Exception): pass      # JavaScript from Apple Events is not allowed in that window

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

def numbers(text):
    return [int(x) for x in re.findall(r'\d+', text)]

def windows():
    return numbers(osa(f'tell application "{APP}" to get id of every window'))

def tabs(win):
    return numbers(osa(f'tell application "{APP}" to get id of every tab of window id {win}'))

def where(win, tab):
    return osa(f'tell application "{APP}" to get URL of tab id {tab} of window id {win}')

def front():
    try: return osa('tell application "System Events" to get name of first application process whose frontmost is true')
    except Exception: return ''

def put_front(name):
    if name and name != APP:
        try:
            if front() != name: osa(f'tell application "System Events" to set frontmost of process "{name}" to true')
        except Exception: pass

def go(win, tab, url):
    """Sends the tab to an address from inside the page: that leaves the window where it is and Brave where it is among
    the apps. Setting the tab's URL would bring Brave to the front; it is used only for a page that runs no JavaScript
    (an error page), and then the app that was in front is put back."""
    try:
        js(win, tab, f'window.__readerLeaving = true; location.assign({json.dumps(url)}); "going"')
    except Off: raise
    except Exception:
        was = front()
        osa(f'tell application "{APP}" to set URL of tab id {tab} of window id {win} to "{url}"')
        put_front(was)

def new_tab(win):
    """A new tab on an empty page in that window. Brave shows a tab it has just made and comes to the front for it
    (seen 2026-12-18), so the tab that was showing and the app that was in front are put back at once, and again
    until they stay: this happens once for a window, since the tab is kept and used again. -> its id"""
    import time
    before, was = tabs(win), front()
    showing = osa(f'tell application "{APP}" to get active tab index of window id {win}').strip()
    osa(f'tell application "{APP}" to tell window id {win} to make new tab with properties {{URL:"about:blank"}}')
    new = [t for t in tabs(win) if t not in before]
    for _ in range(5):
        if showing.isdigit(): osa(f'tell application "{APP}" to set active tab index of window id {win} to {showing}')
        put_front(was)
        time.sleep(0.5)
        if osa(f'tell application "{APP}" to get active tab index of window id {win}').strip() == showing and (not was or front() == was): break
    if len(new) != 1: raise RuntimeError('a new tab did not open')
    return new[0]

def new_window(profile):
    """A new window on an empty page in that Brave profile, with the app that was in front still in front. -> its id"""
    import time
    was, before = front(), set(windows())
    subprocess.Popen([BINARY, f'--profile-directory={profile}', '--new-window', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(10):
        time.sleep(1)
        new = [w for w in windows() if w not in before]
        if new: put_front(was); return new[0]
    raise RuntimeError(f'a window in the Brave profile "{profile}" did not open')

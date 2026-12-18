"""Reads LinkedIn's messages pages out of their HTML: the conversation list, and one conversation.

The page's own HTML is taken from the tab (messages_reader.py) and read here, away from the browser, so the same
code reads a page saved to a file. Nothing here asks LinkedIn for anything.

The page as this was written for (LinkedIn's messaging page, class names starting "msg-"):
  the list     one item per conversation, class "msg-conversation-listitem"; who it is with in
               "...participant-names"; a link whose address holds /messaging/thread/<id>/; an unread conversation
               carries a count ("...unread-count" or a shown "notification-badge") or an "--unread" class
  one thread   one item per message, class "msg-s-message-list__event"; a day heading
               ("msg-s-message-list__time-heading": "Today", "Monday", "Dec 12"); the sender's name and profile link
               at the head of their run of messages ("msg-s-message-group__..."), with the clock time; the text in
               "msg-s-event-listitem__body"; a message somebody else wrote carries "msg-s-event-listitem--other"
LinkedIn changes its pages often. A page these rules do not fit is said to be unreadable (why_poor) and never guessed at.
"""
import datetime, hashlib, re
from html.parser import HTMLParser

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}
UNSEEN = {'script', 'style', 'noscript', 'template', 'svg'}
BLOCKS = {'p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'tr', 'section', 'article', 'ul', 'ol', 'blockquote'}
THREAD = re.compile(r'/messaging/thread/([A-Za-z0-9_=%:,().-]{6,200})')
PROFILE = re.compile(r'^(?:https://www\.linkedin\.com)?/in/([^/?#]{2,120})')
REFUSAL = re.compile(r'/checkpoint|/authwall|/uas/login|/login|/signup|/security|captcha', re.I)
WARNING = re.compile(r'unusual (?:search )?(?:activity|traffic)[^.]{0,80}|(?:has|have) been (?:paused|limited|restricted)[^.]{0,60}|temporarily restricted|'
                     r'account (?:has been |is )?restricted|security verification|too many requests|quick security check|verify (?:your identity|it\'s you|you\'re (?:a )?human)', re.I)
SIGN_IN = re.compile(r'sign in to (?:linkedin|view|continue)|join linkedin|forgot password\?|new to linkedin\?', re.I)
MOST_TEXT = 8000               # characters of one message Bridgelane's intake takes

class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, attrs, parent, []
    @property
    def cls(self): return self.attrs.get('class') or ''
    def walk(self):
        for k in self.kids:
            if isinstance(k, Node):
                yield k
                yield from k.walk()
    def all(self, part, tag=None):
        """Every element below whose class holds `part` (and whose tag is `tag`, when given)."""
        return [n for n in self.walk() if part in n.cls and (tag is None or n.tag == tag)]
    def first(self, *parts):
        for part in parts:
            got = self.all(part)
            if got: return got[0]
        return None
    def up(self, tag):
        n = self.parent
        while n is not None and n.tag != tag: n = n.parent
        return n
    def text(self):
        """The words a person sees, a new line where the page starts one."""
        out = []
        def add(n):
            for k in n.kids:
                if isinstance(k, str): out.append(k)
                elif k.tag in UNSEEN or 'visually-hidden' in k.cls: continue
                elif k.tag == 'br': out.append('\n')
                else:
                    if k.tag in BLOCKS: out.append('\n')
                    add(k)
                    if k.tag in BLOCKS: out.append('\n')
        add(self)
        lines = [re.sub(r'[ \t\r\f\v\u00a0]+', ' ', l).strip() for l in ''.join(out).split('\n')]
        return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()

class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.at = Node('root', {}, None)
    def handle_starttag(self, tag, attrs):
        n = Node(tag, {k: (v or '') for k, v in attrs}, self.at)
        self.at.kids.append(n)
        if tag not in VOID: self.at = n
    def handle_startendtag(self, tag, attrs):
        self.at.kids.append(Node(tag, {k: (v or '') for k, v in attrs}, self.at))
    def handle_endtag(self, tag):
        n = self.at
        while n is not None and n.tag != tag: n = n.parent
        if n is not None and n.parent is not None: self.at = n.parent
    def handle_data(self, data):
        self.at.kids.append(data)

def tree(html):
    t = _Tree(); t.feed(html or ''); t.close()
    return t.root

def refusal(href, html):
    """Why LinkedIn's page ends the run for good, or ''. A sign-in page, a security check, or a warning in the page's words."""
    from urllib.parse import urlparse
    path = urlparse(href or '').path
    if (href or '').startswith('http') and REFUSAL.search(path): return f'LinkedIn showed a sign-in or security page ({path})'
    root = tree(html)
    words = root.text()
    if not root.all('msg-'):                              # a messages page holds the messages' own boxes; a page without them is judged by its words
        if SIGN_IN.search(words) or any(n.attrs.get('type') == 'password' for n in root.walk()):
            return 'LinkedIn showed a sign-in page where the messages should be'
    m = WARNING.search(words)
    if m and not root.all('msg-s-message-list') and not root.all('msg-conversation'):
        return 'LinkedIn showed a warning: "' + re.sub(r'\s+', ' ', m.group(0)) + '"'
    return ''

def thread_address(href):
    """https://www.linkedin.com/messaging/thread/<id>/ from any link to a conversation, without what follows the id; or None."""
    m = THREAD.search(href or '')
    return f'https://www.linkedin.com/messaging/thread/{m.group(1)}/' if m else None

def profile_address(href):
    m = PROFILE.match((href or '').strip())
    return f'https://www.linkedin.com/in/{m.group(1)}/' if m else None

def conversations(html):
    """The conversations the list shows, in the page's order:
    [{address, name, unread (True/False), count (how many new messages the page states, or None), snippet, shown_time}].
    A conversation whose address the page does not hold has address None: it cannot be opened without a click, so it is never opened."""
    root, out, seen = tree(html), [], set()
    items = root.all('msg-conversation-listitem', 'li') or root.all('msg-conversations-container__convo-item', 'li')
    if not items:                                         # the class names changed: every list item that links to a conversation
        items = [n for n in root.walk() if n.tag == 'li' and any(THREAD.search(a.attrs.get('href', '')) for a in n.walk() if a.tag == 'a')]
    for li in items:
        if id(li) in seen or any(id(p) in seen for p in _ups(li)): continue
        seen.add(id(li))
        address = next((thread_address(a.attrs.get('href')) for a in li.walk() if a.tag == 'a' and THREAD.search(a.attrs.get('href', ''))), None)
        name = li.first('participant-names', 'msg-conversation-card__title')
        badge = [b for b in li.all('unread-count') + li.all('notification-badge--show')]
        number = next((int(m.group(0)) for b in badge for m in [re.search(r'\d+', _plain(b))] if m), None)
        unread = bool(badge) or any('--unread' in n.cls for n in [li, *li.walk()])
        snippet, when = li.first('message-snippet'), li.first('time-stamp')
        out.append(dict(address=address, name=_plain(name) if name else '', unread=unread, count=number,
                        snippet=_plain(snippet) if snippet else '', shown_time=_plain(when) if when else ''))
    return out

def _ups(n):
    while n.parent is not None:
        n = n.parent
        yield n

def _plain(n):
    """An element's words on one line, the words kept for screen readers too (a badge's number is often only there)."""
    out = []
    def add(x):
        for k in x.kids:
            if isinstance(k, str): out.append(k)
            elif k.tag not in UNSEEN: add(k)
    add(n)
    return re.sub(r'\s+', ' ', ' '.join(out)).strip()

DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']

def day_of(heading, today):
    """The day a thread's heading names ("Today", "Yesterday", "Monday", "Dec 12", "Dec 12, 2025"), on or before `today`; or None."""
    h = re.sub(r'\s+', ' ', heading or '').strip().lower()
    if h == 'today': return today
    if h == 'yesterday': return today - datetime.timedelta(days=1)
    if h in DAYS:                                         # the last such weekday before today (today itself reads "Today")
        back = (today.weekday() - DAYS.index(h)) % 7 or 7
        return today - datetime.timedelta(days=back)
    m = re.match(r'([a-z]{3})[a-z]*\.? (\d{1,2})(?:, (\d{4}))?$', h)
    if m and m.group(1) in MONTHS:
        month, day = MONTHS.index(m.group(1)) + 1, int(m.group(2))
        try:
            if m.group(3): return datetime.date(int(m.group(3)), month, day)
            d = datetime.date(today.year, month, day)
            return d if d <= today else datetime.date(today.year - 1, month, day)   # no year shown: the last such day
        except ValueError: return None
    return None

def clock_of(shown):
    """(hour, minute) from "3:42 PM" or "15:42"; or None."""
    m = re.search(r'(\d{1,2}):(\d{2})\s*([ap])\.?m\.?', shown or '', re.I)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == 'p' else 0)
        return (h, int(m.group(2))) if int(m.group(2)) < 60 else None
    m = re.search(r'\b(\d{1,2}):(\d{2})\b', shown or '')
    return (int(m.group(1)), int(m.group(2))) if m and int(m.group(1)) < 24 and int(m.group(2)) < 60 else None

def messages(html, today):
    """Every message the conversation's page shows, oldest first:
    [{name, profile, time ("2026-12-18T15:42", local, or '' when the page did not say), text, other (True: somebody else wrote it), urn}].
    A sender's name, profile and clock time stand at the head of their run of messages and hold for the ones that follow."""
    root, out = tree(html), []
    day, name, profile, clock, other = None, '', None, None, None
    events = root.all('msg-s-message-list__event', 'li') or [n for n in root.walk() if n.tag == 'li' and n.all('msg-s-event-listitem')]
    for li in events:
        heading = li.first('msg-s-message-list__time-heading')
        if heading is not None: day = day_of(_plain(heading), today) or day
        head = li.first('msg-s-message-group__meta', 'msg-s-message-group__name')
        if head is not None:
            who = li.first('msg-s-message-group__name', 'msg-s-message-group__profile-link')
            name = _plain(who) if who is not None else name
            link = next((profile_address(a.attrs.get('href')) for a in li.walk() if a.tag == 'a' and profile_address(a.attrs.get('href'))), None)
            profile = link
            stamp = li.first('msg-s-message-group__timestamp')
            clock = clock_of(_plain(stamp)) if stamp is not None else None
        box = li.first('msg-s-event-listitem')
        body = li.first('msg-s-event-listitem__body', 'msg-s-event__content')
        if box is None or body is None: continue
        mark = [n for n in [box, *box.walk()] if 'msg-s-event-listitem--other' in n.cls]
        other = bool(mark) if head is not None or other is None else (bool(mark) or other)
        text = body.text()
        if not text: continue
        when = datetime.datetime.combine(day, datetime.time(*clock)).strftime('%Y-%m-%dT%H:%M') if day and clock else ''
        urn = next((n.attrs[a] for n in [li, *li.walk()] for a in ('data-event-urn', 'data-urn') if n.attrs.get(a)), '')
        out.append(dict(name=name, profile=profile, time=when, text=text[:MOST_TEXT], other=other, urn=urn))
    return out

def new_replies(msgs, count=None):
    """The messages to pass on: what somebody else wrote after the account's own last message, and when the list
    stated how many are new, only that many, the newest."""
    run = []
    for m in msgs:
        run = run + [m] if m['other'] else []
    return run[-count:] if count else run

def key_of(address, m):
    """What makes a message the same one at the next read: its conversation, its time, and its own words."""
    digest = hashlib.sha256((m.get('urn') or m['text']).encode('utf-8')).hexdigest()[:16]
    return f'{address}|{m["time"]}|{digest}'

def why_poor(convs, html):
    """Why the list could not be read well enough to act on, or ''."""
    if not convs:
        return '' if re.search(r'no messages|start a (?:new )?conversation', tree(html).text(), re.I) else 'no conversation was found on the messages page'
    unread = [c for c in convs if c['unread']]
    if unread and not any(c['address'] for c in unread): return 'the unread conversations on the page carry no address, and nothing is clicked to open one'
    if not any(c['name'] for c in convs): return 'no conversation\'s name could be read'
    return ''

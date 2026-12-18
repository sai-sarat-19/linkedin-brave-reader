"""Tests of the messages reader, on the pages in tests/pages (see its README for where they come from).

Each test names the asked-for behaviour it guards. Run from this folder's parent:
  python3 -m unittest discover -s tests -v
"""
import datetime, http.server, json, os, sys, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
os.environ['MESSAGES_READER_FAST'] = '1'
import bridgelane as BL
import messages_page as PAGE
import messages_reader as READER
import serve_pages
import turns as TURNS

def page(name):
    with open(os.path.join(HERE, 'pages', name), encoding='utf-8') as f: return f.read()
TODAY = datetime.date(2026, 12, 18)                       # a Friday
ONE = 'https://www.linkedin.com/messaging/thread/2-ZmFrZS10aHJlYWQtb25lLWZvci10ZXN0cw==/'
TWO = 'https://www.linkedin.com/messaging/thread/2-ZmFrZS10aHJlYWQtdHdvLWZvci10ZXN0cw==/'
RATE = 'The client can do $70 an hour on C2C.\nIt is hybrid, three days a week in Austin.'
RESUME = 'Can you share your updated resume and your work authorization? You can also email me at priya.raman@vendor.example'
DALLAS = 'Are you open to a C2C role in Dallas? Six months, Java and Spring Boot.'

class ThePages(unittest.TestCase):
    def test_the_list_names_each_conversation_its_address_and_what_is_unread(self):
        """Asked: "reads the conversation list" and opens "each conversation with unread messages by address"."""
        got = [(c['name'], c['address'], c['unread'], c['count']) for c in PAGE.conversations(page('list.html'))]
        self.assertEqual(got, [
            ('Priya Raman', ONE, True, 2),
            ('Daniel Okafor', TWO, True, None),
            ('Mei Tanaka', 'https://www.linkedin.com/messaging/thread/2-ZmFrZS10aHJlYWQtdGhyZWUtYWxyZWFkeS1yZWFk/', False, None),
            ('Sponsored: Northwind Courses', None, True, None),
        ])

    def test_a_conversation_gives_who_wrote_their_profile_the_whole_message_and_its_time(self):
        """Asked: "read who wrote (name, profile address), the new messages whole and their time"."""
        new = PAGE.new_replies(PAGE.messages(page('thread_unread.html'), TODAY), 2)
        self.assertEqual([(m['name'], m['profile'], m['time'], m['text']) for m in new], [
            ('Priya Raman', 'https://www.linkedin.com/in/priya-raman-example/', '2026-12-18T15:41', RATE),
            ('Priya Raman', 'https://www.linkedin.com/in/priya-raman-example/', '2026-12-18T15:41', RESUME),
        ])

    def test_only_what_came_after_the_accounts_own_last_message_is_new(self):
        """Asked: "the new messages": the other person's first message was answered by the account already."""
        msgs = PAGE.messages(page('thread_unread.html'), TODAY)
        self.assertEqual([m['other'] for m in msgs], [True, False, True, True])
        self.assertEqual([m['text'] for m in PAGE.new_replies(msgs)], [RATE, RESUME])
        self.assertEqual([m['text'] for m in PAGE.new_replies(msgs, 1)], [RESUME])

    def test_a_day_heading_becomes_the_day_it_names(self):
        """Asked: the messages' "time": the page shows "Monday" or "Dec 14", the key and the dry run need the day."""
        self.assertEqual(PAGE.day_of('Today', TODAY), datetime.date(2026, 12, 18))
        self.assertEqual(PAGE.day_of('Monday', TODAY), datetime.date(2026, 12, 14))
        self.assertEqual(PAGE.day_of('Friday', TODAY), datetime.date(2026, 12, 11))
        self.assertEqual(PAGE.day_of('Dec 28', TODAY), datetime.date(2025, 12, 28))
        self.assertEqual(PAGE.clock_of('11:15 AM'), (11, 15))
        self.assertEqual(PAGE.clock_of('12:05 AM'), (0, 5))
        self.assertEqual(PAGE.messages(page('thread_second.html'), TODAY)[0]['time'], '2026-12-14T11:15')

    def test_a_sign_in_page_or_security_address_ends_the_run_and_a_messages_page_does_not(self):
        """Asked: "It stops for good at a sign-in page, security check or warning"."""
        self.assertEqual(PAGE.refusal('https://www.linkedin.com/messaging/', page('sign_in.html')), 'LinkedIn showed a sign-in page where the messages should be')
        self.assertEqual(PAGE.refusal('https://www.linkedin.com/checkpoint/challenge/abc', '<main></main>'), 'LinkedIn showed a sign-in or security page (/checkpoint/challenge/abc)')
        self.assertEqual(PAGE.refusal('https://www.linkedin.com/messaging/', '<main><h1>Let\'s do a quick security check</h1></main>'), 'LinkedIn showed a warning: "quick security check"')
        self.assertEqual(PAGE.refusal('https://www.linkedin.com/messaging/', page('list.html')), '')
        self.assertEqual(PAGE.refusal(ONE, page('thread_unread.html')), '')

    def test_a_list_whose_unread_conversations_have_no_address_is_not_acted_on(self):
        """Asked: "Nothing is sent, liked, clicked or typed": without an address a conversation could only be opened by a click."""
        only = [c for c in PAGE.conversations(page('list.html')) if c['address'] is None]
        self.assertEqual(PAGE.why_poor(only, ''), 'the unread conversations on the page carry no address, and nothing is clicked to open one')
        self.assertEqual(PAGE.why_poor(PAGE.conversations(page('list.html')), ''), '')

class Browser:
    """Stands in for the Brave tab: answers each address with its saved page, and keeps where the reader went."""
    def __init__(self, sign_in_at=None):
        self.went, self.url, self.sign_in_at = [], 'about:blank', sign_in_at
    def install(self, test):
        for name in ('go', 'where', 'js', 'tabs', 'windows', 'new_tab'):
            real = getattr(READER.B, name)
            setattr(READER.B, name, getattr(self, name))
            test.addCleanup(setattr, READER.B, name, real)
    def go(self, win, tab, url): self.url = url; self.went.append(url)
    def where(self, win, tab): return self.url
    def tabs(self, win): return [7, 8]
    def windows(self): return [1]
    def new_tab(self, win): return 8
    def js(self, win, tab, code, timeout=40):
        path = self.url.replace(READER.SITE, '')
        name = serve_pages.page_for(path, sign_in=self.sign_in_at is not None and len(self.went) >= self.sign_in_at)
        return json.dumps(dict(href=self.url, title='', hidden='visible', leaving=False, html=page(name) if name else ''))

class TheVisit(unittest.TestCase):
    def test_only_unread_conversations_with_an_address_are_opened_and_each_reply_is_kept_once(self):
        """Asked: "opens each conversation with unread messages by address" and "Each reply goes once"."""
        b = Browser(); b.install(self)
        a = {}
        self.assertEqual(READER.visit(1, 8, a, most=5, today=TODAY), (4, 2, 2, 3))
        self.assertEqual(b.went, [READER.SITE + '/messaging/', ONE.replace(READER.LINKEDIN, READER.SITE), TWO.replace(READER.LINKEDIN, READER.SITE)])
        self.assertEqual([(r['conversation'], r['name'], r['profile'], r['time'], r['text']) for r in a['outbox']], [
            (ONE, 'Priya Raman', 'https://www.linkedin.com/in/priya-raman-example/', '2026-12-18T15:41', RATE),
            (ONE, 'Priya Raman', 'https://www.linkedin.com/in/priya-raman-example/', '2026-12-18T15:41', RESUME),
            (TWO, 'Daniel Okafor', 'https://www.linkedin.com/in/daniel-okafor-example/', '2026-12-14T11:15', DALLAS),
        ])
        self.assertEqual(READER.visit(1, 8, a, most=5, today=TODAY), (4, 2, 2, 0))
        self.assertEqual(len(a['outbox']), 3)

    def test_at_most_the_set_number_of_conversations_is_opened_in_one_visit(self):
        """Asked: the reader keeps to a pace: threads_a_visit_at_most."""
        b = Browser(); b.install(self)
        self.assertEqual(READER.visit(1, 8, {}, most=1, today=TODAY), (4, 2, 1, 2))
        self.assertEqual(len(b.went), 2)

    def test_a_sign_in_page_stops_the_visit_before_any_conversation_is_opened(self):
        """Asked: "It stops for good at a sign-in page ... as post_reader.py does"."""
        b = Browser(sign_in_at=1); b.install(self)
        a = {}
        with self.assertRaises(READER.Stop) as stop: READER.visit(1, 8, a, most=5, today=TODAY)
        self.assertEqual(str(stop.exception), 'LinkedIn showed a sign-in page where the messages should be')
        self.assertEqual(b.went, [READER.SITE + '/messaging/'])
        self.assertEqual(a, {})

    def test_a_word_that_is_no_option_keeps_the_reader_from_starting(self):
        # Found in this change's own check: "--help" began the run of visits, since unknown words were passed over.
        self.assertEqual(READER.unknown(['messages_reader.py', '--help']), ['--help'])
        self.assertEqual(READER.unknown(['messages_reader.py', '--once', '--dry-run', '--site', 'http://127.0.0.1:1', '--settings', 'a.json']), [])
        self.assertEqual(READER.unknown(['messages_reader.py', '--site']), ['--site'])

    def test_the_reader_makes_a_tab_of_its_own_and_never_takes_the_posts_readers(self):
        """Asked: "It opens a tab of its own there and never touches the posts reader's tab or other tabs"."""
        b = Browser(); b.install(self)
        a = {'tab': 7, 'tab_window': 1}                    # 7 is the posts reader's tab
        self.assertEqual(READER.own_tab(1, a, theirs={7}), 8)
        self.assertEqual(READER.own_tab(1, a, theirs={7}), 8)

class Bridgelane(http.server.BaseHTTPRequestHandler):
    """Stands in for Bridgelane's API: keeps every call it was sent, and answers as its API does."""
    calls, end_session_once, refuse = [], False, False
    def answer(self, code, body, cookie=None):
        raw = json.dumps(body).encode()
        self.send_response(code); self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(raw)))
        if cookie: self.send_header('set-cookie', cookie)
        self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        Bridgelane.calls.append(('GET', self.path, self.headers.get('cookie'), None))
        self.answer(200, {'csrfToken': 'page-token-1'})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('content-length') or 0)) or b'null')
        Bridgelane.calls.append(('POST', self.path, self.headers.get('cookie'), dict(origin=self.headers.get('origin'), csrf=self.headers.get('x-csrf-token'), body=body)))
        if self.path == '/api/sign-in':
            return self.answer(200, {}, 'bl_session=s1; Path=/; HttpOnly') if body.get('password') == 'right words' else self.answer(401, {'error': {'code': 'bad_credentials', 'message': 'Wrong email or password.'}})
        if Bridgelane.end_session_once: Bridgelane.end_session_once = False; return self.answer(401, {'error': {'code': 'not_signed_in', 'message': 'Sign in.'}})
        if Bridgelane.refuse: return self.answer(400, {'error': {'code': 'invalid_request', 'message': 'Paste the message\'s text.'}})
        self.answer(201, {'id': 'kept-1'})
    def log_message(self, *a): pass

class TheHandIn(unittest.TestCase):
    def setUp(self):
        Bridgelane.calls, Bridgelane.end_session_once, Bridgelane.refuse = [], False, False
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Bridgelane)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.word = os.path.join(self.dir.name, 'password')
        fd = os.open(self.word, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'w') as f: f.write('right words\n')
        self.api = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.account = BL.Account(self.api, 'http://127.0.0.1:4100', 'consultant@firm.example', self.word)

    def test_a_reply_is_pasted_as_the_signed_in_account_with_the_sites_origin_and_page_token(self):
        """Asked: each reply goes "to SCR-79's intake in the people service ... for the Bridgelane account named in its settings"."""
        self.assertEqual(self.account.paste(RATE, 'Priya Raman'), 'kept-1')
        self.assertEqual(Bridgelane.calls, [
            ('POST', '/api/sign-in', None, dict(origin='http://127.0.0.1:4100', csrf=None, body={'email': 'consultant@firm.example', 'password': 'right words'})),
            ('GET', '/api/me', 'bl_session=s1', None),
            ('POST', '/api/people/inbox/paste', 'bl_session=s1', dict(origin='http://127.0.0.1:4100', csrf='page-token-1', body={'text': RATE, 'from': 'Priya Raman'})),
        ])

    def test_a_session_that_ended_is_signed_in_again_once_and_the_reply_still_goes_once(self):
        """Asked: "Each reply goes once": a 401 must neither lose the reply nor paste it twice."""
        self.account.paste(DALLAS, 'Daniel Okafor')
        Bridgelane.calls, Bridgelane.end_session_once = [], True
        self.account.paste(RESUME, 'Priya Raman')
        self.assertEqual([(c[0], c[1]) for c in Bridgelane.calls], [('POST', '/api/people/inbox/paste'), ('POST', '/api/sign-in'), ('GET', '/api/me'), ('POST', '/api/people/inbox/paste')])

    def test_a_password_file_others_can_read_is_not_used(self):
        """Asked by the build's own rule: the account's password is kept where only its owner reads it."""
        os.chmod(self.word, 0o644)
        with self.assertRaises(BL.NoSignIn): self.account.paste(RATE, 'Priya Raman')
        self.assertEqual(Bridgelane.calls, [])

    def test_what_waits_is_handed_in_once_and_never_again(self):
        """Asked: "Each reply goes once, keyed by conversation address and message time"."""
        b = Browser(); b.install(self)
        a = {}
        account = dict(name='main', bridgelane_account='consultant@firm.example')
        READER.visit(1, 8, a, most=5, today=TODAY)
        self.assertEqual(READER.deliver(account, a, self.account), 3)
        READER.visit(1, 8, a, most=5, today=TODAY)
        self.assertEqual(READER.deliver(account, a, self.account), 0)
        pasted = [c[3]['body'] for c in Bridgelane.calls if c[1] == '/api/people/inbox/paste']
        self.assertEqual(pasted, [{'text': RATE, 'from': 'Priya Raman'}, {'text': RESUME, 'from': 'Priya Raman'}, {'text': DALLAS, 'from': 'Daniel Okafor'}])
        self.assertEqual(a.get('outbox'), [])

    def test_a_reply_waits_while_bridgelane_is_down_and_goes_at_the_next_visit(self):
        """Asked: "Each reply goes once": opening a conversation marks it read on LinkedIn, so a reply read must not be lost."""
        b = Browser(); b.install(self)
        a = {}
        READER.visit(1, 8, a, most=5, today=TODAY)
        down = BL.Account('http://127.0.0.1:9', 'http://127.0.0.1:4100', 'consultant@firm.example', self.word, timeout=2)
        with self.assertRaises(BL.Down): READER.deliver(dict(name='main', bridgelane_account='x'), a, down)
        self.assertEqual(len(a['outbox']), 3)
        self.assertEqual(READER.deliver(dict(name='main', bridgelane_account='x'), a, self.account), 3)

    def test_a_reply_bridgelane_refuses_is_dropped_and_not_sent_again(self):
        """Asked: "Each reply goes once": a reply the intake says no to would otherwise be sent at every visit."""
        b = Browser(); b.install(self)
        a = {}
        READER.visit(1, 8, a, most=1, today=TODAY)
        Bridgelane.refuse = True
        READER.deliver(dict(name='main', bridgelane_account='x'), a, self.account)
        Bridgelane.calls, Bridgelane.refuse = [], False
        READER.visit(1, 8, a, most=1, today=TODAY)
        READER.deliver(dict(name='main', bridgelane_account='x'), a, self.account)
        self.assertEqual([c[1] for c in Bridgelane.calls if c[1] == '/api/people/inbox/paste'], [])

class TheTurns(unittest.TestCase):
    GAP = 600
    def test_the_messages_reader_never_visits_during_a_posts_visit(self):
        """Asked: "so the two tabs never visit at once"."""
        self.assertFalse(TURNS.messages_may_start(now=10_000, want_since=0, last_turn=0, posts_last=0, posts_busy=True, gap=self.GAP))

    def test_the_messages_reader_takes_a_whole_turn_from_a_posts_reader_that_waits_for_it(self):
        """Asked: "it takes one of the posts reader's turns (reader_settings.json pace ...)"."""
        self.assertFalse(TURNS.messages_may_start(now=10_599, want_since=10_100, last_turn=10_000, posts_last=10_000, posts_busy=False, gap=self.GAP))
        self.assertTrue(TURNS.messages_may_start(now=10_600, want_since=10_100, last_turn=10_000, posts_last=10_000, posts_busy=False, gap=self.GAP))
        self.assertFalse(TURNS.posts_may_start(now=10_600, last_turn=10_000, wanted_since=10_100, gap=self.GAP))
        self.assertFalse(TURNS.posts_may_start(now=11_199, last_turn=10_600, wanted_since=0, gap=self.GAP))
        self.assertTrue(TURNS.posts_may_start(now=11_200, last_turn=10_600, wanted_since=0, gap=self.GAP))

    def test_beside_a_posts_reader_that_keeps_visiting_the_messages_reader_goes_halfway_between_two_visits(self):
        """Asked: the build does not change the running posts reader, which knows nothing of turns."""
        self.assertFalse(TURNS.messages_may_start(now=10_899, want_since=10_100, last_turn=0, posts_last=10_600, posts_busy=False, gap=self.GAP))
        self.assertTrue(TURNS.messages_may_start(now=10_900, want_since=10_100, last_turn=0, posts_last=10_600, posts_busy=False, gap=self.GAP))

if __name__ == '__main__': unittest.main()

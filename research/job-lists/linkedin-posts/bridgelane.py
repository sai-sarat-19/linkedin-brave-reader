"""Hands a LinkedIn reply to Bridgelane as the person themselves would: signed in as their own account, through the
paste box's route (POST /api/people/inbox/paste), which is the only way a LinkedIn message gets into a person's inbox
from outside their Gmail. The reply then shows as a card on You > My day.

Bridgelane takes a session, not a token, on that route (a person's own records answer to no token), so the account's
password is read from a file only its owner can read (mode 600), named in messages_settings.json. It is never taken
from the command line, printed or logged. The session's cookie is kept in memory only.

The route takes the message's text and the sender's name. It has no place for the sender's profile address, the
conversation's address or the message's own time: the card is dated when it is handed in.
"""
import http.cookiejar, json, os, stat, urllib.error, urllib.request

MOST_FROM, MOST_TEXT = 120, 8000

class Refused(Exception): pass     # Bridgelane answered no to this one message (400, 409, 413): sending it again changes nothing
class Down(Exception): pass        # Bridgelane did not answer, or not now: the reply waits and is sent at the next visit
class NoSignIn(Exception): pass    # the account or its password is not taken: nothing is sent until the settings are right

def password_from(path):
    path = os.path.expanduser(path or '')
    if not path or not os.path.isfile(path): raise NoSignIn(f'the password file {path or "(none named)"} is not there')
    if stat.S_IMODE(os.stat(path).st_mode) & 0o077: raise NoSignIn(f'the password file {path} can be read by others: run chmod 600 on it')
    with open(path) as f: word = f.read().strip('\r\n')
    if not word: raise NoSignIn(f'the password file {path} is empty')
    return word

class Account:
    """One Bridgelane account: `api` is the address the API answers at, `site` the website's own address (a change is
    taken only when it names that origin)."""
    def __init__(self, api, site, email, password_file, timeout=30):
        self.api, self.site, self.email, self.password_file, self.timeout = api.rstrip('/'), site.rstrip('/'), email, password_file, timeout
        self.jar = http.cookiejar.CookieJar()
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = None

    def _call(self, method, path, body=None):
        headers = {'origin': self.site, 'accept': 'application/json'}
        if body is not None: headers['content-type'] = 'application/json'
        if self.csrf and method != 'GET': headers['x-csrf-token'] = self.csrf
        req = urllib.request.Request(self.api + path, data=None if body is None else json.dumps(body).encode('utf-8'), headers=headers, method=method)
        try:
            with self.http.open(req, timeout=self.timeout) as r: return r.status, json.loads(r.read() or b'null')
        except urllib.error.HTTPError as e:
            try: answer = json.loads(e.read() or b'null')
            except Exception: answer = None
            return e.code, answer
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Down(f'Bridgelane at {self.api} did not answer ({str(getattr(e, "reason", e))[:120]})')

    def sign_in(self):
        self.jar.clear(); self.csrf = None
        code, answer = self._call('POST', '/api/sign-in', {'email': self.email, 'password': password_from(self.password_file)})
        if code in (400, 401, 403): raise NoSignIn(f'Bridgelane did not take the sign-in of {self.email} ({code}: {_words(answer)})')
        if code >= 300: raise Down(f'Bridgelane answered {code} to the sign-in')
        code, me = self._call('GET', '/api/me')
        if code != 200 or not (me or {}).get('csrfToken'): raise Down(f'Bridgelane answered {code} when asked who is signed in')
        self.csrf = me['csrfToken']

    def paste(self, text, sender):
        """One reply into the account's inbox. -> the id Bridgelane gave it."""
        body = {'text': text[:MOST_TEXT], 'from': (sender or 'LinkedIn member')[:MOST_FROM]}
        for attempt in (1, 2):
            if not self.csrf: self.sign_in()
            code, answer = self._call('POST', '/api/people/inbox/paste', body)
            if code == 401 and attempt == 1: self.csrf = None; continue          # the session ended: signed in again, once
            break
        if code in (200, 201): return (answer or {}).get('id') or ''
        if code in (400, 409, 413, 422): raise Refused(f'{code}: {_words(answer)}')
        if code in (401, 403): raise NoSignIn(f'Bridgelane refused {self.email} at the paste route ({code}: {_words(answer)})')
        raise Down(f'Bridgelane answered {code} to a reply')

def _words(answer):
    e = (answer or {}).get('error') if isinstance(answer, dict) else None
    if isinstance(e, dict): return str(e.get('message') or e.get('code') or '')[:200]
    return str((answer or {}).get('message') or e or '')[:200] if isinstance(answer, dict) else ''

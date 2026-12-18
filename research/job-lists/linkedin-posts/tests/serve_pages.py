"""Serves the saved messages pages at the addresses LinkedIn uses, on this computer only, for a run with --site.

  serve_pages.py PORT [--sign-in]      /messaging/ is the list, /messaging/thread/<id>/ a conversation;
                                       with --sign-in every address shows the sign-in page instead
"""
import http.server, os, sys

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pages')
THREADS = {'2-ZmFrZS10aHJlYWQtb25lLWZvci10ZXN0cw==': 'thread_unread.html', '2-ZmFrZS10aHJlYWQtdHdvLWZvci10ZXN0cw==': 'thread_second.html'}

def page_for(path, sign_in=False):
    """The saved page's file name for an address, or None."""
    path = path.split('?')[0].rstrip('/')
    if sign_in: return 'sign_in.html'
    if path == '/messaging': return 'list.html'
    if path.startswith('/messaging/thread/'): return THREADS.get(path.rsplit('/', 1)[1])
    return None

class Handler(http.server.BaseHTTPRequestHandler):
    sign_in = False
    def do_GET(self):
        name = page_for(self.path, self.sign_in)
        body = open(os.path.join(PAGES, name), 'rb').read() if name else b'not here'
        self.send_response(200 if name else 404)
        self.send_header('content-type', 'text/html; charset=utf-8'); self.send_header('content-length', str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): print(self.command, self.path, flush=True)

if __name__ == '__main__':
    Handler.sign_in = '--sign-in' in sys.argv
    http.server.ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()

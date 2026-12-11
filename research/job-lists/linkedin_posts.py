"""LinkedIn posts saved by the post saver extension (apps/extension/linkedin-post-saver), as an Excel file.

Reads every lnposts-*.json in Downloads (the owner searches and scrolls, signed in; the extension saves what the
page showed) and linkedin-posts/auto.jsonl (what post_reader.py read by itself in the signed-in window), joins them with what earlier runs kept (linkedin-posts/all.jsonl, add-only), and writes an Excel:
job posts that name Java, every post, and the recruiter addresses one per row. Nothing is asked of LinkedIn and
nothing is deleted: the files in Downloads stay where they are.

Usage: linkedin_posts.py [--from DIR] [--out DIR]
  --from  where the lnposts files are (default ~/Downloads)
  --out   where the Excel file and the kept posts go (default: this folder)
"""
import collections, datetime, glob, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ARGV, sys.argv = sys.argv, sys.argv[:1]              # java_list reads its own options from the command line
import java_list as J
import f2f_count as F
import xlsx_out
sys.argv = ARGV

SRC = os.path.expanduser(sys.argv[sys.argv.index('--from') + 1]) if '--from' in sys.argv else os.path.expanduser('~/Downloads')
OUT = os.path.expanduser(sys.argv[sys.argv.index('--out') + 1]) if '--out' in sys.argv else HERE
KEEP = os.path.join(OUT, 'linkedin-posts')
SEEKING = re.compile(r'#?open\s?to\s?work|\bi(?:\s+am|\'m)\s+(?:actively\s+)?(?:looking|seeking)|\bseeking\s+(?:a\s+)?(?:new\s+)?(?:role|opportunit|position)|'
                     r'\bmy\s+(?:consultant|candidate)s?\b|\bconsultants?\s+(?:on|from)\s+(?:our\s+)?bench\b', re.I)
HIRING = re.compile(r'\bhiring\b|\brequirement\b|\bjob\s+title\b|\b(?:role|position|title)\s*[:\-]|\b(?:share|send|forward|drop)\s+(?:me\s+)?(?:your\s+|the\s+|suitable\s+|updated\s+)?(?:resumes?|profiles?|cvs?)\b|'
                    r'\b(?:we\s+are\s+|i\s+am\s+)?looking\s+for\s+(?:an?|experienced|senior|sr)\b|\b(?:urgent|immediate)\s+(?:need|opening|role)\b|\bopen(?:ing)?s?\s+for\b', re.I)

# The post opens with it: "#hiring Java Developer", "We're hiring", "Immediate hiring | ...".
LEAD = re.compile(r'[^\w#]*(?:#hiring\b|(?:(?:we(?:\s+are|\u2019re|\'re)|now|is|are|actively|immediate(?:ly)?|urgent(?:ly)?)\s+)*hiring\b)', re.I)
# Said outright that a job is on offer.
OFFER = re.compile(r'#hiring\b|\bapply\s+(?:here|now|today)\b|\bwe(?:\s+are|\u2019re|\'re)\s+hiring\b|\bnow\s+hiring\b|\bis\s+(?:currently\s+)?(?:hiring|seeking\s+an?\s)|\bjob\s+description\b', re.I)
# The labelled parts of a requirement: "Location: ...", "Duration: ...", "RATE: ..." (many posts write them all on one line).
FIELD = re.compile(r'(?:^|\W)(location|duration|rate|bill\s*rate|pay\s*rate|experience|visa|client|skills?|interview|job\s*type|work\s*mode|mode|position|role|job\s*title|title|type)\s*(?::|(?<=\n)[\-–])', re.I)
# A contract engagement for a named kind of work, beside W2 or C2C.
ROLE = re.compile(r'\b(?:contract|c2h|contract[\s-]to[\s-]hire|long[\s-]term|months?)\b[^.\n]{0,120}\b(?:developer|engineer|architect|analyst|administrator|admin|consultant|tester|designer|manager|lead|scientist|specialist|technician|recruiter)s?\b|'
                  r'\b(?:developer|engineer|architect|analyst|administrator|admin|consultant|tester|designer|manager|lead|scientist|specialist|technician)s?\b[^.\n]{0,120}\b(?:contract|c2h|contract[\s-]to[\s-]hire|long[\s-]term|months?)\b', re.I)

VENDOR_LIST = re.compile(r'\bupdating\s+(?:my|our|the)?\s*vendor[\s-]*list|\bvendor\s+(?:distribution\s+)?list\b|\bdistribution\s+list\b|\bvendor\s+network\b|'
                         r'\bshare\s+(?:with\s+me\s+)?(?:me\s+)?your\s+hot\s?list|\b(?:mention|share|drop)\s+your\s+(?:active\s+)?e-?mail', re.I)

def key(p):
    return p.get('urn') or 'text:' + ((p.get('author') or '') + '|' + (p.get('text') or p.get('raw') or ''))[:200]

def from_db():
    """What post_reader.py keeps in the database (research.linkedin_posts): the longest reading of each post."""
    stamp = lambda c: f"""to_char({c} at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')"""
    try:
        url = re.search(r'^DATABASE_URL=(.*)$', open(os.path.join(HERE, '..', '..', '.env')).read(), re.M).group(1).strip().strip('"')
        q = (f"select row_to_json(t) from (select urn, link, {stamp('posted_at')} posted_at, author, author_link, author_headline, text, raw, emails, phones, "
             f"array_to_string(found_by, '; ') search, {stamp('first_seen_at')} seen_at from research.linkedin_posts) t")
        r = subprocess.run(['psql', url, '-At', '-c', q], capture_output=True, text=True)
        return [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')] if r.returncode == 0 else []
    except Exception:
        return []

def load():
    """Every post ever saved: the kept file first, then the files in Downloads; the longest text of a post wins."""
    posts, files = {}, sorted(glob.glob(os.path.join(SRC, 'lnposts-*.json')))
    kept = os.path.join(KEEP, 'all.jsonl')
    rows = [json.loads(l) for l in open(kept)] if os.path.exists(kept) else []
    auto = os.path.join(KEEP, 'auto.jsonl')                 # what post_reader.py read by itself in the signed-in window
    if os.path.exists(auto): rows += [json.loads(l) for l in open(auto) if l.strip()]
    rows += from_db()
    for f in files:
        try: rows += json.load(open(f)).get('posts', [])
        except Exception as e: print('could not read', f, e)
    for p in rows:
        k, old = key(p), posts.get(key(p))
        if not old or len(p.get('text') or '') + len(p.get('raw') or '') > len(old.get('text') or '') + len(old.get('raw') or ''):
            if old: p = {**p, 'seen_at': min(old.get('seen_at') or p.get('seen_at') or '', p.get('seen_at') or old.get('seen_at') or ''), 'search': old.get('search') or p.get('search')}
            posts[k] = p
    os.makedirs(KEEP, exist_ok=True)
    with open(kept + '.new', 'w') as f:
        for p in posts.values(): f.write(json.dumps(p, ensure_ascii=False) + '\n')
    os.replace(kept + '.new', kept)
    return list(posts.values()), files

def central(iso):
    if not iso: return ''
    try: return datetime.datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M')
    except ValueError: return ''

def classify(text):
    """What a post's wording says: kind, Java mentions, W2 / C2C, years asked, face to face, remote."""
    years, written = J.experience(text)
    w2, no_c2c = bool(J.W2.search(text)), bool(J.NO_C2C.search(text))
    c2c = bool(J.C2C.search(text)) and not no_c2c
    words = re.sub(r'#\w+', ' ', text)                 # hashtags are left out of this: a hiring post often carries #hotlist and #OpenToWork too
    seeking = bool(SEEKING.search(words) or J.HOTLIST.search(words) or J.CANDIDATE.search(words[:200]))
    # A job post says it is one, and says something about the job. "W2" or "C2C" alone is not enough: a post search
    # for W2 also brings tax advice ("your W-2 income"), a London postcode and whatever else is written W2; and
    # "hiring" alone is not enough: essays name it too (both seen in the first real reads, 2026-12-05).
    labels = {m.group(1).lower() for m in FIELD.finditer(text)}
    lead = bool(LEAD.match(text))                                      # the post opens with "#hiring", "We're hiring", "Immediate hiring"
    offer = lead or bool(OFFER.search(words))
    detail = sum([bool(labels), bool(re.search(r'\b(?:resumes?|cvs?|profiles?)\b', words, re.I)), bool(re.search(r'[\w.+-]+@[\w-]+\.\w+', text)),
                  bool(re.search(r'\b(?:remote|hybrid|on-?site)\b', words, re.I)),
                  w2 or c2c or bool(re.search(r'\b(?:contract|c2h|full[\s-]?time|part[\s-]?time|1099)\b', words, re.I)), bool(ROLE.search(words))])
    if VENDOR_LIST.search(words): kind = 'vendor list post'            # a recruiter collecting vendors' addresses for their daily requirements
    elif seeking and not lead: kind = 'candidate or hotlist post'      # a candidate's post often carries #hiring among its hashtags; one that opens with it is a job
    elif (offer and (detail or len(text) < 400)) or (HIRING.search(words) and detail >= 2) or len(labels) >= 2 or ((w2 or c2c) and (labels or ROLE.search(words))): kind = 'job post'
    elif re.search(r'#(?:opentowork|hotlist|benchsales)\b', text, re.I): kind = 'candidate or hotlist post'
    else: kind = 'other'
    f2f = False
    for x in F.F2F.finditer(text):
        if F.NOT_BEFORE.search(text[max(0, x.start() - 25):x.start()]) or F.NOT_AFTER.match(text[x.end():x.end() + 20]) or F.OPTIONAL.search(text[max(0, x.start() - 60):x.end() + 40]): continue
        f2f = True; break
    remote = bool(F.REMOTE.search(text) or re.search(r'\bremote\b', text[:160], re.I)) and not F.NO_REMOTE.search(text)
    return dict(kind=kind, java=len(J.JAVA_PY.findall(text)), w2=w2, c2c=c2c, no_c2c=no_c2c, years=years, written=written, f2f=f2f, remote=remote)

def main():
    posts, files = load()
    if not posts:
        print(f'No posts yet: no lnposts-*.json in {SRC} and nothing read by post_reader.py.'); return
    rows = []
    for p in posts:
        text = p.get('text') or p.get('raw') or ''
        all_text = (p.get('text') or '') + '\n' + (p.get('raw') or '')
        c = classify(text)
        mails = J.addresses(p.get('emails') or [], all_text)
        rows.append(dict(p=p, text=text, years=c['years'], written=c['written'], kind=c['kind'], terms=', '.join(k for k, v in (('W2', c['w2']), ('C2C', c['c2c'])) if v), no_c2c=c['no_c2c'],
                         java=c['java'], f2f=c['f2f'], remote=c['remote'], mails=mails, when=central(p.get('posted_at')) or central(p.get('seen_at'))))
    rows.sort(key=lambda r: r['when'], reverse=True)

    def line(r):
        p = r['p']
        return [r['when'], p.get('author') or '', p.get('author_headline') or '', r['kind'], r['java'], r['terms'], 'yes' if r['no_c2c'] else '',
                r['years'] if r['years'] is not None else '', ' | '.join(r['written']), 'yes' if r['f2f'] else '', 'yes' if r['remote'] else '',
                ' | '.join(r['mails']), ' | '.join(p.get('phones') or []), p.get('author_link') or '', p.get('link') or '', p.get('search') or '', r['text']]
    COLS = [('Posted (Central time)', 16, 'text'), ('Posted by', 24, 'text'), ('Their headline', 36, 'text'), ('Kind of post', 20, 'text'),
            ('Times the post names Java', 9, 'int'), ('W2 / C2C', 10, 'text'), ('Says no C2C', 8, 'text'), ('Years asked', 8, 'int'), ('Experience as written', 26, 'text'),
            ('Asks for face-to-face interview', 10, 'text'), ('Says remote', 8, 'text'), ('E-mails in the post', 40, 'text'), ('Phones in the post', 20, 'text'),
            ('Profile of who posted', 40, 'link'), ('Link to the post', 40, 'link'), ('Your search words', 20, 'text'), ('Post text (click the cell to read all of it)', 90, 'text')]
    jobs = [r for r in rows if r['kind'] == 'job post']
    lists = [r for r in rows if r['kind'] == 'vendor list post']
    java = [r for r in jobs if r['java']]
    people = []
    for r in jobs + lists:
        p = r['p']
        for a in r['mails']:
            people.append([a, p.get('author') or '', p.get('author_headline') or '', r['kind'], r['java'], r['terms'], r['years'] if r['years'] is not None else '',
                           ' | '.join(p.get('phones') or []), p.get('author_link') or '', p.get('link') or '', r['when'], re.sub(r'\s+', ' ', r['text'])[:140]])
    PCOLS = [('E-mail in the post', 38, 'text'), ('Posted by', 24, 'text'), ('Their headline', 36, 'text'), ('Kind of post', 18, 'text'), ('Times the post names Java', 9, 'int'), ('W2 / C2C', 10, 'text'),
             ('Years asked', 8, 'int'), ('Phone', 18, 'text'), ('Profile of who posted', 40, 'link'), ('Link to the post', 40, 'link'), ('Posted (Central time)', 16, 'text'),
             ('Start of the post', 70, 'text')]
    kinds = collections.Counter(r['kind'] for r in rows)
    readme = [['LinkedIn posts you saved', ''], ['Made', time.strftime('%Y-%m-%d %H:%M') + ' Central time'], ['', ''],
              ['Posts kept in all', len(rows)], ['  from files in ' + SRC, len(files)],
              ['  job posts', kinds['job post']], ['  vendor list posts (a recruiter collecting vendors\' addresses)', kinds['vendor list post']],
              ['  candidate or hotlist posts', kinds['candidate or hotlist post']], ['  other posts', kinds['other']],
              ['Job posts that name Java', len(java)],
              ['  saying W2 or C2C', sum(1 for r in java if r['terms'])], ['  with an e-mail in the post', sum(1 for r in java if r['mails'])],
              ['  asking for a face-to-face interview', sum(1 for r in java if r['f2f'])],
              ['Recruiter e-mails (job posts and vendor list posts)', f'{len(people)} rows, {len({x[0] for x in people})} different addresses'],
              ['', ''], ['How to read it', ''],
              ['Where the posts come from', 'Your own LinkedIn post searches: the post saver kept what the page showed while you scrolled. LinkedIn was not asked for anything else.'],
              ['Posted', 'Worked out from the post\'s own number, so it is exact. A post without a number shows when it was seen.'],
              ['Kind of post', 'Read from the wording: hiring words make a job post; "updating my vendor list" makes a vendor list post; "open to work", "seeking" and consultant lists make a candidate or hotlist post.'],
              ['Years asked, W2 / C2C, face to face', 'Read from the post\'s wording by the same rules as the other job lists. A program reads this, so open the post before relying on it.'],
              ['Post text', 'What the page showed. A long post that was not opened with "more" is cut off where LinkedIn cut it.']]
    out = os.path.join(OUT, f'linkedin_posts_{time.strftime("%Y-%m-%d_%H%M")}.xlsx')
    xlsx_out.write(out, [('Read me', [('', 46, 'wrap'), ('', 110, 'wrap')], readme), ('Java job posts', COLS, [line(r) for r in java]),
                         ('All job posts', COLS, [line(r) for r in jobs]), ('Vendor list posts', COLS, [line(r) for r in lists]), ('Recruiter e-mails', PCOLS, people), ('Every post', COLS, [line(r) for r in rows])], plain=('Read me',))
    print(out)
    for a, b in readme[3:13]: print(f'{a}: {b}')

if __name__ == '__main__': main()

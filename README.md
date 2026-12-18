# linkedin-brave-reader

Reads LinkedIn job-search pages, post-search pages and the signed-in account's new messages on a Mac by driving a Brave window with AppleScript.

There is no browser driver, no LinkedIn API and no login code. A script opens a Brave window of its own, sends it to a search page, and reads what the page shows.

These files are part of a larger private project and are copied here unchanged, at their original paths.

## How the Brave window is opened and driven

Both readers work the same way. Every step is one `osascript` call.

1. **Make a window.** Brave is told to make a new window on `about:blank`. The window is minimized or kept out of the way, and the app that was in front is put back in front. The window's id is saved, so the next run uses the same window.
2. **Go to a page.** The address is changed from inside the page: `location.assign(...)`, run through Brave's `execute ... javascript`. Setting the tab's URL from AppleScript would bring Brave to the front, so that is avoided.
3. **Read the page.** JavaScript run in the tab returns the page's HTML (jobs) or the posts on the page (posts).
4. **Stop on a refusal.** A sign-in wall, a security check or "too many requests" ends the visit. Nothing on such a page is clicked.

Where to look:

| What | Jobs | Posts |
|---|---|---|
| Run one AppleScript | `execOsascript` in `linkedin-live.ts` | `osa` in `post_reader.py` |
| Make or find the window | `braveLiveTab` in `linkedin-live.ts` | `ensure_window` in `post_reader.py` |
| Go to a page | `LiveTab.goto` in `linkedin-live.ts` | `go` in `post_reader.py` |
| Run JavaScript in the tab | `LiveTab` in `linkedin-live.ts` | `js` in `post_reader.py` |
| Tell a refusal from a page | `isRefusal` in `linkedin-live.ts` | `check` in `post_reader.py` |

## Jobs reader (signed out)

| File | What it does |
|---|---|
| `apps/crawler/src/c2c/linkedin-live.ts` | The Brave window: makes it, keeps it minimized, goes to pages, reads them, opens a job's card, and sets the pace |
| `apps/crawler/src/c2c/linkedin.ts` | The searches, whose turn it is, and what is done with the jobs that were read |
| `apps/crawler/src/c2c/linkedin-fill.ts` | Reads a job's title, company, description and job type out of the page |

The flow, with `LINKEDIN_LIVE=1`:

1. Five searches (`ROUNDS`) hold every keyword between them. Each asks for jobs in the United States posted in the minutes since its last visit.
2. One request about every 5 minutes (`QUICK_GAP_MS`) opens the search-results page a person sees. That page lists up to 60 jobs.
3. A job's description is read from the page's own details pane: the job the page opens by itself, and a few cards opened one after another (2 to 5 a visit).
4. The pace follows LinkedIn (`Pace`): a "too many requests" answer widens the gap between requests, and a refusal of the address stops every request for a cooldown.

## Posts reader (signed in)

| File | What it does |
|---|---|
| `research/job-lists/linkedin-posts/post_reader.py` | The Brave window in a separate profile named "LinkedIn Posts": searches, scrolls, reads, keeps the posts |
| `apps/extension/linkedin-post-saver/reader.js` | Runs in the page and returns the posts it shows (author, text, link, time) |
| `research/job-lists/linkedin-posts/searches.json` | The post searches |
| `research/job-lists/linkedin-posts/searches.py` | Reads the searches and the settings |
| `research/job-lists/linkedin-posts/reader_settings.json` | The pace: minutes between visits, scrolls a day, quiet hours |
| `research/job-lists/linkedin_posts.py` | Labels a post: job post, vendor list, candidate or hotlist, other |

The flow:

1. You sign in to LinkedIn yourself, once, in a Brave profile named "LinkedIn Posts". The script never types a password.
2. The reader tab is sent to one post search, newest first.
3. The page is scrolled as a person would scroll it, and the posts on it are read. The only thing pressed is "...more" on a post whose text is cut.
4. Posts are kept in a Postgres table (`research.linkedin_posts`) and in a file (`auto.jsonl`).
5. The reader stops for good when LinkedIn shows a sign-in page, a security check or a warning.

## Messages reader (signed in)

| File | What it does |
|---|---|
| `research/job-lists/linkedin-posts/messages_reader.py` | A tab of its own in the posts reader's window: reads the conversation list, opens each unread conversation by its address, hands each new message to Bridgelane |
| `research/job-lists/linkedin-posts/messages_page.py` | Reads the list and a conversation out of the page's HTML, and tells a sign-in page or a warning from a messages page |
| `research/job-lists/linkedin-posts/brave.py` | The AppleScript steps: run JavaScript in a tab, go to a page, make a tab |
| `research/job-lists/linkedin-posts/turns.py` | Whose turn it is to visit LinkedIn, the posts reader's or the messages reader's |
| `research/job-lists/linkedin-posts/bridgelane.py` | Signs in to Bridgelane as one account and pastes a reply into its inbox |
| `research/job-lists/linkedin-posts/messages_settings.example.json` | One line per account: its Brave profile, the Bridgelane address, the account, and the file that holds its password |
| `research/job-lists/linkedin-posts/tests/` | Tests, hand-written pages in the shape of LinkedIn's messaging page, and a server for them |

The flow:

1. Every 30 minutes (`minutes_between_message_reads` in `reader_settings.json`), outside the quiet hours, the reader asks for a turn. The posts reader lets one of its own turns pass, so the two never have a page loading at once. Beside a posts reader from before `turns.py`, the messages reader visits halfway between two of its visits instead.
2. Bridgelane is asked first whether the account can sign in. While it cannot, LinkedIn is not opened.
3. The reader's own tab goes to `https://www.linkedin.com/messaging/`. The posts reader's tab and every other tab are left alone, and the tab that was showing keeps showing.
4. Each conversation the list marks unread is opened by its address, at most 5 a visit, and read: who wrote, their profile address, each new message whole, and its time. Opening a conversation marks it read on LinkedIn, as it does for a person. Nothing is sent, liked, clicked or typed, so an unread conversation whose address is not in the page is not opened.
5. The tab goes back to an empty page.
6. Each new message is pasted once into the account's Bridgelane inbox (`POST /api/people/inbox/paste`), where it becomes a reply card on You > My day. A message is known again by its conversation's address, its time and its words. A message that could not be handed in waits in `messages_state.json` and goes first at the next visit.
7. The reader stops for good when LinkedIn shows a sign-in page, a security check or a warning, and says why. A page it cannot read pauses it and writes `messages_structure.txt`.

To set it up:

1. Copy `messages_settings.example.json` to `messages_settings.json` and fill in the account.
2. Put the account's Bridgelane password in the file the line names, and run `chmod 600` on it. The reader refuses a password file others can read. The password is never on a command line or in a log.
3. Try it without sending: `python3 messages_reader.py --once --dry-run` prints each reply instead of sending it. A dry run still opens the unread conversations, so LinkedIn marks them read.
4. Run it: `python3 -u messages_reader.py >> messages_reader.log 2>&1`.

Another LinkedIn account needs a Brave profile of its own, signed in by its owner, and a line of its own in `messages_settings.json`. The reader opens a window in that profile.

What it cannot do yet:

- Bridgelane's paste route takes the message's text and the sender's name only. The profile address, the conversation's address and the message's own time do not reach the reply card: the card is dated when it is handed in, and its button opens LinkedIn's messages page, not the conversation.
- The pages in `tests/pages` were written by hand from the shape of LinkedIn's messaging page, not saved from a real one. Run `python3 messages_reader.py --probe` on the real page first: it prints what the page is made of, without names or text.
- Making the reader's tab brings Brave to the front for a moment, once for a window. The tab that was showing and the app that was in front are put back at once.

The tests: `cd research/job-lists/linkedin-posts && python3 -m unittest discover -s tests`.

## What you need

- A Mac. The window is driven with AppleScript.
- Brave, with View > Developer > "Allow JavaScript from Apple Events" turned on. macOS also asks once for permission to control Brave and System Events.
- Node that runs TypeScript files directly (written on Node 26), and Python 3.
- Postgres, with its address as `DATABASE_URL` in a `.env` file at the top of this folder.

## What is not here

- **Shared helpers of the private project.** `linkedin.ts` imports `./extract.ts`, `./store.ts`, `./sources.ts`, `./linkedin-origin.ts` and `@swiftlane/db`. They read contact details out of text and save rows. Without them the jobs reader is for reading, not for running as it is.
- **Tests of the jobs and posts readers.** They need the same helpers. The messages reader's tests are here.
- **Data.** No job, post, log or saved state is in this repository.

The posts reader also loads `java_list.py` (through `linkedin_posts.py`), which is not here, so it does not start from this copy. The messages reader imports only files that are here.

## Warning

LinkedIn's terms do not allow automated reading of its pages. LinkedIn can refuse an address for hours, pause search on an account, or restrict the account. The posts reader and the messages reader run on whichever account is signed in. Use this on your own account only, and at your own risk.

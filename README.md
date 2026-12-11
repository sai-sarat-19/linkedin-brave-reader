# linkedin-brave-reader

Reads LinkedIn job-search pages and post-search pages on a Mac by driving a Brave window with AppleScript.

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

## What you need

- A Mac. The window is driven with AppleScript.
- Brave, with View > Developer > "Allow JavaScript from Apple Events" turned on. macOS also asks once for permission to control Brave and System Events.
- Node that runs TypeScript files directly (written on Node 26), and Python 3.
- Postgres, with its address as `DATABASE_URL` in a `.env` file at the top of this folder.

## What is not here

- **Shared helpers of the private project.** `linkedin.ts` imports `./extract.ts`, `./store.ts`, `./sources.ts`, `./linkedin-origin.ts` and `@swiftlane/db`. They read contact details out of text and save rows. Without them the jobs reader is for reading, not for running as it is.
- **Tests.** They need the same helpers.
- **Data.** No job, post, log or saved state is in this repository.

The posts reader imports only files that are here. It has not been run from this copy.

## Warning

LinkedIn's terms do not allow automated reading of its pages. LinkedIn can refuse an address for hours, pause search on an account, or restrict the account. The posts reader runs on whichever account is signed in. Use this on your own account only, and at your own risk.

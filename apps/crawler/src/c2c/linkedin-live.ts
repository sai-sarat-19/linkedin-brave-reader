// LinkedIn read from its live pages, in a Brave window of the worker's own, driven by Apple Events.
// The window is made minimized and is minimized again whenever it is found shown, pages are changed
// from inside the page, and Brave stays where it is among the apps: the owner's windows and tabs
// are never driven, the app is never hidden, and nothing comes to the front (making the window,
// once, takes the front for about a fifth of a second: Brave activates itself for every new window).
//
// What LinkedIn sees is the owner's plain Brave, not SwiftlaneBot's User-Agent, with whatever
// LinkedIn session that Brave profile holds: signed out when this was written (2026-11-25). Signed
// in, the same reads would run on the owner's LinkedIn account.
//
// Needs, once: Brave's View > Developer > "Allow JavaScript from Apple Events", and macOS's
// permission for the worker to control Brave and System Events. The window's id is remembered in
// research/.linkedin_state/window.json.
//
// One search visit is the search-results page a person sees, which holds the first 60 jobs, and
// then the jobs after them, 10 a request, from the address that page itself asks when it is
// scrolled (/jobs-guest/jobs/api/seeMoreJobPostings/search), asked from inside the page. The
// page's own scrolling is not used: it asks for jobs 25, 50, 75 and so on and gets 10 each time, so
// it repeats what the page already shows and then skips 15 of every 25 (seen 2026-11-25). A visit
// ends after LIVE_MAX_BATCHES requests (500 jobs), or when two in a row bring no new job. When
// LinkedIn answers "too many requests" the visit waits and goes on; three such answers in a row,
// or a refusal of the address, end it. A security check or a sign-in wall in place of a page is a
// refusal (status 999): nothing on it is clicked.
//
// A job's description and details came the same way until 2026-11-29: the request the
// search-results page makes when a job's card is opened (/jobs-guest/jobs/api/jobPosting/<id>),
// asked from inside the page by a request of our own. That request is no longer made: the page's
// own loads give the same piece of page.
//
// Since 2026-11-29 the search-results page itself is read for them (owner's request: open the
// jobs' cards as a person does). The page asks for the first job's details by itself when it
// loads, and for a job's whenever its card is clicked; both are read from the details pane (pane,
// open). Seen that day: the page's own request on load answered 200 on every visit looked at, and
// a clicked card loaded its 6,020-character description in place.
//
// How fast LinkedIn is asked is Pace, below.
import { execFile } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { promisify } from "node:util";

const execFileP = promisify(execFile);
const HOUR = 3_600_000;

/** Runs one AppleScript and returns what it printed. */
export type Exec = (script: string) => string | Promise<string>;

const STATE_DIR = resolve(import.meta.dirname, "../../../../research/.linkedin_state");
export const liveWindowFile = (): string => resolve(STATE_DIR, "window.json");

/**
 * osascript, without holding up the worker's other loops. A shell outside the user's GUI session
 * cannot reach the apps, so a failure is tried once more through `launchctl asuser`; a call that
 * got no answer (a page that wedges JavaScript mid-navigation) is not, it would only wedge again.
 * The error says what osascript said, not the script that was sent.
 */
export async function execOsascript(script: string): Promise<string> {
  const run = async (file: string, args: string[]): Promise<string> => {
    try {
      return (await execFileP(file, [...args, "-e", script], { encoding: "utf8", timeout: 30_000, maxBuffer: 20 * 1024 * 1024 })).stdout;
    } catch (e) {
      const x = e as { killed?: boolean; stderr?: string };
      throw Object.assign(new Error(x.killed ? "osascript did not answer in 30 s" : x.stderr?.trim() || "osascript failed"), { unanswered: !!x.killed });
    }
  };
  try {
    return await run("osascript", []);
  } catch (e) {
    if ((e as { unanswered?: boolean }).unanswered) throw e;
    try {
      return await run("launchctl", ["asuser", String(process.getuid?.() ?? 501), "osascript"]);
    } catch {
      throw e;
    }
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** A person's pause before a page or a batch: a random 2 to 4 seconds. */
export const humanPause = (): number => 2000 + Math.floor(Math.random() * 2000);

/** The most requests for further jobs in one search visit: with the page's 60, up to 500 jobs. */
export const LIVE_MAX_BATCHES = 44;
/**
 * The most requests for further jobs when a visit only tops up a page that lists fewer jobs than
 * it says matched: 100 jobs more, 160 a visit.
 */
export const LIVE_MORE_BATCHES = 10;
/** Refusals in a row that end a top-up. One is waited out and the same jobs are asked for again. */
export const TOP_UP_REFUSALS = 2;

// ---- how fast LinkedIn is asked ---------------------------------------------------------------

export interface PaceState {
  /** The least time between two requests, beyond the person's pause. 0: no gap of ours. */
  gapMs: number;
  /** Requests served in a row since the gap last changed. */
  streak: number;
  /** "Too many requests" answers in a row. */
  refusals: number;
  /** No live request before this time. */
  blockedUntil: number;
  /** How long the next refusal of the address stops everything. */
  cooldownMs: number;
  /** No job page before this time; searches go on. */
  pagesBlockedUntil: number;
  /**
   * When the last request went out. Saved with the rest: kept only in memory, a worker that was
   * restarted asked at once, whatever the gap (the plain reader's budget learned the same).
   */
  last: number;
}

const MAX_GAP_MS = 5 * 60_000;

/**
 * The pace of live reads (owner's decision 2026-11-25: no hourly budget, read without a break, a
 * person's pause before every request). LinkedIn decides the rest, and each of its answers is
 * followed:
 * - "too many requests" (429): nothing is asked for a minute (or for as long as LinkedIn's
 *   Retry-After says), then two, four, eight and at most fifteen minutes while LinkedIn keeps
 *   answering so. The first such answer after LinkedIn was serving also moves requests half as far
 *   apart again (5 s at first, 5 minutes at most); thirty requests served in a row bring them a
 *   fifth closer. So the reader settles at the pace LinkedIn serves.
 *   Seen 2026-11-25: about 60 requests 8 to 13 s apart were served, then LinkedIn answered 429 for
 *   the next ten minutes or more whatever the gap, as a limit counted over a stretch of time does.
 *   Until that night every 429 doubled the gap, which took it from 10 s to 102 s in four visits.
 * - a refusal of the address (999, a security check, a sign-in wall in place of a search): nothing
 *   is asked for 6 h, doubling to 24 h, and 6 h again once a day has passed calmly after a block.
 * - a sign-in wall or security check in place of a job page: no job pages for a day, while
 *   searches go on. LinkedIn walls job pages for a guest long before it refuses the search.
 */
export class Pace {
  s: PaceState;
  private readonly changed: (s: PaceState) => void;
  constructor(s?: Partial<PaceState>, changed: (s: PaceState) => void = () => undefined) {
    this.s = { gapMs: 0, streak: 0, refusals: 0, blockedUntil: 0, cooldownMs: 6 * HOUR, pagesBlockedUntil: 0, last: 0, ...s };
    this.s.gapMs = Math.min(this.s.gapMs, MAX_GAP_MS);
    this.changed = changed;
  }
  /** How long until the next request may go out, the person's pause not counted. */
  waitMs(jobPage = false, now = Date.now()): number {
    return Math.max(0, this.s.blockedUntil - now, jobPage ? this.s.pagesBlockedUntil - now : 0, this.s.last + this.s.gapMs - now);
  }
  took(now = Date.now()) { this.s.last = now; this.changed(this.s); }
  served() {
    const wasRefused = this.s.refusals > 0;
    this.s.refusals = 0;
    if (++this.s.streak >= 30) {
      this.s.streak = 0;
      if (this.s.gapMs) {
        this.s.gapMs = this.s.gapMs * 0.8 < 5_000 ? 0 : Math.round(this.s.gapMs * 0.8);
        this.changed(this.s);
        return;
      }
    }
    if (wasRefused) this.changed(this.s);
  }
  tooMany(retryAfterMs = 0, now = Date.now()) {
    if (++this.s.refusals === 1) this.s.gapMs = Math.min(MAX_GAP_MS, Math.max(5_000, Math.round(this.s.gapMs * 1.5)));
    this.s.streak = 0;
    this.s.blockedUntil = Math.max(this.s.blockedUntil, now + Math.max(retryAfterMs, Math.min(15 * 60_000, 60_000 * 2 ** (this.s.refusals - 1))));
    this.changed(this.s);
  }
  refused(now = Date.now()) {
    const cool = now > this.s.blockedUntil + 24 * HOUR ? 6 * HOUR : this.s.cooldownMs;
    this.s.blockedUntil = now + cool;
    this.s.cooldownMs = Math.min(cool * 2, 24 * HOUR);
    this.s.streak = 0;
    this.changed(this.s);
  }
  jobPagesWalled(now = Date.now()) {
    this.s.pagesBlockedUntil = now + 24 * HOUR;
    this.changed(this.s);
  }
}

// ---- LinkedIn's pages -------------------------------------------------------------------------

/**
 * The probe the tab answers: ready state, the URL it is on, and the HTTP status of the navigation.
 * A page that was told to leave (settle's mark) says so until the next page has taken its place.
 */
export const probeJs = `(window.__swiftlaneLeaving ? 'leaving' : document.readyState) + '|' + location.href + '|' + (performance.getEntriesByType('navigation')[0]?.responseStatus ?? 0)`;
export const bodyJs = `document.documentElement.outerHTML`;

const GUEST_SEARCH = "/jobs-guest/jobs/api/seeMoreJobPostings/search";
/** LinkedIn's id for the United States (the guest search's `location`). */
export const US_GEO_ID = "103644278";

// The filters of a guest search URL as the search-results page and its own requests carry them.
const pageFilters = (guestUrl: string): URLSearchParams => {
  const u = new URL(guestUrl);
  const p = new URLSearchParams();
  // A filter the guest URL does not carry is not sent empty: a search of every job type has no f_JT.
  for (const k of ["keywords", "f_TPR", "f_JT", "sortBy"]) {
    const v = u.searchParams.get(k);
    if (v !== null) p.set(k, v);
  }
  p.set("geoId", US_GEO_ID);
  return p;
};

/**
 * The search-results page for a guest search URL, same filters. A `currentJobId` on the guest URL
 * goes with it: the page opens that job's details by itself when it loads, as it does for a
 * person who comes back to a job they had open (the page writes the same parameter into its own
 * address when a card is clicked). The requests for further jobs (batchUrl) do not carry it.
 */
export function humanSearchUrl(guestUrl: string): string {
  const p = pageFilters(guestUrl);
  const open = new URL(guestUrl).searchParams.get("currentJobId");
  if (open && /^\d+$/.test(open)) p.set("currentJobId", open);
  return `https://www.linkedin.com/jobs/search/?${p}`;
}

/** How many jobs the search-results page says matched ("17", "1,000+"), as it writes it; "" when the page does not say. */
export const resultCount = (html: string): string =>
  (html.match(/results-context-header__job-count[^>]*>\s*([^<]*?)\s*</)?.[1] ?? "").trim();
/** The same as a number ("1,000+" is 1000), or null when the page does not say. */
export const matchedCount = (html: string): number | null => {
  const n = resultCount(html).replace(/,/g, "").match(/^\d+/)?.[0];
  return n ? Number(n) : null;
};

/** The address the search-results page asks for the 10 jobs from number `start` on. */
export function batchUrl(guestUrl: string, start: number): string {
  const p = pageFilters(guestUrl);
  p.set("start", String(start));
  return `https://www.linkedin.com${GUEST_SEARCH}?${p}`;
}

/** What one request for further jobs brought: its HTTP status (999: a wall in its place), LinkedIn's Retry-After in seconds, and the job cards. */
export interface Batch { status: number; retryAfter: number; body: string }

/** Run in the page: asks for `url` as the page itself would, and answers a Batch as JSON. */
export const batchJs = (url: string): string => `(() => {
  const x = new XMLHttpRequest();
  x.open('GET', ${JSON.stringify(url)}, false);
  try { x.send(); } catch (e) { return JSON.stringify({ status: 0, retryAfter: 0, body: '' }); }
  const here = x.responseURL.includes('/jobs-guest/');
  return JSON.stringify({ status: x.status === 200 && !here ? 999 : x.status, retryAfter: Number(x.getResponseHeader('Retry-After')) || 0, body: x.status === 200 && here ? x.responseText : '' });
})()`;

/**
 * What the search-results page's details pane holds: the job whose card is open, its details as a
 * piece of page (empty while none is shown), and the page's own last request for a job's details,
 * with LinkedIn's answer to it. The page asks for the first job's details by itself when it loads,
 * and for a job's whenever its card is clicked.
 */
export interface Pane { path: string; id: string; html: string; asked: string; status: number }

/** Run in the page: answers a Pane as JSON. */
export const paneJs = `(() => {
  const pane = document.querySelector('.two-pane-serp-page__detail-view');
  const open = document.querySelector('.job-search-card--active');
  const text = pane && pane.querySelector('.show-more-less-html__markup');
  const asked = performance.getEntriesByType('resource').filter((e) => e.name.includes('/jobs-guest/jobs/api/jobPosting/'));
  const last = asked[asked.length - 1];
  return JSON.stringify({
    path: location.pathname,
    id: open ? String(open.getAttribute('data-entity-urn') || '').split(':').pop() : '',
    html: text ? pane.innerHTML : '',
    asked: last ? last.name.split('/').pop().split('?')[0] : '',
    status: last ? last.responseStatus || 0 : 0,
  });
})()`;

/** Run in the page: opens a job's card as a person's click does. Answers "clicked", or "none" when the page holds no such card. */
export const openJs = (jobId: string): string => `(() => {
  const card = document.querySelector('[data-entity-urn="urn:li:jobPosting:${jobId.replace(/\D/g, "")}"]');
  if (!card || !location.pathname.startsWith('/jobs/search')) return 'none';
  (card.querySelector('a.base-card__full-link') || card).click();
  return 'clicked';
})()`;

// The jobs of the cards in a page or an answer, in the guest search's card format.
const jobIds = (html: string): string[] => [...html.matchAll(/data-entity-urn="urn:li:jobPosting:(\d+)"/g)].map((m) => m[1]!);

// LinkedIn's security check and its sign-in wall, by the address the navigation landed on.
const REFUSAL_URL = /linkedin\.com\/(?:checkpoint\/|authwall|uas\/login|login|signup)/i;
// Words of the security check. Job text uses them too ("monitor for unusual activity", a
// "Security Verification Engineer"), so they count only on a page that holds no job.
const CHALLENGE_WORDS = /unusual activity|security verification|confirm you(?:'re| are) a real person|enter the characters|recaptcha/i;
const JOB_CONTENT = /urn:li:jobPosting:|show-more-less-html__markup|"@type"\s*:\s*"JobPosting"/;
// Only what a person would see: LinkedIn's ordinary pages carry attributes like
// title="LinkedIn security verification" and the words inside script bundles.
const visibleText = (html: string): string => html.replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]+>/g, " ");

// The browser's own error page, shown when no answer came at all (the Mac is offline, the name did
// not resolve, the connection was reset). Inside it the address is chrome-error://chromewebdata/
// and the markup is Chromium's "neterror" page. On 2026-11-30 the Mac was offline for 6.5 hours and
// every visit read that page as a search with no jobs.
const ON_LINKEDIN = /^https?:\/\/(?:[a-z0-9-]+\.)*linkedin\.com(?:[/?#:]|$)/i;
/** True when the navigation ended on the browser's own error page and not on a page from LinkedIn. */
export const isBrowserError = (landed: string, status: number, body: string): boolean =>
  !ON_LINKEDIN.test(landed) || (status === 0 && /class="[^"]*\bneterror\b|id="main-frame-error"/.test(body));

/** True when LinkedIn answered with its security check or sign-in wall instead of the page. */
export const isRefusal = (url: string, body: string): boolean =>
  REFUSAL_URL.test(url) || (!JOB_CONTENT.test(body) && CHALLENGE_WORDS.test(visibleText(body)));

/**
 * What one read returned: where it landed, its HTTP status (999: refused), and the page. `wall`:
 * the 999 is LinkedIn's sign-in wall or security check in place of the page. `cut`: the page
 * came, and LinkedIn's refusals (this status) ended the visit before the end of the list.
 * `stopped`: the worker was told to stop, and the visit ended with the jobs it had listed.
 */
export interface LiveGoto {
  url: string; status: number; body: string; wall?: boolean; cut?: number; stopped?: boolean;
  /** A search visit: how many of the body's jobs the page itself shows (the first ones); the rest came by requests and have no card on the page. */
  shown?: number;
}

export interface LiveTabOptions {
  /** The application's AppleScript name: "Brave Browser". */
  app: string;
  /** The window to drive, as an AppleScript reference ("1", "id 1234"), or a function that finds or makes it. */
  window: string | (() => string | Promise<string>);
  /** Injectable for tests; osascript otherwise. */
  exec?: Exec;
  pollMs?: number;
  /** The wait before a request, in ms; injectable for tests. */
  pause?: () => number;
  /** The pace the requests for further jobs keep to and report to. */
  pace?: Pace;
  /** Puts the window back out of sight if something has shown it; see LiveTab.keepBack. */
  keepBack?: () => Promise<void>;
}

/**
 * One tab, driven by Apple Events. `goto` sends it to a page, waits until the page has loaded and
 * its URL has stopped moving (LinkedIn finishes with client-side redirects), and returns the
 * rendered page with the navigation's HTTP status. A guest search URL is read as a search visit
 * (collectSearch).
 */
export class LiveTab {
  private readonly app: string;
  private readonly window: string | (() => string | Promise<string>);
  private readonly exec: Exec;
  private readonly pollMs: number;
  private readonly pause: () => number;
  private readonly pace: Pace;
  /**
   * Minimizes the window again if something has shown it, at most once a minute. For the waits
   * between requests, which can last hours: it asks nothing of a browser that is not running,
   * makes no window, and never throws.
   */
  readonly keepBack: () => Promise<void>;
  private busy: Promise<unknown> = Promise.resolve();
  constructor(options: LiveTabOptions) {
    this.app = options.app;
    this.window = options.window;
    this.exec = options.exec ?? execOsascript;
    this.pollMs = options.pollMs ?? 500;
    this.pause = options.pause ?? humanPause;
    this.pace = options.pace ?? new Pace();
    this.keepBack = options.keepBack ?? (async () => undefined);
  }

  private async run(script: string): Promise<string> {
    return (await this.exec(script)).trim();
  }

  private async windowRef(): Promise<string> {
    return typeof this.window === "function" ? this.window() : this.window;
  }

  private async js(code: string): Promise<string> {
    const escaped = code.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
    try {
      return await this.run(`tell application "${this.app}" to execute active tab of window ${await this.windowRef()} javascript "${escaped}"`);
    } catch (e) {
      if (/turned off/i.test(String(e))) throw new NotAllowed(`${this.app} is not allowing JavaScript from Apple Events: in its menu, View > Developer > "Allow JavaScript from Apple Events"`);
      throw e;
    }
  }

  /** Finds or makes the window and tries it, so a missing permission shows before any LinkedIn request is spent. */
  async ready(): Promise<void> {
    await this.run(`tell application "${this.app}" to get id of window ${await this.windowRef()}`);
    try {
      await this.js("1");
    } catch (e) {
      if (e instanceof NotAllowed) throw e; // any other page that runs no JavaScript is left through the window
    }
  }

  /**
   * Navigates and waits until the new page has loaded and its URL has stopped moving. The page is
   * told to go from inside (JavaScript): that leaves a minimized window minimized and the app where
   * it is, where setting the window's URL raises the window and brings the app to the front.
   */
  private async settle(url: string, timeoutMs: number): Promise<{ landed: string; status: number }> {
    let raised = false;
    let front = "";
    try {
      await this.js(`window.__swiftlaneLeaving = true; location.assign(${JSON.stringify(url)}); 'going'`);
    } catch (e) {
      if (e instanceof NotAllowed) throw e;
      // A page that runs no JavaScript (the new-tab page, an error page) is left through the window.
      raised = true;
      front = await frontmostApp(this.exec);
      await this.run(`tell application "${this.app}" to set URL of active tab of window ${await this.windowRef()} to "${url}"`);
    }
    const started = Date.now();
    let landed = "";
    let status = 0;
    let stable = 0;
    while (stable < 2 && Date.now() - started < timeoutMs) {
      await sleep(this.pollMs);
      let parts: string[];
      try {
        parts = (await this.js(probeJs)).split("|");
      } catch (e) {
        if (e instanceof NotAllowed) throw e;
        // JavaScript sent while the tab is between pages can wedge until the call times out, and
        // a page that has not arrived cannot answer. Neither is a failed navigation yet.
        continue;
      }
      const [state = "", href = "", code = ""] = parts;
      if (state === "leaving") continue; // the page being left is still the one answering
      // Loaded, and the URL has not moved for two polls.
      stable = state === "complete" && href === landed ? stable + 1 : 0;
      landed = href || landed;
      status = Number(code) || status;
    }
    if (raised) {
      // Setting the URL raised the window and brought the app to the front: both are put back.
      try { await this.run(`tell application "${this.app}" to set minimized of window ${await this.windowRef()} to true`); } catch { /* the page is read all the same */ }
      await giveForegroundBack(this.exec, front, this.app);
    }
    if (stable < 2) throw new Error(`the page did not load in ${Math.round(timeoutMs / 1000)} s`);
    return { landed, status };
  }

  /**
   * One read at a time: the tab is one, and the worker's search and description loops share it.
   * `stopping`: true once the worker is told to stop; a search visit then ends with what it has.
   * `maxBatches`: the most requests for further jobs after the search page; 0 reads the page alone.
   * `topUp`: the further requests are only for what the page says it left out (collectSearch).
   */
  goto(url: string, timeoutMs: number, stopping: () => boolean = () => false, maxBatches = LIVE_MAX_BATCHES, topUp = false): Promise<LiveGoto> {
    const read = this.busy.then(() => (url.includes(GUEST_SEARCH) ? this.collectSearch(url, timeoutMs, stopping, maxBatches, topUp) : this.read(url, timeoutMs)));
    this.busy = read.catch(() => undefined);
    return read;
  }

  /** The details the search-results page the tab is on shows now: the job it opened by itself when it loaded, or the card opened last. */
  pane(): Promise<Pane> {
    const asked = this.busy.then(async () => JSON.parse(await this.js(paneJs)) as Pane);
    this.busy = asked.catch(() => undefined);
    return asked;
  }

  /**
   * Opens a job's card on the search-results page the tab is on, as a person's click does, and
   * waits for the page to load the job's details: the page asks LinkedIn itself, as it does for
   * every click, and stays where it is. Status 200 with the details; 429 when LinkedIn refused the
   * page's request; 999 when the tab is no longer on the search (a wall took its place); 0 when the
   * page holds no such card or nothing came in time.
   */
  open(jobId: string, timeoutMs = 20_000): Promise<{ status: number; html: string }> {
    const opened = this.busy.then(async () => {
      if ((await this.js(openJs(jobId))).trim() !== "clicked") return { status: 0, html: "" };
      for (const end = Date.now() + timeoutMs; Date.now() < end;) {
        await sleep(this.pollMs);
        let p: Pane;
        try { p = JSON.parse(await this.js(paneJs)) as Pane; } catch (e) { if (e instanceof NotAllowed) throw e; continue; }
        if (!p.path.startsWith("/jobs/search")) return { status: 999, html: "" };
        if (p.asked !== jobId) continue; // the page has not asked for this job yet
        if (p.status >= 400) return { status: p.status, html: "" };
        // The pane still shows the job before until the answer is drawn: the details must be this job's.
        if (p.id === jobId && p.html.includes(jobId)) return { status: 200, html: p.html };
      }
      return { status: 0, html: "" };
    });
    this.busy = opened.catch(() => undefined);
    return opened;
  }

  private async read(url: string, timeoutMs: number): Promise<LiveGoto> {
    const { landed, status } = await this.settle(url, timeoutMs);
    const body = await this.js(bodyJs);
    // No answer from LinkedIn at all: status 0, so the visit is not taken for one that read the page.
    if (isBrowserError(landed, status, body)) return { url: landed, status: 0, body: "" };
    if (isRefusal(landed, body)) return { url: landed, status: 999, body: "", wall: true };
    return { url: landed, status: status === 0 ? 200 : status, body };
  }

  /**
   * A search visit for a guest search URL: the search-results page, then the jobs after the ones
   * it shows, 10 a request. The body is the page followed by what the requests brought, all in the
   * guest search's card format.
   */
  private async collectSearch(guestUrl: string, timeoutMs: number, stopping: () => boolean = () => false, maxBatches = LIVE_MAX_BATCHES, topUp = false): Promise<LiveGoto> {
    const page = await this.read(humanSearchUrl(guestUrl), timeoutMs);
    if (page.status !== 200) return page;
    const seen = new Set(jobIds(page.body));
    // The page shows the first jobs of the list; the requests go on from there, 10 further each
    // time whatever they bring, so a list that moves while it is read costs repeats, not jobs.
    const first = seen.size;
    let body = page.body;
    let cut: number | undefined;
    let stopped = false;
    // A top-up (owner's request 2026-11-29: the page shows 60 jobs and more had matched, on 128 of a
    // day's 233 visits) asks only for the jobs the page says it left out, as a person who scrolls
    // on or presses "See more jobs" does: a person's pause apart, not the pace's gap, which spaces
    // one visit from the next. It does not begin while LinkedIn has told the reader to stop.
    // A refusal is waited out as the pace says (a minute) and the same jobs are asked for again;
    // TOP_UP_REFUSALS in a row end it, and the visit keeps what it has. The first top-up ended at
    // its first refusal, and that same hour the owner scrolled the page by hand: of the page's own
    // five requests for further jobs LinkedIn served three and refused two, the last one served
    // after the refusals. A person keeps scrolling.
    const more = topUp ? Math.min(maxBatches, Math.max(0, Math.ceil(((matchedCount(page.body) ?? 0) - first) / 10))) : maxBatches;
    const wait = (): number => (topUp ? Math.max(0, this.pace.s.blockedUntil - Date.now()) : this.pace.waitMs());
    if (topUp && more > 0 && wait() > 0) return { ...page, shown: first };
    for (let batch = 0, empty = 0, refusals = 0; batch < more && empty < 2;) {
      // The wait the pace asks for can be minutes: the window is kept minimized through it.
      for (let w = wait(); w > 0 && !stopping(); w = wait()) {
        await this.keepBack();
        await sleep(Math.min(w, 5_000));
      }
      // A visit can last hours (48 requests 5 minutes apart, 2026-11-27). A worker told to stop
      // does not wait for its end, and what the visit has listed is not thrown away: until then
      // the worker had to be killed, and the visit's jobs went with it.
      if (stopping()) { stopped = true; break; }
      await sleep(this.pause());
      this.pace.took();
      let r: Batch;
      try {
        r = JSON.parse(await this.js(batchJs(batchUrl(guestUrl, first + batch * 10)))) as Batch;
      } catch {
        break; // a request that could not be made ends the visit with what it has
      }
      if (r.status === 429) {
        // The visit waits as the pace says and asks for the same jobs again: it goes on to its
        // full depth, only slower. Three such answers in a row end it with what it has.
        this.pace.tooMany(r.retryAfter * 1000);
        if (++refusals < (topUp ? TOP_UP_REFUSALS : 3)) continue;
        cut = 429;
        break;
      }
      if (r.status === 999) { this.pace.refused(); cut = 999; break; }
      if (r.status !== 200) break;
      refusals = 0;
      this.pace.served();
      const before = seen.size;
      for (const id of jobIds(r.body)) seen.add(id);
      empty = seen.size === before ? empty + 1 : 0;
      body += r.body;
      batch++;
    }
    return stopped ? { ...page, body, cut, stopped, shown: first } : { ...page, body, cut, shown: first };
  }
}

/** Brave has "Allow JavaScript from Apple Events" switched off: nothing can be read until the owner switches it on. */
export class NotAllowed extends Error {}

const frontmostApp = async (exec: Exec): Promise<string> => {
  try { return (await exec(`tell application "System Events" to get name of first application process whose frontmost is true`)).trim(); } catch { return ""; }
};
/** Puts the app that was in front back in front, when ours took its place. */
const giveForegroundBack = async (exec: Exec, to: string, ours: string): Promise<void> => {
  if (!to || to === ours) return;
  try { await exec(`tell application "System Events" to set frontmost of process "${to}" to true`); } catch { /* the owner's next click does it */ }
};

/**
 * The worker's own Brave window: found by its remembered id, or made (empty, minimized through
 * Brave's own scripting, the app that was in front put back there) and remembered.
 */
export const braveLiveTab = (pace: Pace = new Pace(), exec: Exec = execOsascript, windowFile: string = liveWindowFile()): LiveTab => {
  const app = "Brave Browser";
  let id = 0;
  try { id = Number((JSON.parse(readFileSync(windowFile, "utf8")) as { id?: number }).id ?? 0); } catch { /* first run */ }
  let verified = 0;
  const window = async (): Promise<string> => {
    // Checked once a minute, not on every call: each check is an Apple Events round trip.
    if (id && Date.now() - verified < 60_000) return `id ${id}`;
    if (id) {
      try {
        // The same call puts the window back when something has un-minimized it (both readers'
        // windows were found shown on 2026-11-26, cause not known). Minimizing through Brave
        // brings nothing to the front.
        if (Number(await exec(`tell application "${app}"
if not minimized of window id ${id} then set minimized of window id ${id} to true
get id of window id ${id}
end tell`)) === id) {
          verified = Date.now();
          return `id ${id}`;
        }
      } catch { /* the window was closed: make a new one */ }
    }
    // Making a window is the one thing that brings Brave to the front: Brave activates itself for
    // every new window, and again when a window's URL is set. So it is one script: note the app in
    // front, make the window on an empty page that runs JavaScript (every later navigation starts
    // from inside the page, which activates nothing), put that app back in front, then minimize.
    // Measured 2026-11-25: Brave is in front for about 180 ms; with the app put back last, 1 s.
    const made = Number(await exec(`tell application "System Events" to set appInFront to name of first application process whose frontmost is true
tell application "${app}"
set w to make new window
set URL of active tab of w to "about:blank"
end tell
if appInFront is not "${app}" then tell application "System Events" to set frontmost of process appInFront to true
tell application "${app}"
set minimized of w to true
return id of w
end tell`));
    if (!Number.isFinite(made) || made <= 0) throw new Error(`could not make the worker's own ${app} window`);
    id = made;
    verified = Date.now();
    try {
      mkdirSync(dirname(windowFile), { recursive: true });
      writeFileSync(windowFile, JSON.stringify({ id }));
    } catch { /* used for this run, not remembered for the next */ }
    return `id ${id}`;
  };
  let kept = 0;
  const keepBack = async (): Promise<void> => {
    if (!id || Date.now() - kept < 60_000) return;
    kept = Date.now();
    try {
      await exec(`if application "${app}" is running then
tell application "${app}" to if not minimized of window id ${id} then set minimized of window id ${id} to true
end if`);
    } catch { /* the window was closed: the next read makes a new one */ }
  };
  return new LiveTab({ app, window, exec, pace, keepBack });
};

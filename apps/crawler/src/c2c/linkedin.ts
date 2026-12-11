// LinkedIn jobs without logging in, like Dice: LinkedIn's public (logged-out) job search, filtered by
// keyword, location and date, and each job's public page for its description. Owner's decision
// 2026-11-21: LinkedIn's robots.txt is overridden for this, and we never work around a refusal.
//
// LinkedIn blocks a logged-out address for hours once it is read too fast, and asking during a block
// can keep it going. So every plain request, search or job page, goes through one budget (Budget):
// at most N requests an hour (30 to start), at least 3600/N seconds apart; a refusal (429) stops all
// LinkedIn requests for a cooldown (6 h, doubling to 24 h) and halves N; a day without refusals grows
// N by 5, up to 60. The budget is saved, so a restart does not ask early.
//
// - Search: contract jobs in the United States posted in the last 24 hours, newest first, for each
//   search in SEARCHES in turn: the role words in KEYWORDS, and before each of them one of the
//   contract-term searches (C2C words, W2 words) joined to role words. Whose turn it is is saved,
//   so a restart goes on from there. The pages are read in one of two ways:
//   - Plain HTTP, the default, as SwiftlaneBot: one page of 10 jobs, and a further page only while
//     every job on the page was new.
//   - Live (LINKEDIN_LIVE=1, owner's decision 2026-11-25; linkedin-live.ts): a Brave window of the
//     worker's own, minimized, reads the search-results page a person sees. Since 2026-11-27 it
//     reads that page alone (its 60 jobs for one request), for a few searches that hold every
//     keyword between them (ROUNDS), each asking for the jobs of the minutes since its last
//     visit (quickWindow), one request every QUICK_GAP_MS. Until then it read one keyword at a
//     time, the page and up to 440 jobs after it 10 a request, which took a visit hours.
//     LinkedIn sees a browser there, not SwiftlaneBot (docs/DECISIONS.md). Live reads have a
//     person's pause before every request and a pace that follows LinkedIn's refusals (Pace in
//     linkedin-live.ts).
//   The search does not keep to the job type asked for: of the stored jobs whose page states a
//   type, all 8 are full-time (2026-11-25), and a sample of 333 contract jobs another site lists
//   from LinkedIn held none of ours. Only a job's own page says what kind of job it is.
// - Descriptions: one job page after every DESCRIPTION_EVERY search pages, newest first, and
//   whatever is left while no search runs. Live, a job's description and details come from the
//   search-results page itself (readPanes): the job the page opens when it loads and the cards
//   opened after it. No request of our own asks for a job's text there (owner's question
//   2026-11-29; until then one turn in six did). The employment type LinkedIn states decides the
//   job's contract or full-time tag (typedTerms).
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { sql } from "drizzle-orm";
import { connect } from "@swiftlane/db";
import { extract, htmlToText } from "./extract.ts";
import { type LinkedinJob, parseLinkedinJob, typedTerms } from "./linkedin-fill.ts";
import { braveLiveTab, humanPause, LIVE_MORE_BATCHES, Pace, resultCount, type LiveGoto, type LiveTab, type PaceState, type Pane } from "./linkedin-live.ts";
import { fillFromOrigins } from "./linkedin-origin.ts";
import type { RawReq } from "./sources.ts";
import { knownIds, saveReq } from "./store.ts";

type Db = ReturnType<typeof connect>["db"];

// Role words, not technologies: of the 333 sample jobs (2026-11-25) 215 carry one of these in the
// title and 278 in the title or text, against 83 and 199 for the 25 technology keywords used
// before ("Java", "AWS", ...). The public search matches the text loosely: the job-type filter
// in searchUrl is meant to keep this to contract work, where bare "C2C" or "Contract" as a keyword
// returned box-truck drivers (2026-11-21).
export const KEYWORDS = ["Engineer", "Developer", "Analyst", "Architect", "Administrator", "Consultant", "Data", "Security", "Cloud"];

// Searches by the words vendors use for the kind of contract (owner's request 2026-11-26), next to
// the role words: the job-type filter is not kept, so the role searches bring mostly full-time
// jobs. The words are joined to role words, which keeps out what a bare "C2C" matched. Checked
// 2026-11-26: the signed-out search keeps to quoted words, OR and AND, and the first ten jobs of
// the C2C search were all IT contracts from staffing firms.
// A search's name goes into each job it finds ("Found on LinkedIn for: ..."), and that text is
// read for the job's tags. So the names must not themselves say C2C, W2 or contract: a job is
// tagged by what its own text says ("W2 only, no C2C" is found by the C2C search too).
/**
 * `share`: how often the search has its turn, against a role word's 1 (nextSearch).
 * `types`: LinkedIn's job types the search asks for ("C": contract); "": every type.
 */
export interface Search { name: string; keywords: string; share: number; types: string }
/** In the name of every contract-term search: the jobs they find are read before other searches' (fillOneDescription). */
export const TERM_SEARCH = "(vendor-terms search)";
const ROLES = `(${KEYWORDS.slice(0, 6).join(" OR ")})`;
export const TERM_SEARCHES: Search[] = [
  { name: `Corp-Corp words ${TERM_SEARCH}`, keywords: `("C2C" OR "corp to corp" OR "corp-to-corp") AND ${ROLES}`, share: 2, types: "C" },
  { name: `W-form words ${TERM_SEARCH}`, keywords: `("W2" OR "W-2") AND (contract OR contractor) AND ${ROLES}`, share: 2, types: "C" },
];
// Searches by technology (owner's request 2026-11-27: Java, AI, forward deployed engineers and
// the technologies next to them, full-time as well as contract). The role words do find these
// jobs, but as a few among the 500 a visit lists of a day's "Engineer" jobs (7,000 and more); a
// search of their own lists them. They ask for every job type: a job's own page says which it is
// (typedTerms). Quoted where the words must stand together. The three the owner named come round
// twice as often as the rest.
export const TECH_SEARCHES: Search[] = [
  { name: "Java", keywords: "Java", share: 2, types: "" },
  { name: "AI", keywords: `"AI Engineer" OR "Machine Learning" OR "Generative AI" OR GenAI OR LLM`, share: 2, types: "" },
  { name: "Forward Deployed", keywords: `"Forward Deployed"`, share: 2, types: "" },
  { name: "Python", keywords: "Python", share: 1, types: "" },
  { name: "Full Stack", keywords: `"Full Stack" OR "Backend Engineer" OR React OR "Node.js"`, share: 1, types: "" },
  { name: "DevOps", keywords: "DevOps OR Kubernetes OR AWS OR Azure", share: 1, types: "" },
];
// Every search. The contract-term searches and the technologies the owner named have their turn
// twice as often as the rest: a live visit asks only for the jobs since that search's last visit,
// so a search that comes round sooner has a shorter list to read. LinkedIn's pace is the same
// whatever the list (about 290 requests a day at one every 5 minutes, 2026-11-27): a search added
// here takes its requests from the others.
export const SEARCHES: Search[] = [...TERM_SEARCHES, ...TECH_SEARCHES, ...KEYWORDS.map((k) => ({ name: k, keywords: k, share: 1, types: "C" }))];

// The live reader's searches (owner's request 2026-11-27: every keyword, every 10 minutes, not one
// keyword at a time). Every keyword above is in one of them, joined by OR. A visit reads the
// search page alone: it holds the first 60 jobs for one request, where each request for further
// jobs brings 10, and LinkedIn refused none of the 18 search pages asked from 2026-11-26 to 27
// while it refused 13 requests for further jobs. With a window of minutes instead of a day the
// page is the whole list, as long as fewer than 60 jobs matched in it (the visit's log line says).
//
// No search asks for a job type (owner's request 2026-11-28: full-time and W2 jobs as well as
// contracts, for the role words and the contract terms too). The signed-out search has no
// job-type filter to keep to: of 29 jobs the role words found while they asked for contracts and
// whose own text states a type, 27 were full-time and 1 a contract, the same mix as the
// technologies, which asked for none. So a job type cannot split a search, and the same words
// asked twice bring the same jobs. Words can: the last two searches are the role words and the
// technologies again, joined to the words a contract job's text uses (CONTRACT_WORDS). They are
// parts of the two large searches, and a part is worth its own turn: the contract-terms search is
// a part of the role words too, and from 2026-11-27 to 28 it still found 20 jobs a visit that the
// role words, visited every 13 minutes, had not listed.
//
// The two large searches have four turns to the others' two. At one request every 5 minutes
// (QUICK_GAP_MS), every one of them a search page, each large search comes round about every 18
// minutes and each of the others about every 35.
const or = (searches: Search[]) => searches.map((s) => s.keywords).join(" OR ");
const CONTRACT_WORDS = `(contract OR contractor OR "contract to hire" OR C2H OR 1099)`;
export const ROUNDS: Search[] = [
  { name: "Technology words", keywords: or(TECH_SEARCHES), share: 4, types: "" },
  { name: "Role words", keywords: KEYWORDS.join(" OR "), share: 4, types: "" },
  { name: `Corp-Corp and W-form words ${TERM_SEARCH}`, keywords: `("C2C" OR "corp to corp" OR "corp-to-corp" OR "W2" OR "W-2") AND ${ROLES}`, share: 2, types: "" },
  { name: `Role words with hire-term words ${TERM_SEARCH}`, keywords: `${CONTRACT_WORDS} AND (${KEYWORDS.join(" OR ")})`, share: 2, types: "" },
  { name: `Technology words with hire-term words ${TERM_SEARCH}`, keywords: `${CONTRACT_WORDS} AND (${or(TECH_SEARCHES)})`, share: 2, types: "" },
];
/** The least time between two requests of the live reader, whatever LinkedIn's own pace allows: 12 an hour, as it was served on 2026-11-27. */
export const QUICK_GAP_MS = 5 * 60_000;
/** How long one live pass goes on taking turns (the worker starts the next pass an hour after this one began). */
const LIVE_PASS_MS = 59 * 60_000;

/**
 * The search whose turn it is. One that never had a turn goes first, in the list's order; after
 * that the one that has waited longest, a search with share 2 counting as waiting twice as long.
 * Until 2026-11-27 the turns went round the list by a saved position: a restart that began the
 * list again, or a search added at the front, sent the searches at the back to the end of a round
 * that takes days at LinkedIn's pace (Data, Security and Cloud waited 23 hours that day).
 */
export function nextSearch(searches: Search[], turns: Record<string, number>, now = Date.now()): Search {
  let best = searches[0]!;
  let longest = -Infinity;
  for (const s of searches) {
    const last = turns[s.name];
    if (last === undefined) return s;
    const waited = (now - last) * s.share;
    if (waited > longest) { best = s; longest = waited; }
  }
  return best;
}
const WINDOW_S = 86_400;
const MAX_PAGES = 3;
const DESCRIPTION_EVERY = 4;
const UA = "SwiftlaneBot/0.1 (+https://github.com/sai-sarat-19/swiftlane)";
const STATE_DIR = resolve(import.meta.dirname, "../../../../research/.linkedin_state");
const PLAN_FILE = `${STATE_DIR}/plan.json`;
const BUDGET_FILE = `${STATE_DIR}/budget.json`;
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
/** The pages are read in the worker's own Brave window (linkedin-live.ts) instead of by plain HTTP. */
export const LIVE = process.env.LINKEDIN_LIVE === "1";
/**
 * A pass first gives LinkedIn jobs the text of the same job on a career site or on Dice
 * (linkedin-origin.ts). On since the owner's yes of 2026-11-29; LINKEDIN_ORIGIN_TEXT=0 turns it off.
 * Not more often than every ORIGIN_EVERY_MS: its lookup reads every stored description, 21 seconds
 * on a quiet machine and seven minutes and more on the day it was turned on, with the Mac short of
 * memory and the description reader busy.
 */
const ORIGIN_TEXT = process.env.LINKEDIN_ORIGIN_TEXT !== "0";
export const ORIGIN_EVERY_MS = 3 * 3_600_000;
let lastOriginFill = 0;
/** Is the fill from the origin due? Not while it is off, and not within ORIGIN_EVERY_MS of the last one. */
export const originFillDue = (last: number, now = Date.now(), on = ORIGIN_TEXT): boolean => on && now - last >= ORIGIN_EVERY_MS;

const HOUR = 3_600_000;
// `last` is when the last request went out. It is saved with the rest: kept only in memory, a
// restart asked at once, whatever the gap, and two of four refusals in three days (2026-11-24
// 11:24, 2026-11-25 16:31 UTC) came within two minutes of a restart.
export interface BudgetState { perHour: number; blockedUntil: number; cooldownMs: number; lastRefusal: number; lastGrow: number; last: number }

export class Budget {
  s: BudgetState;
  constructor(s?: Partial<BudgetState>, now = Date.now()) {
    this.s = { perHour: 30, blockedUntil: 0, cooldownMs: 6 * HOUR, lastRefusal: 0, lastGrow: now, last: 0, ...s };
  }
  // How long until the next request may go out.
  waitMs(now = Date.now()): number {
    return Math.max(0, this.s.blockedUntil - now, this.s.last + HOUR / this.s.perHour - now);
  }
  took(now = Date.now()) { this.s.last = now; }
  refused(now = Date.now()) {
    this.s.blockedUntil = now + this.s.cooldownMs;
    this.s.cooldownMs = Math.min(this.s.cooldownMs * 2, 24 * HOUR);
    this.s.perHour = Math.max(5, Math.floor(this.s.perHour / 2));
    this.s.lastRefusal = now;
  }
  succeeded(now = Date.now()) {
    if (now - this.s.lastRefusal > 24 * HOUR && now - this.s.lastGrow > 24 * HOUR) {
      this.s.perHour = Math.min(60, this.s.perHour + 5);
      this.s.lastGrow = now;
      this.s.cooldownMs = 6 * HOUR;
    }
  }
}

const budget = new Budget(existsSync(BUDGET_FILE) ? (JSON.parse(readFileSync(BUDGET_FILE, "utf8")) as BudgetState) : undefined);
const saveBudget = () => { mkdirSync(STATE_DIR, { recursive: true }); writeFileSync(BUDGET_FILE, JSON.stringify(budget.s)); };
export const budgetState = () => ({ ...budget.s });
let searching = false;
export const linkedinSearching = () => searching;

/** The last line of a job's card: the search that found it. */
export const foundBy = (search: string) => `Found on LinkedIn for: ${search}`;

export class Throttled extends Error {}
/** A live page that could not be read at all (Brave not answering, the page not loading, job pages walled): LinkedIn said nothing about the job. */
export class Unread extends Error {}

// https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=Engineer&location=United%20States&f_TPR=r86400&f_JT=C&sortBy=DD&start=10
// f_JT is LinkedIn's job type (C: contract; left out for every type), sortBy=DD newest first.
export function searchUrl(keyword: string, seconds: number, start: number, types = "C"): string {
  const q = new URLSearchParams({ keywords: keyword, location: "United States", f_TPR: `r${seconds}`, ...(types ? { f_JT: types } : {}), sortBy: "DD", start: String(start) });
  return `https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?${q}`;
}

const clean = (s: string | undefined) => (s ? htmlToText(s).replace(/\s+/g, " ").trim() : "");

// Job cards of one public search page.
export function parseSearchCards(html: string, keyword: string): RawReq[] {
  const out: RawReq[] = [];
  const seen = new Set<string>();
  for (const chunk of html.split('data-entity-urn="urn:li:jobPosting:').slice(1)) {
    const id = chunk.match(/^(\d+)/)?.[1];
    const card = chunk.split("</li>", 1)[0] ?? "";
    const title = clean(card.match(/base-search-card__title[^>]*>([\s\S]*?)<\/h3>/)?.[1]);
    // A live visit lists a job twice, on the guest page and on the search-results page: kept once.
    if (!id || !title || seen.has(id)) continue;
    seen.add(id);
    const company = clean(card.match(/base-search-card__subtitle[^>]*>([\s\S]*?)<\/h4>/)?.[1]) || null;
    const location = clean(card.match(/job-search-card__location[^>]*>([\s\S]*?)<\/span>/)?.[1]) || null;
    const day = card.match(/<time[^>]*datetime="(\d{4}-\d{2}-\d{2})"/)?.[1];
    out.push({
      origin: "linkedin", originId: id, url: `https://www.linkedin.com/jobs/view/${id}/`,
      title, location, company, sender: null, emails: [],
      body: [company, location, foundBy(keyword)].filter(Boolean).join("\n"),
      postedAt: day ? new Date(`${day}T12:00:00Z`) : null,
    });
  }
  return out;
}

// Every LinkedIn request goes through the budget.
async function get(url: string, stopping = () => false): Promise<string> {
  for (let w = budget.waitMs(); w > 0 && !stopping(); w = budget.waitMs()) await pause(Math.min(w, 5_000));
  if (stopping()) throw new Error("stopping");
  budget.took();
  saveBudget();
  const res = await fetch(url, { headers: { "User-Agent": UA, "Accept-Language": "en-US,en;q=0.9" }, signal: AbortSignal.timeout(60_000) });
  if (res.status === 429 || res.status === 999) { budget.refused(); saveBudget(); throw new Throttled(`LinkedIn ${res.status}`); }
  budget.succeeded();
  saveBudget();
  if (!res.ok) throw new Error(`LinkedIn ${res.status}`);
  return res.text();
}

// Live reads keep no hourly budget (owner's decision 2026-11-25). Their pace, and what LinkedIn's
// refusals do to it, is linkedin-live.ts's Pace, saved in LIVE_FILE apart from the plain reader's
// budget.
const LIVE_FILE = `${STATE_DIR}/live.json`;
const pace = new Pace(existsSync(LIVE_FILE) ? (JSON.parse(readFileSync(LIVE_FILE, "utf8")) as PaceState) : undefined,
  (s) => { mkdirSync(STATE_DIR, { recursive: true }); writeFileSync(LIVE_FILE, JSON.stringify(s)); });
const iso = (ms: number) => new Date(ms).toISOString();
const paceLine = () => `no live reads until ${iso(pace.s.blockedUntil)}, then at least ${Math.round(pace.s.gapMs / 1000)} s apart`;

// The live reader's tab: one Brave window of the worker's own, found or made on first use.
let liveTab: LiveTab | null = null;
const tab = () => liveTab ??= braveLiveTab(pace);

// The wait before a live request: as long as the pace says, then a person's pause. The window is
// kept minimized through it (a wait can last hours, and something has shown the window before).
async function paced(stopping: () => boolean): Promise<void> {
  for (let w = pace.waitMs(); w > 0 && !stopping(); w = pace.waitMs()) {
    await tab().keepBack();
    await pause(Math.min(w, 5_000));
  }
  if (stopping()) throw new Error("stopping");
  await pause(humanPause());
  pace.took();
}

// The live reader's own floor under LinkedIn's pace: no request sooner than QUICK_GAP_MS after
// the last one. LinkedIn's pace shrinks its gap while requests are served, down to none, and
// search pages are served: without a floor the reader would ask every few seconds, all day.
// The window is kept minimized through the wait.
async function spaced(stopping: () => boolean): Promise<void> {
  for (let w = pace.s.last + QUICK_GAP_MS - Date.now(); w > 0 && !stopping(); w = pace.s.last + QUICK_GAP_MS - Date.now()) {
    await tab().keepBack();
    await pause(Math.min(w, 5_000));
  }
}

// One live read: a search visit or a job page.
async function liveRead(url: string, stopping = () => false, maxBatches?: number, topUp = false): Promise<LiveGoto> {
  const jobPage = url.includes("/jobs/view/");
  if (jobPage && Date.now() < pace.s.pagesBlockedUntil) throw new Unread(`job pages are walled until ${iso(pace.s.pagesBlockedUntil)}`);
  await paced(stopping);
  const r = await tab().goto(url, 60_000, stopping, maxBatches, topUp).catch((e) => { throw new Unread(`Brave: ${(e as Error).message}`); });
  if (jobPage && r.wall) {
    pace.jobPagesWalled();
    throw new Unread(`LinkedIn put its sign-in wall or security check in place of a job page; no job pages until ${iso(pace.s.pagesBlockedUntil)}, searches go on`);
  }
  if (r.status === 429) { pace.tooMany(); throw new Throttled("LinkedIn 429"); }
  if (r.status === 999) { pace.refused(); throw new Throttled("LinkedIn 999"); }
  // The browser's own error page: nothing came from LinkedIn, nothing was read and nothing was refused.
  if (r.status === 0) throw new Unread("no page came from LinkedIn (the browser showed its own error page; is the Mac offline?)");
  // The page came and LinkedIn's refusals ended the visit early: what was read is kept (the tab has told the pace).
  if (r.cut) console.error(iso(Date.now()), `linkedin: LinkedIn's refusals (${r.cut}) ended a visit early; ${paceLine()}`);
  else pace.served();
  if (r.status !== 200) throw new Error(`LinkedIn ${r.status}`);
  return r;
}
const getLive = async (url: string, stopping = () => false): Promise<string> => (await liveRead(url, stopping)).body;

// ---- descriptions from the search-results page itself ------------------------------------------
//
// Owner's request 2026-11-29: a new LinkedIn job should have its description, read as a person
// reads it, by opening the jobs' cards on the search page. Until then a job's text came by one
// request of our own every sixth turn: two an hour, a quarter of them refused, and 15 of
// every 100 jobs had a description. That request went on beside the cards until the owner asked
// later that day whether it was needed: it was not. In four hours it took 6 turns for 5 texts
// (and 2 refusals, which held up the searches too), where a search visit brings about one text
// from the page it is on and the visit's new jobs as well. LinkedIn counts every load of a job's
// details the same, so a separate request adds none: it only takes a turn from the searches.
//
// The search page asks LinkedIn for the first job's details by itself when it loads (every visit
// looked at on 2026-11-29 was answered 200), and for a job's whenever its card is clicked. So
// after a visit the reader takes the details the page already shows, at no request of ours, and
// then opens up to `n` more cards of jobs that have no text yet, newest first, a person's pause
// before each. How many is LinkedIn's to say, and each of its answers is followed:
// - it starts at CLICKS_START a visit, and CLICKS_GROW_AFTER full visits without a refusal add
//   one, up to CLICKS_MAX;
// - a refusal (429) ends the visit's clicks, halves the number, and no card is opened for
//   CLICKS_REST_MS. The pace of the whole reader hears of it too (Pace.tooMany), as of any 429.
// - the tab found off the search page after a click is a wall: no job details for a day (Pace).
// LinkedIn's limit is counted over a stretch of time (linkedin-live.ts): CLICKS_MAX keeps the
// page's own requests and ours near 60 an hour, the most it has served before refusing.
export interface Clicks { n: number; clean: number; restUntil: number }
export const CLICKS_START = 2;
export const CLICKS_MAX = 5;
export const CLICKS_GROW_AFTER = 6;
export const CLICKS_REST_MS = 30 * 60_000;
/** The cards to open on the next visit, after one that opened `opened` and was or was not refused. */
export function nextClicks(c: Clicks, opened: number, refused: boolean, now = Date.now()): Clicks {
  if (refused) return { n: Math.max(1, Math.floor(c.n / 2)), clean: 0, restUntil: now + CLICKS_REST_MS };
  if (opened < c.n) return c; // fewer jobs needed a text than it may open: says nothing about more
  const clean = c.clean + 1;
  return clean >= CLICKS_GROW_AFTER ? { n: Math.min(CLICKS_MAX, c.n + 1), clean: 0, restUntil: c.restUntil } : { ...c, clean };
}
const CLICKS_FILE = `${STATE_DIR}/clicks.json`;
const readClicks = (): Clicks => {
  try { return { n: CLICKS_START, clean: 0, restUntil: 0, ...(JSON.parse(readFileSync(CLICKS_FILE, "utf8")) as Partial<Clicks>) }; } catch { return { n: CLICKS_START, clean: 0, restUntil: 0 }; }
};
const saveClicks = (c: Clicks) => { mkdirSync(STATE_DIR, { recursive: true }); writeFileSync(CLICKS_FILE, JSON.stringify(c)); };
/** A person's pause before opening the next card: 8 to 15 seconds, the time to look at the job just opened. */
const clickPause = (): number => 8000 + Math.floor(Math.random() * 7000);

/** A job's details by opening its card on the search page the tab is on. null: the page holds no such card, or nothing came in time. */
async function liveOpen(jobId: string): Promise<string | null> {
  const r = await tab().open(jobId).catch((e) => { throw new Unread(`Brave: ${(e as Error).message}`); });
  if (r.status === 429) { pace.tooMany(); throw new Throttled("LinkedIn 429"); }
  if (r.status === 999) {
    pace.jobPagesWalled();
    throw new Unread(`the tab left the search page after a card was opened; no job details until ${iso(pace.s.pagesBlockedUntil)}, searches go on`);
  }
  if (r.status !== 200) return null;
  pace.served();
  return r.html;
}

/**
 * The job whose details the page's pane holds, by the last request the page made for a job's
 * details: the card it shows as open, or the job the page was asked to open (`wanted`, which need
 * not be among the cards). "" when the pane holds nothing we can name: no details, a refused
 * request, or details of a job that is neither.
 */
export function paneJob(shown: Pick<Pane, "id" | "html" | "asked" | "status"> | null, wanted?: string): string {
  if (!shown || shown.status !== 200 || !shown.html || !shown.asked) return "";
  return shown.asked === shown.id || shown.asked === wanted ? shown.asked : "";
}

// The page opens one job's details by itself every time it loads: the first job of its list, which
// we mostly hold already (2026-11-29: of 52 visits, 18 gave a text we did not have). A visit now
// names the job to open (currentJobId): the newest LinkedIn job that holds only its card, a
// contract-term search's first, since only a job's own text says whether it is C2C or W2. A job
// named once is not named again by this worker: LinkedIn may no longer have it, and the next
// visit's turn goes to the next job.
const named = new Set<string>();
async function nextWanted(db: Db): Promise<CardRow | null> {
  if (named.size > 5000) named.clear();
  const [r] = await db.execute(sql`select id, origin_id, title, body from c2c_reqs where origin = 'linkedin' and octet_length(body) < 500
    and body not like '%(no description on LinkedIn)%' and body not like '%(short description on LinkedIn)%'
    and first_seen_at > now() - interval '7 days'
    and origin_id not in (select jsonb_array_elements_text(${JSON.stringify([...named])}::jsonb))
    order by (body like ${`%${TERM_SEARCH}%`}) desc, coalesce(posted_at, first_seen_at) desc limit 1`) as unknown as CardRow[];
  if (r) named.add(r.origin_id);
  return r ?? null;
}

/**
 * After a live search visit: the descriptions the page itself gives for the jobs it lists (`ids`,
 * in the page's order) and for the job it was asked to open (`wanted`). Returns how many were stored.
 */
async function readPanes(db: Db, ids: string[], stopping: () => boolean, log = console.log, wanted: CardRow | null = null): Promise<number> {
  if (!ids.length && !wanted) return 0;
  const rows = await db.execute(sql`select id, origin_id, title, body from c2c_reqs where origin = 'linkedin'
    and origin_id in (select jsonb_array_elements_text(${JSON.stringify(ids)}::jsonb)) and octet_length(body) < 500
    and body not like '%(no description on LinkedIn)%' and body not like '%(short description on LinkedIn)%'`) as unknown as CardRow[];
  const need = new Map(rows.map((r) => [r.origin_id, r]));
  if (wanted) need.set(wanted.origin_id, wanted);
  let read = 0, opened = 0, refused = "";
  // The job the page opened by itself when it loaded: its details are already there.
  const shown = await tab().pane().catch(() => null);
  const own = need.get(paneJob(shown, wanted?.origin_id));
  if (own) { await storeDetails(db, own, parseLinkedinJob(shown!.html)); need.delete(own.origin_id); read++; }
  const c = readClicks();
  const now = Date.now();
  if (now >= c.restUntil && now >= pace.s.blockedUntil && now >= pace.s.pagesBlockedUntil) {
    for (const id of ids) {
      const row = need.get(id);
      if (!row) continue;
      if (opened >= c.n || stopping()) break;
      await pause(clickPause());
      if (stopping()) break;
      let html: string | null;
      try { html = await liveOpen(id); } catch (e) {
        if (!(e instanceof Throttled) && !(e instanceof Unread)) throw e;
        refused = e instanceof Throttled ? "LinkedIn refused the next card (429)" : (e as Error).message;
        break;
      }
      opened++;
      if (html === null) continue;
      await storeDetails(db, row, parseLinkedinJob(html));
      read++;
    }
    const next = nextClicks(c, opened, !!refused, Date.now());
    if (next !== c) saveClicks(next);
    if (refused) log(new Date().toISOString(), `linkedin: ${refused}; no cards opened until ${iso(next.restUntil)}, then ${next.n} a visit`);
  }
  if (read) log(new Date().toISOString(), `linkedin: details of ${read} jobs read from the search page (${own ? (own === wanted ? "the one it was asked to open" : "the one it opened itself") : "none it opened itself"}, ${opened} cards opened)`);
  return read;
}

// After LinkedIn's refusals end a top-up, visits read the search page alone for this long. It was an
// hour after the first refusal, until the page scrolled by hand showed LinkedIn serving the next
// request moments after refusing one.
export const MORE_REST_MS = 15 * 60_000;
let moreRestUntil = 0;

// LinkedIn's list is not in date order, whatever the address asks for (seen 2026-11-25: jobs 4 to
// 23 hours old mixed through the first 90 of a list of "7,000+"). So a day's list can never be
// read whole, 500 jobs at a time, and every visit would bring a different part of it with the
// same jobs again. A live visit therefore asks only for what was posted since the keyword's last
// visit, and half an hour more: few enough to read whole, and almost all of it new. A day at the
// first visit, never less than an hour.
const VISITS_FILE = `${STATE_DIR}/visits.json`;
const readVisits = (): Record<string, number> => {
  try { return JSON.parse(readFileSync(VISITS_FILE, "utf8")) as Record<string, number>; } catch { return {}; }
};
const saveVisits = (v: Record<string, number>) => { mkdirSync(STATE_DIR, { recursive: true }); writeFileSync(VISITS_FILE, JSON.stringify(v)); };
export const liveWindow = (lastVisit: number | undefined, now = Date.now()): number =>
  Math.min(WINDOW_S, Math.max(3600, Math.ceil((now - (lastVisit ?? 0)) / 1000) + 1800));

/**
 * The window, in seconds, of a visit that reads the search page alone: the time since the search's
 * last visit that listed jobs and 10 minutes more (a job can reach the search some minutes after
 * its posting time), 20 minutes at least. A search never visited asks for the last hour. One not
 * read for long (the Mac was offline, LinkedIn refused the address for hours) asks for all the time
 * since, a day at most: the page and its top-up bring the first 160 of them. Until 2026-11-30 the
 * most was two hours, so the rest of a longer gap was never asked for (6.5 hours offline that day);
 * until 2026-11-28 it was one hour, less than the 66 minutes between two visits of the search with
 * the fewest turns.
 */
export const QUICK_WINDOW_MAX_S = 86_400;
export const quickWindow = (lastVisit: number | undefined, now = Date.now()): number =>
  lastVisit === undefined ? 3600 : Math.min(QUICK_WINDOW_MAX_S, Math.max(1200, Math.ceil((now - lastVisit) / 1000) + 600));

/**
 * True when a visit read its search: it listed jobs. Only then does the search's next window start
 * from this visit. A page with no job on it (nothing matched, or a page that was not the search)
 * leaves the mark where it was, so the next visit asks for that time again and a little more.
 */
export const visitCounts = (listed: number): boolean => listed > 0;

// Newest first, a page of jobs we all hold already means the rest of the list is known too; a page
// that was new from top to bottom may be followed by more.
export const deeper = (listed: number, unseen: number, page: number) => listed > 0 && unseen === listed && page + 1 < MAX_PAGES;

// When each search last had its turn, by name (nextSearch). A file from before 2026-11-27 holds a
// position in the list instead and reads as no turns taken.
const readTurns = (): Record<string, number> => {
  try { return (JSON.parse(readFileSync(PLAN_FILE, "utf8")) as { turns?: Record<string, number> }).turns ?? {}; } catch { return {}; }
};
const saveTurns = (turns: Record<string, number>) => { mkdirSync(STATE_DIR, { recursive: true }); writeFileSync(PLAN_FILE, JSON.stringify({ turns })); };

// As many turns as there are searches, each to the search whose turn it is (nextSearch). A refusal
// ends the pass and leaves the search its turn: the next pass's first request waits out the
// cooldown. Plain HTTP reads a keyword page by page; a live visit reads its whole list at once.
export async function linkedinPass(db: Db, stopping = () => false, log = console.log, live = LIVE): Promise<number> {
  const t = { requests: 0, listed: 0, saved: 0, described: 0 };
  const read = live ? getLive : get;
  // First, the text we already hold: jobs whose company posted them on its own site or on Dice
  // too (linkedin-origin.ts). It asks LinkedIn for nothing, so it runs whatever LinkedIn's pace.
  if (originFillDue(lastOriginFill)) {
    lastOriginFill = Date.now();
    try {
      const got = await fillFromOrigins(db);
      if (got.site + got.dice) log(new Date().toISOString(), `linkedin: text of ${got.site + got.dice} jobs taken from where they were posted first (${got.site} company career sites, ${got.dice} Dice)`);
    } catch (e) {
      console.error(`linkedin text from the origin: ${(e as Error).message}`);
    }
  }
  if (live) {
    // The window first: a closed Brave or a missing permission shows here, before a request is spent.
    try {
      await tab().ready();
    } catch (e) {
      console.error(`linkedin: Brave is not answering, nothing read: ${(e as Error).message}`);
      return 0;
    }
    log(new Date().toISOString(), "linkedin: reading live pages in the worker's own Brave window");
  }
  const turns = readTurns();
  const visits = live ? readVisits() : {};
  const list = live ? ROUNDS : SEARCHES;
  const t0 = Date.now();
  searching = true;
  try {
    // Plain HTTP: one turn for every search. Live: turns for LIVE_PASS_MS, one request every
    // QUICK_GAP_MS, a search page each time (its jobs' texts come from that page, readPanes).
    for (let turn = 0; !stopping() && (live ? Date.now() - t0 < LIVE_PASS_MS : turn < list.length); turn++) {
      if (live) {
        await spaced(stopping);
        if (stopping()) break;
      }
      const search = nextSearch(list, turns);
      const k = search.name;
      try {
        for (let page = 0; !stopping(); page++) {
          const started = Date.now();
          const since = live ? quickWindow(visits[k], started) : WINDOW_S;
          // Live: the page opens one job's details when it loads; it is asked for a job that still holds only its card.
          const wanted = live ? await nextWanted(db).catch(() => null) : null;
          // The page shows 60 jobs at most. When it says more matched, the visit asks for the next ones too
          // (LIVE_MORE_BATCHES requests of 10), unless LinkedIn's refusals ended a top-up in the last MORE_REST_MS.
          const more = Date.now() >= moreRestUntil ? LIVE_MORE_BATCHES : 0;
          const visit = live ? await liveRead(`${searchUrl(search.keywords, since, 0, search.types)}${wanted ? `&currentJobId=${wanted.origin_id}` : ""}`, stopping, more, true) : null;
          if (visit?.cut === 429) {
            moreRestUntil = Date.now() + MORE_REST_MS;
            log(new Date().toISOString(), `linkedin: LinkedIn refused the requests for further jobs (429) twice in a row; visits read the page alone until ${iso(moreRestUntil)}`);
          }
          const cards = parseSearchCards(visit ? visit.body : await get(searchUrl(search.keywords, since, page * 10, search.types), stopping), k);
          t.requests++;
          t.listed += cards.length;
          const have = await knownIds(db, "linkedin", cards.map((c) => c.originId));
          const unseen = cards.filter((x) => !have.has(x.originId));
          for (const c of unseen) {
            const old = c.postedAt && c.postedAt.getTime() < Date.now() - 86_400_000;
            if (await saveReq(db, c, old ? c.postedAt! : undefined)) t.saved++;
          }
          if (visit) {
            // 60 listed is a full page: more matched in the window than the page shows. The page says how many matched.
            const matched = resultCount(visit.body);
            log(new Date().toISOString(), `linkedin: "${k}" search page, jobs of the last ${Math.round(since / 60)} min: ${cards.length} listed${matched ? ` of ${matched} that matched` : ""}, ${unseen.length} new`);
            if (visitCounts(cards.length)) {
              visits[k] = started;
              saveVisits(visits);
            }
            // The page is still open: the descriptions it gives by itself and by opening its cards.
            try {
              // Only the jobs the page itself shows have a card to open; the further ones came by requests.
              t.described += await readPanes(db, cards.slice(0, visit.shown ?? cards.length).map((c) => c.originId), stopping, log, wanted);
            } catch (e) {
              console.error(`linkedin details from the search page: ${(e as Error).message}`);
            }
          }
          else if (t.requests % DESCRIPTION_EVERY === 0 && await fillOneDescription(db, stopping, read)) t.described++;
          if (live || !deeper(cards.length, unseen.length, page)) break;
        }
      } catch (e) {
        if (e instanceof Throttled) {
          const b = budgetState();
          log(new Date().toISOString(), live ? `linkedin: refused at "${k}"; ${paceLine()}`
            : `linkedin: refused at "${k}"; no LinkedIn requests until ${new Date(b.blockedUntil).toISOString()}, then ${b.perHour} an hour`);
          // Live, "too many requests" is waited out as the pace says and the search keeps its
          // turn. A refusal of the address ends the pass: nothing is asked for hours.
          if (live && e.message === "LinkedIn 429") continue;
          break;
        }
        if ((e as Error).message === "stopping") break;
        console.error(`linkedin "${k}": ${(e as Error).message}`);
      }
      turns[k] = Date.now();
      saveTurns(turns);
    }
  } finally {
    searching = false;
  }
  // New jobs for each request is the number to watch: 10 a page when plain HTTP reads the list newest first.
  log(new Date().toISOString(), `linkedin: ${t.requests} ${live ? "live visits" : "search pages"}, ${t.listed} jobs listed, ${t.saved} new, ${t.described} descriptions`);
  return t.saved;
}

const textArray = (xs: string[]) =>
  sql`(select coalesce(array_agg(v), '{}') from jsonb_array_elements_text(${JSON.stringify(xs)}::jsonb) v)`;

interface CardRow { id: number; origin_id: string; title: string; body: string }
/**
 * Writes a job's details under its card, or the note that LinkedIn has none, and reads the job's
 * tags from the whole text; the employment type LinkedIn states decides between contract and
 * full-time (typedTerms). The job goes to the archive again (archived_at null): the copy made of
 * its card has no text.
 */
async function storeDetails(db: Db, r: CardRow, job: LinkedinJob | null): Promise<void> {
  let body = job ? `${r.body}\n\n${job.details}` : `${r.body}\n(no description on LinkedIn)`;
  // A description this short would leave the job looking unread, to be asked for again and again ahead of every other.
  if (job && body.length < 500) body += "\n(short description on LinkedIn)";
  const x = extract(r.title, body);
  await db.execute(sql`update c2c_reqs set body = ${body.slice(0, 20000)}, terms = ${textArray(typedTerms(x.terms, job?.type))}, visa = ${textArray(x.visa)},
    rates = ${textArray(x.rates)}, contact_emails = ${textArray(x.emails)}, contact_phones = ${textArray(x.phones)},
    posted_at = coalesce(posted_at, ${job?.postedAt?.toISOString() ?? null}::timestamptz),
    archived_at = null where id = ${r.id}`);
}

// The description and details of the newest LinkedIn job that has only its card, by a request of
// our own for the job's page (the plain HTTP reader). The jobs found by a contract-term search
// come first: only a job's own text says whether it is C2C or W2. False when none is left. A job
// whose page LinkedIn no longer serves, or serves without a description, is marked and not asked
// for again; a refusal throws and leaves the job for a later turn.
// Live, it asks for nothing and answers false: there the search page gives the texts (readPanes).
// The worker's loop for the minute between two passes (main.ts) calls this with the live reader,
// and until 2026-11-29 that was one more request of our own for a job's details about every hour.
export async function fillOneDescription(db: Db, stopping = () => false, read: (url: string, stopping: () => boolean) => Promise<string> = LIVE ? getLive : get): Promise<boolean> {
  if (read === getLive) return false;
  const [r] = await db.execute(sql`select id, origin_id, title, body from c2c_reqs where origin = 'linkedin' and length(body) < 500
    and body not like '%(no description on LinkedIn)%' and body not like '%(short description on LinkedIn)%'
    order by (body like ${`%${TERM_SEARCH}%`}) desc, coalesce(posted_at, first_seen_at) desc limit 1`) as unknown as
    { id: number; origin_id: string; title: string; body: string }[];
  if (!r) return false;
  const job = parseLinkedinJob(await read(`https://www.linkedin.com/jobs/view/${r.origin_id}`, stopping).catch((e) => {
    if (e instanceof Throttled || e instanceof Unread || (e as Error).message === "stopping") throw e;
    return "";
  }));
  await storeDetails(db, r, job);
  return true;
}

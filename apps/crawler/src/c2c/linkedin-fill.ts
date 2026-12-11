// Fills in the description and details of LinkedIn jobs we stored with only their search card, from
// each job's public, logged-out page (linkedin.com/jobs/view/<id>, its schema.org JobPosting). Read
// only, no login, one job per minute (LinkedIn throttles faster readers); a refusal pauses 15
// minutes and three in a row stop the run. Owner's decision 2026-11-21: LinkedIn's robots.txt is
// overridden for this, nothing else.
// Usage (apps/crawler): node --env-file=../../.env src/c2c/linkedin-fill.ts
import { sql } from "drizzle-orm";
import { connect } from "@swiftlane/db";
import { extract, htmlToText } from "./extract.ts";

const UA = "SwiftlaneBot/0.1 (+https://github.com/sai-sarat-19/swiftlane)";
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

type Ld = { "@type"?: string; title?: string; description?: string; datePosted?: string; validThrough?: string;
  employmentType?: string; industry?: string; hiringOrganization?: { name?: string };
  experienceRequirements?: { monthsOfExperience?: number } | string;
  jobLocation?: { address?: { addressLocality?: string; addressRegion?: string; addressCountry?: string } } };

// The job's details from its public page, as text for the stored body: from the page's JobPosting
// block, or from the page's own markup when it has none (the page as a browser renders it, and the
// piece of page the search results show when a job's card is opened). `type` is the employment
// type as LinkedIn states it ("Full-time", "Contract", "FULL_TIME", "CONTRACTOR"), when it does.
export interface LinkedinJob { details: string; postedAt: Date | null; type: string | null }
export function parseLinkedinJob(html: string, now = Date.now()): LinkedinJob | null {
  let jp: Ld | undefined;
  for (const m of html.matchAll(/<script[^>]*application\/ld\+json[^>]*>([\s\S]*?)<\/script>/gi)) {
    try {
      const d = JSON.parse(m[1]!) as Ld | Ld[];
      jp = (Array.isArray(d) ? d : [d]).find((x) => x?.["@type"] === "JobPosting") ?? jp;
    } catch { /* malformed block */ }
  }
  if (!jp?.description) return parseRenderedJob(html, now);
  // The description is HTML escaped once more inside the JSON ("&lt;p&gt;").
  const description = htmlToText(htmlToText(jp.description));
  const a = jp.jobLocation?.address;
  const months = typeof jp.experienceRequirements === "object" ? jp.experienceRequirements?.monthsOfExperience : undefined;
  const facts = [
    jp.employmentType ? `Employment type: ${jp.employmentType}` : null,
    jp.industry ? `Industry: ${htmlToText(jp.industry)}` : null,
    months ? `Experience: ${Math.round(months / 12)}+ years` : null,
    a ? `Location: ${[a.addressLocality, a.addressRegion, a.addressCountry].filter(Boolean).join(", ")}` : null,
    jp.validThrough ? `Open until: ${jp.validThrough.slice(0, 10)}` : null,
  ].filter(Boolean).join("\n");
  const posted = jp.datePosted ? new Date(jp.datePosted) : null;
  return { details: `${facts}\n\n${description}`.trim(), postedAt: posted && !Number.isNaN(posted.getTime()) ? posted : null, type: jp.employmentType ?? null };
}

const NAMED_CONTRACT = ["c2c", "w2", "1099", "c2h"];
/**
 * The tags of a LinkedIn job whose employment type LinkedIn states: that type decides between
 * "contract" and "full_time", where the words of the description alone would often say both (a
 * full-time job that mentions "6 months" or "long-term", a contract with "full-time hours").
 * - Contract or Temporary: a contract, not full-time.
 * - Full-time: full-time, and a contract as well only when the text names a kind of contract
 *   (C2C, W2, 1099, contract to hire): staffing firms post contracts under LinkedIn's default type.
 * - Any other type, or none stated: the tags the words gave.
 */
export function typedTerms(terms: string[], type: string | null | undefined): string[] {
  const t = (type ?? "").toLowerCase().replace(/[^a-z]/g, "");
  if (t === "contract" || t === "contractor" || t === "temporary") return [...new Set([...terms.filter((x) => x !== "full_time"), "contract"])];
  if (t === "fulltime") return [...new Set([...terms.filter((x) => x !== "contract" || terms.some((y) => NAMED_CONTRACT.includes(y))), "full_time"])];
  return terms;
}

const line = (s: string | undefined) => (s ? htmlToText(s).replace(/\s+/g, " ").trim() : "");
const AGO_MS: Record<string, number> = { minute: 60_000, hour: 3_600_000, day: 86_400_000, week: 7 * 86_400_000, month: 30 * 86_400_000 };

// The public job page without a JobPosting block: the description is the first "show more" text
// block, the details are the criteria list under it, and the post time is "3 hours ago" in the top
// card, so it is known only to that unit.
function parseRenderedJob(html: string, now: number): LinkedinJob | null {
  const description = htmlToText(html.match(/<div[^>]*show-more-less-html__markup[^>]*>([\s\S]*?)<\/div>/)?.[1] ?? "").trim();
  if (!description) return null;
  const criteria = new Map<string, string>();
  for (const m of html.matchAll(/description__job-criteria-subheader[^>]*>([\s\S]*?)<\/h3>\s*<span[^>]*>([\s\S]*?)<\/span>/g)) criteria.set(line(m[1]), line(m[2]));
  const place = line(html.match(/<span class="topcard__flavor topcard__flavor--bullet"[^>]*>([\s\S]*?)<\/span>/)?.[1]);
  const facts = [
    criteria.get("Employment type") ? `Employment type: ${criteria.get("Employment type")}` : null,
    criteria.get("Industries") ? `Industry: ${criteria.get("Industries")}` : null,
    criteria.get("Seniority level") ? `Seniority level: ${criteria.get("Seniority level")}` : null,
    criteria.get("Job function") ? `Job function: ${criteria.get("Job function")}` : null,
    place ? `Location: ${place}` : null,
  ].filter(Boolean).join("\n");
  const ago = html.match(/posted-time-ago__text[^>]*>\s*(\d+)\s+(minute|hour|day|week|month)s?\s+ago/);
  return { details: `${facts}\n\n${description}`.trim(), postedAt: ago ? new Date(now - Number(ago[1]) * AGO_MS[ago[2]!]!) : null, type: criteria.get("Employment type") ?? null };
}

const textArray = (xs: string[]) =>
  sql`(select coalesce(array_agg(v), '{}') from jsonb_array_elements_text(${JSON.stringify(xs)}::jsonb) v)`;

if (import.meta.main) {
  const { db, client } = connect();
  const rows = await db.execute(sql`select id, origin_id, title, body from c2c_reqs
    where origin = 'linkedin' and length(body) < 500 order by id desc`) as unknown as { id: number; origin_id: string; title: string; body: string }[];
  console.log(new Date().toISOString(), `linkedin fill: ${rows.length} jobs with only their card`);
  let filled = 0, gone = 0, refusals = 0;
  for (const r of rows) {
    const res = await fetch(`https://www.linkedin.com/jobs/view/${r.origin_id}`, {
      headers: { "User-Agent": UA, "Accept-Language": "en-US,en;q=0.9" }, signal: AbortSignal.timeout(60_000),
    }).catch(() => null);
    if (!res || res.status === 429 || res.status === 999 || res.status >= 500) {
      if (++refusals >= 3) { console.error("stopping: LinkedIn keeps refusing; rerun later to continue"); break; }
      console.error(new Date().toISOString(), `linkedin ${r.origin_id}: refused (${res?.status ?? "network"}), pausing 15 minutes`);
      await pause(900_000);
      continue;
    }
    refusals = 0;
    const job = res.ok ? parseLinkedinJob(await res.text()) : null;
    if (!job) { gone++; } else {
      const body = `${r.body}\n\n${job.details}`;
      const x = extract(r.title, body);
      await db.execute(sql`update c2c_reqs set body = ${body.slice(0, 20000)}, terms = ${textArray(typedTerms(x.terms, job.type))}, visa = ${textArray(x.visa)},
        rates = ${textArray(x.rates)}, contact_emails = ${textArray(x.emails)}, contact_phones = ${textArray(x.phones)},
        posted_at = coalesce(posted_at, ${job.postedAt?.toISOString() ?? null}::timestamptz) where id = ${r.id}`);
      filled++;
    }
    await pause(60_000);
  }
  console.log(new Date().toISOString(), `linkedin fill done: ${filled} filled, ${gone} closed or without a description`);
  await client.end();
}

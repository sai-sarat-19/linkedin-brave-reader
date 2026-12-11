// Reads the posts that are on the page. Nothing here asks LinkedIn for anything or touches the page:
// it only reads what the person's own search and scrolling have already put on the screen.
//
// LinkedIn changes the page's structure often and names its styles by code, so a post is found four
// ways, in turn: as a card of the search page as it is built since 2026 (seen 2026-12-05: a list item
// whose componentkey is "update-card-focus<card id>FeedType_...", the post's number packed inside one
// of its inner ids), by the post's own number written on its box (urn:li:activity:...), by a link to
// the post, and by the page's article boxes. Whatever the way, the box's whole visible text is kept as
// `raw`, so a post is not lost when the finer reading (author, headline, text) misses.
//
// The functions that need no page (time from the number, cleaning, addresses) are exported for
// node's tests; the rest runs in the page.
(function (root) {
  const URN = /urn:li:(activity|ugcPost|share):(\d{15,22})/;
  const URN_ATTRS = ["data-urn", "data-id", "data-chameleon-result-urn", "data-activity-urn", "data-entity-urn", "componentkey"];

  /** A LinkedIn post number carries its own time: the bits above the lowest 22 are milliseconds since 1970. */
  function activityTime(id) {
    try {
      const ms = Number(BigInt(id) >> 22n);
      return ms > 1.4e12 && ms < 2.2e12 ? new Date(ms).toISOString() : null;
    } catch { return null; }
  }

  /**
   * The time LinkedIn shows beside a post ("9m", "3h", "2d", "1w", "1mo"), as a moment before `now` (ms).
   * Only as exact as what is shown; used when a post's number, which carries the exact time, is not found.
   */
  const SHOWN = /^(\d+)\s?(mo|yr|s|m|h|d|w)s?\b/i;
  function shownTime(text, now) {
    const m = SHOWN.exec(String(text || "").trim());
    if (!m) return null;
    const unit = { s: 1e3, m: 6e4, h: 36e5, d: 864e5, w: 6048e5, mo: 2592e6, yr: 31536e6 }[m[2].toLowerCase()];
    return new Date(now - Number(m[1]) * unit).toISOString();
  }

  /** A search-page card's own id (stays the same for a post from one load of the page to the next). */
  function cardId(el) {
    const m = /^update-card-focus([A-Za-z0-9_-]{20,90}?)FeedType_/.exec((el.getAttribute && el.getAttribute("componentkey")) || "");
    return m ? m[1] : null;
  }

  /**
   * The post's number of a search-page card. The card's comment tools carry it in their id, as
   * "<base64>-replaceableCommentTools<card id>...": the base64 is a small protobuf message with one field, which
   * says what the post is, holding its numbers as zigzag varints (each number doubled):
   *   field 1: an activity { number }      field 2: a ugcPost { number }      field 3: a post in a group { group, number }
   * Checked 2026-12-05 against the numbers the page's own data states for its first cards, and by opening one
   * link of each kind. -> { kind, id, urn } or null. The id carries the post's time (activityTime).
   */
  function cardNumber(el) {
    const x = el.querySelector('[componentkey*="-replaceableCommentTools"], [id*="-replaceableCommentTools"]');
    const v = x && (x.getAttribute("componentkey") || x.id);
    const m = v && /^([A-Za-z0-9+/_=-]{8,60})-replaceableCommentTools/.exec(v);
    if (!m) return null;
    try {
      const bin = atob(m[1].replace(/-/g, "+").replace(/_/g, "/"));
      const kind = { 1: "activity", 2: "ugcPost", 3: "groupPost" }[bin.charCodeAt(0) >> 3];
      if (!kind || (bin.charCodeAt(0) & 7) !== 2) return null;
      const nums = [];
      for (let i = 2; i < bin.length;) {
        if ((bin.charCodeAt(i++) & 7) !== 0) return null;                 // every inner field is a varint
        let n = 0n, shift = 0n;
        for (; i < bin.length; i++) { const b = bin.charCodeAt(i); n |= BigInt(b & 0x7f) << shift; shift += 7n; if (!(b & 0x80)) { i++; break; } }
        nums.push(((n >> 1n) ^ -(n & 1n)).toString());
      }
      const id = nums[nums.length - 1];
      if (nums.length !== (kind === "groupPost" ? 2 : 1) || !/^\d{15,22}$/.test(id) || !activityTime(id)) return null;
      return { kind, id, urn: kind === "groupPost" ? `urn:li:groupPost:${nums[0]}-${id}` : `urn:li:${kind}:${id}` };
    } catch { return null; }
  }

  /** The page's text as a person reads it: screen-reader words and the "more" link taken out. */
  function clean(t) {
    return String(t || "")
      .replace(/ /g, " ")
      .replace(/\bhashtag\s*#/gi, "#")
      .replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").replace(/[ \t]{2,}/g, " ")
      .replace(/\s*(?:…|\.\.\.)\s*(?:see\s+)?more\s*$/i, "")
      .trim();
  }

  function emails(t) {
    const out = [];
    for (const m of String(t || "").matchAll(/[a-z0-9][a-z0-9._%+-]*@[a-z0-9][a-z0-9.-]*\.[a-z]{2,}/gi)) {
      const e = m[0].toLowerCase().replace(/\.+$/, "");
      if (!/\.(png|jpe?g|gif|webp|svg)$/.test(e) && !out.includes(e)) out.push(e);
    }
    return out;
  }

  function phones(t) {
    const out = [];
    for (const m of String(t || "").matchAll(/(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b/g)) {
      const p = m[0].trim();
      if (!out.includes(p)) out.push(p);
    }
    return out;
  }

  /** The post number written on a box, if any: { kind, id, urn }. */
  function urnOf(el) {
    for (const a of URN_ATTRS) {
      const v = el.getAttribute && el.getAttribute(a);
      const m = v && URN.exec(v);
      if (m) return { kind: m[1], id: m[2], urn: m[0] };
    }
    return null;
  }

  /** A box's whole text, hidden lines included, with line breaks where the page has them. */
  function withBreaks(el) {
    let out = "";
    const walk = (n) => {
      if (n.nodeType === 3) out += n.nodeValue;
      else if (n.nodeType === 1) {
        if (n.tagName === "BR") out += "\n";
        else if (!/^(SCRIPT|STYLE|BUTTON)$/.test(n.tagName)) { for (const c of n.childNodes) walk(c); if (/^(P|DIV|LI)$/.test(n.tagName)) out += "\n"; }
      }
    };
    walk(el);
    return out;
  }

  const firstLine = (t) => clean(t).split("\n").map((s) => s.trim()).filter(Boolean)[0] || "";
  const pick = (el, sels) => { for (const s of sels) { const x = el.querySelector(s); if (x && clean(x.innerText || x.textContent)) return x; } return null; };

  const TEXT_BOXES = ['[data-testid="expandable-text-box"]', ".update-components-text", ".feed-shared-update-v2__description", ".feed-shared-inline-show-more-text",
    '[data-view-name="feed-commentary"]', ".update-components-update-v2__commentary", ".feed-shared-text", "span.break-words"];

  /** The element that holds a post's text: a known text box, else the longest left-to-right block. */
  function textBox(el) {
    const known = pick(el, TEXT_BOXES);
    if (known) return known;
    let best = null, len = 0;
    for (const x of el.querySelectorAll('[dir="ltr"]')) { const n = clean(x.innerText || x.textContent).length; if (n > len) { best = x; len = n; } }
    return best;
  }

  /** The "…more" control of a post box, if it has one. */
  function moreControl(el) {
    for (const b of el.querySelectorAll('button, [role="button"], [class*="see-more"]')) {
      const t = (b.innerText || b.textContent || "").replace(/\s+/g, " ").trim();
      if (/^(?:…|\.\.\.)?\s*(?:see\s+)?more$/i.test(t)) return b;
    }
    return null;
  }

  /**
   * Is the post's text cut in the page itself? A post with a "…more" control is cut in one of two ways. Mostly the
   * whole text is in the page and only the styling hides the rest (the text's box is lower than its content): that
   * is read in full without touching anything. Otherwise the page holds only the beginning, and the rest comes
   * when "…more" is pressed: only then is the text cut for a reader.
   */
  function cutInPage(el) {
    if (!moreControl(el)) return false;
    const body = textBox(el);
    if (!body) return true;
    for (let x = body, i = 0; x && x !== el.parentElement && i < 4; x = x.parentElement, i++) {
      if (x.scrollHeight > x.clientHeight + 4 && getComputedStyle(x).overflowY !== "visible") return false;      // hidden by styling: all there
    }
    return true;
  }

  /** Every post box on the page: [{ el, urn }] (urn may be null when the box carries no number). */
  function findPosts(doc) {
    // 0. the search page's cards (2026): each is a post, with its number packed in an inner id
    const cards = [...doc.querySelectorAll('[role="listitem"][componentkey^="update-card-focus"]')].filter((el) => clean(el.innerText).length > 40);
    if (cards.length) return cards.map((el) => ({ el, urn: cardNumber(el), card: cardId(el) }));
    const found = new Map();
    // 1. boxes that carry a post number
    for (const el of doc.querySelectorAll(URN_ATTRS.map((a) => `[${a}*="urn:li:"]`).join(","))) {
      const u = urnOf(el);
      if (u && !found.has(u.urn) && clean(el.innerText).length > 40) found.set(u.urn, { el, urn: u });
    }
    // 2. links to a post: the nearest list item or article around the link is the box
    if (!found.size) {
      for (const a of doc.querySelectorAll('a[href*="urn:li:activity:"], a[href*="urn%3Ali%3Aactivity%3A"], a[href*="/posts/"]')) {
        const href = decodeURIComponent(a.getAttribute("href") || "");
        const m = URN.exec(href) || /-activity-(\d{15,22})/.exec(href);
        if (!m) continue;
        const id = m[2] || m[1];
        const urn = `urn:li:activity:${id}`;
        if (found.has(urn)) continue;
        const el = a.closest('li, [role="listitem"], [role="article"], article') || a.parentElement;
        if (el && clean(el.innerText).length > 40) found.set(urn, { el, urn: { kind: "activity", id, urn } });
      }
    }
    // 3. the page's article boxes, with no number
    if (!found.size) {
      let n = 0;
      for (const el of doc.querySelectorAll('[role="article"], article, [data-view-name="feed-full-update"]')) {
        if (clean(el.innerText).length > 80) found.set(`box-${n++}`, { el, urn: null });
      }
    }
    return [...found.values()];
  }

  /**
   * A search-page card's lines above its text, as the page lays them out: "Feed post", the name and the
   * degree (inside the profile link), the headline, the time ("9m •"), "Follow". -> { author, headline, shown }
   */
  function cardHeader(el, body) {
    const lines = [];
    for (const x of el.querySelectorAll("span, p")) {
      if (body && (body.contains(x) || (body.compareDocumentPosition(x) & 4))) break;          // 4: x comes after the text
      const own = [...x.childNodes].filter((c) => c.nodeType === 3).map((c) => c.nodeValue).join(" ").replace(/[\s\u200b]+/g, " ").trim();
      if (own) lines.push({ text: own, link: !!x.closest("a") });
    }
    const at = lines.findIndex((l) => !l.link && SHOWN.test(l.text));
    const before = lines.slice(0, at < 0 ? lines.length : at).filter((l) => !l.link && !/^(feed post|follow|following|promoted)$/i.test(l.text) && !/^•/.test(l.text));
    const menu = el.querySelector('[aria-label^="Open control menu for post by "]');
    const named = lines.find((l) => l.link && !/^•/.test(l.text));
    return {
      author: menu ? menu.getAttribute("aria-label").replace("Open control menu for post by ", "").trim() : (named ? named.text : ""),
      headline: before.length ? before[before.length - 1].text : "",
      shown: at < 0 ? "" : lines[at].text.replace(/\s*•.*$/, "").trim(),
    };
  }

  /** One post box as a record. `card`: the search-page card's id, when the box is such a card. */
  function readPost(el, urn, where, card) {
    const raw = clean(el.innerText).slice(0, 8000);
    const body = textBox(el);
    // textContent, not innerText: it gives the text the styling hides behind "…more" as well
    const text = body ? clean(body.textContent.length > (body.innerText || "").length + 20 ? withBreaks(body) : (body.innerText || body.textContent)) : "";
    const who = el.querySelector('a[href*="/in/"], a[href*="/company/"], a[href*="/school/"]');
    const nameEl = pick(el, [".update-components-actor__title span[aria-hidden='true']", ".update-components-actor__title", ".update-components-actor__name"]);
    const headEl = pick(el, [".update-components-actor__description span[aria-hidden='true']", ".update-components-actor__description"]);
    const whenEl = pick(el, [".update-components-actor__sub-description span[aria-hidden='true']", ".update-components-actor__sub-description"]);
    const whoLines = who ? clean(who.innerText).split("\n").map((s) => s.trim()).filter(Boolean) : [];
    const all = `${text}\n${raw}`;
    const head = card ? cardHeader(el, body) : null;
    const shown = head ? head.shown : (whenEl ? firstLine(whenEl.innerText) : "");
    const exact = urn ? activityTime(urn.id) : null;
    return {
      id: urn ? urn.id : null,
      urn: urn ? urn.urn : null,
      card: card || null,
      link: urn ? `https://www.linkedin.com/feed/update/${urn.urn}/` : null,
      posted_at: exact || shownTime(shown, Date.now()),
      posted_exact: !!exact,                      // false: worked out from the time the page shows ("3h"), not from the post's number
      posted_text: shown,
      author: head && head.author ? head.author : (nameEl ? firstLine(nameEl.innerText || nameEl.textContent) : (whoLines[0] || "")),
      author_link: who ? (who.href || "").split("?")[0] : "",
      author_headline: head ? head.headline : (headEl ? firstLine(headEl.innerText || headEl.textContent) : (whoLines[1] || "")),
      text,
      cut: cutInPage(el),                         // true: the page held only the beginning of the text when this was read
      raw,
      emails: emails(all),
      phones: phones(all),
      search: where.search,
      page: where.page,
      seen_at: new Date().toISOString(),
    };
  }

  /** What the address bar says the person searched for. */
  function whereAmI(loc) {
    let search = "";
    try { search = new URL(loc.href).searchParams.get("keywords") || ""; } catch { /* not a search */ }
    return { search, page: loc.pathname };
  }

  /** Is this a page of post search results (or a hashtag's posts)? The home feed is left alone. */
  const isPostPage = (path) => /^\/search\/results\/(content|all)\b/.test(path) || /^\/feed\/hashtag\//.test(path);

  const api = { URN, activityTime, shownTime, cardId, cardNumber, clean, emails, phones, urnOf, findPosts, readPost, whereAmI, isPostPage, textBox, moreControl, cutInPage };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.__postSaverReader = api;
})(typeof globalThis !== "undefined" ? globalThis : this);

#!/usr/bin/env python3
"""Build one edition of the Morning Digest (news deck + AI deck) from RSS feeds + the curated decks,
and write it into data/digests.json. Zero third-party dependencies (stdlib only),
zero API keys, zero cost. Designed to run unattended from GitHub Actions.

It is tolerant: any feed that fails is skipped. If the run can't assemble at
least feeds.MIN_ITEMS stories, it leaves yesterday's edition untouched.
"""
import json
import os
import re
import sys
import html
import time
import unicodedata
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from feeds import (FEEDS, BUCKET_ORDER, LLM_ORDER, AI_ORDER, AI_FEEDS, AI_RSS_ORDER,  # noqa: E402
                   MIN_ITEMS, BRIEF_QUOTA, BRIEF_MIN, BRIEF_MAX, IPO_LIST_URL, IPO_GMP_URL, IPO_ORDER)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "digests.json")
DECK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deck_worth_knowing.json")
NEWS_LLM = os.path.join(ROOT, "data", "news_llm.json")   # written by the 07:00 IST cloud routine
AI_LLM = os.path.join(ROOT, "data", "ai_llm.json")       # written by the 07:30 IST AI routine
POOL = os.path.join(ROOT, "data", "pool.json")            # article text for the morning summary run
TODO = os.path.join(ROOT, "data", "todo.json")            # the pool stories that still need a summary
SUMMARIES = os.path.join(ROOT, "data", "summaries.json")  # written by the summary routine (scripts/merge_summaries.py)
MAX_EDITIONS = 21
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
IST = timezone(timedelta(hours=5, minutes=30))
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["", "January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def fetch(url, timeout=20):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception as e:  # noqa: BLE001
        log("  ! fetch failed:", url, type(e).__name__, e)
        return None


def strip_ns(tag):
    return tag.split("}", 1)[1] if "}" in tag else tag


TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
# "6.5-7%" is a range, not a fall: en-dash it so the app's red/green % colouring skips it.
RANGE_RE = re.compile(r"(\d)-(\d)")

# "Made me smile" should be light. Drop offbeat-feed items that are actually grim.
BLOCK_SMILE = re.compile(r"\b(dead|dies|died|death|kill|killed|murder|shoot|shot|"
                         r"stab|stabbed|rape|raped|assault|abuse|kidnap|kidnapped|"
                         r"terror|bomb|blast|crash|quake|flood|wildfire|war|attack|"
                         r"suicide|missing|tragedy|hostage|victim|injured|wounded|"
                         r"drown|drowned|beheaded|dismember|corpse|overdose|"
                         r"paedophile|pedophile|molest|manslaughter)\b", re.I)


# Live blogs ("India News Live Updates, 6 October") are rolling pages, not stories.
LIVE_RE = re.compile(r"\blive(?: updates?| blog|:)", re.I)


def clean_text(s, limit=320):
    if not s:
        return ""
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = s.replace("[", "").replace("]", "")   # keep the app's link parser safe
    s = s.replace("*", "")
    s = RANGE_RE.sub("\\1\u2013\\2", WS_RE.sub(" ", s).strip())
    # drop common RSS boilerplate tails
    s = re.split(r"(?i)\b(the post|read more|continue reading|appeared first on)\b", s)[0].strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    dot = cut.rfind(". ")
    if dot > limit * 0.5:
        return cut[:dot + 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > 0 else cut).rstrip(",;: ") + "…"


def elem_text(el):
    return (el.text or "").strip() if el is not None else ""


def get_link(item):
    # RSS: <link>text</link>. Atom: <link href="..." rel="alternate"/>
    best = ""
    for ln in item:
        if strip_ns(ln.tag) != "link":
            continue
        href = ln.attrib.get("href")
        if href:
            rel = ln.attrib.get("rel", "alternate")
            if rel == "alternate":
                return href.strip()
            best = best or href.strip()
        elif (ln.text or "").strip():
            return ln.text.strip()
    return best


IMG_RE = re.compile(r"""<img[^>]+src=["']([^"']+)""", re.I)


def item_image(node):
    # The story's own photo: the widest media:content / media:thumbnail, else an image
    # enclosure, else the first <img> in the description. https only (the app is https).
    best, best_w = "", -1
    for ch in node.iter():
        t, a = strip_ns(ch.tag), ch.attrib
        u = (a.get("url") or "").strip()
        if not u:
            continue
        if t in ("content", "thumbnail"):
            if t == "content" and not re.search(r"image", a.get("medium", "") + a.get("type", "image")):
                continue
            w = int(a["width"]) if str(a.get("width", "")).isdigit() else 0
            if w > best_w:
                best, best_w = u, w
        elif t == "enclosure" and a.get("type", "").startswith("image") and best_w < 0:
            best, best_w = u, 0
    if not best:
        for ch in node:
            if strip_ns(ch.tag) in ("description", "encoded", "content", "summary") and ch.text:
                m = IMG_RE.search(ch.text)
                if m:
                    best = html.unescape(m.group(1))
                    break
    best = re.sub(r"^http://", "https://", best.strip())
    best = re.sub(r"(ichef\.bbci\.co\.uk/(?:ace/)?(?:standard|branded_news)/)\d{2,3}/", r"\g<1>800/", best)
    # Economic Times serves its originals (some are 6000px, 2 MB): ask for a phone-sized copy.
    best = re.sub(r"^https://img\.etimg\.com/photo/(msid-\d+)[^/]*$", r"https://img.etimg.com/thumb/\1,width-960,resizemode-4/photo.jpg", best)
    return safe_url(best)


def parse_feed(raw):
    """Return a list of (title, link, description, image) from RSS or Atom bytes."""
    if not raw:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        try:
            root = ET.fromstring(raw.decode("utf-8", "ignore"))
        except Exception:  # noqa: BLE001
            return []
    out = []
    for node in root.iter():
        if strip_ns(node.tag) not in ("item", "entry"):
            continue
        title = link = desc = ""
        for ch in node:
            t = strip_ns(ch.tag)
            if t == "title" and not title:
                title = elem_text(ch)
            elif t in ("description", "summary") and not desc:
                desc = elem_text(ch)
            elif t == "content" and not desc:
                desc = elem_text(ch)
        link = get_link(node)
        title = html.unescape(TAG_RE.sub("", title)).strip()
        if title and link:
            out.append((title, link.strip(), desc, item_image(node)))
    return out


def norm(title):
    return re.sub(r"[^a-z0-9]+", "", title.lower())[:60]


def safe_url(u):
    u = (u or "").strip()
    if not re.match(r"^https?://", u):
        return ""
    return u.replace(")", "%29").replace("(", "%28").replace(" ", "%20")


# Marketing trade feeds are heavy on people moves, agency wins and awards. Those are dropped, and stories
# about brands entering markets, launching, pricing, selling or advertising come first.
MKT_NOISE = re.compile(r"(?i)\b(appoint\w*|joins|join as|elevat\w+|promot(?:es|ed) \w+ (?:to|as)|steps? down|moves? on|resign\w*|"
                       r"quits|names \w+|new (?:ceo|cmo|coo|cfo)|cmo moves|(?:bags|wins|retains|awards?) .*(?:mandate|account|duties)|mandate|"
                       r"podcast|the backroom|award(?:s|ed)?|winners|jury|csr|passes away|obituary|tariffs?|court|gst|webinar)\b")
MKT_CORE = re.compile(r"(?i)\b(enter(?:s|ing)?|entry|debut\w*|launch\w*|expan\w+|stores?|outlets?|rolls? out|foray\w*|market share|"
                      r"campaigns?|brand\w*|rebrand\w*|reposition\w*|partner\w*|pric(?:e|es|ing)|sales|sell\w*|consumers?|shoppers?|"
                      r"retail\w*|d2c|quick commerce|q-comm\w*|e-?commerce|advert\w*|ads?|marketing|marketers?|premium\w*|distribution)\b")


def marketing_pick(items):
    keep = [x for x in items if not MKT_NOISE.search(x[0])]
    core = [x for x in keep if MKT_CORE.search(x[0])]
    return core + [x for x in keep if x not in core and MKT_CORE.search(x[2] or "")]


def collect(feeds=FEEDS):
    # Fetch each feed into its own list, then round-robin merge within a bucket so
    # sources are interleaved (not five stories from whichever feed came first).
    per_bucket = []       # list of (bucket, [feed_list, feed_list, ...]) preserving order
    index = {}
    for bucket, source, url, maxn in feeds:
        log("- fetching", source, "->", bucket)
        items = parse_feed(fetch(url))
        if bucket == "Marketing & sales":
            items = marketing_pick(items)
        feed_list, taken = [], 0
        for title, link, desc, img in items:
            if taken >= maxn:
                break
            u = safe_url(link)
            if not u or not norm(title) or LIVE_RE.search(title):
                continue
            if bucket == "Made me smile" and BLOCK_SMILE.search(title):
                continue
            body = "" if source == "Not the Onion" else \
                clean_text(desc, 220 if bucket == "Made me smile" else 320)
            feed_list.append({"headline": clean_text(title, 160), "body": body,
                              "source": source, "url": u, "key": norm(title), "img": img,
                          "feed": " ".join(clean_text(desc, 2000).split()[:180])})
            taken += 1
        log("    kept", taken)
        if bucket not in index:
            index[bucket] = len(per_bucket)
            per_bucket.append((bucket, []))
        per_bucket[index[bucket]][1].append(feed_list)

    buckets, seen = {}, set()
    for bucket, feed_lists in per_bucket:
        merged, i = [], 0
        while any(i < len(fl) for fl in feed_lists):
            for fl in feed_lists:
                if i < len(fl):
                    it = fl[i]
                    if it["key"] not in seen:
                        seen.add(it["key"])
                        merged.append(it)
            i += 1
        buckets[bucket] = merged
    return buckets


def add_worth_knowing(buckets, doy):
    try:
        deck = json.load(open(DECK, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log("  ! curated deck unavailable:", e)
        return
    if not deck:
        return
    n = len(deck)
    idxs = [doy % n, (doy * 7 + 3) % n]
    picks, used = [], set()
    for i in idxs:
        if i in used:
            i = (i + 1) % n
        used.add(i)
        picks.append(deck[i])
    buckets["Worth knowing"] = [
        {"headline": clean_text(p["title"], 160), "body": clean_text(p["body"], 340),
         "source": p.get("source", ""), "url": safe_url(p.get("url", ""))}
        for p in picks]


def brief_text(s):
    # Like clean_text but keeps the **bold** labels and the ¶ line-break marker the app renders.
    s = html.unescape(str(s or "")).replace("[", "").replace("]", "").replace("*", "")
    return RANGE_RE.sub("\\1\u2013\\2", WS_RE.sub(" ", s).strip())


# --- IPOs: open + upcoming mainboard issues -------------------------------------------
MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                   "sep", "oct", "nov", "dec"], 1)}


def page_text(x):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", x)).split())


def table_fields(page):
    # {label: value} from an IPO page: two-cell table rows (the old layout), then the stat tiles,
    # detail lists and timeline of the December 2026 layout.
    page = page.replace("<!-- -->", "")
    out = {}

    def put(k, v):
        k, v = page_text(k), page_text(v)
        if k and v and k not in out:
            out[k] = v
    for k, v in re.findall(r'<span class="ipo-stat__label">(.*?)<span class="ipo-stat__value">(.*?)</span>', page, re.S):
        put(k, v)
    for k, v in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", page, re.S):
        put(k, v)
    for key, day in re.findall(r'<li class="ipo-tl__item[^>]*data-key="(\w+)".*?<time[^>]*dateTime="(\d{4}-\d\d-\d\d)"', page, re.S):
        out.setdefault("@" + key, day)
    for row in re.findall(r"<tr.*?</tr>", page, re.S):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
        if len(cells) >= 2:
            put(cells[0], cells[1])
    return out


def iso_day(text):
    try:
        return datetime.strptime(text or "", "%Y-%m-%d").date()
    except ValueError:
        return None


def inr(n):
    # Indian digit grouping: 1465000 -> 14,65,000
    s = str(int(round(n)))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
    return head + "," + tail


def ipo_key(name):
    k = re.sub(r"[^a-z0-9 ]", "", name.lower())
    k = re.sub(r"\b(ipo|limited|ltd|india|open|upcoming|closed)\b", "", k)
    return re.sub(r"\s+", "", k)


def ipo_dates(text, year_hint):
    # "15 to 19 Oct, 2026" / "29 Oct to 3 Nov, 2026" -> (date, date) or (None, None)
    m = re.search(r"(\d{1,2})\s*([A-Za-z]{3})?\w*\s+to\s+(\d{1,2})\s+([A-Za-z]{3})\w*,?\s*(\d{4})?", text or "")
    if not m:
        return None, None
    d1, m1, d2, m2, y = m.groups()
    m2n = MON.get(m2.lower()[:3])
    m1n = MON.get((m1 or m2).lower()[:3])
    y = int(y or year_hint)
    try:
        close = datetime(y, m2n, int(d2)).date()
        open_ = datetime(y - (1 if m1n > m2n else 0), m1n, int(d1)).date()
    except (TypeError, ValueError):
        return None, None
    return open_, close


def short_date(d):
    return "%d %s" % (d.day, MONTHS[d.month][:3])


def ipo_gmp(today):
    # {ipo_key: (rupees, percent)} from ipomarket's GMP tables, or {ipo_key: None} for a row that is there
    # but could not be read. Columns are found by their HEADING, so a layout change never shows another
    # column's number as the GMP. The price cell of an open issue also holds a note ("₹15 updated 13h ago"),
    # so only the start of the cell has to be the price.
    raw = fetch(IPO_GMP_URL)
    page = raw.decode("utf-8", "ignore").replace("<!-- -->", "") if raw else ""
    out = {}
    for table in re.findall(r"<table.*?</table>", page, re.S):
        rows = [[page_text(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)]
                for r in re.findall(r"<tr.*?</tr>", table, re.S)]
        head = [h.lower() for h in rows[0]] if rows else []

        def col(start):
            return next((i for i, h in enumerate(head) if h.startswith(start)), None)
        c_name, c_gmp, c_pct, c_upd = col("company"), col("gmp (\u20b9)"), col("gmp %"), col("updated")
        if None in (c_name, c_gmp, c_pct):
            continue
        for cells in rows[1:]:
            if len(cells) != len(head):
                continue
            g = re.match(r"([+\u2212-]?)\s*\u20b9\s*([+\u2212-]?)([\d,]+(?:\.\d+)?)(?=\s+[A-Za-z(]|\s*$)", cells[c_gmp])
            p = re.match(r"([+\u2212-]?)(\d+(?:\.\d+)?)\s*%(?=\s|$)", cells[c_pct])
            if not g or not p:
                if re.search(r"\d", cells[c_gmp]):         # a figure we failed to read, not an empty cell
                    out[ipo_key(cells[c_name])] = None
                    log("  ! GMP: could not read", repr(cells[c_gmp]), "for", cells[c_name])
                continue
            upd = re.match(r"(\d{1,2}) ([A-Za-z]{3})", cells[c_upd]) if c_upd is not None else None
            if upd and MON.get(upd.group(2).lower()):      # skip quotes nobody has refreshed for 3+ days
                try:
                    day = datetime(today.year, MON[upd.group(2).lower()], int(upd.group(1))).date()
                    if day > today:
                        day = day.replace(year=today.year - 1)
                    if (today - day).days > 3:
                        continue
                except ValueError:
                    pass
            neg = (g.group(1) or g.group(2)) in ("-", "\u2212")
            val, pct = float(g.group(3).replace(",", "")), float(p.group(2))
            out[ipo_key(cells[c_name])] = (-val, -pct) if neg else (val, pct)
    if not out:
        log("  ! GMP: no quotes read - has the page moved or changed?", IPO_GMP_URL)
    return out


def ipo_card(url, name, status, today, gmps):
    raw = fetch(url)
    if not raw:
        return None
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw.decode("utf-8", "ignore"), flags=re.S)
    f = table_fields(page)
    open_, close = iso_day(f.get("@open")), iso_day(f.get("@close"))
    if not (open_ and close):
        open_, close = ipo_dates(f.get("IPO Date", ""), today.year)
    band = [int(x.replace(",", "")) for x in re.findall(r"₹\s*([\d,]+)", f.get("Price Band", ""))]
    top = band[-1] if band else None
    lot = re.search(r"([\d,]+)\s*(?:Shares|Units)", f.get("Lot Size", ""))
    lot = int(lot.group(1).replace(",", "")) if lot else None

    def crore(label):
        m = re.search(r"₹\s*([\d,.]+)\s*Cr", f.get(label, ""))
        return "₹%s Cr" % m.group(1) if m else ""
    size, fresh, ofs = (crore("Total Issue Size") or crore("Issue Size"), crore("Fresh Issue"),
                        crore("Offer for Sale"))
    sale = f.get("Sale Type", "")
    if fresh and ofs:
        kind = "fresh %s + OFS %s" % (fresh, ofs)
    elif re.search(r"(?i)ofs|offer for sale", sale) and not re.search(r"(?i)fresh", sale):
        kind = "OFS only"
    elif re.search(r"(?i)fresh", sale) and not re.search(r"(?i)offer for sale|ofs", sale):
        kind = "fresh issue only"
    else:
        kind = sale

    about = ""
    for m in re.finditer(r"<h[2-4][^>]*>(.*?)</h[2-4]>", page, re.S):
        if re.match(r"(?i)about\b", page_text(m.group(1))):
            para = re.search(r"<p[^>]*>(.*?)</p>", page[m.end():m.end() + 6000], re.S)
            if para:
                about = re.split(r"(?<=[a-z0-9)])\.\s", page_text(para.group(1)) + " ")[0]
            break
    cut = about.find(" is ")
    if 0 < cut < 90:                      # "X Ltd is one of India's ..." -> "One of India's ..."
        about = about[cut + 4:]
    about = clean_text(about[:1].upper() + about[1:], 120)

    if status == "open" and close:
        when = "Closes today" if close == today else "Open till " + short_date(close)
    elif open_:
        when = "Opens " + short_date(open_)
    else:
        when = "Dates to be announced"
    parts = ["**Status:** " + when]
    if about:
        parts.append("**Industry:** " + about)
    if size:
        parts.append("**Size:** " + size)
    if kind:
        parts.append("**Type:** " + kind)
    price = "₹%s–%s" % (inr(band[0]), inr(top)) if len(band) >= 2 else (f.get("Price Band") or "to be announced")
    lot_txt = ("%s shares (₹%s)" % (inr(lot), inr(lot * top))) if lot and top else "to be announced"
    parts.append("**Price band:** " + price)
    parts.append("**Lot:** " + lot_txt)
    gmp = next((v for k, v in gmps.items() if k and (k.startswith(ipo_key(name)[:8]) or
                                                     ipo_key(name).startswith(k[:8]))), 0)
    if gmp is None or not gmps:                             # our failure, so do not call it "not quoted"
        parts.append("**GMP:** could not be read")
    elif not gmp:
        parts.append("**GMP:** not quoted yet")
    else:
        parts.append("**GMP:** %s₹%s (%+.1f%% est. listing, unofficial)"
                     % ("-" if gmp[0] < 0 else "", ("%.1f" % abs(gmp[0])).replace(".0", ""), gmp[1]))
    subs = re.search(r"subscribed\s+([\d,.]+)\s+times"
                     r"(?:\s+on\s+([A-Za-z]{3})\w*\s+(\d{1,2}),\s*\d{4}\s+(\d{1,2}:\d\d)(?::\d\d)?\s*([AP]M))?", page_text(page.replace("<!-- -->", "")))
    if subs and status == "open":
        at = " (as of %s %s, %s %s)" % (subs.group(3), subs.group(2), subs.group(4), subs.group(5)) if subs.group(2) else ""
        parts.append("**Subscribed:** %sx%s" % (subs.group(1), at))
    lists = re.search(r"([A-Za-z]{3})\w*\s+(\d{1,2}),\s*(\d{4})", f.get("Listing Date", ""))
    if open_ and close:
        dates = ("%d–%s" % (open_.day, short_date(close)) if open_.month == close.month
                 else "%s–%s" % (short_date(open_), short_date(close)))
    else:
        dates = f.get("IPO Date", "")
    if dates:
        parts.append("**Dates:** " + dates)
    listing = iso_day(f.get("@listing"))
    if listing:
        parts.append("**Listing:** " + short_date(listing))
    elif lists and MON.get(lists.group(1).lower()):
        parts.append("**Listing:** %s %s" % (lists.group(2), MONTHS[MON[lists.group(1).lower()]][:3]))
    card = {"headline": brief_text(name), "body": " ¶".join(parts),
            "source": "Chittorgarh", "url": safe_url(url)}
    return (0 if status == "open" else 1, close or open_ or today, card)


def build_ipos(now):
    # {"Open now": [...closing soonest first], "Upcoming": [...]}; any failure -> {} (no IPO tab).
    try:
        raw = fetch(IPO_LIST_URL)
        page = raw.decode("utf-8", "ignore") if raw else ""
        listed, seen = [], set()
        for status, para in re.findall(r"(?is)<p>\s*The (current|upcoming) mainboard\b(.*?)</p>", page):
            for url, title in re.findall(r'href="(https://www\.chittorgarh\.com/ipo/[a-z0-9-]+/\d+/)"'
                                         r'\s+title="([^"]+)"', para):
                if url not in seen:
                    seen.add(url)
                    listed.append((url, re.sub(r"\s+IPO$", "", html.unescape(title)).strip(),
                                   "open" if status.lower() == "current" else "upcoming"))
        if not listed:
            log("  ! IPOs: no open or upcoming mainboard issues found")
            return {}
        gmps = ipo_gmp(now.date())
        cards = []
        for url, name, status in listed[:12]:
            time.sleep(1)
            c = ipo_card(url, name, status, now.date(), gmps)
            if c:
                cards.append(c)
        cards.sort(key=lambda c: (c[0], c[1]))
        log("IPOs:", len(cards), "| GMP quotes:", sum(1 for v in gmps.values() if v))
        return {"Open now": [c[2] for c in cards if c[0] == 0],
                "Upcoming": [c[2] for c in cards if c[0] == 1]}
    except Exception as e:  # noqa: BLE001
        log("  ! IPOs failed:", type(e).__name__, e)
        return {}


def load_llm(path, order, date):
    # Today's synthesized deck from a cloud routine, or None (missing, stale or malformed).
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if d.get("date") != date:
        log("  %s is for %s, not today - skipping it." % (os.path.basename(path), d.get("date")))
        return None
    names = {b for b, _ in order}
    buckets = {}
    for sec in d.get("sections", []):
        name = sec.get("name", "")
        if name not in names:
            continue
        items = []
        for it in sec.get("items", []):
            h, u = brief_text(it.get("headline")), safe_url(it.get("url"))
            if h:
                items.append({"headline": h[:160], "body": brief_text(it.get("summary")),
                              "source": brief_text(it.get("source")), "url": u})
        buckets[name] = items
    if not buckets:
        return None
    # Re-bold a leading "Label:" (brief_text strips asterisks), e.g. "**Markets:** ...".
    # Capped so a long line can't overflow the intro card (clean_text cuts at a sentence/word).
    overview = [re.sub(r"^([A-Z][A-Za-z &-]{1,24}):\s*", r"**\1:** ", clean_text(x, 150))
                for x in d.get("overview", [])][:2]
    return buckets, overview


# AI deck from RSS: route each story into a section by keyword (first match wins).
AI_WORD = re.compile(r"\b(ai|a\.i\.|artificial intelligence|genai|gen ai|llms?|gpt|chatgpt|openai|"
                     r"gemini|agentic|machine learning|deep learning)\b", re.I)
INDIA_WORD = re.compile(r"\b(india|indian|bengaluru|bangalore|mumbai|delhi|hyderabad|chennai|pune|"
                        r"meity|indiaai|reliance|jio|tcs|infosys|wipro|hcl|sarvam|krutrim)\b", re.I)
AI_ROUTES = [
    ("Policy & governments", re.compile(
        r"\b(trump|white house|congress|senate|regulat\w*|lawsuits?|sued|court|judge|bans?|banned|"
        r"export controls?|tariffs?|government|ministry|eu|european|commission|ai act|policy|"
        r"laws?|ftc|doj|antitrust|parliament|watermark\w*)\b", re.I)),
    ("China AI", re.compile(
        r"\b(china|chinese|beijing|deepseek|kimi|moonshot|alibaba|qwen|baidu|bytedance|tencent|"
        r"huawei|zhipu|minimax)\b", re.I)),
    ("Chips & compute", re.compile(
        r"\b(nvidia|amd|tsmc|intel|broadcom|arm|qualcomm|chips?|semiconductors?|gpus?|tpus?|"
        r"data ?cent(er|re)s?|compute|coreweave|stargate|oracle|supercomputer)\b", re.I)),
    ("Money & deals", re.compile(
        r"\b(funding|raises|raised|valuation|valued|ipo|acquires?|acquired|acquisition|"
        r"invest(s|ment|ors?)?|series [a-f]|deal)\b", re.I)),
]


def ai_section(it):
    text = it["headline"] + " " + it["body"]
    for name, rx in AI_ROUTES:
        if rx.search(text):
            return name
    return "Labs & models"


def build_ai_rss():
    pool = collect(AI_FEEDS)
    out = {name: [] for name, _ in AI_RSS_ORDER}
    for it in pool.get("India AI", []):
        text = it["headline"] + " " + it["body"]
        # ET Tech also carries global wire copy, so it needs an India angle; Inc42 is all-India.
        if AI_WORD.search(text) and (it["source"] == "Inc42" or INDIA_WORD.search(text)):
            out["India AI"].append(it)
    for it in pool.get("AI", []):
        out[ai_section(it)].append(it)
    return out


def latest_headlines(rss):
    # Interleave the RSS lanes into one short, intra-day "Latest headlines" section.
    lanes = [rss.get(b, []) for b, _ in BUCKET_ORDER]
    out, i = [], 0
    while any(i < len(l) for l in lanes):
        out.extend(l[i] for l in lanes if i < len(l))
        i += 1
    return out


NEWS_MIX = "**The mix:** world, India, business, marketing, tech and sport."
AI_MIX = "**The mix:** chips, labs, China, what the CEOs said and what Washington is doing."
AI_RSS_MIX = "**The mix:** labs, chips, China, policy, money and India AI, straight from the outlets."


def build_markdown(buckets, now, order, overview=None, mix=NEWS_MIX):
    display = "%s, %d %s %d" % (WEEKDAYS[now.weekday()], now.day, MONTHS[now.month], now.year)
    total = 0
    for b, cap in order:
        total += min(len(buckets.get(b, [])), cap)
    lines = ["# " + display, ""]
    lines.append("**%d picks**, fresh as of %02d:%02d IST." % (total, now.hour, now.minute))
    if overview:
        lines.extend(overview[:2])
    else:
        lines.append(mix)
    lines.append("")
    for bucket, cap in order:
        items = buckets.get(bucket, [])[:cap]
        if not items:
            continue
        lines.append("## " + bucket)
        lines.append("")
        for it in items:
            link = " [%s](%s)" % (it["source"], it["url"]) if it["url"] and it["source"] else ""
            body = (" " + it["body"]) if it["body"] else ""
            photo = " ![](%s)" % it["img"] if it.get("img") else ""   # the app shows it as the card photo
            lines.append("**%s**%s%s%s" % (it["headline"], body, link, photo))
            lines.append("")
    return "\n".join(lines).strip() + "\n", total


# --- Story summaries -----------------------------------------------------------------
# Feeds mostly carry a one-sentence blurb. Every build also saves each story's article
# text to data/pool.json and lists the ones still without a summary in data/todo.json. A short cloud
# run (no web access) writes a summary and an importance score, 1 to 5, for each story on that list,
# and every build uses them. Prompt: docs/summary-prompt.txt.
BOILER = re.compile(r"(?i)cookie|subscri|sign up|newsletter|copyright|all rights reserved|follow us|"
                    r"javascript|video can ?not be played|listen \d|ai narration|catch all the|"
                    r"download the app|also read|click here|whatsapp|unlock these|advertisement")


def article_text(url, words=180):
    raw = fetch(url, timeout=12)
    if not raw:
        return ""
    page = re.sub(r"(?is)<(script|style|nav|header|footer|aside|figure|form|noscript)\b[^>]*>.*?</\1>",
                  " ", raw.decode("utf-8", "ignore"))
    paras = [page_text(x) for x in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", page)]
    paras = [x for x in paras if len(x.split()) >= 12 and not BOILER.search(x)]
    return clean_text(" ".join(" ".join(paras).split()[:words]), 2000)


def deck_items(buckets, order):
    # The stories that actually make a deck (caps applied); curated cards excluded.
    return [(b, it) for b, cap in order
            for it in buckets.get(b, [])[:cap] if it.get("url")]


def write_pool(now, news, ai, summ):
    try:
        prev = {x["url"]: x.get("text", "") for x in json.load(open(POOL, encoding="utf-8")).get("items", [])}
    except Exception:  # noqa: BLE001
        prev = {}
    items, fetched = [], 0
    for deck, pairs in (("news", news), ("ai", ai)):
        for section, it in pairs:
            text = prev.get(it["url"])
            if text is None:
                time.sleep(0.4)
                text, fetched = article_text(it["url"]), fetched + 1
            # Some pages (Economic Times) yield only teasers for other stories: text that never
            # mentions this headline's own words is not this story.
            if len(title_words(it["headline"]) & title_words(text)) < 2:
                text = ""
            # Sites that block the article often put a longer extract in the feed itself.
            if not text and len(it.get("feed", "").split()) >= 30:
                text = it["feed"]
            items.append({"url": it["url"], "deck": deck, "section": section, "headline": it["headline"],
                          "source": it.get("source", ""), "img": it.get("img", ""),
                          "blurb": it.get("body", ""), "text": text})
    with open(POOL, "w", encoding="utf-8") as f:
        json.dump({"date": now.strftime("%Y-%m-%d"), "builtAt": now.strftime("%Y-%m-%d %H:%M IST"),
                   "items": items}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    todo = [{k: x[k] for k in ("url", "deck", "section", "headline", "source", "blurb", "text")}
            for x in items if not summ.get("items", {}).get(x["url"]) or x["url"] not in summ.get("scores", {})]
    with open(TODO, "w", encoding="utf-8") as f:
        json.dump({"date": now.strftime("%Y-%m-%d"), "items": todo}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    log("To summarise:", len(todo))
    log("Pool:", len(items), "stories,", fetched, "articles fetched,",
        sum(1 for x in items if x["text"]), "with text.")


STOP = set("the and for with from that this into over after says will have been their amid what about more than "
           "your new how why who are was were its his her not but can may out all india indian".split())


def title_words(s):
    return {w for w in re.findall(r"[a-z0-9]{3,}", s.lower()) if w not in STOP}


# Words too common in headlines to show that two stories are the same one.
GENERIC = set("the and for with from that this into over after says will have been their amid what about more than "
              "your new how why who are was were its his her not but can may out all india indian "
              "court high supreme crore lakh government govt centre raises raised minister chief said year years day days today "
              "first round funding led million billion percent case police man woman held bags gets plans plan launch launches "
              "launched market markets company companies deal set sale sales news brand brands top best world state states two "
              "three four five six delhi mumbai ahead against under between during before since live updates people series win "
              "wins won beat match final cup test icc bcci odi t20i cricket election elections poll polls bjp congress modi "
              "trump president prime ceo bank stock stocks share shares ipo dies dead death died aged killed singer iconic "
              "report reports could would should has had now one time make made just being them they year's 2025 2026 2027".split())


def story_words(s):
    # Specific words of a text: accents folded (Mainrōse = Mainrose), possessives and generic words dropped.
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = re.sub(r"['\u2019]s\b", "", "".join(c for c in s if not unicodedata.combining(c)))
    return [w for w in re.findall(r"[a-z0-9]{3,}|\s|[^a-z0-9\s]", s) if w not in GENERIC]


def same_story(a, b):
    # Two outlets on one event. Strict on purpose: hiding a different story is worse than showing a repeat.
    if a.get("source") == b.get("source"):
        return False
    ta, tb = story_words(a["headline"]), story_words(b["headline"])
    wa, wb = ({w for w in t if w.isalnum()} for t in (ta, tb))
    both = wa & wb
    if len(both) < 2:
        return False
    def pairs(t):
        return {(t[i], t[i + 2]) for i in range(len(t) - 2) if t[i + 1] == " " and t[i] in both and t[i + 2] in both}
    n = len(both) - len(pairs(ta) & pairs(tb))          # "Jensen Huang" or "Saudi Arabia" is one clue, not two
    share = len(both) / min(len(wa), len(wb))
    if n >= 3 and share >= .34:
        return True
    ba, bb = ({w for w in story_words(x["headline"] + " " + (x.get("body") or "")) if w.isalnum()} for x in (a, b))
    return n >= 2 and share >= .4 and len((ba & bb) - both) >= 3


STORY_RE = re.compile(r"^\*\*(.+?)\*\*\s*(.*?)\s*\[([^\]]+)\]\(([^)]+)\)", re.M)


def stories_in(md):
    # The stories in an edition's markdown, as {headline, body, source, url}.
    return [dict(zip(("headline", "body", "source", "url"), m)) for m in STORY_RE.findall(md or "")]


def read_summaries():
    try:
        d = json.load(open(SUMMARIES, encoding="utf-8"))
        made = datetime.strptime(str(d.get("generatedAt", ""))[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return d, made
    except Exception:  # noqa: BLE001
        return {}, None


def brief_markdown(picks, now, start=None):
    # Most important first, so a section heading may come up more than once.
    lines = [start.rstrip(), ""] if start else [
        "# %s, %d %s %d" % (WEEKDAYS[now.weekday()], now.day, MONTHS[now.month], now.year), "",
        "**%d picks**, fresh as of %02d:%02d IST." % (len(picks), now.hour, now.minute), ""]
    last = None
    for x in picks:
        if x["section"] != last:
            lines += ["## " + x["section"], ""]
            last = x["section"]
        lines += ["**%s** %s [%s](%s)%s" % (x["headline"], x["body"], x["source"], x["url"],
                                            " ![](%s)" % x["img"] if x.get("img") else ""), ""]
    return "\n".join(lines).strip() + "\n"


def build_brief(now, prev, yesterday=None):
    # The top stories that open the News tab: everything the summary run scored 4 or 5 out of 5, best first,
    # each event once. There is no fixed number; BRIEF_MIN and BRIEF_MAX only catch odd days. Once today's
    # list exists, finishing it means you are finished, so later runs add only stories scored 5.
    # Returns markdown, or None before the morning run.
    d, made = read_summaries()
    if not made or made.astimezone(IST).date() != now.date():
        return prev
    try:
        pool = [x for x in json.load(open(POOL, encoding="utf-8"))["items"] if x["deck"] == "news"]
    except Exception:  # noqa: BLE001
        return prev
    summ, scores = d.get("items") or {}, d.get("scores") or {}
    ready = [dict(x, body=clean_text(summ[x["url"]], 700), score=scores.get(x["url"], 0))
             for x in pool if len(summ.get(x["url"], "").split()) >= 18]

    def outlets(x):
        return len({y["source"] for y in pool if same_story(x, dict(y, body=y.get("blurb")))})

    if prev:
        have = stories_in(prev)
        late = [x for x in ready if x["score"] >= 5 and all(x["url"] != h["url"] and not same_story(x, h) for h in have)]
        late = pick_once(late, 3)
        if late:
            log("Added to the top stories:", [x["headline"][:60] for x in late])
        return brief_markdown(late, now, prev) if late else prev

    old = {x["url"] for x in stories_in(yesterday)}
    ready = [x for x in ready if x["url"] not in old]
    ready.sort(key=lambda x: (x["score"], outlets(x)), reverse=True)     # stable: feed order breaks ties
    if any(x["score"] for x in ready):
        picks = pick_once([x for x in ready if x["score"] >= 4], BRIEF_MAX)
        if len(picks) < BRIEF_MIN:
            picks = pick_once(ready, BRIEF_MIN)
    else:                                                    # a run without scores: a few from each section
        picks = []
        for section, quota in BRIEF_QUOTA:
            picks = pick_once([x for x in ready if x["section"] == section], len(picks) + quota, picks)
    if len(picks) < BRIEF_MIN:
        return None
    log("Top stories:", len(picks))
    return brief_markdown(picks, now)


def pick_once(items, limit, start=()):
    out = list(start)
    for x in items:
        if len(out) < limit and not any(same_story(x, y) for y in out):
            out.append(x)
    return out


def tidy_deck(buckets, order, summ, scores, brief=None):
    # One card per event across the whole deck (the version with a summary wins), and inside each section
    # the summarised stories first, most important on top.
    lead, taken = stories_in(brief), []
    in_brief = {x["url"] for x in lead}
    every = [(b, it) for b, _ in order for it in buckets.get(b, [])]
    every.sort(key=lambda p: (p[1]["url"] in in_brief, bool(summ.get(p[1]["url"])), scores.get(p[1]["url"], 0),
                              bool(p[1].get("img"))), reverse=True)
    drop = set()
    for _, it in every:
        if it["url"] not in in_brief and any(same_story(it, y) for y in lead + taken):
            drop.add(id(it))
        else:
            taken.append(it)
    for b, _ in order:
        keep = [it for it in buckets.get(b, []) if id(it) not in drop]
        keep.sort(key=lambda it: (bool(summ.get(it["url"])), scores.get(it["url"], 0)), reverse=True)
        buckets[b] = keep
    return len(drop)


def load_summaries(now):
    d, made = read_summaries()
    if not made:
        return {}
    if now - made > timedelta(hours=36):
        log("  summaries.json is older than 36h - using the feed blurbs.")
        return {}
    return {u: clean_text(t, 700) for u, t in (d.get("items") or {}).items() if t}


def apply_summaries(summ, *bucket_sets):
    n = 0
    for buckets in bucket_sets:
        for items in buckets.values():
            for it in items:
                if summ.get(it.get("url")):
                    it["body"], n = summ[it["url"]], n + 1
    return n


def main():
    now = datetime.now(IST)
    date = now.strftime("%Y-%m-%d")
    log("Building edition for", date)

    rss = collect()
    llm = load_llm(NEWS_LLM, LLM_ORDER, date)
    if llm:
        buckets, overview = llm
        buckets["Latest headlines"] = latest_headlines(rss)
        order = LLM_ORDER
        log("Using today's cloud-routine news (%d sections)." % len(buckets))
    else:
        buckets, overview, order = rss, None, BUCKET_ORDER
    ai = load_llm(AI_LLM, AI_ORDER, date)
    ai_buckets, ai_order = (ai[0], AI_ORDER) if ai else (build_ai_rss(), AI_RSS_ORDER)
    try:
        editions = json.load(open(DATA, encoding="utf-8"))
        if not isinstance(editions, list):
            editions = []
    except Exception:  # noqa: BLE001
        editions = []
    # Choose the brief before the pool is rewritten: the summaries belong to the pool as it stands.
    brief = build_brief(now, next((e.get("brief") for e in editions if e.get("date") == date), None),
                        next((e.get("brief") for e in editions if e.get("date") != date), None))
    # Every build saves article text for the next summary run, whenever that is: GitHub delays scheduled runs.
    done, summ = read_summaries()[0], load_summaries(now)
    write_pool(now, deck_items(buckets, order), deck_items(ai_buckets, ai_order), done)
    log("Summaries used:", apply_summaries(summ, buckets, ai_buckets))
    scores = done.get("scores") or {}
    log("Repeats dropped:", tidy_deck(buckets, order, summ, scores, brief), "news,",
        tidy_deck(ai_buckets, ai_order, summ, scores), "AI")
    markdown, total = build_markdown(buckets, now, order, overview)

    story_count = sum(min(len(buckets.get(b, [])), cap)
                      for b, cap in order)
    log("News stories:", story_count, "| total:", total)
    if story_count < MIN_ITEMS:
        log("Too few stories (%d < %d) - keeping yesterday's edition." % (story_count, MIN_ITEMS))
        return 0

    editions = [e for e in editions if e.get("date") != date]
    edition = {"date": date, "displayDate":
               "%s, %d %s %d" % (WEEKDAYS[now.weekday()], now.day, MONTHS[now.month], now.year),
               "markdown": markdown}
    if brief:
        edition["brief"] = brief
    if ai:
        edition["ai"], ai_total = build_markdown(ai_buckets, now, AI_ORDER, ai[1], AI_MIX)
    else:
        edition["ai"], ai_total = build_markdown(ai_buckets, now, AI_RSS_ORDER, None, AI_RSS_MIX)
    if ai_total < MIN_ITEMS:
        del edition["ai"]   # too thin to show; the app hides the AI switch
    log("AI deck:", ai_total, "stories.")
    ipos = build_ipos(now)
    if any(ipos.values()):
        n_open, n_up = len(ipos["Open now"]), len(ipos["Upcoming"])
        mix = ("**%d open, %d upcoming.** GMP is the unofficial grey-market premium, a sentiment "
               "gauge, not a guarantee." % (n_open, n_up))
        md, _ = build_markdown(ipos, now, IPO_ORDER, None, mix)
        edition["ipos"] = md.replace(" picks**", " IPOs**", 1)
    editions.insert(0, edition)
    editions = editions[:MAX_EDITIONS]
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(editions, f, ensure_ascii=False, indent=1)
        f.write("\n")
    # The app reads this small file first, so it opens fast; digests.json holds the older days.
    with open(os.path.join(os.path.dirname(DATA), "latest.json"), "w", encoding="utf-8") as f:
        json.dump(editions[:1], f, ensure_ascii=False)
    log("Wrote", DATA, "-", len(editions), "editions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

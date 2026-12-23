# Feed sources for the digest - free RSS, no LLM, no tokens. Lanes mirror a broad daily
# briefing (world, India, business, tech, sport) for consulting / PM / ops interview prep.
# Each feed: (bucket, source_name, url, max_items)
# Fetched server-side by the Action (Indian feeds block browser/CORS access); failures
# are skipped, items are de-duplicated and sources interleaved within a bucket.

FEEDS = [
    # --- World ---
    ("World", "BBC World",  "https://feeds.bbci.co.uk/news/world/rss.xml", 4),
    ("World", "Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", 4),
    ("World", "Guardian",   "https://www.theguardian.com/world/rss", 3),

    # --- India ---
    ("India", "The Hindu",       "https://www.thehindu.com/news/national/feeder/default.rss", 3),
    ("India", "Indian Express",  "https://indianexpress.com/section/india/feed/", 3),
    ("India", "NDTV",            "https://feeds.feedburner.com/ndtvnews-india-news", 3),
    ("India", "Hindustan Times", "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml", 3),

    # --- Business & markets ---
    ("Business & markets", "Economic Times",   "https://economictimes.indiatimes.com/industry/rssfeeds/13352306.cms", 2),
    ("Business & markets", "Business Standard","https://www.business-standard.com/rss/companies-101.rss", 2),
    ("Business & markets", "Mint",             "https://www.livemint.com/rss/companies", 2),
    ("Business & markets", "Economic Times",   "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms", 2),
    ("Business & markets", "Mint",             "https://www.livemint.com/rss/markets", 2),
    ("Business & markets", "BBC Business",     "https://feeds.bbci.co.uk/news/business/rss.xml", 2),

    # --- Marketing & sales (filtered by build_digest.marketing_pick: no appointments or agency wins) ---
    ("Marketing & sales", "ET BrandEquity", "https://brandequity.economictimes.indiatimes.com/rss/marketing", 3),
    ("Marketing & sales", "ET Retail",      "https://retail.economictimes.indiatimes.com/rss/recentstories", 3),
    ("Marketing & sales", "afaqs",          "https://www.afaqs.com/rss", 3),
    ("Marketing & sales", "ET BrandEquity", "https://brandequity.economictimes.indiatimes.com/rss/advertising", 2),
    ("Marketing & sales", "Marketing Dive", "https://www.marketingdive.com/feeds/news/", 2),
    ("Marketing & sales", "Retail Dive",    "https://www.retaildive.com/feeds/news/", 2),

    # --- Startups & tech ---
    ("Startups & tech", "Inc42",   "https://inc42.com/feed/", 3),
    ("Startups & tech", "Entrackr","https://entrackr.com/rss", 3),
    ("Startups & tech", "ET Tech", "https://economictimes.indiatimes.com/tech/rssfeeds/13357270.cms", 3),

    # --- Sports ---
    ("Sports", "ESPNcricinfo", "https://www.espncricinfo.com/rss/content/story/feeds/0.xml", 3),
    ("Sports", "BBC Sport",    "https://feeds.bbci.co.uk/sport/rss.xml", 3),
    ("Sports", "The Hindu",    "https://www.thehindu.com/sport/feeder/default.rss", 2),
]

# Section render order and per-bucket caps.
BUCKET_ORDER = [
    ("World", 10),
    ("India", 10),
    ("Business & markets", 10),
    ("Marketing & sales", 8),
    ("Startups & tech", 6),
    ("Sports", 6),
]

# Top stories that open the News tab (build_digest.build_brief): every story the summary run scored 4 or 5
# out of 5, so the number changes with the news. These two are only guard rails for odd days.
BRIEF_MIN, BRIEF_MAX = 5, 15
# Used only when a summary run gave no scores.
BRIEF_QUOTA = [("World", 2), ("India", 2), ("Business & markets", 3),
               ("Marketing & sales", 1), ("Startups & tech", 1), ("Sports", 1)]

# The parallel AI deck, also free RSS. "AI" items are routed into sections by keyword
# (build_digest.ai_section); "India AI" feeds are general tech feeds kept only when the
# story is about AI.
AI_FEEDS = [
    ("AI", "TechCrunch",            "https://techcrunch.com/category/artificial-intelligence/feed/", 8),
    ("AI", "The Verge",             "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", 6),
    ("AI", "Ars Technica",          "https://arstechnica.com/ai/feed/", 6),
    ("AI", "MIT Technology Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed", 5),
    ("AI", "VentureBeat",           "https://venturebeat.com/category/ai/feed/", 4),
    ("India AI", "ET Tech", "https://economictimes.indiatimes.com/tech/rssfeeds/13357270.cms", 15),
    ("India AI", "Inc42",   "https://inc42.com/feed/", 15),
]

AI_RSS_ORDER = [
    ("Labs & models", 8),
    ("Chips & compute", 5),
    ("China AI", 4),
    ("Policy & governments", 5),
    ("Money & deals", 4),
    ("India AI", 4),
]

# IPOs: Chittorgarh's mainboard list (which issues are open / upcoming) and each IPO's page
# (dates, price band, lot, sale type, size, business), plus ipomarket's grey-market premium table.
IPO_LIST_URL = "https://www.chittorgarh.com/report/ipo-in-india-list-main-board-sme/82/mainboard/"
IPO_GMP_URL = "https://www.ipomarket.in/gmp"
# The IPOs deck (its own tab in the app, stored as `ipos` on the day's edition).
IPO_ORDER = [("Open now", 10), ("Upcoming", 10)]


# If the run assembles fewer than this many news stories, keep the previous edition.
MIN_ITEMS = 7

# Cloud-routine layout (routines PAUSED 6 Oct 2026 - too many tokens; kept so they can be
# switched back on). Used only when today's data/news_llm.json exists; otherwise BUCKET_ORDER.
LLM_ORDER = [
    ("Top stories", 5),
    ("World", 12),
    ("India", 12),
    ("Business & markets", 12),
    ("Tech & AI", 8),
    ("Science & health", 4),
    ("Sports", 7),
    ("Latest headlines", 8),    # RSS, refreshed through the day
]

# AI-deck layout for a cloud-routine data/ai_llm.json (paused); otherwise AI_RSS_ORDER.
AI_ORDER = [
    ("AI top stories", 4),
    ("Chips & compute", 5),
    ("Labs & models", 5),
    ("China AI", 4),
    ("What the CEOs said", 4),
    ("Washington & policy", 4),
    ("World governments", 3),   # EU, UK, China, India, Japan, Korea, Gulf, G7/UN
    ("Money & deals", 3),
    ("India AI", 2),
]

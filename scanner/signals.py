"""Turn raw HTML into plain yes/no 'signals', grouped by the 4 money leaks.

Found     -> can new customers find the business?
Chosen    -> once they land, is it easy and convincing to say yes?
Delivered -> are there tools that save the owner time (forms, online booking, payments)?
Back      -> is there anything that brings past customers back or makes them refer?

Every check is a cheap pattern match. It's a first-pass screen, not a verdict;
the AI step and the owner's own answers refine it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .fetch import SiteFetch

LEAKS = ("found", "chosen", "delivered", "back")
LEAK_TITLES = {
    "found": "Found: are enough people finding you?",
    "chosen": "Chosen: do visitors say yes?",
    "delivered": "Delivered: can you do the work without drowning?",
    "back": "Back: do customers return and refer?",
}

BOOKING_TOOLS = (
    "calendly.com", "cal.com", "acuityscheduling", "squareup.com/appointments", "square.site",
    "setmore", "simplybook", "janeapp", "zocdoc", "vagaro", "mindbodyonline", "fresha",
    "booksy", "housecallpro", "jobber", "servicetitan", "schedulicity", "appointy",
    "youcanbook.me", "opentable", "resy.com", "tockhq", "booking.com", "nexhealth",
    "localmed", "zenoti", "glossgenius", "practicebetter", "intakeq",
)
CHAT_TOOLS = ("intercom", "tawk.to", "drift.com", "crisp.chat", "livechatinc", "tidio",
              "zendesk", "hubspot.com/conversations", "podium", "birdeye", "olark", "manychat")
PAYMENT_TOOLS = ("js.stripe.com", "checkout.stripe", "paypal.com/sdk", "paypalobjects",
                 "squareup.com", "square.link", "shopify", "woocommerce", "razorpay")
EMAIL_TOOLS = ("mailchimp", "list-manage.com", "klaviyo", "convertkit", "kit.com", "mailerlite",
               "constantcontact", "activecampaign", "sendinblue", "brevo", "beehiiv", "flodesk")
REVIEW_WIDGETS = ("trustpilot", "elfsight", "birdeye", "podium", "yotpo", "reviews.io",
                  "trustindex", "google.com/maps/reviews", "g.page", "search.google.com/local/writereview")
ANALYTICS = ("googletagmanager.com", "google-analytics.com", "gtag(", "fbq(", "connect.facebook.net",
             "plausible.io", "clarity.ms", "hotjar")
SOCIAL = ("facebook.com", "instagram.com", "linkedin.com", "tiktok.com", "youtube.com", "x.com/", "twitter.com")

CTA_WORDS = re.compile(
    r"\b(book( now| online| an? appointment| a call| today)?|schedule|get (a |your )?(free )?(quote|estimate)|"
    r"request (a |an )?(quote|appointment|consultation)|call (us )?now|contact us|free consultation|"
    r"reserve( a table)?|reservations?|order (now|online)|view (our )?menu|get directions|get started|buy now|shop now)\b", re.I)
TESTIMONIAL_WORDS = re.compile(r"\b(testimonial|reviews?|what (our )?(clients|customers|patients) say|"
                               r"5[- ]star|★★★★★|rated \d(\.\d)? ?(/|out of))\b", re.I)
PRICE_WORDS = re.compile(r"(\$|£|€|A\$|C\$)\s?\d|\b(pricing|prices|rates|packages|starting at|from \$)\b", re.I)
GUARANTEE_WORDS = re.compile(r"\b(guarantee|warranty|licensed|insured|certified|accredited|award)\b", re.I)
FAQ_WORDS = re.compile(r"\b(faq|frequently asked|common questions)\b", re.I)
PORTAL_WORDS = re.compile(r"\b(client portal|patient portal|customer portal|log ?in|sign ?in|my account)\b", re.I)
LOYALTY_WORDS = re.compile(r"\b(refer a friend|referral|loyalty|rewards?|membership|maintenance plan|"
                           r"subscribe and save|vip|gift cards?)\b", re.I)
NEWSLETTER_WORDS = re.compile(r"\b(newsletter|subscribe|join our (email|mailing) list|sign up for (updates|offers))\b", re.I)
BLOG_WORDS = re.compile(r"\b(blog|articles|news|resources|tips)\b", re.I)
HOURS_WORDS = re.compile(r"\b(mon(day)?|tue(s|sday)?|hours|open (now|today)|24/7)\b", re.I)


@dataclass
class Signal:
    leak: str
    key: str
    label: str
    present: bool
    weight: int           # how much this matters for the leak score
    good_when_present: bool = True
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.present == self.good_when_present


@dataclass
class SiteSignals:
    url: str
    business_name: str
    title: str
    meta_description: str
    h1: str
    page_text: str               # trimmed visible text for the AI step
    pages_scanned: list[str]
    load_seconds: float
    signals: list[Signal] = field(default_factory=list)
    platform: str = ""           # e.g. "Hugging Face" when the page is a hosted profile/app page

    def for_leak(self, leak: str) -> list[Signal]:
        return [s for s in self.signals if s.leak == leak]

    def score(self, leak: str) -> int:
        """0-100: share of weighted checks that look healthy."""
        items = self.for_leak(leak)
        total = sum(s.weight for s in items)
        if not total:
            return 50
        return round(100 * sum(s.weight for s in items if s.ok) / total)


def _visible_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)


def _guess_name(soup: BeautifulSoup, title: str, url: str) -> str:
    og = soup.find("meta", attrs={"property": "og:site_name"})
    if og and og.get("content"):
        return og["content"].strip()[:80]
    if title:
        for sep in (" | ", " - ", " – ", " — ", ": "):
            if sep in title:
                parts = [p.strip() for p in title.split(sep) if p.strip()]
                if parts:
                    return min(parts, key=len)[:80] if len(parts) > 1 else parts[0][:80]
        return title.strip()[:80]
    host = urlparse(url).hostname or url
    return host.removeprefix("www.")


def _meta_detail(meta: str) -> str:
    n = len(meta)
    if not n:
        return "missing"
    if n < 50:
        return f"{n} characters: too short to be useful"
    if n > 170:
        return f"{n} characters: present, but Google shows only ~155, so the end gets cut off"
    return f"{n} characters"


# Pages hosted on a platform: the owner can't edit the HTML head, schema, analytics or speed.
PLATFORM_HOSTS = {
    "huggingface.co": "Hugging Face", "hf.space": "Hugging Face", "github.com": "GitHub",
    "linkedin.com": "LinkedIn", "facebook.com": "Facebook", "instagram.com": "Instagram",
    "fiverr.com": "Fiverr", "upwork.com": "Upwork", "etsy.com": "Etsy", "yelp.com": "Yelp",
    "linktr.ee": "Linktree", "medium.com": "Medium", "behance.net": "Behance", "x.com": "X",
    "twitter.com": "X", "youtube.com": "YouTube", "tiktok.com": "TikTok", "amazon.com": "Amazon",
}
PLATFORM_CONTROLLED = {"https", "title", "meta", "mobile", "schema", "speed", "analytics", "maps"}


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for domain, name in PLATFORM_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return ""


def analyze(site: SiteFetch) -> SiteSignals:
    home_soup = BeautifulSoup(site.homepage.html, "html.parser")
    title = (home_soup.title.get_text(strip=True) if home_soup.title else "")[:200]
    md = home_soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta_full = (md.get("content", "") if md else "").strip()
    meta_description = meta_full[:300]
    h1_tag = home_soup.find("h1")
    h1 = h1_tag.get_text(" ", strip=True)[:200] if h1_tag else ""
    viewport = home_soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)}) is not None

    raw_all = "\n".join(p.html for p in site.all_pages).lower()
    soups = [home_soup] + [BeautifulSoup(p.html, "html.parser") for p in site.extra_pages]
    hrefs = " ".join(a.get("href", "") for s in soups for a in s.find_all("a", href=True)).lower()
    has_form = any(s.find("form") for s in soups)
    has_input_email = any(s.find("input", attrs={"type": "email"}) for s in soups)
    texts = [_visible_text(BeautifulSoup(p.html, "html.parser")) for p in site.all_pages]
    home_text = texts[0]
    all_text = " ".join(texts)

    platform = detect_platform(site.final_url)
    # On a platform page the raw HTML is full of the platform's own scripts (e.g. HF loads Stripe
    # for its billing), so only count tools the owner linked to themselves.
    tool_hay = hrefs if platform else raw_all

    def any_in(needles, hay=tool_hay):
        return [n for n in needles if n in hay]

    booking = any_in(BOOKING_TOOLS)
    chat = any_in(CHAT_TOOLS)
    pay = any_in(PAYMENT_TOOLS)
    mail = any_in(EMAIL_TOOLS)
    reviews_w = any_in(REVIEW_WIDGETS)
    social = any_in(SOCIAL, hrefs)
    analytics = any_in(ANALYTICS)
    schema_local = bool(re.search(r'"@type"\s*:\s*"(localbusiness|medicalbusiness|dentist|physician|'
                                  r'homeandconstructionbusiness|professionalservice|restaurant|'
                                  r'healthandbeautybusiness|legalservice|realestateagent|plumber|electrician|'
                                  r'store|organization)"', raw_all))
    maps = "google.com/maps" in raw_all or "maps.google" in raw_all or "goo.gl/maps" in raw_all
    tel = "tel:" in hrefs
    cta_home = CTA_WORDS.findall(home_text[:4000])  # near the top of the page = above-the-fold-ish

    sigs: list[Signal] = [
        # FOUND
        Signal("found", "https", "Site uses secure https", site.final_url.startswith("https://"), 2,
               detail=site.final_url),
        Signal("found", "title", "Homepage has a clear page title", len(title) >= 10, 2,
               detail=(title or "missing") + (" (long: Google cuts titles at ~60 characters)" if len(title) > 70 else "")),
        Signal("found", "meta", "Search snippet (meta description) is written", len(meta_full) >= 50, 2,
               detail=_meta_detail(meta_full)),
        Signal("found", "h1", "Main headline (H1) says what you do", bool(h1), 1, detail=h1 or "missing"),
        Signal("found", "mobile", "Mobile-friendly setup (viewport tag)", viewport, 2),
        Signal("found", "schema", "Google business markup (schema.org)", schema_local, 2),
        Signal("found", "maps", "Map / location shown", maps, 1),
        Signal("found", "social", "Links to social profiles", bool(social), 1, detail=", ".join(social)),
        Signal("found", "speed", "Homepage loads fast (under 3s)", site.homepage.seconds < 3.0, 2,
               detail=f"{site.homepage.seconds:.1f}s"),
        Signal("found", "analytics", "Visitor tracking installed (knows where leads come from)", bool(analytics), 1,
               detail=", ".join(analytics)),
        # CHOSEN
        Signal("chosen", "cta", "Clear call-to-action near the top (Book / Call / Quote)", bool(cta_home), 3,
               detail=", ".join(sorted({c[0] if isinstance(c, tuple) else c for c in cta_home})[:5])),
        Signal("chosen", "tel", "Tap-to-call phone link", tel, 2),
        Signal("chosen", "booking", "Online booking or scheduling", bool(booking), 3, detail=", ".join(booking)),
        Signal("chosen", "form", "Contact / quote form", has_form, 2),
        Signal("chosen", "reviews", "Reviews or testimonials visible",
               bool(TESTIMONIAL_WORDS.search(all_text)) or bool(reviews_w), 3, detail=", ".join(reviews_w)),
        Signal("chosen", "price", "Prices or packages shown", bool(PRICE_WORDS.search(all_text)), 1),
        Signal("chosen", "trust", "Trust markers (licensed, insured, guarantee, awards)",
               bool(GUARANTEE_WORDS.search(all_text)), 1),
        Signal("chosen", "chat", "Live chat / instant reply widget", bool(chat), 1, detail=", ".join(chat)),
        # DELIVERED
        Signal("delivered", "self_booking", "Customers can self-book (no phone tag)", bool(booking), 3),
        Signal("delivered", "payments", "Online payments / deposits", bool(pay), 2, detail=", ".join(pay)),
        Signal("delivered", "faq", "FAQ page answers repeat questions", bool(FAQ_WORDS.search(all_text)), 2),
        Signal("delivered", "intake", "Online forms that collect details up front", has_form, 2),
        Signal("delivered", "portal", "Client portal / account login", bool(PORTAL_WORDS.search(all_text)), 1),
        Signal("delivered", "hours", "Opening hours listed", bool(HOURS_WORDS.search(all_text)), 1),
        # BACK
        Signal("back", "email_list", "Email list / newsletter capture",
               bool(mail) or (has_input_email and bool(NEWSLETTER_WORDS.search(all_text))), 3,
               detail=", ".join(mail)),
        Signal("back", "loyalty", "Referral, loyalty, membership or gift cards", bool(LOYALTY_WORDS.search(all_text)), 3),
        Signal("back", "review_ask", "Asks happy customers for reviews", bool(reviews_w) or "writereview" in raw_all, 2),
        Signal("back", "social_follow", "Social profiles to follow", bool(social), 1),
        Signal("back", "content", "Blog / tips that bring people back", bool(BLOG_WORDS.search(home_text)), 1),
    ]

    if platform:
        sigs = [x for x in sigs if x.key not in PLATFORM_CONTROLLED]

    return SiteSignals(
        platform=platform,
        url=site.final_url,
        business_name=_guess_name(home_soup, title, site.final_url),
        title=title,
        meta_description=meta_description,
        h1=h1,
        page_text=all_text[:9000],
        pages_scanned=[p.url for p in site.all_pages],
        load_seconds=site.homepage.seconds,
        signals=sigs,
    )

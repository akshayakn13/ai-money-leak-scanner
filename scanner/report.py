"""Build the mini audit report: Groq -> Gemini -> rule-based fallback.

The fallback means the app never shows a blank screen or a raw API error:
no key, quota hit, or bad model output -> we still hand back a useful report.
"""

from __future__ import annotations

import html
import json
import logging
import os
import time
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from .leaks import LeakVerdict, biggest_leak
from .signals import LEAK_TITLES, SiteSignals

log = logging.getLogger(__name__)
DEFAULT_MODEL = "gemini-3.5-flash-lite"

LeakName = Literal["found", "chosen", "delivered", "back"]


class QuickWin(BaseModel):
    title: str = Field(description="Short action, e.g. 'Add a Book Now button above the fold'")
    why: str = Field(description="One sentence: how this makes or saves money for THIS business")
    how: str = Field(description="1-2 concrete steps an owner could do this week")
    effort: Literal["low", "medium", "high"]
    uses_ai: bool = Field(description="True only if AI is genuinely the right tool for this fix")


class MoneyMath(BaseModel):
    """The AI gives the inputs; the code does the multiplication (LLMs get arithmetic wrong)."""
    extra_sales_per_month: float | None = Field(
        default=None, description="Conservative number of extra sales/bookings per month from the quick wins")
    value_per_sale: float | None = Field(default=None, description="Average value of one sale, as a plain number")
    currency: str = Field(default="$", description="Currency symbol used on the website, e.g. $, £, €, A$")
    assumptions: list[str] = Field(description="Each assumption stated plainly so the owner can correct it; "
                                               "they must lead to extra_sales_per_month")
    note: str = Field(default="", description="Leave empty")

    def estimate(self) -> str:
        n, v = self.extra_sales_per_month, self.value_per_sale
        if n and v and n > 0 and v > 0:
            return (f"~{n:g} extra sales/month × {self.currency}{v:,.0f} each ≈ "
                    f"**{self.currency}{n * v:,.0f}/month** (≈ {self.currency}{n * v * 12:,.0f}/year)")
        return self.note or "Share your monthly inquiries and average sale value for a real estimate."


class OutreachEmail(BaseModel):
    subject: str
    body: str = Field(description="Under 120 words, friendly, specific to this site, no hype, no fake claims")


class LeakReport(BaseModel):
    business_name: str
    headline: str = Field(description="One plain sentence: the single most important finding")
    biggest_leak: LeakName
    why_this_leak: str = Field(description="2-3 sentences explaining the biggest leak with evidence from the site")
    whats_working: list[str] = Field(description="2-3 genuine strengths seen on the site")
    quick_wins: list[QuickWin] = Field(description="Exactly 3, all aimed at the biggest leak first")
    leave_alone_for_now: list[str] = Field(description="1-3 things NOT to spend time/money on yet, and why")
    not_an_ai_problem: str = Field(description="Where a simple non-AI fix beats AI (e.g. 'you need a form, not AI')")
    money_math: MoneyMath
    questions_to_confirm: list[str] = Field(description="2-3 questions to ask the owner on a call")
    outreach_email: OutreachEmail
    video_script: list[str] = Field(description="4-6 short lines for a 2-minute screen-recorded walkthrough")


SYSTEM_PROMPT = """You are a calm, honest small-business AI consultant running a "Money Leak Check".

The 4 leaks, checked in this order:
1. Found: are enough people finding the business?
2. Chosen: do people who find them say yes (book/buy)?
3. Delivered: can the owner do the work without drowning?
4. Back: do past customers return or refer?
Rule: the biggest leak is the FIRST one that's broken. Fixing a later leak first wastes money.
(e.g. saving admin time doesn't help if the calendar is half empty.)

Rules for your answer:
- Be specific to THIS website. Quote what you saw. No generic marketing fluff.
- Two sanity checks for every recommendation: is this actually an AI problem? How does it make or save money, in one sentence?
- Prefer simple, cheap fixes. Say plainly when AI is NOT needed.
- Never invent facts (review counts, revenue, staff size). If unknown, say it's an assumption.
- Money math: give only the inputs (extra sales per month, value per sale, currency); the app multiplies.
  Be conservative. Assumptions must actually add up to your extra_sales_per_month figure.
- Plain English, no jargon, short sentences. Write for a busy owner, not a developer.
- The outreach email is from an independent AI consultant who ran an automated scan of their website. It should be helpful, humble, under 120 words. Be honest: say plainly you scanned their site. Never invent a backstory (no "I was ordering from you", "I was grabbing your address", "a friend recommended you") and never claim a prior relationship.
- Use the same currency the website uses; if unclear, use USD.
- Never invent prices or revenue. If the site shows no price and the owner gave none, or the project is free
  (a demo, portfolio piece, open-source tool), set extra_sales_per_month and value_per_sale to null.
- If the page is hosted on a platform (Hugging Face, GitHub, LinkedIn, Etsy, etc.), the owner CANNOT edit its
  HTML head, meta tags, schema, analytics or speed. Never recommend those. Recommend only what the owner
  controls there: profile/README text, tags, thumbnail, title, clear call-to-action, demo examples, links
  to and from other channels, and where they share it.
"""


def _signal_digest(sig: SiteSignals, verdicts: list[LeakVerdict]) -> str:
    lines = []
    for v in verdicts:
        lines.append(f"\n## {v.title}  (site score {v.site_score}/100, owner said: {v.owner_answer}, "
                     f"pre-verdict: {v.status})")
        for s in sig.for_leak(v.leak):
            mark = "YES" if s.present else "NO "
            lines.append(f"- [{mark}] {s.label}" + (f" ({s.detail})" if s.detail else ""))
    return "\n".join(lines)


def build_prompt(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str) -> str:
    big = biggest_leak(verdicts)
    platform_line = (f"HOSTED PLATFORM PAGE: this is a {sig.platform} page. The owner controls only the content "
                     f"and profile settings, not the HTML/SEO tags. Platform-controlled checks were removed.\n"
                     if sig.platform else "")
    return f"""{platform_line}Website: {sig.url}
Guessed business name: {sig.business_name}
Page title: {sig.title or '(none)'}
Meta description: {sig.meta_description or '(none)'}
Main headline (H1): {sig.h1 or '(none)'}
Pages scanned: {', '.join(sig.pages_scanned)}
{"" if sig.platform else f"Homepage load time: {sig.load_seconds:.1f}s"}

Automated checks:{_signal_digest(sig, verdicts)}

Pre-computed biggest leak (by the Found->Chosen->Delivered->Back rule): {big.leak}
You may override it ONLY if the page text clearly contradicts the checks; owner answers of "No" always win.
Owner answers of "Yes" mean that leak is fine: do NOT pick it as the biggest leak and do NOT put its fixes in quick_wins.
All 3 quick_wins must fix the biggest leak (if it truly has fewer than 3 sensible fixes, use the next broken leak in order).

Owner's notes (may be empty): {owner_context.strip() or '(none given)'}

Visible website text (trimmed):
\"\"\"{sig.page_text[:6000]}\"\"\"
"""


def generate_ai_report(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str = "") -> LeakReport:
    """Raises on any failure; caller decides to fall back."""
    from google import genai
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY not set")
    client = genai.Client(api_key=key)
    # GEMINI_MODEL may be a comma-separated list: if one model is overloaded (503), try the next.
    models = [m.strip() for m in os.environ.get("GEMINI_MODEL", DEFAULT_MODEL).split(",") if m.strip()]
    last_error: Exception | None = None
    for model in models:
        try:
            resp = client.models.generate_content(
                model=model,
                contents=build_prompt(sig, verdicts, owner_context),
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=LeakReport,
                    temperature=0.4,
                ),
            )
            report = (resp.parsed if isinstance(resp.parsed, LeakReport)
                      else LeakReport.model_validate(json.loads(resp.text)))
            report.quick_wins = report.quick_wins[:3]
            return report
        except Exception as e:  # noqa: BLE001
            log.warning("Gemini model %s failed (%s); trying next", model, type(e).__name__)
            last_error = e
    raise last_error or RuntimeError("No Gemini model configured")


GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"


def generate_groq_report(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str = "") -> LeakReport:
    """Groq speaks the OpenAI chat format. JSON mode + schema in the prompt,
    then pydantic validates, so a malformed answer raises and we fall back."""
    import httpx

    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY not set")
    schema = json.dumps(LeakReport.model_json_schema())
    system = (SYSTEM_PROMPT + "\nReply with ONE JSON object only (no markdown fences) that matches this "
              f"JSON Schema exactly, using these exact field names:\n{schema}")
    model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": build_prompt(sig, verdicts, owner_context)}],
        "response_format": {"type": "json_object"},
        "temperature": 0.4,
        "max_tokens": 6000,
    }
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"   # reasoning models: keep thinking short, leave room for the JSON
    resp = httpx.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
    if resp.status_code == 429:
        # Free tier is ~8k tokens/minute. If the wait is short, wait once; otherwise let Gemini take over.
        try:
            wait = float(resp.headers.get("retry-after", "99"))
        except ValueError:
            wait = 99
        if wait <= 8:
            time.sleep(wait + 0.5)
            resp = httpx.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    report = LeakReport.model_validate(json.loads(content))
    report.quick_wins = report.quick_wins[:3]
    return report


# Tried in this order; the first one with a key that succeeds wins.
PROVIDERS = (
    ("Groq", "GROQ_API_KEY", generate_groq_report),
    ("Gemini", "GEMINI_API_KEY", generate_ai_report),
)


# ---------------------------------------------------------------- fallback

FIXES = {
    "cta": ("Put one clear 'Book now' / 'Get a quote' button at the top", "Visitors decide in seconds; a clear next step turns more of them into inquiries.", "Add a bold button to the top of the homepage that links to booking or your contact form.", "low"),
    "booking": ("Add online booking", "People book at 10pm when you're closed. Online booking catches them instead of losing them to a competitor.", "Set up a free Cal.com, Calendly or Square Appointments page and link it from every page.", "low"),
    "self_booking": ("Let customers self-book", "Cuts phone tag and back-and-forth messages, which saves hours every week.", "Connect a booking tool to your calendar; send automatic confirmations and reminders.", "low"),
    "tel": ("Make your phone number tap-to-call", "Most local visitors are on mobile; one tap means more calls.", "Wrap the phone number in a tel: link in the header.", "low"),
    "form": ("Add a short contact / quote form", "Not everyone wants to call; a form captures the quiet buyers.", "Add a 4-field form (name, contact, what you need, when) that emails you instantly.", "low"),
    "intake": ("Collect job details up front with a form", "Saves a discovery phone call per customer.", "Ask the 3-4 questions you always ask on the phone in the booking form.", "low"),
    "reviews": ("Show real reviews on the homepage", "Strangers trust other customers more than they trust you; reviews lift conversions.", "Embed your best Google reviews (with permission) near the top of the homepage.", "low"),
    "meta": ("Write the Google search snippet", "This is your ad in Google results. A clear one gets more clicks.", "Write a 150-character meta description: what you do, where, and why choose you.", "low"),
    "title": ("Fix the homepage title", "The title is the blue link in Google; it should say service + city.", "e.g. 'Physiotherapy in Austin | Name'.", "low"),
    "schema": ("Add Google business markup", "Helps Google show your hours, rating and location in search.", "Add LocalBusiness schema (many website builders have a toggle or plugin).", "low"),
    "maps": ("Show your location with a map", "Local customers want to know you're near them.", "Embed your Google Business Profile map on the contact page.", "low"),
    "speed": ("Speed up the homepage", "Slow pages lose visitors before they see your offer.", "Compress big images and remove unused plugins; aim for under 3 seconds.", "medium"),
    "mobile": ("Make the site mobile-friendly", "Most visitors are on phones; a broken mobile view loses them.", "Use a responsive theme and add the viewport tag.", "medium"),
    "analytics": ("Install free visitor tracking", "You can't fix a leak you can't measure.", "Add Google Analytics or Microsoft Clarity (free) in 10 minutes.", "low"),
    "email_list": ("Start a simple email list", "Past customers are the cheapest sales you'll ever get.", "Add a 'get tips & offers' signup and send one helpful email a month.", "low"),
    "loyalty": ("Add a referral or loyalty offer", "Happy customers will refer you if you give them a reason.", "e.g. 'Refer a friend, you both get 15% off', mentioned on the site and receipts.", "low"),
    "review_ask": ("Ask every happy customer for a review", "More reviews bring more new customers and remind old ones of you.", "Send an automatic review-request text or email 1 day after each job.", "low"),
    "payments": ("Take deposits or payments online", "Cuts no-shows and chasing invoices.", "Use Stripe or Square payment links in booking confirmations.", "low"),
    "faq": ("Add an FAQ page", "Answers the same questions once instead of on every call.", "List the 8 questions you hear most, with short answers.", "low"),
    "price": ("Show starting prices", "Price ranges pre-qualify buyers and reduce time-wasting calls.", "Add 'from $X' to your main services.", "low"),
    "chat": ("Reply to website visitors instantly", "Fast replies win the job; slow ones lose it to whoever answers first.", "Add a free chat widget or an AI FAQ assistant trained on your own pages.", "medium"),
}


PLATFORM_FIXES = (
    ("Open with one benefit-first sentence",
     "Visitors decide in seconds whether it's for them; the first line is your pitch.",
     "Rewrite the first line of your {p} description as: who it's for + what they get."),
    ("Add the keywords people search for",
     "Tags and keywords decide whether you show up in {p} search and in Google.".replace("{p}", "platform"),
     "Add 5-10 specific tags/keywords in your {p} settings or README."),
    ("Link it from everywhere you already are",
     "Platform pages get found mostly through links people click, not search.",
     "Add the link to your LinkedIn, GitHub, email signature and portfolio, and share it in 2-3 relevant communities."),
)


def fallback_report(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str = "") -> LeakReport:
    big = biggest_leak(verdicts)
    failing = [s for s in sig.for_leak(big.leak) if not s.ok and s.key in FIXES]
    failing.sort(key=lambda s: -s.weight)
    # top up from other broken leaks, in order, if the biggest leak has < 3 fixes
    for v in verdicts:
        if len(failing) >= 3:
            break
        if v.leak != big.leak and v.status != "ok":
            failing += [s for s in sorted(sig.for_leak(v.leak), key=lambda s: -s.weight)
                        if not s.ok and s.key in FIXES and s.key not in {f.key for f in failing}]
    wins = []
    for s in failing[:3]:
        t, why, how, effort = FIXES[s.key]
        wins.append(QuickWin(title=t, why=why, how=how, effort=effort, uses_ai=s.key == "chat"))
    if sig.platform:   # local-shop advice ("add online booking") doesn't fit a profile/app page
        wins = [QuickWin(title=t, why=why, how=how.format(p=sig.platform), effort="low", uses_ai=False)
                for t, why, how in PLATFORM_FIXES]
    working = [s.label for s in sig.signals if s.present and s.good_when_present and s.weight >= 2][:3]
    order = [v.leak for v in verdicts]
    later = [v.title.split(":")[0] for v in verdicts if order.index(v.leak) > order.index(big.leak)][:2]
    leave_alone = [f"Big projects for '{name}': come back to these after the main leak is fixed." for name in later]
    leave_alone.append("Custom AI tools or chatbots: not worth paying for until the basics above are in place.")
    return LeakReport(
        business_name=sig.business_name,
        headline=f"Your biggest money leak looks like '{big.title.split(':')[0]}'. Fix this before anything else.",
        biggest_leak=big.leak,
        why_this_leak=f"{big.reason} Using the Money Leak Check rule, we fix the first broken step "
                      f"(Found → Chosen → Delivered → Back) before spending time on later ones.",
        whats_working=working or ["The site is live and reachable, which is a good base to build on."],
        quick_wins=wins,
        leave_alone_for_now=leave_alone,
        not_an_ai_problem="Most of these fixes are simple website changes, not AI. Do them first because they're cheaper and faster.",
        money_math=MoneyMath(
            note="Even 2-3 extra customers a month from these fixes usually pays for them many times over.",
            assumptions=["Exact numbers depend on your average sale value and current traffic. Share those for a real estimate."],
        ),
        questions_to_confirm=[
            "Roughly how many new inquiries do you get a month, and how many become customers?",
            "What's an average customer worth to you over a year?",
            "Which task eats the most hours in your week?",
        ],
        outreach_email=OutreachEmail(
            subject=f"Quick idea for {sig.business_name}",
            body=(f"Hi, I ran {sig.business_name}'s website through a quick money-leak check and noticed one "
                  f"thing that may be costing you customers: {wins[0].title.lower() if wins else 'a missing next step for visitors'}. "
                  f"I put the 3 quickest fixes in a short free report. Happy to send it over, no strings attached."),
        ),
        video_script=[
            f"Hi, I took a look at {sig.business_name}'s website.",
            "I check 4 things: are people finding you, choosing you, can you deliver easily, and do they come back.",
            f"Your biggest leak is '{big.title.split(':')[0]}'. Here's what I saw on the page.",
            *(f"Quick fix: {w.title}." for w in wins[:2]),
            "If useful, I do a full 60-minute audit with a 30-60-90 day plan. Either way, hope this helps!",
        ],
    )


class AIUnavailable(Exception):
    """No provider key set, or every provider failed."""


def ai_report(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str = "") -> tuple[LeakReport, str]:
    """Groq -> Gemini. A missing key skips that provider. Raises AIUnavailable if none work
    (raising, not returning, lets the app cache only real AI answers)."""
    attempts = []
    for name, env_key, fn in PROVIDERS:
        if not os.environ.get(env_key):
            attempts.append(f"{name}: no key")
            continue
        try:
            return fn(sig, verdicts, owner_context), name
        except Exception as e:  # noqa: BLE001 - never leak raw API errors to the page
            log.warning("%s report failed (%s: %s); trying next provider", name, type(e).__name__, str(e)[:200])
            status = getattr(getattr(e, "response", None), "status_code", None) or getattr(e, "code", "")
            attempts.append(f"{name}: {type(e).__name__} {status}".strip())
    raise AIUnavailable("; ".join(attempts))


def make_report(sig: SiteSignals, verdicts: list[LeakVerdict], owner_context: str = "") -> tuple[LeakReport, str]:
    """Returns (report, source) where source is 'Groq', 'Gemini' or 'rules'."""
    try:
        return ai_report(sig, verdicts, owner_context)
    except AIUnavailable:
        return fallback_report(sig, verdicts, owner_context), "rules"


# ---------------------------------------------------------------- export

def to_markdown(r: LeakReport, sig: SiteSignals, verdicts: list[LeakVerdict], include_outreach: bool) -> str:
    status_icon = {"broken": "🔴", "watch": "🟡", "ok": "🟢"}
    out = [f"# Money Leak Check: {r.business_name}", f"_{sig.url} · {date.today():%d %b %Y}_", "",
           f"**{r.headline}**", "", "## The 4 leaks", ""]
    for v in verdicts:
        out.append(f"- {status_icon[v.status]} **{v.title}**: site score {v.site_score}/100. {v.reason}")
    out += ["", f"## Biggest leak: {LEAK_TITLES[r.biggest_leak]}", r.why_this_leak, "",
            "## What's already working", *[f"- {w}" for w in r.whats_working], "",
            "## 3 quick wins"]
    for i, w in enumerate(r.quick_wins, 1):
        out += [f"### {i}. {w.title}", f"- **Why:** {w.why}", f"- **How:** {w.how}",
                f"- **Effort:** {w.effort}{' · uses AI' if w.uses_ai else ''}", ""]
    out += ["## Leave alone for now", *[f"- {x}" for x in r.leave_alone_for_now], "",
            "## Not an AI problem", r.not_an_ai_problem, "",
            "## Rough money math", r.money_math.estimate(), "", "_Assumptions:_",
            *[f"- {a}" for a in r.money_math.assumptions], "",
            "## Questions to confirm on a call", *[f"- {q}" for q in r.questions_to_confirm], ""]
    if include_outreach:
        out += ["---", "## Outreach kit (internal, don't send this section)",
                f"**Subject:** {r.outreach_email.subject}", "", r.outreach_email.body, "",
                "**2-minute video script:**", *[f"{i}. {l}" for i, l in enumerate(r.video_script, 1)]]
    out += ["", "_This is an automated first-pass scan of public website content. "
            "A full audit includes a call to confirm what a website can't show._"]
    return "\n".join(out)


def to_html(md_text: str, title: str) -> str:
    """Self-contained printable HTML (open in browser → Print → Save as PDF)."""
    from markdown_it import MarkdownIt

    body = MarkdownIt("commonmark").render(md_text)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;
color:#1f2937;line-height:1.55}}
h1{{color:#0f766e;margin-bottom:4px}} h2{{border-bottom:2px solid #e5e7eb;padding-bottom:4px;margin-top:32px}}
h3{{margin-bottom:4px}} em{{color:#6b7280}} hr{{margin:32px 0}}
@media print{{body{{margin:0}} h2{{break-after:avoid}}}}
</style></head><body>{body}</body></html>"""

"""AI Money Leak Scanner: a free mini audit for small service businesses.

Run:  streamlit run app.py
"""

from __future__ import annotations

import os
import re

import streamlit as st
from dotenv import load_dotenv

from scanner.fetch import FetchError, fetch_site
from scanner.leaks import ANSWER_OPTIONS, OWNER_QUESTIONS, biggest_leak, judge
from scanner.report import AIUnavailable, ai_report, fallback_report, to_html, to_markdown
from scanner.signals import LEAK_TITLES, LEAKS, SiteSignals, analyze

load_dotenv()


def _secrets_to_env() -> None:
    """Streamlit Cloud keeps keys in st.secrets; the scanner reads os.environ.
    Copy them over explicitly (Streamlit only does this lazily). Locally there's
    no secrets file, so this quietly does nothing and .env is used."""
    try:
        for key in ("GROQ_API_KEY", "GROQ_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL",
                    "OUTREACH_MODE", "MAX_SCANS_PER_SESSION"):
            if key in st.secrets:   # secrets win, and are re-read every run (edits apply without restart)
                os.environ[key] = str(st.secrets[key]).strip().strip('"').strip("'").strip()
    except Exception:  # noqa: BLE001 - no secrets.toml locally
        pass


_secrets_to_env()
APP_BUILD = "2026-12-17d"
OUTREACH_MODE = os.environ.get("OUTREACH_MODE", "0") == "1"   # private prospecting view
MAX_SCANS_PER_SESSION = int(os.environ.get("MAX_SCANS_PER_SESSION", "8"))

st.set_page_config(page_title="AI Money Leak Scanner", page_icon=":material/water_drop:", layout="centered")


def md_safe(text: str) -> str:
    """Streamlit treats $...$ as LaTeX. Escape so '$600/month' shows as money."""
    return text.replace("$", r"\$")


@st.cache_data(ttl=3600, show_spinner=False)
def scan(url: str) -> SiteSignals:
    return analyze(fetch_site(url))


@st.cache_data(ttl=3600, show_spinner=False)
def cached_ai_report(sig: SiteSignals, answers: tuple, notes: str):
    # Only successful AI answers get cached; AIUnavailable propagates and isn't cached,
    # so a temporary rate limit doesn't lock in the rule-based report for an hour.
    return ai_report(sig, judge(sig, dict(answers)), notes)


def build_report(sig: SiteSignals, answers: tuple, notes: str):
    verdicts = judge(sig, dict(answers))
    try:
        report, source = cached_ai_report(sig, answers, notes)
    except AIUnavailable as e:
        st.session_state.ai_debug = str(e)
        report, source = fallback_report(sig, verdicts, notes), "rules"
    return verdicts, report, source


STATUS = {
    "broken": ("Leaking", "red", ":material/error:"),
    "watch": ("Watch", "orange", ":material/warning:"),
    "ok": ("Healthy", "green", ":material/check_circle:"),
}
SHORT = {"found": "Found", "chosen": "Chosen", "delivered": "Delivered", "back": "Back"}

# ------------------------------------------------------------------ header
st.title("Find the leak that's costing you customers", anchor=False)
st.caption("A free 60-second check of your website using the Money Leak Check: "
           "**Found → Chosen → Delivered → Back**. Fix the first broken one before anything else.")

with st.form("scan_form", border=True):
    url = st.text_input("Your website", placeholder="e.g. yourclinic.com")
    with st.expander("Answer 4 quick questions for a sharper report (optional)", icon=":material/tune:"):
        answers = {}
        for leak in LEAKS:
            answers[leak] = st.segmented_control(
                OWNER_QUESTIONS[leak], ANSWER_OPTIONS, default="Not sure", key=f"q_{leak}")
        notes = st.text_area("Anything else? (what you sell, average sale value, biggest headache)",
                             max_chars=600, height=90)
    submitted = st.form_submit_button("Scan my website", type="primary", icon=":material/search:")

if submitted:
    st.session_state.setdefault("scans", 0)
    if st.session_state.scans >= MAX_SCANS_PER_SESSION:
        st.warning("You've hit the free scan limit for this session. Refresh later or book a full audit.")
        st.stop()
    try:
        with st.status("Scanning your website…", expanded=False) as status:
            status.update(label="Reading your homepage and key pages…")
            sig = scan(url)
            status.update(label="Running the Money Leak Check…")
            answers_t = tuple(sorted((k, v or "Not sure") for k, v in answers.items()))
            verdicts, report, source = build_report(sig, answers_t, notes or "")
            status.update(label="Done", state="complete")
    except FetchError as e:
        st.error(str(e), icon=":material/error:")
        st.stop()
    st.session_state.scans += 1
    st.session_state.result = (sig, verdicts, report, source)

if "result" not in st.session_state:
    st.stop()

sig, verdicts, report, source = st.session_state.result
big = biggest_leak(verdicts)

# ------------------------------------------------------------------ results
st.subheader(report.business_name, anchor=False)
if source == "rules":
    st.caption(sig.url + " · quick rule-based report")
else:
    st.caption(sig.url + (f" · AI report via {source}" if OUTREACH_MODE else " · AI report"))
if sig.platform:
    st.info(f"This is a **{sig.platform}** page. {sig.platform} controls its search tags, speed and tracking, "
            "so those checks are skipped. The report focuses on what you can change: your text, tags, "
            "calls-to-action and where you share it.", icon=":material/info:")
elif len(sig.page_text) < 800:
    st.warning("This site shows very little readable text to scanners (it may be built mostly with JavaScript), "
               "so some checks may be missed. A live audit is more accurate.", icon=":material/visibility_off:")
with st.container(border=True):
    st.markdown(f"**{md_safe(report.headline)}**")

cols = st.columns(4)
for col, v in zip(cols, verdicts):
    label, color, icon = STATUS[v.status]
    with col.container(border=True, height="stretch"):
        st.markdown(f"**{SHORT[v.leak]}**")
        st.badge(label, color=color, icon=icon)
        st.caption(f"Site basics: {v.site_score}/100")

tab_names = ["Your report", "Website checks"] + (["Outreach kit"] if OUTREACH_MODE else [])
tabs = st.tabs(tab_names)

with tabs[0]:
    st.markdown(f"#### :material/water_drop: Biggest leak: {LEAK_TITLES[report.biggest_leak]}")
    st.markdown(md_safe(report.why_this_leak))

    st.markdown("#### :material/bolt: 3 quick wins")
    for i, w in enumerate(report.quick_wins, 1):
        with st.container(border=True):
            st.markdown(f"**{i}. {md_safe(w.title)}**")
            st.markdown(f"{md_safe(w.why)}\n\n**How:** {md_safe(w.how)}")
            with st.container(horizontal=True):
                st.badge(f"{w.effort} effort", color={"low": "green", "medium": "orange", "high": "red"}[w.effort])
                if w.uses_ai:
                    st.badge("uses AI", color="violet", icon=":material/auto_awesome:")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### :material/thumb_up: Already working")
        st.markdown("\n".join(f"- {md_safe(x)}" for x in report.whats_working))
    with c2:
        st.markdown("#### :material/pause_circle: Leave alone for now")
        st.markdown("\n".join(f"- {md_safe(x)}" for x in report.leave_alone_for_now))

    st.markdown("#### :material/lightbulb: Not an AI problem")
    st.markdown(md_safe(report.not_an_ai_problem))

    st.markdown("#### :material/payments: Rough money math")
    st.markdown(md_safe(report.money_math.estimate()))
    st.caption("Assumptions: " + " · ".join(md_safe(a) for a in report.money_math.assumptions))

    with st.container(border=True):
        st.markdown("**Want the full picture?** A website can't show your calendar, workload or numbers. "
                    "A 60-minute audit call turns this into a ranked 30-60-90 day plan.")
        st.markdown("Questions we'd start with:\n" +
                    "\n".join(f"- {md_safe(q)}" for q in report.questions_to_confirm))

    md_text = to_markdown(report, sig, verdicts, include_outreach=OUTREACH_MODE)
    slug = re.sub(r"[^a-z0-9]+", "-", report.business_name.lower()).strip("-")[:40] or "report"
    with st.container(horizontal=True):
        st.download_button("Download report (printable)", to_html(md_text, f"Money Leak Check: {report.business_name}"),
                           file_name=f"leak-check-{slug}.html", mime="text/html", icon=":material/download:")
        st.download_button("Download as Markdown", md_text, file_name=f"leak-check-{slug}.md",
                           mime="text/markdown", icon=":material/description:")

with tabs[1]:
    st.caption(f"Pages scanned: {len(sig.pages_scanned)} · homepage load {sig.load_seconds:.1f}s")
    for v in verdicts:
        with st.expander(f"{v.title}: {v.site_score}/100", expanded=(v.leak == big.leak)):
            st.caption(md_safe(v.reason))
            for s in sig.for_leak(v.leak):
                icon = ":green[:material/check_circle:]" if s.ok else ":red[:material/cancel:]"
                detail = f" · _{md_safe(s.detail[:80])}_" if s.detail else ""
                st.markdown(f"{icon} {md_safe(s.label)}{detail}")
    with st.expander("Pages we looked at", icon=":material/link:"):
        st.markdown("\n".join(f"- {u}" for u in sig.pages_scanned))

if OUTREACH_MODE:
    with tabs[2]:
        st.caption("Private: only visible when OUTREACH_MODE=1. Edit before sending; never send unreviewed.")
        st.text_input("Subject", report.outreach_email.subject)
        st.text_area("Email", report.outreach_email.body, height=220)
        st.markdown("**2-minute video script** (record your screen on their site while you say this)")
        st.markdown("\n".join(f"{i}. {md_safe(l)}" for i, l in enumerate(report.video_script, 1)))

st.caption("Automated first-pass scan of public website content only. Nothing you enter is stored.")

if st.query_params.get("debug") == "1":   # safe: shows only whether keys exist, never their values
    g, m = os.environ.get("GROQ_API_KEY", ""), os.environ.get("GEMINI_API_KEY", "")
    keys = {"groq": f"len {len(g)}, starts gsk_: {g.startswith('gsk_')}", "gemini": f"len {len(m)}"}
    st.caption(f"debug · build {APP_BUILD} · keys set: {keys} · AI attempts: "
               f"{st.session_state.get('ai_debug', 'AI worked (or not run yet)')}")

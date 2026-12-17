"""Combine website signals + the owner's own answers into a verdict per leak.

Rule from the Money Leak Check: walk Found -> Chosen -> Delivered -> Back and
fix the FIRST one that's broken. Owner answers beat website guesses, because a
website can't tell us whether the calendar is full.
"""

from __future__ import annotations

from dataclasses import dataclass

from .signals import LEAKS, LEAK_TITLES, SiteSignals

OWNER_QUESTIONS = {
    "found": "Are enough new people finding and contacting you each month?",
    "chosen": "Of the people who contact you, do most end up buying or booking?",
    "delivered": "Can you handle your current workload without long hours or chaos?",
    "back": "Do past customers come back again or send you referrals?",
}
ANSWER_OPTIONS = ("Not sure", "Yes", "No")

# What a website-only scan can honestly say about each leak.
SITE_CONFIDENCE = {"found": "medium", "chosen": "high", "delivered": "low", "back": "medium"}


@dataclass
class LeakVerdict:
    leak: str
    title: str
    site_score: int
    owner_answer: str
    status: str        # "broken" | "watch" | "ok"
    confidence: str    # "high" | "medium" | "low"
    reason: str


def judge(signals: SiteSignals, owner_answers: dict[str, str] | None = None) -> list[LeakVerdict]:
    owner_answers = owner_answers or {}
    verdicts = []
    for leak in LEAKS:
        score = signals.score(leak)
        answer = owner_answers.get(leak, "Not sure") or "Not sure"
        if answer == "No":
            status, conf, reason = "broken", "high", "You told us this isn't working."
        elif answer == "Yes":
            if score < 35:
                status, conf = "watch", "medium"
                reason = "You say it's fine, but the website is weak here, so it may cap growth later."
            else:
                status, conf, reason = "ok", "high", "You say this works, and the website backs it up."
        else:
            conf = SITE_CONFIDENCE[leak]
            if score < 50:
                status, reason = "broken", f"Website covers only {score}% of the basics here."
            elif score < 70:
                status, reason = "watch", f"Website covers {score}% of the basics, which is OK but has gaps."
            else:
                status, reason = "ok", f"Website covers {score}% of the basics."
            if leak == "delivered" and status == "broken":
                # A website can't see someone's workload. Don't call it broken on site evidence alone.
                status, reason = "watch", reason + " (A website can't show workload, so ask the owner.)"
        verdicts.append(LeakVerdict(leak, LEAK_TITLES[leak], score, answer, status, conf, reason))
    return verdicts


def biggest_leak(verdicts: list[LeakVerdict]) -> LeakVerdict:
    for wanted in ("broken", "watch"):
        for v in verdicts:              # verdicts are already in Found->Back order
            if v.status == wanted:
                return v
    return min(verdicts, key=lambda v: v.site_score)

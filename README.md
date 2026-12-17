# AI Money Leak Scanner

A free 60-second website check for small service businesses (clinics, salons, trades, restaurants). It finds **the one leak costing them customers** using the Money Leak Check:

1. **Found**: are enough people finding you?
2. **Chosen**: do visitors say yes?
3. **Delivered**: can you do the work without drowning?
4. **Back**: do customers return and refer?

The rule is to fix the **first** broken one before anything else.

This is the *free sample* that leads into a paid AI audit.

## How it works

```
URL ─► fetch homepage + up to 4 key pages (contact, booking, pricing…)  scanner/fetch.py
    ─► ~30 yes/no checks grouped by leak, scored 0-100                  scanner/signals.py
    ─► combine with owner's answers → verdict per leak                  scanner/leaks.py
    ─► AI writes the report: Groq → Gemini → rule-based fallback       scanner/report.py
    ─► Streamlit UI + printable HTML / Markdown download                app.py
```

- **Owner answers beat website guesses.** If the owner says "No" to a leak question, that leak counts as broken.
- **Never fails blank.** With no API key, or when the AI call errors, you still get a rule-based report. Raw API errors are never shown.
- **Safe to make public.** Private/internal addresses are blocked (SSRF), redirects are checked at every hop, pages are capped at 2 MB, there's a timeout, and scans are limited per session.

## Run locally

```powershell
pip install -r requirements.txt
# open .env and paste your own GROQ_API_KEY and/or GEMINI_API_KEY
streamlit run app.py
```

`.env` options:

| Variable | Meaning |
|---|---|
| `GROQ_API_KEY` | Free key from console.groq.com/keys. Tried **first** (fast) |
| `GROQ_MODEL` | Default `openai/gpt-oss-120b`. Change it if Groq retires that model |
| `GEMINI_API_KEY` | Free key from aistudio.google.com/apikey. Tried **second**, if Groq fails or hits its limit |
| `GEMINI_MODEL` | Comma-separated, tried in order: `gemini-3.5-flash-lite,gemini-flash-latest` |
| `OUTREACH_MODE` | `1` shows a private **Outreach kit** tab (cold email + 2-min video script). Keep `0` on the public site |
| `MAX_SCANS_PER_SESSION` | Protects your free quota (default 8) |

Fill one key or both. With no keys, or if both providers fail, you get the rule-based report. Only successful AI reports are cached, so a temporary rate limit doesn't stick.

## Two ways to use it

**Public lead magnet** (`OUTREACH_MODE=0`): put it on Hugging Face Spaces and link to it from your LinkedIn, Fiverr and site. Owners scan their own site, see value, and book the paid audit.

**Your prospecting tool** (`OUTREACH_MODE=1`, run locally): scan a prospect's site, record a 2-minute screen video following the script, then send the email. Always edit before sending.

## Deploy free on Streamlit Community Cloud

1. Go to [share.streamlit.io](https://share.streamlit.io), sign in with GitHub, then **Create app**.
2. Pick this repo, branch `main`, main file `app.py`.
3. Open **Advanced settings → Secrets** and paste:
   ```toml
   GROQ_API_KEY = "your-groq-key"
   GEMINI_API_KEY = "your-gemini-key"
   GEMINI_MODEL = "gemini-3.5-flash-lite,gemini-flash-latest"
   ```
   Streamlit exposes top-level secrets as environment variables, so the app reads them with no code changes. Leave `OUTREACH_MODE` out so the public app hides the Outreach kit.

A `Dockerfile` is included too, for any Docker host (port 8501).

## Known limits

- Sites that build everything with JavaScript, or that block bots, give thin or no results. The app says so instead of guessing.
- A website can't show workload, so **Delivered** is never marked "broken" from website evidence alone.
- This is a first-pass screen. The paid audit call confirms the numbers.

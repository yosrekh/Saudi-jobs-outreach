#!/usr/bin/env python3
"""
saudi_outreach.py  -  one-file job-application outreach tool.

Pipeline (menu-driven):
    1  Setup & check      - API keys, Gmail login, CV file
    2  Import contacts    - from a .csv (email[,company,notes]) or .txt (one email/line)
    3  Research companies  - scrape each site + Groq  -> industry, hooks, roles
    4  Write emails        - Groq                     -> tailored subject + body
    5  Export drafts       - dump ./drafts/*.txt so you can read them
    6  Send emails         - from your Gmail, first N reviewed by hand, then auto
    7  Status
    8  Reset a contact     - clear its research/email to redo it
    0  Quit

All state lives in  ./outreach_state.json  (contacts + research + drafts + sent).
Secrets live in  ./.env  (never commit it).  Run:  python saudi_outreach.py
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import smtplib
import ssl
import sys
import textwrap
import time
from datetime import datetime, timezone
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE / ".env"
STATE_FILE = HERE / "outreach_state.json"
DRAFTS_DIR = HERE / "drafts"
SENT_LOG = HERE / "sent_log.csv"

# --------------------------------------------------------------------------- #
#  Settings you can tweak (non-secret).                                        #
# --------------------------------------------------------------------------- #
SENDER = {
    "name": "Yousry Khaled Mahmoud",
    "title": "Full-Stack Developer (Laravel / React / WordPress)",
    "phone": "+20 115 863 2267",
    "portfolio_url": "https://youssry.com",
    "linkedin_url": "https://www.linkedin.com/in/yosrekh",
    "github_url": "https://github.com/yosrekh",
}

SETTINGS = {
    "language": "en",                 # en | ar
    # When a company's site is down / has no site, add one tactful line offering
    # Yousry's web-performance help. Set False to skip that angle entirely.
    "offer_help_if_site_down": True,
    # If the current Groq model hits its daily token limit, the run rolls to the
    # next model here (each has its own separate daily budget) and continues.
    # These are the strongest free Groq models, closest to gpt-oss-120b. If Groq
    # renames/retires one it is skipped automatically. Full list:
    #   https://console.groq.com/docs/models
    "fallback_models": [
        "moonshotai/kimi-k2-instruct",
        "meta-llama/llama-4-maverick-17b-128e-instruct",
        "llama-3.3-70b-versatile",
        "openai/gpt-oss-20b",
    ],
    "cv_pdf": "Yousry_Khaled_CV.pdf",  # attached to every email; relative = next to this script
    # Groq model for both steps. .env GROQ_MODEL overrides. Good free-tier picks:
    #   llama-3.3-70b-versatile   (solid all-rounder, default)
    #   openai/gpt-oss-120b       (stronger writing, still free)
    #   llama-3.1-8b-instant      (fastest, lower quality)
    "model": "llama-3.3-70b-versatile",
    "min_delay_seconds": 90,
    "max_delay_seconds": 240,
    "daily_cap": 25,
    "review_batch": 7,                # first N sends are shown to you one by one
    "bcc_self": True,
    "generic_domains": {
        "gmail.com", "hotmail.com", "outlook.com", "yahoo.com",
        "icloud.com", "live.com", "aol.com", "protonmail.com",
    },
    "http_timeout": 20,
}

# Embedded CV so this stays a single file. Drop a cv.md / cv.txt next to the
# script to override it.
CV_TEXT = textwrap.dedent(
    """\
    Yousry Khaled Mahmoud - Full-Stack Developer (Frontend + Backend)
    Cairo, Egypt - open to relocation to Saudi Arabia.
    Portfolio: https://youssry.com | LinkedIn: yosrekh | GitHub: yosrekh

    SUMMARY
    Full-Stack Developer with 5+ years of experience delivering 12+ production
    web applications and e-commerce platforms across Egypt and the MENA region.
    Specializes in bilingual (Arabic/English) systems built with Laravel, React
    and WordPress/WooCommerce, with a record of measurable performance gains -
    page-load reductions up to 60% and Lighthouse scores up to 95%. Uses AI
    coding agents to speed up build cycles while owning architecture, code
    review and production quality. Currently full-time at TQNIA Software
    Development, building enterprise platforms for automotive, medical and
    logistics clients.

    SKILLS
    Backend: PHP, Laravel, Node.js, REST APIs, MySQL, Linux / shell scripting
    Frontend: React, Next.js, TypeScript, JavaScript, Tailwind CSS, Bootstrap, jQuery
    CMS: WordPress, WooCommerce, Elementor Pro, ACF, WPML - custom themes & plugins
    Python: scripting, automation, business-logic tools, AI API integration
    DevOps: Git, GitHub, cPanel, site migrations, deployment, caching, performance tuning

    EXPERIENCE
    - Full-Stack Developer, TQNIA Software Development (Jan 2025 - present).
      Full-stack apps for the company and clients with Laravel, React and
      WordPress. Bilingual enterprise platforms across automotive, medical,
      e-commerce and logistics. Cut page-load times up to 60%, raised Lighthouse
      to 95% across 7+ client sites. Custom plugins, migrations, cPanel deploys.
    - Full-Stack Developer, Novel Company (2022 - 2023). 5+ client web apps,
      clean UI, reliable backend logic, MySQL, Git.
    - Freelance Web Developer (2020 - present). 12+ production sites for interior
      design, furniture, automotive, tourism and logistics clients.

    SELECTED PROJECTS
    - Medex - medical platform. Laravel REST API + React, custom admin dashboard.
    - Soltan - bilingual car sales & finance platform. Laravel + React, advanced
      search & filtering, installment calculator, financing requests.
    - SAS - electrical products catalog. WordPress/WooCommerce, 5,000+ products,
      95% Lighthouse score.
    - Touisitors - tourism platform. WordPress/WooCommerce, hotel/tour/car-rental
      bookings, bilingual.
    - Digital Greeting Cards - PHP + MySQL, template editor, subscription tiers.

    EDUCATION
    B.Sc. Computer Science, Banha University, 2023. Harvard CS50, 2023.
    Embedded Systems diploma, AMIT, 2022.

    LANGUAGES: Arabic native, English professional working proficiency.

    LOOKING FOR: a full-stack / backend / Laravel / WordPress role with a company
    in Saudi Arabia. Open to on-site relocation.
    """
)

# --------------------------------------------------------------------------- #
#  Tiny helpers                                                                #
# --------------------------------------------------------------------------- #
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


def ok(t: str) -> str:      return c(t, "32")
def warn(t: str) -> str:    return c(t, "33")
def err(t: str) -> str:     return c(t, "31")
def head(t: str) -> str:    return c(t, "1;36")


def load_env() -> None:
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def save_env(updates: dict) -> None:
    existing: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
    existing.update({k: v for k, v in updates.items() if v})
    ENV_FILE.write_text(
        "\n".join(f"{k}={v}" for k, v in existing.items()) + "\n", encoding="utf-8"
    )
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass


def cv_text() -> str:
    for name in ("cv.md", "cv.txt"):
        p = HERE / name
        if p.exists():
            return p.read_text(encoding="utf-8")
    return CV_TEXT


def cv_pdf_path() -> Path:
    """The PDF attached to every email. Relative paths resolve next to this script."""
    p = Path(SETTINGS["cv_pdf"])
    return p if p.is_absolute() else (HERE / p)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            print(warn(f"{STATE_FILE.name} is unreadable - trying the backup"))
    bak = STATE_FILE.with_name(STATE_FILE.name + ".bak")
    if bak.exists():
        try:
            data = json.loads(bak.read_text(encoding="utf-8"))
            n = len(data.get("contacts", {}))
            print(warn(f"Restored {n} contact(s) from {bak.name}"))
            STATE_FILE.write_text(
                json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            return data
        except (json.JSONDecodeError, OSError):
            pass
    return {"contacts": {}}


_STATE_BACKED_UP = False


def save_state(state: dict) -> None:
    global _STATE_BACKED_UP
    # once per run, keep a copy of the state as it was when the program started
    if not _STATE_BACKED_UP and STATE_FILE.exists():
        try:
            import shutil
            shutil.copy2(STATE_FILE, STATE_FILE.with_name(STATE_FILE.name + ".bak"))
        except OSError:
            pass
        _STATE_BACKED_UP = True
    # atomic write: temp file then replace, so a crash never truncates the state
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        val = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        return default
    return val or default


def extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def parse_iso(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
#  Groq client (used for both research and writing)                            #
# --------------------------------------------------------------------------- #
_GROQ_CLIENTS: dict[str, object] = {}
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def groq_client(api_key: str):
    if api_key in _GROQ_CLIENTS:
        return _GROQ_CLIENTS[api_key]
    try:
        from groq import Groq
    except ImportError as e:  # pragma: no cover
        raise SystemExit("Missing package. Run:  python -m pip install -r requirements.txt") from e
    client = Groq(api_key=api_key)
    _GROQ_CLIENTS[api_key] = client
    return client


def groq_json(api_key: str, model: str, system: str, user: str,
              temperature: float = 0.4) -> dict:
    client = groq_client(api_key)
    resp = client.chat.completions.create(
        model=model,
        temperature=temperature,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system
             + "\n\nReturn ONLY a single valid JSON object."},
            {"role": "user", "content": user},
        ],
    )
    return extract_json(resp.choices[0].message.content or "")


# --------------------------------------------------------------------------- #
#  Company research  (scrape the site ourselves, then Groq extracts)           #
# --------------------------------------------------------------------------- #
_RESEARCH_SYS = """You help a job seeker understand a company before he emails \
their HR team. You are given whatever could be scraped from the company website \
(it may be empty or messy) plus the email domain and any human notes. Infer the \
company profile from that material only - do not invent facts.

Return a JSON object with these keys:
- company_name: best guess at the official name (string)
- industry: short label, e.g. "Fintech", "Logistics", "Healthcare IT", "E-commerce", "IT services / software house", "Real estate", "Retail", "Manufacturing", "Government / semi-gov"
- summary: 1-2 sentence plain description of what they do
- personalization_hooks: array of 1-3 SHORT, specific facts SUPPORTED by the material that a candidate could reference honestly (e.g. "runs a bilingual online store", "builds fleet-tracking software", "manufacturer since 1982"). Use [] if nothing solid - never invent.
- likely_roles: array of 1-3 job titles fitting a full-stack / Laravel / React / WordPress developer at this company
- location: main office city/country if stated, else ""
- confidence: "high" if the site gave clear info, "medium" if partial, "low" if the site was unreachable/empty and you mostly guessed from the domain
"""


def _scrape_site(domain: str, timeout: int) -> tuple[str, str]:
    """Return (scraped_text, status). status: ok | down | blocked | error."""
    try:
        import requests
        from bs4 import BeautifulSoup
    except ImportError as e:  # pragma: no cover
        raise SystemExit("Missing package. Run:  python -m pip install -r requirements.txt") from e
    saw_block = saw_conn_fail = False
    for url in (f"https://{domain}", f"https://www.{domain}", f"http://{domain}"):
        try:
            r = requests.get(url, timeout=timeout, headers={"User-Agent": _UA},
                             allow_redirects=True)
        except (requests.Timeout, requests.ConnectionError):
            saw_conn_fail = True
            continue
        except requests.RequestException:
            continue
        if r.status_code in (401, 403, 429, 503):
            saw_block = True
            continue
        if r.status_code >= 400 or not r.text:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title else ""
        desc = ""
        for key in ("description", "og:description"):
            meta = (soup.find("meta", attrs={"name": key})
                    or soup.find("meta", attrs={"property": key}))
            if meta and meta.get("content"):
                desc = meta["content"].strip()
                break
        text = " ".join(soup.get_text(" ").split())[:2500]
        if not (title or desc or text.strip()):
            continue
        return f"URL: {url}\nTITLE: {title}\nMETA: {desc}\n\nTEXT:\n{text}", "ok"
    if saw_conn_fail and not saw_block:
        return "", "down"
    if saw_block:
        return "", "blocked"
    return "", "error"


def research_company(api_key: str, model: str, email: str,
                     company: str, notes: str) -> dict:
    domain = email.split("@", 1)[1].lower()
    generic = domain in SETTINGS["generic_domains"]
    if generic:
        scraped, site_status = "", "no_site"
    else:
        scraped, site_status = _scrape_site(domain, SETTINGS["http_timeout"])
    hint = {
        "no_site": "This email uses a free provider, so there is no company website.",
        "down": "The website did not respond - it appears to be down or offline.",
        "blocked": "The website blocked automated access; its content is unknown.",
        "error": "The website could not be reached.",
        "ok": "",
    }[site_status]
    user = (
        f"Email domain: {domain}\n"
        f"Human-provided company name (may be blank): {company or '(none)'}\n"
        f"Human notes (may be blank): {notes or '(none)'}\n"
        f"{hint}\n\n"
        f"Scraped website material:\n{scraped or '(nothing)'}"
    )
    data = groq_json(api_key, model, _RESEARCH_SYS, user, temperature=0.2)
    data.setdefault("company_name", company or domain)
    data.setdefault("industry", "Unknown")
    data.setdefault("summary", "")
    data.setdefault("personalization_hooks", [])
    data.setdefault("likely_roles", ["Full-Stack Developer"])
    data.setdefault("location", "")
    data.setdefault("confidence", "low")
    data["site_status"] = site_status
    return data


# --------------------------------------------------------------------------- #
#  Email writing  (Groq)                                                       #
# --------------------------------------------------------------------------- #
_SYS_EN = """You write short, genuine cold job-application emails for a real \
person applying to companies in Saudi Arabia. The reader is an HR / recruitment \
contact.

Structure the body EXACTLY like this, each block separated by a blank line:
  1. Greeting: "Dear <Company> Hiring Team," - or "Dear Hiring Team," if the
     company name is unknown/generic. On its own line.
  2. Opening paragraph (1-2 sentences): why he is writing and one concrete, TRUE
     thing tied to this company or its industry.
  3. Body paragraph (2-3 sentences): the 2-3 most relevant skills / projects from
     his CV for this company. You may cite ONLY these metrics, and only if they
     fit: page-load reduced up to 60%, Lighthouse up to 95, 12+ production apps,
     5+ years, 7+ client sites. Invent NO other numbers, projects, or outcomes.
  4. Closing paragraph (1-2 sentences): CV attached, open to relocating to Saudi
     Arabia, and a light call to action ("happy to share more" / "open to a quick call").
  5. "Kind regards," on its own line.
  6. The four signature lines provided, exactly.

Rules:
- Paragraphs 2-4 total 90-140 words. Tight and specific. No buzzword soup, no
  "AI-augmented", no filler sentences.
- This is a SPECULATIVE cold application. Never say "the Full-Stack Developer role"
  or imply a job was advertised. Use "opportunities" / "your team".
- Vary the wording and opening between emails - they must not look mass-produced.
- Never write "I hope this email finds you well" or "My name is".
- Use ONLY facts, projects, employers and numbers that appear in the CANDIDATE CV
  above. Never invent a project, client, product name, percentage, funding, news,
  or outcome - not for him and not for the company. If there is no solid company
  hook, keep paragraph 2 honest and industry-level.
- Only mention the reader's website if a WEBSITE NOTE below says to; then ONE calm,
  tactful sentence framed as an offer, never a criticism.
- Do NOT name a specific city, even if the company's HQ city is given.
- Warm, confident, professional. Not desperate, not arrogant. No emojis, no markdown.

Return ONLY JSON: {"subject": "...", "body": "..."}
Subject: specific and professional, <= 70 chars, plain ASCII hyphen "-" only,
e.g. "Full-Stack Developer - Laravel & React - <Company>". The subject must NOT
contain the word "confidence", any rating (high/medium/low), a site status, or a
trailing parenthetical - it is a normal email subject only.
"""

_SYS_AR = _SYS_EN.replace(
    "You write short, genuine cold job-application emails for a real person",
    "You write short, genuine cold job-application emails IN MODERN STANDARD ARABIC "
    "for a real person",
).replace(
    'Never write "I hope this email finds you well" or "My name is".',
    "Do not open with long generic pleasantries; be polite but get to the point.",
).replace(
    'Dear <Company> Hiring Team,', 'إلى فريق التوظيف في <Company>،',
).replace(
    '"Dear Hiring Team," if', '"إلى فريق التوظيف الكريم،" if',
).replace('"Kind regards,"', '"مع خالص التقدير،"')


_TIDY = {
    "‑": "-", "‐": "-", "‒": "-", "–": "-", "—": "-",
    " ": " ", "’": "'", "‘": "'", "“": '"', "”": '"',
    "…": "...",
}


def tidy_text(s: str) -> str:
    """Normalise fancy hyphens/quotes/nbsp that models emit - safer in email clients."""
    for bad, good in _TIDY.items():
        s = s.replace(bad, good)
    return s


def clean_subject(s: str) -> str:
    """Tidy a subject line and strip any research artefact the model leaked in,
    e.g. '... (confidence: medium)', '... - confidence low', '... | high confidence'."""
    s = tidy_text(s or "")
    s = re.sub(r"[\(\[]\s*(?:confidence|site)\b[^)\]]*[\)\]]", "", s, flags=re.I)
    s = re.sub(r"\s*[-|·,]?\s*\bconfidence\s*[:=]?\s*(?:high|medium|med|low|unknown)\b",
               "", s, flags=re.I)
    s = re.sub(r"\s*[-|·,]?\s*\b(?:high|medium|low)\s+confidence\b", "", s, flags=re.I)
    return re.sub(r"\s{2,}", " ", s).strip(" -|·,\t").strip()


def compose_email(api_key: str, model: str, profile: dict, language: str) -> dict:
    sign = "\n".join(
        [SENDER["name"], SENDER["title"], SENDER["phone"], SENDER["portfolio_url"]]
    )
    system = _SYS_AR if language == "ar" else _SYS_EN

    status = profile.get("site_status", "ok")
    # Only offer the "your site is down" angle when a REAL company domain failed to
    # load. Never for a personal/free email address (no_site) - there was no site
    # to visit - and never when we simply couldn't analyse it.
    if SETTINGS.get("offer_help_if_site_down", True) and status == "down":
        website_note = (
            "WEBSITE NOTE: I tried to open this company's website and it appears to "
            "be offline. Yousry's specialty is web performance and reliability (he "
            "has cut page-load times by up to 60% and pushed Lighthouse scores to "
            "95). Include ONE tactful sentence: that you went to look at their site "
            "and couldn't reach it, and that getting a site fast and reliably online "
            "is exactly the kind of work he does - a friendly offer, not a critique. "
            "Do not speculate about the cause."
        )
    else:  # ok / no_site / blocked / error
        website_note = (
            "WEBSITE NOTE: none. Do NOT mention the reader's website in any way. "
            "Keep the email general and industry-focused."
        )

    user = (
        f"CANDIDATE CV:\n{cv_text()}\n\n"
        f"----\nTARGET COMPANY: {profile.get('company_name')}\n"
        f"Industry: {profile.get('industry')}\n"
        f"What they do: {profile.get('summary')}\n"
        f"Location: {profile.get('location') or 'unknown'}\n"
        f"True personalization hooks: {profile.get('personalization_hooks') or '(none - stay general and honest)'}\n"
        f"Roles that likely fit him: {profile.get('likely_roles')}\n\n"
        f"{website_note}\n\n"
        f"Write the email now. End the body with exactly these four lines:\n{sign}"
    )
    data = groq_json(api_key, model, system, user, temperature=0.85)
    subj = clean_subject(data.get("subject") or "")
    body = tidy_text((data.get("body") or "").strip())
    if not subj:
        subj = f"Full-Stack Developer application - {profile.get('company_name')}"
    if not body:
        raise ValueError("empty body from model")
    return {"subject": subj, "body": body}


# --------------------------------------------------------------------------- #
#  SMTP send                                                                   #
# --------------------------------------------------------------------------- #
def build_message(gmail: str, to_addr: str, subject: str, body: str,
                  cv_pdf: Path) -> MIMEMultipart:
    m = MIMEMultipart()
    m["From"] = f'{SENDER["name"]} <{gmail}>'
    m["To"] = to_addr
    m["Subject"] = clean_subject(subject)
    m["Reply-To"] = gmail
    m.attach(MIMEText(tidy_text(body), "plain", "utf-8"))
    if cv_pdf.exists():
        part = MIMEApplication(cv_pdf.read_bytes(), _subtype="pdf")
        part.add_header("Content-Disposition", "attachment",
                        filename="Yousry_Khaled_CV.pdf")
        m.attach(part)
    return m


def smtp_login(gmail: str, app_pw: str) -> smtplib.SMTP_SSL:
    server = smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context())
    server.login(gmail, app_pw)
    return server


def log_sent(row: dict) -> None:
    new = not SENT_LOG.exists()
    with SENT_LOG.open("a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["timestamp", "email", "company",
                                           "subject", "status", "error"])
        if new:
            w.writeheader()
        w.writerow(row)


def sent_today_count() -> int:
    if not SENT_LOG.exists():
        return 0
    today = datetime.now().astimezone().date()
    n = 0
    with SENT_LOG.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if r["status"] != "sent":
                continue
            d = parse_iso(r["timestamp"])
            if d and d.astimezone().date() == today:
                n += 1
    return n


# --------------------------------------------------------------------------- #
#  Actions                                                                     #
# --------------------------------------------------------------------------- #
def action_setup(state: dict) -> None:
    print(head("\n== Setup & check =="))
    print("Leave a field blank to keep the current value.\n")

    grq = ask("Groq API key (from console.groq.com/keys)",
              os.environ.get("GROQ_API_KEY", ""))
    gmail = ask("Your Gmail address", os.environ.get("GMAIL_ADDRESS", SENDER_default_gmail()))
    app_pw = ask("Gmail App Password (16 chars, spaces ok)", "")
    model = ask("Groq model", os.environ.get("GROQ_MODEL", SETTINGS["model"]))

    updates = {
        "GROQ_API_KEY": grq,
        "GMAIL_ADDRESS": gmail,
        "GROQ_MODEL": model,
    }
    if app_pw:
        updates["GMAIL_APP_PASSWORD"] = app_pw.replace(" ", "")
    save_env(updates)
    load_env()
    print(ok(f"\nSaved to {ENV_FILE}"))

    # checks
    print(head("\nChecks:"))
    grqkey = os.environ.get("GROQ_API_KEY", "")
    if grqkey.startswith("gsk_"):
        print(ok("  Groq key format looks right (gsk_...)"))
    elif grqkey:
        print(warn("  Groq key has an unusual format - real test is option 3/4"))
    else:
        print(warn("  Groq key missing"))

    cv = cv_pdf_path()
    print((ok if cv.exists() else warn)(
        f"  CV PDF: {'found (' + cv.name + ')' if cv.exists() else 'NOT FOUND at ' + str(cv)}"))

    if os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD"):
        try:
            s = smtp_login(os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"])
            s.quit()
            print(ok("  Gmail SMTP login OK"))
        except Exception as e:  # noqa: BLE001
            print(err(f"  Gmail SMTP login FAILED: {e}"))
            print(warn("  -> enable 2-Step Verification, then create an App Password:"))
            print("     https://myaccount.google.com/apppasswords")
    else:
        print(warn("  Gmail not fully configured yet"))


def SENDER_default_gmail() -> str:
    return "yosrekhald5@gmail.com"


def action_import(state: dict) -> None:
    print(head("\n== Import contacts =="))
    path = ask("Path to .csv or .txt")
    if not path:
        return
    p = Path(path)
    if not p.exists():
        print(err(f"Not found: {p}"))
        return
    rows: list[dict] = []
    if p.suffix.lower() == ".csv":
        with p.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                em = (r.get("email") or r.get("Email") or "").strip().lower()
                if em:
                    rows.append({"email": em,
                                 "company": (r.get("company") or "").strip(),
                                 "notes": (r.get("notes") or "").strip()})
    else:
        for line in p.read_text(encoding="utf-8").splitlines():
            em = line.strip().lower()
            if em and not em.startswith("#"):
                rows.append({"email": em, "company": "", "notes": ""})

    added = skipped = bad = updated = 0
    for r in rows:
        if not EMAIL_RE.match(r["email"]):
            bad += 1
            continue
        ex = state["contacts"].get(r["email"])
        if ex:
            # fill in a company/notes the contact was missing. If the COMPANY
            # gets set, clear its research + draft so steps 3 and 4 redo it.
            company_added = bool(r["company"] and not ex.get("company"))
            if company_added:
                ex["company"] = r["company"]
            if r["notes"] and not ex.get("notes"):
                ex["notes"] = r["notes"]
            if company_added:
                ex["research"] = None
                ex["email"] = None
                ex["status"] = "new"
                ex["error"] = ""
                updated += 1
            else:
                skipped += 1
            continue
        state["contacts"][r["email"]] = {
            "company": r["company"], "notes": r["notes"],
            "research": None, "email": None,
            "status": "new", "sent_at": None, "error": "",
        }
        added += 1
    save_state(state)
    print(ok(f"Added {added}, updated {updated}")
          + f"  (skipped {skipped} unchanged, {bad} invalid)")
    if updated:
        print(warn(f"  {updated} contact(s) got a company name - their old research "
                   "and draft were cleared. Run step 3 then step 4 for them."))


def _need(key: str, label: str) -> str:
    val = os.environ.get(key, "")
    if not val:
        print(err(f"{label} is not set. Run menu option 1 (Setup) first."))
    return val


def _is_quota_error(e: Exception) -> bool:
    s = str(e)
    return ("429" in s or "RESOURCE_EXHAUSTED" in s or "rate_limit" in s.lower()
            or "quota" in s.lower())


def _is_bad_model_error(e: Exception) -> bool:
    s = str(e).lower()
    return "model" in s and any(k in s for k in (
        "not found", "does not exist", "decommission", "not_found",
        "invalid", "unavailable", "no longer"))


def _model_chain(primary: str) -> list[str]:
    return [primary] + [m for m in SETTINGS.get("fallback_models", []) if m != primary]


def _call_with_fallback(models: list[str], mi: int, call):
    """Run call(model); on a daily-limit or bad-model error roll to the next model
    and retry. Returns (result, mi). Raises if every model is exhausted."""
    while True:
        try:
            return call(models[mi]), mi
        except Exception as e:  # noqa: BLE001
            if (_is_quota_error(e) or _is_bad_model_error(e)) and mi + 1 < len(models):
                why = "daily limit hit" if _is_quota_error(e) else f"{models[mi]} unavailable"
                mi += 1
                print(warn(f"\n  {why} - switching to {models[mi]}"))
                time.sleep(3)
                continue
            raise


def _quota_help(model: str, done: int, total: int) -> None:
    print(warn(
        f"\n  Groq limit hit for {model} and every fallback model "
        f"({done}/{total} done this run - progress is saved).\n"
        "  This is the DAILY token cap; a short wait will NOT help - it resets\n"
        "  once a day (~02:00 Cairo / 00:00 UTC).\n"
        "  Options:\n"
        "   1) Come back tomorrow and run this step again - it resumes where it stopped.\n"
        "   2) Add more models to SETTINGS['fallback_models'] (each has its own\n"
        "      daily budget), then run again now.\n"
        "   3) Groq Dev Tier (pay-as-you-go) removes the daily cap - the whole\n"
        "      list costs a few cents:  https://console.groq.com/settings/billing\n"
        "  Usage / limits: https://console.groq.com/settings/limits"
    ))


def action_research(state: dict) -> None:
    print(head("\n== Research companies (scrape + Groq) =="))
    api = _need("GROQ_API_KEY", "GROQ_API_KEY")
    if not api:
        return
    model = os.environ.get("GROQ_MODEL") or SETTINGS["model"]
    todo = [(e, c_) for e, c_ in state["contacts"].items() if not c_.get("research")]

    # contacts already researched but weak: low confidence, an old result with no
    # site_status field, or a site that was blocked/errored (worth one more try).
    weak = [
        (e, c_) for e, c_ in state["contacts"].items()
        if c_.get("research") and (
            c_["research"].get("confidence") == "low"
            or "site_status" not in c_["research"]
            or c_["research"].get("site_status") in ("blocked", "error")
        )
    ]
    if not todo:
        if weak and ask(
            f"All researched. Re-run {len(weak)} weak/older result(s)? (y/N)", "n"
        ).lower().startswith("y"):
            for _e, c_ in weak:
                c_["research"] = None
            todo = weak
        else:
            print("Nothing to research - all contacts already done.")
            return
    only_new = ask(f"{len(todo)} to research. (a)ll or type a number for just the first N?", "a")
    if only_new.isdigit():
        todo = todo[: int(only_new)]

    models = _model_chain(model)
    mi = 0
    for i, (email, ct) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {email} ... ", end="", flush=True)
        try:
            prof, mi = _call_with_fallback(
                models, mi,
                lambda m: research_company(api, m, email, ct["company"], ct["notes"]),
            )
            ct["research"] = prof
            ct["status"] = "researched"
            ct["error"] = ""
            tag = prof["confidence"]
            if prof.get("site_status") not in ("ok", None):
                tag += f", site {prof['site_status']}"
            print(ok(f"{prof['company_name']} | {prof['industry']} ({tag})"))
        except Exception as e:  # noqa: BLE001
            ct["error"] = f"research: {e}"
            print(err(f"failed: {e}"))
            if _is_quota_error(e):
                _quota_help(models[mi], done=i - 1, total=len(todo))
                break
        save_state(state)
        time.sleep(4)  # stay under Groq's tokens-per-minute free limit
    print(ok("\nDone."))


def action_compose(state: dict) -> None:
    print(head("\n== Write emails (Groq) =="))
    api = _need("GROQ_API_KEY", "GROQ_API_KEY")
    if not api:
        return
    model = os.environ.get("GROQ_MODEL") or SETTINGS["model"]
    lang = SETTINGS["language"]
    todo = [(e, c_) for e, c_ in state["contacts"].items()
            if c_.get("research") and not c_.get("email")]

    if not todo:
        done = [(e, c_) for e, c_ in state["contacts"].items()
                if c_.get("research") and c_.get("email")]
        # emails to personal/free addresses that still carry an old website line
        stale = [
            (e, c_) for e, c_ in done
            if (c_.get("research") or {}).get("site_status") == "no_site"
            and re.search(r"your (web)?site|reach it|couldn'?t reach",
                          c_["email"]["body"], re.I)
        ]
        prompt = f"All {len(done)} already written. "
        if stale:
            prompt += f"(s) re-write {len(stale)} personal-email one(s), "
        prompt += "(a) re-write ALL, or (n) nothing?"
        choice = ask(prompt, "n").lower()
        if choice.startswith("s") and stale:
            target = stale
        elif choice.startswith("a"):
            target = done
        else:
            print("Nothing to write - research some contacts first, or all are done.")
            return
        for _e, c_ in target:
            c_["email"] = None
        todo = target
    print(f"{len(todo)} email(s) to write with {model}.")
    models = _model_chain(model)
    mi = 0
    for i, (email, ct) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {email} ... ", end="", flush=True)
        try:
            out, mi = _call_with_fallback(
                models, mi, lambda m: compose_email(api, m, ct["research"], lang)
            )
            ct["email"] = out
            ct["status"] = "composed"
            ct["error"] = ""
            print(ok(f'"{out["subject"]}"'))
        except Exception as e:  # noqa: BLE001
            ct["error"] = f"compose: {e}"
            print(err(f"failed: {e}"))
            if _is_quota_error(e):
                _quota_help(models[mi], done=i - 1, total=len(todo))
                break
            if "model" in str(e).lower() or "not_found" in str(e).lower():
                print(warn("  -> set a valid model: menu 1, or GROQ_MODEL in .env"))
                break
        save_state(state)
        time.sleep(4)  # stay under Groq's tokens-per-minute free limit
    print(ok("\nDone."))


def action_export_drafts(state: dict) -> None:
    DRAFTS_DIR.mkdir(exist_ok=True)
    for f in DRAFTS_DIR.glob("*.txt"):
        f.unlink()
    rows = [(e, ct) for e, ct in state["contacts"].items() if ct.get("email")]
    blank = []
    for i, (email, ct) in enumerate(rows, 1):
        r = ct["research"] or {}
        subj = clean_subject(ct["email"]["subject"])
        body = tidy_text(ct["email"]["body"])
        cname = r.get("company_name") or ""
        unidentified = (not cname) or cname.lower() in (
            email.split("@")[1].lower(), "unknown", "(unidentified)"
        )
        if unidentified or r.get("site_status") in ("down", "no_site", "blocked", "error"):
            blank.append(i)
        dom = email.split("@")[1].replace(".", "_")
        flag = ""
        if i in blank:
            flag = ("# >> CHECK THIS ONE: company not identified / site unreachable "
                    "- the email is generic\n")
        email_text = (
            f"# {cname or '(unidentified company)'} - {r.get('industry') or '-'}\n"
            f"{flag}"
            f"# ----------------------------------------------------------------\n\n"
            f"To: {email}\n"
            f"Subject: {subj}\n\n"
            f"{body}\n"
        )
        (DRAFTS_DIR / f"{i:02d}_{dom}.txt").write_text(email_text, encoding="utf-8")
    print(ok(f"Wrote {len(rows)} draft(s) to {DRAFTS_DIR}"))
    print(f"\n{'#':>3}  {'status':9}  {'company':28}  subject")
    print("-" * 88)
    for i, (email, ct) in enumerate(rows, 1):
        r = ct["research"] or {}
        mark = " *" if i in blank else "  "
        print(f"{i:>3}{mark} {ct['status']:9}  {str(r.get('company_name') or '(unidentified)')[:28]:28}  "
              f"{clean_subject(ct['email']['subject'])}")
    if blank:
        print(warn(f"\n  * {len(blank)} draft(s) flagged (company not identified or "
                   f"website unreachable): rows {', '.join(map(str, blank))}"
                   "\n  Read these closely - add the company name in contacts.csv and "
                   "re-import (menu 2) to redo them."))


def action_send(state: dict) -> None:
    print(head("\n== Send emails =="))
    gmail = _need("GMAIL_ADDRESS", "GMAIL_ADDRESS")
    app_pw = _need("GMAIL_APP_PASSWORD", "GMAIL_APP_PASSWORD")
    if not (gmail and app_pw):
        return

    cv_pdf = cv_pdf_path()
    if not cv_pdf.exists():
        if ask(warn(f"CV not found at {cv_pdf}. Send without attachment? (y/N)"), "n").lower() != "y":
            return

    queue = [(e, ct) for e, ct in state["contacts"].items()
             if ct.get("email") and ct["status"] == "composed"]
    already_sent = sum(1 for ct in state["contacts"].values() if ct["status"] == "sent")
    if not queue:
        print("Nothing queued. Write some emails first (option 4).")
        return

    cap = SETTINGS["daily_cap"]
    done_today = sent_today_count()
    room = max(0, cap - done_today)
    print(f"Queued: {len(queue)}   |   sent so far: {already_sent}   |   "
          f"today: {done_today}/{cap}")
    if room == 0:
        print(warn("Daily cap reached. Come back tomorrow or raise daily_cap."))
        return

    mode = ask("(d)ry-run or (s)end for real?", "d").lower()
    dry = not mode.startswith("s")
    want = ask(f"How many this run? (max {room})", str(room))
    limit = min(room, int(want)) if want.isdigit() else room
    queue = queue[:limit]

    review_batch = SETTINGS["review_batch"]
    min_d, max_d = SETTINGS["min_delay_seconds"], SETTINGS["max_delay_seconds"]
    bcc = [gmail] if SETTINGS["bcc_self"] else []

    server = None
    if not dry:
        try:
            server = smtp_login(gmail, app_pw)
        except Exception as e:  # noqa: BLE001
            print(err(f"SMTP login failed: {e}"))
            return

    auto = False
    sent_here = 0
    try:
        for i, (email, ct) in enumerate(queue, 1):
            subj = ct["email"]["subject"]
            body = ct["email"]["body"]
            in_review = (already_sent + sent_here) < review_batch and not auto

            if in_review:
                print(head(f"\n----- {i}/{len(queue)}  {email} -----"))
                r = ct["research"] or {}
                print(f"{r.get('company_name')} | {r.get('industry')} "
                      f"(confidence {r.get('confidence')})")
                print(f"Subject: {subj}\n")
                print(body)
                choice = ask("\n(Enter)=send  (s)kip  (A)uto-send the rest  (q)uit", "")
                if choice.lower() == "q":
                    break
                if choice.lower() == "s":
                    if not dry:
                        ct["status"] = "skipped"
                        save_state(state)
                    else:
                        print(warn("   [dry-run] would skip"))
                    continue
                if choice.lower() == "a":
                    auto = True
            else:
                print(f"[{i}/{len(queue)}] {email} - {subj[:50]}")

            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if dry:
                print(warn("   [dry-run] not sent"))
                continue

            try:
                msg = build_message(gmail, email, subj, body, cv_pdf)
                server.sendmail(gmail, [email, *bcc], msg.as_string())
                ct["status"] = "sent"
                ct["sent_at"] = stamp
                ct["error"] = ""
                sent_here += 1
                log_sent({"timestamp": stamp, "email": email,
                          "company": (ct["research"] or {}).get("company_name", ""),
                          "subject": subj, "status": "sent", "error": ""})
                print(ok("   sent"))
            except smtplib.SMTPException as e:
                ct["error"] = f"send: {e}"
                log_sent({"timestamp": stamp, "email": email,
                          "company": (ct["research"] or {}).get("company_name", ""),
                          "subject": subj, "status": "error", "error": str(e)})
                print(err(f"   FAILED: {e}"))
                if isinstance(e, smtplib.SMTPAuthenticationError):
                    print(err("   auth error - stopping"))
                    break
            save_state(state)

            if i < len(queue) and not dry:
                w = random.randint(min_d, max_d)
                print(f"   waiting {w}s ...")
                time.sleep(w)
    finally:
        if server:
            server.quit()
        save_state(state)

    print(ok(f"\nRun complete. Sent this run: {sent_here}. Log: {SENT_LOG}"))


def action_status(state: dict) -> None:
    counts: dict[str, int] = {}
    for ct in state["contacts"].values():
        counts[ct["status"]] = counts.get(ct["status"], 0) + 1
    print(head("\n== Status =="))
    print(f"Total contacts: {len(state['contacts'])}")
    for k in ("new", "researched", "composed", "sent", "skipped", "error"):
        if counts.get(k):
            print(f"  {k:11}: {counts[k]}")
    errs = [(e, ct["error"]) for e, ct in state["contacts"].items() if ct.get("error")]
    if errs:
        print(warn("\nErrors:"))
        for e, msg in errs[:15]:
            print(f"  {e}: {msg}")


def action_reset(state: dict) -> None:
    email = ask("Contact email to reset (clears its research + draft)").strip().lower()
    ct = state["contacts"].get(email)
    if not ct:
        print(err("Not found."))
        return
    ct.update({"research": None, "email": None, "status": "new",
               "sent_at": None, "error": ""})
    save_state(state)
    print(ok(f"Reset {email}"))


# --------------------------------------------------------------------------- #
#  Menu                                                                        #
# --------------------------------------------------------------------------- #
MENU = [
    ("Setup & check (API keys, Gmail, CV)", action_setup),
    ("Import contacts from a file", action_import),
    ("Research companies  (scrape site + Groq)", action_research),
    ("Write emails        (Groq)", action_compose),
    ("Export drafts to ./drafts and show table", action_export_drafts),
    ("Send emails", action_send),
    ("Status", action_status),
    ("Reset a contact", action_reset),
]


def main() -> None:
    load_env()
    state = load_state()
    print(head("\n  Saudi Jobs Outreach  -  single-file edition"))
    while True:
        n = len(state["contacts"])
        researched = sum(1 for x in state["contacts"].values() if x.get("research"))
        composed = sum(1 for x in state["contacts"].values() if x.get("email"))
        sent = sum(1 for x in state["contacts"].values() if x["status"] == "sent")
        print(head(f"\n[{n} contacts | {researched} researched | {composed} written | {sent} sent]"))
        for i, (label, _) in enumerate(MENU, 1):
            print(f"  {i}  {label}")
        print("  0  Quit")
        choice = ask("\nChoose", "0")
        if choice == "0":
            print("Bye.")
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(MENU)):
            print(err("Invalid choice."))
            continue
        try:
            MENU[int(choice) - 1][1](state)
        except KeyboardInterrupt:
            print(warn("\n(interrupted - back to menu)"))
        except SystemExit as e:
            print(err(str(e)))
        save_state(state)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBye.")

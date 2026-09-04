# Saudi Jobs Outreach

**A single-file Python tool that researches companies and writes genuinely personalized cold job-application emails — at scale, without sounding like a mail merge.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE) [![LLM: Groq](https://img.shields.io/badge/LLM-Groq-orange)](https://console.groq.com/)

Built to solve a real problem: applying to 60+ companies in Saudi Arabia without sending 60 copies of the same generic email — and without spending a full week doing it by hand.

---

## Table of contents

- [Why this exists](#why-this-exists)
- [How it works](#how-it-works)
- [Features](#features)
- [Safety & responsible-sending design](#safety--responsible-sending-design)
- [Tech stack](#tech-stack)
- [Quickstart](#quickstart)
- [Configuration](#configuration)
- [Usage walkthrough](#usage-walkthrough)
- [What broke, and what I learned building this](#what-broke-and-what-i-learned-building-this)
- [Roadmap](#roadmap)
- [Disclaimer](#disclaimer)
- [License](#license)

---

## Why this exists

Cold-emailing HR contacts works — but only if each email actually reads like it was written for *that* company. Writing 60 of those by hand is a full-time job in itself. Blasting one templated email to 60 inboxes is worse than not applying at all.

So the tool does what a careful applicant would do, just faster: open each company's website, figure out what they actually do, and write a short, honest, specific email — then send it like a human would, not like a script.

## How it works

```mermaid
flowchart LR
    A[contacts.csv<br/>HR emails] --> B[Import]
    B --> C["Research<br/>(scrape site + Groq)"]
    C --> D["Compose<br/>(Groq writes the email)"]
    D --> E[Export drafts<br/>for human review]
    E --> F["Send<br/>(Gmail SMTP)"]
    F -->|first 7 emails| G[Manual approval]
    F -->|rest| H[Rate-limited auto-send]
```

1. **Research** — the script visits the company's own website (no search API, no scraping-as-a-service), pulls the title, meta description, and visible text, then asks an LLM to extract the industry, what the company actually does, and 1–3 *true* details worth referencing in an email.
2. **Compose** — a second LLM call writes the email: a proper greeting, a specific opening tied to that company, 2–3 relevant points from the candidate's real CV (never invented), and a professional close. Every email is structurally consistent but never textually identical.
3. **Review** — every draft is exported to `./drafts/*.txt` for a full read before anything goes out.
4. **Send** — the first batch (configurable, default 7) is shown one-by-one for explicit approval. After that, sending continues automatically with randomized delays and a hard daily cap.

Everything is resumable: kill the process at any point and re-run it — it picks up exactly where it left off, with zero duplicate sends.

## Features

- 🔍 **Real research, not guesses** — reads each company's actual website instead of hallucinating from the domain name.
- ✍️ **Personalized, not templated** — every email is generated fresh, grounded only in facts the model actually found (a strict anti-hallucination system prompt enforces this).
- 🧠 **Automatic model fallback** — if a Groq model hits its free-tier daily token cap mid-run, the tool transparently rolls to the next model in the chain and keeps going.
- 💾 **Crash-safe state** — atomic writes plus an automatic `.bak` snapshot mean a bad run can't wipe your progress.
- 👀 **Human-in-the-loop by default** — the first N sends require your explicit sign-off before the tool trusts itself to go fully automatic.
- 📎 **CV auto-attached** — every email ships with the candidate's PDF resume attached.
- 🧹 **Self-cleaning output** — strips the smart quotes / non-breaking hyphens LLMs love to sneak into subject lines, and guards against any research metadata (confidence scores, site status) leaking into the actual email.
- 🗂️ **One file** — the whole pipeline is a single, readable Python script. No framework, no database, no service to deploy.

## Safety & responsible-sending design

This was designed to be used carefully, not as a spam cannon:

| Safeguard | What it does |
|---|---|
| **Manual review batch** | The first 7 emails are shown in full and require explicit approval before sending. |
| **Daily send cap** | Hard-capped (default 25/day) to stay well within Gmail's sending norms. |
| **Randomized delay** | 90–240s between sends — no bursty, bot-like sending pattern. |
| **Dry-run mode** | Simulates an entire send run — company, subject, order — with nothing actually sent. |
| **BCC-to-self** | A copy of every sent email lands in your own inbox automatically. |
| **No fabrication** | The writing prompt is restricted to facts present in the candidate's CV and the scraped company page — it cannot invent projects, clients, or metrics. |
| **Resumable, not repeatable** | A sent-log keyed by email address means re-running the tool never double-sends. |

## Tech stack

- **Python 3.10+** (standard library: `smtplib`, `email`, `csv`, `json`, `argparse`-free interactive CLI)
- **[Groq](https://groq.com/)** — LLM inference (company-profile extraction + email writing), chosen for its generous free tier
- **[`requests`](https://docs.python-requests.org/) + [`BeautifulSoup`](https://www.crummy.com/software/BeautifulSoup/)** — lightweight, dependency-light website scraping
- **Gmail SMTP (SSL)** — sending, via an App Password (no OAuth complexity for a personal-use tool)

## Quickstart

```bash
git clone https://github.com/yosrekh/saudi-jobs-outreach.git
cd saudi-jobs-outreach
python -m pip install -r requirements.txt
cp .env.example .env      # then fill in your own keys — see below
python saudi_outreach.py
```

## Configuration

All secrets live in `.env` (never committed):

| Variable | Where to get it |
|---|---|
| `GROQ_API_KEY` | [console.groq.com/keys](https://console.groq.com/keys) — free |
| `GROQ_MODEL` | e.g. `llama-3.3-70b-versatile` (default) — see [Groq's model list](https://console.groq.com/docs/models) |
| `GMAIL_ADDRESS` | your sending address |
| `GMAIL_APP_PASSWORD` | [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) — requires 2-Step Verification enabled first |

Everything else (sender name/title, CV path, send delays, daily cap, review batch size, fallback model chain) is a plain Python dict at the top of `saudi_outreach.py` — no separate config format to learn.

Your real contact list (`contacts.csv`) and CV are **not** part of this repo — see `contacts.example.csv` for the expected format and provide your own locally.

## Usage walkthrough

Running `python saudi_outreach.py` opens an interactive menu:

```
1  Setup & check        — validates API keys, Gmail login, CV file
2  Import contacts      — from a .csv (email[,company,notes]) or .txt (one email/line)
3  Research companies   — scrapes each site, extracts a company profile via Groq
4  Write emails         — Groq drafts a tailored subject + body per contact
5  Export drafts        — writes ./drafts/*.txt for a full read-through
6  Send emails          — dry-run or live, manual review batch, then auto
7  Status                — progress counters
8  Reset a contact       — clears one contact's research/draft to redo it
```

State is tracked per-contact (`new → researched → composed → sent`), so any step can be safely re-run — the tool only processes contacts that still need that step.

## What broke, and what I learned building this

This went through three LLM providers before landing on the current design:

1. **Started with Claude** — great output quality, but the API bills separately from a Claude Pro subscription, which didn't fit a "build a free personal tool" budget.
2. **Moved to Gemini with Google Search grounding** — free, and search grounding gave genuinely good company research. Hit a wall at company #16: the free tier caps out at **20 requests/day per model**, not per minute — a 5-minute wait does nothing for a daily quota.
3. **Landed on Groq** — a much more workable free tier, but each *model* on Groq has its own separate daily *token* budget, and a long run can still exhaust one mid-batch. Fixed it with an automatic fallback chain: when the active model's daily budget is spent, the tool rolls to the next strongest model and keeps going without stopping the run.

Along the way I also had to fix real correctness bugs, not just infrastructure ones:

- The model would occasionally invent achievements that weren't in the CV (a fabricated "22% increase in bookings" for a hospital client that never existed). Fixed with an explicit constraint: the writer may only cite facts and metrics that literally appear in the source CV.
- Early drafts said *"I tried to visit your website but it was unreachable"* to contacts using personal Gmail addresses — who never had a company website to begin with. Fixed by distinguishing "no site" (personal email) from "site is down" (real domain, unreachable) at the research stage, since only the second case should trigger that line.
- Research metadata (`confidence: medium`, `site: ok`) was leaking into review files in a way that read as if it were part of the email — moved it to a clearly separated, obviously-not-part-of-the-email comment block.

## Roadmap

- [ ] Optional real web-search grounding (Tavily/Brave) layered on top of site scraping, for companies with thin websites
- [ ] Reply-tracking (IMAP scan for responses, auto-mark contacts as "replied")
- [ ] Multi-language subject/body A/B variants

## Disclaimer

Built for **personal, low-volume, opt-in-adjacent job outreach** — not bulk marketing. It defaults to conservative sending limits on purpose. If you adapt this, keep the safeguards, respect recipients' time, and follow your local anti-spam regulations.

## License

[MIT](LICENSE) — © 2026 Yousry Khaled Mahmoud

---

Built by **[Yousry Khaled Mahmoud](https://youssry.com)** — Full-Stack Developer (Laravel · React · WordPress) — [GitHub](https://github.com/yosrekh) · [LinkedIn](https://www.linkedin.com/in/yosrekh)

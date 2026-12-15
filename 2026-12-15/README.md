# 15 December 2026

Given away on the AI in Action call, Tuesday 15 December 2026: the year in review, what was built this week, and
the lowest-hanging automation for each department. Root of the repo: [../README.md](../README.md). Licence: MIT,
see [../LICENSE](../LICENSE).

Everything here runs on your own computer with made-up data first. Nothing sends, posts, calls or pays until you
approve it, and every key is read from an environment variable your password manager fills in.

## The packs

### `01-outbound-bot/`
The LinkedIn outbound machine from the call, as a template you set up yourself. A queue you approve person by
person, scheduled runs that send only what you approved inside daily and weekly caps, follow-ups after someone
accepts, reply drafts you send, a weekly renewal sweep and a watcher that reads every run. `outbound.py` keeps the
rules and the memory (standard library Python, no network). Read its "Read this first" before you start.

### `02-call-bridge/`
Speed to lead with no AI voice: a lead fills in your form, your phone rings, you hear their name, press 1 and you
are talking to them. Twilio plus one small Python server or one Twilio Function. Runs offline first.

### `03-signal-scraping/`
Find people who publicly engage with a competitor's LinkedIn posts, drop everyone you should not contact, sort the
rest with a cheap classifier and get a short review queue with drafts. A spend plan before any scrape, a person
approves every recipient, and a full offline dry run on fictional people.

### `04-always-on-routines/`
Two routines for an agent on a schedule: a day board that ticks off your goals from your agents' logs, and a loop that
fixes one bug at a time on a local branch.

### `05-department-skills/`
The afternoon builds by department, with four ready-made skills on made-up files: supplier orders, overdue chasing,
policy lookup and a weekly one-page snapshot. Its README maps every department to the pack in this repository that
covers it.

### `06-security-watch-bot/`
A read-only security watch for any agent that runs on a schedule (Grok Bot, Codex, Claude Code). It looks around the
workspace it runs in, asks you seven questions, then sets up routines for phishing in your inbox, accounts and access,
your domain and website, leaked keys in code, advisories and breaches, and the agents themselves. It tells you once
per new problem, once when it is fixed, and never fixes anything itself. Dry run on a made-up business included.

### `07-verification-loop/`
How to check work properly before anyone relies on it: fresh checkers who never saw your conclusion, blind readers
looking for what is missing, rounds until a whole round finds nothing new, three ways to confirm anything you report,
and an attacker last.

### `most-valuable-repos.md`
The most valuable repos of the year: five open-source projects, one line each on what they do and how a business
uses them.

## Install

`01`, `02`, `03`, `06`, `07` and the four skills in `05` install with the `ai-in-action` plugin (update it from the
plugin menu).
The routines in `04` are files you copy into the folder your scheduled agent reads.

## How this drop was checked

Every file passed `2026-11-17/01-agent-loops/release-gate.py` with a private word list, a secret scan and a
personal-data scan by a fresh reader. The bot, the bridge, the scraper and the security watch each pass their own offline tests, and each was attacked by fresh red-team
reviewers; the blockers they found were fixed before release. Treat them as templates to test on your own setup.

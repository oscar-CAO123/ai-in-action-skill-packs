---
name: outbound-bot
description: Set up and run your own LinkedIn outbound bot. A queue you approve, scheduled runs that send only what you approved inside daily and weekly caps, follow-ups after someone accepts, reply drafts for you, and a watcher that reads every run. Triggers "set up my outbound bot", "run the invite cycle", "who is due a follow-up". Do NOT use to source people, scrape LinkedIn, send without approval or get around a LinkedIn limit.
---

# Outbound bot

The machine shown on the 15 December call, rebuilt so you can run it on your own computer with your own list.
Your agent drives the browser. `outbound.py` holds the rules and the memory: who is approved, what was sent,
the caps, opt-outs and the follow-up clock. The agent asks it before every action and tells it after.

## Read this first

- LinkedIn's User Agreement does not allow bots or automated activity on the site. Accounts that automate can be
  restricted or banned. This template keeps a person approving every message and keeps volume low, which lowers the
  risk; it does not remove it. The account and the risk are yours.
- Every message is a commercial message. Say who you are, honour any "stop" at once (`optout`), and keep the list to
  people your business would sensibly contact.
- Start small: one campaign, 10 people, a week of watching every run by hand. Then schedule it.

## The one rule

Nothing goes out that you did not approve, word for word, for that person. Three approvals, all typed by you with
your owner PIN (`python3 outbound.py set-pin` once, 10 characters or more; five wrong tries lock it for an hour; never give it to
the agent):

1. `approve-campaign ID`: the invitation note and the follow-ups.
2. `approve-people ID`: every queued person with their own rendered note.
3. `approve-followups`: each follow-up the moment it is due.

Before each click the agent runs `check-note` or `check-followup` on what is actually in the message box; anything
but "ok" is not sent, and a send cannot be recorded without a passing check in the last 10 minutes. The check trusts
what the agent reads back from the page, so it catches a wrong or edited message, not an agent that lies about it. The PIN stops a scheduled agent approving its own work, by accident or because a web page told it
to. It cannot stop an agent with free run of your computer from editing the database, so in your agent's settings deny
it `approve-*`, `set-pin` and any direct access to the state folder. Run `set-pin` yourself before anything else: if
it asks for an old PIN the first time you run it, someone else set one, so delete the state folder and start again. A rule in a file can be ignored. A permission the
agent does not have cannot be used.

## Set up (about an hour)

1. **One computer, one browser.** Use a computer that stays on (an old laptop or a mini PC is fine) and one browser
   profile signed in to your LinkedIn by you. Never give the agent your password. LinkedIn sees one place, every day.
2. **The agent.** Any agent that can drive a browser: Codex with computer use, Claude Code with Claude in Chrome, or
   similar. The click-by-click procedure is in `2026-08-18/linkedin-outreach/` in this repository: reuse it.
3. **Python 3.** Nothing to install. State lives in `~/outbound-bot-state` (set `OUTBOUND_HOME` to move it). It holds
   names and URLs: keep it out of any repository and back it up. The owner PIN belongs to that folder: pointing
   `OUTBOUND_HOME` somewhere else starts a new database that needs its own PIN. If `set-pin` ever reports a database
   with people but no PIN, stop and find out why before you use `--first-run`.
4. **Check it works:** `python3 -m unittest -v test_outbound` (fictional people, no network).
5. **Your list.** A CSV with `url,first_name,name,company,detail` where `detail` is one true, specific thing about
   them (a post, a job ad, a project). Write it yourself or bring it from your CRM or the signal-scraping pack
   (`../03-signal-scraping/`). `example/prospects.csv` shows the shape.
6. **Your words.** Copy `example/note.txt` and `example/followups.txt` (follow-ups separated by a line holding `---`).
   Placeholders: `{first_name}`, `{name}`, `{company}`, `{detail}`. A note over the limit, or with a placeholder left
   unfilled, is never sent. Run your copy through `2026-09-01/06-stop-the-slop/` first.
7. **Load and approve:**
   `python3 outbound.py campaign-add --name "Spring" --note my-note.txt --followups my-followups.txt`
   `python3 outbound.py import my-list.csv --campaign 1`
   `python3 outbound.py set-pin`, then `python3 outbound.py approve-campaign 1` and `python3 outbound.py approve-people 1`
8. **Caps.** Defaults: 10 a run (any 2 hours), 20 a day, 80 a week, notes up to 200 characters. To lower them, put
   any of `per_run`, `per_day`, `per_week`, `note_max_chars`, `followup_gaps_hours`, `withdraw_after_days`,
   `reinvite_after_days` in `settings.json` in the state folder. Hard ceilings in the code (20 a run, 40 a day, 100 a
   week, follow-ups at least 6 hours apart) cannot be raised from settings. People reserved by a run and possibly-sent
   invitations count against the caps. LinkedIn does not publish its limits and they differ by account: go lower if
   you have ever had a warning.
   Follow-ups are capped too: 20 a day by default (`followups_per_day`, never above 40).
9. **Run each routine by hand once and watch it.** Then schedule them (Codex automations, cron, launchd or Task
   Scheduler), each with its prompt file from `routines/`.

## The routines

| File | When | What it does |
|---|---|---|
| `routines/invite-cycle.md` | Weekdays, 2 or 3 times a day | Sends today's approved invitations inside the caps |
| `routines/follow-ups.md` | Twice a day | Records who accepted, sends follow-ups you approved |
| `routines/replies.md` | Every 2 hours, working hours | Drafts a reply to every new message for you to send |
| `routines/renewals.md` | Once a week | Lists invitations pending over 14 days and withdraws the ones you approve; lists who may be asked once more |
| `routines/watcher.md` | Every 4 hours | Reads the other routines' reports and proposes fixes. Changes nothing |

Renewals list old pending invitations and withdraw only the ones you say yes to in that run.

## Stops (any routine, any time)

A LinkedIn warning, an invitation limit, a CAPTCHA, a checkpoint or a sign-in page: stop at once, run
`python3 outbound.py pause --until <when LinkedIn says, or 7 days> --reason "<what it showed>"` (30 days at most), and tell you.
Never try to get past one. One odd profile (wrong name, no Connect button, a note that does not match) is skipped
with `mark URL failed --reason ...`; the run carries on.

## Check it

- `python3 outbound.py report`: counts today and this week, any pause, anyone to check by hand.
- Each routine ends with a short report: sent, skipped with reasons, held, stopped. Read them for the first week.

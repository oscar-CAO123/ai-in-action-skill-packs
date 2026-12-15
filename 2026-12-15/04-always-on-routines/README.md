# Always-on routines

Two routines shown on the 15 December call, as prompt files for any agent that can run on a schedule
(Codex automations, Claude Code with cron or launchd, Grok Bot, n8n with an AI step).

| File | Runs | Writes |
|---|---|---|
| `day-board.md` | Morning, then every 20 minutes | One file: today's board |
| `fix-one-bug-loop.md` | Every 2 hours or nightly | A local branch, then a message to you |

The security watch from the call is its own pack, `../06-security-watch-bot/`, and the audit that repeats until a round
finds nothing new is `../07-verification-loop/`.

Put the file in the folder your agent reads, create the files it lists under "What it reads", run it once by hand
and watch it, then schedule it. An always-on computer (a mini PC or an old laptop) is the simplest home.

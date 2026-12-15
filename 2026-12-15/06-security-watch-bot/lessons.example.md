# Security lessons and the check that now watches each

One line per thing that went wrong, and where the watch re-tests it. Made-up examples: replace them with your own.

| # | What happened (date) | Watched by |
|---|---|---|
| 1 | A supplier's "new bank details" email was nearly paid (March) | inbox-phishing: any bank detail change is high |
| 2 | A payment key was pasted into the website code (May) | code-and-secrets: secret-shaped lines in every repo |
| 3 | A former staff member still had the shared mailbox (July) | accounts-and-access: users compared with people.md |
| 4 | The booking site's certificate expired on a Saturday (August) | domain-and-website: certificate under 14 days |
| 5 | A new plugin asked for full mailbox access (October) | agent-hygiene: new connections and their access |

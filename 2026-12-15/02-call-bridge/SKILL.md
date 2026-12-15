---
name: call-bridge
description: Speed to lead without an AI voice. When a lead fills in your form, your phone rings, you hear their name, press 1 and you are talking to them within a minute. Twilio plus one small Python server or one Twilio Function. Triggers "call bridge", "speed to lead", "ring me when a lead comes in". Offline demo first; a real call only to your own phones until you trust it.
---

# Call bridge

Most leads go cold because nobody calls for hours. This rings you, the owner, the moment the form lands:
"Sam Sample just sent their details. Press 1 to call them now." Press 1 and Twilio dials the lead and joins you.
Any other key, or no answer, and the lead is kept for later. No AI voice, no script to write.

## Try it offline (no account, no keys, nothing dials)

```
python3 fake_lead.py
python3 -m unittest -v test_lead_bridge test_go_live_once
node twilio-function/press1.test.js
```

`fake_lead.py` plays the whole thing on your computer: the form posts, the bridge "rings" you (recorded, not
dialled), you press 1, and it shows the Dial it would make.

To see the form a lead fills in: `BRIDGE_ENABLED=1 python3 lead_bridge.py`, then open `http://127.0.0.1:8081/`.
The page says "Offline demo: nothing dials" until you turn live calls on. It answers only on this computer.

## What you need for real

- A Twilio account and one Twilio number that can make calls in your country. Use a sub-account with a spend limit.
- Your mobile (the owner phone) and a second phone of your own for the first test.
- Your lead form able to send a webhook (most form tools, Zapier or Make can), or the Twilio Function route below.
- Cost, Australia (Twilio's price page, late 2026; check it before you start): an Australian number has a monthly fee and needs
  an address on file, and calls to Australian mobiles are about $0.075 a minute for each side. A bridged call has
  two sides (you and the lead), so a two-minute test is about $0.30 to $0.40. The Function is free for the first
  10,000 runs a month. Set a spend limit on the account.

## Set it up in one run (recommended)

If an agent is doing this for you: it runs the offline steps freely, but never runs `go_live_once.py`,
`live_test_call.py` or anything with `BRIDGE_LIVE=1` until you have said yes to that exact call, with the two phone
numbers and the cost in front of you. Each one places a real, paid call.

`go_live_once.py` does the Twilio side for you and stops at the first problem:
1. checks the account is active and the number is yours,
2. creates the Function service, sets `TWILIO_NUMBER` and deploys `press1.js` as Protected (a rerun reuses it),
3. places one test call to your own phones, then prints each side's status, seconds and price.

```
BRIDGE_LIVE=1 OWNER_PHONE=<your mobile> LEAD_PHONE=<your second phone> python3 go_live_once.py --yes
```

With `--form` instead of `LEAD_PHONE`, it opens the web form once so you can fill it in yourself and get the call.
If a call does not come through, `python3 diag_alerts.py` prints Twilio's alerts from the last hour and the
Function's path and visibility (read-only, never a key).

## Two ways to run it day to day

1. **No tunnel (recommended).** Nothing on your computer is open to the internet.
   - In the Twilio console create a Service, add a Function at `/press1` with `twilio-function/press1.js`, set its
     visibility to Protected (only signed Twilio requests get in), add the environment variable `TWILIO_NUMBER`, deploy.
   - Set `PRESS1_URL` to that Function's address. The owner call carries its own instructions and pressing 1 goes
     straight to the Function.
2. **Your own server.** Run `python3 lead_bridge.py` somewhere Twilio can reach (a small server, or a tunnel), set
   `PUBLIC_URL`, and point your form at `PUBLIC_URL/lead/FORM_KEY`.

## The first real call (your own phones only)

1. Fill in `.env.example`'s names from your password manager into the environment. Never write the token into a file.
2. Run `go_live_once.py` as above, or, with the Function already deployed and `PRESS1_URL` set:
   `BRIDGE_LIVE=1 LEAD_PHONE=<your second phone> python3 live_test_call.py --yes`
3. Your phone rings with "Test Lead just sent their details". Press 1; your second phone rings.
4. Afterwards set `BRIDGE_LIVE=0` again until you connect the real form.

## Built-in guardrails
- Known limits: in the Twilio Function route the lead's number travels in the press-1 link, so Twilio's call logs keep it (set your Twilio log retention to suit). A bridged call can run up to 30 minutes, so set a spending limit on the Twilio account.

- Off unless `BRIDGE_ENABLED=1`, and nothing dials unless `BRIDGE_LIVE=1`.
- Secret webhook paths, Twilio's request signature checked on every call step, Twilio account check, one bridge per
  lead, names cleaned before they are spoken.
- At most 5 owner calls an hour (`MAX_LEADS`) and 20 a day (`MAX_LEADS_DAY`); a restart resets both counts, and the same number submitted again within 10 minutes rings you once.
- The demo form answers only on this computer (`http://127.0.0.1:8081/`) and switches off when `PUBLIC_URL` is set.
- Australian numbers only (change `au_phone` in `lead_bridge.py` for another country). The Function refuses any
  other number and any key but 1.
- Logs show the route only, never a name, number or key.

## Rules

- Only call people who asked to be contacted (they filled in your form). Honour "do not call" at once.
- Calls may be recorded only if you tell people and your state's law allows it; this template records nothing.

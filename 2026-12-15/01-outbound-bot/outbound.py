#!/usr/bin/env python3
"""The outbound bot's memory and its rules, in one file. Standard library only, no network, no keys.

Your agent (Codex, Claude Code, any agent that can drive a browser) does the clicking on LinkedIn.
This file decides who it may click for, and remembers what happened. The agent never decides that.

    python3 outbound.py <command> [options]        (state lives in OUTBOUND_HOME, default ~/outbound-bot-state)

Owner commands (a person at a keyboard, with the owner PIN; agents never run these):
    set-pin [--first-run]                                     choose the owner PIN (once; asks for the old one to change it)
                                                              The PIN belongs to the state folder: OUTBOUND_HOME moves
                                                              the database, and a new folder needs its own PIN
    campaign-add --name NAME --note FILE [--followups FILE]   add a campaign with its note and follow-ups
    approve-campaign ID                                       read the note and follow-ups, approve with the PIN
    approve-people ID                                         read every queued person and note, approve with the PIN
    approve-followups                                         read every follow-up due now, approve with the PIN
Agent commands (safe to schedule):
    import CSV --campaign ID          add prospects (url, first_name, name, company, detail); skips repeats
    batch                             this run's invitations: approved people only, inside every cap; reserves them
    check-note URL --text-file F      the click-time check: is this exactly the approved note for a reserved person?
                                      (or --text TEXT). Sent and uncertain marks need a pass in the last 10 minutes
    mark URL STATUS [--reason R]      sent | no_connect | already_connected | failed | uncertain
    pause --until DATE --reason R     LinkedIn showed a limit, warning, CAPTCHA or sign-in: stop everything
    accepted URL [URL ...]            they accepted: start the follow-up clock
    replied URL [URL ...]             they replied: follow-ups stop, the reply goes to you
    optout URL [URL ...]              never contact again, in any campaign
    followups                         follow-ups that are due and approved
    check-followup URL --text-file F  the click-time check for a follow-up; followup-sent needs a pass in the last 10 minutes
    followup-sent URL                 record one follow-up as sent
    renewals                          old pending invites to withdraw, and who may be invited once more
    withdrawn URL                     record a withdrawal
    requeue URL                       after the wait, put a withdrawn person back for your approval (once only)
    resolve-hold ID_URL NAME_URL      owner: match an opt-out or reply that came as a member-ID link (outreach waits)
    report                            counts for today, this week, and anyone held

What the PIN does and does not do: it stops a scheduled agent approving its own work, by accident or because a web
page told it to. It cannot stop an agent you have given free run of your computer from editing the database. Deny
your agent the owner commands and any direct access to outbound.db in its permission settings.
"""
import argparse
import csv
import getpass
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import unicodedata
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULTS = {
    "per_run": 10,          # invitations in any 2-hour window (one scheduled run)
    "per_day": 20,          # invitations in one calendar day on this computer's clock
    "per_week": 80,         # invitations in the last 7 days (LinkedIn does not publish its limit; stay well under it)
    "followups_per_day": 20,  # follow-up messages in one calendar day
    "note_max_chars": 200,  # LinkedIn's note limit is 200 or 300 characters depending on the account
    "followup_gaps_hours": [6, 48, 72],  # after acceptance, then after each follow-up
    "withdraw_after_days": 14,
    "reinvite_after_days": 21,
}
CEILING = {"per_run": 20, "per_day": 40, "per_week": 100, "note_max_chars": 300, "followups_per_day": 40}  # settings.json can never go above
FLOOR = {"withdraw_after_days": 7, "reinvite_after_days": 21}
MIN_GAP_HOURS = 6
RUN_WINDOW = timedelta(hours=2)
LEASE_LIMIT = timedelta(hours=6)  # a reserved person not marked within this goes to "check by hand", never back out
STATUSES = {"sent", "no_connect", "already_connected", "failed", "uncertain"}
HOME = Path(os.environ.get("OUTBOUND_HOME", "~/outbound-bot-state")).expanduser()
INVISIBLE = {"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"}
BLANK_LOOKING = set("\u3164\u115f\u1160\uffa0\u2800\u034f\u17b4\u17b5\u180b\u180c\u180d\u180e\u180f") | \
    {chr(c) for c in range(0xFE00, 0xFE10)} | {chr(c) for c in range(0xE0100, 0xE01F0)}  # print as nothing


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if s else None


def settings():
    """DEFAULTS, changed by settings.json in the state folder, held inside CEILING and FLOOR. Bad values stop the run."""
    out = dict(DEFAULTS)
    path = HOME / "settings.json"
    if path.is_file():
        try:
            given = json.loads(path.read_text())
        except ValueError:
            sys.exit("refused: settings.json is not valid JSON")
        for k, v in given.items():
            if k not in DEFAULTS:
                continue
            if k == "followup_gaps_hours":
                if not isinstance(v, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
                    sys.exit("refused: followup_gaps_hours must be a list of hours")
                out[k] = [max(float(x), MIN_GAP_HOURS) for x in v][:3]
            elif isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                out[k] = min(v, CEILING.get(k, v))
                out[k] = max(out[k], FLOOR.get(k, 0))
            else:
                sys.exit(f"refused: {k} in settings.json must be a number of 0 or more")
    return out


def url_key(url, allow_ids=False):
    """One person, one key: any LinkedIn host, percent-decoded, lower-cased, without query or trailing slash.
    A slug with anything but letters, digits, - _ . is refused. Member-ID links (/in/ACoAA...) are refused for import,
    because the same person also has a name link and the two cannot be matched here; opt-outs accept them."""
    u = unicodedata.normalize("NFKC", urllib.parse.unquote(str(url or "").strip()))
    m = re.match(r"(?i)^https?://([a-z0-9-]+\.)?linkedin\.com/in/([^/?#]+)/?(?:[?#].*)?$", u)
    if not m:
        return None
    slug = m.group(2)
    if not slug or not all(unicodedata.category(c)[0] in "LN" or c in "-_." for c in slug):
        return None
    if re.match(r"^AC[a-zA-Z]AA", slug) and not allow_ids:
        return None
    return f"linkedin.com/in/{slug.lower()}"


def visible(value):
    """Outside text going into a message: invisible and control characters removed, spacing tidied."""
    v = unicodedata.normalize("NFKC", str(value or ""))
    v = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in v
                if unicodedata.category(c) not in INVISIBLE - {"Cc", "Zl", "Zp"} and c not in BLANK_LOOKING)
    return re.sub(r"[ \t]+", " ", v).strip()


def hidden_chars(text):
    """True if the text holds anything a person cannot see (control characters other than line breaks and tabs,
    format characters, private-use or unassigned code points)."""
    return any((unicodedata.category(c) in INVISIBLE and c not in "\n\t\r") or c in BLANK_LOOKING for c in str(text or ""))


def norm(text):
    """Text as LinkedIn shows it back: curly quotes straight and spacing collapsed. Nothing else is forgiven."""
    t = str(text or "").translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'})
    return re.sub(r"[ \t\r\n]+", " ", t).strip()


def digest(text):
    return hashlib.sha256(norm(text).encode()).hexdigest()


def render(template, row):
    """Fill the placeholders. A placeholder with nothing to put in it means no message at all."""
    out = template
    for field in ("first_name", "name", "company", "detail"):
        token = "{" + field + "}"
        if token in out:
            value = visible(row.get(field))
            if not any(unicodedata.category(c)[0] in "LN" for c in value) or "{" in value or "}" in value:
                return None
            out = out.replace(token, value)
    return out if "{" not in out and "}" not in out else None


def db():
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(HOME / "outbound.db", isolation_level=None)
    con.row_factory = sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS campaigns (id INTEGER PRIMARY KEY, name TEXT, note TEXT, followups TEXT,
        approved_hash TEXT, approved_at TEXT, status TEXT DEFAULT 'active');
    CREATE TABLE IF NOT EXISTS people (key TEXT PRIMARY KEY, url TEXT, first_name TEXT, name TEXT, company TEXT,
        detail TEXT, campaign INTEGER, note TEXT, status TEXT, approved_hash TEXT, approved_at TEXT, leased_at TEXT,
        invited_at TEXT, accepted_at TEXT, replied_at TEXT, withdrawn_at TEXT, reinvited INTEGER DEFAULT 0,
        stage INTEGER DEFAULT 0, last_sent_at TEXT, followup_ok TEXT, reason TEXT, checked TEXT);
    CREATE TABLE IF NOT EXISTS optouts (key TEXT PRIMARY KEY, at TEXT);
    CREATE TABLE IF NOT EXISTS holds (url TEXT PRIMARY KEY, kind TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS events (at TEXT, key TEXT, kind TEXT, detail TEXT);
    CREATE TABLE IF NOT EXISTS pause (id INTEGER PRIMARY KEY CHECK (id = 1), until TEXT, reason TEXT);
    CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY CHECK (id = 1), salt TEXT, pin_hash TEXT,
        fails INTEGER DEFAULT 0, locked_until TEXT);
    """)
    return con


def log(con, key, kind, detail=""):
    con.execute("INSERT INTO events VALUES (?,?,?,?)", (iso(now()), key, kind, detail))


def base_key(key):
    """The profile without a renamed suffix (linkedin.com/in/jane-doe-1a2b3c4d -> linkedin.com/in/jane-doe)."""
    m = re.match(r"^(linkedin\.com/in/.+?)-(?=[a-z0-9]*\d)[a-z0-9]{4,}$", key or "")
    return m.group(1) if m else key


def same_person(a, b):
    """Two profile keys that may be one person: equal, one a renamed version of the other, or equal once renamed
    suffixes are removed. Errs towards a match, so an opt-out is never missed."""
    return a == b or a.startswith(b + "-") or b.startswith(a + "-") or base_key(a) == base_key(b)


def opted(con, key):
    if not key:
        return False
    if con.execute("SELECT 1 FROM optouts WHERE key = ?", (key,)).fetchone():
        return True
    return any(same_person(key, r["key"]) for r in con.execute("SELECT key FROM optouts"))


# ------------------------------------------------------------------ the owner gate

def ask(prompt, secret=False):
    """A person at a keyboard. Tests replace this function; nothing outside Python can."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit("refused: owner commands need a person at the keyboard. Agents never approve.")
    return getpass.getpass(prompt) if secret else input(prompt)


def pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


def check_pin(con):
    row = con.execute("SELECT * FROM owner WHERE id = 1").fetchone()
    if not row:
        sys.exit("refused: set the owner PIN first: python3 outbound.py set-pin")
    if row["locked_until"] and parse(row["locked_until"]) > now():
        sys.exit(f"refused: locked after wrong PINs until {row['locked_until']}")
    if not hmac.compare_digest(pin_hash(ask("Owner PIN: ", secret=True), row["salt"]), row["pin_hash"]):
        fails = (row["fails"] or 0) + 1
        con.execute("UPDATE owner SET fails = ?, locked_until = ? WHERE id = 1",
                    (fails, iso(now() + timedelta(hours=1)) if fails >= 5 else None))
        sys.exit("refused: wrong PIN" + (" (locked for an hour)" if fails >= 5 else ""))
    con.execute("UPDATE owner SET fails = 0, locked_until = NULL WHERE id = 1")


def owner_approves(con, what):
    if ask(f"\nType yes to approve {what}: ").strip().lower() != "yes":
        return False
    check_pin(con)
    return True


def set_pin(con, a):
    if con.execute("SELECT 1 FROM owner WHERE id = 1").fetchone():
        check_pin(con)
    elif con.execute("SELECT 1 FROM people UNION SELECT 1 FROM events UNION SELECT 1 FROM campaigns LIMIT 1").fetchone():
        if not a.first_run:
            sys.exit("refused: this database already has campaigns, people or history but no PIN. If you are the owner and "
                     "you expected that, run set-pin --first-run")
        print(f"This state folder ({HOME}) already holds campaigns or people, but has no owner PIN.")
        if ask("Type yes if you are the owner and want to set the PIN for it: ").strip().lower() != "yes":
            sys.exit("not set")
    pin = ask("New owner PIN (10 or more characters, not used anywhere else): ", secret=True)
    if len(pin) < 10 or pin != ask("Again: ", secret=True):
        sys.exit("refused: too short, or the two did not match")
    salt = os.urandom(16).hex()
    con.execute("INSERT OR REPLACE INTO owner (id, salt, pin_hash, fails) VALUES (1, ?, ?, 0)", (salt, pin_hash(pin, salt)))
    print("PIN set. Never give it to your agent.")


# ------------------------------------------------------------------ owner commands

def campaign_add(con, a):
    nf = lambda t: unicodedata.normalize("NFKC", t)  # full-width braces and look-alike letters become plain ones
    note = nf(Path(a.note).read_text()).strip()
    follow = [t.strip() for t in nf(Path(a.followups).read_text()).split("\n---\n") if t.strip()] if a.followups else []
    for t in [note] + follow:
        if hidden_chars(t):
            sys.exit("refused: a template holds characters you cannot see; retype it")
        left = set(re.findall(r"\{[^{}]*\}", t)) - {"{first_name}", "{name}", "{company}", "{detail}"}
        if left or t.count("{") != t.count("}"):
            sys.exit(f"refused: unknown placeholders {sorted(left) or 'or stray braces'}; use {{first_name}}, {{name}}, {{company}}, {{detail}}")
    cap = settings()["note_max_chars"]
    if len(note) > cap:
        sys.exit(f"refused: the note is {len(note)} characters; the limit is {cap}")
    cur = con.execute("INSERT INTO campaigns (name, note, followups) VALUES (?,?,?)", (a.name, note, json.dumps(follow)))
    print(f"campaign {cur.lastrowid} added, not approved. Run: approve-campaign {cur.lastrowid}")


def campaign_text(c):
    return c["note"] + "\n---\n" + "\n---\n".join(json.loads(c["followups"]))


def shown(text):
    """What the owner reads: any character that would not show on screen is printed as a code."""
    return "".join(c if unicodedata.category(c) not in INVISIBLE or c in "\n\t" else f"<U+{ord(c):04X}>" for c in str(text))


def approve_campaign(con, a):
    c = con.execute("SELECT * FROM campaigns WHERE id = ?", (a.id,)).fetchone() or sys.exit("no such campaign")
    print(f"Campaign {c['id']}: {c['name']}\n\nInvitation note:\n{shown(c['note'])}\n")
    for i, f in enumerate(json.loads(c["followups"]), 1):
        print(f"Follow-up {i}:\n{shown(f)}\n")
    if owner_approves(con, "this campaign's note and follow-ups"):
        con.execute("UPDATE campaigns SET approved_hash = ?, approved_at = ? WHERE id = ?", (digest(campaign_text(c)), iso(now()), c["id"]))
        print("approved")


def approve_people(con, a):
    c = con.execute("SELECT * FROM campaigns WHERE id = ?", (a.id,)).fetchone() or sys.exit("no such campaign")
    if c["approved_hash"] != digest(campaign_text(c)):
        sys.exit("refused: approve the campaign first")
    rows = [r for r in con.execute("SELECT * FROM people WHERE campaign = ? AND status = 'queued'", (c["id"],)).fetchall()
            if not opted(con, r["key"])]
    if not rows:
        return print("nobody queued")
    for r in rows:
        print(f"- {shown(r['name'])} | {shown(r['url'])}\n  {shown(r['note'])}")
    if owner_approves(con, f"these {len(rows)} people and their notes"):
        for r in rows:
            con.execute("UPDATE people SET status = 'approved', approved_hash = ?, approved_at = ? WHERE key = ?",
                        (digest(r["note"]), iso(now()), r["key"]))
            log(con, r["key"], "approved")
        print(f"{len(rows)} approved")


def approve_followups(con, a):
    if paused(con):
        sys.exit(f"refused: paused ({paused(con)['reason']})")
    due = due_followups(con, approved_only=False)
    if not due:
        return print("no follow-ups due")
    for d in due:
        print(f"- {shown(d['name'])} | {shown(d['url'])} | stage {d['stage']}\n  {shown(d['text'])}")
    if owner_approves(con, f"these {len(due)} follow-ups"):
        for d in due:
            con.execute("UPDATE people SET followup_ok = ? WHERE key = ?", (f"{d['stage']}:{digest(d['text'])}", d["key"]))
        print(f"{len(due)} approved")


# ------------------------------------------------------------------ agent commands

def import_csv(con, a):
    c = con.execute("SELECT * FROM campaigns WHERE id = ?", (a.campaign,)).fetchone() or sys.exit("no such campaign")
    added = skipped = 0
    with open(a.csv, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            key = url_key(row.get("url"))
            note = render(c["note"], row) if key else None
            known = key and (con.execute("SELECT 1 FROM people WHERE key = ?", (key,)).fetchone() or opted(con, key))
            if not key or known or not note or len(note) > settings()["note_max_chars"]:
                skipped += 1
                continue
            con.execute("""INSERT INTO people (key, url, first_name, name, company, detail, campaign, note, status)
                           VALUES (?,?,?,?,?,?,?,?, 'queued')""",
                        (key, row["url"].strip(), visible(row.get("first_name")), visible(row.get("name")),
                         visible(row.get("company")), visible(row.get("detail")), c["id"], note))
            added += 1
    print(f"{added} queued for approval, {skipped} skipped (repeat, opted out, bad URL, empty field or too long)")


def today():
    """Midnight on this computer's clock, so the daily cap follows your day."""
    return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def used_since(con, since):
    """Invitations sent (or possibly sent) since a time, plus everyone reserved and not yet marked."""
    sent = con.execute("SELECT COUNT(*) FROM events WHERE kind = 'invite_sent' AND at >= ?", (iso(since),)).fetchone()[0]
    return sent + con.execute("SELECT COUNT(*) FROM people WHERE status = 'leased'").fetchone()[0]


def expire_leases(con):
    old = iso(now() - LEASE_LIMIT)
    for r in con.execute("SELECT key FROM people WHERE status = 'leased' AND leased_at < ?", (old,)).fetchall():
        con.execute("UPDATE people SET status = 'check_by_hand', reason = 'reserved but never marked' WHERE key = ?", (r["key"],))
        log(con, r["key"], "invite_sent", "lease expired: counted as possibly sent")


def paused(con):
    """A pause, or an opt-out or reply given as a member-ID link that the owner has not matched to a person yet:
    either stops every invitation and follow-up."""
    row = con.execute("SELECT until, reason FROM pause WHERE id = 1").fetchone()
    if row and parse(row["until"]) > now():
        return row
    hold = con.execute("SELECT url, kind FROM holds LIMIT 1").fetchone()
    if hold:
        return {"until": "the owner runs resolve-hold", "reason": f"an unmatched {hold['kind']} from a member-ID link"}
    return None


def batch(con, a):
    s = settings()
    con.execute("BEGIN IMMEDIATE")
    try:
        expire_leases(con)
        p = paused(con)
        if p:
            con.execute("COMMIT")
            return print(json.dumps({"paused_until": p["until"], "reason": p["reason"], "people": []}))
        room = max(min(s["per_run"] - used_since(con, now() - RUN_WINDOW),
                       s["per_day"] - used_since(con, today()),
                       s["per_week"] - used_since(con, now() - timedelta(days=7))), 0)
        rows = con.execute("""SELECT p.* FROM people p JOIN campaigns c ON c.id = p.campaign
            WHERE p.status = 'approved' AND c.status = 'active' AND c.approved_hash IS NOT NULL
            ORDER BY p.approved_at""").fetchall()
        people = []
        for r in rows:
            if len(people) >= room:
                break
            if r["approved_hash"] != digest(r["note"]) or opted(con, r["key"]):
                continue
            con.execute("UPDATE people SET status = 'leased', leased_at = ? WHERE key = ?", (iso(now()), r["key"]))
            people.append({"url": r["url"], "name": r["name"], "note": r["note"]})
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    print(json.dumps({"room": room, "people": people}, indent=1))


CHECK_VALID = timedelta(minutes=10)


def given_text(a):
    return Path(a.text_file).read_text(encoding="utf-8") if a.text_file else (a.text or "")


def fresh_check(r, tag):
    """A passing click-time check for this exact step, made in the last 10 minutes."""
    parts = (r["checked"] or "").split("|")
    return len(parts) == 3 and parts[0] == tag and now() - parse(parts[2]) < CHECK_VALID


def check_note(con, a):
    expire_leases(con)
    key = url_key(a.url)
    text = given_text(a)
    r = con.execute("SELECT * FROM people WHERE key = ?", (key,)).fetchone() if key else None
    ok = (bool(r) and r["status"] == "leased" and not hidden_chars(text) and r["approved_hash"] == digest(text)
          and len(text.strip()) <= settings()["note_max_chars"]
          and not opted(con, key) and not paused(con))
    if ok:
        con.execute("UPDATE people SET checked = ? WHERE key = ?", (f"invite|{digest(text)}|{iso(now())}", key))
    print("ok" if ok else "hold: not reserved by this run's batch, not the approved note, hidden characters, opted out, or paused")
    return 0 if ok else 3


def mark(con, a):
    if a.status not in STATUSES:
        sys.exit(f"status must be one of {sorted(STATUSES)}")
    key = url_key(a.url)
    expire_leases(con)
    r = con.execute("SELECT * FROM people WHERE key = ?", (key,)).fetchone() or sys.exit("unknown person")
    if r["status"] != "leased":
        sys.exit(f"refused: {r['name']} was not reserved by a batch, or the reservation ran out (status {r['status']})")
    if a.status in ("sent", "uncertain") and not fresh_check(r, "invite"):
        sys.exit("refused: no passing check-note in the last 10 minutes. If it went out anyway, mark it uncertain after a check, "
                 "or record it by hand with your owner")
    status = {"sent": "invited", "uncertain": "check_by_hand"}.get(a.status, a.status)
    checked = (r["checked"] or "").startswith("invite|")  # it passed check-note, so it may have gone out
    con.execute("UPDATE people SET status = ?, reason = ?, leased_at = NULL, checked = NULL, invited_at = ? WHERE key = ?",
                (status, a.reason or "", iso(now()) if a.status in ("sent", "uncertain") else None, key))
    if a.status in ("sent", "uncertain") or checked:
        log(con, key, "invite_sent", a.status if a.status != "sent" else (a.reason or ""))  # counts against the caps
    else:
        log(con, key, a.status, a.reason or "")
    print(f"{r['name']}: {status}")


def pause_cmd(con, a):
    """Any date LinkedIn shows (2026-12-17, 2026-12-17T16:04, with or without a zone). Unreadable or past: 7 days.
    A pause already in place that ends later is kept."""
    try:
        until = datetime.fromisoformat(a.until.strip().replace("Z", "+00:00"))
        until = (until if until.tzinfo else until.astimezone()).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        until = None
    if not until or until <= now():
        until = now() + timedelta(days=7)
    until = min(until, now() + timedelta(days=30))  # an agent cannot park the bot for ever; your owner can pause again
    current = con.execute("SELECT until FROM pause WHERE id = 1").fetchone()
    if current and parse(current["until"]) > until:
        until = parse(current["until"])
    con.execute("INSERT OR REPLACE INTO pause VALUES (1, ?, ?)", (iso(until), a.reason))
    log(con, "", "paused", a.reason)
    print(f"paused until {iso(until)}: {a.reason}")


def stamp(con, urls, column, status, kind, only_from):
    missed = 0
    for u in urls:
        if re.search(r"/in/AC[a-zA-Z]AA", urllib.parse.unquote(str(u))):
            if kind == "replied":
                hold(con, u, "reply")
                print(f"{u}: a member-ID link. Recorded as a hold: all outreach stops until your owner runs resolve-hold "
                      "with this person's name link.")
            else:
                print(f"{u}: a member-ID link. Not recorded: run it again with the person's name link (linkedin.com/in/their-name).")
            missed += 1
            continue
        key = url_key(u)
        if not key and kind == "replied":
            hold(con, u, "reply")
            print(f"{u}: not a profile link (use linkedin.com/in/their-name). Recorded as a hold: all outreach stops "
                  "until your owner runs resolve-hold with this person's name link.")
            missed += 1
            continue
        marks = ",".join("?" * len(only_from))
        if key and not opted(con, key) and con.execute(
                "UPDATE people SET status = ?, " + column + " = COALESCE(" + column + ", ?) WHERE key = ? AND status IN (" + marks + ")",
                (status, iso(now()), key, *only_from)).rowcount:
            log(con, key, kind)
            print(f"{key}: {status}")
        else:
            print(f"{u}: not changed (not in the list, opted out, or not at that step)")
            missed += 1
    return 1 if missed else 0


def hold(con, url, kind):
    con.execute("INSERT OR REPLACE INTO holds VALUES (?, ?, ?)", (str(url).strip()[:300], kind, iso(now())))
    log(con, "", "hold", kind)


def resolve_hold(con, a):
    """Owner: match a member-ID opt-out or reply to the person's name link, then outreach can resume."""
    row = con.execute("SELECT * FROM holds WHERE url = ?", (a.id_url.strip()[:300],)).fetchone() or sys.exit("no such hold")
    key = url_key(a.name_url)
    if not key:
        sys.exit("refused: give the person's name link (linkedin.com/in/their-name)")
    print(f"Hold: {row['kind']} from {shown(row['url'])}\nMatch it to: {shown(a.name_url)}")
    if not owner_approves(con, "this match"):
        return 1
    if row["kind"] == "opt-out":
        con.execute("INSERT OR IGNORE INTO optouts VALUES (?, ?)", (key, iso(now())))
        con.execute("UPDATE people SET status = 'opted_out', leased_at = NULL WHERE key = ?", (key,))
    else:
        con.execute("UPDATE people SET status = 'replied', replied_at = COALESCE(replied_at, ?) WHERE key = ?", (iso(now()), key))
    con.execute("DELETE FROM holds WHERE url = ?", (row["url"],))
    log(con, key, "hold_resolved", row["kind"])
    print("matched; outreach can resume")


def optout(con, a):
    bad = 0
    for u in a.urls:
        key = url_key(u)
        if not key and url_key(u, allow_ids=True):
            hold(con, u, "opt-out")
            print(f"{u}: a member-ID link. Recorded as a hold: all outreach stops until your owner runs resolve-hold "
                  "with this person's name link.")
            bad += 1
            continue
        if not key:
            hold(con, u, "opt-out")
            print(f"{u}: not a profile link. Recorded as a hold: all outreach stops until your owner runs resolve-hold "
                  "with this person's name link (linkedin.com/in/their-name). This person must not be contacted.")
            bad += 1
            continue
        con.execute("INSERT OR IGNORE INTO optouts VALUES (?, ?)", (key, iso(now())))
        con.execute("UPDATE people SET status = 'opted_out', leased_at = NULL WHERE key = ?", (key,))
        log(con, key, "opted_out")
        print(f"{key}: opted out for good")
    return 1 if bad else 0


def due_followups(con, approved_only=True):
    gaps = settings()["followup_gaps_hours"]
    out = []
    for r in con.execute("""SELECT p.*, c.followups FROM people p JOIN campaigns c ON c.id = p.campaign
                            WHERE p.status = 'accepted' AND p.replied_at IS NULL""").fetchall():
        if opted(con, r["key"]):
            continue
        texts = json.loads(r["followups"])
        stage = r["stage"]
        if stage >= len(texts) or stage >= len(gaps):
            continue
        since = parse(r["last_sent_at"] if stage else r["accepted_at"])
        if not since or now() - since < timedelta(hours=gaps[stage]):
            continue
        text = render(texts[stage], dict(r))
        if not text:
            continue
        item = {"key": r["key"], "url": r["url"], "name": r["name"], "stage": stage + 1, "text": text}
        if not approved_only or r["followup_ok"] == f"{stage + 1}:{digest(text)}":
            out.append(item)
    return out


def followup_room(con):
    sent = con.execute("SELECT COUNT(*) FROM events WHERE kind = 'followup_sent' AND at >= ?", (iso(today()),)).fetchone()[0]
    return max(settings()["followups_per_day"] - sent, 0)


def followups(con, a):
    due = [] if paused(con) else due_followups(con)[:followup_room(con)]
    print(json.dumps([{k: v for k, v in d.items() if k != "key"} for d in due], indent=1))


def check_followup(con, a):
    key = url_key(a.url)
    text = given_text(a)
    due = [d for d in due_followups(con) if d["key"] == key and digest(d["text"]) == digest(text)]
    ok = bool(key) and not paused(con) and not hidden_chars(text) and bool(due) and followup_room(con) > 0
    if ok:
        con.execute("UPDATE people SET checked = ? WHERE key = ?", (f"followup{due[0]['stage']}|{digest(text)}|{iso(now())}", key))
    print("ok" if ok else "hold: not due, not approved, not the approved text, hidden characters, opted out, or paused")
    return 0 if ok else 3


def followup_sent(con, a):
    if paused(con):
        sys.exit("refused: paused")
    if not followup_room(con):
        sys.exit("refused: today's follow-up cap is reached")
    key = url_key(a.url)
    due = [d for d in due_followups(con) if d["key"] == key]
    if not due:
        sys.exit("refused: no approved follow-up is due for this person")
    r = con.execute("SELECT * FROM people WHERE key = ?", (key,)).fetchone()
    parts = (r["checked"] or "").split("|")
    if not fresh_check(r, f"followup{due[0]['stage']}") or parts[1] != digest(due[0]["text"]):
        sys.exit("refused: no passing check-followup of this exact text in the last 10 minutes. If it went out anyway, "
                 "tell your owner; do not send it again")
    con.execute("UPDATE people SET stage = stage + 1, last_sent_at = ?, followup_ok = NULL, checked = NULL WHERE key = ?", (iso(now()), key))
    log(con, key, "followup_sent", str(due[0]["stage"]))
    print(f"{key}: follow-up {due[0]['stage']} recorded")


def renewals(con, a):
    s = settings()
    old = iso(now() - timedelta(days=s["withdraw_after_days"]))
    wait = iso(now() - timedelta(days=s["reinvite_after_days"]))
    withdraw = [r["url"] for r in con.execute("SELECT key, url FROM people WHERE status = 'invited' AND invited_at < ?", (old,))
                if not opted(con, r["key"])]
    again = [r["url"] for r in con.execute(
        "SELECT key, url FROM people WHERE status = 'withdrawn' AND reinvited = 0 AND withdrawn_at < ?", (wait,))
        if not opted(con, r["key"])]
    print(json.dumps({"withdraw_if_still_pending": withdraw, "may_invite_once_more_after_approval": again}, indent=1))


def withdrawn(con, a):
    key = url_key(a.url)
    r = con.execute("SELECT * FROM people WHERE key = ?", (key,)).fetchone() or sys.exit("unknown person")
    if r["status"] != "invited":
        sys.exit(f"refused: only a pending invitation can be withdrawn (status {r['status']})")
    con.execute("UPDATE people SET status = 'withdrawn', withdrawn_at = ? WHERE key = ?", (iso(now()), key))
    log(con, key, "withdrawn")
    print(f"{key}: withdrawn. After {settings()['reinvite_after_days']} days they can go back to you for approval, once.")


def requeue(con, a):
    """A withdrawn person, after the wait, goes back to queued: the owner approves them again before any invite."""
    key = url_key(a.url)
    r = con.execute("SELECT * FROM people WHERE key = ? AND status = 'withdrawn' AND reinvited = 0", (key,)).fetchone()
    if not r or opted(con, key) or parse(r["withdrawn_at"]) > now() - timedelta(days=settings()["reinvite_after_days"]):
        sys.exit("refused: not withdrawn, opted out, already re-invited once, or the wait is not over")
    con.execute("UPDATE people SET status = 'queued', reinvited = 1, approved_hash = NULL WHERE key = ?", (key,))
    print(f"{key}: back in the queue for your approval")


def report(con, a):
    """Read-only: it changes nothing, so a watcher can run it."""
    p = paused(con)
    counts = dict(con.execute("SELECT status, COUNT(*) FROM people GROUP BY status").fetchall())
    print(json.dumps({
        "paused": dict(p) if p else None,
        "invites_today": used_since(con, today()),
        "invites_7_days": used_since(con, now() - timedelta(days=7)),
        "people_by_status": counts,
        "followups_waiting_for_approval": len(due_followups(con, approved_only=False)) - len(due_followups(con)),
        "check_by_hand": [r["url"] for r in con.execute("SELECT url FROM people WHERE status IN ('check_by_hand', 'failed')")],
        "reservations_past_6_hours": [r["url"] for r in con.execute(
            "SELECT url FROM people WHERE status = 'leased' AND leased_at < ?", (iso(now() - LEASE_LIMIT),))],
    }, indent=1))


def main(argv=None):
    os.umask(0o077)  # the database holds names, links and the PIN hash: owner-only files
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("set-pin").add_argument("--first-run", action="store_true")
    x = sub.add_parser("campaign-add"); x.add_argument("--name", required=True); x.add_argument("--note", required=True); x.add_argument("--followups")
    sub.add_parser("approve-campaign").add_argument("id", type=int)
    sub.add_parser("approve-people").add_argument("id", type=int)
    sub.add_parser("approve-followups")
    x = sub.add_parser("import"); x.add_argument("csv"); x.add_argument("--campaign", type=int, required=True)
    sub.add_parser("batch")
    for name in ("check-note", "check-followup"):
        x = sub.add_parser(name); x.add_argument("url")
        g = x.add_mutually_exclusive_group(required=True); g.add_argument("--text"); g.add_argument("--text-file")
    x = sub.add_parser("mark"); x.add_argument("url"); x.add_argument("status"); x.add_argument("--reason")
    x = sub.add_parser("pause"); x.add_argument("--until", required=True); x.add_argument("--reason", required=True)
    for name in ("accepted", "replied", "optout"):
        sub.add_parser(name).add_argument("urls", nargs="+")
    sub.add_parser("followups")
    sub.add_parser("followup-sent").add_argument("url")
    sub.add_parser("renewals")
    sub.add_parser("withdrawn").add_argument("url")
    sub.add_parser("requeue").add_argument("url")
    sub.add_parser("report")
    x = sub.add_parser("resolve-hold"); x.add_argument("id_url"); x.add_argument("name_url")
    a = ap.parse_args(argv)
    con = db()
    try:
        fn = {"set-pin": set_pin, "campaign-add": campaign_add, "approve-campaign": approve_campaign,
              "approve-people": approve_people, "approve-followups": approve_followups, "import": import_csv,
              "batch": batch, "check-note": check_note, "check-followup": check_followup, "mark": mark,
              "pause": pause_cmd, "optout": optout, "followups": followups, "followup-sent": followup_sent,
              "renewals": renewals, "withdrawn": withdrawn, "requeue": requeue, "report": report,
              "resolve-hold": resolve_hold,
              "accepted": lambda c, a: stamp(c, a.urls, "accepted_at", "accepted", "accepted", ("invited", "check_by_hand")),
              "replied": lambda c, a: stamp(c, a.urls, "replied_at", "replied", "replied", ("invited", "accepted", "check_by_hand"))}[a.cmd]
        return fn(con, a) or 0
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Decides what the security watch tells you, so you are told once, not every hour. Standard library only, no network.

    python3 ledger.py record <routine> <findings.json>               after a routine run: prints the alert to send, if any
    python3 ledger.py record <routine> <findings.json> --all-clear   the routine checked everything and found nothing
    python3 ledger.py blind <routine> "<why>"                        the routine could not run its checks this time
    python3 ledger.py summary                                        the daily summary (also proves the watch is alive)

findings.json is EVERYTHING still wrong that the routine checks (not only what is new), as a list of
    {"key": "stable-id", "severity": "critical|high|medium|low|info", "title": "...", "where": "...", "fix": "..."}
Add "event": true for one-off things such as a phishing email: those are told once and never "cleared".
The key must stay the same from run to run for the same problem (for example "dmarc-policy-yourbusiness").
Rules: a new critical, high or medium is sent at once; a problem that goes away is sent once as "Cleared"; a problem
that gets worse than it has ever been is sent again; low and info wait for the daily summary; an empty list clears
nothing unless --all-clear says the routine really checked; a routine that could not check three runs in a row is
reported as blind, and so is one that sent findings the ledger could not read.
State lives in SECWATCH_HOME (default ~/security-watch-state), owner-only. Nothing here fixes anything.
"""
import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(os.environ.get("SECWATCH_HOME") or "~/security-watch-state").expanduser()
LEVELS = ["critical", "high", "medium", "low", "info"]
NOW_LEVELS = {"critical", "high", "medium"}
ROUTINE = re.compile(r"^[a-z0-9-]{1,40}$")
SECRETISH = re.compile(r"sk-[A-Za-z0-9_-]{12,}|(sk|rk)_(live|test)_\w{8,}|gh[pousr]_\w{12,}|github_pat_\w{12,}|AKIA[0-9A-Z]{16}|"
                       r"AIza[\w-]{20,}|xox[abprs]-[\w-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[\w-]{10,300}\.[\w-]{10,600}\.[\w-]{5,300}|"
                       r"(?i:[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s@]+@)|"
                       r"(?i:\b[a-z0-9_]*(api[_-]?key|secret|token|passw(or)?d)[a-z0-9_]*[\"']?\s*[:=]\s*[\"']?[^\s\"'#]{12,})")
HIDDEN = re.compile(r"[\x00-\x1f\x7f\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")
MISSING_RUNS_TO_CLEAR = 2


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextlib.contextmanager
def locked():
    """One routine at a time: the state is read, changed and written under one lock."""
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(HOME / "lock", "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def load():
    p = HOME / "state.json"
    fresh = {"open": {}, "events": [], "blind": {}, "log": [], "last_run": {}}
    if not p.is_file():
        return fresh
    try:
        state = json.loads(p.read_text())
        assert isinstance(state, dict) and isinstance(state.get("open"), dict)
    except (ValueError, AssertionError):
        os.replace(p, HOME / f"state.broken-{now().replace(':', '')}.json")
        fresh["blind"]["ledger"] = 3
        fresh["log"].append({"at": now(), "routine": "ledger", "blind": "state file was unreadable; moved aside, starting fresh"})
        return fresh
    for k, v in fresh.items():
        state.setdefault(k, v)
    return state


def save(state):
    state["log"] = state["log"][-500:]
    state["events"] = state["events"][-50000:]
    fd, tmp = tempfile.mkstemp(dir=HOME, prefix=".state-")  # owner-only (0600), a new name every time
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, HOME / "state.json")


def scrub(text, n=400, lines=False):
    """Nothing secret-shaped ever leaves in an alert or the state file, whatever a routine wrote."""
    t = str(text or "")
    if lines:
        return "\n".join(scrub(part, n) for part in t.split("\n"))[:n]
    t = HIDDEN.sub("", t[: n * 4])  # a key split by a line break or a zero-width space is joined again, then hidden
    return SECRETISH.sub("[hidden]", t)[:n]


def clean_finding(f):
    fields = {x: scrub(f.get(x)) for x in ("title", "where", "fix")}
    if SECRETISH.search(HIDDEN.sub("", "".join(str(f.get(x) or "")[:1600] for x in ("title", "where", "fix")))):
        fields = {x: (v if not v else "[hidden: part of this looked like a key]") for x, v in fields.items()}
    return fields


def valid(f):
    return (isinstance(f, dict) and isinstance(f.get("key"), str) and 0 < len(f["key"]) <= 200
            and not SECRETISH.search(HIDDEN.sub("", f["key"])) and f.get("severity") in LEVELS)


def record(routine, findings, all_clear=False):
    if not ROUTINE.fullmatch(routine):
        return blind("unnamed-routine", "a routine used a name that is not lowercase letters, digits and hyphens")
    if not isinstance(findings, list):
        return blind(routine, "it sent findings that are not a list; nothing recorded")
    bad = [f for f in findings if not valid(f)]
    worst = {}
    for f in findings:
        if valid(f) and (f["key"] not in worst or LEVELS.index(f["severity"]) < LEVELS.index(worst[f["key"]]["severity"])):
            worst[f["key"]] = f  # the same key twice in one run: the worse one counts
    findings = list(worst.values())
    with locked():
        state = load()
        if findings or all_clear:
            state["blind"].pop(routine, None)
        state["last_run"][routine] = now()
        lines = []
        if bad:
            lines.append(f"[CHECK] {routine} sent {len(bad)} finding(s) without a usable key or severity; they were not recorded")
        events = [f for f in findings if f.get("event") is True]
        tracked = [f for f in findings if f.get("event") is not True]
        for f in events:
            k = f"{routine}:{f['key']}"
            if k not in state["events"]:
                state["events"].append(k)
                if f["severity"] in NOW_LEVELS:
                    c = clean_finding(f)
                    lines.append(f"[{f['severity'].upper()}] {c['title']}\n  where: {c['where']}\n  first step: {c['fix']}")
        seen = {f"{routine}:{f['key']}": f for f in tracked}
        mine = {k: v for k, v in state["open"].items() if v.get("routine") == routine}
        if (tracked or all_clear) and len(bad) == 0:  # a run with unreadable entries may still be reporting the open ones
            for k, v in mine.items():
                if k not in seen:
                    v["missing"] = v.get("missing", 0) + 1
                    if v["missing"] >= MISSING_RUNS_TO_CLEAR or all_clear:
                        del state["open"][k]
                        if v["severity"] in NOW_LEVELS or v.get("worst") in NOW_LEVELS:
                            lines.append(f"[CLEARED] {v['title']}")
        for k, f in sorted(seen.items(), key=lambda kv: LEVELS.index(kv[1]["severity"])):
            old = mine.get(k)
            worst = old.get("worst", old["severity"]) if old else None
            rose = old is not None and LEVELS.index(f["severity"]) < LEVELS.index(worst)
            state["open"][k] = {**clean_finding(f), "routine": routine, "severity": f["severity"],
                                "worst": f["severity"] if (old is None or rose) else worst,
                                "since": old["since"] if old else now()}
            if (old is None or rose) and f["severity"] in NOW_LEVELS:
                c = state["open"][k]
                lines.append(f"[{f['severity'].upper()}] {c['title']}\n  where: {c['where']}\n  first step: {c['fix']}")
        state["log"].append({"at": now(), "routine": routine, "found": len(findings), "all_clear": all_clear})
        save(state)
    print(scrub("\n".join(lines), 20_000, lines=True) if lines else "nothing to send")


def blind(routine, why):
    routine = routine if ROUTINE.fullmatch(routine) else "unnamed-routine"
    with locked():
        state = load()
        state["blind"][routine] = state["blind"].get(routine, 0) + 1
        state["log"].append({"at": now(), "routine": routine, "blind": scrub(why)})
        save(state)
        n = state["blind"][routine]
    print(f"[BLIND] {routine} could not check {n} runs in a row: {scrub(why)}" if n >= 3 else "nothing to send")


def summary():
    with locked():
        state = load()
    by = {lvl: [v for v in state["open"].values() if v["severity"] == lvl] for lvl in LEVELS}
    out = [f"Security watch, daily: {sum(len(v) for v in by.values())} open, runs logged {len(state['log'])}"]
    for lvl in LEVELS:
        for v in by[lvl]:
            out.append(f"- {lvl}: {v['title']} (since {v['since'][:10]})")
    for r, n in state["blind"].items():
        out.append(f"- blind: {r}, {n} runs")
    for r, at in sorted(state["last_run"].items()):
        out.append(f"- last run: {r} at {at} (a routine missing from this list, or long ago, has stopped running)")
    print(scrub("\n".join(out), 20_000, lines=True))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["record"] and len(argv) in (3, 4) and argv[3:] in ([], ["--all-clear"]):
        try:
            findings = json.loads(Path(argv[2]).read_text())
        except (OSError, ValueError):
            return blind(argv[1], "its findings file was missing or not valid JSON; nothing recorded")
        return record(argv[1], findings, all_clear=argv[3:] == ["--all-clear"])
    if argv[:1] == ["blind"] and len(argv) == 3:
        return blind(argv[1], argv[2])
    if argv == ["summary"]:
        return summary()
    blind("unnamed-routine", "the ledger was called with arguments it does not know: " + " ".join(argv)[:80])
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main() or 0)

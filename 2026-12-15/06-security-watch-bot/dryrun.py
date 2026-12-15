#!/usr/bin/env python3
"""Dry run of the security watch bot on a made-up business's workspace. No network, no keys, nothing real.

    python3 dryrun.py

Builds a throwaway workspace for "Brightside Plumbing" (fictional) in a temp folder, runs discovery, scores the three
example emails, then plays two runs of a routine through the ledger: the first finds problems, the second shows one
fixed. Prints what the bot would send you. Deletes everything afterwards.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build_workspace(root):
    """A fictional small business's folder: one repo, a leaked test key, an .env, a stack and two agent files."""
    root = Path(root)
    (root / "website" / ".git").mkdir(parents=True)
    (root / "website" / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = https://builder:hunter2pass@git.example/brightside/website.git\n')
    (root / "website" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (root / "website" / "package.json").write_text(json.dumps({"dependencies": {"express": "4.17.1", "lodash": "4.17.15"}}))
    fake = "sk" + "_live_" + "FAKEFAKEFAKEFAKE1234"  # built at run time, so this file holds no key-shaped text
    (root / "website" / "checkout.js").write_text(f'const stripe = require("stripe")("{fake}");\n')
    (root / "website" / ".env").write_text("NEVER_READ=this file is listed by name only\n")
    (root / "scripts").mkdir()
    (root / "scripts" / "requirements.txt").write_text("requests==2.19.0\n")
    (root / "scripts" / "crontab").write_text("0 7 * * 1 python3 weekly_report.py\n")
    (root / "CLAUDE.md").write_text("# Agent notes for the fictional Brightside Plumbing\n")
    (root / "skills" / "quote-helper").mkdir(parents=True)
    (root / "skills" / "quote-helper" / "SKILL.md").write_text("---\nname: quote-helper\ndescription: example\n---\n")
    return root


def run(*args, env=None):
    return subprocess.run([sys.executable, "-I", *args], capture_output=True, text=True, env=env, cwd=HERE).stdout.strip()


def main():
    tmp = Path(tempfile.mkdtemp())
    try:
        ws = build_workspace(tmp / "workspace")
        out = tmp / "security"
        print("1. Discovery\n" + run("discover.py", str(ws), "--connectors", "example/connectors.json", "--out", str(out)))
        print((out / "inventory.md").read_text())
        print("2. Inbox check on three example emails")
        for f in sorted((HERE / "example" / "mail").glob("*.eml")):
            r = json.loads(run("phish_check.py", str(f), "--my-domains", "brightside-plumbing.example",
                               "--known", "example/known-senders.txt"))
            print(f"   {r['level']:>5} {r['score']:>3}  {r['subject_untrusted']}: {r['reasons'][0]}")
        env = {**os.environ, "SECWATCH_HOME": str(tmp / "state")}
        first = [{"key": "secret-in-code:website/checkout.js", "severity": "critical",
                  "title": "A live payment key is written into website/checkout.js",
                  "where": "website/checkout.js line 1", "fix": "Revoke the key at the provider, then move it to your password manager"},
                 {"key": "old-package:lodash", "severity": "medium", "title": "lodash 4.17.15 has known advisories",
                  "where": "website/package.json", "fix": "Update lodash and rerun your tests"},
                 {"key": "dmarc:brightside-plumbing.example", "severity": "low", "title": "DMARC policy is none",
                  "where": "DNS", "fix": "Move to quarantine once reports look clean"}]
        (tmp / "f1.json").write_text(json.dumps(first))
        (tmp / "f2.json").write_text(json.dumps(first[1:]))
        print("\n3. Routine run 1, what you are sent:\n" + run("ledger.py", "record", "code-and-secrets", str(tmp / "f1.json"), env=env))
        print("\n4. Routine run 2 (key revoked), what you are sent:\n" + run("ledger.py", "record", "code-and-secrets", str(tmp / "f2.json"), env=env)
              + "\n   (one clean run could be a missed check, so the ledger waits for a second)")
        print("\n5. Routine run 3, still gone, what you are sent:\n" + run("ledger.py", "record", "code-and-secrets", str(tmp / "f2.json"), env=env))
        print("\n6. Daily summary:\n" + run("ledger.py", "summary", env=env))
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()

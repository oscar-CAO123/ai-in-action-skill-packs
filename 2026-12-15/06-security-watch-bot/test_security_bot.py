"""Offline tests for the security watch bot on a fictional workspace. Run: python3 -m unittest -v test_security_bot"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import discover
import dryrun
import phish_check

HERE = Path(__file__).resolve().parent
MAIL = HERE / "example" / "mail"
KNOWN = ["greenleaf-supplies.example", "harbourbank.example"]


class Discovery(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ws = dryrun.build_workspace(self.tmp / "ws")
        self.inv = discover.discover(self.ws, json.loads((HERE / "example" / "connectors.json").read_text()))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_finds_everything(self):
        self.assertEqual(len(self.inv["repos"]), 1)
        self.assertIn("website/.env", self.inv["secret_files"])
        self.assertTrue(any(s["file"] == "website/checkout.js" for s in self.inv["secret_shapes"]))
        self.assertIn("npm:lodash@4.17.15", self.inv["stack"])
        self.assertIn("pypi:requests==2.19.0", self.inv["stack"])
        self.assertIn("CLAUDE.md", self.inv["agent_files"])
        self.assertIn("scripts/crontab", self.inv["schedules"])
        self.assertEqual(len(self.inv["connectors"]), 3)

    def test_never_stores_a_secret(self):
        everything = json.dumps(self.inv) + discover.markdown(self.inv)
        self.assertNotIn("FAKEFAKE", everything)
        self.assertNotIn("hunter2pass", everything)  # password in a git remote is removed
        self.assertNotIn("NEVER_READ", everything)   # .env is listed, never opened

    def test_does_not_follow_links_out(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "private.txt").write_text("tok" "en = 'abcdefghijklmnopqrstuvwxyz'")
        (self.ws / "link").symlink_to(outside)
        inv = discover.discover(self.ws)
        self.assertFalse(any("private.txt" in s["file"] for s in inv["secret_shapes"]))


    def test_credentials_never_printed(self):
        (self.ws / "website" / ".git" / "config").write_text('[remote "o"]\n\turl = https://bob:pa/ss@w0rd1234@git.example/x.git\n')
        (self.ws / "scripts" / "requirements.txt").write_text("--index-url https://user:tok3n@pkgs.example/simple\nrequests==2.19.0\n")
        (self.ws / ("notes-" + "sk-" + "A" * 24)).mkdir()
        inv = discover.discover(self.ws)
        everything = json.dumps(inv) + discover.markdown(inv)
        for leak in ("pa/ss", "w0rd1234", "tok3n", "A" * 24):
            self.assertNotIn(leak, everything)

    def test_links_and_odd_files_handled(self):
        outside = self.tmp / "outside-repo"
        (outside / ".git").mkdir(parents=True)
        (outside / ".git" / "config").write_text('[remote "o"]\n\turl = https://outside.example/private.git\n')
        (self.ws / "linked").mkdir()
        (self.ws / "linked" / ".git").symlink_to(outside / ".git")
        (self.ws / "prod.env").write_text("X=1")
        (self.ws / "a.tsx").write_text("const k = '" + "sk-" + "B" * 30 + "'")
        (self.ws / "odd").mkdir()
        (self.ws / "odd" / "package.json").write_text("[]")
        inv = discover.discover(self.ws)
        self.assertNotIn("outside.example", json.dumps(inv))
        self.assertIn("prod.env", inv["secret_files"])
        self.assertTrue(any(s["file"] == "a.tsx" for s in inv["secret_shapes"]))
        self.assertEqual(discover.discover(self.ws, [{"app": "mail", "scopes": ["read", "send"]}])["can_act"], ["mail: send"])


    def test_round_two_discovery(self):
        (self.ws / "website" / ".git" / "config").write_text('[remote "o"]\n\turl = https://git.example/x.git?private_tok' 'en=AbCdEf123456789012\n')
        (self.ws / ".pgpass").write_text("db:5432:*:u:pw")
        (self.ws / "secrets").mkdir()
        (self.ws / "secrets" / "keys.txt").write_text("x")
        os.mkfifo(self.ws / "pipe")
        inv = discover.discover(self.ws)
        everything = json.dumps(inv)
        self.assertNotIn("AbCdEf123456789012", everything)
        self.assertIn(".pgpass", inv["secret_files"])
        self.assertTrue(any(s.startswith("secrets/") for s in inv["secret_files"]))
        self.assertTrue(any("pipe" in u for u in inv["unreadable"]))


    def test_final_round_discovery(self):
        import time
        conns = [{"app": "chat", "account": "a@b.example", "scopes": ["read"], "token": "xoxb-" + "1234567890-abcdefghijkl"}]
        self.assertNotIn("abcdefghijkl", json.dumps(discover.discover(self.ws, conns)))
        (self.ws / "notes.txt").write_text("eyJ" * 100000)
        t0 = time.time()
        discover.discover(self.ws)
        self.assertLess(time.time() - t0, 10)
        out = self.tmp / "out"
        out.mkdir()
        victim = self.tmp / "victim.txt"
        victim.write_text("keep")
        (out / "inventory.md").symlink_to(victim)
        with self.assertRaises(OSError):
            discover.main([str(self.ws), "--out", str(out)])
        self.assertEqual(victim.read_text(), "keep")


class Phishing(unittest.TestCase):
    def score(self, name):
        return phish_check.check((MAIL / name).read_bytes(), ["brightside-plumbing.example"], KNOWN)

    def test_normal_invoice_is_low(self):
        self.assertEqual(self.score("01-invoice-from-supplier.eml")["level"], "low")

    def test_lookalike_bank_is_high_with_reasons(self):
        r = self.score("02-bank-lookalike.eml")
        self.assertEqual(r["level"], "high")
        text = " ".join(r["reasons"])
        for sign in ("looks like harbourbank.example", "203.0.113.50", "SPF failed", "replies go to"):
            self.assertIn(sign, text)

    def mail(self, headers, body, html=False):
        ctype = "text/html" if html else "text/plain"
        raw = headers + f"\nContent-Type: {ctype}; charset=utf-8\n\n" + body
        return phish_check.check(raw.encode(), ["brightside-plumbing.example"], KNOWN + ["ato.gov.au"])

    def test_link_tricks(self):
        h = "From: a@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: hi"
        for body in ("<a href=https://evil.example/x>harbourbank.example</a>",
                     '<a href = "https://evil.example/x">Secure login: harbourbank.example</a>',
                     '<a href="javascript:alert(1)">open</a>', '<a href="http://3405803786/">click</a>'):
            self.assertNotEqual(self.mail(h, body, html=True)["level"], "low", body)

    def test_lookalikes_and_headers(self):
        auth = "\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: hi"
        for sender in ("harbourbnk.example", "harbour-bank.example", "h\u0430rbourbank.example"):
            r = self.mail(f"From: Alerts <a@{sender}>" + auth, "hello")
            self.assertTrue(any("looks like" in x for x in r["reasons"]), sender)
        r = self.mail("From: a@greenleaf-supplies.example\nFrom: Harbour Bank <x@harbourbank.example>" + auth, "hi")
        self.assertTrue(any("From lines" in x for x in r["reasons"]))
        r = self.mail("From: a@greenleaf-supplies.example\nSubject: urgent", "verify your account immediately")
        self.assertTrue(any("no sign-in check" in x for x in r["reasons"]))

    def test_attachments_anywhere(self):
        raw = ("From: a@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\n"
               "Subject: files\nMIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=A\n\n--A\n"
               "Content-Type: multipart/mixed; boundary=B\n\n--B\nContent-Type: application/octet-stream\n"
               "Content-Disposition: attachment; filename=\"invoice.exe.\"\n\nx\n--B--\n--A--\n")
        r = phish_check.check(raw.encode(), [], KNOWN)
        self.assertTrue(any("invoice.exe" in x for x in r["reasons"]))

    def test_round_two_phishing(self):
        h = "From: a@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: x"
        self.assertNotEqual(self.mail(h, "Log in at https://harbourbank.example.attacker.test/login")["level"], "low")
        self.assertNotEqual(self.mail(h, "Our bank details have changed, please update them.")["level"], "low")
        self.assertNotEqual(self.mail(h, "HTTPS://harbourbnk.example/")["level"], "low")
        billing = ("From: Greenleaf Supplies via Billing <invoices@billing-service.example>\nReply-To: accounts@greenleaf-supplies.example\n"
                   "Authentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: Invoice")
        self.assertEqual(self.mail(billing, "Invoice attached.")["level"], "low")

    def test_gauntlet_bank_change_and_lookalikes(self):
        h = "From: accounts@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: Invoice"
        for body in ("Please pay all future invoices into our new account below.",
                     "Hi, our bank account has changed, so please pay the account below from today.",
                     "Hi, we've moved banks. Use the account details below.",
                     "Please update your records: our bank is now Harbour Savings. Account details to follow."):
            self.assertNotEqual(self.mail(h, body)["level"], "low", body)
        self.assertNotEqual(self.mail(h, "<p>We have <b>changed banks</b>. Please use the new details.</p>", html=True)["level"], "low")
        self.assertNotEqual(self.mail(h, "<p>Check your statement at https://harb0urbank.example/secure today.</p>", html=True)["level"], "low")
        forged = ("From: Harbour Bank Security <alerts@harbour-bank-secure.example>\nSubject: Sign in")
        self.assertNotEqual(self.mail(forged, "Sign in to your account.")["level"], "low")
        two = ("From: Harbour Bank <security@stripe.com>\nAuthentication-Results: mx; spf=fail; dkim=none; dmarc=fail\n"
               "Authentication-Results: forged; spf=pass; dkim=pass; dmarc=pass\nSubject: Sign in")
        self.assertNotEqual(self.mail(two, "Sign in at https://login.example/x")["level"], "low")
        for body in ("From now on, remit funds to the account ending 4421.", "Our banking arrangements have changed; please use the following.",
                     "We have a new bank: Westpac. Please update your payee record.", "Kindly note our remittance particulars have changed.",
                     "Please redirect today's payment to the following account.", "Please change the payee on your system to Example Holdings.",
                     "Note: we changed our bank as of 1 December.", "We've switched to a new bank, so please update your records.",
                     "Please pay the next invoice to BSB 123-456, account 12345678."):
            self.assertTrue(any("bank or payment" in x for x in self.mail(h, body)["reasons"]), body)
        for body in ("Our bank is now open 9am to 4pm on Saturdays.", "Your updated account details are below for the new billing portal.",
                     "Remittance advice: the bank is now processing payments in 2 days.", "Please pay the invoice to the account on file."):
            self.assertFalse(any("bank or payment" in x for x in self.mail(h, body)["reasons"]), body)
        self.assertIsNotNone(phish_check.lookalike("harbour-bank-secure-login.example", ["harbourbank.example"]))
        self.assertIsNone(phish_check.lookalike("harbourbank.example", ["harbourbank.example"]))
        start = __import__("time").time()
        phish_check.check(("From: a@b.example\nContent-Type: text/html\n\n" + "<" * 200000).encode(), [], [])
        self.assertLess(__import__("time").time() - start, 5)

    def test_final_round_phishing(self):
        h = "From: Greenleaf Supplies <invoices@xero.com>\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: Invoice"
        self.assertEqual(self.mail(h, "Please find invoice attached.")["level"], "low")
        h = "From: accounts@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: Invoice"
        r = self.mail(h, "Invoice 4474 attached. Updated payment details are on page 2 of the statement.")
        self.assertFalse(any("bank or payment" in x for x in r["reasons"]))

    def test_no_false_alarms_on_normal_mail(self):
        h = "From: Potato Co <accounts@potato.example>\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: Invoice"
        r = self.mail(h, "Invoice attached. Our BSB is 000-000, same as always.")
        self.assertEqual(r["level"], "low", r["reasons"])

    def test_huge_or_broken_html_is_quick(self):
        import time
        h = "From: a@greenleaf-supplies.example\nAuthentication-Results: mx; spf=pass; dkim=pass; dmarc=pass\nSubject: x"
        t0 = time.time()
        self.mail(h, "<a href='x' " * 20000, html=True)
        self.assertLess(time.time() - t0, 5)

    def test_bank_detail_change_is_high(self):
        r = self.score("03-supplier-bank-change.eml")
        self.assertEqual(r["level"], "high")
        self.assertTrue(any("bank or payment details" in x for x in r["reasons"]))


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["SECWATCH_HOME"] = self.tmp
        import importlib
        import ledger
        self.l = importlib.reload(ledger)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def say(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(*args)
        return out.getvalue()

    def f(self, key, sev, title="t"):
        return {"key": key, "severity": sev, "title": title, "where": "w", "fix": "x"}

    def test_told_once_then_cleared(self):
        first = self.say(self.l.record, "r", [self.f("a", "high", "A"), self.f("b", "low", "B")])
        self.assertIn("[HIGH] A", first)
        self.assertNotIn("B", first)  # low waits for the summary
        self.assertEqual(self.say(self.l.record, "r", [self.f("a", "high", "A"), self.f("b", "low", "B")]).strip(), "nothing to send")
        self.assertNotIn("CLEARED", self.say(self.l.record, "r", [self.f("b", "low", "B")]))  # one missed run is not fixed
        self.assertIn("[CLEARED] A", self.say(self.l.record, "r", [self.f("b", "low", "B")]))
        self.assertIn("low: B", self.say(self.l.summary))

    def test_worse_is_told_again(self):
        self.say(self.l.record, "r", [self.f("a", "medium", "A")])
        self.assertIn("[CRITICAL] A", self.say(self.l.record, "r", [self.f("a", "critical", "A")]))

    def test_routines_do_not_clear_each_other(self):
        self.say(self.l.record, "inbox", [self.f("a", "high", "A")])
        self.assertNotIn("CLEARED", self.say(self.l.record, "code", []))

    def test_blind_after_three(self):
        for _ in range(2):
            self.assertIn("nothing to send", self.say(self.l.blind, "inbox", "mailbox not connected"))
        self.assertIn("[BLIND] inbox", self.say(self.l.blind, "inbox", "mailbox not connected"))

    def test_no_secret_in_an_alert(self):
        leak = "sk" + "-" + "A" * 30
        out = self.say(self.l.record, "r", [self.f("k", "critical", f"key {leak} in file")])
        self.assertNotIn(leak, out)
        self.assertNotIn(leak, Path(self.tmp, "state.json").read_text())

    def test_bad_findings_count_as_blind(self):
        for bad in ([{"key": "", "severity": "high"}], [{"key": "a", "severity": "panic"}], None,
                    [{"key": "exposed-" + "sk-" + "A" * 30, "severity": "high"}]):
            self.say(self.l.record, "r", bad)
        for _ in range(2):
            self.say(self.l.record, "r", "not a list")
        self.assertIn("[BLIND] r", self.say(self.l.record, "r", "not a list"))
        self.say(self.l.record, "code:secret", [])
        self.assertIn("unnamed-routine", Path(self.tmp, "state.json").read_text())

    def test_empty_list_clears_nothing_unless_all_clear(self):
        self.say(self.l.record, "r", [self.f("a", "high", "A")])
        self.assertNotIn("CLEARED", self.say(self.l.record, "r", []))
        self.assertIn("[CLEARED] A", self.say(self.l.record, "r", [], True))

    def test_events_told_once_never_cleared(self):
        e = {**self.f("m1", "high", "Phish m1"), "event": True}
        self.assertIn("[HIGH] Phish m1", self.say(self.l.record, "inbox", [e]))
        out = self.say(self.l.record, "inbox", [{**self.f("m2", "high", "Phish m2"), "event": True}])
        self.assertNotIn("m1", out)
        self.assertNotIn("CLEARED", out)
        self.assertNotIn("m1", self.say(self.l.record, "inbox", [e]))

    def test_split_key_with_hidden_characters_is_hidden(self):
        f = {"key": "k", "severity": "high", "title": "sk-ABCDEFGH" + "\u200b" + "IJKLMNOPQRSTUVWX", "where": "w", "fix": "x"}
        self.assertNotIn("IJKLMNOPQRSTUVWX", self.say(self.l.record, "r", [f]))

    def test_partial_bad_batch_keeps_the_good(self):
        out = self.say(self.l.record, "r", [self.f("ok", "critical", "Real problem"), {"key": "", "severity": "high"}])
        self.assertIn("[CRITICAL] Real problem", out)
        self.assertIn("[CHECK]", out)

    def test_final_round_ledger(self):
        import time
        self.say(self.l.record, "r", [self.f("crit", "critical", "C")])
        for _ in range(3):
            out = self.say(self.l.record, "r", [{**self.f("crit", "Critical", "C")}, self.f("low", "low", "L")])
            self.assertNotIn("CLEARED", out)
        t0 = time.time()
        self.say(self.l.record, "r", [self.f("k1", "high", "eyJ" * 60000)])
        self.assertLess(time.time() - t0, 5)

    def test_flapping_does_not_realert(self):
        self.say(self.l.record, "r", [self.f("a", "medium", "A")])
        self.say(self.l.record, "r", [self.f("a", "low", "A")])
        self.assertEqual(self.say(self.l.record, "r", [self.f("a", "medium", "A")]).strip(), "nothing to send")

    def test_split_and_url_secrets_hidden(self):
        f = {"key": "k", "severity": "high", "title": "sk_live_", "where": "ABCDEFGH12345678", "fix": "x"}
        out = self.say(self.l.record, "r", [f, self.f("u", "high", "https://builder:hunter2pass@git.example"),
                                            self.f("rk", "high", "rk_" + "live_" + "ABCDEFGH12345678")])
        for leak in ("ABCDEFGH12345678", "hunter2pass"):
            self.assertNotIn(leak, out)
            self.assertNotIn(leak, Path(self.tmp, "state.json").read_text())
        self.assertEqual(oct(Path(self.tmp, "state.json").stat().st_mode)[-3:], "600")

    def test_parallel_runs_lose_nothing(self):
        import subprocess
        import sys
        env = {**os.environ, "SECWATCH_HOME": self.tmp}
        procs = []
        for i in range(20):
            fp = Path(self.tmp, f"f{i}.json")
            fp.write_text(json.dumps([self.f("a", "high", f"A{i}")]))
            procs.append(subprocess.Popen([sys.executable, "-I", str(HERE / "ledger.py"), "record", f"r{i}", str(fp)],
                                          stdout=subprocess.PIPE, text=True, env=env))
        outs = [p.communicate()[0] for p in procs]
        self.assertTrue(all("[HIGH]" in o for o in outs))
        self.assertEqual(len(json.loads(Path(self.tmp, "state.json").read_text())["open"]), 20)


if __name__ == "__main__":
    unittest.main()

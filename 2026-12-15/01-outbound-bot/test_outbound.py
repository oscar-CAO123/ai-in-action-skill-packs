"""Offline tests for outbound.py on fictional people. No network, no LinkedIn. Run: python3 -m unittest -v test_outbound"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = "test-pin-123456"


class Outbound(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["OUTBOUND_HOME"] = self.dir
        import importlib
        import outbound
        self.o = importlib.reload(outbound)
        self.answer, self.pin = "yes", PIN
        self.o.ask = lambda prompt, secret=False: self.pin if secret else self.answer
        self.cli("set-pin")
        self.cli("campaign-add", "--name", "Test", "--note", str(HERE / "example/note.txt"),
                 "--followups", str(HERE / "example/followups.txt"))
        self.cli("import", str(HERE / "example/prospects.csv"), "--campaign", "1")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.o.main(list(args))
        return code, out.getvalue()

    def batch(self):
        return json.loads(self.cli("batch")[1])

    def approve_all(self):
        self.cli("approve-campaign", "1")
        self.cli("approve-people", "1")

    def sql(self, query, *params):
        con = self.o.db()
        con.execute(query, params)
        con.close()

    def mark(self, url, status="sent"):
        """What the invite routine does: the click-time check, then the mark."""
        con = self.o.db()
        note = con.execute("SELECT note FROM people WHERE key = ?", (self.o.url_key(url),)).fetchone()[0]
        con.close()
        self.assertEqual(self.cli("check-note", url, "--text", note)[0], 0)
        return self.cli("mark", url, status)

    def ago(self, **kw):
        return self.o.iso(self.o.now() - timedelta(**kw))

    def invite_and_accept(self):
        self.approve_all()
        url = self.batch()["people"][0]["url"]
        self.mark(url)
        self.cli("accepted", url)
        self.sql("UPDATE people SET accepted_at = ?", self.ago(hours=7))
        return url

    # ---- approval

    def test_nothing_goes_out_before_approval(self):
        self.assertEqual(self.batch()["people"], [])
        self.cli("approve-campaign", "1")
        self.assertEqual(self.batch()["people"], [])

    def test_no_means_no(self):
        self.answer = "no"
        self.cli("approve-campaign", "1")
        self.answer = "yes"
        with self.assertRaises(SystemExit):
            self.cli("approve-people", "1")
        self.assertEqual(self.batch()["people"], [])

    def test_wrong_pin_refused(self):
        self.pin = "guess-guess"
        with self.assertRaises(SystemExit) as e:
            self.cli("approve-campaign", "1")
        self.assertIn("wrong PIN", str(e.exception))
        self.assertEqual(self.batch()["people"], [])

    def test_no_keyboard_no_approval(self):
        import importlib
        o = importlib.reload(self.o)  # the real ask(): tests run without a terminal
        with self.assertRaises(SystemExit) as e:
            with contextlib.redirect_stdout(io.StringIO()):
                o.main(["approve-campaign", "1"])
        self.assertIn("person at the keyboard", str(e.exception))

    # ---- import and notes

    def test_import_skips_repeats_and_variants(self):
        _, out = self.cli("import", str(HERE / "example/prospects.csv"), "--campaign", "1")
        self.assertIn("0 queued", out)
        self.assertEqual(self.o.url_key("https://au.linkedin.com/in/%65xample-Alex-Example/"),
                         self.o.url_key("https://www.linkedin.com/in/example-alex-example"))

    def test_notes_are_personal_clean_and_complete(self):
        hidden = Path(self.dir, "hidden.csv")
        hidden.write_text("url,first_name,name,company,detail\nhttps://au.linkedin.com/in/example-kim-sample,Kim,Kim Sample,"
                          "Sample Cafe,your post\u200b about\U000e0041 weekend rosters\n", encoding="utf-8")
        self.cli("import", str(hidden), "--campaign", "1")
        self.cli("import", str(HERE / "example/formula-detail.csv"), "--campaign", "1")  # spreadsheet-formula text
        self.approve_all()
        notes = [p["note"] for p in self.batch()["people"]]
        self.assertTrue(any(n.startswith("Hi Alex") for n in notes))
        self.assertFalse(any("{" in n for n in notes))
        self.assertFalse(any("​" in n or "\U000e0041" in n for n in notes))
        self.assertTrue(any("=SUM" in n and "'=SUM" not in n for n in notes))

    def test_empty_placeholder_means_no_message(self):
        self.assertIsNone(self.o.render("Hi {first_name}, re {detail}", {"first_name": "Al", "detail": " ​ "}))

    # ---- caps

    def test_caps_and_reservations(self):
        self.approve_all()
        Path(self.dir, "settings.json").write_text(json.dumps({"per_run": 10, "per_day": 2}))
        first = self.batch()["people"]
        self.assertEqual(len(first), 2)
        self.assertEqual(self.batch()["people"], [])  # reserved people count before they are marked
        for p in first:
            self.mark(p["url"], "uncertain")  # possibly sent still counts
        self.assertEqual(self.batch()["people"], [])

    def test_settings_cannot_raise_past_ceiling(self):
        Path(self.dir, "settings.json").write_text(json.dumps({"per_run": 500, "per_day": 1000, "followup_gaps_hours": [0, 0, 0]}))
        s = self.o.settings()
        self.assertEqual(s["per_run"], self.o.CEILING["per_run"])
        self.assertEqual(s["followup_gaps_hours"], [6, 6, 6])
        Path(self.dir, "settings.json").write_text(json.dumps({"per_day": "lots"}))
        with self.assertRaises(SystemExit):
            self.o.settings()

    def test_mark_needs_a_reservation(self):
        self.approve_all()
        with self.assertRaises(SystemExit):
            self.cli("mark", "https://www.linkedin.com/in/example-alex-example", "sent")

    # ---- pause

    def test_any_pause_date_pauses_and_the_later_one_wins(self):
        self.approve_all()
        for until in ("next Thursday", "2020-01-01", "2099-12-17T16:04:00+10:00"):
            self.cli("pause", "--until", until, "--reason", "limit")
            self.assertEqual(self.batch()["people"], [], until)
        self.cli("pause", "--until", "next week", "--reason", "warning")
        until = self.o.parse(self.o.paused(self.o.db())["until"])
        self.assertGreater(until, self.o.now() + timedelta(days=29))  # the later one wins, capped at 30 days
        self.assertLessEqual(until, self.o.now() + timedelta(days=30))

    def test_pause_stops_followups(self):
        url = self.invite_and_accept()
        self.cli("approve-followups")
        self.cli("pause", "--until", "2099-01-01", "--reason", "limit")
        self.assertEqual(json.loads(self.cli("followups")[1]), [])
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)

    # ---- click-time checks

    def test_click_time_check(self):
        self.approve_all()
        p = self.batch()["people"][0]
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"].replace("'", "’"))[0], 0)
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"] + " Book a call: example.com")[0], 3)
        self.mark(p["url"])
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"])[0], 3)  # one send per reservation

    # ---- opt-outs

    def test_optout_is_forever(self):
        self.approve_all()
        url = self.batch()["people"][0]["url"]
        self.cli("optout", url)
        self.assertEqual(self.cli("check-note", url, "--text", "anything")[0], 3)
        with self.assertRaises(SystemExit):
            self.cli("mark", url, "sent")
        self.assertIn("not changed", self.cli("accepted", url)[1])
        self.cli("import", str(HERE / "example/prospects.csv"), "--campaign", "1")
        self.assertNotIn(url, [p["url"] for p in self.batch()["people"]])

    def test_optout_after_acceptance_stops_followups(self):
        url = self.invite_and_accept()
        self.cli("optout", url)
        self.cli("approve-followups")
        self.assertEqual(self.o.due_followups(self.o.db(), approved_only=False), [])

    def test_optout_any_host_and_bad_url_is_loud(self):
        self.approve_all()
        self.cli("optout", "https://au.linkedin.com/in/example-sam-sample/")
        self.assertNotIn("example-sam-sample", json.dumps(self.batch()))
        code, out = self.cli("optout", "linkedin dot com slash sam")
        self.assertEqual(code, 1)
        self.assertIn("Recorded as a hold", out)
        self.assertEqual(self.batch()["people"], [])  # nothing goes out until the owner matches it

    def test_gauntlet_failed_after_check_counts_and_pause_during_hold(self):
        self.approve_all()
        Path(self.dir, "settings.json").write_text(json.dumps({"per_run": 2, "per_day": 2}))
        for p in self.batch()["people"]:
            self.mark(p["url"], "failed")  # passed check-note first, so it may have gone out
        self.assertEqual(self.batch()["people"], [])
        code, out = self.cli("replied", "https://www.linkedin.com/messaging/thread/2-abc/")
        self.assertIn("Recorded as a hold", out)
        self.assertEqual(self.cli("pause", "--until", "2099-01-01", "--reason", "CAPTCHA")[0], 0)
        con = self.o.db()
        self.assertIsNotNone(con.execute("SELECT until FROM pause WHERE id = 1").fetchone())
        con.close()

    # ---- follow-ups

    def test_followups_wait_need_approval_and_stop_on_reply(self):
        url = self.invite_and_accept()
        self.sql("UPDATE people SET accepted_at = ?", self.ago(hours=1))
        self.assertEqual(self.o.due_followups(self.o.db(), approved_only=False), [])  # 6 hours not up
        self.sql("UPDATE people SET accepted_at = ?", self.ago(hours=7))
        self.assertEqual(json.loads(self.cli("followups")[1]), [])  # due, not approved
        self.cli("approve-followups")
        due = json.loads(self.cli("followups")[1])
        self.assertEqual(len(due), 1)
        self.assertEqual(self.cli("check-followup", url, "--text", due[0]["text"])[0], 0)
        self.assertEqual(self.cli("check-followup", url, "--text", due[0]["text"] + " x")[0], 3)
        self.cli("followup-sent", url)
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)  # stage 2 not due for 48 hours
        self.cli("replied", url)
        self.sql("UPDATE people SET last_sent_at = ?", self.ago(days=9))
        self.assertEqual(self.o.due_followups(self.o.db(), approved_only=False), [])

    # ---- renewals

    def test_renewal_once_only(self):
        self.approve_all()
        url = self.batch()["people"][0]["url"]
        self.mark(url)
        self.sql("UPDATE people SET invited_at = ?", self.ago(days=15))
        self.assertIn(url, json.loads(self.cli("renewals")[1])["withdraw_if_still_pending"])
        self.cli("withdrawn", url)
        with self.assertRaises(SystemExit):
            self.cli("requeue", url)  # 21 days not up
        self.sql("UPDATE people SET withdrawn_at = ?", self.ago(days=22))
        self.cli("requeue", url)
        self.assertNotIn(url, [p["url"] for p in self.batch()["people"]])  # needs your approval again
        self.sql("UPDATE people SET status = 'withdrawn', withdrawn_at = ?", self.ago(days=40))
        with self.assertRaises(SystemExit):
            self.cli("requeue", url)  # never a third time


    # ---- round two red team

    def test_send_needs_a_fresh_check(self):
        self.approve_all()
        p = self.batch()["people"][0]
        with self.assertRaises(SystemExit):
            self.cli("mark", p["url"], "sent")  # no check-note
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"] + "\u200b")[0], 3)
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"] + "\U000e0041")[0], 3)
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"])[0], 0)
        self.sql("UPDATE people SET checked = replace(checked, substr(checked, -20), ?)", self.ago(minutes=11))
        with self.assertRaises(SystemExit):
            self.cli("mark", p["url"], "sent")  # the pass is too old

    def test_stale_reservation_cannot_send(self):
        self.approve_all()
        p = self.batch()["people"][0]
        self.sql("UPDATE people SET leased_at = ? WHERE status = 'leased'", self.ago(hours=7))
        self.assertEqual(self.cli("check-note", p["url"], "--text", p["note"])[0], 3)

    def test_followup_sent_needs_a_check(self):
        url = self.invite_and_accept()
        self.cli("approve-followups")
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)
        text = json.loads(self.cli("followups")[1])[0]["text"]
        self.assertEqual(self.cli("check-followup", url, "--text", text)[0], 0)
        self.cli("followup-sent", url)

    def test_urls_with_hidden_or_id_forms_are_refused(self):
        self.assertIsNone(self.o.url_key("https://www.linkedin.com/in/example-sam-sample\u200b"))
        self.assertIsNone(self.o.url_key("https://www.linkedin.com/in/ACoAAB12345"))
        self.approve_all()
        code, out = self.cli("optout", "https://www.linkedin.com/in/ACoAAB12345")
        self.assertEqual(code, 1)
        self.assertIn("hold", out)
        self.assertEqual(self.batch()["people"], [])  # everything waits for the owner
        self.cli("resolve-hold", "https://www.linkedin.com/in/ACoAAB12345", "https://www.linkedin.com/in/example-sam-sample")
        urls = [p["url"] for p in self.batch()["people"]]
        self.assertTrue(urls)
        self.assertFalse(any("0002" in u for u in urls))

    def test_templates_with_hidden_chars_or_odd_placeholders_refused(self):
        for text in ("Happy to connect.\u200b", "Hi {First_Name}", "Hi {first_name2}", "Hi {first-name"):
            Path(self.dir, "n.txt").write_text(text, encoding="utf-8")
            with self.assertRaises(SystemExit, msg=text):
                self.cli("campaign-add", "--name", "x", "--note", str(Path(self.dir, "n.txt")))

    def test_followup_record_needs_a_fresh_check_of_the_same_text(self):
        url = self.invite_and_accept()
        self.cli("approve-followups")
        text = json.loads(self.cli("followups")[1])[0]["text"]
        self.cli("check-followup", url, "--text", text)
        self.sql("UPDATE people SET checked = replace(checked, substr(checked, -20), ?)", self.ago(minutes=30))
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)  # a 30-minute-old check is not proof of this send
        self.cli("check-followup", url, "--text", text)
        self.sql("UPDATE people SET checked = ? ", "followup1|" + "0" * 64 + "|" + self.o.iso(self.o.now()))
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)  # a check of some other text does not count
        self.cli("check-followup", url, "--text", text)
        self.cli("followup-sent", url)
        self.assertEqual(json.loads(self.cli("followups")[1]), [])

    def test_optout_catches_renamed_profiles(self):
        self.cli("optout", "https://www.linkedin.com/in/sam-sample-x1")
        Path(self.dir, "renamed.csv").write_text(
            "url,first_name,name,company,detail\n"
            "https://www.linkedin.com/in/sam-sample-x1-9f3k2a,Sam,Sam Sample,Sample Co,your post on rosters\n")
        _, out = self.cli("import", str(Path(self.dir, "renamed.csv")), "--campaign", "1")
        self.assertIn("0 queued", out)
        self.assertTrue(self.o.opted(self.o.db(), "linkedin.com/in/sam-sample-x1-9f3k2a"))

    def test_new_pin_on_a_used_database_needs_first_run(self):
        self.sql("DELETE FROM owner")
        with self.assertRaises(SystemExit) as e:
            self.cli("set-pin")
        self.assertIn("--first-run", str(e.exception))
        self.cli("set-pin", "--first-run")
        self.cli("approve-campaign", "1")
        self.assertIsNotNone(self.o.db().execute("SELECT approved_hash FROM campaigns WHERE id = 1").fetchone()[0])

    def test_odd_pause_dates_and_wide_braces(self):
        self.approve_all()
        self.cli("pause", "--until", "9999-12-31T23:00:00-10:00", "--reason", "warning")
        self.assertEqual(self.batch()["people"], [])
        Path(self.dir, "n.txt").write_text("Hi \uff5bfirst_name\uff5d, hello", encoding="utf-8")
        self.cli("campaign-add", "--name", "wide", "--note", str(Path(self.dir, "n.txt")))
        con = self.o.db()
        note = con.execute("SELECT note FROM campaigns WHERE name = 'wide'").fetchone()[0]
        self.assertEqual(note, "Hi {first_name}, hello")

    def test_followups_have_a_daily_cap(self):
        url = self.invite_and_accept()
        Path(self.dir, "settings.json").write_text(json.dumps({"followups_per_day": 0}))
        self.cli("approve-followups")
        self.assertEqual(json.loads(self.cli("followups")[1]), [])
        with self.assertRaises(SystemExit):
            self.cli("followup-sent", url)

    def test_blank_looking_names_are_empty(self):
        self.assertTrue(self.o.hidden_chars("Jane\ufe0f"))
        self.assertIsNone(self.o.render("Hi {first_name}, x", {"first_name": "\ufe0f\u034f"}))
        for blank in ("\u3164", "\u2800", "\u200b"):
            self.assertIsNone(self.o.render("Hi {first_name}, x", {"first_name": blank}), repr(blank))

    def test_pin_locks_after_five_wrong(self):
        self.pin = "wrong-wrong-wrong"
        for _ in range(5):
            with self.assertRaises(SystemExit):
                self.cli("approve-campaign", "1")
        self.pin = PIN
        with self.assertRaises(SystemExit) as e:
            self.cli("approve-campaign", "1")
        self.assertIn("locked", str(e.exception))

    def test_report_changes_nothing(self):
        self.approve_all()
        self.batch()
        self.sql("UPDATE people SET leased_at = ? WHERE status = 'leased'", self.ago(hours=7))
        r = json.loads(self.cli("report")[1])
        self.assertTrue(r["reservations_past_6_hours"])
        self.assertIn("leased", r["people_by_status"])


if __name__ == "__main__":
    unittest.main()

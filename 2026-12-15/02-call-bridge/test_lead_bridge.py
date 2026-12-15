"""Offline tests for the speed-to-lead bridge, both legs, over real local HTTP. Run: python3 -m unittest -v test_lead_bridge"""
import os
import unittest

import fake_lead as fl


class LeadBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base, cls.mod = fl.start_server()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        os.environ.update(fl.TEST_ENV)
        self.mod.LEADS.clear()
        self.mod.PLACED.clear()

    def lead(self, **kw):
        status, _ = fl.submit_lead(self.base, **kw)
        return status, (self.mod.PLACED[-1]["lead"] if self.mod.PLACED else None)

    def test_whole_bridge(self):
        r = fl.play(self.base, self.mod, show=lambda *_: None)
        self.assertIn("Joe Demo just sent their details. Press 1", r["owner"])
        self.assertIn('<Gather numDigits="1"', r["owner"])
        self.assertIn("<Number>+61491570156</Number>", r["connect"])
        self.assertIn('callerId="+61491570158"', r["connect"])
        self.assertEqual(self.mod.LEADS[r["lead"]]["status"], "bridged")

    def test_lead_rings_owner_not_lead(self):
        _, lead_id = self.lead()
        placed = self.mod.PLACED[-1]
        self.assertEqual(placed["To"], "+61491570157")
        self.assertIn(f"/twilio/owner/test-path-key?lead={lead_id}", placed["Url"])

    def test_offline_by_default_nothing_dials(self):
        self.assertNotEqual(os.environ.get("BRIDGE_LIVE"), "1")
        self.lead()
        self.assertEqual(len(self.mod.PLACED), 1)  # recorded in memory only

    def test_other_key_does_not_call(self):
        _, lead_id = self.lead()
        _, out = fl.twilio(self.base, "connect", lead_id, digits="2")
        self.assertNotIn("<Dial", out)
        self.assertEqual(self.mod.LEADS[lead_id]["status"], "skipped")

    def test_bridges_once_only(self):
        _, lead_id = self.lead()
        fl.twilio(self.base, "connect", lead_id, digits="1")
        _, again = fl.twilio(self.base, "connect", lead_id, digits="1")
        self.assertNotIn("<Dial", again)
        self.assertIn("already been called", again)

    def test_no_answer_keeps_lead(self):
        _, lead_id = self.lead()
        _, out = fl.twilio(self.base, "owner", lead_id)
        self.assertIn("saved for later", out)

    def test_bad_phone_refused(self):
        status, lead_id = self.lead(phone="12345")
        self.assertEqual(status, 400)
        self.assertIsNone(lead_id)

    def test_overseas_number_refused(self):
        status, _ = self.lead(phone="+1 415 555 0100")
        self.assertEqual(status, 400)

    def test_name_cleaned_before_spoken(self):
        _, lead_id = self.lead(name='<Hangup/> Joe "Demo" 123')
        _, out = fl.twilio(self.base, "owner", lead_id)
        self.assertNotIn("<Hangup/> Joe", out)
        self.assertIn("Hangup Joe Demo just sent", out)

    def test_wrong_form_key_404(self):
        status, _ = fl.submit_lead(self.base, key="wrong")
        self.assertEqual(status, 404)
        self.assertEqual(self.mod.PLACED, [])

    def test_wrong_twilio_key_or_account_404(self):
        _, lead_id = self.lead()
        self.assertEqual(fl.twilio(self.base, "owner", lead_id, key="wrong")[0], 404)
        self.assertEqual(fl.twilio(self.base, "connect", lead_id, digits="1", account="ACother")[0], 404)

    def test_unknown_lead_does_not_dial(self):
        _, out = fl.twilio(self.base, "connect", "made-up-id", digits="1")
        self.assertNotIn("<Dial", out)

    def test_no_tunnel_mode_sends_inline_twiml(self):
        os.environ["PRESS1_URL"] = "https://press1-0000.twil.io/press1"
        try:
            self.lead()
        finally:
            del os.environ["PRESS1_URL"]
        placed = self.mod.PLACED[-1]
        self.assertNotIn("Url", placed)
        self.assertLess(len(placed["Twiml"]), 4000)
        self.assertIn('action="https://press1-0000.twil.io/press1?lead=%2B61491570156"', placed["Twiml"])
        self.assertIn("Joe Demo just sent their details", placed["Twiml"])

    def test_live_call_shape_with_network_stubbed(self):
        sent = []

        class Resp:
            status = 201
            def read(self): return b'{"sid": "CA1"}'
            def __enter__(self): return self
            def __exit__(self, *a): return False

        real = self.mod._urlopen
        self.mod._urlopen = lambda req, timeout=0: (sent.append(req), Resp())[1]
        os.environ.update({"BRIDGE_LIVE": "1", "PRESS1_URL": "https://press1-0000.twil.io/press1",
                           "TWILIO_AUTH_TOKEN": "fake-token"})
        try:
            status, _ = fl.submit_lead(self.base)
        finally:
            self.mod._urlopen = real
            for k in ("BRIDGE_LIVE", "PRESS1_URL", "TWILIO_AUTH_TOKEN"):
                os.environ.pop(k, None)
        self.assertEqual(status, 200)
        self.assertEqual(len(sent), 1)
        req = sent[0]
        self.assertTrue(req.full_url.endswith("/Accounts/ACtest000000000000000000000000000/Calls.json"))
        self.assertTrue(req.headers["Authorization"].startswith("Basic "))
        body = req.data.decode()
        self.assertIn("To=%2B61491570157", body)
        self.assertIn("From=%2B61491570158", body)
        self.assertIn("Twiml=", body)
        self.assertEqual(self.mod.PLACED, [])  # live path does not record, it calls

    def test_offline_never_touches_network(self):
        real = self.mod._urlopen
        self.mod._urlopen = lambda *a, **k: self.fail("network call while offline")
        try:
            self.lead()
        finally:
            self.mod._urlopen = real

    def form_post(self, data, origin=None):
        import json, urllib.request, urllib.error
        h = {"Content-Type": "application/json"}
        if origin:
            h["Origin"] = origin
        req = urllib.request.Request(self.base + "/demo/lead", data=json.dumps(data).encode(), method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_form_page_served_offline(self):
        import urllib.request
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            page = r.read().decode()
        self.assertIn("Get a call back", page)
        self.assertIn("Offline demo: nothing dials.", page)
        self.assertNotIn("{{", page)

    def test_form_submit_rings_owner_and_press1_dials_typed_number(self):
        self.assertEqual(self.form_post({"name": "Demo Lead", "phone": "0491 570 110"}, origin=self.base), 200)
        lead_id = self.mod.PLACED[-1]["lead"]
        _, owner = fl.twilio(self.base, "owner", lead_id)
        self.assertIn("Demo Lead just sent their details", owner)
        _, connect = fl.twilio(self.base, "connect", lead_id, digits="1")
        self.assertIn("<Number>+61491570110</Number>", connect)

    def test_form_refuses_other_origins(self):
        self.assertEqual(self.form_post({"name": "X", "phone": "0491570156"}, origin="https://evil.example"), 404)
        self.assertEqual(self.mod.PLACED, [])

    def test_form_bad_phone(self):
        self.assertEqual(self.form_post({"name": "X", "phone": "123"}), 400)

    def test_one_lead_window(self):
        os.environ["ONE_LEAD"] = "1"
        try:
            self.assertEqual(self.form_post({"name": "A", "phone": "0491570156"}), 200)
            self.assertEqual(self.form_post({"name": "B", "phone": "0491570313"}), 409)
        finally:
            del os.environ["ONE_LEAD"]
        self.assertEqual(len(self.mod.PLACED), 1)

    def test_voice_names_are_twilio_listed(self):
        # Twilio's en-AU Polly list (docs, Oct 2026): Nicole, Olivia-Generative, Olivia-Neural, Russell. Bare "Olivia" errors.
        import re
        listed = {"Polly.Nicole", "Polly.Olivia-Generative", "Polly.Olivia-Neural", "Polly.Russell"}
        here = os.path.dirname(os.path.abspath(__file__))
        for f in ("lead_bridge.py", os.path.join("twilio-function", "press1.js")):
            voices = set(re.findall(r'"(Polly\.[A-Za-z\-]+)', open(os.path.join(here, f)).read()))
            self.assertTrue(voices, f)
            self.assertLessEqual(voices, listed, f)

    def test_log_never_shows_keys(self):
        for path in ("/lead/test-form-key", "/twilio/owner/test-path-key?lead=abc", "/twilio/connect/test-path-key?lead=abc"):
            line = self.mod.log_line("POST", path, "200")
            self.assertNotIn("test-", line)
            self.assertNotIn("abc", line)

    def test_off_switch(self):
        os.environ["BRIDGE_ENABLED"] = "0"
        status, _ = fl.submit_lead(self.base)
        self.assertEqual(status, 503)
        self.assertEqual(self.mod.PLACED, [])


if __name__ == "__main__":
    unittest.main()

"""Offline test of the one-batch go-live script with every network call stubbed. Nothing reaches Twilio."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout

import go_live_once as g
import lead_bridge as lb

ENV = {"BRIDGE_LIVE": "1", "TWILIO_ACCOUNT_SID": "ACtest", "TWILIO_AUTH_TOKEN": "fake", "TWILIO_NUMBER": "+61491570158",
       "OWNER_PHONE": "+61491570157", "LEAD_PHONE": "+61491570156", "BRIDGE_ENABLED": "1"}


class Resp:
    def __init__(self, status, data):
        self.status, self._d = status, json.dumps(data).encode()
    def read(self): return self._d
    def __enter__(self): return self
    def __exit__(self, *a): return False


class GoLive(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in list(ENV) + ["PRESS1_URL", "ONE_LEAD", "FORM_PORT"]}
        os.environ.update(ENV)
        os.environ.pop("PRESS1_URL", None)
        self.calls, self.account, self.numbers, self.rerun = [], "active", ["+61491570158"], False
        self.real = (g._urlopen, lb._urlopen, g.time.sleep)
        g.time.sleep = lambda *_: None
        g._urlopen = lb._urlopen = self.fake
        lb.LEADS.clear()
        lb.LAST_CALL_SID = None

    def tearDown(self):
        g._urlopen, lb._urlopen, g.time.sleep = self.real
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def fake(self, req, timeout=0):
        u, m = req.full_url, req.get_method()
        self.calls.append((m, u.split("?")[0]))
        if u.endswith("/Accounts/ACtest.json"):
            return Resp(200, {"status": self.account})
        if "IncomingPhoneNumbers" in u:
            return Resp(200, {"incoming_phone_numbers": [{"phone_number": n} for n in self.numbers]})
        if m == "GET" and u.endswith("/Services"):
            return Resp(200, {"services": [{"sid": "ZS1", "unique_name": "call-bridge"}] if self.rerun else []})
        if m == "GET" and u.endswith("/Environments"):
            return Resp(200, {"environments": [{"sid": "ZE1", "unique_name": "demo",
                                                "domain_name": "call-bridge-1234-demo.twil.io"}] if self.rerun else []})
        if m == "GET" and u.endswith("/Variables"):
            return Resp(200, {"variables": [{"key": "TWILIO_NUMBER"}] if self.rerun else []})
        if m == "GET" and u.endswith("/Functions"):
            return Resp(200, {"functions": [{"sid": "ZH1", "friendly_name": "press1"}] if self.rerun else []})
        if u.endswith("/Services"):
            return Resp(201, {"sid": "ZS1"})
        if u.endswith("/Environments"):
            return Resp(201, {"sid": "ZE1", "domain_name": "call-bridge-1234-demo.twil.io"})
        if u.endswith("/Variables"):
            return Resp(201, {"sid": "ZV1"})
        if u.endswith("/Functions"):
            return Resp(201, {"sid": "ZH1"})
        if u.endswith("/Versions"):
            self.upload = req.data
            return Resp(201, {"sid": "ZN1"})
        if u.endswith("/Builds"):
            return Resp(201, {"sid": "ZB1"})
        if u.endswith("/Status"):
            return Resp(200, {"status": "completed"})
        if u.endswith("/Deployments"):
            return Resp(201, {"sid": "ZD1"})
        if u.endswith("/Calls.json") and m == "POST":
            self.call_body = req.data.decode()
            return Resp(201, {"sid": "CA1"})
        if u.endswith("/Calls/CA1.json"):
            self.polls = getattr(self, "polls", 0) + 1
            if self.polls < 2:
                return Resp(200, {"status": "in-progress", "price": None})
            return Resp(200, {"status": "completed", "duration": "130", "price": "-0.22500", "price_unit": "USD"})
        if "/Calls.json" in u and "ParentCallSid=CA1" in u:
            return Resp(200, {"calls": [{"status": "completed", "duration": "110", "price": "-0.15000", "price_unit": "USD"}]})
        return Resp(404, {})

    def run_main(self, argv=("x", "--yes")):
        out = io.StringIO()
        with redirect_stdout(out):
            code = g.main(list(argv))
        return code, out.getvalue()

    def test_full_batch_in_order(self):
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        writes = [u.rsplit("/", 1)[-1] for m, u in self.calls if m == "POST"]
        self.assertEqual(writes, ["Services", "Environments", "Variables", "Functions", "Versions", "Builds",
                                  "Deployments", "Calls.json"])
        after = self.calls[[u for _, u in self.calls].index(next(u for m, u in self.calls if u.endswith("/Calls.json"))) + 1:]
        self.assertTrue(all(m == "GET" for m, _ in after))  # after the call: reads only
        self.assertIn("owner leg: completed, 130 s, price -0.22500 USD", out)
        self.assertIn("lead leg: completed, 110 s, price -0.15000 USD", out)
        self.assertIn("total: 0.3750 USD", out)
        self.assertIn(b'name="Visibility"\r\n\r\nprotected', self.upload)
        self.assertIn("press1.twil.io".replace("press1.", "call-bridge-1234-demo."), self.call_body.replace("%2F", "/").replace("%3A", ":"))
        self.assertNotIn("fake", out)  # never prints the token

    def test_form_mode_one_lead_then_cost(self):
        import socket, threading, urllib.request
        sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
        os.environ["FORM_PORT"] = str(port)
        os.environ.pop("LEAD_PHONE", None)
        os.environ.pop("PUBLIC_URL", None)  # the one-time form is local only; a public address turns it off
        result = {}
        t = threading.Thread(target=lambda: result.update(zip(("code", "out"), self.run_main(("x", "--yes", "--form")))))
        real_open = self.real[0]
        t.start()
        for _ in range(50):  # wait for the form to come up
            try:
                with real_open(f"http://127.0.0.1:{port}/", timeout=1) as r:
                    page = r.read().decode()
                break
            except OSError:
                import time; time.sleep(0.1)
        self.assertIn("Live: this will place real calls.", page)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/demo/lead", method="POST",
                                     data=b'{"name": "Demo Lead", "phone": "+61 491 570 110"}',
                                     headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
        with real_open(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        t.join(20)
        os.environ.pop("FORM_PORT", None)
        self.assertEqual(result.get("code"), 0, result.get("out"))
        self.assertIn("lead in: owner call ringing owner", result["out"])
        self.assertIn("lead%3D%252B61491570110", self.call_body)  # press-1 URL carries the typed number
        self.assertIn("To=%2B61491570157", self.call_body)       # rings the owner
        self.assertIn("total: 0.3750 USD", result["out"])

    def test_rerun_reuses_service_and_redeploys_new_code(self):
        self.rerun = True
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        writes = [u.rsplit("/", 1)[-1] for m, u in self.calls if m == "POST"]
        self.assertEqual(writes, ["Versions", "Builds", "Deployments", "Calls.json"])
        self.assertIn(b"Polly.Olivia-Neural", self.upload)
        self.assertIn("Polly.Olivia-Neural", __import__("urllib.parse").parse.unquote_plus(self.call_body))

    def test_stops_before_deploy_if_key_check_fails(self):
        self.account = "suspended"
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("stopped", out)

    def test_stops_before_deploy_if_number_not_on_account(self):
        self.numbers = ["+61491570737"]
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(len(self.calls), 2)
        self.assertIn("not on this account", out)

    def test_refuses_without_yes_or_live(self):
        self.assertEqual(self.run_main(("x",))[0], 1)
        os.environ["BRIDGE_LIVE"] = "0"
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()

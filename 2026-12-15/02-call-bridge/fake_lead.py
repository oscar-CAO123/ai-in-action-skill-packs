"""Fake lead: plays the whole speed-to-lead bridge offline. No Twilio, no real numbers, nothing dials.

A lead form posts, the bridge "rings" the owner (recorded, not dialled), the owner hears the line, presses 1, and the
bridge answers with the Dial to the lead. Run: python3 fake_lead.py
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

TEST_ENV = {
    "BRIDGE_ENABLED": "1",
    "BRIDGE_LIVE": "0",
    "FORM_KEY": "test-form-key",
    "TWILIO_PATH_KEY": "test-path-key",
    "TWILIO_ACCOUNT_SID": "ACtest000000000000000000000000000",
    "TWILIO_NUMBER": "+61491570158",
    "OWNER_PHONE": "+61491570157",
    "PUBLIC_URL": "https://bridge.example.test",
    "TWILIO_AUTH_TOKEN": "test-only-" "auth-token-not-real",
}


def start_server():
    os.environ.update(TEST_ENV)
    import lead_bridge
    server = ThreadingHTTPServer(("127.0.0.1", 0), lead_bridge.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}", lead_bridge


def post(url, data, as_json=False, headers=None):
    body = json.dumps(data).encode() if as_json else urllib.parse.urlencode(data).encode()
    ctype = "application/json" if as_json else "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": ctype, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def submit_lead(base, name="Joe Demo", phone="0491 570 156", key=TEST_ENV["FORM_KEY"]):
    return post(f"{base}/lead/{key}", {"name": name, "phone": phone}, as_json=True)


def twilio(base, step, lead_id, digits=None, key=TEST_ENV["TWILIO_PATH_KEY"], account=TEST_ENV["TWILIO_ACCOUNT_SID"]):
    form = {"AccountSid": account, "CallSid": "CAfake"}
    if digits is not None:
        form["Digits"] = digits
    path = f"/twilio/{step}/{key}?lead={lead_id}"
    data = os.environ.get("PUBLIC_URL", "").rstrip("/") + path + "".join(k + form[k] for k in sorted(form))
    token = os.environ.get("TWILIO_AUTH_TOKEN", "")
    sig = base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return post(base + path, form, headers={"X-Twilio-Signature": sig})  # signed the way Twilio signs


def said(twiml):
    return " / ".join(re.findall(r"<Say[^>]*>(.*?)</Say>", twiml))


def play(base, mod, show=print):
    t0 = time.time()
    status, _ = submit_lead(base)
    show(f"[form] lead 'Joe Demo' submitted: {status}")
    placed = mod.PLACED[-1]
    lead_id = placed["lead"]
    show(f"[bridge] rings the owner {placed['To']} from {placed['From']} (recorded, not dialled)")
    _, owner = twilio(base, "owner", lead_id)
    show(f"[owner hears] {said(owner).split(' / ')[0]}")
    show("[owner] presses 1")
    _, connect = twilio(base, "connect", lead_id, digits="1")
    dialled = re.search(r"<Number>(.*?)</Number>", connect)
    show(f"[bridge] {said(connect)} Dials {dialled.group(1) if dialled else 'nobody'} and joins the two calls.")
    show(f"[speed] form to bridge in {time.time() - t0:.2f} s here (a real call adds the owner's ring and answer)")
    return {"owner": owner, "connect": connect, "lead": lead_id}


if __name__ == "__main__":
    server, base, mod = start_server()
    try:
        play(base, mod)
    finally:
        server.shutdown()

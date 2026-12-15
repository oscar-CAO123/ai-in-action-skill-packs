"""One run, only when you choose: key check, number check, press-1 Function deploy, one test call.

Stops before deploying if either check fails. Prints statuses and ids only, never a key or a raw response.
Needs --yes, BRIDGE_LIVE=1, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN (from your password manager), TWILIO_NUMBER, OWNER_PHONE, LEAD_PHONE.
"""
import base64
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "https://api.twilio.com/2010-04-01"
SERVERLESS = "https://serverless.twilio.com/v1"
UPLOAD = "https://serverless-upload.twilio.com/v1"
HERE = os.path.dirname(os.path.abspath(__file__))
_urlopen = urllib.request.urlopen  # every network call goes through here; tests swap it


class Stop(Exception):
    pass


def env(k):
    return os.environ.get(k, "").strip()


def auth():
    raw = f"{env('TWILIO_ACCOUNT_SID')}:{env('TWILIO_AUTH_TOKEN')}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def request(method, url, form=None, body=None, ctype=None):
    data, headers = None, auth()
    if form is not None:
        data, headers["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
    elif body is not None:
        data, headers["Content-Type"] = body, ctype
    try:
        with _urlopen(urllib.request.Request(url, data=data, method=method, headers=headers), timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def must(step, status, data, ok=(200, 201)):
    if status not in ok:
        raise Stop(f"{step} failed: HTTP {status}")
    print(f"{step}: ok", flush=True)
    return data


def multipart(fields, filename, content):
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="Content"; filename="{filename}"\r\n'
                 f'Content-Type: application/javascript\r\n\r\n')
    return "".join(parts).encode() + content + f"\r\n--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def checks():
    sid, number = env("TWILIO_ACCOUNT_SID"), env("TWILIO_NUMBER")
    acct = must("key check", *request("GET", f"{API}/Accounts/{sid}.json"))
    if acct.get("status") != "active":
        raise Stop(f"key check: account status is {acct.get('status')!r}, not active")
    nums = must("number check", *request("GET", f"{API}/Accounts/{sid}/IncomingPhoneNumbers.json?"
                                         + urllib.parse.urlencode({"PhoneNumber": number})))
    if not any(n.get("phone_number") == number for n in nums.get("incoming_phone_numbers", [])):
        raise Stop(f"number check: {number} is not on this account")


def existing(url, key, field, value):
    """The first item in a Twilio list whose field equals value, or None."""
    status, data = request("GET", url)
    if status != 200:
        return None
    return next((x for x in data.get(key, []) if x.get(field) == value), None)


def deploy(wait=2.0, tries=30):
    """Create the service on the first run; on a rerun reuse it and only upload, build and deploy the new code."""
    found = existing(f"{SERVERLESS}/Services", "services", "unique_name", "call-bridge")
    if found:
        svc = found["sid"]
        print("service: reused", flush=True)
    else:
        svc = must("service", *request("POST", f"{SERVERLESS}/Services", form={
            "UniqueName": "call-bridge", "FriendlyName": "Call bridge", "IncludeCredentials": "false"}))["sid"]
    envr = existing(f"{SERVERLESS}/Services/{svc}/Environments", "environments", "unique_name", "demo")
    if envr:
        print("environment: reused", flush=True)
    else:
        envr = must("environment", *request("POST", f"{SERVERLESS}/Services/{svc}/Environments",
                                            form={"UniqueName": "demo", "DomainSuffix": "demo"}))
    if existing(f"{SERVERLESS}/Services/{svc}/Environments/{envr['sid']}/Variables", "variables", "key", "TWILIO_NUMBER"):
        print("variable: reused", flush=True)
    else:
        must("variable", *request("POST", f"{SERVERLESS}/Services/{svc}/Environments/{envr['sid']}/Variables",
                                  form={"Key": "TWILIO_NUMBER", "Value": env("TWILIO_NUMBER")}))
    found_fn = existing(f"{SERVERLESS}/Services/{svc}/Functions", "functions", "friendly_name", "press1")
    if found_fn:
        fn = found_fn["sid"]
        print("function: reused", flush=True)
    else:
        fn = must("function", *request("POST", f"{SERVERLESS}/Services/{svc}/Functions", form={"FriendlyName": "press1"}))["sid"]
    code = open(os.path.join(HERE, "twilio-function", "press1.js"), "rb").read()
    body, ctype = multipart({"Path": "/press1", "Visibility": "protected"}, "press1.js", code)
    ver = must("upload", *request("POST", f"{UPLOAD}/Services/{svc}/Functions/{fn}/Versions", body=body, ctype=ctype))["sid"]
    build = must("build", *request("POST", f"{SERVERLESS}/Services/{svc}/Builds", form={"FunctionVersions": ver}))["sid"]
    for _ in range(tries):
        _, b = request("GET", f"{SERVERLESS}/Services/{svc}/Builds/{build}/Status")
        if b.get("status") == "completed":
            break
        if b.get("status") == "failed":
            raise Stop("build failed")
        time.sleep(wait)
    else:
        raise Stop("build did not finish in time")
    must("deploy", *request("POST", f"{SERVERLESS}/Services/{svc}/Environments/{envr['sid']}/Deployments", form={"BuildSid": build}))
    return f"https://{envr['domain_name']}/press1"


DONE = {"completed", "busy", "no-answer", "failed", "canceled"}


def call_report(sid, wait=10.0, tries=60):
    """Wait for both legs to end and Twilio to price them, then print status, seconds and price. Read only."""
    acct = env("TWILIO_ACCOUNT_SID")
    legs = []
    for _ in range(tries):
        _, parent = request("GET", f"{API}/Accounts/{acct}/Calls/{sid}.json")
        _, kids = request("GET", f"{API}/Accounts/{acct}/Calls.json?" + urllib.parse.urlencode({"ParentCallSid": sid}))
        legs = [("owner leg", parent)] + [("lead leg", k) for k in kids.get("calls", [])]
        if all(l.get("status") in DONE and l.get("price") is not None for _, l in legs):
            break
        time.sleep(wait)
    total = 0.0
    for name, l in legs:
        price = l.get("price")
        total += abs(float(price)) if price is not None else 0.0
        print(f"{name}: {l.get('status')}, {l.get('duration')} s, price {price} {l.get('price_unit') or ''}".rstrip(), flush=True)
    if len(legs) == 1:
        print("lead leg: none (1 was not pressed, or the owner did not answer)", flush=True)
    print(f"total: {total:.4f} {legs[0][1].get('price_unit') or 'USD'}" + ("" if all(l.get("price") is not None for _, l in legs)
          else " (some legs not priced yet)"), flush=True)


def serve_form_once(lead_bridge, port=None, minutes=15, poll=1.0):
    """Serve the demo form on 127.0.0.1 until ONE lead has rung the owner (or time runs out), then stop serving."""
    from http.server import ThreadingHTTPServer
    port = int(env("FORM_PORT") or 8765) if port is None else port
    os.environ.update({"BRIDGE_ENABLED": "1", "ONE_LEAD": "1"})
    server = ThreadingHTTPServer(("127.0.0.1", port), lead_bridge.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"form ready: http://127.0.0.1:{server.server_address[1]}/ (one lead, {minutes} min)", flush=True)
    end = time.time() + minutes * 60
    try:
        while time.time() < end and not lead_bridge.LEADS:
            time.sleep(poll)
        time.sleep(poll)  # let the owner call request finish
    finally:
        server.shutdown()
    if not lead_bridge.LEADS:
        raise Stop("no lead submitted in time; nothing dialled")
    print(f"lead in: owner call {next(iter(lead_bridge.LEADS.values()))['status']}", flush=True)
    return server


def main(argv):
    need = ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_NUMBER", "OWNER_PHONE"] + ([] if "--form" in argv else ["LEAD_PHONE"])
    missing = [k for k in need if not env(k)]
    if "--yes" not in argv or env("BRIDGE_LIVE") != "1" or missing:
        print(f"refused: needs --yes, BRIDGE_LIVE=1 and {missing or 'all set'}")
        return 1
    try:
        checks()
        os.environ["PRESS1_URL"] = deploy()
        print("press1 deployed", flush=True)
        import lead_bridge
        if "--form" in argv:
            serve_form_once(lead_bridge)
        else:
            import live_test_call
            live_test_call.main(argv)
        if lead_bridge.LAST_CALL_SID:
            call_report(lead_bridge.LAST_CALL_SID)
        return 0
    except Stop as e:
        print(f"stopped: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

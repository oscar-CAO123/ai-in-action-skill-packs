"""Read-only: Twilio debugger alerts from the last hour, plus the deployed press-1 Function's path and visibility.

Prints error codes, short alert text, the failing URL without its query, and the call status. Never prints keys.
"""
import datetime as dt
import json
import re
import urllib.parse

import go_live_once as g

MONITOR = "https://monitor.twilio.com/v1"
_print = print


def print(*args, **kw):  # every line goes through the mask, so no path key reaches the screen
    _print(*(re.sub(r"/(twilio/owner|twilio/connect|lead)/[^/?#\"'\s]+", r"/\1/***", str(a)) for a in args), **kw)


def short(text, n=400):
    text = urllib.parse.unquote_plus(text or "")
    return text if len(text) <= n else text[:n] + "..."


def extras():
    acct, num = g.env("TWILIO_ACCOUNT_SID"), g.env("TWILIO_NUMBER")
    s, a = g.request("GET", f"{g.API}/Accounts/{acct}.json")
    print(f"account: HTTP {s}, status {a.get('status')}, type {a.get('type')}")
    s, n = g.request("GET", f"{g.API}/Accounts/{acct}/IncomingPhoneNumbers.json?" + urllib.parse.urlencode({"PhoneNumber": num}))
    for x in n.get("incoming_phone_numbers", []):
        print("number:", json.dumps({k: x.get(k) for k in ("status", "capabilities", "voice_url", "voice_method",
              "voice_application_sid", "emergency_status", "address_requirements", "bundle_sid", "trunk_sid")}))
    s, p = g.request("GET", "https://voice.twilio.com/v1/DialingPermissions/Countries/AU")
    print("AU dialing permissions:", s, json.dumps({k: p.get(k) for k in ("low_risk_numbers_enabled",
          "high_risk_special_numbers_enabled", "high_risk_tollfraud_numbers_enabled")}))
    s, c = g.request("GET", f"{g.API}/Accounts/{acct}/Calls.json?" + urllib.parse.urlencode({"From": num, "PageSize": 3}))
    for call in c.get("calls", []):
        sid = call["sid"]
        print("call:", json.dumps({k: call.get(k) for k in ("sid", "status", "direction", "duration", "price",
              "price_unit", "start_time", "answered_by")}))
        _, nt = g.request("GET", f"{g.API}/Accounts/{acct}/Calls/{sid}/Notifications.json")
        for x in nt.get("notifications", []):
            print("  notification:", json.dumps({"code": x.get("error_code"), "level": x.get("log")
                  , "text": short(x.get("message_text"))}))
        _, ev = g.request("GET", f"{g.API}/Accounts/{acct}/Calls/{sid}/Events.json")
        for x in ev.get("events", [])[:10]:
            req, resp = x.get("request") or {}, x.get("response") or {}
            print("  event:", json.dumps({"url": (req.get("url") or "").split("?")[0], "method": req.get("method"),
                  "status": resp.get("status_code"), "body": short(resp.get("response_body"), 300)}))


def main():
    extras()
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    status, data = g.request("GET", f"{MONITOR}/Alerts?" + urllib.parse.urlencode({"StartDate": since, "PageSize": 20}))
    print(f"alerts list: HTTP {status}, {len(data.get('alerts', []))} alerts")
    for a in data.get("alerts", []):
        s2, d = g.request("GET", f"{MONITOR}/Alerts/{a['sid']}")
        url = re.sub(r"/(twilio/owner|twilio/connect|lead)/[^/?#]+", r"/\1/***", (d.get("request_url") or "").split("?")[0])
        print(json.dumps({"code": d.get("error_code"), "level": d.get("log_level"), "when": d.get("date_created"),
                          "resource": (d.get("resource_sid") or "")[-6:], "url": url,
                          "method": d.get("request_method"), "text": short(d.get("alert_text")),
                          "response": short(d.get("response_body"), 300)}))
        sid = d.get("resource_sid") or ""
        if sid.startswith("CA"):
            s3, c = g.request("GET", f"{g.API}/Accounts/{g.env('TWILIO_ACCOUNT_SID')}/Calls/{sid}.json")
            print(f"  call {sid[-6:]}: {c.get('status')}, {c.get('duration')} s, price {c.get('price')} {c.get('price_unit') or ''}")
    s4, svcs = g.request("GET", f"{g.SERVERLESS}/Services")
    for svc in svcs.get("services", []):
        if svc.get("unique_name") != "call-bridge":
            continue
        _, envs = g.request("GET", f"{g.SERVERLESS}/Services/{svc['sid']}/Environments")
        _, fns = g.request("GET", f"{g.SERVERLESS}/Services/{svc['sid']}/Functions")
        for e in envs.get("environments", []):
            print(f"environment: {e.get('unique_name')} domain {e.get('domain_name')} build {e.get('build_sid')}")
        for f in fns.get("functions", []):
            _, vers = g.request("GET", f"{g.SERVERLESS}/Services/{svc['sid']}/Functions/{f['sid']}/Versions")
            for v in vers.get("function_versions", [])[:1]:
                print(f"function: path {v.get('path')} visibility {v.get('visibility')}")


if __name__ == "__main__":
    main()

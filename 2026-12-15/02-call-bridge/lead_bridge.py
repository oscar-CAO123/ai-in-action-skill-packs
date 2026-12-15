"""Speed-to-lead call bridge. A new lead rings YOUR phone first; press 1 and you are put through to them.
Twilio only, no AI voice needed.

Flow
  1. POST /lead/<FORM_KEY>             a lead form posts name + phone. We save it and ring the OWNER's phone.
  2. POST /twilio/owner/<PATH_KEY>     Twilio asks what to say when the owner answers: "<name> just sent their
                                        details. Press 1 to call them now." (Say + Gather, one digit)
  3. POST /twilio/connect/<PATH_KEY>   owner pressed a key. 1 = Dial the lead's number from our Twilio number and
                                        bridge the two; anything else = hang up. Each lead is bridged once.
  GET  /health

Guardrails (code decides): secret path keys, Twilio account id check, off switch, AU numbers only, lead names cleaned
before they are spoken, one bridge per lead, nothing logged but the path. The only network call is placing the owner
call, and it runs only when BRIDGE_LIVE=1 (default off: calls are recorded in memory, nothing dials).
"""
import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer



def clean(text, limit):
    """Strip control characters and cap the length of anything a lead typed."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(text or "")).strip()
    return text[:limit]


def au_phone(raw):
    """An Australian number in E.164 (+61...), or None. Change this for another country."""
    digits = re.sub(r"[^0-9+]", "", str(raw or ""))
    if digits.startswith("+61"):
        rest = digits[3:]
    elif digits.startswith("61") and len(digits) == 11:
        rest = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        rest = digits[1:]
    else:
        return None
    return "+61" + rest if re.fullmatch(r"[2-478][0-9]{8}", rest) else None

TWILIO_API = "https://api.twilio.com/2010-04-01"
_urlopen = urllib.request.urlopen  # the only network call; tests swap this
def _num(raw, default):
    """A cap from the environment. Blank uses the default; anything that is not a plain whole number refuses every call."""
    raw = str(raw or "").strip()
    if not raw:
        return default
    return int(raw) if re.fullmatch(r"[0-9]{1,4}", raw) else 0


LEADS = {}            # lead id -> {name, phone, at, rang_at, bridged_at, status}
PLACED = []           # owner calls placed while BRIDGE_LIVE is off (what would have dialled)
LAST_CALL_SID = None  # the owner call Twilio created (live only), for the cost read
_lock = threading.Lock()
NAME_OK = re.compile(r"[^A-Za-z .'\-]")


def env(name, default=""):
    return os.environ.get(name, default).strip()


def xml(body):
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'


def say(text):
    voice = env("SAY_VOICE", "Polly.Olivia-Neural")  # fallback after a 13520: SAY_VOICE=none uses Twilio's default
    attr = "" if voice == "none" else f' voice="{html.escape(voice)}"'
    return f'<Say{attr}>{html.escape(text)}</Say>'


def spoken_name(raw):
    name = NAME_OK.sub("", clean(raw, 60)).strip()
    return name or "A new lead"


# ---------------------------------------------------------------- placing the owner call (the one network call)

def place_owner_call(lead_id):
    """Ring the owner. Offline unless BRIDGE_LIVE=1; then it calls Twilio's Calls API.

    Two ways for Twilio to reach the press-1 step:
      PRESS1_URL set (no tunnel): the owner call carries its TwiML inline, and the Gather posts to a Protected Twilio
        Function (twilio-function/press1.js) that dials the lead. Nothing on this Mac needs to be public.
      PUBLIC_URL set (tunnel): Twilio fetches /twilio/owner and /twilio/connect from this server.
    """
    owner = au_phone(env("OWNER_PHONE"))
    if not owner:  # the phone that rings first must pass the same Australian-number rule as every lead
        return False
    call = {"To": owner, "From": env("TWILIO_NUMBER"), "Timeout": "20"}
    if env("PRESS1_URL"):
        lead = LEADS[lead_id]
        action = f"{env('PRESS1_URL')}?lead={urllib.parse.quote(lead['phone'])}"
        call["Twiml"] = owner_answers(lead_id, action=action)
        if len(call["Twiml"]) > 4000:  # Twilio's limit for inline TwiML
            return False
    else:
        call["Url"] = f"{env('PUBLIC_URL')}/twilio/owner/{env('TWILIO_PATH_KEY')}?lead={lead_id}"
    if env("BRIDGE_LIVE") != "1":
        with _lock:
            PLACED.append({"lead": lead_id, **call})
        return True
    sid, token = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
    req = urllib.request.Request(f"{TWILIO_API}/Accounts/{sid}/Calls.json", method="POST",
                                 data=urllib.parse.urlencode(call).encode(), headers={
                                     "Authorization": "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode()})
    try:
        with _urlopen(req, timeout=10) as r:
            global LAST_CALL_SID
            LAST_CALL_SID = (json.loads(r.read() or b"{}") or {}).get("sid")
            with _lock:
                LEADS[lead_id]["call_sid"] = LAST_CALL_SID
            return r.status in (200, 201)
    except Exception as e:
        print("owner call failed", type(e).__name__, flush=True)
        return False


# ---------------------------------------------------------------- the three steps

def new_lead(fields):
    if env("BRIDGE_ENABLED") != "1":
        return 503, {"ok": False, "error": "off"}
    phone = au_phone(fields.get("phone"))
    if not phone:
        return 400, {"ok": False, "error": "phone"}
    lead_id = secrets.token_urlsafe(12)
    with _lock:
        recent = [x for x in LEADS.values() if x["phone"] == phone and time.time() - x["at"] < 600]
        if recent:  # the same number again within 10 minutes: you were already rung
            return 200, {"ok": True, "duplicate": True}
        if env("ONE_LEAD") == "1" and LEADS:  # live demo window: one owner call, then refuse
            return 409, {"ok": False, "error": "one lead only"}
        if (sum(1 for x in LEADS.values() if time.time() - x["at"] < 86400) >= _num(env("MAX_LEADS_DAY"), 20)
                or sum(1 for x in LEADS.values() if time.time() - x["at"] < 3600) >= _num(env("MAX_LEADS"), 5)):  # spend cap: 5 owner calls an hour unless you raise it
            return 409, {"ok": False, "error": "limit"}
        LEADS[lead_id] = {"name": spoken_name(fields.get("name")), "phone": phone, "at": time.time(),
                          "rang_at": None, "bridged_at": None, "status": "new"}
    rang = place_owner_call(lead_id)
    with _lock:
        LEADS[lead_id]["rang_at"] = time.time() if rang else None
        LEADS[lead_id]["status"] = "ringing owner" if rang else "owner call failed"
    return 200, {"ok": True, "lead": lead_id}


# ---------------------------------------------------------------- live steps for the demo page

STEPS = ["Lead received", "Ringing you", "You answered", "You pressed 1", "Ringing the lead", "Connected", "Call ended"]
ENDED = {"completed", "busy", "no-answer", "failed", "canceled"}
RATE_PER_MIN = 0.075  # Twilio AU, calls to mobiles, per leg per started minute (pricing page, October 2026)
SIM = [(0.0, 0), (0.8, 1), (3.0, 2), (6.0, 3), (6.5, 4), (9.0, 5), (20.0, 6)]  # offline: seconds -> step reached


def twilio_get(path):
    sid, token = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
    req = urllib.request.Request(f"{TWILIO_API}/Accounts/{sid}/{path}", headers={
        "Authorization": "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode()})
    try:
        with _urlopen(req, timeout=8) as r:
            return json.loads(r.read() or b"{}")
    except Exception as e:
        print("status read failed", type(e).__name__, flush=True)
        return None


def read_steps(owner, kids):
    """Map Twilio's two call records (owner leg, lead leg) to the page's steps."""
    out = {"step": 1, "finished": False, "problem": None, "cost": None}
    st = (owner or {}).get("status", "queued")
    if st == "in-progress" or (st == "completed" and int(owner.get("duration") or 0) > 0):
        out["step"] = 2
    kid = (kids or [None])[0]
    if kid:
        ks = kid.get("status")
        out["step"] = 4
        if ks == "in-progress" or (ks == "completed" and int(kid.get("duration") or 0) > 0):
            out["step"] = 5
        if ks in ENDED:
            out["finished"] = True
            if out["step"] == 5:
                out["step"] = 6
            else:
                out["problem"] = "The lead didn't answer"
    elif st in ENDED:
        out["finished"] = True
        out["problem"] = "You didn't answer" if out["step"] < 2 else "Ended before 1 was pressed"
    legs = [owner] + ([kid] if kid else [])
    if out["finished"] and all(l and l.get("price") is not None for l in legs):
        out["cost"] = f"US${sum(abs(float(l['price'])) for l in legs):.2f}"
    elif out["finished"]:  # Twilio can take 10+ minutes to price a call: estimate from the real call lengths
        mins = sum(-(-int((l or {}).get("duration") or 0) // 60) for l in legs)
        out["cost"] = f"about US${mins * RATE_PER_MIN:.2f}"
    return out


def lead_status(lead_id):
    with _lock:
        lead = LEADS.get(lead_id)
        if not lead:
            return None
        lead = dict(lead)
    base = {"steps": STEPS, "seconds": round(time.time() - lead["at"])}
    if lead.get("status") == "owner call failed":
        return {**base, "step": 0, "finished": True, "problem": "The call could not be placed", "cost": None}
    if env("BRIDGE_LIVE") != "1":
        t = time.time() - lead["at"]
        step = max(i for at, i in SIM if t >= at)
        return {**base, "step": step, "finished": step == 6, "problem": None, "cost": "US$0.00 (offline)" if step == 6 else None}
    cached = lead.get("seen")
    if cached and time.time() - cached[0] < 1.5 and not (cached[1]["finished"] and not cached[1]["cost"]):
        return {**base, **cached[1]}
    if cached and cached[1]["finished"] and cached[1]["cost"]:
        return {**base, **cached[1]}
    sid = lead.get("call_sid")
    owner = twilio_get(f"Calls/{sid}.json") if sid else None
    kids = (twilio_get("Calls.json?" + urllib.parse.urlencode({"ParentCallSid": sid})) or {}).get("calls", []) if sid else []
    now = read_steps(owner, kids)
    with _lock:
        LEADS[lead_id]["seen"] = (time.time(), now)
    return {**base, **now}


def owner_answers(lead_id, action=None):
    lead = LEADS.get(lead_id)
    if not lead or env("BRIDGE_ENABLED") != "1":
        return xml(say("This lead line is switched off.") + "<Hangup/>")
    action = action or f"/twilio/connect/{env('TWILIO_PATH_KEY')}?lead={lead_id}"
    prompt = say(f"{lead['name']} just sent their details. Press 1 to call them now.")
    return xml(f'<Gather numDigits="1" timeout="8" action="{html.escape(action)}" method="POST">{prompt}</Gather>'
               + say("No key pressed. The lead is saved for later.") + "<Hangup/>")


def owner_pressed(lead_id, digits):
    with _lock:
        lead = LEADS.get(lead_id)
        if not lead or env("BRIDGE_ENABLED") != "1":
            return xml(say("This lead line is switched off.") + "<Hangup/>")
        if digits != "1":
            lead["status"] = "skipped"
            return xml(say("Okay. Not calling them.") + "<Hangup/>")
        if lead["bridged_at"]:
            return xml(say("That lead has already been called.") + "<Hangup/>")
        lead["bridged_at"], lead["status"] = time.time(), "bridged"
        phone = lead["phone"]
    dial = (f'<Dial callerId="{html.escape(env("TWILIO_NUMBER"))}" timeLimit="1800" answerOnBridge="true">'
            f'<Number>{html.escape(phone)}</Number></Dial>')
    return xml(say("Calling them now.") + dial)


# ---------------------------------------------------------------- HTTP

def log_line(method, path, code):
    """Route name only: /lead/***, /twilio/owner/***, /twilio/connect/***. Never a key, a lead id or a body."""
    path = path.split("?")[0]
    for route in ("/demo/status", "/demo/lead", "/lead/", "/twilio/owner/", "/twilio/connect/"):
        if path.startswith(route):
            return f"{method} {route}*** {code}"
    return f"{method} {path[:40]} {code}"


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # drop idle connections so slow clients cannot hold every thread
    server_version = "leadbridge"

    def log_message(self, fmt, *args):  # never the body, never a key
        print(log_line(self.command, self.path, args[1] if len(args) > 1 else ""), flush=True)

    def send(self, code, payload, ctype="application/json"):
        out = (json.dumps(payload) if ctype == "application/json" else payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(out)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 8_192:
            return None
        raw = self.rfile.read(n).decode(errors="replace")
        if "json" in (self.headers.get("Content-Type") or ""):
            try:
                data = json.loads(raw)
                return data if isinstance(data, dict) else None
            except ValueError:
                return None
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    def keyed(self, prefix, name):
        key = env(name)
        given = self.path.split("?")[0][len(prefix):]
        return bool(key) and hmac.compare_digest(given.encode("utf-8", "replace"), key.encode("utf-8"))

    def local(self):
        """The demo form is for this computer only and never in server or tunnel mode: loopback caller, a Host of this
        exact server (so a site that re-points its own name at 127.0.0.1 is refused), and a matching Origin if any."""
        if env("PUBLIC_URL") or self.client_address[0] != "127.0.0.1":
            return False
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin == f"http://{host}"

    def signed(self, form):
        """Twilio's X-Twilio-Signature: HMAC-SHA1 of the full URL it called plus every POST field sorted by name,
        keyed with your auth token. Without PUBLIC_URL and the token there is nothing to check against: refused."""
        token, public = env("TWILIO_AUTH_TOKEN"), env("PUBLIC_URL")
        given = self.headers.get("X-Twilio-Signature", "")
        if not token or not public or not given:
            return False
        data = public.rstrip("/") + self.path + "".join(k + form[k] for k in sorted(form))
        want = base64.b64encode(hmac.new(token.encode(), data.encode("utf-8", "replace"), hashlib.sha1).digest()).decode()
        return hmac.compare_digest(want.encode(), given.encode("utf-8", "replace"))

    def do_GET(self):
        if self.path == "/" and self.local():
            mode = "Live: this will place real calls." if env("BRIDGE_LIVE") == "1" else "Offline demo: nothing dials."
            page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "form.html")).read()
            return self.send(200, page.replace("{{MODE}}", html.escape(mode)), "text/html; charset=utf-8")
        if self.path.startswith("/demo/status") and self.local():
            lead_id = urllib.parse.parse_qs(self.path.partition("?")[2]).get("lead", [""])[0]
            st = lead_status(lead_id)
            return self.send(200, st) if st else self.send(404, {"error": "not found"})
        if self.path == "/health":
            return self.send(200, {"ok": True, "enabled": env("BRIDGE_ENABLED") == "1", "live": env("BRIDGE_LIVE") == "1"})
        return self.send(404, {"error": "not found"})

    def do_POST(self):
        path, _, query = self.path.partition("?")
        lead_id = urllib.parse.parse_qs(query).get("lead", [""])[0]
        if path == "/demo/lead":
            if not self.local():
                return self.send(404, {"error": "not found"})
            fields = self.body()
            if fields is None:
                return self.send(400, {"error": "bad body"})
            return self.send(*new_lead(fields))
        if path.startswith("/lead/"):
            if not self.keyed("/lead/", "FORM_KEY"):
                return self.send(404, {"error": "not found"})
            fields = self.body()
            if fields is None:
                return self.send(400, {"error": "bad body"})
            return self.send(*new_lead(fields))
        for prefix, step in (("/twilio/owner/", "owner"), ("/twilio/connect/", "connect")):
            if path.startswith(prefix):
                if not self.keyed(prefix, "TWILIO_PATH_KEY"):
                    return self.send(404, {"error": "not found"})
                form = self.body() or {}
                if not self.signed(form):
                    return self.send(404, {"error": "not found"})
                if env("TWILIO_ACCOUNT_SID") and form.get("AccountSid") != env("TWILIO_ACCOUNT_SID"):
                    return self.send(404, {"error": "not found"})
                out = owner_answers(lead_id) if step == "owner" else owner_pressed(lead_id, form.get("Digits", ""))
                return self.send(200, out, "text/xml")
        return self.send(404, {"error": "not found"})


if __name__ == "__main__":
    port = int(env("PORT", "8081"))
    print(f"lead bridge on :{port}, enabled={env('BRIDGE_ENABLED') == '1'}, live={env('BRIDGE_LIVE') == '1'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

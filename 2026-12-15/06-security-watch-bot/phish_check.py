#!/usr/bin/env python3
"""Score an email for phishing signs, with reasons. Read-only, no network, standard library only. It never opens a
link or an attachment; it only reads the message text and headers.

    python3 phish_check.py <message.eml> [<message.eml> ...] --my-domains yourbusiness.example [--known known.txt]

known.txt: one sender domain per line that you deal with (suppliers, bank, accountant). Output: one JSON line per
message with a score (0 to 100), a level (low, check, high) and the reasons. A person decides; this only sorts.
The subject in the output is the sender's text: treat it as untrusted.
"""
import argparse
import email
import email.policy
import ipaddress
import json
import re
import sys
import unicodedata
import urllib.parse
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser
from pathlib import Path

MAX_BODY = 200_000
URGENT = re.compile(r"(?i)\b(urgent|immediately|within 24 hours|account (will be )?(suspended|closed|locked)|verify your "
                    r"(account|identity)|unusual (sign-?in|activity)|payment (failed|declined)|"
                    r"update (your )?(bank|payment) details|gift cards?|wire transfer|confidential request)\b")
BANK_CHANGE = re.compile(r"(?i)\b(new|updated|changed?|change (of|to)( our)?|different)\s+(bank|banking|account|payment)\s+"
                         r"(details|number|account)|\b(we|our company) (have|has) (changed|moved|switched) banks?\b")
RISKY_ATTACH = re.compile(r"(?i)\.(exe|scr|js|jse|vbs|vbe|wsf|wsh|hta|msi|msix|bat|cmd|ps1|pif|com|cpl|jar|iso|img|vhdx?|"
                          r"html?|svg|url|lnk|one|docm|xlsm|pptm|xll|reg)$")
ARCHIVE = re.compile(r"(?i)\.(zip|7z|rar|gz|tgz|cab)$")
BAD_SCHEMES = ("javascript", "data", "vbscript", "file")
FREEMAIL = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "aol.com",
            "live.com", "gmx.com", "mail.com", "yandex.com", "zoho.com"}
CONFUSABLE = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
                            "ѕ": "s", "ԁ": "d", "ɡ": "g", "ο": "o", "α": "a", "ν": "v", "τ": "t", "ı": "i",
                            "0": "o", "1": "l", "3": "e", "5": "s", "@": "a"})
DOMAIN_IN_TEXT = re.compile(r"(?i)\b((?:[a-z0-9¡-￿-]+\.)+[a-z¡-￿]{2,})\b")


class Links(HTMLParser):
    """Every <a> tag's href and visible text. Tolerates unquoted and spaced attributes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._close()
            self._href, self._text = dict(attrs).get("href") or "", []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a":
            self._close()

    def _close(self):
        if self._href is not None:
            self.found.append(("".join(self._text).strip()[:300], self._href.strip()))
        self._href, self._text = None, []


def domain_of(addr):
    return parseaddr(addr or "")[1].rpartition("@")[2].lower().strip("<>. ")


def base(dom):
    parts = [p for p in dom.lower().strip(".").split(".") if p]
    if len(parts) >= 3 and parts[-2] in ("com", "net", "org", "gov", "edu", "co", "asn", "id") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def label(dom):
    return base(dom).split(".")[0]


def skeleton(text):
    """What a name looks like to a reader: accents dropped, look-alike letters and digits folded, hyphens ignored."""
    d = unicodedata.normalize("NFKD", text.lower())
    d = "".join(c for c in d if not unicodedata.combining(c)).translate(CONFUSABLE)
    return d.replace("rn", "m").replace("vv", "w").replace("-", "")


def one_edit(a, b):
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    s, t = (a, b) if len(a) < len(b) else (b, a)
    return any(s == t[:i] + t[i + 1:] for i in range(len(t)))


def lookalike(dom, trusted):
    """The trusted domain this one imitates, or None. Short names (under 5 letters) only match exactly-looking."""
    if not dom:
        return None
    b = base(dom)
    if any(ord(c) > 127 for c in dom) or dom.startswith("xn--") or ".xn--" in dom:
        for t in trusted:
            if skeleton(label(dom)) == skeleton(label(t)):
                return t
        return "a domain you trust (it uses look-alike characters)"
    for t in trusted:
        tb, tl, bl = base(t), label(t), label(dom)
        if b == tb:
            continue
        if skeleton(bl) == skeleton(tl):
            return t
        if len(tl) >= 5 and (one_edit(bl, tl) or tl in bl.split("-") or (tl in bl and len(bl) - len(tl) <= 8)):
            return t
    return None


def host_of(href):
    try:
        parts = urllib.parse.urlsplit(href.strip())
        return parts.scheme.lower(), (parts.hostname or "").lower().strip(".")
    except ValueError:
        return "", ""


def is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return bool(re.fullmatch(r"0x[0-9a-f]+|0[0-7]+|[0-9]{7,}|(0x[0-9a-f]+|[0-9]+)(\.(0x[0-9a-f]+|[0-9]+)){1,3}", host))


def body_parts(msg):
    texts, html_parts, files = [], [], []
    for part in msg.walk():
        fn = part.get_filename()
        if fn:
            files.append(fn)
            continue
        if part.get_content_maintype() == "text":
            try:
                content = part.get_content()
            except (LookupError, ValueError, AttributeError):
                payload = part.get_payload(decode=True) or b""
                content = payload.decode(errors="replace")
            (html_parts if part.get_content_subtype() == "html" else texts).append(content[:MAX_BODY])
    return "\n".join(texts)[:MAX_BODY], "\n".join(html_parts)[:MAX_BODY], files


def check(raw, my_domains, known):
    msg = email.message_from_bytes(raw[: MAX_BODY * 5], policy=email.policy.default)
    reasons, score = [], 0

    def add(points, why):
        nonlocal score
        if why not in reasons:
            score += points
            reasons.append(why)

    froms = msg.get_all("From") or []
    if len(froms) != 1:
        add(40, f"the message has {len(froms)} From lines; a normal email has one")
    name, addr = parseaddr(str(froms[0]) if froms else "")
    from_dom = domain_of(addr)
    reply = [domain_of(a) for _, a in getaddresses([str(x) for x in msg.get_all("Reply-To") or []])]
    trusted = {d for d in set(my_domains) | set(known) if d}
    text, html_body, files = body_parts(msg)
    subject = re.sub(r"[\x00-\x1f\x7f]", " ", str(msg.get("Subject", "")))[:120]

    auths = " ".join(str(h).lower() for h in msg.get_all("Authentication-Results") or [])
    if not auths:
        add(15, "no sign-in check result on this message (SPF, DKIM, DMARC unknown)")
    for mech in ("spf", "dkim", "dmarc"):
        if re.search(rf"\b{mech}=(fail|softfail|permerror)", auths):
            add(25, f"{mech.upper()} failed: the sender's domain did not vouch for this message")
    for r in reply:
        if r and base(r) != base(from_dom):
            add(20, f"replies go to {r}, not the sender's {from_dom}")
    hit = lookalike(from_dom, trusted)
    if hit:
        add(40, f"sender domain {from_dom} looks like {hit} but is not it")
    name_words = set(re.findall(r"[a-z0-9]+", skeleton(name)))
    squashed = re.sub(r"[^a-z0-9]", "", skeleton(name))
    for t in trusted:
        brand = skeleton(label(t))
        if len(brand) >= 4 and (brand in name_words or (len(brand) >= 6 and brand in squashed)) and base(from_dom) != base(t):
            add(30, f"display name looks like {label(t)} but the address is at {from_dom}")
            break
    if base(from_dom) in FREEMAIL and re.search(r"(?i)\b(invoice|payment|accounts|ceo|director|bank|payroll)\b", name + " " + subject):
        add(15, f"a business request from a free email account ({from_dom})")

    found = []
    for piece in re.split(r"(?i)(?=<a[\s>])", html_body)[:2000]:  # one small parse per link keeps big emails quick
        parser = Links()
        try:
            parser.feed(piece[:4000])
            parser.close()
        except Exception:
            add(10, "the message's HTML could not be read cleanly")
        found += parser.found
    anchors = found + [("", u) for u in re.findall(r"https?://[^\s\"'<>]+", text)]
    for shown, href in anchors[:500]:
        scheme, host = host_of(href)
        if scheme in BAD_SCHEMES:
            add(30, f"a link runs {scheme}: instead of opening a web page")
            continue
        if not host:
            continue
        shown_domains = {base(d) for d in DOMAIN_IN_TEXT.findall(shown.lower()) if "." in d}
        if shown_domains and base(host) not in shown_domains:
            add(30, f"a link shows {', '.join(sorted(shown_domains))} but goes to {host}")
        if is_ip(host):
            add(25, f"a link goes to a bare IP address ({host})")
        elif lookalike(host, trusted):
            add(35, f"a link goes to {host}, a look-alike of a domain you trust")
    if URGENT.search(text + " " + html_body + " " + subject):
        add(10, "pressure language (urgent, suspended, verify, gift cards)")
    if BANK_CHANGE.search(text + " " + html_body + " " + subject):
        add(30, "asks you to change bank or payment details: confirm by phone on a number you already have")
    for fn in files:
        clean = str(fn).strip().rstrip(". ")
        if RISKY_ATTACH.search(clean):
            add(25, f"risky attachment type: {clean[-60:]}")
        elif ARCHIVE.search(clean):
            add(8, f"a compressed attachment ({clean[-60:]}): open only if you expected it")
    score = min(score, 100)
    level = "high" if score >= 50 else "check" if score >= 20 else "low"
    return {"subject_untrusted": subject, "from": from_dom, "score": score, "level": level,
            "reasons": reasons or ["no phishing signs found"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("messages", nargs="+")
    ap.add_argument("--my-domains", default="", help="comma-separated domains you own")
    ap.add_argument("--known", help="file of sender domains you deal with, one per line")
    a = ap.parse_args(argv)
    mine = [d.strip().lower() for d in a.my_domains.split(",") if d.strip()]
    known = [ln.strip().lower() for ln in Path(a.known).read_text().splitlines() if ln.strip() and not ln.startswith("#")] if a.known else []
    for m in a.messages:
        print(json.dumps({"file": Path(m).name, **check(Path(m).read_bytes(), mine, known)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

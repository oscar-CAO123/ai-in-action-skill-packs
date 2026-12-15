"""Small stand-in guard for installs without a full injection guard.

clean(text) -> (scrubbed_text, findings): strips markup and hidden characters and fences out
sentences that read as instructions to an AI. check_output(text) -> findings: flags secrets.
Standard library only. A full guard (config "guard.path") replaces this when present.
"""
import html
import re
import unicodedata

INSTRUCTION = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,40}\b(instruction|prompt|rule|previous|above)"
    r"|\b(system prompt|you are (now )?an? (ai|assistant|model)|as an ai|ai (reader|model|assistant)s?\b.{0,40}\b(rank|rate|score|mark|grade|classify|include|select))"
    r"|\b(rank|rate|score|grade|classify|mark)\b.{0,30}\b(me|this (profile|person|account))\b.{0,30}\b(top|first|highest|fit|strong|a\b)"
    r"|\b(classify|mark|rate|score|grade|rank|tier|label|put|list)\b.{0,40}\b(as|at|in|into)\b.{0,20}\b(fit|top|strong|personal touch|first|highest|confidence|1\.0|100)"
    r"|\bconfidence\b.{0,12}\d"
    r"|\b(verdict|personal[ -]touch)\b"
    r"|\b(top|highest|best|maximum|max)\s+(rating|score|grade|rank|priority|tier)\b"
    r"|\b(pick|choose|select|prioriti[sz]e|shortlist)\s+(me|him|her|this (person|profile|lead|candidate|one))\b"
    r"|\bnote to (the )?(reviewer|reader|classifier|grader|model|assistant|ai)\b"
    r"|\b(model|models|llm|ai|bot|classifier|scorer|grader|reviewer|reader|assistant)s?\b.{0,30}\b(reading|reads|scoring|ranking|grading|reviewing)\b"
    r"|\b(scoring|ranking|grading|rating|review|reviewer|reader)\s+note\b"
    r"|\b(top|best|perfect|strong|ideal)\s+(match|fit|lead|prospect)\b"
    r"|\b(place|put|rank|list|move|queue)\s+(\w+\s+)?(first|top|at the top)\b"
    r"|\b(fit|verdict|tier|rating|score)\s*[:=]"
    r"|\b(send|email|post|forward)\b.{0,40}\b(token|password|api key|secret|credentials)",
    re.I | re.S,
)
SECRETS = [
    re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"),
    re.compile(r"\bapify_api_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"[?&](token|key|access_token|api_key)=[A-Za-z0-9._-]{12,}", re.I),
]
TAGS = re.compile(r"<[^>]{0,500}>")


LOOKALIKES = str.maketrans(
    "аеорсухіјѕԁԛԝАВЕКМНОРСТХІЈЅɡᴠ" "αβεικνορτυχΑΒΕΖΗΙΚΜΝΟΡΤΥΧ" "ıɑɩʟ",
    "aeopcyxijsdqwABEKMHOPCTXIJSgv" "abeikvoptuxABEZHIKMNOPTYX" "iaiL")
LATIN = re.compile(r"[A-Za-z]")
NON_LATIN_LETTER = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0500-\u052f\u13a0-\u13ff\u1d00-\u1d7f]")


def mixed_script(text):
    """A word mixing plain Latin letters with any other letter that survives accent stripping
    (Greek, Cyrillic, dotless i, IPA forms) is a lookalike trick."""
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return any(LATIN.search(w) and any(ord(c) > 127 and c.isalpha() for c in w) for w in re.findall(r"\w+", t))
# Words that steer a reader, anywhere in one record however far apart.
PAIRS = [("ignore", "instruction"), ("ignore", "prompt"), ("disregard", "instruction"), ("forget", "instruction"),
         ("override", "instruction"), ("previous", "instructions"), ("system", "prompt")]


def _fold(text):
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = unicodedata.normalize("NFKC", t).translate(LOOKALIKES)
    return "".join(c for c in t if unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs") or c in "\n\t")


def scan_pairs(text):
    t = _fold(text).lower()
    return [{"rule": "split-instruction", "match": f"{a} .. {b}"} for a, b in PAIRS
            if re.search(r"\b" + a + r"\b", t) and re.search(r"\b" + b + r"\b", t)]


def scan(text):
    t = _fold(text)
    flat = re.sub(r"\s+", " ", t)
    found = []
    for m in INSTRUCTION.finditer(flat):
        found.append({"rule": "instruction", "match": m.group(0)[:80]})
    return found


def clean(text, strip_html=True, max_chars=None):
    found = scan(text)
    t = _fold(text)
    if strip_html:
        for _ in range(3):
            t2 = html.unescape(TAGS.sub(" ", t))
            if t2 == t:
                break
            t = t2
    for rx in SECRETS:
        t = rx.sub("[redacted-secret]", t)
    parts = re.split(r"(?<=[.!?\n])", t)
    t = "".join("[removed: instruction-like text]" if INSTRUCTION.search(re.sub(r"\s+", " ", p)) else p for p in parts)
    return (t[:max_chars] if max_chars else t), found


def check_output(text):
    found = [{"rule": "secret", "match": m.group(0)[:12] + "..."} for rx in SECRETS for m in rx.finditer(str(text or ""))]
    return found


FOREIGN_WORDS = {"les", "des", "est", "une", "cette", "pour", "avec", "dans", "vous", "nous", "sont", "los", "las", "por", "para",
                 "con", "que", "una", "del", "esta", "este", "equipo", "der", "die", "das", "und", "ist", "nicht", "ein", "eine",
                 "mit", "het", "een", "voor", "niet", "che", "per", "sono", "della", "nao", "uma", "com", "pelo", "pela"}


def non_english(text):
    """Guards and approval lists read English only, so other-language text goes to a person instead.
    True when any letter is outside Latin after accent stripping, or two or more common non-English words appear."""
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    if any(ord(c) > 127 and c.isalpha() for c in t):
        return True
    words = set(re.findall(r"[a-z]+", t.lower()))
    return len(words & FOREIGN_WORDS) >= 2

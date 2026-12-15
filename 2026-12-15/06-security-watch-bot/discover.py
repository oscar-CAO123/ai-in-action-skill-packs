#!/usr/bin/env python3
"""Start-up discovery for the security watch bot. Read-only, no network, standard library only.

    python3 discover.py <workspace folder> [--connectors connectors.json] [--out security/]

Walks the folder the bot runs in and writes security/inventory.json and security/inventory.md:
  - connected apps and what each may do; anything beyond reading is flagged (for example send, write, delete)
  - git repositories: remote host and path (any user or password in the URL removed), current branch
  - files whose NAME says they may hold a secret (.env, keys, credentials): listed by name, never opened
  - secret-shaped strings inside any other text file under 1 MB: file and line only, the value is never stored
  - your stack: packages named in package.json, requirements.txt, pyproject.toml (for the advisories routine)
  - skills, plugins and agent instruction files (for the agent-hygiene routine)
  - scheduled job files it can see in the folder (cron, launchd, workflow files)
Connected apps come from a list your agent exports (your connector tool's "list connections"), saved as JSON:
    [{"app": "gmail", "account": "you@yourbusiness.example", "scopes": ["read"]}]
It never follows links, never opens a file over 1 MB, never prints a secret-shaped value (even inside a file name)
and never sends anything anywhere.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".cache"}
SECRET_DIRS = {"secrets", ".secrets", "private", ".ssh", ".gnupg", ".aws", ".kube"}
SECRET_NAMES = re.compile(r"(?i)(^\.pgpass$|^\.htpasswd$|^secrets?\.(ya?ml|json|toml|txt)$|^kubeconfig$|\.p8$|\.tfstate(\.backup)?$|"
                          r"^credentials?(\..*)?$|.*token.*\.txt$|.*password.*\.txt$|^\.env$|^\.env\.(?!example$|sample$|template$).+|^(?!.*\.example$).+\.env$|\.pem$|\.p12$|\.pfx$|"
                          r"\.key$|^id_(rsa|ed25519|ecdsa|dsa)$|credentials.*\.json$|service[-_]?account.*\.json$|"
                          r"\.keystore$|^\.npmrc$|^\.pypirc$|^\.netrc$|^\.git-credentials$)")
SECRET_SHAPES = {
    "OpenAI-style key": r"sk-[A-Za-z0-9_-]{20,}",
    "Stripe key": r"(sk|rk)_(live|test)_[A-Za-z0-9]{16,}",
    "GitHub token": r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}",
    "AWS access key": r"AKIA[0-9A-Z]{16}",
    "Google API key": r"AIza[0-9A-Za-z_-]{30,}",
    "Slack token": r"xox[abprs]-[A-Za-z0-9-]{10,}",
    "Private key block": r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----",
    "Web token": r"eyJ[A-Za-z0-9_-]{10,300}\.[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{5,300}",
    "Password in a URL": r"[a-z][a-z0-9+.-]*://[^\s/@]+:[^\s@]+@",
    "Assigned secret": r"(?i)(api[_-]?key|secret|token|passw(or)?d)[\"']?\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']",
    "Assigned secret (unquoted)": r"(?i)\b[a-z0-9_]*(api[_-]?key|secret|token|passw(or)?d)[a-z0-9_]*\s*[:=]\s*[^\s\"'#]{12,}",
}
ANY_SECRET = re.compile("|".join(f"(?:{p})" for p in SECRET_SHAPES.values()))
AGENT_FILES = re.compile(r"(?i)(^SKILL\.md$|^CLAUDE\.md$|^AGENTS\.md$|^GEMINI\.md$|plugin\.json$|marketplace\.json$|^\.?mcp\.json$|"
                         r"settings(\.local)?\.json$)")
SCHEDULE_FILES = re.compile(r"(?i)(crontab|\.plist$|(^|/)\.github/workflows/.*\.ya?ml$|schedule.*\.(json|ya?ml|toml)$|automation\.toml$)")
READ_ONLY_SCOPES = {"read", "readonly", "read-only", "view", "list", "metadata"}
MAX_BYTES = 1_000_000


def mask(text):
    """Anything printed: credentials in URLs removed, secret-looking query values removed, secret-shaped text hidden."""
    t = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s]*@", r"\1", str(text))
    t = re.sub(r"(?i)([?&;][^=&\s]*(token|key|secret|pass|auth|sig)[^=&\s]*=)[^&\s#]*", r"\1[hidden]", t)
    return ANY_SECRET.sub("[hidden]", t)


def read_small(p):
    if not p.is_file():
        raise ValueError("not a regular file")
    if p.stat().st_size > MAX_BYTES:
        raise ValueError("over 1 MB")
    raw = p.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:8000]:
        raise ValueError("binary")
    return raw.decode("utf-8", errors="replace")


def git_info(repo):
    out = {"path": "", "remotes": [], "branch": None}
    cfg, head = repo / ".git" / "config", repo / ".git" / "HEAD"
    try:
        if cfg.is_file():
            out["remotes"] = sorted({mask(m) for m in re.findall(r"(?m)^\s*url\s*=\s*(\S+)", read_small(cfg))})
        if head.is_file():
            m = re.match(r"ref: refs/heads/(.+)", read_small(head).strip())
            out["branch"] = mask(m.group(1)) if m else "detached"
    except (OSError, ValueError):
        out["branch"] = "unreadable"
    return out


def packages(path, text):
    names = []
    if path.name == "package.json":
        data = json.loads(text)
        if isinstance(data, dict):
            for section in ("dependencies", "devDependencies"):
                deps = data.get(section)
                if isinstance(deps, dict):
                    names += [f"npm:{k}@{v}" for k, v in deps.items()]
    elif path.name == "requirements.txt":
        names += [f"pypi:{ln.strip()}" for ln in text.splitlines() if ln.strip() and not ln.strip().startswith(("#", "-"))]
    elif path.name == "pyproject.toml":
        names += [f"pypi:{d[:120]}" for d in re.findall(r'(?m)^\s*"([A-Za-z0-9][^"\n]{0,200})",?\s*$', text)]
    return [mask(n) for n in names]


def discover(root, connectors=None):
    root = Path(root).resolve()
    conns = [{k: (mask(c[k]) if k != "scopes" else [mask(s) for s in c[k]] if isinstance(c[k], list) else [])
              for k in ("app", "account", "scopes") if k in c}
             for c in (connectors or []) if isinstance(c, dict)]  # nothing else a connector list carries (tokens) is kept
    inv = {"workspace": mask(root.name), "connectors": conns,
           "can_act": [f"{mask(c.get('app'))}: " + (', '.join(str(s) for s in c.get('scopes') if str(s).lower() not in READ_ONLY_SCOPES)
                                                       if c.get('scopes') else "scopes unknown, treat as able to act")
                       for c in conns if not c.get("scopes") or any(str(s).lower() not in READ_ONLY_SCOPES for s in c.get("scopes", []))],
           "repos": [], "secret_files": [], "secret_shapes": [], "stack": [], "agent_files": [], "schedules": [],
           "unreadable": []}
    for folder, dirs, files in os.walk(root, followlinks=False):
        here = Path(folder)
        git = here / ".git"
        if git.is_dir() and not git.is_symlink():
            inv["repos"].append({**git_info(here), "path": mask(here.relative_to(root)) or "."})
        elif git.is_symlink():
            inv["unreadable"].append(f"{mask(git.relative_to(root))}: a link to somewhere else, not followed")
        elif git.is_file():
            inv["repos"].append({"path": mask(here.relative_to(root)) or ".", "remotes": [], "branch": "a linked worktree, not followed"})
        for d in [d for d in dirs if d.lower() in SECRET_DIRS]:
            inv["secret_files"].append(mask((here / d).relative_to(root)) + "/ (a secrets folder, not opened)")
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d.lower() not in SECRET_DIRS and not (here / d).is_symlink()]
        for name in files:
            p = here / name
            rel = mask(p.relative_to(root))
            if SECRET_NAMES.search(name):
                inv["secret_files"].append(rel + (" (a link, not followed)" if p.is_symlink() else ""))
                continue  # never opened
            if p.is_symlink():
                continue
            if AGENT_FILES.search(name):
                inv["agent_files"].append(rel)
            if SCHEDULE_FILES.search(str(p.relative_to(root))):
                inv["schedules"].append(rel)
            try:
                text = read_small(p)
            except ValueError as e:
                inv["unreadable"].append(f"{rel}: {e}, not scanned")
                continue
            except OSError:
                inv["unreadable"].append(f"{rel}: cannot be read")
                continue
            if name in ("package.json", "requirements.txt", "pyproject.toml"):
                try:
                    inv["stack"] += packages(p, text)
                except Exception:
                    inv["unreadable"].append(f"{rel}: could not be parsed for packages")
            for i, line in enumerate(text.splitlines(), 1):
                if len(line) > 4000:
                    inv["unreadable"].append(f"{rel} line {i}: too long to check, not fully checked")
                    line = line[:4000]
                for label, pat in SECRET_SHAPES.items():
                    if re.search(pat, line):
                        inv["secret_shapes"].append({"file": rel, "line": i, "looks_like": label})
    inv["stack"] = sorted(set(inv["stack"]))
    return inv


def markdown(inv):
    lines = [f"# What the security watch can see: {inv['workspace']}", "",
             "Read-only discovery. Secret values are never opened, stored or printed.", ""]

    def block(title, items, fmt=str):
        lines.append(f"## {title} ({len(items)})")
        lines.extend(f"- {mask(fmt(x))}" for x in items) if items else lines.append("- none found")
        lines.append("")

    block("Connected apps", inv["connectors"], lambda c: f"{c.get('app')} as {c.get('account', '?')}: {', '.join(map(str, c.get('scopes', []))) or 'scopes unknown'}")
    block("Apps the agent can act through, not only read (narrow these to read-only for the watch)", inv["can_act"])
    block("Repositories", inv["repos"], lambda r: f"{r['path']} on {r['branch']}: {', '.join(r['remotes']) or 'no remote'}")
    block("Files named like secrets (not opened)", inv["secret_files"])
    block("Secret-shaped text (value not stored)", inv["secret_shapes"], lambda s: f"{s['file']} line {s['line']}: looks like {s['looks_like']}")
    block("Your stack", inv["stack"])
    block("Agent instructions, skills and plugins", inv["agent_files"])
    block("Scheduled jobs", inv["schedules"])
    block("Not checked", inv["unreadable"])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace")
    ap.add_argument("--connectors", help="JSON list your agent exported of connected apps")
    ap.add_argument("--out", default="security")
    a = ap.parse_args(argv)
    conn = json.loads(Path(a.connectors).read_text()) if a.connectors else []
    inv = discover(a.workspace, conn if isinstance(conn, list) else [])
    out = Path(a.out)
    steps = [out] + ([p for p in out.parents if p != Path(".")] if not out.is_absolute() else [])
    if any(p.is_symlink() for p in steps):
        sys.exit("refused: the output folder is a link to somewhere else")
    out.mkdir(parents=True, exist_ok=True)
    for name, body in (("inventory.json", json.dumps(inv, indent=1)), ("inventory.md", markdown(inv))):
        fd = os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w") as f:  # O_NOFOLLOW: a planted link in the output folder is refused, never written through
            f.write(body)
    print(f"inventory written to {out}/: {len(inv['repos'])} repos, {len(inv['connectors'])} connected apps "
          f"({len(inv['can_act'])} can act), {len(inv['secret_files'])} secret-named files, "
          f"{len(inv['secret_shapes'])} secret-shaped lines, {len(inv['stack'])} packages")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Find and load past Kiro sessions from ~/.kiro/sessions.

Usage:
  recall.py recall <term> [<term> ...] [find filters]   find; if exactly one match, load it
  recall.py find   <term> [<term> ...] [--since YYYY-MM-DD] [--workspace PATH] [--limit N]
  recall.py load   <session-id | exact title | title substring> [--out FILE]
Common flags: --intermediate-replies, --tool-calls, --include-current

Layout (observed, not documented by Kiro -- may change):
  ~/.kiro/sessions/<workspace-hash>/sess_<uuid>/session.json   (title, createdAt, lastModifiedAt, workspacePaths)
  ~/.kiro/sessions/<workspace-hash>/sess_<uuid>/messages.jsonl (one {id, timestamp, payload} per line)

Default content (find and load alike): user messages + the final assistant reply of each turn.
--intermediate-replies adds the earlier reply chunks of each turn.
--tool-calls adds one line per tool call (tool name + identifying args only).
Never available: reasoning -- Kiro stores it as "..." only. Tool results, metadata, steering are dropped.
Messages reverted by a checkpoint ("tombstone", kind checkpoint_revert) are dropped.
The current session = the one with the newest messages.jsonl; excluded unless --include-current.
All emitted text passes through redact().
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path

SESSIONS_ROOT = Path.home() / ".kiro" / "sessions"

# Args worth showing in a tool one-liner (--tool-calls only). Anything else (file contents, bodies) is omitted.
ID_ARGS = ("path", "targetFile", "sourcePath", "destinationPath", "cwd", "issueIdOrKey",
           "pageId", "jql", "cql", "query", "url", "command", "name", "powerName", "toolName")
MAX_ARG_LEN = 160

# Secret redaction. Values are replaced; names/keys are kept so context stays readable.
REDACTIONS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
     "[REDACTED PRIVATE KEY]"),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED AWS KEY ID]"),
    (re.compile(r"(?i)\b(aws_secret_access_key|aws_session_token|aws_security_token)\s*[=:]\s*\S+"),
     r"\1=[REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|client[_-]?secret|private[_-]?token)"
                r"(\"?\s*[=:]\s*\"?)[^\s\"',}]{4,}"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 [REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"), "[REDACTED GITLAB TOKEN]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED SLACK TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED JWT]"),
]


def redact(text: str) -> str:
    for pattern, repl in REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def parse_ts(value):
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def age_days(ts):
    return (dt.datetime.now(dt.timezone.utc) - ts).days if ts else None


def iter_sessions(include_current=False):
    if not SESSIONS_ROOT.is_dir():
        return
    metas = []
    for meta_file in SESSIONS_ROOT.glob("*/sess_*/session.json"):
        try:
            meta = json.loads(meta_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        meta["_dir"] = meta_file.parent
        try:
            meta["_mtime"] = (meta_file.parent / "messages.jsonl").stat().st_mtime
        except OSError:
            meta["_mtime"] = 0
        metas.append(meta)
    if metas and not include_current:
        # Kiro appends to the active session every turn -> newest messages.jsonl is the current one.
        current = max(metas, key=lambda m: m["_mtime"])
        metas = [m for m in metas if m is not current]
    yield from metas


def tool_line(payload):
    args = payload.get("args") or {}
    parts = []
    for key in ID_ARGS:
        val = args.get(key)
        if isinstance(val, str) and val:
            val = " ".join(val.split())
            if len(val) > MAX_ARG_LEN:
                val = val[:MAX_ARG_LEN] + "…"
            parts.append(f"{key}={val}")
    name = payload.get("toolName") or payload.get("actionType") or "?"
    status = payload.get("status")
    suffix = f" ({status})" if status and status != "completed" else ""
    return f"[tool] {name} {' '.join(parts)}".rstrip() + suffix


def final_turns(entries):
    """Drop every assistant reply except the last one before each next user message. Other roles pass through."""
    last_idx, pending = set(), None
    for i, e in enumerate(entries):
        if e[1] == "user":
            if pending is not None:
                last_idx.add(pending)
            pending = None
        elif e[1] == "assistant":
            pending = i
    if pending is not None:
        last_idx.add(pending)
    return [e for i, e in enumerate(entries) if e[1] != "assistant" or i in last_idx]


def read_entries(session_dir: Path, interim=False, tools=False):
    """Return [(timestamp, role, text)] with reverted messages removed."""
    path = session_dir / "messages.jsonl"
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return []
    msgs = []
    for line in lines:
        try:
            msgs.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    # Drop ranges undone by checkpoint reverts: [effectiveFromMessageId, tombstone).
    index = {m.get("id"): i for i, m in enumerate(msgs)}
    dropped = set()
    for i, m in enumerate(msgs):
        p = m.get("payload", {})
        if p.get("type") == "tombstone" and p.get("kind") == "checkpoint_revert":
            start = index.get(p.get("effectiveFromMessageId"))
            if start is not None:
                dropped.update(range(start, i))

    out = []
    for i, m in enumerate(msgs):
        if i in dropped:
            continue
        p = m.get("payload", {})
        kind = p.get("type")
        ts = m.get("timestamp", "")
        if kind == "user" and isinstance(p.get("content"), str):
            text = p["content"].strip()
            if text:
                out.append((ts, "user", text))
        elif kind == "assistant" and p.get("operationType") == "Say":
            text = (p.get("content") or "").strip()
            if text and text != "...":
                out.append((ts, "assistant", text))
        elif kind == "tool_call" and tools:
            out.append((ts, "tool", tool_line(p)))
    if not interim:
        out = final_turns(out)
    return [(ts, role, redact(text)) for ts, role, text in out]


def raw_has_all(session_dir: Path, terms):
    """Cheap pre-filter: skip JSON parsing unless every term appears somewhere in the raw file."""
    try:
        raw = (session_dir / "messages.jsonl").read_bytes().lower()
    except OSError:
        return False
    return all(t.encode() in raw for t in terms)


def describe(meta):
    age = age_days(parse_ts(meta.get("lastModifiedAt")))
    return (f"{meta.get('id')}  \"{meta.get('title', '')}\"\n"
            f"    created {meta.get('createdAt', '?')[:10]}, last modified {meta.get('lastModifiedAt', '?')[:16]}"
            f" ({age} days ago)\n"
            f"    workspace: {', '.join(meta.get('workspacePaths') or []) or '?'}")


def snippet(text, terms, width=90):
    low = text.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - width // 2)
    s = " ".join(text[start:start + width * 2].split())
    return ("…" if start else "") + s + "…"


def search(args):
    terms = [t.lower() for t in args.terms]
    since = dt.datetime.fromisoformat(args.since).replace(tzinfo=dt.timezone.utc) if args.since else None
    results = []
    for meta in iter_sessions(args.include_current):
        modified = parse_ts(meta.get("lastModifiedAt"))
        if since and modified and modified < since:
            continue
        if args.workspace and not any(args.workspace in w for w in meta.get("workspacePaths") or []):
            continue
        title = meta.get("title", "")
        missing = [t for t in terms if t not in title.lower()]
        if missing and not raw_has_all(meta["_dir"], missing):
            continue
        entries = read_entries(meta["_dir"], args.intermediate_replies, args.tool_calls)
        blobs = [title] + [text for _, _, text in entries]
        joined = "\n".join(blobs).lower()
        if not all(t in joined for t in terms):
            continue
        hits = sum(joined.count(t) for t in terms)
        matching = [b for b in blobs if any(t in b.lower() for t in terms)]
        results.append((hits, modified or dt.datetime.min.replace(tzinfo=dt.timezone.utc), meta, matching))
    results.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return terms, results


def print_results(args, terms, results):
    if not results:
        print(f"No sessions contain all of: {', '.join(args.terms)}")
        return
    print(f"{len(results)} matching session(s); showing top {min(args.limit, len(results))}:\n")
    for hits, _, meta, matching in results[:args.limit]:
        print(f"{describe(meta)}\n    hits: {hits}")
        for m in matching[:2]:
            print(f"    > {snippet(m, terms)}")
        print()


def cmd_find(args):
    print_results(args, *search(args))


def write_transcript(meta, args):
    entries = read_entries(meta["_dir"], args.intermediate_replies, args.tool_calls)
    mode = ["user messages", "all replies" if args.intermediate_replies else "final replies"]
    if args.tool_calls:
        mode.append("tool calls")
    out = Path(args.out) if args.out else Path(tempfile.gettempdir()) / f"session-recall-{meta['id']}.txt"
    head = describe(meta)
    with out.open("w") as fh:
        fh.write(f"SESSION {head}\n    mode: {' + '.join(mode)}\n\n")
        for ts, role, text in entries:
            if role == "tool":
                fh.write(f"{text}\n")
            else:
                fh.write(f"\n=== {role} [{ts[:16]}]\n{text}\n")
    os.chmod(out, 0o600)
    counts = {r: sum(1 for _, role, _ in entries if role == r) for r in ("user", "assistant", "tool")}
    lines = sum(1 for _ in out.open())
    print(f"{head}\n"
          f"    messages: {counts['user']} user, {counts['assistant']} assistant, {counts['tool']} tool calls\n"
          f"    transcript: {out} ({out.stat().st_size} bytes, {lines} lines)")


def resolve(ref, include_current):
    sessions = list(iter_sessions(include_current))
    for pred in (lambda m: m.get("id") == ref or m["_dir"].name == ref,
                 lambda m: m.get("title", "") == ref,
                 lambda m: m.get("title", "").lower() == ref.lower(),
                 lambda m: ref.lower() in m.get("title", "").lower()):
        found = [m for m in sessions if pred(m)]
        if found:
            return found
    return []


def cmd_load(args):
    found = resolve(args.ref, args.include_current)
    if not found:
        sys.exit(f"No session matches '{args.ref}'. Try: recall.py find <terms>")
    if len(found) > 1:
        print(f"'{args.ref}' is ambiguous ({len(found)} sessions). Re-run load with an id:\n")
        for meta in sorted(found, key=lambda m: m.get("lastModifiedAt", ""), reverse=True):
            print(describe(meta) + "\n")
        sys.exit(2)
    write_transcript(found[0], args)


def cmd_recall(args):
    terms, results = search(args)
    if len(results) == 1:
        print("Single match -> loaded:\n")
        write_transcript(results[0][2], args)
        return
    print_results(args, terms, results)
    if results:
        print("Several matches. Pick one and run: recall.py load <id>")


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--intermediate-replies", action="store_true",
                        help="include earlier reply chunks of each turn, not only the final one")
    common.add_argument("--tool-calls", action="store_true",
                        help="include one line per tool call (name + identifying args, no output)")
    common.add_argument("--include-current", action="store_true",
                        help="don't exclude the current session (newest messages.jsonl)")
    filters = argparse.ArgumentParser(add_help=False)
    filters.add_argument("terms", nargs="+")
    filters.add_argument("--since", help="only sessions modified on/after YYYY-MM-DD")
    filters.add_argument("--workspace", help="substring of a workspace path")
    filters.add_argument("--limit", type=int, default=5)
    out = argparse.ArgumentParser(add_help=False)
    out.add_argument("--out", help="output path (default: $TMPDIR/session-recall-<id>.txt)")

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("recall", parents=[common, filters, out],
                   help="find; load directly if exactly one session matches").set_defaults(func=cmd_recall)
    sub.add_parser("find", parents=[common, filters],
                   help="search titles + messages (all terms must match)").set_defaults(func=cmd_find)
    ld = sub.add_parser("load", parents=[common, out], help="write a transcript to a temp file")
    ld.add_argument("ref", help="session id, exact title, or title substring")
    ld.set_defaults(func=cmd_load)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

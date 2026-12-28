"""Read fixed project sources from Git and warn when a case may be out of date. Starts no agent."""
import difflib
from fnmatch import fnmatchcase
import io
from pathlib import Path
import re
import subprocess

LATEST = "origin/main"


class Missing(ValueError):
    pass


def git(repo, *args, data=None):
    return subprocess.run(["git", "--no-replace-objects", "-C", str(repo), *args], input=data,
                          capture_output=True, timeout=60)


def must(result, what):
    if result.returncode:
        raise Missing(what)
    return result.stdout


def chosen(name, patterns):
    """`*` also crosses folders. A pattern starting with `!` leaves files out."""
    return (any(fnmatchcase(name, p) for p in patterns if p[0] != "!")
            and not any(fnmatchcase(name, p[1:]) for p in patterns if p[0] == "!"))


def files(repo, revision, patterns):
    """Raw blobs. git archive could convert line endings on Windows."""
    listing = must(git(repo, "ls-tree", "-r", "-z", revision), f"revision {revision}").split(b"\0")
    records = []
    for entry in filter(None, listing):
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if chosen(name.decode("utf8"), patterns):
            if mode not in (b"100644", b"100755") or kind != b"blob":
                raise Missing("unexpected_type")
            records.append((name.decode("utf8"), oid))
    stream = io.BytesIO(must(git(repo, "cat-file", "--batch", data=b"".join(o+b"\n" for _, o in records)), "blobs"))
    found = {}
    for name, oid in records:
        actual, _, size = stream.readline().split()
        found[name] = stream.read(int(size))
        if actual != oid or len(found[name]) != int(size) or stream.read(1) != b"\n":
            raise Missing("invalid_blob")
    return found


def text(repo, revision, name):
    return must(git(repo, "show", f"{revision}:{name}"), f"file {name}").decode("utf8")


def one(found, what):
    if len(found) != 1:
        raise Missing(what+(" not found" if not found else f" found {len(found)} times"))
    return found[0]


def section(lines, title):
    """From a heading to the next one of the same or a higher level."""
    heads = [(i, len(m[1]), m[2].strip()) for i, line in enumerate(lines) if (m := re.match(r"(#+) (.*)", line))]
    start, level, _ = one([h for h in heads if h[2] == title], f"title «{title}»")
    return lines[start:next((i for i, n, _ in heads if i > start and n <= level), len(lines))]


def item(lines, prefix):
    """A list item with everything nested in it."""
    start = one([i for i, line in enumerate(lines) if re.sub(r"^\s*- ", "", line).startswith(prefix)],
                f"item «{prefix}»")
    depth = lambda line: len(line)-len(line.lstrip())
    end = start+1
    while end < len(lines) and lines[end].strip() and depth(lines[end]) > depth(lines[start]):
        end += 1
    return lines[start:end]


def extract(content, pick):
    """pick: {"row": "52"} or {"title": "AP"} or {"title": "AP", "item": "First words"}."""
    lines = content.splitlines()
    if "row" in pick:
        return one([line for line in lines if line.startswith(f"| {pick['row']} |")], f"row {pick['row']}")
    part = section(lines, pick["title"])
    return "\n".join(item(part, pick["item"]) if "item" in pick else part).strip()


def label(name, pick):
    return f"{name} › "+" › ".join(str(v) for v in pick.values())


def review(case, repos, commits, latest=LATEST):
    """What changed since the fixed commits: sources by content, code by file, and signs of a finished task."""
    notes = []
    for key, documents in case.get("sources", {}).items():
        for name, picks in documents.items():
            before = text(repos[key], commits[key], name)
            try:
                after = text(repos[key], latest, name)
            except Missing:
                after = ""
            for pick in picks:
                old = extract(before, pick)
                try:
                    new = extract(after, pick)
                except Missing as error:
                    notes.append(f"STOP. Source not available: {name}, {error}")
                    continue
                if old != new:
                    notes.append(f"Changed: {label(name, pick)}")
                    notes += ["    "+line[:300] for line in difflib.unified_diff(
                        old.splitlines(), new.splitlines(), lineterm="", n=0)
                        if line[:3] not in ("---", "+++") and line[:2] != "@@"]
    for key, names in case.get("code", {}).items():
        for name in names:
            stat = must(git(repos[key], "diff", "--shortstat", commits[key], latest, "--", name), name).decode().strip()
            if stat:
                notes.append(f"Code changed: {name}: {stat}")
    for sign in case.get("pending", []):
        try:
            present = sign["text"] in text(repos[sign["repo"]], latest, sign["file"])
        except Missing:
            present = False
        if not present:
            notes.append(f"MAY BE DONE. No longer true: {sign['why']}")
    return notes


def update(repos):
    """Bring news without touching the working folders. Returns how far behind each one is."""
    behind = {}
    for key, repo in repos.items():
        must(git(repo, "fetch", "-q", "origin"), f"could not reach the latest version of {key}")
        behind[key] = int(must(git(repo, "rev-list", "--count", f"HEAD..{LATEST}"), "history"))
    return behind

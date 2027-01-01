"""One folder per case, with the same format for questions and code. An ill-formed case stops here.

README.md describes the files and fields. Archived cases are only kept: nothing else is checked in them.
"""
import json
from pathlib import Path

PROMPT, DATA, HIDDEN, ERROR = "task.md", "case.json", "prueba-oculta.txt", "error-simulado.txt"
REQUIRED = {"id", "version", "estado", "mide", "cwd", "files", "criterios", "falla_si", "vigila"}
OPTIONAL = {"seconds", "editable", "checks", "sources", "respuesta", "fuentes", "repos", "observar", "no_cuenta"}
WATCH = {"sources", "code", "pending"}


def folders(home, pattern):
    """`cases/*` or the path of one case, from the folder of suite.json."""
    path = Path(home)/pattern
    return sorted(p for p in path.parent.resolve().glob(path.name) if p.is_dir())


def read(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def texts(value):
    return isinstance(value, dict) and bool(value) and all(isinstance(v, str) and v.strip() for v in value.values())


def load(folder, common):
    """The case with the common values of its set, or None if it is archived."""
    def need(condition, problem):
        if not condition:
            raise ValueError(f"{folder.name}: {problem}")

    need((folder/DATA).is_file(), f"{DATA} missing")
    raw = json.loads(read(folder/DATA))
    need(raw.get("estado") in ("vigente", "archivado"), "estado must be vigente or archivado")
    if raw["estado"] == "archivado":
        return None
    case = {**common, **raw}
    names = {p.name for p in folder.iterdir()}
    need(PROMPT in names, f"{PROMPT} missing")
    need(not (extra := names-{PROMPT, DATA, HIDDEN, ERROR}), f"unexpected files {sorted(extra)}")
    need(not (extra := set(raw)-REQUIRED-OPTIONAL), f"unknown fields {sorted(extra)}")
    need(not (missing := REQUIRED-set(case)), f"missing fields {sorted(missing)}")
    need(raw["id"] == folder.name, "id must be the folder name")
    need(type(raw["version"]) is int and raw["version"] > 0, "version must be a positive number")
    need(texts(case["criterios"]), "every criterion needs a name and a text")
    need("observar" not in case or texts(case["observar"]), "every observation needs a name and a text")
    need("checks" not in case or case.get("editable"), "checks need editable files")
    watch = case["vigila"]
    need(isinstance(watch, dict) and watch and (set(watch) <= WATCH or (set(watch) == {"fijo"} and texts(watch))),
         "vigila needs fijo with a reason, or sources, code or pending")
    runs = (case.get("checks") or {}).get("runs", [])
    used = [set(step.get("add", {}).values()) for step in runs]
    need(not (extra := set().union(*used)-{HIDDEN, ERROR}), f"checks add unexpected files {sorted(extra)}")
    for name in (HIDDEN, ERROR):
        need((name in names) == any(name in u for u in used), f"{name} must exist and be used in checks")
    if HIDDEN in names:
        need(any(HIDDEN in u and ERROR not in u and s["changes"] and s["expect"] == "pass" for s, u in zip(runs, used)),
             f"{HIDDEN} must pass with the change")
        need(any(HIDDEN in u and not s["changes"] and s["expect"] == "fail" and (ERROR in u or ERROR not in names)
                 for s, u in zip(runs, used)), f"{HIDDEN} must fail with the error")
    need(ERROR not in names or HIDDEN in names, f"{ERROR} needs {HIDDEN}")
    return dict(case, prompt=read(folder/PROMPT).decode("utf8"))


def watched(case):
    """What makes a case old: what it delivers in parts plus what it declares. None if it is fixed on purpose."""
    watch = case.get("vigila")
    if watch is None:
        return case if "sources" in case else None
    if "fijo" in watch:
        return None
    merged = {}
    for group in (case.get("sources", {}), watch.get("sources", {})):
        for key, documents in group.items():
            for name, picks in documents.items():
                kept = merged.setdefault(key, {}).setdefault(name, [])
                kept += [p for p in picks if p not in kept]
    return dict(sources=merged, code=watch.get("code", {}), pending=watch.get("pending", []))

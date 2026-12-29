"""Sequential, single-use launches for several providers. Call from a reviewed project adapter.

It records and stops. It never grades, retries, adopts a result or decides to continue.
Receipts are integrity hashes to keep outside the evidence folder. They are not signatures.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import struct
import tempfile

import capture
import providers
import record

HERE = Path(__file__).resolve().parent
RUNTIME = ("launch.py", "providers.py", "guides.py", "record.py", "capture.py", "client.py", "probe.py", "quota.py")
SEALED = ("claim.json", "checks.json", "quota-before.json", "quota-after.json", "summary.json")
MAX_FILE = 262144
ID = "[A-Za-z][A-Za-z0-9_-]{0,47}"


def require(condition, code):
    if not condition:
        raise ValueError(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    with path.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(obj, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())


def inventory(folder):
    return {k: v["sha256"] for k, v in capture.snapshot(folder).items()}


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def runtime():
    return {n: sha((HERE/n).read_bytes().replace(b"\r\n", b"\n")) for n in RUNTIME}


def safe(path):
    win = PureWindowsPath(path)
    return (not win.anchor and win.as_posix() == path and ".." not in win.parts and not win.is_reserved()
            and re.fullmatch(r"[A-Za-z0-9_.\-/\[\]]+", path) is not None
            and all(not p.endswith(".") and p.lower() not in (".git", ".codex", ".claude", ".agents", "evals")
                    for p in win.parts))


def plan(name, cases, slots, setups, contract, limits):
    """Freeze everything that changes a run. A plan never grants approval.

    cases: id -> files (path -> bytes), prompt, writable, cwd
    slots: ordered id, case, provider, seconds (this process), budget_seconds (whole attempt)
    setups: provider -> kind, model, effort, min_remaining_pct, client_sha256
    limits: max_slots, provider_seconds, output_bytes
    """
    require(re.fullmatch("[a-z][a-z0-9-]{1,48}", name), "invalid_name")
    require(set(limits) == {"max_slots", "provider_seconds", "output_bytes"}
            and all(type(v) is int and v > 0 for v in limits.values()), "limits")
    frozen = {}
    for case, data in cases.items():
        files, writable, cwd = data["files"], list(data["writable"]), data["cwd"]
        require(re.fullmatch(ID, case) and data["prompt"].strip(), "invalid_case")
        require(files and all(map(safe, [*files, *writable])), "unsafe_path")
        require(len({k.lower() for k in files}) == len(files), "case_collision")
        require(cwd == "." or (safe(cwd) and any(f.startswith(cwd+"/") for f in files)), "start_folder")
        # Brackets are glob syntax in client rules, so a writable path must be literal.
        require(len(set(writable)) == len(writable) and not any("[" in w or "]" in w for w in writable),
                "writable")
        frozen[case] = dict(files={k: sha(v) for k, v in files.items()}, prompt=data["prompt"],
                            writable=writable, cwd=cwd)
    for setup in setups.values():
        require(set(setup) == {"kind", "model", "effort", "min_remaining_pct", "client_sha256"}, "setup")
    require(0 < len(slots) <= limits["max_slots"], "slot_count")
    require(len({s["id"].lower() for s in slots}) == len(slots), "slot_repeated")
    spent = dict.fromkeys(setups, 0)
    for slot in slots:
        require(set(slot) == {"id", "case", "provider", "seconds", "budget_seconds"}
                and re.fullmatch(ID, slot["id"]), "slot")
        require(slot["case"] in cases and slot["provider"] in setups, "slot_reference")
        require(0 < slot["seconds"] <= slot["budget_seconds"], "slot_time")
        spent[slot["provider"]] += slot["budget_seconds"]
    require(all(v <= limits["provider_seconds"] for v in spent.values()), "provider_time")
    return dict(version=1, name=name, cases=frozen, slots=[dict(s) for s in slots],
                setups={k: dict(v) for k, v in setups.items()}, contract=contract,
                limits=dict(limits), retries=0, runtime=runtime())


def position(spec, slot):
    ids = [s["id"] for s in spec["slots"]]
    require(slot in ids, "unknown_slot")
    return ids.index(slot)


def base(root, spec):
    folder = Path(root)/spec["name"]
    for path in (Path(root), folder):
        require(not path.is_symlink() and not path.is_junction(), "linked_runtime")
    return folder


@contextmanager
def lock(root):
    """One operation at a time. The system releases it if the supervisor dies."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root/"launch.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("another_operation_active") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def materialize(files, dest, outbox=None):
    """Write the frozen files, plus an attempt's changed files, into a new folder."""
    dest.mkdir(parents=True, exist_ok=False)
    for name, data in {**files, **(outbox or {})}.items():
        require(safe(name), "unsafe_path")
        target = dest/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return dest


def expected_files(spec, slot, files):
    case = spec["cases"][slot["case"]]
    require({k: sha(v) for k, v in files.items()} == case["files"], "source_changed")
    return case


def assess(spec, slot, folder, reading):
    """Derive the summary from stored evidence only, so verify() can repeat it."""
    case, data = spec["cases"][slot["case"]], folder/"capture"
    process = read(data/"process.json") if (data/"process.json").exists() else None
    summary = dict(slot=slot["id"], case=slot["case"], provider=slot["provider"], automatic_adoption=False,
                   trace_complete=None, changed=None, observed=None, requested=None, usage=None,
                   seconds=None, denials=None, commands=None, overage=None)
    if process is None or reading is None:
        return dict(summary, status="blocked", causes=["interrupted"])
    before, after = read(data/"before.json"), read(data/"after.json")
    seen, writable = read(data/"observed.json"), set(case["writable"])
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    causes = [process["cause"]] if process["cause"] else []
    flags = [
        ("exit_code", process["cause"] is None and process["exit_code"] != 0),
        ("source_changed", {k: v["sha256"] for k, v in before.items()} != case["files"]),
        ("observer_lost", not seen["healthy"]),
        ("change_not_observed", not set(changed) <= set(seen["files"])),
        ("scope", not set(changed) | set(seen["files"]) | set(reading["writes"]) <= writable),
        ("deletion", any(k not in after for k in changed)),
        ("invalid_events", bool(reading["invalid_lines"])),
        ("unknown_events", bool(reading["unknown"])),
        ("incomplete_events", not reading["completed"]),
        ("client_failure", bool(reading["failures"])),
        ("unexpected_tool_or_setup", bool(reading["unexpected"])),
        ("paid_overage", reading["overage"]),
        ("missing_message", not (isinstance(reading["message"], str) and reading["message"].strip())),
        ("missing_usage", not reading["usage"] or not all(
            reading["usage"][k] > 0 for k in ("input_tokens", "output_tokens"))),
    ]
    causes += [name for name, hit in flags if hit]
    return dict(summary, status="blocked" if causes else "needs_review", causes=causes, changed=changed,
                observed=seen["files"], requested=sorted(set(reading["writes"])), usage=reading["usage"],
                seconds=process["seconds"], denials=reading["denials"], commands=reading["commands"],
                overage=reading["overage"])


def interpreted(spec, slot, folder, provider):
    """Provider reading, stored so later checks do not need the client."""
    data = folder/"capture"
    if not (data/"process.json").exists():
        return None
    where = read(folder/"checks.json")["worker"]
    worker = Path(where)
    try:
        return provider.interpret(data/"events.jsonl", worker, worker/spec["cases"][slot["case"]]["cwd"],
                                  spec["setups"][slot["provider"]])
    except (ValueError, TypeError, AttributeError, KeyError) as error:
        return dict(providers.blank(1), notes=["unreadable:"+type(error).__name__])


def seal(spec, slot, folder, reading, after):
    write(folder/"reading.json", reading)
    write(folder/"quota-after.json", after)
    summary = assess(spec, slot, folder, reading)
    write(folder/"summary.json", summary)
    index = dict(plan=identity(spec), slot=slot["id"], capture=inventory(folder/"capture")
                 if (folder/"capture").exists() else {},
                 outbox=inventory(folder/"outbox") if (folder/"outbox").exists() else {},
                 files={n: sha((folder/n).read_bytes()) for n in (*SEALED, "reading.json", "failure.json")
                        if (folder/n).exists()})
    write(folder/"index.json", index)
    return dict(summary, receipt=identity(index))


def verify(spec, slot_id, receipt, root):
    """Recheck one sealed attempt and return its summary."""
    slot = spec["slots"][position(spec, slot_id)]
    folder = base(root, spec)/slot_id
    require((folder/"index.json").is_file(), "not_sealed")
    index = read(folder/"index.json")
    require(identity(index) == receipt and index["slot"] == slot_id and index["plan"] == identity(spec),
            "receipt_mismatch")
    now = {n: inventory(folder/n) if (folder/n).exists() else {} for n in ("capture", "outbox")}
    require(all(now[n] == index[n] for n in now) and all(
        (folder/n).is_file() and sha((folder/n).read_bytes()) == v for n, v in index["files"].items()),
        "evidence_changed")
    summary = assess(spec, slot, folder, read(folder/"reading.json"))
    require(summary == read(folder/"summary.json"), "summary_changed")
    return summary


def attachments(folder):
    path = folder/"attachments"
    return inventory(path) if path.exists() else {}


def verify_release(spec, slot_id, receipt, root):
    """Recheck this release and every earlier one through the chain of claims."""
    current, result = position(spec, slot_id), None
    while True:
        slot = spec["slots"][current]["id"]
        folder = base(root, spec)/slot
        require((folder/"release.json").is_file(), "not_released")
        note = read(folder/"release.json")
        require(identity(note) == receipt and note["slot"] == slot, "release_mismatch")
        require(note["attachments"] == attachments(folder), "attachment_changed")
        verify(spec, slot, note["receipt"], root)
        result = result or note
        receipt = read(folder/"claim.json")["previous"]
        if current == 0:
            require(receipt is None, "release_mismatch")
            return result
        current -= 1


def gate(spec, slot_id, approved, previous, root):
    require(approved == identity(spec), "exact_approval_required")
    require(spec["runtime"] == runtime(), "runtime_changed")
    index, folder = position(spec, slot_id), base(root, spec)
    if folder.exists():
        require((folder/"plan.json").is_file() and read(folder/"plan.json") == spec, "plan_mismatch")
    require(not (folder/slot_id).exists(), "slot_used")
    if index:
        note = verify_release(spec, spec["slots"][index-1]["id"], previous, root)
        require(note["decision"] == "continue", "sequence_stopped")
    else:
        require(previous is None, "first_slot_has_no_receipt")
    setup = spec["setups"][spec["slots"][index]["provider"]]
    require(all(isinstance(setup[k], str) and setup[k].strip() for k in ("model", "effort")),
            "model_or_effort_undecided")
    require(setup["min_remaining_pct"] is not None, "quota_floor_undecided")


def dispatch(action, spec, slot_id, files, provider, root, approved=None, previous=None):
    """check: preflight only. run: consumes the slot just before starting the client."""
    require(action in ("check", "run"), "unknown_action")
    slot = spec["slots"][position(spec, slot_id)]
    setup, case = spec["setups"][slot["provider"]], expected_files(spec, slot, files)
    require(provider.kind == setup["kind"], "provider_mismatch")
    with lock(root):
        live = action == "run"
        if live:
            gate(spec, slot_id, approved, previous, root)
        require(file_sha(provider.executable()) == setup["client_sha256"], "client_changed")
        auth = provider.authentication()
        require(not live or auth == "subscription", "login_required")
        with tempfile.TemporaryDirectory(dir=root, prefix="work-") as temp:
            scratch = Path(temp).resolve()
            worker = materialize(files, scratch/"worker")
            cwd = (worker/case["cwd"]).resolve()
            shown = dict(setup, model=setup["model"] or "undecided", effort=setup["effort"] or "medium")
            with provider.session(scratch, worker, cwd, case, shown) as session:
                require(inventory(worker) == case["files"], "preflight_changed_source")
                quota = provider.quota()
                enough = providers.sufficient(quota, setup["min_remaining_pct"])
                if not live:
                    return dict(agent_runs=0, slot=slot_id, plan=identity(spec), authentication=auth,
                                checks=session["checks"], quota=quota, margin=enough)
                require(enough, "quota_unverified_or_low")
                folder = base(root, spec)/slot_id
                if not folder.parent.exists():
                    folder.parent.mkdir()
                    write(folder.parent/"plan.json", spec)
                folder.mkdir()  # Exclusive. From here on the slot is spent, whatever happens.
                write(folder/"claim.json", dict(plan=identity(spec), slot=slot_id, previous=previous))
                write(folder/"checks.json", dict(client=session["checks"], worker=str(worker),
                                                 settings_sha256=sha(session["settings"].encode())))
                write(folder/"quota-before.json", quota)
                failure = None
                try:
                    done = record.run(session["command"], folder/"capture", worker, cwd=cwd,
                                      env=session["env"], seconds=slot["seconds"],
                                      max_bytes=spec["limits"]["output_bytes"])
                    outbox = folder/"outbox"
                    for name, data in done["contents"].items():
                        if name in case["writable"] and len(data) <= MAX_FILE:
                            (outbox/name).parent.mkdir(parents=True, exist_ok=True)
                            (outbox/name).write_bytes(data)
                except Exception as error:
                    failure = type(error).__name__+":"+str(error)[:200]
                try:
                    after = getattr(provider, "after_quota", provider.quota)()
                except Exception as error:
                    after = dict(status="unavailable", reason=type(error).__name__, windows={})
                if failure:
                    write(folder/"failure.json", dict(reason=failure))
                return seal(spec, slot, folder, interpreted(spec, slot, folder, provider), after)


def recover(spec, slot_id, root):
    """Seal a slot left open by a dead supervisor. It stays spent and blocked."""
    slot = spec["slots"][position(spec, slot_id)]
    with lock(root):
        folder = base(root, spec)/slot_id
        require((folder/"claim.json").is_file(), "not_claimed")
        require(not (folder/"index.json").exists(), "already_sealed")
        for name in ("reading.json", "quota-after.json", "summary.json"):
            if (folder/name).exists():
                (folder/name).rename(folder/("partial-"+name))
        return seal(spec, slot, folder, None, dict(status="unavailable", windows={}))


def image_size(data):
    """Pixel size from the original bytes of a PNG or baseline/progressive JPEG."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return list(struct.unpack(">II", data[16:24]))
    if data[:2] == b"\xff\xd8":
        at = 2
        while at+9 < len(data) and data[at] == 0xff:
            marker, size = data[at+1], struct.unpack(">H", data[at+2:at+4])[0]
            if marker in (0xc0, 0xc1, 0xc2):
                height, width = struct.unpack(">HH", data[at+5:at+9])
                return [width, height]
            at += 2+size
    raise ValueError("image_format")


def attach(spec, slot_id, receipt, kind, items, note, root):
    """Copy originals once, after sealing and before release.

    items: name -> path. note: JSON metadata from the supervisor. Pixel sizes are read here.
    """
    require(re.fullmatch("[a-z][a-z0-9-]{1,30}", kind) and isinstance(note, dict), "attachment_kind")
    require(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", n) and n != "manifest.json" for n in items),
            "attachment_name")
    require(len({n.lower() for n in items}) == len(items), "attachment_name")
    with lock(root):
        verify(spec, slot_id, receipt, root)
        folder = base(root, spec)/slot_id
        require(not (folder/"release.json").exists(), "already_released")
        used = {v for k, v in attachments(folder).items() if not k.endswith("manifest.json")}
        loaded, listing = {}, {}
        for name, path in items.items():
            path = Path(path)
            require(path.is_file() and not path.is_symlink(), "attachment_missing")
            data = path.read_bytes()
            digest = sha(data)
            require(digest not in used, "attachment_repeated")
            used.add(digest)
            image = path.suffix.lower() in (".png", ".jpg", ".jpeg")
            loaded[name] = data
            listing[name] = dict(sha256=digest, size=len(data), pixels=image_size(data) if image else None)
        dest = folder/"attachments"/kind
        dest.mkdir(parents=True, exist_ok=False)
        for name, data in loaded.items():
            with (dest/name).open("xb") as stream:
                stream.write(data)
        manifest = dict(kind=kind, slot=slot_id, receipt=receipt, provider=spec["slots"][
            position(spec, slot_id)]["provider"], items=listing, note=note)
        write(dest/"manifest.json", manifest)
        return manifest


def release(spec, slot_id, receipt, decision, reviewer, reason, root, authorization=None):
    """Record the supervisor's decision. Continuing after a block needs a new authorization.

    The program cannot prove who wrote this. The project keeps that responsibility.
    """
    require(decision in ("continue", "stop"), "decision")
    require(all(isinstance(v, str) and v.strip() for v in (reviewer, reason)), "reviewer_and_reason")
    with lock(root):
        summary = verify(spec, slot_id, receipt, root)
        require(decision == "stop" or summary["status"] == "needs_review" or
                (isinstance(authorization, str) and authorization.strip()), "new_authorization_required")
        folder = base(root, spec)/slot_id
        note = dict(slot=slot_id, receipt=receipt, decision=decision, reviewer=reviewer, reason=reason,
                    authorization=authorization, attachments=attachments(folder))
        write(folder/"release.json", note)
        return identity(note)


def outbox(spec, slot_id, receipt, root):
    """Changed files of a clean attempt, for a separate verifier copy."""
    summary = verify(spec, slot_id, receipt, root)
    require(summary["status"] == "needs_review", "attempt_blocked")
    folder = base(root, spec)/slot_id/"outbox"
    files = {k: v["data"] for k, v in capture.snapshot(folder).items()} if folder.exists() else {}
    require(sorted(files) == summary["changed"], "outbox_incomplete")
    return files


def status(spec, root):
    """Slots spent so far. Reads only this plan's folder and starts nothing."""
    folder, rows = base(root, spec), []
    for slot in spec["slots"]:
        here = folder/slot["id"]
        state = ("unused" if not here.exists() else "released" if (here/"release.json").exists()
                 else "sealed" if (here/"index.json").exists() else "open")
        rows.append(dict(slot=slot["id"], provider=slot["provider"], state=state,
                         summary=read(here/"summary.json")["status"] if (here/"summary.json").exists() else None))
    return dict(plan=identity(spec), slots=rows, spent=sum(r["state"] != "unused" for r in rows))

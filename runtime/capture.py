"""Capture a child process; the CLI below runs only synthetic Python fixtures.

There is no model launch path in this CLI. A supervisor must supply an authorized
command and explicit limits to capture_process after its separate approval.
"""

import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def snapshot(worker):
    result = {}
    for path in worker.rglob("*"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("Links are not accepted in captured workspace")
        if path.is_file():
            data = path.read_bytes()
            result[path.relative_to(worker).as_posix()] = {
                "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "data": data}
    return result


def event_summary(path):
    events, invalid, completions, failures, usage = 0, 0, 0, 0, None
    unknown = set()
    known = {"thread.started", "turn.started", "turn.completed", "turn.failed", "error",
             "item.started", "item.updated", "item.completed"}
    for line in path.read_bytes().splitlines():
        try:
            event = json.loads(line.decode("utf-8"))
            if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                raise ValueError()
        except ValueError:
            invalid += 1
            continue
        events += 1
        kind = event["type"]
        if kind not in known:
            unknown.add(kind)
        if kind in {"turn.failed", "error"}:
            failures += 1
        if kind == "turn.completed":
            completions += 1
            current = event.get("usage")
            if isinstance(current, dict):
                # Keep reported counters; never infer missing values as zero.
                usage = {key: value for key, value in current.items()
                         if isinstance(value, int) and not isinstance(value, bool) and value >= 0}
    return {"events": events, "invalid_lines": invalid, "completed_turns": completions,
            "failure_events": failures, "unknown_types": sorted(unknown), "usage": usage,
            "usage_scope": "last completed turn as reported; no cost or session-total inference"}


def stop_tree(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return "process_group_kill_requested"


class WindowsJob:
    """Own the trusted helper and descendants; a closed job kills all members."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        class Basic(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                        ("flags", w.DWORD), ("min_working", ctypes.c_size_t),
                        ("max_working", ctypes.c_size_t), ("process_limit", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
        class Counters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in
                        ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]
        class Extended(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", Counters), ("process_memory", ctypes.c_size_t),
                        ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                        ("peak_job", ctypes.c_size_t)]
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        api.CreateJobObjectW.restype = w.HANDLE
        api.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        api.SetInformationJobObject.restype = w.BOOL
        api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        api.AssignProcessToJobObject.restype = w.BOOL
        api.CloseHandle.argtypes = [w.HANDLE]
        api.CloseHandle.restype = w.BOOL
        self.api, self.ctypes = api, ctypes
        self.handle = api.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = Extended()
        info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def assign(self, process):
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise self.ctypes.WinError(self.ctypes.get_last_error())

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def start_child(command, worker, env):
    if os.name != "nt":
        return subprocess.Popen(command, cwd=worker, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True), None
    job = WindowsJob()
    # The helper waits for stdin before starting the command. Assignment to the
    # job therefore precedes execution, with no race to spawn uncaptured children.
    try:
        process = subprocess.Popen([sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), "--capture-child"],
            cwd=worker, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    except BaseException:
        job.close()
        raise
    try:
        job.assign(process)
        process.stdin.write((json.dumps(command) + "\n").encode("utf-8"))
        process.stdin.close()
        return process, job
    except BaseException:
        job.close()
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if not stream.closed:
                stream.close()
        raise


def capture_process(command, artifact_dir, worker, *, timeout_seconds, max_output_bytes, env=None):
    if timeout_seconds <= 0 or max_output_bytes <= 0:
        raise ValueError("Explicit positive time and output limits required")
    if not command or not all(isinstance(part, str) for part in command):
        raise ValueError("Explicit command array required")
    worker, artifact_dir = worker.resolve(), artifact_dir.resolve()
    if artifact_dir.is_relative_to(worker) or worker.is_relative_to(artifact_dir):
        raise ValueError("Capture destination must be separate from the worker")
    artifact_dir.mkdir(parents=True, exist_ok=False)
    if env is None:
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT"}}
        env.update(TEMP=str(artifact_dir), TMP=str(artifact_dir))
    before = snapshot(worker)
    public = lambda states: {k: {f: v for f, v in state.items() if f != "data"} for k, state in states.items()}
    save(artifact_dir / "workspace-before.json", public(before))
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    try:
        if os.path.isabs(command[0]) and not Path(command[0]).is_file():
            raise FileNotFoundError("Command executable not found")
        process, job = start_child(command, worker, env)
    except OSError as error:
        for name in ("events.jsonl", "stderr.txt", "diff.patch"):
            (artifact_dir / name).write_bytes(b"")
        save(artifact_dir / "workspace-after.json", public(before))
        save(artifact_dir / "usage.json", {"reported": None, "monetary_cost": None})
        save(artifact_dir / "timing.json", {"started_at_utc": started_at,
            "elapsed_seconds": time.monotonic() - started, "exit_code": None})
        result = {"capture_status": "start_failed", "error_type": type(error).__name__,
                  "task_verdict": "not_graded", "changed_files": []}
        save(artifact_dir / "capture-result.json", result)
        return result
    overflow = threading.Event()
    read_errors = []
    lock = threading.Lock()
    total = 0
    def drain(stream, path):
        nonlocal total
        try:
            with path.open("xb") as output:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    with lock:
                        remaining = max(0, max_output_bytes - total)
                        allowed = chunk[:remaining]
                        output.write(allowed)
                        total += len(allowed)
                        if len(allowed) != len(chunk):
                            overflow.set()
        except OSError as error:
            read_errors.append(type(error).__name__)
            overflow.set()
    threads = [threading.Thread(target=drain, args=(stream, artifact_dir / name), daemon=True)
               for stream, name in [(process.stdout, "events.jsonl"), (process.stderr, "stderr.txt")]]
    for thread in threads:
        thread.start()
    cause, termination = None, None
    try:
        while process.poll() is None or any(t.is_alive() for t in threads):
            if job is not None and process.poll() is not None:
                job.close()  # Also close ordinary background descendants on exit.
            if overflow.is_set():
                cause = "output_limit_or_capture_error"
            elif time.monotonic() - started >= timeout_seconds:
                cause = "timeout"
            if cause:
                if job is not None:
                    job.close()
                    termination = "windows_job_closed"
                else:
                    termination = stop_tree(process)
                break
            time.sleep(0.02)
    except BaseException:
        if job is not None:
            job.close()
        else:
            stop_tree(process)
        process.wait(timeout=10)
        for thread in threads:
            thread.join(timeout=3)
        for stream in (process.stdout, process.stderr):
            stream.close()
        save(artifact_dir / "capture-result.json", {"capture_status": "interrupted",
             "task_verdict": "not_graded", "exit_code": process.returncode})
        raise
    process.wait(timeout=10)
    if job is not None:
        job.close()
    for thread in threads:
        thread.join(timeout=3)
    if any(t.is_alive() for t in threads):
        save(artifact_dir / "capture-result.json", {"capture_status": "cleanup_unverified",
             "task_verdict": "not_graded", "termination": termination})
        raise RuntimeError("Capture pipes still open; descendant cleanup is unverified")
    process.stdout.close()
    process.stderr.close()
    if overflow.is_set():
        cause = cause or "output_limit_or_capture_error"
    summary = event_summary(artifact_dir / "events.jsonl")
    if cause is None and (process.returncode != 0 or summary["failure_events"]):
        cause = "process_or_turn_failed"
    if cause is None and (summary["invalid_lines"] or summary["completed_turns"] != 1):
        cause = "invalid_or_incomplete_event_stream"
    final = artifact_dir / "final-message.txt"
    if cause is None and (not final.is_file() or not final.read_bytes().strip()):
        cause = "missing_final_message"
    after = snapshot(worker)
    save(artifact_dir / "workspace-after.json", public(after))
    changed = [name for name in sorted(set(before) | set(after))
               if before.get(name, {}).get("sha256") != after.get(name, {}).get("sha256")]
    patch = []
    for name in changed:
        old, new = before.get(name, {}).get("data", b""), after.get(name, {}).get("data", b"")
        patch += list(difflib.unified_diff(old.decode("utf-8", "replace").splitlines(True),
                                         new.decode("utf-8", "replace").splitlines(True),
                                         fromfile="before/" + name, tofile="after/" + name))
    (artifact_dir / "diff.patch").write_text("".join(patch), encoding="utf-8", newline="")
    timing = {"started_at_utc": started_at, "elapsed_seconds": time.monotonic() - started,
              "exit_code": process.returncode, "termination": termination}
    save(artifact_dir / "timing.json", timing)
    save(artifact_dir / "usage.json", {"reported": summary["usage"], "monetary_cost": None,
                                      "scope": summary["usage_scope"]})
    result = {"capture_status": cause or "captured", "event_summary": summary,
              "changed_files": changed, "read_errors": read_errors,
              "task_verdict": "not_graded", "descendant_containment": "requires real-client smoke verification"}
    save(artifact_dir / "capture-result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("self-test",))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    worker = args.output / "fictional-worker"
    worker.mkdir()
    (worker / "example.txt").write_text("before\n", encoding="utf-8")
    artifact = args.output / "synthetic-capture"
    final = str(artifact.resolve() / "final-message.txt")
    code = ('import json,sys; from pathlib import Path; '
            'print(json.dumps({"type":"turn.started"})); '
            'print("fixture stderr",file=sys.stderr); '
            'Path("example.txt").write_text("after\\n"); '
            'Path(' + repr(final) + ').write_text("synthetic response\\n"); '
            'print(json.dumps({"type":"turn.completed","usage":{"input_tokens":7,"output_tokens":3}}))')
    result = capture_process([sys.executable, "-I", "-S", "-B", "-c", code], artifact, worker,
                             timeout_seconds=10, max_output_bytes=100000)
    save(args.output / "fixture-label.json", {"synthetic": True, "agent_runs": 0, "tokens_are_fixture_data": True})
    print(json.dumps({"synthetic": True, "agent_runs": 0, "capture_status": result["capture_status"]}))
    return 0 if result["capture_status"] == "captured" else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--capture-child"]:
        try:
            command = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
            if not isinstance(command, list) or not all(isinstance(s, str) for s in command):
                raise ValueError("Expected a command array")
            raise SystemExit(subprocess.call(command, stdin=subprocess.DEVNULL))
        except OSError:
            print("Child command failed to start", file=sys.stderr)
            raise SystemExit(127)
    raise SystemExit(main())

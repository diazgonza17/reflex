"""Record one supervised process and the file changes around it. No provider knowledge.

Reuses the containment and snapshot helpers of capture.py without changing them.
"""
import ctypes
import os
from pathlib import Path
import re
import struct
import sys
import threading
import time
from datetime import datetime, timezone

import capture


class Observer:
    """Committed file changes, seen from outside the process. Never attributes a change.

    A sentinel must be seen before start() returns and again in stop(). Without both, or
    after a lost buffer, the record is unhealthy and cannot support an absence claim.
    """

    def __init__(self, folder):
        self.folder = Path(folder)
        self.raw, self.errors = [], []
        self.token = ".observer-" + os.urandom(12).hex()
        self.begun, self.ended = threading.Event(), threading.Event()
        self.thread = None

    def _touch(self, suffix):
        path = self.folder/(self.token+suffix)
        path.write_bytes(b"")
        path.unlink()

    def start(self, seconds=5):
        if sys.platform != "win32":
            raise ValueError("observer_unavailable")
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()
        deadline = time.monotonic()+seconds
        while not self.begun.is_set():
            if time.monotonic() > deadline or self.errors:
                raise ValueError("observer_not_started")
            self._touch("-start")
            self.begun.wait(0.02)
        return self

    def stop(self, seconds=5):
        if self.thread.is_alive():
            try:
                self._touch("-end")
            except OSError:
                self.errors.append("sentinel")
        self.ended.wait(seconds)
        self.thread.join(1)
        return self.report()

    def report(self):
        seen = [(a, n) for a, n in self.raw if not n.startswith(self.token)]
        return dict(healthy=self.begun.is_set() and self.ended.is_set() and not self.errors,
                    errors=list(self.errors), raw=[list(item) for item in seen])

    def _watch(self):
        from ctypes import wintypes as w
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateFileW.restype = w.HANDLE
        api.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
        api.ReadDirectoryChangesW.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.BOOL, w.DWORD,
                                              w.LPVOID, w.LPVOID, w.LPVOID]
        api.CloseHandle.argtypes = [w.HANDLE]
        handle = api.CreateFileW(str(self.folder), 1, 7, None, 3, 0x02000000, None)
        if handle in (None, w.HANDLE(-1).value):
            self.errors.append("open")
            return
        buffer, size = ctypes.create_string_buffer(65536), w.DWORD()
        try:
            while True:
                ok = api.ReadDirectoryChangesW(handle, buffer, len(buffer), True, 1|2|8|16,
                                               ctypes.byref(size), None, None)
                if not ok or not size.value:  # Zero bytes means the system dropped changes.
                    self.errors.append("lost")
                    return
                at = 0
                while True:
                    step, action, count = struct.unpack_from("<III", buffer, at)
                    name = buffer[at+12:at+12+count].decode("utf-16le").replace("\\", "/")
                    if name == self.token+"-start":
                        self.begun.set()
                    if name == self.token+"-end":
                        self.ended.set()
                        return
                    self.raw.append((action, name))
                    if not step:
                        break
                    at += step
        except Exception as error:
            self.errors.append(type(error).__name__)
        finally:
            api.CloseHandle(handle)


def folders(worker):
    return {p.relative_to(worker).as_posix() for p in worker.rglob("*") if p.is_dir()}


def replacements(raw):
    """Temporary files created here and renamed over their own target: temporary -> target.

    Claude Code edits this way (a.ts.tmp.<pid>.<hex> -> a.ts). The write counts for the target.
    A temporary file that existed before, stays behind or lands elsewhere remains a separate path.
    """
    born, found = set(), {}
    for (action, name), (following, target) in zip(raw, [*raw[1:], (0, "")]):
        if action == 1:
            born.add(name)
        if (action == 4 and following == 5 and name in born and name.startswith(target+".tmp.")
                and re.fullmatch(r"[0-9]+\.[0-9a-f]+", name[len(target)+5:])):
            found[name] = target
    return found


def paths(report, known_folders):
    """File paths from a report. Only a plain 'modified' on a known folder is metadata."""
    files, metadata, moved = set(), set(), replacements(report["raw"])
    for action, name in report["raw"]:
        (metadata if action == 3 and name in known_folders else files).add(moved.get(name, name))
    return sorted(files), sorted(metadata)


def run(command, dest, worker, *, cwd, env, seconds, max_bytes):
    """Capture raw output and before/after inventories. Interpretation happens elsewhere."""
    worker, dest = worker.resolve(), dest.resolve()
    if seconds <= 0 or max_bytes <= 0 or not all(isinstance(x, str) for x in command):
        raise ValueError("capture_arguments")
    if dest.is_relative_to(worker) or worker.is_relative_to(dest):
        raise ValueError("capture_destination")
    dest.mkdir(parents=True, exist_ok=False)
    before = capture.snapshot(worker)
    public = lambda s: {k: {f: v[f] for f in ("sha256", "size")} for k, v in s.items()}
    capture.save(dest/"before.json", public(before))
    known = folders(worker)
    observer = Observer(worker).start()
    began, clock = datetime.now(timezone.utc).isoformat(), time.monotonic()
    result = dict(cause=None, exit_code=None, started_at_utc=began)
    overflow, total, lock = threading.Event(), [0], threading.Lock()

    def drain(stream, path):
        try:
            with path.open("xb") as output:
                while chunk := stream.read1(65536):
                    with lock:
                        part = chunk[:max(0, max_bytes-total[0])]
                        total[0] += len(part)
                        output.write(part)
                    if len(part) != len(chunk):
                        overflow.set()
        except OSError:
            overflow.set()

    process = job = None
    threads = []
    stop = lambda: job.close() if job is not None else capture.stop_tree(process)
    try:
        try:
            process, job = capture.start_child(command, cwd, env)
        except OSError as error:
            result["cause"] = "start_failed:"+type(error).__name__
        if process is not None:
            threads = [threading.Thread(target=drain, args=(s, dest/n), daemon=True)
                       for s, n in ((process.stdout, "events.jsonl"), (process.stderr, "stderr.txt"))]
            for thread in threads:
                thread.start()
            while process.poll() is None or any(t.is_alive() for t in threads):
                if process.poll() is not None and job is not None:
                    job.close()
                if overflow.is_set():
                    result["cause"] = "output_limit"
                elif time.monotonic()-clock >= seconds:
                    result["cause"] = "timeout"
                if result["cause"]:
                    break
                time.sleep(0.02)
    finally:
        result["seconds"] = time.monotonic()-clock
        if process is not None:
            stop()
            process.wait(timeout=10)
            for thread in threads:
                thread.join(3)
            if any(t.is_alive() for t in threads):
                result["cause"] = "cleanup_unverified"
            else:
                process.stdout.close()
                process.stderr.close()
            result["exit_code"] = process.returncode
            if overflow.is_set():
                result["cause"] = result["cause"] or "output_limit"
        report = observer.stop()
    after = capture.snapshot(worker)
    capture.save(dest/"after.json", public(after))
    files, metadata = paths(report, known | folders(worker))
    capture.save(dest/"observed.json", dict(report, files=files, metadata=metadata))
    capture.save(dest/"process.json", result)
    for name in ("events.jsonl", "stderr.txt"):
        (dest/name).touch()
    changed = sorted(k for k in before.keys() | after.keys()
                     if before.get(k, {}).get("sha256") != after.get(k, {}).get("sha256"))
    return dict(result, changed=changed, contents={k: after[k]["data"] for k in changed if k in after})

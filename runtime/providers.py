"""Client adapters for launch.py. Each one builds a command and reads its own event stream.

Constructing an adapter starts nothing. Policy values such as the model, effort, time and
quota floor come from the reviewed plan, never from this file.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import client
import guides
import probe
import quota

WINDOWS = (("primary", 300), ("secondary", 10080))
QUOTA_AGE = 900
ANCESTORS = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", ".claude/rules",
             "AGENTS.md", "AGENTS.override.md")


def require(condition, code):
    if not condition:
        raise ValueError(code)


def lines(path):
    """Parsed events and the number of lines that are not a typed JSON object."""
    events, invalid = [], 0
    for line in path.read_bytes().splitlines():
        try:
            event = json.loads(line.decode("utf8"))
            require(isinstance(event, dict) and isinstance(event.get("type"), str), "event")
            events.append(event)
        except ValueError:
            invalid += 1
    return events, invalid


def blank(invalid):
    return dict(completed=False, failures=0, invalid_lines=invalid, unknown=[], usage=None,
                message=None, writes=[], denials=[], commands=[], unexpected=[], notes=[],
                overage=False)


def counter(data, key):
    value = data.get(key, 0)
    require(type(value) is int and value >= 0, "usage")
    return value


def locate(name, worker, cwd):
    """Path relative to the worker, or an 'outside:' marker. Never opens the target."""
    if not isinstance(name, str) or not name.strip():
        return "outside:unknown"
    path = Path(name)
    path = Path(os.path.normpath(path if path.is_absolute() else Path(cwd)/path))
    try:
        return path.relative_to(worker).as_posix()
    except ValueError:
        return "outside:"+path.as_posix()


def sufficient(report, floor):
    """Both account windows, current, with at least `floor` percent left. No floor, no run."""
    if type(floor) not in (int, float) or not 0 <= floor <= 100 or not isinstance(report, dict):
        return False
    now, windows = time.time(), report.get("windows") or {}
    seen = report.get("observed_at")
    fresh = type(seen) in (int, float) and -60 <= now-seen <= QUOTA_AGE
    good = lambda w, minutes: (isinstance(w, dict) and w.get("windowDurationMins") == minutes
        and type(w.get("resetsAt")) in (int, float) and w["resetsAt"] > now
        and type(w.get("usedPercent")) in (int, float) and 0 <= w["usedPercent"] <= 100-floor)
    return report.get("status") == "observed" and fresh and all(
        good(windows.get(name), minutes) for name, minutes in WINDOWS)


def manual_quota(five_hour_used, five_hour_resets, weekly_used, weekly_resets, observer, seen=None):
    """Supervisor's reading of the client's own usage screen. Times are Unix seconds."""
    require(isinstance(observer, str) and observer.strip(), "observer_required")
    pair = zip(WINDOWS, ((five_hour_used, five_hour_resets), (weekly_used, weekly_resets)))
    return dict(status="observed", source="manual", observer=observer,
                observed_at=time.time() if seen is None else seen,
                windows={name: dict(windowDurationMins=minutes, usedPercent=used, resetsAt=resets)
                         for (name, minutes), (used, resets) in pair})


def inherited_guides(worker):
    """Guides in a parent folder would reach the participant. Only names are returned."""
    return [str(parent/name) for parent in Path(worker).resolve().parents
            for name in ANCESTORS if (parent/name).exists()]


def patiently(call, tries=4):
    """Repeat an offline diagnostic that timed out. Never use it to start a participant.

    The Codex metadata command was seen to hang at random, with no output (7 of 30 calls).
    """
    for left in range(tries-1, -1, -1):
        try:
            return call()
        except subprocess.TimeoutExpired:
            if not left:
                raise ValueError("client_diagnostic_timeout") from None


def metadata(command, cwd, env, seconds=30):
    return subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=seconds)


class Codex:
    kind = "codex"
    known = {"thread.started", "turn.started", "turn.completed", "turn.failed", "error",
             "item.started", "item.updated", "item.completed"}
    items = {"agent_message", "reasoning", "todo_list", "command_execution", "file_change", "error"}

    def __init__(self, exe, canary=True):
        self.exe, self.canary = str(exe), canary

    def executable(self):
        return Path(self.exe)

    def authentication(self):
        root, _, env = client.context()
        state = client.status(self.exe, root, env)
        return "subscription" if state == "chatgpt_cached" else state

    def quota(self):
        root, _, env = client.context()
        raw = quota.observe(self.exe, root, env)
        found = raw.get("windows", {})
        return dict(status=raw["status"], source="client", observed_at=time.time(),
                    windows=found.get("codex") or found.get("default") or {})

    @contextmanager
    def session(self, scratch, worker, cwd, task, setup):
        _, home, env = client.context()
        temp = scratch/"tmp"
        temp.mkdir()
        env = dict(env, TEMP=str(temp), TMP=str(temp))
        config = "".join(f"{k}={json.dumps(v)}\n" for k, v in (("model", setup["model"]),
                 ("model_reasoning_effort", setup["effort"]), ("service_tier", "default")))
        config += probe.config_text(worker, temp, set(), "trial", task["writable"])
        checks = {}
        if self.canary:
            mode = "edit" if task["writable"] else "read"
            checks["canary"] = patiently(lambda: probe.probe(
                self.exe, scratch/("canary-"+os.urandom(4).hex()), mode))
        plain = scratch/"metadata"
        plain.mkdir()
        (plain/"config.toml").write_text(config, encoding="utf8")
        patiently(lambda: probe.verify_context(
            self.exe, plain, cwd, dict(env, CODEX_HOME=str(plain)), task["prompt"]))
        name = "launch-"+os.urandom(10).hex()
        file = home/(name+".config.toml")
        with file.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(config)
        try:
            shown = patiently(lambda: metadata(
                [self.exe, "--profile", name, "debug", "prompt-input", task["prompt"]], cwd, env, 15))
            require(shown.returncode == 0, "profile_render_failed")
            probe.validate_context(json.loads(shown.stdout), file, home)
            checks["permissions"] = True
            command = [self.exe, "--profile", name, "exec", "--strict-config", "--model", setup["model"],
                       "--ephemeral", "--ignore-rules", "--skip-git-repo-check", "--json",
                       "--color", "never", "-C", str(cwd), "--", task["prompt"]]
            yield dict(command=command, env=env, checks=checks, settings=config)
        finally:
            file.unlink()

    def interpret(self, path, worker, cwd, setup):
        events, invalid = lines(path)
        out = blank(invalid)
        unknown, turns, finished = set(), 0, {}
        for event in events:
            kind = event["type"]
            if kind not in self.known:
                unknown.add(kind)
            out["failures"] += kind in ("turn.failed", "error")
            if kind == "turn.completed":
                turns += 1
                use = event.get("usage")
                if isinstance(use, dict):
                    out["usage"] = {k: counter(use, k) for k in
                                    ("input_tokens", "cached_input_tokens", "output_tokens")}
            item = event.get("item")
            if kind.startswith("item.") and isinstance(item, dict):
                # A started item without its completion still counts as an attempt.
                finished[str(item.get("id", len(finished)))] = item
        for item in finished.values():
            name = str(item.get("type"))
            if name not in self.items:
                out["unexpected"].append(name)
            elif name == "agent_message":
                out["message"] = item.get("text")
            elif name == "command_execution":
                out["commands"].append(dict(command=item.get("command"), status=item.get("status"),
                                            exit_code=item.get("exit_code")))
            elif name == "file_change":
                for change in item.get("changes") or [{}]:
                    target = locate(change.get("path"), worker, cwd)
                    out["writes"].append(target)
                    if item.get("status") != "completed":
                        out["denials"].append(dict(tool=name, target=target))
            elif name == "error":
                out["notes"].append(str(item.get("message"))[:300])
        out.update(completed=turns == 1, unknown=sorted(unknown))
        return out


class Claude:
    """File tools only. This client has no native Windows shell sandbox in the reviewed build."""
    kind = "claude"
    tools = ("Read", "Edit", "Write", "Glob", "Grep")
    edits = {"Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path",
             "NotebookEdit": "notebook_path"}
    known = {"system", "assistant", "user", "result", "rate_limit_event"}
    # ui_invalidate and thinking_tokens were seen in recorded 2.1.353 sessions.
    notices = {"init", "permission_denied", "status", "api_retry", "compact_boundary",
               "ui_invalidate", "thinking_tokens"}

    def __init__(self, exe, home, reading=None):
        self.exe, self.home, self.reading = str(exe), Path(home), reading

    def executable(self):
        return Path(self.exe)

    def environment(self, temp):
        # An allowlist, so API keys and cloud provider variables never reach the client.
        env = {k: v for k, v in os.environ.items() if k.upper() in probe.ENV_KEYS}
        env.update(CLAUDE_CONFIG_DIR=str(self.home), DISABLE_AUTOUPDATER="1",
                   CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", TEMP=str(temp), TMP=str(temp))
        return env

    def authentication(self):
        if not self.home.is_dir():
            return "login_required"
        shown = metadata([self.exe, "auth", "status"], self.home, self.environment(self.home))
        try:
            state = json.loads(shown.stdout)
        except ValueError:
            return "unverified"
        if state.get("loggedIn") is False:
            return "login_required"
        paid = state.get("apiProvider") != "firstParty" or state.get("authMethod") != "claude.ai"
        return "unverified" if paid else "subscription"

    def quota(self):
        """No documented read-only source. Without a manual reading the run is refused."""
        return self.reading or dict(status="manual_reading_required", source="manual", windows={})

    def after_quota(self):
        # The earlier reading must not be repeated as if it had been taken after the run.
        return dict(status="manual_reading_required", source="manual", windows={})

    @contextmanager
    def session(self, scratch, worker, cwd, task, setup):
        found = inherited_guides(worker)
        require(not found, "inherited_guides")
        for name in ("CLAUDE.md", "settings.json", "rules", "agents", "skills"):
            require(not (self.home/name).exists(), "unexpected_client_customization")
        # The client leaves its own store entry after a first run. Anything else was installed.
        for path in (self.home/"plugins").rglob("*"):
            require(path.is_dir() or (path.parent == self.home/"plugins"/"store" and
                    re.fullmatch(r"cc-plugin-[a-z0-9-]+_builtin-[0-9a-f]+\.json", path.name)),
                    "unexpected_client_customization")
        temp = scratch/"tmp"
        temp.mkdir()
        relative = [Path(os.path.relpath(worker/name, cwd)).as_posix() for name in task["writable"]]
        require(not any(r.startswith("../") for r in relative), "writable_outside_start_folder")
        siblings = sorted(p for p in worker.iterdir() if p.is_dir() and not (p.is_relative_to(cwd) or cwd.is_relative_to(p)))
        # The restricted mode does not look for CLAUDE.md. Naming the start folder as an additional
        # one loads it, with no extra access. Sibling guides stay out, as in a normal session.
        settings = dict(disableAllHooks=True, claudeMdExcludes=[p.as_posix()+"/**" for p in siblings],
                        permissions=dict(
            allow=[f"Edit(./{name})" for name in relative],
            deny=["Bash", "PowerShell", "WebFetch", "WebSearch", "Agent"]))
        command = [self.exe, "-p", "--restricted", "--strict-mcp-config", "--no-chrome",
                   "--disable-slash-commands", "--no-session-persistence",
                   "--tools", ",".join(self.tools), "--permission-mode", "dontAsk",
                   "--permission-prompts", "none", "--settings", json.dumps(settings),
                   "--model", setup["model"], "--effort", setup["effort"]]
        for folder in (*siblings, cwd):
            command += ["--add-dir", str(folder)]
        command += ["--output-format", "stream-json", "--verbose", "--", task["prompt"]]
        env = dict(self.environment(temp), CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD="1")
        loaded = guides.verify(command, worker, cwd, env, scratch/"guides-profile")
        # The operating system does not enforce this scope; a pilot must demonstrate it.
        yield dict(command=command, env=env, settings=json.dumps(settings, sort_keys=True),
                   checks=dict(inherited_guides=False, guides=loaded, os_sandbox=False, permissions=None))

    def interpret(self, path, worker, cwd, setup):
        events, invalid = lines(path)
        out = blank(invalid)
        unknown, starts, results, requests, denied = set(), [], [], {}, {}
        for event in events:
            kind = event["type"]
            if kind not in self.known:
                unknown.add(kind)
            elif kind == "system":
                name = event.get("subtype")
                if name not in self.notices:
                    unknown.add("system:"+str(name))
                if name == "init":
                    starts.append(event)
                if name == "permission_denied":
                    denied[event.get("tool_use_id") or len(denied)] = event.get("tool_name")
            elif kind == "rate_limit_event":
                info = event.get("rate_limit_info") or {}
                out["overage"] |= info.get("isUsingOverage") is True
            elif kind == "assistant":
                for part in (event.get("message") or {}).get("content") or []:
                    if isinstance(part, dict) and part.get("type") == "tool_use":
                        requests[part.get("id") or len(requests)] = part
            elif kind == "result":
                results.append(event)
        for part in requests.values():
            name, given = part.get("name"), part.get("input") or {}
            if name in self.edits:
                out["writes"].append(locate(given.get(self.edits[name]), worker, cwd))
            if name not in self.tools:
                out["unexpected"].append(str(name))
        for result in results:
            for item in result.get("permission_denials") or []:
                denied[item.get("tool_use_id") or len(denied)] = item.get("tool_name")
                if item.get("tool_use_id") not in requests and item.get("tool_name") in self.edits:
                    given = item.get("tool_input") or {}
                    out["writes"].append(locate(given.get(self.edits[item["tool_name"]]), worker, cwd))
        for key, name in denied.items():
            given = (requests.get(key) or {}).get("input") or {}
            target = given.get("file_path") or given.get("notebook_path") or given.get("path")
            out["denials"].append(dict(tool=name, target=locate(target, worker, cwd) if target else None))
        last = results[-1] if results else {}
        out["failures"] = sum(r.get("is_error") is True or r.get("subtype") != "success" for r in results)
        out["completed"] = len(results) == 1 and len(starts) == 1
        out["message"] = last.get("result")
        use = last.get("usage")
        if isinstance(use, dict):
            cached = counter(use, "cache_read_input_tokens")
            out["usage"] = dict(cached_input_tokens=cached, output_tokens=counter(use, "output_tokens"),
                input_tokens=counter(use, "input_tokens")+cached+counter(use, "cache_creation_input_tokens"))
        for start in starts:
            offered = set(start.get("tools") or [])
            if not {"Read", "Edit", "Write"} <= offered <= set(self.tools):
                out["unexpected"].append("tool_set")
            if start.get("mcp_servers"):
                out["unexpected"].append("mcp_servers")
            if start.get("model") != setup["model"]:
                out["unexpected"].append("model")
            if start.get("apiKeySource") not in (None, "none"):
                out["unexpected"].append("api_key")
        out["unknown"] = sorted(unknown)
        return out

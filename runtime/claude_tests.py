"""Claude adapter with file tools plus run_tests. providers.py stays unchanged for its consumers."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re

import providers
import run_tests
import sources

NAME = f"mcp__{run_tests.SERVER}__{run_tests.TOOL}"


def fingerprint(setting):
    """Put this in the plan's contract: launch.runtime() does not cover these modules."""
    code = [(Path(m).read_bytes().replace(b"\r\n", b"\n")) for m in (run_tests.__file__, sources.__file__, __file__)]
    return hashlib.sha256(b"\0".join([*code, json.dumps(setting, sort_keys=True).encode()])).hexdigest()


class ClaudeWithTests(providers.Claude):
    builtin = providers.Claude.tools
    tools = (*builtin, NAME)

    def __init__(self, exe, home, setting, reading=None):
        super().__init__(exe, home, reading)
        self.setting = setting

    @contextmanager
    def session(self, scratch, worker, cwd, task, setup):
        with super().session(scratch, worker, cwd, task, setup) as made:
            command = list(made["command"])
            command[command.index("--tools")+1] = ",".join(self.builtin)
            settings = json.loads(command[command.index("--settings")+1])
            settings["permissions"]["allow"].append(NAME)
            command[command.index("--settings")+1] = json.dumps(settings)
            program, *args = run_tests.server(self.setting, cwd, scratch)
            servers = dict(mcpServers={run_tests.SERVER: dict(type="stdio", command=program, args=args)})
            at = command.index("--strict-mcp-config")
            command[at:at] = ["--mcp-config", json.dumps(servers)]
            yield dict(made, command=command,
                       settings=json.dumps([settings, self.setting], sort_keys=True))

    def interpret(self, path, worker, cwd, setup):
        out = super().interpret(path, worker, cwd, setup)
        events, _ = providers.lines(path)
        starts = [e for e in events if e["type"] == "system" and e.get("subtype") == "init"]
        ready = all([(s.get("name"), s.get("status")) for s in e.get("mcp_servers") or []]
                    == [(run_tests.SERVER, "connected")] and NAME in (e.get("tools") or []) for e in starts)
        out["unexpected"] = [x for x in out["unexpected"] if x != "mcp_servers"]
        if not ready:
            out["unexpected"].append("tests_tool_unavailable")
        calls, replies = [], {}
        for event in events:
            content = (event.get("message") or {}).get("content") if event["type"] in ("assistant", "user") else None
            for part in content if isinstance(content, list) else []:
                if part.get("type") == "tool_use" and part.get("name") == NAME:
                    calls.append(part.get("id"))
                elif part.get("type") == "tool_result":
                    body = part.get("content")
                    replies[part.get("tool_use_id")] = body if isinstance(body, str) else "".join(
                        x.get("text", "") for x in body or [] if isinstance(x, dict))
        for call in calls:
            seen = re.match(r"result=(\w+)(?: exit_code=(-?\d+))?", replies.get(call, ""))
            out["commands"].append(dict(command=run_tests.TOOL, status=seen[1] if seen else "no_result",
                                        exit_code=int(seen[2]) if seen and seen[2] else None))
        return out

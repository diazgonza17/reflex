"""Fictional client for offline tests. The prompt is a JSON script of what to do and report."""
import json
from pathlib import Path
import sys
import time

args = sys.argv[1:]
script = json.loads(args[-1])
claude = "-p" in args
out = lambda **event: print(json.dumps(event), flush=True)
use = script.get("tokens", 100)

if claude:
    given = lambda flag: args[args.index(flag)+1]
    out(type="system", subtype="init", tools=script.get("tools", given("--tools").split(",")),
        mcp_servers=script.get("mcp", []), model=script.get("model", given("--model")), apiKeySource="none")
else:
    out(type="thread.started", thread_id="fixture")
    out(type="turn.started")
denials = []
for i, (action, name, *text) in enumerate(script.get("do", [])):
    path = Path(name)
    if action == "swap":  # Atomic edit through a temporary file, as Claude Code does.
        temporary = path.with_name(path.name+".tmp.123.0a1b2c")
        temporary.write_bytes(b"changed\n")
        temporary.replace(path.with_name(text[0]) if text else path)
    elif action in ("edit", "revert"):
        old = path.read_bytes() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text[0].encode() if text else b"changed\n")
        if action == "revert":
            path.write_bytes(old)
    elif action == "delete":
        path.unlink()
    elif action == "sleep":
        time.sleep(float(name))
    elif action == "flood":
        print("x"*int(name))
    if action in ("edit", "revert", "denied", "swap"):
        target = str(path.absolute())
        if claude:
            out(type="assistant", message=dict(content=[dict(type="tool_use", id=f"t{i}", name="Edit",
                                                             input=dict(file_path=target))]))
            if action == "denied":
                out(type="system", subtype="permission_denied", tool_name="Edit", tool_use_id=f"t{i}")
                denials.append(dict(tool_name="Edit", tool_use_id=f"t{i}", tool_input=dict(file_path=target)))
        else:
            out(type="item.completed", item=dict(id=f"i{i}", type="file_change", changes=[
                dict(path=target, kind="update")], status="failed" if action == "denied" else "completed"))
if claude and script.get("used", 10) is not None:
    window = lambda used, hours: dict(utilization=used/100, resetsAt=time.time()+3600*hours)
    out(type="rate_limit_event", rate_limit_info=dict(isUsingOverage=False, unifiedWindows=dict(
        five_hour=window(script.get("used", 10), 2), seven_day=window(script.get("weekly", 10), 48))))
for event in script.get("events", []):
    out(**event)
if claude:
    out(type="result", subtype="success", is_error=script.get("error", False), result=script.get("reply", "fixture reply"),
        usage=dict(input_tokens=use, cache_read_input_tokens=30, cache_creation_input_tokens=10, output_tokens=5),
        permission_denials=denials)
else:
    out(type="item.completed", item=dict(id="last", type="agent_message", text="fixture reply"))
    out(type="turn.completed", usage=dict(input_tokens=use+40, cached_input_tokens=30, output_tokens=5))
raise SystemExit(script.get("exit", 0))

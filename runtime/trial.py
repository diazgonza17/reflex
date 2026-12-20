"""Single-use Windows Codex trials. Call from a reviewed project adapter."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tempfile
import time

import capture
import client
import probe
import quota

HERE = Path(__file__).resolve().parent
LIMITS = dict(seconds=240, output_bytes=16777216, max_runs=2, retries=0,
              observed_input_stop=300000, observed_output_stop=12000, min_remaining_pct=20)
RUNTIME = ("trial.py", "capture.py", "probe.py", "quota.py", "client.py")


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
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, sort_keys=True)


def inventory(folder):
    require(not folder.is_symlink() and not folder.is_junction(), "linked_folder")
    return {k:v["sha256"] for k,v in capture.snapshot(folder).items()}


def plan(name, files, tasks, model, effort, contract, exe):
    require(re.fullmatch("[a-z][a-z0-9-]{1,48}", name), "invalid_name")
    require(re.fullmatch("[a-z0-9.-]{1,48}", model) and effort in ("low","medium","high"), "model")
    require(0 < len(tasks) <= LIMITS["max_runs"], "invalid_count")
    for case, t in tasks.items():
        require(re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,30}", case), "invalid_case")
        require(t["allowed_edits"] in ([], ["README.md"]) and t["prompt"].strip(), "task_scope")
    require(files and len(files)==len(set(k.lower() for k in files)), "case_collision")
    for path in files:
        win = PureWindowsPath(path)
        require(not win.anchor and win.as_posix()==path and ".." not in win.parts
                and not win.is_reserved() and re.fullmatch("[a-zA-Z0-9_./-]+",path)
                and all(not p.endswith(".") and p.lower() not in (".git",".codex",".agents","evals")
                        for p in win.parts), "unsafe_path")
    return dict(name=name, order=list(tasks), files={k:sha(v) for k,v in files.items()}, tasks=tasks,
                provider="codex", model=model, effort=effort, tier="default",
                contract=contract, limits=dict(LIMITS), executable=sha(Path(exe).read_bytes()),
                runtime={n:sha((HERE/n).read_bytes().replace(b"\r\n",b"\n")) for n in RUNTIME})


def sufficient(report):
    windows = report.get("windows", {})
    bucket = windows.get("codex") or windows.get("default") or {}
    return report.get("status") == "observed" and all(
        w.get("windowDurationMins")==minutes and w.get("resetsAt",0)>time.time()
        and 0 <= w.get("usedPercent",101) <= 100-LIMITS["min_remaining_pct"]
        for w,minutes in ((bucket.get("primary",{}),300),(bucket.get("secondary",{}),10080)))


def prepare(folder, spec, files, case):
    worker, temp = folder/"work", folder/"tmp"
    worker.mkdir()
    temp.mkdir()
    for path, data in files.items():
        target = worker/path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    require(inventory(worker)==spec["files"], "snapshot_changed")
    config = probe.config_text(worker,temp,set(),"trial",spec["tasks"][case]["allowed_edits"])
    config = ('model='+json.dumps(spec["model"])+'\nmodel_reasoning_effort='+
              json.dumps(spec["effort"])+'\nservice_tier="default"\n'+config)
    return worker, temp, config


def check_native(exe, home, env, folder, spec, files, case):
    worker, temp, config = prepare(folder,spec,files,case)
    mode = "edit" if spec["tasks"][case]["allowed_edits"] else "read"
    checks = probe.probe(exe, folder/"canary", mode)
    sandbox_home = folder/"metadata"
    sandbox_home.mkdir()
    (sandbox_home/"config.toml").write_text(config, encoding="utf8")
    env = dict(env, TEMP=str(temp), TMP=str(temp))
    prompt = spec["tasks"][case]["prompt"]
    probe.verify_context(exe, sandbox_home, worker, dict(env,CODEX_HOME=str(sandbox_home)),prompt)
    profile = "reflex-"+os.urandom(10).hex()
    profile_file = home/(profile+".config.toml")
    with profile_file.open("x",encoding="utf8",newline="\n") as stream:
        stream.write(config)
    try:
        rendered = subprocess.run([exe,"--profile",profile,"debug","prompt-input",prompt],
                                   cwd=worker,env=env,capture_output=True,timeout=35)
        require(rendered.returncode==0,"profile_render_failed")
        probe.validate_context(json.loads(rendered.stdout),profile_file,home)
        require(inventory(worker)==spec["files"],"preflight_changed_source")
        return worker,env,profile,profile_file,config,checks
    except BaseException:
        profile_file.unlink()
        raise


def summary(folder,spec,case):
    data = folder/"capture"
    before = read(data/"workspace-before.json")
    after = read(data/"workspace-after.json")
    require({k:v["sha256"] for k,v in before.items()}==spec["files"], "source_changed")
    changed = sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))
    result = read(data/"capture-result.json")
    usage = read(data/"usage.json")["reported"] or {}
    timing = read(data/"timing.json")
    events = capture.event_summary(data/"events.jsonl")
    # Missing, malformed or failed captures are retained but cannot pass the gate.
    if result["capture_status"] != "captured":
        return dict(case=case, changed=changed, usage=usage, seconds=timing["elapsed_seconds"],
                    quota_before=read(folder/"before.json"), quota_after=read(folder/"after.json"),
                    status="blocked", cause=result["capture_status"], automatic_adoption=False)
    task = spec["tasks"][case]
    ok = (timing["exit_code"]==0
          and timing["elapsed_seconds"]<=LIMITS["seconds"]
          and events==result["event_summary"] and events["usage"]==usage
          and not events["unknown_types"] and set(changed)<=set(task["allowed_edits"])
          and set(before)==set(after) and changed==result["changed_files"]
          and all(type(usage.get(k)) is int and usage[k]>0 for k in ("input_tokens","output_tokens")))
    return dict(case=case, changed=changed, usage=usage, seconds=timing["elapsed_seconds"],
                quota_before=read(folder/"before.json"), quota_after=read(folder/"after.json"),
                status="needs_review" if ok else "blocked", automatic_adoption=False)


def seal(folder,spec,case):
    result = summary(folder,spec,case)
    write(folder/"summary.json",result)
    index = dict(plan=identity(spec), case=case, capture=inventory(folder/"capture"),
                 files={n:sha((folder/n).read_bytes()) for n in
                        ("claim.json","before.json","after.json","summary.json","checks.json")})
    write(folder/"index.json",index)
    return dict(result,receipt=identity(index))


def verify(folder,spec,case,receipt):
    index = read(folder/"index.json")
    require(identity(index)==receipt and index["case"]==case and index["plan"]==identity(spec),
            "receipt_mismatch")
    require(index["capture"]==inventory(folder/"capture") and
            all(sha((folder/n).read_bytes())==v for n,v in index["files"].items()),"evidence_changed")
    result = summary(folder,spec,case)
    require(result==read(folder/"summary.json"),"summary_changed")
    return result


def gate(spec,case,approved,base,previous):
    require(approved==identity(spec), "exact_approval_required")
    order = spec["order"]
    require(case in order, "unknown_case")
    if order.index(case):
        first = order[0]
        prior = verify(base/first,spec,first,previous)
        require(prior["status"]=="needs_review" and sufficient(read(base/first/"after.json")),
                "prior_control_failed")
        require(prior["usage"]["input_tokens"] < LIMITS["observed_input_stop"] and
                prior["usage"]["output_tokens"] < LIMITS["observed_output_stop"],"usage_stop")
    require(not (base/case).exists(), "slot_used")


def dispatch(action,spec,files,case,exe,approval=None,receipt=None):
    root,home,env = client.context()
    base = root/"trials"/spec["name"]
    folder = base/case
    for parent in (base.parent,base,folder):
        require(not parent.is_symlink() and not parent.is_junction(),"linked_runtime")
    require(case in spec["tasks"],"unknown_case")
    require(spec["limits"]==LIMITS and spec["order"]==list(spec["tasks"]),"limits_changed")
    if action=="verify":
        return verify(folder,spec,case,receipt)
    require(action in ("check","run"),"unknown_action")
    live = action=="run"
    if live:
        gate(spec,case,approval,base,receipt)
    auth = client.status(exe,root,env)
    if live:
        require(auth=="chatgpt_cached","login_required")
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        worker,child_env,profile,path,config,checks = check_native(
            exe,home,env,Path(scratch),spec,files,case)
        try:
            before = quota.observe(exe,root,env) if auth=="chatgpt_cached" else {}
            if not live:
                return dict(agent_runs=0,authentication=auth,checks=checks,
                            quota=before,margin=sufficient(before),plan=identity(spec))
            require(sufficient(before),"quota_unverified_or_low")
            require(path.read_text(encoding="utf8")==config and sha(Path(exe).read_bytes())==spec["executable"]
                    and inventory(worker)==spec["files"],"launch_inputs_changed")
            folder.mkdir(parents=True,exist_ok=False)
            write(folder/"claim.json",dict(plan=identity(spec),case=case))
            write(folder/"checks.json",dict(native=checks,profile=sha(config.encode())))
            write(folder/"before.json",before)
            dest = folder/"capture"
            args = [exe,"--profile",profile,"exec","--strict-config","--model",spec["model"],
                    "--ephemeral","--ignore-rules","--skip-git-repo-check","--json","--color","never",
                    "-C",str(worker),"--output-last-message",str(dest/"final-message.txt"),
                    spec["tasks"][case]["prompt"]]
            try:
                capture.capture_process(args,dest,worker,timeout_seconds=LIMITS["seconds"],
                                        max_output_bytes=LIMITS["output_bytes"],env=child_env)
            finally:
                write(folder/"after.json",quota.observe(exe,root,env))
            return seal(folder,spec,case)
        finally:
            path.unlink()

"""One tool for an evaluated agent: run the project's tests. Local MCP server over stdio.

The command is fixed by the supervisor and the tool takes no arguments, so every provider gets
the same action and the same answer. Each call copies the workspace and runs there: caches and
other test output never appear as changes by the agent. This is not a sandbox. The tests run
code the agent may have edited, with the permissions of the current user.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capture
import sources

SERVER, TOOL = "checks", "run_tests"
MAX_TEXT = 20000
MAX_SECONDS = 100  # Claude Code moves calls longer than two minutes to the background.
SYSTEM = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT"}
PROFILE = ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")
DESCRIPTION = ("Run the project's test suite against the current files and return its output. "
               "Takes no arguments. It never changes your files.")


def load(path, project):
    """Read the project's setting. A relative program belongs to the project's own folder."""
    data = json.loads(Path(path).read_bytes())
    command, seconds = data.get("command"), data.get("seconds")
    if (set(data) != {"command", "seconds"} or not isinstance(command, list) or not command
            or not all(isinstance(x, str) and x for x in command)
            or type(seconds) is not int or not 0 < seconds <= MAX_SECONDS):
        raise ValueError("tests_setting")
    program = (Path(project)/command[0]).absolute()
    if not program.is_file():
        raise ValueError("test_program_missing")
    return dict(command=[str(program), *command[1:]], seconds=seconds)


def environment(folder):
    """No credentials, and an empty profile so tests do not find the user's own files."""
    env = {k: v for k, v in os.environ.items() if k.upper() in SYSTEM}
    return dict(env, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", **{k: str(folder) for k in PROFILE})


@contextmanager
def linked(parent=None, link=None, prefix="tests-"):
    """A disposable folder. Installed dependencies are linked in it, never copied."""
    if parent:
        Path(parent).mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=parent)).resolve()
    joint = folder/Path(link).name if link else None
    try:
        if link:
            if not Path(link).is_dir():
                raise ValueError("dependencies_missing")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(joint), str(link)], check=True, capture_output=True,
                           stdin=subprocess.DEVNULL)
        yield folder
    finally:
        if joint and joint.is_junction():
            os.rmdir(joint)  # Removes the link only, never the project's dependencies.
        if not (joint and joint.exists()):
            shutil.rmtree(folder, ignore_errors=True)


def sweep(parent, hours=1):
    """Folders left by a session that was cut. The link goes first: what it points to belongs to the project."""
    for folder in Path(parent).glob("tests-*"):
        if folder.is_dir() and time.time()-folder.stat().st_mtime > hours*3600:
            for path in folder.iterdir():
                if path.is_junction():
                    os.rmdir(path)
            shutil.rmtree(folder, ignore_errors=True)


def run(command, seconds, workspace, link=None, folder=None, files=None):
    """Run once on a disposable copy. Returns the cause of an early stop, exit code and output.

    link: dependencies the program looks for in a parent folder. folder: where to make the copy.
    files: fixed files only the tests need (repo, commit, patterns). They never replace the agent's.
    """
    with linked(folder, link) as temp:
        copy, profile = temp/"copy", temp/"profile"
        shutil.copytree(workspace, copy, symlinks=True)
        for name, data in (sources.files(files["repo"], files["commit"], files["patterns"]) if files else {}).items():
            if not (path := copy/name).exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        profile.mkdir()
        clock, chunks, guard = time.monotonic(), [b""], threading.Lock()
        process, job = capture.start_child(command, copy, environment(profile))

        def drain(stream):
            while chunk := stream.read1(65536):
                with guard:  # Only the end is kept: that is where test runners summarize.
                    chunks[0] = (chunks[0]+chunk)[-4*MAX_TEXT:]

        threads = [threading.Thread(target=drain, args=(s,), daemon=True)
                   for s in (process.stdout, process.stderr)]
        for thread in threads:
            thread.start()
        cause = None
        while process.poll() is None:
            if time.monotonic()-clock >= seconds:
                cause = "timeout"
                break
            time.sleep(0.02)
        job.close() if job is not None else capture.stop_tree(process)
        process.wait(timeout=10)
        for thread in threads:
            thread.join(3)
        text = chunks[0].decode("utf8", "replace").replace("\r\n", "\n").replace(str(copy), ".")
        return dict(cause=cause, exit_code=None if cause else process.returncode,
                    seconds=round(time.monotonic()-clock, 1), text=text[-MAX_TEXT:])


def report(result):
    state = result["cause"] or ("passed" if result["exit_code"] == 0 else "failed")
    return f"result={state} exit_code={result['exit_code']} seconds={result['seconds']}\n{result['text']}"


def answer(request, setting):
    """Reply to one JSON-RPC message, or None for a notification."""
    if "id" not in request:
        return None
    method, params = request.get("method"), request.get("params") or {}
    reply = lambda **body: dict(jsonrpc="2.0", id=request["id"], **body)
    if method == "initialize":
        return reply(result=dict(protocolVersion=params.get("protocolVersion", "2025-06-18"),
                                 capabilities=dict(tools={}), serverInfo=dict(name=SERVER, version="1")))
    if method == "ping":
        return reply(result={})
    if method == "tools/list":
        return reply(result=dict(tools=[dict(name=TOOL, description=DESCRIPTION, inputSchema=dict(
            type="object", properties={}, additionalProperties=False))]))
    if method == "tools/call":
        if params.get("name") != TOOL or params.get("arguments"):
            return reply(error=dict(code=-32602, message="run_tests takes no arguments"))
        try:
            text, wrong = report(run(**setting)), False
        except Exception as error:
            text, wrong = "result=unavailable "+type(error).__name__, True
        return reply(result=dict(content=[dict(type="text", text=text)], isError=wrong))
    return reply(error=dict(code=-32601, message="unknown method"))


def main(path):
    setting = json.loads(Path(path).read_bytes())
    for line in sys.stdin.buffer:
        if line.strip():
            response = answer(json.loads(line), setting)
            if response:
                sys.stdout.buffer.write(json.dumps(response).encode()+b"\n")
                sys.stdout.buffer.flush()


def server(setting, workspace, folder):
    """Write the setting outside the workspace and return the command that starts the server."""
    path = Path(folder)/"run-tests.json"
    path.write_text(json.dumps(dict(setting, workspace=str(workspace))), encoding="utf8")
    return [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), str(path)]


if __name__ == "__main__":
    main(sys.argv[1])

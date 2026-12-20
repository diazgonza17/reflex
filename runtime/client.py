"""Isolated Codex CLI account for Reflex on native Windows. Never reads auth files."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from probe import ENV_KEYS

BASE = 'cli_auth_credentials_store = "file"\n[analytics]\nenabled = false\n'


def context():
    if sys.platform != "win32":
        raise ValueError("native Windows required")
    root = Path(os.environ["LOCALAPPDATA"])/"Reflex"
    if "#!sandbox" in str(root) or not root.is_absolute():
        raise ValueError("run in the native account environment")
    home, temp = root/"codex", root/"tmp"
    for folder in (root, home, temp):
        if folder.is_symlink() or folder.is_junction():
            raise ValueError("linked runtime path")
        folder.mkdir(exist_ok=True)
    config = home/"config.toml"
    if not config.exists():
        with config.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(BASE)
    if config.is_symlink() or config.read_text(encoding="utf8") != BASE:
        raise ValueError("unexpected client configuration")
    for name in ("AGENTS.md", "AGENTS.override.md", "hooks.json"):
        if (home/name).exists():
            raise ValueError("unexpected client customization")
    env = {k:v for k,v in os.environ.items() if k.upper() in ENV_KEYS}
    env.update(CODEX_HOME=str(home), TEMP=str(temp), TMP=str(temp))
    return root, home, env


def executable(path=None):
    name = path or shutil.which("codex.exe")
    if not name or not Path(name).is_file() or Path(name).name.lower() != "codex.exe":
        raise ValueError("supply an installed --codex path")
    return str(Path(name).resolve())


def status(exe, root, env):
    p = subprocess.run([exe,"login","status"], cwd=root, env=env,
                       capture_output=True, timeout=20)
    output = (p.stdout + p.stderr).lower()
    if p.returncode == 0 and b"chatgpt" in output and b"api key" not in output:
        return "chatgpt_cached"
    return "login_required" if b"not logged in" in output else "unverified"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["login","status","quota"])
    parser.add_argument("--codex")
    args = parser.parse_args()
    root, home, env = context()
    exe = executable(args.codex)
    if args.action == "login" and status(exe, root, env) == "login_required":
        subprocess.run([exe, "login"], cwd=root, env=env, check=True)
    if args.action == "quota":
        from quota import observe
        if status(exe, root, env) != "chatgpt_cached":
            raise SystemExit("login_required")
        print(json.dumps(observe(exe, root, env)))
        raise SystemExit(0)
    print(json.dumps(dict(authentication=status(exe, root, env), agent_runs=0,
                          credentials_copied=False, remote_validity_checked=False)))

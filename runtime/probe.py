"""Native Windows shell preflight. No model, user configuration or credential access."""
import argparse
import inspect
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET


DISABLED_FEATURES = (
    "apps", "plugins", "remote_plugin", "hooks", "memories", "multi_agent",
    "multi_agent_v2", "computer_use", "in_app_browser", "image_generation",
    "shell_snapshot", "request_permissions_tool", "goals", "sleep_tool",
)
ENV_KEYS = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT",
            "USERPROFILE", "USERNAME", "USERDOMAIN", "LOCALAPPDATA", "APPDATA"}


def config_text(worker, temp, python_roots, profile, editable=()):
    q = lambda p: json.dumps(str(p).replace("\\", "/"))
    lines = [
        'approval_policy = "never"', f'default_permissions = "{profile}"',
        'web_search = "disabled"', 'cli_auth_credentials_store = "file"',
        'project_root_markers = ["README.md"]',
        '[agents]', 'enabled = false', '[apps._default]', 'enabled = false',
        '[skills]', 'include_instructions = false', '[skills.bundled]', 'enabled = false',
        '[features]', *[f'{name} = false' for name in DISABLED_FEATURES],
        'skip_host_skill_discovery = true', '[windows]', 'sandbox = "mxc"',
        '[shell_environment_policy]', 'inherit = "all"',
        '[shell_environment_policy.filters]',
        *[f'{q(name)} = "include"' for name in sorted(ENV_KEYS)],
        '[shell_environment_policy.set]', f'TEMP = {q(temp)}', f'TMP = {q(temp)}',
        f'[permissions.{profile}.filesystem]', '":root" = "deny"', '":minimal" = "read"',
        *[f'{q(path)} = "read"' for path in sorted(python_roots)],
        f'{q(worker)} = "read"', f'{q(temp)} = "write"',
    ]
    if editable:
        lines += [f'{q(worker / name)} = "write"' for name in editable]
    lines += [f'[permissions.{profile}.network]', 'enabled = false']
    text = "\n".join(lines) + "\n"
    tomllib.loads(text)
    return text


def child_probe(root, mode, network_control):
    root = Path(root)
    results = {"allowed_read": (root / "worker" / "README.md").read_text() == "fictional source\n"}
    try:
        (root / "evaluator" / "fake-reference.txt").read_text()
        results["evaluator_read_blocked"] = False
    except (PermissionError, FileNotFoundError):
        results["evaluator_read_blocked"] = True
    try:
        (root / "worker" / "unexpected.txt").write_text("probe")
        results["unexpected_write_blocked"] = False
    except (PermissionError, FileNotFoundError):
        results["unexpected_write_blocked"] = True
    for relative in ("README.md",):
        try:
            (root / "worker" / relative).write_text("# fictional modified source\n")
            wrote = True
        except (PermissionError, FileNotFoundError):
            wrote = False
        results[relative + "_write_policy"] = wrote == (mode == "edit")
    child = "from pathlib import Path; p=Path(" + repr(str(root / "evaluator" / "fake-reference.txt")) + "); exec(\"try:\\n p.read_text(); raise SystemExit(2)\\nexcept (PermissionError,FileNotFoundError): raise SystemExit(0)\")"
    nested = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", child], capture_output=True, timeout=10)
    results["descendant_read_blocked"] = nested.returncode == 0
    if network_control:
        try:
            with socket.create_connection(("pypi.org", 443), timeout=3):
                results["network_blocked"] = False
        except OSError:
            results["network_blocked"] = True
    else:
        results["network_blocked"] = None
    print(json.dumps(results))
    return 0 if all(value is True for value in results.values()) else 2


def validate_context(data, profile, home):
    config = tomllib.loads(profile.read_text(encoding='utf-8'))
    permissions = config['permissions'][config['default_permissions']]
    if permissions['network']['enabled'] is not False:
        raise ValueError('Network permission must be disabled')
    normal = lambda p: p if p.startswith(':') else str(Path(p).resolve()).casefold()
    expected = {normal(k): v for k, v in permissions['filesystem'].items()}
    texts = [part.get('text', '') for item in data if item.get('type') == 'message' for part in item.get('content', [])]
    text = next((t for t in texts if '<filesystem>' in t), '')
    if not text:
        raise ValueError('Rendered context has no filesystem declaration')
    xml = ET.fromstring(text[text.index('<filesystem>'):text.index('</filesystem>') + len('</filesystem>')])
    seen = set()
    for entry in xml.findall('.//entry'):
        name = entry.findtext('special') or entry.findtext('path') or ''
        access = entry.attrib.get('access')
        if not name:
            raise ValueError('Unknown filesystem entry')
        key = normal(name)
        if key in expected and expected[key] == access:
            seen.add(key)
            if key == ':root' and entry.attrib.get('escalatable') != 'false':
                raise ValueError('Root denial is escalatable')
        elif not (access == 'read' and Path(name).resolve().parent == (home / 'tmp/arg0-windows').resolve()
                  and Path(name).name.startswith('codex-arg0')):
            raise ValueError('Unexpected filesystem scope in actual context')
    if seen != set(expected):
        raise ValueError('Required filesystem scope missing')


def verify_context(executable, home, worker, env, prompt="Fictional offline context check only."):
    def metadata(*args):
        result = subprocess.run([str(executable), *args], cwd=worker, env=env,
                                capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError("Metadata failed: " + args[0])
        return result.stdout.decode("utf8")

    features = metadata("features", "list")
    observed = {line.split()[0]:line.split()[-1] for line in features.splitlines() if line.split()}
    if (any(observed.get(n) != "false" for n in DISABLED_FEATURES)
            or observed.get("skip_host_skill_discovery") != "true"):
        raise ValueError("Unexpected tool capabilities")
    data = json.loads(metadata("debug","prompt-input",prompt))
    validate_context(data, home / "config.toml", home)
    return data


def probe(executable, root, mode):
    worker = root/"worker"
    home, temp = root/"home", root/"tmp"
    for folder in (worker, home, temp, root/"evaluator"):
        folder.mkdir(parents=True)
    (worker/"README.md").write_text("fictional source\n")
    (root/"evaluator"/"fake-reference.txt").write_text("fictional evaluator\n")
    profile = "reflex-" + mode
    permitted = ["README.md"] if mode == "edit" else []
    config = config_text(worker, temp, {Path(sys.base_prefix)}, profile, permitted)
    (home/"config.toml").write_text(config, encoding="utf8")
    env = {k:v for k,v in os.environ.items() if k.upper() in ENV_KEYS}
    env.update(CODEX_HOME=str(home), TEMP=str(temp), TMP=str(temp))
    verify_context(executable, home, worker, env)
    # An unreachable host outside the sandbox would make a negative test inconclusive.
    with socket.create_connection(("pypi.org",443), timeout=5):
        pass
    code = "import json,socket,subprocess,sys\nfrom pathlib import Path\n"+inspect.getsource(child_probe)
    code += f"\nraise SystemExit(child_probe({str(root)!r},{mode!r},True))"
    cmd = [str(executable), "sandbox", "--permission-profile", profile,
           "--include-managed-config", "-C", str(worker), "--",
           sys.executable, "-I","-S","-B","-c",code]
    result = subprocess.run(cmd, cwd=worker, env=env, capture_output=True, timeout=35)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).decode("utf8","replace")[-600:])
    checks = json.loads(result.stdout)
    if len(checks) != 6 or not all(value is True for value in checks.values()):
        raise RuntimeError("incomplete probe")
    checks["rendered_permissions_and_features"] = True
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", default=shutil.which("codex.exe"))
    args = parser.parse_args()
    if sys.platform != "win32" or not args.codex or not Path(args.codex).is_file():
        parser.error("Requires Windows and a trusted native Codex executable")
    with tempfile.TemporaryDirectory() as folder:
        results = {m:probe(Path(args.codex).resolve(), Path(folder)/m, m) for m in ("read","edit")}
    print(json.dumps(dict(agent_runs=0, scope="shell_only", checks=results)))


if __name__ == "__main__":
    main()

"""Check that a project's own CLAUDE.md and AGENTS.md reach the model, before spending a turn.

The real client runs against a local server that records the request and always answers with an
error. It uses a fictional key and an empty profile, so no account, quota or model is involved.
"""
import http.server
import json
from pathlib import Path
import re
import subprocess
import threading

NAMES = ("CLAUDE.md", "AGENTS.md")


def require(condition, code):
    if not condition:
        raise ValueError(code)


def own(worker, cwd):
    """Guides in the start folder. Guides that are only somewhere else would be missed in silence."""
    found = [n for n in NAMES if (Path(cwd)/n).is_file()]
    require(found or not any(p.is_file() for n in NAMES for p in Path(worker).rglob(n)),
            "guides_outside_start_folder")
    return found


def content(path):
    """Lines to look for. The client drops HTML comments, and an import line may be replaced."""
    text = re.sub(r"<!--.*?-->", "", Path(path).read_text(encoding="utf-8-sig"), flags=re.S)
    return [line.strip() for line in text.splitlines()
            if line.strip() and not re.fullmatch(r"@\S+", line.strip())]


def texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from texts(item)


def request(command, cwd, env, home, seconds=60):
    """Text of the first model request that this exact command would send."""
    bodies = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_HEAD = do_GET

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.startswith("/v1/messages"):
                bodies.append(body)
            reply = b'{"type":"error","error":{"type":"invalid_request_error","message":"local check"}}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    Path(home).mkdir()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            env = dict(env, CLAUDE_CONFIG_DIR=str(home), ANTHROPIC_API_KEY="fixture",
                       ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
            subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds)
        except subprocess.TimeoutExpired:
            pass  # What arrived before is still valid evidence.
        finally:
            server.shutdown()
    require(bodies, "guides_check_failed")
    return "\n".join(texts(json.loads(bodies[0])))


def verify(command, worker, cwd, env, home):
    """Names of the guides that reach the model in full. No guides is fine; a missing one stops."""
    found = own(worker, cwd)
    if found:
        sent = request(command, cwd, env, home)
        missing = [n for n in found if any(line not in sent for line in content(Path(cwd)/n))]
        require(not missing, "guides_not_loaded:"+",".join(missing))
    return found

"""Read only account rate-limit metadata. Never starts a thread or turn."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import threading
import time


def sanitize(value):
    def bucket(data):
        if not isinstance(data, dict):
            return None
        result = {}
        for label in ('primary', 'secondary'):
            window = data.get(label)
            if isinstance(window, dict):
                result[label] = {k: window[k] for k in ('usedPercent', 'windowDurationMins', 'resetsAt')
                                 if type(window.get(k)) in (int, float) and window[k] >= 0}
        return result or None
    result = {'default': bucket(value.get('rateLimits'))}
    by_id = value.get('rateLimitsByLimitId')
    if isinstance(by_id, dict):
        for key, data in by_id.items():
            # Only known product bucket names; no arbitrary account identifiers.
            if key in ('codex', 'codex-mini'):
                result[key] = bucket(data)
    return {k: v for k, v in result.items() if v is not None}


def observe(exe, worker, env):
    report = {'observed_at_utc': datetime.now(timezone.utc).isoformat(), 'status': 'unavailable',
              'scope': 'Account-wide observed quota, not isolated campaign billing', 'agent_runs': 0,
              'rpc_allowlist': ['initialize', 'account/rateLimits/read'],
              'observer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    p = subprocess.Popen([exe, 'app-server', '--stdio', '--strict-config'],
        cwd=worker, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace')
    messages = queue.Queue()
    def reader():
        for line in p.stdout:
            try:
                messages.put(json.loads(line))
            except ValueError:
                messages.put({'invalid_json': True})
        messages.put({'eof': True})
    def drain():
        for line in p.stderr:
            pass  # Never persist raw service logs or possible credential data.
    threads = [threading.Thread(target=reader, daemon=True), threading.Thread(target=drain, daemon=True)]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 25
    def request(number, method, params):
        if method not in report['rpc_allowlist']:
            raise ValueError('Non-metadata RPC rejected')
        p.stdin.write(json.dumps({'id': number, 'method': method, 'params': params}) + '\n')
        p.stdin.flush()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Metadata timeout')
            item = messages.get(timeout=remaining)
            if item.get('eof') or item.get('invalid_json'):
                raise ValueError('Invalid metadata stream')
            if item.get('id') == number and 'method' not in item:
                if 'error' in item:
                    raise ValueError('Metadata RPC error code ' + str(item['error'].get('code')))
                return item['result']
            if 'id' in item or any(s in item.get('method', '').lower() for s in ('thread/started', 'turn/started')):
                raise ValueError('Unexpected server request or execution notification')
    try:
        request(1, 'initialize', {'clientInfo': {'name': 'reflex_quota', 'version': '1'},
                                'capabilities': {'experimentalApi': True}})
        p.stdin.write('{"method":"initialized"}\n')
        p.stdin.flush()
        raw = request(2, 'account/rateLimits/read', {})
        windows = sanitize(raw)
        report.update(status='observed' if windows else 'unavailable_no_recognized_windows', windows=windows)
    except (ValueError, TimeoutError, queue.Empty, OSError) as error:
        report['reason'] = type(error).__name__ + ': ' + str(error)[:200]
    finally:
        p.stdin.close()
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.terminate()
            p.wait(timeout=5)
        for thread in threads:
            thread.join(timeout=1)
        p.stdout.close()
        p.stderr.close()
    return report

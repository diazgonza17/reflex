"""Offline checks of the run_tests tool and its Claude adapter. No account, model or network."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import capture
import claude_tests as c
import providers
import run_tests as r


@unittest.skipUnless(sys.platform == "win32", "The launcher needs Windows")
class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        self.work = self.temp/"work"
        self.work.mkdir()

    def setting(self, code, seconds=20):
        (self.work/"check.py").write_text(code, encoding="utf8")
        return dict(command=[sys.executable, "-I", "-S", "check.py"], seconds=seconds)


class Tool(Base):
    def call(self, setting, *messages):
        text = "".join(json.dumps(dict(jsonrpc="2.0", **m))+"\n" for m in messages)
        done = subprocess.run(r.server(setting, self.work, self.temp), input=text.encode(),
                              capture_output=True, timeout=40, check=True)
        self.assertEqual(done.stderr, b"")
        return [json.loads(x) for x in done.stdout.splitlines()]

    def result(self, setting):
        [reply] = self.call(setting, dict(id=1, method="tools/call", params=dict(name=r.TOOL, arguments={})))
        return reply["result"]["content"][0]["text"]

    def test_protocol(self):
        replies = self.call(self.setting(""), dict(id=1, method="initialize", params=dict(protocolVersion="v")),
            dict(method="notifications/initialized"), dict(id=2, method="tools/list"),
            dict(id=3, method="tools/call", params=dict(name=r.TOOL, arguments=dict(command="dir"))),
            dict(id=4, method="other"))
        self.assertEqual([x["id"] for x in replies], [1, 2, 3, 4])
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], [r.TOOL])
        self.assertIn("error", replies[2])
        self.assertIn("error", replies[3])

    def test_pass_and_fail(self):
        self.assertRegex(self.result(self.setting("print('good')")), r"^result=passed exit_code=0 [^\n]*\ngood")
        self.assertRegex(self.result(self.setting("raise SystemExit('bad')")), r"^result=failed exit_code=1 [^\n]*\nbad")

    def test_workspace_is_untouched(self):
        setting = self.setting("import os; open('made.txt','w').close(); os.remove('check.py')")
        before = capture.snapshot(self.work)
        self.assertIn("passed", self.result(setting))
        self.assertEqual(capture.snapshot(self.work), before)

    def test_environment(self):
        code = "import os; print('SECRET' in os.environ, os.environ['USERPROFILE'] == os.environ['TEMP'])"
        with patch.dict(os.environ, {"DATABASE_URL": "x", "SECRET": "x"}):
            self.assertIn("False True", self.result(self.setting(code)))

    def test_timeout_and_long_output(self):
        text = self.result(self.setting("import time; print('begun', flush=True); time.sleep(60)", 2))
        self.assertRegex(text, r"^result=timeout exit_code=None")
        self.assertIn("begun", text)
        text = self.result(self.setting("print('x'*200000); print('the end')"))
        self.assertLess(len(text), r.MAX_TEXT+200)
        self.assertIn("the end", text)

    def test_dependencies_and_fixed_files(self):
        """Like a Node project: dependencies in a parent folder and files the agent does not have."""
        repo, state = self.temp/"repo", self.temp/"state"
        (repo/"modules").mkdir(parents=True)
        (repo/"modules/keep.txt").write_text("installed")
        for name, content in (("image.txt", "fixed"), ("check.py", "original")):
            (repo/name).write_text(content)
        git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C",
                                         str(repo), *a], check=True, capture_output=True).stdout.decode().strip()
        git("init", "-q")
        git("add", "image.txt", "check.py")
        git("commit", "-qm", "first")
        setting = self.setting("print(open('../modules/keep.txt').read(), open('image.txt').read())")
        setting.update(link=str(repo/"modules"), folder=str(state),
                       files=dict(repo=str(repo), commit=git("rev-parse", "HEAD"), patterns=["*.txt", "*.py"]))
        before = capture.snapshot(self.work)
        self.assertIn("installed fixed", self.result(setting))
        self.assertEqual(capture.snapshot(self.work), before)
        self.assertEqual(list(state.iterdir()), [])
        self.assertTrue((repo/"modules/keep.txt").exists())
        setting["link"] = str(repo/"missing")
        self.assertIn("result=unavailable", self.result(setting))

    def test_sweep_keeps_linked_dependencies(self):
        modules, left = self.temp/"modules", self.temp/"state/tests-x"
        modules.mkdir()
        (modules/"keep.txt").write_text("x")
        left.mkdir(parents=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(left/"modules"), str(modules)], check=True, capture_output=True)
        r.sweep(left.parent)
        self.assertTrue(left.exists())
        r.sweep(left.parent, hours=-1)
        self.assertFalse(left.exists())
        self.assertTrue((modules/"keep.txt").exists())

    def test_project_setting(self):
        path = self.temp/"tests.json"
        for data in (dict(command=["check.py"], seconds=101), dict(command=[], seconds=5),
                     dict(command=["missing"], seconds=5), dict(command=["check.py"], seconds=5, extra=1)):
            path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                r.load(path, self.work)


class Adapter(Base):
    def adapter(self):
        (self.temp/"home").mkdir(exist_ok=True)
        return c.ClaudeWithTests(self.temp/"client", self.temp/"home", self.setting(""))

    def test_command(self):
        with patch.object(providers, "inherited_guides", return_value=[]), self.adapter().session(
                self.temp, self.work, self.work, dict(writable=["check.py"], prompt="p"),
                dict(model="m", effort="low")) as made:
            command = made["command"]
        given = lambda flag: command[command.index(flag)+1]
        self.assertEqual(given("--tools"), ",".join(providers.Claude.tools))
        self.assertIn("--restricted", command)
        self.assertIn("--strict-mcp-config", command)
        self.assertEqual(json.loads(given("--settings"))["permissions"]["allow"], ["Edit(./check.py)", c.NAME])
        self.assertEqual(list(json.loads(given("--mcp-config"))["mcpServers"]), [r.SERVER])

    def interpret(self, status="connected", extra=()):
        events = [dict(type="system", subtype="init", tools=[*providers.Claude.tools, c.NAME, *extra], model="m",
                       mcp_servers=[dict(name=r.SERVER, status=status)]),
                  dict(type="assistant", message=dict(content=[dict(type="tool_use", id="1", name=c.NAME, input={})])),
                  dict(type="user", message=dict(content=[dict(type="tool_result", tool_use_id="1", content=[
                      dict(type="text", text="result=failed exit_code=1 seconds=2.0\nx")])])),
                  dict(type="result", subtype="success", result="ok")]
        path = self.temp/"events.jsonl"
        path.write_text("\n".join(map(json.dumps, events)))
        return self.adapter().interpret(path, self.work, self.work, dict(model="m"))

    def test_interpret(self):
        seen = self.interpret()
        self.assertEqual(seen["unexpected"], [])
        self.assertEqual(seen["commands"], [dict(command=r.TOOL, status="failed", exit_code=1)])
        self.assertEqual(self.interpret(status="failed")["unexpected"], ["tests_tool_unavailable"])
        self.assertEqual(self.interpret(extra=["Bash"])["unexpected"], ["tool_set"])

    def test_fingerprint_covers_setting(self):
        self.assertNotEqual(c.fingerprint(dict(seconds=1)), c.fingerprint(dict(seconds=2)))


if __name__ == "__main__":
    unittest.main()

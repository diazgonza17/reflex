"""Offline launcher tests with a fictional client. No account, model or network."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guides
import launch as l
import providers as p
import record

FILES = {"app/README.md": b"app\n", "app/src/a.ts": b"one\n", "app/src/[id]/b.ts": b"two\n",
         "docs/README.md": b"docs\n"}
LAUNCHER = [sys.executable, "-I", "-S", "-B", str(HERE/"fake_client.py")]


def reading(used=5, seen=None):
    now = time.time()
    return p.manual_quota(used, now+900, used, now+9000, "tester", seen)


def png(width, height, extra=b""):
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"+struct.pack(">I", 13)+b"IHDR"+head+struct.pack(">I", zlib.crc32(b"IHDR"+head))+extra)


class FakeCodex(p.Codex):
    state, report = "subscription", None

    def authentication(self):
        return self.state

    def quota(self):
        return self.report or reading()

    @contextmanager
    def session(self, scratch, worker, cwd, task, setup):
        env = {k: v for k, v in os.environ.items() if k.upper() in p.probe.ENV_KEYS}
        yield dict(command=[*LAUNCHER, "exec", "-C", str(cwd), "--", task["prompt"]],
                   env=dict(env, TEMP=str(scratch), TMP=str(scratch)), checks={"fixture": True}, settings="x")


class FakeClaude(p.Claude):
    state = "subscription"

    def authentication(self):
        return self.state

    @contextmanager
    def session(self, *args):
        with patch.object(p, "inherited_guides", return_value=[]), super().session(*args) as made:
            yield dict(made, command=[*LAUNCHER, *made["command"][1:]])


@unittest.skipUnless(sys.platform == "win32", "The observer needs Windows")
class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        self.root = self.temp/"root"
        self.exe = self.temp/"client"
        self.exe.write_bytes(b"fixture")
        (self.temp/"home").mkdir()
        self.clients = {"X": FakeCodex(self.exe), "Y": FakeClaude(self.exe, self.temp/"home", reading())}
        self.build()

    def build(self, script=None, order="XYYX", seconds=20, floor=10, model="fixture-1", **limits):
        setup = lambda kind: dict(kind=kind, model=model, effort="medium", min_remaining_pct=floor,
                                  client_sha256=l.file_sha(self.exe))
        self.spec = l.plan("demo", {"E": dict(files=FILES, prompt=json.dumps(script or {"do": [["edit", "src/a.ts"]]}),
                           writable=["app/src/a.ts", "app/src/new.ts"], cwd="app")},
                           [dict(id=f"s{i}", case="E", provider=n, seconds=seconds, budget_seconds=30)
                            for i, n in enumerate(order)],
                           {"X": setup("codex"), "Y": setup("claude")}, {"fixture": True},
                           {"max_slots": 4, "provider_seconds": 60, "output_bytes": 65536, **limits})

    def go(self, slot, previous=None, action="run", approved=None, provider=None, files=FILES):
        name = next(s["provider"] for s in self.spec["slots"] if s["id"] == slot)
        return l.dispatch(action, self.spec, slot, files, provider or self.clients[name], self.root,
                          approved or l.identity(self.spec), previous)

    def free(self, slot, done, decision="continue", **extra):
        return l.release(self.spec, slot, done["receipt"], decision, "reviewer", "checked", self.root, **extra)

    def refuses(self, code, call, *args, **extra):
        with self.assertRaisesRegex(ValueError, code):
            call(*args, **extra)

    def spent(self):
        return l.status(self.spec, self.root)["spent"]


class Sequence(Base):
    def test_full_sequence_both_providers(self):
        previous = None
        for i in range(4):
            done = self.go(f"s{i}", previous)
            self.assertEqual((done["status"], done["causes"]), ("needs_review", []))
            self.assertEqual(done["changed"], ["app/src/a.ts"])
            self.assertEqual(done["usage"], dict(input_tokens=140, cached_input_tokens=30, output_tokens=5))
            self.assertIsNone(done["trace_complete"])
            self.assertEqual(l.outbox(self.spec, f"s{i}", done["receipt"], self.root), {"app/src/a.ts": b"changed\n"})
            previous = self.free(f"s{i}", done)
        self.assertEqual(self.spent(), 4)
        l.verify_release(self.spec, "s3", previous, self.root)

    def test_order_replay_and_release(self):
        self.refuses("not_released", self.go, "s1", "0"*64)
        done = self.go("s0")
        self.refuses("slot_used", self.go, "s0")
        self.refuses("not_released", self.go, "s1", done["receipt"])
        freed = self.free("s0", done)
        self.refuses("release_mismatch", self.go, "s1", "0"*64)
        self.assertEqual(self.spent(), 1)
        self.assertEqual(self.go("s1", freed)["status"], "needs_review")

    def test_stop_decision(self):
        freed = self.free("s0", self.go("s0"), "stop")
        self.refuses("sequence_stopped", self.go, "s1", freed)

    def test_early_tamper_breaks_later_slots(self):
        first = self.free("s0", self.go("s0"))
        second = self.free("s1", self.go("s1", first))
        (self.root/"demo"/"s0"/"capture"/"stderr.txt").write_text("other")
        self.refuses("evidence_changed", self.go, "s2", second)

    def test_approval_plan_and_sources(self):
        self.refuses("exact_approval_required", self.go, "s0", approved="0"*64)
        self.refuses("source_changed", self.go, "s0", files={**FILES, "docs/README.md": b"x"})
        self.go("s0")
        self.build(seconds=21)
        self.refuses("plan_mismatch", self.go, "s1", "0"*64)

    def test_check_never_spends(self):
        self.assertEqual(self.go("s0", action="check")["agent_runs"], 0)
        self.assertEqual(self.spent(), 0)

    def test_lock(self):
        with l.lock(self.root):
            self.refuses("another_operation_active", self.go, "s0")
        self.assertEqual(self.go("s0")["status"], "needs_review")


class Preflight(Base):
    def test_quota_and_login(self):
        x = self.clients["X"]
        for report in (reading(95), reading(seen=time.time()-3600), dict(status="observed", windows={})):
            x.report = report
            self.refuses("quota_unverified_or_low", self.go, "s0")
        x.report, x.state = None, "login_required"
        self.refuses("login_required", self.go, "s0")
        self.assertEqual(self.spent(), 0)

    def test_claude_needs_manual_reading(self):
        self.build(order="Y")
        self.clients["Y"].reading = None
        self.refuses("quota_unverified_or_low", self.go, "s0")
        self.clients["Y"].reading = reading()
        self.go("s0")
        after = l.read(self.root/"demo"/"s0"/"quota-after.json")
        self.assertEqual(after["status"], "manual_reading_required")

    def test_undecided_policy(self):
        self.build(floor=None)
        self.refuses("quota_floor_undecided", self.go, "s0")
        self.build(model=None)
        self.assertEqual(self.go("s0", action="check")["agent_runs"], 0)
        self.refuses("model_or_effort_undecided", self.go, "s0")

    def test_client_changed(self):
        self.exe.write_bytes(b"update")
        self.refuses("client_changed", self.go, "s0")

    def test_runtime_changed(self):
        with patch.object(l, "runtime", return_value={}):
            self.refuses("runtime_changed", self.go, "s0")

    def test_provider_mismatch(self):
        self.refuses("provider_mismatch", self.go, "s0", provider=self.clients["Y"])

    def test_plan_limits_and_paths(self):
        self.refuses("slot_count", self.build, order="XYXYX")
        self.refuses("provider_time", self.build, order="XXX")
        for path in ("../x", "C:/x", "a/.git/x", "nul", "a:b"):
            self.assertFalse(l.safe(path), path)


class Cuts(Base):
    def blocked(self, script, cause, slot="s0", order="XY", **extra):
        self.build(script, order=order, **extra)
        done = self.go(slot)
        self.assertEqual(done["status"], "blocked")
        self.assertIn(cause, done["causes"])
        self.refuses("attempt_blocked", l.outbox, self.spec, slot, done["receipt"], self.root)
        return done

    def test_timeout_keeps_partial_and_needs_authorization(self):
        done = self.blocked({"do": [["edit", "src/a.ts"], ["sleep", "30"]]}, "timeout", seconds=2)
        self.assertEqual(done["changed"], ["app/src/a.ts"])
        self.assertLess(done["seconds"], 8)
        self.refuses("new_authorization_required", self.free, "s0", done)
        self.build({"do": [["edit", "src/a.ts"], ["sleep", "30"]]}, order="XY", seconds=2)
        self.refuses("slot_used", self.go, "s0")
        self.free("s0", done, authorization="written by a person")

    def test_denied_write(self):
        for order in ("X", "Y"):
            with self.subTest(order=order):
                self.root = self.temp/order
                done = self.blocked({"do": [["denied", "../docs/README.md"]]}, "scope", order=order)
                self.assertEqual(done["changed"], [])
                self.assertEqual(done["requested"], ["docs/README.md"])
                self.assertEqual(done["denials"][0]["target"], "docs/README.md")

    def test_reverted_edit_is_seen(self):
        self.build({"do": [["revert", "src/a.ts"]]})
        done = self.go("s0")
        self.assertEqual((done["changed"], done["observed"]), ([], ["app/src/a.ts"]))

    def test_atomic_edit_counts_for_its_target(self):
        self.build({"do": [["swap", "src/a.ts"]]}, order="Y")
        done = self.go("s0")
        self.assertEqual((done["causes"], done["changed"], done["observed"]), ([], ["app/src/a.ts"], ["app/src/a.ts"]))
        self.root = self.temp/"second"
        self.blocked({"do": [["swap", "../docs/README.md"]]}, "scope", order="Y")
        self.root = self.temp/"third"
        done = self.blocked({"do": [["swap", "src/a.ts", "new.ts"]]}, "scope", order="Y")
        self.assertIn("app/src/a.ts.tmp.123.0a1b2c", done["observed"])

    def test_temporary_file_must_be_new_and_renamed(self):
        name = "a.tmp.1.0a"
        self.assertEqual(record.replacements([[1, name], [4, name], [5, "a"]]), {name: "a"})
        for raw in ([[4, name], [5, "a"]], [[1, name], [2, name]], [[1, name], [4, name], [5, "b"]],
                    [[1, "a.tmp.x"], [4, "a.tmp.x"], [5, "a"]]):
            self.assertEqual(record.replacements(raw), {})

    def test_recorded_claude_notices(self):
        self.build({"events": [{"type": "system", "subtype": n} for n in ("ui_invalidate", "thinking_tokens")]}, order="Y")
        self.assertEqual(self.go("s0")["causes"], [])

    def test_reverted_edit_out_of_scope(self):
        self.blocked({"do": [["revert", "../docs/README.md"]]}, "scope")

    def test_outside_and_deletion(self):
        self.blocked({"do": [["denied", "../../../private"]]}, "scope")
        self.root = self.temp/"second"
        self.blocked({"do": [["delete", "src/a.ts"]]}, "deletion")

    def test_client_reports(self):
        cases = [("X", {"events": [{"type": "new.kind"}]}, "unknown_events"),
                 ("X", {"events": [{"type": "item.completed", "item": {"id": "m", "type": "mcp_tool_call"}}]},
                  "unexpected_tool_or_setup"),
                 ("X", {"do": [["flood", "200000"]]}, "output_limit"), ("X", {"exit": 3}, "exit_code"),
                 ("Y", {"error": True}, "client_failure"), ("Y", {"model": "other"}, "unexpected_tool_or_setup"),
                 ("Y", {"tools": ["Read", "Edit", "Write", "Bash"]}, "unexpected_tool_or_setup"),
                 ("Y", {"mcp": [{"name": "x"}]}, "unexpected_tool_or_setup"),
                 ("Y", {"events": [{"type": "rate_limit_event", "rate_limit_info": {"isUsingOverage": True}}]},
                  "paid_overage"),
                 ("Y", {"events": [{"type": "system", "subtype": "new"}]}, "unknown_events")]
        for i, (order, script, cause) in enumerate(cases):
            with self.subTest(cause=cause, order=order, i=i):
                self.root = self.temp/f"r{i}"
                self.blocked(script, cause, order=order)

    def test_supervisor_death_then_recover(self):
        self.build(order="XY")
        with patch.object(l, "seal", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.go("s0")
        self.assertEqual(l.status(self.spec, self.root)["slots"][0]["state"], "open")
        self.refuses("slot_used", self.go, "s0")
        done = l.recover(self.spec, "s0", self.root)
        self.assertEqual(done["causes"], ["interrupted"])
        self.refuses("already_sealed", l.recover, self.spec, "s0", self.root)
        self.refuses("new_authorization_required", self.free, "s0", done)

    def test_lost_observer(self):
        real = record.Observer.report
        with patch.object(record.Observer, "report", lambda s: dict(real(s), healthy=False)):
            self.blocked({}, "observer_lost")

    def test_unseen_change(self):
        real = record.Observer.report
        with patch.object(record.Observer, "report", lambda s: dict(real(s), raw=[])):
            self.blocked({"do": [["edit", "src/a.ts"]]}, "change_not_observed")

    def test_capture_error_spends_and_seals(self):
        with patch.object(record, "run", side_effect=ValueError("broken")):
            self.assertEqual(self.go("s0")["causes"], ["interrupted"])
        self.assertEqual(self.spent(), 1)


class Attachments(Base):
    def setUp(self):
        super().setUp()
        self.done = self.go("s0")
        self.image = self.temp/"a.png"
        self.image.write_bytes(png(390, 844))

    def put(self, kind="visual", **items):
        return l.attach(self.spec, "s0", self.done["receipt"], kind, items or {"a.png": self.image},
                        {"tool": "fixture"}, self.root)

    def test_originals(self):
        self.assertEqual(self.put()["items"]["a.png"]["pixels"], [390, 844])
        self.assertRaises(FileExistsError, self.put, **{"b.png": self.write("b.png", b"b")})
        self.refuses("attachment_repeated", self.put, "again")
        freed = self.free("s0", self.done)
        self.refuses("already_released", self.put, "late", **{"c.png": self.write("c.png", b"c")})
        (self.root/"demo"/"s0"/"attachments"/"visual"/"a.png").write_bytes(png(1, 1))
        self.refuses("attachment_changed", self.go, "s1", freed)

    def write(self, name, extra):
        path = self.temp/name
        path.write_bytes(png(10, 10, extra))
        return path

    def test_not_an_image(self):
        self.image.write_bytes(b"text")
        self.refuses("image_format", self.put)

    def test_jpeg_size(self):
        data = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x0b\x08"+struct.pack(">HH", 800, 1280)+b"\x01\x01\x11\x00\xff\xd9"
        self.assertEqual(l.image_size(data), [1280, 800])


class Adapters(Base):
    def test_claude_command_and_environment(self):
        worker = l.materialize(FILES, self.temp/"w")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fixture"}), \
             patch.object(p, "inherited_guides", return_value=[]):
            with p.Claude(self.exe, self.temp/"home").session(self.temp, worker, worker/"app",
                    self.spec["cases"]["E"], self.spec["setups"]["Y"]) as made:
                command = made["command"]
                self.assertNotIn("ANTHROPIC_API_KEY", made["env"])
        self.assertEqual(command[-2], "--")
        for flag in ("--restricted", "--strict-mcp-config", "--no-chrome", "--no-session-persistence"):
            self.assertIn(flag, command)
        self.assertEqual(command[command.index("--add-dir")+1], str(worker/"docs"))
        rules = json.loads(command[command.index("--settings")+1])["permissions"]
        self.assertEqual(rules["allow"], ["Edit(./src/a.ts)", "Edit(./src/new.ts)"])
        # The start folder is added too, which loads its own CLAUDE.md. The sibling's stays out.
        added = [command[i+1] for i, part in enumerate(command) if part == "--add-dir"]
        self.assertEqual(added, [str(worker/"docs"), str(worker/"app")])
        self.assertEqual(made["env"]["CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"], "1")
        self.assertEqual(json.loads(command[command.index("--settings")+1])["claudeMdExcludes"],
                         [(worker/"docs").as_posix()+"/**"])
        self.assertEqual(made["checks"]["guides"], [])

    def test_claude_subfolders_are_not_siblings(self):
        worker = l.materialize(FILES, self.temp/"w")
        with patch.object(p, "inherited_guides", return_value=[]):
            with p.Claude(self.exe, self.temp/"home").session(self.temp, worker, worker,
                    dict(self.spec["cases"]["E"], cwd="."), self.spec["setups"]["Y"]) as made:
                command = made["command"]
        self.assertEqual(command.count("--add-dir"), 1)
        self.assertEqual(json.loads(command[command.index("--settings")+1])["claudeMdExcludes"], [])

    def guided(self, files, sent):
        worker = l.materialize({k: v.encode() for k, v in files.items()}, self.temp/"g")
        with patch.object(guides, "request", return_value=sent) as asked:
            return guides.verify(["client"], worker, worker, {}, self.temp/"profile"), asked.call_count

    def test_guides_arrive_or_stop(self):
        both = {"CLAUDE.md": "@AGENTS.md\n<!-- note -->\nOne\n", "AGENTS.md": "# Rules\n\n- Two\n"}
        self.assertEqual(self.guided(both, "x One\n# Rules\n\n- Two"), (["CLAUDE.md", "AGENTS.md"], 1))

    def test_guide_missing_stops(self):
        self.refuses("guides_not_loaded:AGENTS.md", self.guided, {"CLAUDE.md": "One\n", "AGENTS.md": "Two\n"}, "One")

    def test_project_without_guides_starts_nothing(self):
        self.assertEqual(self.guided({"README.md": "x\n"}, ""), ([], 0))

    def test_guides_outside_start_folder_stop(self):
        self.refuses("guides_outside_start_folder", self.guided, {"sub/CLAUDE.md": "x\n"}, "x")

    def test_guides_request_reads_what_the_client_sends(self):
        program = ("import json,os,urllib.request as u\n"
                   "body=json.dumps({'messages':[{'content':[{'text':'Rule á'}]}]}).encode()\n"
                   "try: u.urlopen(u.Request(os.environ['ANTHROPIC_BASE_URL']+'/v1/messages?beta=true',data=body))\n"
                   "except Exception: pass\n")
        env = {k: v for k, v in os.environ.items() if k.upper() in p.probe.ENV_KEYS}
        call = lambda code, name: guides.request([sys.executable, "-I", "-c", code], self.temp, env, self.temp/name)
        self.assertEqual(call(program, "p1"), "Rule á")
        self.refuses("guides_check_failed", call, "pass", "p2")

    def test_claude_refuses_inherited_guide(self):
        worker = l.materialize(FILES, self.temp/"w")
        (self.temp/"CLAUDE.md").write_text("fixture")
        self.assertIn(str(self.temp/"CLAUDE.md"), p.inherited_guides(worker))
        with self.assertRaisesRegex(ValueError, "inherited_guides"):
            with p.Claude(self.exe, self.temp/"home").session(self.temp, worker, worker/"app",
                    self.spec["cases"]["E"], self.spec["setups"]["Y"]):
                pass

    def test_claude_own_store_is_not_a_customization(self):
        self.build(order="YY")
        store = self.temp/"home"/"plugins"/"store"
        store.mkdir(parents=True)
        (store/"cc-plugin-agents-md_builtin-b049b47b3618.json").write_text("{}")
        self.assertEqual(self.go("s0", action="check")["agent_runs"], 0)
        (store/"other.json").write_text("{}")
        self.refuses("unexpected_client_customization", self.go, "s0", action="check")

    def test_claude_authentication(self):
        states = [({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}, "subscription"),
                  ({"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"}, "unverified"),
                  ({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "bedrock"}, "unverified"),
                  ({"loggedIn": False}, "login_required")]
        for state, expected in states:
            shown = subprocess.CompletedProcess([], 0, json.dumps(state).encode(), b"")
            with patch.object(p, "metadata", return_value=shown):
                self.assertEqual(p.Claude(self.exe, self.temp/"home").authentication(), expected)

    def test_codex_command_and_profile_cleanup(self):
        worker = l.materialize(FILES, self.temp/"w")
        shown = subprocess.CompletedProcess([], 0, b"[]", b"")
        with patch.object(p.client, "context", return_value=(self.temp, self.temp/"home", {})), \
             patch.object(p.probe, "verify_context"), patch.object(p.probe, "validate_context"), \
             patch.object(p, "metadata", return_value=shown):
            with p.Codex(self.exe, canary=False).session(self.temp, worker, worker/"app",
                    self.spec["cases"]["E"], self.spec["setups"]["X"]) as made:
                self.assertEqual(len(list((self.temp/"home").iterdir())), 1)
                self.assertEqual(made["command"][-4:-1], ["-C", str(worker/"app"), "--"])
                self.assertIn("enabled = false", made["settings"])
        self.assertEqual(list((self.temp/"home").iterdir()), [])

    def test_diagnostic_retry_is_bounded(self):
        calls = []
        def hang(ready):
            calls.append(1)
            if len(calls) < ready:
                raise subprocess.TimeoutExpired("fixture", 1)
            return "ok"
        self.assertEqual(p.patiently(lambda: hang(3)), "ok")
        calls.clear()
        self.refuses("client_diagnostic_timeout", p.patiently, lambda: hang(9))
        self.assertEqual(len(calls), 4)

    def test_runtime_pins_unchanged(self):
        # Consumers pin these modules by content. New code must not alter them.
        pins = {"capture.py": "15bb3d3deab9b11e62901ab12d6c5abf164cd38bd16e5371354a656003fd6d6d",
                "trial.py": "a8eff4292d9b70111174b3ba9f10d3531adbb6ec29078dcd1e1d2f95d1d94c3f",
                "probe.py": "2dbc39b2bc7cb37ce733c9a32b58d037d45bb96877d73fe004db251e0eb484f7",
                "quota.py": "e86c2b5c2834def5be57fa6c802170d87d2ab9afc5dab54744554fe02b00acad",
                "client.py": "afc7ddae7a1335dd023c0eb5f4ba833c068edf78b030c94517f9d85eaa74218f"}
        for name, expected in pins.items():
            data = (HERE/name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected, name)


if __name__ == "__main__":
    unittest.main()

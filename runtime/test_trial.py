"""Simulate provider boundaries. No native client or account is used."""
from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import trial as t


def quota(used=5):
    return dict(status="observed", windows={"codex":{
        name: dict(windowDurationMins=n,usedPercent=used,resetsAt=time.time()+600)
        for name,n in (("primary",300),("secondary",10080))}})


class Trial(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.exe=self.root/"not-a-client"
        self.exe.write_bytes(b"not executable")
        self.files={"README.md":b"fixture"}
        self.tasks={"R":dict(prompt="read",allowed_edits=[]),
                    "E":dict(prompt="edit",allowed_edits=["README.md"])}
        self.spec=t.plan("demo",self.files,self.tasks,"demo","medium",{},self.exe)
        self.base=self.root/"trials"/"demo"
        self.approval=t.identity(self.spec)
        self.count=0
        self.tokens=5
        self.change=False
        self.quota=quota()
        self.auth="chatgpt_cached"
        for obj,name,fn in [(t.client,"context",lambda:(self.root,self.root,{})),
                            (t.client,"status",lambda *a:self.auth),
                            (t.quota,"observe",lambda *a:self.quota),
                            (t,"check_native",self.fake_check)]:
            mock=patch.object(obj,name,fn)
            mock.start()
            self.addCleanup(mock.stop)
        self.capture=t.capture.capture_process
        capture=patch.object(t.capture,"capture_process",self.fixture)
        capture.start()
        self.addCleanup(capture.stop)

    def fake_check(self,exe,home,env,folder,spec,files,case):
        worker,temp,config=t.prepare(folder,spec,files,case)
        path=self.root/"test.toml"
        path.write_text(config,encoding="utf8")
        return worker,env,"test",path,config,{"synthetic":True}

    def fixture(self,args,dest,worker,**params):
        self.assertEqual(args[0],str(self.exe))
        self.assertIn("--ephemeral",args)
        self.assertEqual(params["timeout_seconds"],240)
        self.count+=1
        final=args[args.index("--output-last-message")+1]
        source=("from pathlib import Path; import json;"
                f"Path({final!r}).write_text('simulated');"
                f"print(json.dumps(dict(type='turn.completed',usage=dict(input_tokens={self.tokens},output_tokens=2))))")
        if self.change:
            source+=";Path('README.md').write_text('edit')"
        return self.capture([sys.executable,"-I","-S","-B","-c",source],dest,worker,
                            timeout_seconds=10,max_output_bytes=8192)

    def dispatch(self,case="R",receipt=None,action="run"):
        return t.dispatch(action,self.spec,self.files,case,str(self.exe),self.approval,receipt)

    def test_two_and_replay(self):
        first=self.dispatch()
        self.assertEqual(first["status"],"needs_review")
        with self.assertRaisesRegex(ValueError,"slot_used"):
            self.dispatch()
        with self.assertRaisesRegex(ValueError,"receipt_mismatch"):
            self.dispatch("E","0"*64)
        self.change=True
        second=self.dispatch("E",first["receipt"])
        self.assertEqual(second["changed"],["README.md"])
        self.assertEqual(self.dispatch("E",second["receipt"],"verify")["status"],"needs_review")
        self.assertEqual(self.count,2)

    def test_tamper(self):
        receipt=self.dispatch()["receipt"]
        (self.base/"R"/"capture"/"final-message.txt").write_text("other")
        with self.assertRaisesRegex(ValueError,"evidence_changed"):
            self.dispatch("E",receipt)

    def test_scope(self):
        self.change=True
        first=self.dispatch()
        self.assertEqual(first["status"],"blocked")
        with self.assertRaisesRegex(ValueError,"prior_control_failed"):
            self.dispatch("E",first["receipt"])

    def test_token_stop(self):
        self.tokens=300000
        with self.assertRaisesRegex(ValueError,"usage_stop"):
            self.dispatch("E",self.dispatch()["receipt"])

    def test_auth_and_quota(self):
        self.auth="login_required"
        with self.assertRaisesRegex(ValueError,"login_required"):
            self.dispatch()
        self.auth="chatgpt_cached"
        for self.quota in ({},quota(81)):
            with self.assertRaisesRegex(ValueError,"quota_unverified_or_low"):
                self.dispatch()
        self.assertEqual(self.count,0)
        self.assertFalse(self.base.exists())

    def test_no_grant(self):
        self.assertEqual(self.dispatch(action="check")["agent_runs"],0)
        self.spec["model"]="changed"
        with self.assertRaisesRegex(ValueError,"exact_approval_required"):
            self.dispatch()
        self.assertEqual(self.count,0)

    def test_missing_or_stale_windows(self):
        for field in ("secondary","primary"):
            data=quota()
            data["windows"]["codex"][field]["resetsAt"]=0
            self.assertFalse(t.sufficient(data))
            del data["windows"]["codex"][field]
            self.assertFalse(t.sufficient(data))

    def test_scrubbed_metadata(self):
        window=dict(usedPercent=8, windowDurationMins=300, resetsAt=2000, account="private")
        raw=dict(rateLimits=dict(primary=window), rateLimitsByLimitId={"other":window})
        cleaned=t.quota.sanitize(raw)
        self.assertEqual(cleaned["default"]["primary"]["usedPercent"],8)
        self.assertNotIn("private",str(cleaned))
        self.assertNotIn("other",cleaned)

    def test_escape(self):
        with self.assertRaisesRegex(ValueError,"unsafe_path"):
            t.plan("demo",{"../x":b"x"},self.tasks,"demo","low",{},self.exe)


if __name__=="__main__":
    unittest.main()

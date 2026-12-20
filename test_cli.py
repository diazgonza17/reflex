"""Exercise only the two shipped modules, without Brain imports or any model."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


class Portable(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with zipfile.ZipFile(self.root/'core.pyz', 'w') as bundle:
            for name in ('__main__.py','comparison.py'):
                bundle.write(Path(__file__).with_name(name), name)
        self.spec = dict(version=1, sources={'app':'v1','docs':'v3'}, cases=['example'],
                         variants=[dict(id=v, sha256=v.lower()*64) for v in 'AB'],
                         repetitions=2, max_runs=4, threshold_pct=10,
                         controls={k:'fixture' for k in
                                   'provider model effort client tools limits rubric environment'.split()})
        self.rows = []

    def call(self, cmd, error=None):
        for name, data in [('spec', self.spec), ('rows', self.rows)]:
            (self.root/name).write_text(json.dumps(data), encoding='utf8')
        proc = subprocess.run([sys.executable,'-I','-S','-B','core.pyz', *cmd.split()],
                              cwd=self.root, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 2 if error else 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result.get('error'), error)
        self.assertEqual(result['agent_runs'], 0)
        return result

    def prepare(self):
        plan = self.call('plan spec')
        self.assertEqual([s['variant'] for s in plan['steps']],list('ABBA'))
        self.rows = [dict(id=s['id'], plan_sha256=plan['plan_sha256'],
                          evidence_sha256=str(i)*64, task_verdict='pass',
                          controls=copy.copy(self.spec['controls']),
                          input_tokens=100 if s['variant']=='A' else 80)
                     for i,s in enumerate(plan['steps'])]

    def test_clean_multi_repo(self):
        self.assertEqual(self.call('doctor')['scope'], 'offline')
        self.assertEqual(self.call('list spec')['cases'],['example'])
        self.prepare()
        self.rows.reverse()
        result = self.call('compare spec rows')
        self.assertEqual(result['saving_pct'],20)
        self.assertTrue(result['favorable_signal'])
        self.assertFalse(result['automatic_adoption'])
        self.assertNotIn('evidence_sha256',str(result))
        self.assertEqual(len(list(self.root.iterdir())),3)

    def test_one_source_and_budget(self):
        del self.spec['sources']['docs']
        self.prepare()
        self.spec['max_runs']=3
        self.call('plan spec','run_budget')

    def test_provenance(self):
        self.prepare()
        self.spec['sources']['app']='v2'
        self.call('compare spec rows','inconsistent_controls_or_plan')
        self.spec['sources']['app']='v1'
        self.rows[0]['controls']['provider']='other'
        self.call('compare spec rows','inconsistent_controls_or_plan')

    def test_duplicates(self):
        self.prepare()
        self.rows[1]['evidence_sha256']=self.rows[0]['evidence_sha256']
        self.call('compare spec rows','invalid_evidence')
        self.rows[1]=self.rows[0]
        self.call('compare spec rows','invalid_slot')
        self.rows.pop()
        self.call('compare spec rows','incomplete_matrix')

    def test_quality(self):
        self.prepare()
        self.rows[1]['task_verdict']='fail'
        result=self.call('compare spec rows')
        self.assertFalse(result['favorable_signal'])
        self.assertEqual(result['summary']['B']['consistency']['example'],
                         dict(pass_at_k=True,pass_all_k=False))
        self.rows[1]['task_verdict']=None
        self.assertFalse(self.call('compare spec rows')['favorable_signal'])
        self.rows[1].update(task_verdict='pass',input_tokens=None)
        self.assertIsNone(self.call('compare spec rows')['saving_pct'])

    def test_no_provider(self):
        self.call('run','usage')
        self.spec['credentials']='ignored'
        self.call('plan spec','invalid_fields')


if __name__ == '__main__':
    unittest.main()

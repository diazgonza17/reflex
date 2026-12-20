import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from comparison import compare_ab, group


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.groups = {('demo', variant): [
            dict(task_verdict='pass', controls={'provider':'fixture','source':'v1'},
                 metrics={'input_tokens': value}) for value in values]
            for variant, values in [('A',[90,110]), ('B',[80,90])]}

    def check(self):
        return compare_ab(self.groups, ['demo'], 2, 15)

    def test_arbitrary_case_and_k(self):
        result = self.check()
        self.assertTrue(result['favorable_signal'])
        self.assertEqual(result['saving_pct'], 15)
        self.assertEqual(result['cases']['demo']['B']['median'], 85)
        self.assertFalse(result['automatic_adoption'])

    def test_incomplete(self):
        self.groups.pop(('demo','B'))
        with self.assertRaises(ValueError):
            self.check()

    def test_mixed_controls(self):
        self.groups['demo','B'][0]['controls']['provider']='another'
        with self.assertRaises(ValueError):
            self.check()

    def test_review_pending(self):
        self.groups['demo','B'][1]['task_verdict']=None
        result = self.check()
        self.assertIsNone(result['cases']['demo']['B']['pass_all_k'])
        self.assertFalse(result['favorable_signal'])

    def test_partial_success(self):
        rows=self.groups['demo','A']
        rows[0]['task_verdict']='fail'
        self.assertTrue(group(rows,2)['pass_at_k'])
        self.assertFalse(group(rows,2)['pass_all_k'])
        self.assertFalse(self.check()['favorable_signal'])


if __name__=='__main__':
    unittest.main()

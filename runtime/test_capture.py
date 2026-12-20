import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import capture_process


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.artifacts = Path(temporary.name)/"capture"
        self.worker = Path(temporary.name)/"worker"
        self.worker.mkdir()

    def fixture(self, code, seconds=8):
        return capture_process([sys.executable, "-I","-S","-B","-c",code],
                               self.artifacts, self.worker,
                               timeout_seconds=seconds, max_output_bytes=8192)

    def test_timeout(self):
        result = self.fixture("import time;time.sleep(30)",1)
        self.assertEqual(result["capture_status"],"timeout")

    def test_output(self):
        result = self.fixture("print('x'*65536)")
        self.assertEqual(result["capture_status"],"output_limit_or_capture_error")
        self.assertLessEqual((self.artifacts/"events.jsonl").stat().st_size,8192)

    def test_invalid(self):
        self.assertEqual(self.fixture("print('garbage')")["capture_status"],
                         "invalid_or_incomplete_event_stream")

    def test_capture(self):
        final = str(self.artifacts/"final-message.txt")
        code = ("from pathlib import Path; import json; Path('README.md').write_text('synthetic');"
                f"Path({final!r}).write_text('reply');"
                "print(json.dumps(dict(type='turn.completed',usage=dict(input_tokens=5))))")
        result = self.fixture(code)
        self.assertEqual(result["capture_status"],"captured")
        self.assertEqual(result["changed_files"],["README.md"])
        self.assertEqual(result["event_summary"]["usage"],{"input_tokens":5})
        with self.assertRaises(FileExistsError):
            self.fixture(code)


if __name__ == "__main__":
    unittest.main()

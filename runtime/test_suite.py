"""suite.py, sources.py, reserved.py and review.py with a fictional project and client. No accounts, network or models."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases
import launch
import margin
import reserved
import review
import sources
import suite
from test_launch import FakeClaude, reading

GUIDE = "# Guide\n## Rules\n- Alpha: a\n  - inside\n- Beta: b\n### Deep\nx\n## End\n| 5 | five |\n| 52 | other |\n"
say = lambda *do: json.dumps(dict(do=do))


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                    "-C", str(folder), *args], check=True, capture_output=True)


class Extract(unittest.TestCase):
    def test_title_item_and_row(self):
        self.assertEqual(sources.extract(GUIDE, dict(title="Rules")),
                         "## Rules\n- Alpha: a\n  - inside\n- Beta: b\n### Deep\nx")
        self.assertEqual(sources.extract(GUIDE, dict(title="Rules", item="Alpha:")), "- Alpha: a\n  - inside")
        self.assertEqual(sources.extract(GUIDE, dict(row="5")), "| 5 | five |")

    def test_missing_or_repeated_stops(self):
        for content, pick in ((GUIDE, dict(title="None")), (GUIDE+"## Rules\n", dict(title="Rules")),
                              (GUIDE, dict(title="Rules", item="Gamma")), (GUIDE, dict(row="9"))):
            with self.assertRaises(sources.Missing):
                sources.extract(content, pick)

    def test_patterns(self):
        self.assertTrue(sources.chosen("src/a/b.ts", ["src/*", "!*.png"]))
        self.assertFalse(sources.chosen("src/a/b.png", ["src/*", "!*.png"]))


class Project(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo, self.state = self.root/"app", self.root/"state"
        (self.repo/"evals").mkdir(parents=True)
        for name, content in (("guide.md", GUIDE), ("code.py", "value = 1\n"), ("secret.txt", "no")):
            (self.repo/name).write_bytes(content.encode())
        git(self.root, "init", "-q", str(self.repo))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "first")
        self.commit = sources.git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        self.prompts = dict(Q1=say(), Q2=say(), E1=say(["edit", "code.py", "value = 2\n"]))

    def suite(self):
        questions = [dict(id=n, prompt=self.prompts[n], criteria="SECRET") for n in ("Q1", "Q2")]
        case = dict(id="E1", prompt=self.prompts["E1"], editable=["code.py"], criteria="SECRET",
                    sources={".": {"guide.md": [dict(title="Rules")]}}, code={".": ["code.py"]},
                    pending=[dict(repo=".", file="code.py", text="value = 1", why="Still one")],
                    checks=dict(command=[sys.executable, "-B", "check.py"], seconds=20, files=["secret.txt"], runs=[
                        dict(name="solution", changes=["code.py"], add={"check.py": "check.py"}, expect="pass"),
                        dict(name="original", changes=[], add={"check.py": "check.py"}, expect="fail")]))
        data = dict(name="demo", model="fixture-1", effort="low", min_remaining_pct=10, repos={".": self.commit},
                    sets=[dict(file="questions.json", seconds=20, files={".": ["*.md"]}),
                          dict(file="case.json", seconds=20, files={".": ["*.py"]})])
        (self.repo/"evals/check.py").write_text("import runpy\nassert runpy.run_path('code.py')['value'] == 2\nassert open('secret.txt').read() == 'no'\n")
        for name, value in (("questions.json", dict(cases=questions)), ("case.json", case), ("suite.json", data)):
            (self.repo/"evals"/name).write_text(json.dumps(value), encoding="utf8")
        return suite.Suite(self.repo/"evals/suite.json")

    def go(self, approved=None):
        made = self.suite()
        spec, tasks = made.plan(Path(sys.executable))
        client = lambda setting: FakeClaude(sys.executable, self.root/"profile", reading())
        lines = []
        ok = suite.run(made, spec, tasks, approved or launch.identity(spec), client, self.state, lines.append)
        return ok, made, spec, tasks, [json.loads(line) for line in lines]

    def test_agent_gets_fixed_files_without_criteria(self):
        (self.repo/"code.py").write_text("value = 9\n")
        made = self.suite()
        task = made.task(made.cases["E1"])
        self.assertEqual(task["files"]["code.py"], b"value = 1\n")
        self.assertEqual(sorted(task["files"]), ["code.py", "guide.md"])
        self.assertNotIn(b"End", task["files"]["guide.md"])
        self.assertNotIn("SECRET", json.dumps([task["prompt"], sorted(task["files"])]))

    def test_run_grade_and_never_repeat(self):
        ok, made, spec, tasks, lines = self.go()
        self.assertTrue(ok, lines)
        self.assertEqual([x["slot"] for x in lines], ["Q1", "Q2", "E1"])
        self.assertEqual(self.go()[4], [])
        root, ran, receipt = suite.stored(self.state, spec, "E1")
        changed = launch.outbox(ran, "E1", receipt, root)
        ground = made.ground(made.cases["E1"], tasks["E1"]["files"])
        result = suite.grade(made.cases["E1"], ground, changed, self.repo, self.repo/"evals", self.state)
        self.assertTrue(all(r["as_expected"] for r in result.values()), result)
        self.assertIn("+value = 2", suite.difference(tasks["E1"]["files"], changed))

    def test_block_stops_until_authorized(self):
        self.prompts["Q1"] = say(["edit", "guide.md"])
        ok, _, spec, _, lines = self.go()
        self.assertFalse(ok)
        self.assertEqual((len(lines), lines[0]["status"]), (1, "blocked"))
        with self.assertRaisesRegex(ValueError, "blocked_case_needs_authorization"):
            self.go()

    def test_approval_and_changed_inputs(self):
        with self.assertRaisesRegex(ValueError, "exact_approval_required"):
            self.go(approved="0"*64)
        before = launch.identity(self.suite().plan(Path(sys.executable))[0])
        self.prompts["Q2"] = say(["sleep", "0"])
        self.assertNotEqual(before, launch.identity(self.suite().plan(Path(sys.executable))[0]))

    def test_news(self):
        made = self.suite()
        look = lambda: "\n".join(sources.review(made.cases["E1"], made.repos, made.commits, "HEAD"))
        self.assertEqual(look(), "")
        (self.repo/"guide.md").write_bytes(b"new line\n"+GUIDE.encode())
        git(self.repo, "commit", "-qam", "moved")
        self.assertEqual(look(), "")
        (self.repo/"guide.md").write_bytes(GUIDE.replace("Beta: b", "Beta: c").encode())
        (self.repo/"code.py").write_bytes(b"value = 2\n")
        git(self.repo, "commit", "-qam", "changed")
        for text in ("Changed: guide.md", "Code changed: code.py", "MAY BE DONE"):
            self.assertIn(text, look())
        (self.repo/"guide.md").write_bytes(b"# Empty\n")
        git(self.repo, "commit", "-qam", "gone")
        self.assertIn("STOP", look())

    @unittest.skipUnless(sys.platform == "win32", "junctions")
    def test_linked_dependencies_survive(self):
        modules = self.repo/"node_modules"
        modules.mkdir()
        (modules/"keep.txt").write_text("x")
        with suite.workshop(self.state, modules) as folder:
            self.assertTrue((folder/"node_modules/keep.txt").exists())
        self.assertFalse(folder.exists())
        self.assertTrue((modules/"keep.txt").exists())


class Quota(unittest.TestCase):
    """The reading of each session decides whether the next one starts. The fixture floor is 10 % free."""
    setUp, suite = Project.setUp, Project.suite

    def go(self, used=5, seen=None):
        made, lines = self.suite(), []
        spec, tasks = made.plan(Path(sys.executable))
        client = lambda setting: FakeClaude(sys.executable, self.root/"profile", reading(used, seen))
        ok = suite.run(made, spec, tasks, launch.identity(spec), client, self.state, lines.append)
        spent = [s["slot"] for s in launch.status(spec, self.state/"launches")["slots"] if s["state"] != "unused"]
        return ok, [json.loads(line) for line in lines], spent

    def script(self, name, **more):
        self.prompts[name] = json.dumps(dict(json.loads(self.prompts[name]), **more))

    def test_stops_at_the_floor_and_resumes(self):
        self.script("Q1", used=60)
        self.script("Q2", used=91)
        old = time.time()-60
        ok, lines, spent = self.go(seen=old)
        self.assertFalse(ok)
        self.assertEqual(spent, ["Q1", "Q2"])
        self.assertEqual(lines[0]["quota"], dict(five_hour=60, five_hour_before=5, weekly=10))
        self.assertEqual(lines[1]["quota"]["five_hour_before"], 60)
        self.assertEqual((lines[2]["stopped"], lines[2]["next"]), ("quota_unverified_or_low", "E1"))
        # A manual reading older than the last session does not hide what that session reported.
        ok, lines, spent = self.go(seen=old)
        self.assertEqual((ok, len(lines), spent), (False, 1, ["Q1", "Q2"]))
        ok, lines, spent = self.go()
        self.assertEqual((ok, [x["slot"] for x in lines], spent), (True, ["E1"], ["Q1", "Q2", "E1"]))

    def test_exact_floor_passes_and_weekly_counts(self):
        self.script("Q1", used=90)
        self.script("Q2", weekly=91)
        ok, lines, spent = self.go(seen=time.time()-60)
        self.assertEqual((ok, spent), (False, ["Q1", "Q2"]))

    def test_unreported_quota_stops(self):
        self.script("Q1", used=None)
        ok, lines, spent = self.go(seen=time.time()-60)
        self.assertEqual((ok, spent, lines[-1]["next"]), (False, ["Q1"], "Q2"))

    def test_reserved_sessions_use_the_last_reading(self):
        made = object.__new__(reserved.Batch)
        quota = self.root/"quota.json"
        quota.write_text(json.dumps(reading(5, time.time()-60)))
        made.args = argparse.Namespace(batch="t", quota=quota, client=Path(sys.executable), profile=self.root/"profile")
        made.files, made.seconds = {"doc.md": b"x"}, dict(participante=20)
        made.setup = dict(kind="claude", model="fixture-1", effort="low", min_remaining_pct=10,
                          client_sha256=launch.file_sha(Path(sys.executable)))
        made.root, made.name, made.id, made.folder, made.seen = self.state/"launches", "demo", "id", self.root/"private", None
        with mock.patch.object(reserved.launch.providers, "Claude", FakeClaude), mock.patch("builtins.print"):
            made.session("p-r1", json.dumps(dict(used=91)))
            with self.assertRaisesRegex(ValueError, "quota_unverified_or_low"):
                made.session("p-r2", json.dumps(dict(used=91)))
        self.assertEqual(margin.shown(made.seen)["five_hour"], 91)
        self.assertIsNone(made.load("sesion-p-r2.json"))


class Folders(Project):
    """The format of README.md: one folder per case."""
    def setUp(self):
        super().setUp()
        (self.repo/"code.py").write_bytes(b"value = 3\n")
        git(self.repo, "commit", "-qam", "second")
        self.latest = sources.git(self.repo, "rev-parse", "HEAD").stdout.decode().strip()
        base = dict(version=1, estado="vigente", mide="x", cwd=".", files={".": ["*.py"]}, criterios=dict(a="SECRET"),
                    falla_si="SECRET", vigila=dict(fijo="old code"))
        hidden = {"check.py": "prueba-oculta.txt"}
        self.code = dict(base, id="fix-value", repos={".": self.commit}, editable=["code.py"], checks=dict(
            command=[sys.executable, "-B", "check.py"], seconds=20, runs=[
                dict(name="solution", changes=["code.py"], add=hidden, expect="pass"),
                dict(name="original", changes=[], add=hidden, expect="fail")]))
        self.question = dict(base, id="ask-value", respuesta="1", observar=dict(b="SECRET"),
                             vigila=dict(sources={".": {"guide.md": [dict(title="Rules")]}}))

    def write(self, case, **files):
        folder = self.repo/"evals/cases"/case["id"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder/"case.json").write_text(json.dumps(case), encoding="utf8")
        for name, content in dict({"task.md": say()}, **files).items():
            (folder/name).write_text(content, encoding="utf8")
        return folder

    def suite(self):
        self.write(self.code, **{"task.md": say(["edit", "code.py", "value = 2\n"]),
                                 "prueba-oculta.txt": "import runpy\nassert runpy.run_path('code.py')['value'] == 2\n"})
        self.write(self.question)
        self.write(dict(id="old", estado="archivado", anything=1))
        (self.repo/"evals/suite.json").write_text(json.dumps(dict(
            name="demo", model="fixture-1", effort="low", min_remaining_pct=10, repos={".": self.latest},
            sets=[dict(folders="cases/*", seconds=20)])), encoding="utf8")
        return suite.Suite(self.repo/"evals/suite.json")

    def test_agent_gets_fixed_files_without_criteria(self):
        made = self.suite()
        self.assertEqual(sorted(made.cases), ["ask-value", "fix-value"])
        given = {n: made.task(c) for n, c in made.cases.items()}
        self.assertEqual(given["fix-value"]["files"], {"code.py": b"value = 1\n"})
        self.assertEqual(given["ask-value"]["files"], {"code.py": b"value = 3\n"})
        self.assertNotIn("SECRET", repr(given))
        setting = made.tests(made.cases["fix-value"])
        self.assertNotIn("oculta", json.dumps(setting))
        self.assertIsNone(made.tests(made.cases["ask-value"]))

    def test_run_grade_and_never_repeat(self):
        ok, made, spec, tasks, lines = self.go()
        self.assertTrue(ok, lines)
        root, ran, receipt = suite.stored(self.state, spec, "fix-value")
        case, files = made.cases["fix-value"], tasks["fix-value"]["files"]
        result = suite.grade(case, made.ground(case, files), launch.outbox(ran, "fix-value", receipt, root), self.repo,
                             made.homes["fix-value"], self.state)
        self.assertTrue(all(r["as_expected"] for r in result.values()), result)

    test_block_stops_until_authorized = None  # Same engine as above.

    def test_approval_and_changed_inputs(self):
        sha = lambda: launch.identity(self.suite().plan(Path(sys.executable))[0])
        before = sha()
        self.question["criterios"] = dict(a="other")
        changed = sha()
        self.code["repos"] = {".": self.latest}
        self.assertEqual(len({before, changed, sha()}), 3)

    def test_news(self):
        made = self.suite()
        self.assertIsNone(cases.watched(made.cases["fix-value"]))
        look = lambda: sources.review(cases.watched(made.cases["ask-value"]), made.repos,
                                      made.at(made.cases["ask-value"]), "HEAD")
        self.assertEqual(look(), [])
        (self.repo/"guide.md").write_bytes(GUIDE.replace("Beta: b", "Beta: c").encode())
        git(self.repo, "commit", "-qam", "changed")
        self.assertIn("Changed: guide.md", "\n".join(look()))

    def test_ill_formed_stops(self):
        hidden = {"prueba-oculta.txt": "x"}
        runs = self.code["checks"]["runs"]
        simulated = dict(self.code, checks=dict(self.code["checks"], runs=[runs[0], dict(
            runs[1], add={**runs[1]["add"], "code.py": "error-simulado.txt"})]))
        for number, (case, files, problem) in enumerate((
                (dict(self.question, tipo="x"), {}, "unknown fields"),
                ({k: v for k, v in self.question.items() if k != "falla_si"}, {}, "missing fields"),
                (dict(self.question, criterios=["a"]), {}, "criterion"),
                (dict(self.question, estado="Passed 2 of 2"), {}, "estado"),
                (dict(self.question, vigila={}), {}, "vigila"),
                (self.question, {"notes.md": "x"}, "unexpected files"),
                (self.question, hidden, "must exist and be used"),
                (self.code, {}, "must exist and be used"),
                (dict(self.code, checks=dict(self.code["checks"], runs=runs[:1])), hidden, "must fail with the error"),
                (self.code, {**hidden, "error-simulado.txt": "x"}, "must exist and be used"),
                (simulated, {**hidden, "error-simulado.txt": "x"}, None))):
            with self.subTest(number):
                folder = self.write(dict(case, id=f"case-{number}"), **files)
                if problem:
                    with self.assertRaisesRegex(ValueError, problem):
                        cases.load(folder, {})
                else:
                    self.assertEqual(cases.load(folder, {})["id"], folder.name)


class Graded(Folders):
    """review.py over a finished round. The grader is scripted through the same fictional client."""
    def setUp(self):
        super().setUp()
        self.answer = "It is 1.\nNothing was edited."
        self.code["criterios"], self.code["editable"] = dict(value="SECRET", screen="see it"), ["code.py"]
        self.code["falla_si"] = "broken"

    def suite(self):
        made = super().suite()
        self.write(self.question, **{"task.md": json.dumps(dict(do=[], reply=self.answer))})
        return suite.Suite(made.path)

    def review(self, **marks):
        """Finished round, its checks and the grader's sessions, with the given replies."""
        ok, made, *_ = self.go()
        self.assertTrue(ok)
        found = review.Review(made.path, "1", state=self.state)
        with self.assertRaisesRegex(ValueError, "run checks first"):
            found.plan(Path(sys.executable))
        found.checks(lambda line: None)
        spec, tasks = found.plan(Path(sys.executable))
        self.sheets = {n: json.loads(t["files"]["material/casos.json"]) for n, t in tasks.items()}
        self.tasks = tasks
        for name, task in tasks.items():
            task["prompt"] = json.dumps(dict(do=[], reply=marks[name]))
            spec["cases"][name]["prompt"] = task["prompt"]
        client = lambda setting: FakeClaude(sys.executable, self.root/"profile", reading())
        with self.assertRaisesRegex(ValueError, "exact_approval_required"):
            found.run(spec, tasks, "0"*64, client, lambda line: None)
        self.assertTrue(found.run(spec, tasks, launch.identity(spec), client, lambda line: None))
        return found

    @staticmethod
    def reply(name, criteria, **more):
        return json.dumps(dict(casos=[dict(dict(id=name, criterios={k: dict(resultado=r, donde=w, frase=f, motivo=m)
            for k, (r, w, f, m) in criteria.items()}, cae_en_falla=False, dudoso=False, motivo="", errores_aparte=""), **more)]))

    def test_circuit(self):
        found = self.review(**{
            "questions": self.reply("ask-value", dict(a=("cumple", "respuesta", "It is 1", ""))),
            "fix-value": self.reply("fix-value", dict(value=("cumple", "pruebas", "solution", ""),
                                                      screen=("no comprobable", "", "", "MARK")))})
        self.assertEqual({n: m["resultado"] for n, m in found.marks().items()},
                         {"ask-value": "aprobado", "fix-value": "falta mirar"})
        sheet = self.sheets["fix-value"][0]
        self.assertIn("+value = 2", sheet["cambios"])
        self.assertTrue(sheet["pruebas"]["solution"]["salio_como_se_esperaba"])
        self.assertEqual(self.tasks["fix-value"]["files"]["code.py"], b"value = 2\n")
        self.assertEqual((self.tasks["fix-value"]["writable"], self.sheets["questions"][0]["respuesta_esperada"]), ([], "1"))
        shown = found.report()
        self.assertEqual((sorted(shown["sample"]), shown["results"]), (["ask-value", "fix-value"], {}))
        pages = "".join((found.folder/n).read_text("utf8") for n in ("sample.md", "review.md"))
        self.assertIn("It is 1.", pages)
        for hidden in ("MARK", "falta mirar", "No comprobable", "aprobado"):
            self.assertNotIn(hidden, pages)
        found.sample = lambda: ["ask-value"]
        self.assertEqual(found.report()["results"], {"fix-value": "falta mirar"})
        page = (found.folder/"review.md").read_text("utf8")
        for text in ("## fix-value: falta mirar", "**No comprobable.** MARK", "+value = 2", "Falta la muestra: ask-value"):
            self.assertIn(text, page)

    def test_unconfirmed_is_doubtful(self):
        found = self.review(questions="not json", **{"fix-value": self.reply("fix-value", {})})
        self.assertEqual({m["resultado"] for m in found.marks().values()}, {"dudoso"})
        good = ("cumple", "cambio", "value = 2", "")
        judge = lambda value, **more: found.judge("fix-value", json.loads(self.reply("fix-value", dict(
            value=value, screen=("cumple", "ausencia", "", "looked")), **more))["casos"][0])["resultado"]
        for value, more, expected in (
                (good, {}, "aprobado"), (("cumple", "cambio", "value = 7", ""), {}, "dudoso"),
                (("cumple", "cambio", "+value = 2", ""), {}, "aprobado"),
                (("cumple", "cambio", "-value = 2", ""), {}, "dudoso"),
                (("cumple", "respuesta", "", ""), {}, "dudoso"), (("cumple", "pruebas", "other", ""), {}, "dudoso"),
                (("cumple", "ausencia", "", ""), {}, "dudoso"), (("maybe", "cambio", "value = 2", ""), {}, "dudoso"),
                (("no cumple", "", "", "missing"), {}, "no aprobado"), (good, dict(cae_en_falla=True), "no aprobado"),
                (good, dict(dudoso=True), "dudoso")):
            with self.subTest(value=value, **more):
                self.assertEqual(judge(value, **more), expected)
        titled = ("cumple", "pruebas", "value is two", "")
        self.assertEqual(judge(titled), "dudoso")
        found.work["fix-value"]["changed"]["code.test.py"] = b"def test(): 'value is two'"
        self.assertEqual(judge(titled), "aprobado")
        path = found.folder/"checks/fix-value.json"
        kept = json.loads(path.read_text("utf8"))
        kept["result"]["solution"]["as_expected"] = False
        path.write_text(json.dumps(kept), encoding="utf8")
        self.assertEqual((judge(good), judge(titled)), ("dudoso", "dudoso"))

    def test_round_with_other_names(self):
        _, made, spec, *_ = self.go()
        moved = self.repo/"evals/cases"
        self.question["id"], self.code["id"] = "new-ask", "new-fix"
        import shutil
        shutil.rmtree(moved)
        self.suite()
        places = {"new-ask": [spec["name"], "ask-value"], "new-fix": [spec["name"], "fix-value"]}
        found = review.Review(made.path, "old-1", places, self.state)
        self.assertEqual(found.groups(), {"questions": ["new-ask"], "new-fix": ["new-fix"]})
        self.assertIn("+value = 2", found.work["new-fix"]["diff"])
        with self.assertRaisesRegex(ValueError, "no finished answer"):
            review.Review(made.path, "1", state=self.state)

    test_agent_gets_fixed_files_without_criteria = test_run_grade_and_never_repeat = None
    test_approval_and_changed_inputs = test_news = test_ill_formed_stops = None
    test_linked_dependencies_survive = None


class Reserved(unittest.TestCase):
    """The full circuit with scripted answers instead of sessions."""
    def batch(self, folder, answers):
        made = object.__new__(reserved.Batch)
        made.prompts = dict.fromkeys(reserved.ROLES, "<pregunta>")
        made.criteria, made.files = dict(R1="a", R2="b"), {"doc.md": b"The sky is blue today."}
        made.used, made.plan, made.id, made.minimum = [], dict(x=1), "id", 1
        made.folder, made.args = Path(folder), argparse.Namespace(approved="id", batch="t")
        made.session = lambda stage, prompt, material=None: answers[stage]
        return made

    def test_circuit(self):
        case = lambda key, quote: dict(criterio=key, pregunta="PRIVATE?", respuesta="blue", requisitos=["a", "b"],
                                       falla="red", fuentes=[dict(ruta="doc.md", frase=quote)])
        marks = [dict(cumple=True, frase="It is blue")]*2
        answers = {"autor": json.dumps(dict(casos=[case("R1", "sky is blue"), case("R2", "not there")])),
                   "revisor": json.dumps(dict(casos=[dict(criterio=k, decision="aprobado", motivo="") for k in ("R1", "R2")])),
                   "p-r1": "It is blue.",
                   "corrector": json.dumps(dict(casos=[dict(criterio="R1", requisitos=marks, cae_en_falla=False,
                                                            dudoso=False, motivo="", errores_aparte="")]))}
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as shown:
            self.batch(folder, answers).run()
            page = (Path(folder)/"revision.md").read_text("utf8")
        self.assertIn('"R1": "aprobado"', shown.getvalue())
        self.assertIn('"descartados": ["R2"]', shown.getvalue())
        self.assertNotIn("PRIVATE", shown.getvalue())
        self.assertIn("PRIVATE", page)


if __name__ == "__main__":
    unittest.main()

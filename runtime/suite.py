"""Run a project's evaluation suite once with Claude, from fixed commits. Windows, Python 3.12.

    python -I -S -B runtime/suite.py ACTION path/to/suite.json [options]

news    fetches and tells what changed since the fixed commits. Exit 1 if there is something to decide.
plan    prints the plan and its hash. Starts nothing.
check   prepares the first unused case and checks client, session and quota.
run     needs the approved hash. Runs the unused cases in order and stops at the first blocked one, or
        before the next one when the quota left is under the minimum. Run it again to go on.
status  shows the cases already spent.
show    prints an answer and its diff.
grade   runs the project's own checks on separate copies. Read the diff first: it runs the agent's code.
resume  after a blocked case, records a new authorization to go on with the next one.

The project owns cases, criteria and decisions. A finished case still needs a human verdict.
"""
import argparse
from contextlib import contextmanager
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases
import claude_tests
import launch
import margin
import providers
import run_tests
import sources

STATE = Path.home()/".reflex"  # Outside AppData, where packaged apps see a private copy.
OUTPUT = 33554432
require = launch.require


def normalized(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


class Suite:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.data = json.loads(normalized(self.path))
        own = Path(sources.must(sources.git(self.path.parent, "rev-parse", "--show-toplevel"),
                                "not_a_repository").decode().strip())
        self.own, self.commits = own, self.data["repos"]
        self.repos = {key: own if key == "." else own.parent/key for key in self.commits}
        self.used, self.cases, self.trees = {self.path.name: launch.sha(normalized(self.path))}, {}, {}
        self.homes = {}  # Where the extra files of each case's checks are.
        for group in self.data["sets"]:
            self.gather(group) if "folders" in group else self.load(group)

    def gather(self, group):
        """Cases in folders. A new folder enters without touching suite.json; an archived one stays out."""
        found = cases.folders(self.path.parent, group["folders"])
        require(found, f"no cases in {group['folders']}")
        for folder in found:
            if (case := cases.load(folder, {k: v for k, v in group.items() if k != "folders"})) is None:
                continue
            require(case["id"] not in self.cases, "case_repeated")
            require(set(case.get("repos", {})) <= set(self.commits), f"{folder.name}: repos not in the suite")
            for path in folder.iterdir():
                self.track(path)
            self.cases[case["id"]], self.homes[case["id"]] = case, folder

    def load(self, group):
        path = (self.path.parent/group["file"]).resolve()
        content = json.loads(self.track(path))
        listed = content.get("cases") or content.get("casos") or [content]
        for raw in listed:
            if raw["id"] not in group.get("ids", [raw["id"]]):
                continue
            case = {**group, **raw}
            require(case["id"] not in self.cases, "case_repeated")
            if "prompt" not in case:
                case["prompt"] = self.track(path.parent/case["prompt_file"]).decode("utf8")
            self.cases[case["id"]], self.homes[case["id"]] = case, self.path.parent

    def at(self, case):
        """Fixed commits of a case: those of the suite, unless it needs another one."""
        return {**self.commits, **case.get("repos", {})}

    def track(self, path):
        data = normalized(path)
        self.used[os.path.relpath(path, self.own.parent).replace("\\", "/")] = launch.sha(data)
        return data

    def tree(self, key, commit, patterns):
        at = (key, commit, tuple(patterns))
        if at not in self.trees:
            self.trees[at] = sources.files(self.repos[key], commit, patterns)
        return self.trees[at]

    def task(self, case):
        """Files, prompt and permissions the agent gets. Criteria never travel."""
        commits, prefix = self.at(case), lambda key: "" if list(self.commits) == ["."] else key+"/"
        files = {prefix(k)+n: d for k, patterns in case.get("files", {}).items()
                 for n, d in self.tree(k, commits[k], patterns).items()}
        for key, documents in case.get("sources", {}).items():
            for name, picks in documents.items():
                content = sources.text(self.repos[key], commits[key], name)
                files[prefix(key)+name] = ("\n\n".join(sources.extract(content, p) for p in picks)+"\n").encode()
        cwd = case.get("cwd", ".")
        writable = [n if cwd == "." else f"{cwd}/{n}" for n in case.get("editable", case.get("allowed_edits", []))]
        return dict(files=files, prompt=case["prompt"], writable=writable, cwd=cwd)

    def ground(self, case, files):
        """Fixed files for grading: what the agent got plus what only the checks need, such as images."""
        prefix = "" if case.get("cwd", ".") == "." else case["cwd"]+"/"
        key = prefix[:-1] or "."
        more = self.tree(key, self.at(case)[key], case["checks"]["files"]) if case["checks"].get("files") else {}
        return {**{prefix+n: d for n, d in more.items()}, **files}

    def tests(self, case):
        """Setting of the run_tests action, only for cases that may edit. A case in a folder uses the command
        of its checks, without the extra files: the agent never learns that a hidden test exists."""
        if not case.get("editable", case.get("allowed_edits")):
            return None
        if "vigila" in case:
            if not (checks := case.get("checks")):
                return None
            key = case["cwd"]
            setting = dict(command=command(checks, self.repos[key]), seconds=checks["seconds"])
            require(0 < setting["seconds"] <= run_tests.MAX_SECONDS, "tests_setting")
            if checks.get("files"):
                setting["files"] = dict(repo=str(self.repos[key]), commit=self.at(case)[key], patterns=checks["files"])
            if checks.get("link"):
                setting.update(link=str(self.repos[key]/checks["link"]), folder=str(STATE))
            return setting
        name = case.get("tests")
        if not name:
            return None
        path = self.path.parent/name
        self.track(path)
        return run_tests.load(path, self.own)

    def plan(self, client, turn=1):
        tasks = {name: self.task(case) for name, case in self.cases.items()}
        settings = {n: claude_tests.fingerprint(s) for n, c in self.cases.items() if (s := self.tests(c))}
        for name, case in self.cases.items():
            for step in (case.get("checks") or {}).get("runs", []):
                for extra in step.get("add", {}).values():
                    self.track(self.homes[name]/extra)
        setup = dict(kind="claude", model=self.data["model"], effort=self.data["effort"],
                     min_remaining_pct=self.data["min_remaining_pct"], client_sha256=launch.file_sha(client))
        slots = [dict(id=n, case=n, provider="Claude", seconds=c["seconds"], budget_seconds=c["seconds"])
                 for n, c in self.cases.items()]
        contract = dict(commits=self.commits, project=dict(sorted(self.used.items())), tests=settings, paid_extra=False,
                        engine={n: launch.sha(normalized(HERE/n)) for n in ("suite.py", "sources.py", "cases.py")})
        limits = dict(max_slots=len(slots), provider_seconds=sum(s["seconds"] for s in slots), output_bytes=OUTPUT)
        return launch.plan(f"{self.data['name']}-{turn}", tasks, slots, dict(Claude=setup), contract, limits), tasks


def receipts(state, spec):
    """Kept apart from the evidence, so a change in one can be seen against the other."""
    folder = Path(state)/"receipts"/spec["name"]
    return folder, {p.stem: launch.read(p) for p in folder.glob("*.json")} if folder.exists() else {}


def keep(folder, name, value):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/f"{name}.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    temporary.replace(path)


def run(suite, spec, tasks, approved, connect, state, report=print):
    """Unused cases in order. A clean one is released without a verdict; a blocked one stops the suite.

    Claude's quota is checked before each one, with the newest reading. Low or unknown stops without using the case.
    """
    root, previous, last = Path(state)/"launches", None, None
    folder, done = receipts(state, spec)
    run_tests.sweep(state)
    for slot in spec["slots"]:
        name = slot["id"]
        if name in done:
            require("release" in done[name], "blocked_case_needs_authorization")
            previous, last = done[name]["release"], name
            continue
        case = suite.cases[slot["case"]]
        client = connect(suite.tests(case))
        manual = hasattr(client, "reading")  # Codex reads its own quota before each session.
        if manual:
            client.reading = margin.newest(client.reading, margin.seen(root, spec, last) if last else None)
            floor = spec["setups"][slot["provider"]]["min_remaining_pct"]
            if not providers.sufficient(client.reading, floor):
                report(json.dumps(dict(stopped="quota_unverified_or_low", next=name, free_needed=floor,
                                       quota=margin.shown(client.reading))))
                return False
        summary = launch.dispatch("run", spec, name, tasks[name]["files"], client, root, approved, previous)
        last = name
        entry = dict(receipt=summary["receipt"], status=summary["status"])
        keep(folder, name, entry)
        line = {k: summary[k] for k in ("slot", "status", "causes", "seconds", "usage", "changed", "denials")}
        if manual:
            line["quota"] = margin.shown(margin.seen(root, spec, name), client.reading)
        report(json.dumps(line, ensure_ascii=False))
        if summary["status"] != "needs_review":
            return False
        previous = launch.release(spec, name, summary["receipt"], "continue", "suite",
                                  "Finished without blocks. Content not reviewed yet.", root)
        keep(folder, name, dict(entry, release=previous))
    return True


def stored(state, spec, name):
    """Evidence of a finished case, against the plan it ran with and not the current files."""
    root = Path(state)/"launches"
    ran = launch.read(launch.base(root, spec)/"plan.json")
    return root, ran, receipts(state, spec)[1][name]["receipt"]


@contextmanager
def workshop(state, link=None):
    """A folder outside AppData. Dependencies are linked in the parent, where Node looks for them."""
    before = tempfile.tempdir
    with run_tests.linked(state, link, "checks-") as folder:
        try:
            tempfile.tempdir = str(folder)
            yield folder
        finally:
            tempfile.tempdir = before


def command(checks, repo):
    """The program belongs to the project or to the system."""
    found = [part.replace("{repo}", str(repo)) for part in checks["command"]]
    program = Path(repo)/found[0]
    return [str(program) if program.is_file() else shutil.which(found[0]) or found[0], *found[1:]]


def grade(case, files, changed, repo, home, state):
    """Run the project's checks on original files plus the chosen part of the change."""
    checks, cwd = case["checks"], case.get("cwd", ".")
    inside = (lambda n: n) if cwd == "." else (lambda n: n[len(cwd)+1:] if n.startswith(cwd+"/") else None)
    local = lambda group: {inside(n): d for n, d in group.items() if inside(n)}
    files, changed, result = local(files), local(changed), {}
    program = command(checks, repo)
    with workshop(state, Path(repo)/checks["link"] if checks.get("link") else None) as folder:
        for i, step in enumerate(checks["runs"]):
            part = {n: d for n, d in changed.items() if sources.chosen(n, step["changes"])} if step["changes"] else {}
            if step["changes"] and not part:
                result[step["name"]] = dict(expected=step["expect"], as_expected=False, summary=["nothing to run"])
                continue
            extra = {n: (home/p).read_bytes() for n, p in step.get("add", {}).items()}
            tree = launch.materialize(files, folder/f"tree-{i}", {**part, **extra})
            done = run_tests.run([*program, *step.get("args", [])], checks["seconds"], tree)
            passed = done["exit_code"] == 0
            result[step["name"]] = dict(expected=step["expect"], as_expected=done["cause"] is None and
                                        passed == (step["expect"] == "pass"), exit_code=done["exit_code"],
                                        cause=done["cause"], seconds=done["seconds"],
                                        summary=re.sub(r"\x1b\[[0-9;]*m", "", done["text"]).strip().splitlines()[-checks.get("lines", 3):])
    return result


def difference(files, changed):
    out = []
    for name, data in sorted(changed.items()):
        lines = lambda raw: raw.decode("utf8", "replace").replace("\r\n", "\n").splitlines()
        out += difflib.unified_diff(lines(files.get(name, b"")), lines(data), "a/"+name, "b/"+name, lineterm="")
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("news", "plan", "check", "run", "status", "show", "grade", "resume"))
    parser.add_argument("suite", type=Path)
    parser.add_argument("--client", type=Path, help="Native Claude executable")
    parser.add_argument("--profile", type=Path, default=STATE/"claude", help="Separate signed-in Claude profile")
    parser.add_argument("--quota", type=Path, help="Output of providers.manual_quota, valid for 15 minutes")
    parser.add_argument("--round", type=int, default=1, help="Another round needs its own approval")
    parser.add_argument("--approved")
    parser.add_argument("--case")
    parser.add_argument("--authorization")
    args = parser.parse_args()
    suite = Suite(args.suite)
    if args.action == "news":
        for key, count in sources.update(suite.repos).items():
            if count:
                print(f"{key}: your copy is {count} commits behind. Comparing with the published version.")
        found = {n: sources.review(w, suite.repos, suite.at(c)) for n, c in suite.cases.items() if (w := cases.watched(c))}
        for name, case in suite.cases.items():
            if reason := case.get("vigila", {}).get("fijo"):
                print(f"{name}: fixed on purpose. {reason}")
        for name, notes in found.items():
            print(f"{name}: "+("news. Decide before running." if notes else "no news."))
            print("".join(f"  {note}\n" for note in notes), end="")
        return int(any(found.values()))
    require(args.client is not None, "client_required")
    spec, tasks = suite.plan(args.client, args.round)
    reading = json.loads(args.quota.read_bytes()) if args.quota else None
    connect = lambda setting: (claude_tests.ClaudeWithTests(args.client, args.profile, setting, reading) if setting
                               else providers.Claude(args.client, args.profile, reading))
    root = STATE/"launches"
    if args.action == "plan":
        result = dict(sha256=launch.identity(spec), name=spec["name"], commits=suite.commits, setup=spec["setups"],
                      cases={s["id"]: dict(seconds=s["seconds"], files=len(tasks[s["id"]]["files"]),
                                           editable=len(tasks[s["id"]]["writable"]),
                                           tests=bool(suite.tests(suite.cases[s["id"]])),
                                           **({"repos": r} if (r := suite.cases[s["id"]].get("repos")) else {}))
                             for s in spec["slots"]},
                      total_seconds=spec["limits"]["provider_seconds"], agent_runs=0, authorizes_execution=False)
    elif args.action == "check":
        name = next(r["slot"] for r in launch.status(spec, root)["slots"] if r["state"] == "unused")
        result = launch.dispatch("check", spec, name, tasks[name]["files"], connect(suite.tests(suite.cases[name])), root)
    elif args.action == "run":
        return 0 if run(suite, spec, tasks, args.approved, connect, STATE) else 1
    elif args.action == "status":
        result = launch.status(spec, root)
    else:
        require(args.case in suite.cases, "case_required")
        root, ran, receipt = stored(STATE, spec, args.case)
        if args.action == "resume":
            folder, done = receipts(STATE, spec)
            note = launch.release(ran, args.case, receipt, "continue", "supervisor", "Blocked case reviewed.", root,
                                  args.authorization)
            keep(folder, args.case, dict(done[args.case], release=note))
            result = dict(released=args.case)
        else:
            files = tasks[args.case]["files"]
            require({k: launch.sha(v) for k, v in files.items()} == ran["cases"][args.case]["files"], "source_changed")
            summary = launch.verify(ran, args.case, receipt, root)
            changed = launch.outbox(ran, args.case, receipt, root) if summary["changed"] else {}
            if args.action == "show":
                message = launch.read(launch.base(root, ran)/args.case/"reading.json")["message"]
                print(json.dumps(summary, ensure_ascii=False), message, difference(files, changed), sep="\n\n")
                return 0
            case = suite.cases[args.case]
            repo = suite.repos[case["cwd"] if case.get("cwd", ".") != "." else "."]
            result = grade(case, suite.ground(case, files), changed, repo, suite.homes[args.case], STATE)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, StopIteration, subprocess.SubprocessError) as error:
        print("stopped:", type(error).__name__, error, file=sys.stderr)
        sys.exit(2)

"""Corre una tanda de preguntas reservadas con Claude. Los criterios y las instrucciones son del proyecto.

El proyecto declara en su suite.json, bajo "reserved", la guía con criterios y consignas, las preguntas ya
usadas, los documentos, los tiempos y el mínimo de casos. plan no inicia agentes. run necesita el
identificador aprobado, sigue desde el paso que falte y nunca repite uno. En pantalla solo muestra pasos,
cantidades y resultados por criterio, sin preguntas ni respuestas.
"""
import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch
import margin
import sources
import suite

STATE = suite.STATE
ROLES = ("autor", "revisor", "participante", "corrector")
FORMATS = dict(
    autor='{"casos": [{"criterio": "R1", "pregunta": "", "respuesta": "", "requisitos": [""], "falla": "", '
          '"fuentes": [{"ruta": "", "frase": ""}]}], "sin_caso": [{"criterio": "R1", "motivo": ""}]}',
    revisor='{"casos": [{"criterio": "R1", "decision": "aprobado o descartado", "motivo": "", "fuente": ""}]}',
    corrector='{"casos": [{"criterio": "R1", "requisitos": [{"cumple": true, "frase": ""}], "cae_en_falla": false, '
              '"dudoso": false, "motivo": "", "errores_aparte": ""}]}')


def require(condition, code):
    if not condition:
        raise ValueError(code)


def text(path):
    return path.read_text("utf8").replace("\r\n", "\n")


def guide(path):
    page = text(path)
    prompts = {role: re.search(rf"^### {role.capitalize()}\n\n```text\n(.*?)\n```", page, re.M | re.S)[1]
               for role in ROLES}
    criteria = dict(re.findall(r"^\| (R\d)\. (.+) \|$", page, re.M))
    require(criteria and "<pregunta>" in prompts["participante"], "guide")
    return prompts, criteria


def answer(message):
    """El objeto JSON de la respuesta. Un error no muestra el contenido."""
    try:
        return json.loads(message[message.index("{"):message.rindex("}")+1])
    except ValueError:
        raise ValueError("unreadable_answer") from None


def plain(value):
    return " ".join(re.sub(r"[*_`]", "", value).split())


def keyed(items, expected):
    found = {c["criterio"]: c for c in items}
    require(len(found) == len(items) and set(found) == set(expected), "criteria_mismatch")
    return found


class Batch:
    def __init__(self, args):
        project = suite.Suite(args.suite)
        data, here = project.data, project.path.parent
        own = data["reserved"]
        repo, self.seconds, self.minimum = project.repos[own["repo"]], own["seconds"], own["minimum"]
        require(set(self.seconds) == set(ROLES), "seconds")
        self.prompts, self.criteria = guide(here/own["guide"])
        self.files = sources.files(repo, args.revision, own["files"])
        # Questions already used: a file with all of them, or the cases in folders that have an answer.
        self.used = ([c["prompt"] for c in json.loads(text(here/own["used"]))["casos"]] if "used" in own else
                     [c["prompt"] for c in project.cases.values() if "respuesta" in c])
        require(self.used, "used_questions")
        self.setup = dict(kind="claude", model=data["model"], effort=data["effort"],
                          min_remaining_pct=data["min_remaining_pct"], client_sha256=launch.file_sha(args.client))
        self.root, self.args, self.name, self.seen = STATE/"launches", args, data["name"], None
        inputs = {n: launch.sha(suite.normalized(here/n)) for n in (project.path.name, own["guide"], *([own["used"]] if "used" in own else []))}
        inputs["used"] = launch.sha(json.dumps(self.used, ensure_ascii=False).encode())
        inputs.update({n: launch.sha(suite.normalized(HERE/n)) for n in ("reserved.py", "suite.py", "sources.py", "cases.py")})
        self.plan = dict(tanda=args.batch, revision=args.revision, setup=self.setup, seconds=self.seconds,
                         minimum=self.minimum, max_sessions=3+len(self.criteria), retries=0, paid_extra=False,
                         runtime=launch.runtime(), inputs=inputs)
        self.id = launch.identity(self.plan)
        self.folder = args.private.resolve()/args.batch
        require(not self.folder.is_relative_to(repo), "private_folder_inside_repository")

    def load(self, name):
        path = self.folder/name
        return json.loads(path.read_bytes()) if path.exists() else None

    def save(self, name, data):
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder/name).open("x", encoding="utf8", newline="\n") as stream:
            stream.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2))

    def session(self, stage, prompt, material=None):
        """Una sesión. Devuelve el mensaje final, o None si se cortó."""
        role = stage.split("-")[0]
        role = "participante" if role == "p" else role
        done = self.load(f"sesion-{stage}.json")
        extra = {f"material/{k}.json": json.dumps(v, ensure_ascii=False, indent=2).encode() for k, v in (material or {}).items()}
        if material:
            prompt += "\n\nEl material está en la carpeta material/."
        if role in FORMATS:
            prompt += "\n\nTu mensaje final tiene que ser solo un objeto JSON válido con esta forma:\n"+FORMATS[role]
        files, seconds = {**self.files, **extra}, self.seconds[role]
        slot = dict(id="s", case="c", provider="Claude", seconds=seconds, budget_seconds=seconds)
        spec = launch.plan(f"{self.name}-reservadas-{self.args.batch}-{stage}",
                           {"c": dict(files=files, prompt=prompt, writable=[], cwd=".")}, [slot],
                           {"Claude": self.setup}, dict(tanda=self.id),
                           dict(max_slots=1, provider_seconds=seconds, output_bytes=suite.OUTPUT))
        if done is None:
            quota = json.loads(self.args.quota.read_bytes()) if self.args.quota else None
            # La lectura más nueva, que suele ser la que informó la sesión anterior.
            client = launch.providers.Claude(self.args.client, self.args.profile, margin.newest(quota, self.seen))
            # La aprobación es la de la tanda. Cada paso depende del anterior y no puede fijarse antes.
            done = launch.dispatch("run", spec, "s", files, client, self.root, launch.identity(spec))
            self.save(f"sesion-{stage}.json", done)
        summary = launch.verify(spec, "s", done["receipt"], self.root)
        self.seen = margin.seen(self.root, spec, "s")
        print(json.dumps(dict(paso=stage, estado=summary["status"], causas=summary["causes"],
                              segundos=summary["seconds"], uso=summary["usage"],
                              cuota=margin.shown(self.seen))), flush=True)
        require(summary["overage"] is not True, "paid_overage")
        if summary["status"] != "needs_review":
            require(role == "participante", "session_blocked")
            return None
        return launch.read(launch.base(self.root, spec)/"s"/"reading.json")["message"]

    def cited(self, case):
        """Las frases copiadas tienen que estar en el documento que nombran."""
        return bool(case["fuentes"]) and all(
            f["ruta"] in self.files and plain(f["frase"])
            and plain(f["frase"]) in plain(self.files[f["ruta"]].decode("utf8")) for f in case["fuentes"])

    def run(self):
        require(self.args.approved == self.id, "exact_approval_required")
        if (kept := self.load("plan.json")) is None:
            self.save("plan.json", self.plan)
        else:
            require(kept == self.plan, "plan_changed")
        written = answer(self.session("autor", self.prompts["autor"], dict(
            criterios=self.criteria, preguntas_usadas=self.used)))
        missing = {c["criterio"]: c["motivo"] for c in written.get("sin_caso", [])}
        cases = keyed(written["casos"], set(self.criteria)-set(missing))
        require(all(c["pregunta"].strip() and 2 <= len(c["requisitos"]) <= 4 for c in cases.values()), "invalid_case")
        require(len(cases) >= self.minimum, "too_few_cases")
        reviewed = keyed(answer(self.session("revisor", self.prompts["revisor"], dict(
            criterios=self.criteria, preguntas_usadas=self.used, casos=list(cases.values()))))["casos"], cases)
        discarded = {k: r["motivo"] for k, r in reviewed.items() if r["decision"] != "aprobado"}
        discarded.update({k: "Una fuente no existe o la frase no es textual." for k in cases
                          if k not in discarded and not self.cited(cases[k])})
        kept = {k: c for k, c in cases.items() if k not in discarded}
        print(json.dumps(dict(escritos=len(cases), sin_caso=sorted(missing), descartados=sorted(discarded))), flush=True)
        if len(kept) < self.minimum:
            self.report(cases, {**missing, **discarded}, {}, {})
            raise ValueError("too_few_cases")
        replies = {k: self.session("p-"+k.lower(), self.prompts["participante"].replace("<pregunta>", c["pregunta"]))
                   for k, c in kept.items()}
        replied = {k: r for k, r in replies.items() if r is not None}
        require(replied, "no_answers")
        graded = keyed(answer(self.session("corrector", self.prompts["corrector"], dict(
            casos=[kept[k] for k in replied], respuestas=replied)))["casos"], replied)
        results = {k: self.verdict(kept[k], replied[k], graded[k]) if k in graded else "sin respuesta" for k in kept}
        self.report(cases, {**missing, **discarded}, replied, graded, results)
        print(json.dumps(dict(resultados=results), ensure_ascii=False), flush=True)

    @staticmethod
    def verdict(case, reply, grade):
        marks = grade["requisitos"]
        # El corrector puede unir dos partes textuales con puntos suspensivos.
        parts = [[x.strip() for x in re.split(r"\.\.\.|…", plain(m["frase"])) if x.strip()]
                 for m in marks if m["cumple"] is True]
        proven = all(found and all(x in plain(reply) for x in found) for found in parts)
        if grade["dudoso"] is not False or len(marks) != len(case["requisitos"]) or not proven:
            return "dudoso"
        return "aprobado" if all(m["cumple"] is True for m in marks) and grade["cae_en_falla"] is False else "no aprobado"

    def report(self, cases, discarded, replies, graded, results=None):
        """Lo que revisa una persona: todo lo que no se aprobó y un acierto."""
        if (self.folder/"revision.md").exists():
            return
        results = results or {}
        passed = [k for k, r in results.items() if r == "aprobado"]
        out = [f"# Tanda {self.args.batch}: para revisar", "", "No pegar en un chat donde se edite la documentación.", ""]
        for key in [k for k in results if k not in passed]+passed[:1]:
            case, grade = cases[key], graded.get(key)
            out += [f"## {key}: {results[key]}", "", f"**Pregunta:** {case['pregunta']}", "",
                    f"**Respuesta esperada:** {case['respuesta']}", "", "**Respuesta del agente:**", "",
                    replies.get(key, "La sesión se cortó."), "", "**Requisitos:**", ""]
            marks = grade["requisitos"] if grade else []
            for i, need in enumerate(case["requisitos"]):
                mark = marks[i] if i < len(marks) else None
                out.append(f"- {need} **{'Sin corregir' if mark is None else 'Cumple' if mark['cumple'] is True else 'No cumple'}.**")
            out += ["", f"**Falla si:** {case['falla']}", ""]
            if grade:
                out += [f"**Corrector:** {grade['motivo']} {grade['errores_aparte']}".rstrip(), ""]
            out += ["**Fuentes:** "+", ".join(f["ruta"] for f in case["fuentes"]), ""]
        if len(passed) > 1:
            out += [f"También aprobaron: {', '.join(passed[1:])}.", ""]
        for key, reason in discarded.items():
            out += [f"## {key}: descartado", "", *([f"**Pregunta:** {cases[key]['pregunta']}", ""] if key in cases else []),
                    f"**Motivo:** {reason}", ""]
        self.save("revision.md", "\n".join(out))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run"))
    parser.add_argument("suite", type=Path)
    parser.add_argument("--batch", required=True, help="Nombre corto, por ejemplo 2026-12-23")
    parser.add_argument("--revision", required=True, help="Commit completo de la base")
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--private", required=True, type=Path, help="Carpeta fuera de Git")
    parser.add_argument("--profile", type=Path, default=STATE/"claude")
    parser.add_argument("--quota", type=Path, help="Salida de providers.manual_quota, vale 15 minutos")
    parser.add_argument("--approved")
    args = parser.parse_args()
    require(re.fullmatch("[a-z0-9-]{1,12}", args.batch) and re.fullmatch("[0-9a-f]{40}", args.revision), "arguments")
    batch = Batch(args)
    if args.action == "plan":
        print(json.dumps(dict(sha256=batch.id, documentos=len(batch.files), agent_runs=0, authorizes_execution=False,
                              **batch.plan), ensure_ascii=False, indent=2))
        return
    try:
        batch.run()
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        # El texto de otros errores podría incluir contenido reservado.
        raise SystemExit("detenido: "+(str(error) if type(error) is ValueError else type(error).__name__)) from None


if __name__ == "__main__":
    main()

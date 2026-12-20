"""Offline documentation A/B commands. Python stdlib only, no provider access."""
import hashlib
import json
import re
import sys
from pathlib import Path

from comparison import compare_ab

VERSION = 1
IDENT = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}')
DIGEST = re.compile('[0-9a-f]{64}')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def fields(obj, names):
    require(type(obj) is dict and set(obj) == set(names.split()), 'invalid_fields')


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), 'duplicate_key')
    return data


def read(path):
    content = sys.stdin.buffer.read().decode('utf-8') if path == '-' else Path(path).read_text(encoding='utf-8')
    return json.loads(content, object_pairs_hook=unique)


def matches(value, pattern=IDENT):
    return isinstance(value, str) and pattern.fullmatch(value)


def matrix(spec):
    result = []
    for repetition in range(spec['repetitions']):
        for case_id in spec['cases']:
            # Alternate variant order by repetition; never choose a best result.
            variants = spec['variants'] if repetition % 2 == 0 else list(reversed(spec['variants']))
            for variant in variants:
                result.append({'id': f'{len(result) + 1:03d}-{case_id}-{variant["id"]}-r{repetition + 1}',
                               'case': case_id, 'variant': variant['id'], 'repetition': repetition + 1})
    return result


def plan(spec):
    fields(spec, 'version sources cases variants repetitions max_runs threshold_pct controls')
    require(type(spec['version']) is int and spec['version'] == VERSION, 'version')
    sources, cases = spec['sources'], spec['cases']
    require(type(sources) is dict and sources and all(matches(k) and matches(v)
            for k, v in sources.items()), 'sources')
    require(type(cases) is list and cases and all(matches(c) for c in cases)
            and len(set(cases)) == len(cases), 'cases')
    controls = spec['controls']
    fields(controls, 'provider model effort client tools limits rubric environment')
    require(all(matches(v) for v in controls.values()), 'controls')
    variants = spec['variants']
    require(type(variants) is list and len(variants) == 2, 'variants')
    for variant, label in zip(variants, 'AB'):
        fields(variant, 'id sha256')
        require(variant['id'] == label and matches(variant['sha256'], DIGEST), 'variant_identity')
    require(variants[0]['sha256'] != variants[1]['sha256'], 'identical_variants')
    k, limit, threshold = spec['repetitions'], spec['max_runs'], spec['threshold_pct']
    require(type(k) is int and type(limit) is int and k > 0
            and len(cases)*2*k <= limit <= 40, 'run_budget')
    require(type(threshold) in (int, float) and 0 <= threshold <= 100, 'threshold')
    canonical = json.dumps(spec, sort_keys=True, separators=(',', ':')).encode()
    return dict(plan_sha256=hashlib.sha256(canonical).hexdigest(), steps=matrix(spec),
                execution_authorized=False)


def compare(spec, prepared, rows):
    steps = {s['id']: s for s in prepared['steps']}
    require(type(rows) is list and len(rows) == len(steps), 'incomplete_matrix')
    groups, seen, indexed = {}, set(), {}
    for row in rows:
        fields(row, 'id plan_sha256 evidence_sha256 controls task_verdict input_tokens')
        require(row['plan_sha256'] == prepared['plan_sha256'] and
                row['controls'] == spec['controls'], 'inconsistent_controls_or_plan')
        key, evidence = row['id'], row['evidence_sha256']
        require(type(key) is str and key in steps and key not in indexed, 'invalid_slot')
        require(matches(evidence, DIGEST) and evidence not in seen, 'invalid_evidence')
        require(row['task_verdict'] in ('pass', 'fail', None), 'verdict')
        count = row['input_tokens']
        require(count is None or (type(count) is int and count > 0), 'input_tokens')
        seen.add(evidence)
        indexed[key] = dict(row, metrics=dict(input_tokens=count))
    for key, step in steps.items():
        groups.setdefault((step['case'], step['variant']), []).append(indexed[key])
    report = compare_ab(groups, spec['cases'], spec['repetitions'], spec['threshold_pct'])
    summary = {}
    for v in 'AB':
        stats = [pair[v] for pair in report['cases'].values()]
        totals = [s['total'] for s in stats]
        summary[v] = dict(successes=sum(s['successes'] for s in stats),
                          inputs=sum(totals) if None not in totals else None,
                          consistency={c: dict(pass_at_k=p[v]['pass_at_k'], pass_all_k=p[v]['pass_all_k'])
                                       for c, p in report['cases'].items()})
    return dict(plan_sha256=prepared['plan_sha256'], summary=summary,
                saving_pct=report['saving_pct'], favorable_signal=report['favorable_signal'],
                automatic_adoption=False, basis='declared_reviewed_rows')


def command(args):
    if args == ['doctor']:
        return dict(engine='reflex', release='0.1.1', scope='offline', commands=['doctor','list','plan','compare'])
    require(len(args) in (2, 3) and args[0] in ('list','plan','compare')
            and len(args) == (3 if args[0] == 'compare' else 2), 'usage')
    spec = read(args[1])
    prepared = plan(spec)
    if args[0] == 'list':
        return dict(cases=spec['cases'])
    if args[0] == 'plan':
        return prepared
    return compare(spec, prepared, read(args[2]))


if __name__ == '__main__':
    try:
        result = command(sys.argv[1:])
    except (OSError, ValueError, RecursionError) as error:
        code = str(error) if type(error) is ValueError and matches(str(error)) else 'invalid_input'
        print(json.dumps(dict(version=VERSION, error=code, agent_runs=0)))
        sys.exit(2)
    print(json.dumps(dict(version=VERSION, agent_runs=0, **result), allow_nan=False))

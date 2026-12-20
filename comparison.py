"""Provider-neutral measurements over paired, reviewed runs. No I/O."""
import statistics


def group(rows, repetitions=3):
    if type(repetitions) is not int or repetitions < 1 or len(rows) != repetitions:
        raise ValueError('Unexpected repetition count')
    verdicts = [r['task_verdict'] for r in rows]
    complete = all(v in ('pass', 'fail') for v in verdicts)
    wins = verdicts.count('pass')
    tokens = [r['metrics']['input_tokens'] for r in rows]
    measured = all(type(t) is int and t > 0 for t in tokens)
    return dict(verdicts=verdicts, successes=wins, pass_at_k=wins > 0 if complete else None,
                pass_all_k=wins == repetitions if complete else None, inputs=tokens,
                total=sum(tokens) if measured else None,
                median=statistics.median(tokens) if measured else None)


def compare_ab(groups, cases, repetitions, threshold_pct):
    results, totals, eligible = {}, dict(A=0, B=0), True
    if not cases or len(cases) != len(set(cases)) or set(groups) != {(case, v) for case in cases for v in 'AB'}:
        raise ValueError('Missing or unexpected case/variant')
    if not 0 <= threshold_pct <= 100:
        raise ValueError('Threshold outside range')
    for case in cases:
        if not groups[case, 'A']:
            raise ValueError('Missing control group')
        reference = groups[case, 'A'][0]['controls']
        pair = {}
        for variant in 'AB':
            rows = groups[case, variant]
            if any(r['controls'] != reference for r in rows):
                raise ValueError('Controls differ within case')
            stats = pair[variant] = group(rows, repetitions)
            eligible &= stats['pass_all_k'] is True and stats['total'] is not None
            if stats['total'] is not None:
                totals[variant] += stats['total']
        a, b = (pair[v]['total'] for v in 'AB')
        pair['saving_pct'] = 100 * (a-b)/a if a and b else None
        results[case] = pair
    saving = 100 * (totals['A']-totals['B']) / totals['A'] if eligible else None
    return dict(cases=results, comparable_quality_and_usage=eligible, saving_pct=saving,
                favorable_signal=eligible and saving >= threshold_pct and all(p['saving_pct'] >= 0 for p in results.values()),
                automatic_adoption=False)

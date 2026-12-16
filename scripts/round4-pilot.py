#!/usr/bin/env python3
"""Round 4 for Communications #796 (M03): do a structured-output interface or lower reasoning effort help?

    plan                                  offline: stages and call counts
    run --live --stage calibration|main --reviewed-head SHA
    score [--out FILE]                    offline: tables and the decision rules, set before any run
    export --out FILE                     offline: replay lines from the ledger
    adopt                                 offline: re-create the out-of-tree budget checkpoint

Receiver calls only, on round 3's neutral-wording report request, so the prompt text is unchanged and
only the request body differs. The baseline is round 3's own report+neutral rows (default settings):
nothing is called twice. Safety machinery is round 2's: pinned origin, write-ahead ledger, out-of-tree
checkpoint, lock, no retries, a run bound to its reviewed head. No network without `--live`.
"""
import argparse
import importlib.util
import json
import pathlib
import random
import statistics as st
import subprocess
import sys

_spec = importlib.util.spec_from_file_location('r3_for_r4', pathlib.Path(__file__).with_name('round3-pilot.py'))
r3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r3)
r2, live = r3.r2, r3.live
Refused, A, B = live.Refused, live.MODEL_A, live.MODEL_B

CASES, CALIBRATION = r2.CASES, r2.CALIBRATION
ARM = 'report+neutral'
VARIANTS = {A: ['structured', 'low', 'high', 'structured_low'], B: ['structured']}
MAX_CALLS = 72  # the plan is 60; the approved ceiling was 100 (Nano, 2026-12-16)
MIN_WELL_FORMED = 14  # of the 20 check-stage answers
SUITE = live.ROOT / 'fixtures/golden/round2-suite.json'
BASELINE = live.ROOT / 'docs/results/round3-public/scored.jsonl'


def plan(stage: str) -> list[dict]:
    """`calibration` is the 4-case check stage; `main` contains it."""
    cases = CALIBRATION if stage == 'calibration' else CASES
    ordered = []
    for model in (A, B):
        group = [dict(call_id=f'r4/{case}/{model}/{variant}', role='receiver', case=case, arm=ARM,
                      model=model, variant=variant)
                 for case in cases for variant in VARIANTS[model]]
        random.Random(f'r4/{stage}/{model}').shuffle(group)
        ordered += group
    return ordered


def answer_schema(case: str) -> dict:
    """JSON Schema for response schema v1 (docs/GOLDEN-RESPONSE-SCHEMA.txt), with this case's question ids."""
    questions = {c['id']: c for c in json.loads(SUITE.read_text())['cases']}[case]['questions']
    ids = lambda task: [q['id'] for q in questions if q['task'] == task]
    obj = lambda props, req=None: {'type': 'object', 'properties': props, 'required': req or list(props),
                                   'additionalProperties': False}
    uncertainty = {'anyOf': [obj({'kind': {'const': 'unknown'}}),
                             obj({'kind': {'const': 'confidence'}, 'permille': {'type': 'integer'}})]}
    nullable_int = {'type': ['integer', 'null']}
    assertion = obj({
        'id': {'type': 'string'}, 'subject': {'type': 'string'}, 'predicate': {'type': 'string'},
        'object': obj({'type': {'enum': ['entity', 'text', 'boolean', 'integer']}, 'value': {}}),
        'times': obj({'event_ms': nullable_int, 'record_ms': {'type': 'integer'},
                      'interpretation_ms': {'type': 'integer'}}),
        'provenance': obj({'asserted_by': {'type': 'string'}, 'method': {'enum': ['observed', 'reported', 'inferred']},
                           'evidence': {'type': 'array', 'items': {'type': 'string'}}}),
        'uncertainty': uncertainty})
    return obj({'reconstruction': {'type': 'array', 'items': assertion},
                'comprehension': obj({i: {} for i in ids('comprehension')}),
                'application': obj({i: {} for i in ids('application')})})


def body_extras(call: dict) -> dict:
    """What a variant adds to the request body. The prompt text is untouched."""
    variant, extra = call['variant'], {}
    if variant.startswith('structured'):
        extra['response_format'] = {'type': 'json_schema', 'json_schema': {
            'name': 'answer', 'strict': True, 'schema': answer_schema(call['case'])}}
    if variant.endswith('low') or variant == 'high':
        extra['chat_template_kwargs'] = {'reasoning_effort': 'high' if variant == 'high' else 'low'}
    return extra


_attempt = r2.attempt


def attempt(client, ledger, call: dict) -> None:
    base = r2.SETTINGS
    r2.SETTINGS = {**base, **body_extras(call)}
    try:
        _attempt(client, ledger, call)
    finally:
        r2.SETTINGS = base


def variant_of(row: dict) -> str:
    return row['trial_id'].split('/')[3]


def stats(rows: list[dict]) -> dict:
    """Well-formed answers only for accuracy; output tokens over every answered call."""
    valid = [r for r in rows if r['score'] and r['score']['valid_structured_response']]
    expected = sum(r['score']['expected_assertions'] for r in valid)
    out = [r['metrics']['actual_output_tokens'] for r in rows if r['metrics']['actual_output_tokens'] is not None]
    return {'answers': len(rows), 'well_formed': len(valid),
            'assertions': sum(r['score']['correct_assertions'] for r in valid) / expected if expected else None,
            'mean_output_tokens': st.mean(out) if out else None}


def baseline_rows() -> list[dict]:
    return [r for r in map(json.loads, BASELINE.read_text().splitlines())
            if r['arm'] == 'report' and r['wording'] == 'neutral']


def groups(rows: list[dict]) -> dict:
    """(model, variant) -> stats; variant `default` is round 3's report+neutral run."""
    out = {}
    for model in (A, B):
        out[(model, 'default')] = stats([r for r in baseline_rows() if r['metrics']['model'] == model])
        for v in VARIANTS[model]:
            out[(model, v)] = stats([r for r in rows if r['metrics']['model'] == model and variant_of(r) == v])
    return out


def decide(rows: list[dict]) -> dict:
    """The rules in docs/ROUND4.md."""
    g, out = groups(rows), {}
    pct = lambda x: 'n/a' if x is None else f'{x:.1%}'

    def rate(key):
        s = g[key]
        return s['well_formed'] / s['answers'] if s['answers'] else None
    for model in (A, B):
        base, new = g[(model, 'default')], g[(model, 'structured')]
        if None in (rate((model, 'default')), rate((model, 'structured')), base['assertions'], new['assertions']):
            out[f'structured {model}'] = 'no result: missing answers'
            continue
        gain, loss = rate((model, 'structured')) - rate((model, 'default')), base['assertions'] - new['assertions']
        verdict = 'worthwhile' if gain >= 0.10 and loss <= 0.02 else 'not shown to help'
        out[f'structured {model}'] = (f'{verdict}: well-formed {pct(rate((model, "default")))} to '
                                      f'{pct(rate((model, "structured")))}, assertions right {pct(base["assertions"])} '
                                      f'to {pct(new["assertions"])}')
    base, low = g[(A, 'default')], g[(A, 'low')]
    if None in (base['mean_output_tokens'], low['mean_output_tokens'], base['assertions'], low['assertions']):
        out['effort'] = 'no result: missing answers'
    else:
        cut = 1 - low['mean_output_tokens'] / base['mean_output_tokens']
        loss = base['assertions'] - low['assertions']
        verdict = 'worthwhile' if cut >= 0.30 and loss <= 0.02 else 'not shown to help'
        out['effort'] = (f'{verdict} for {A}: output tokens {base["mean_output_tokens"]:.0f} to '
                         f'{low["mean_output_tokens"]:.0f} ({cut:.0%} fewer), assertions right '
                         f'{pct(base["assertions"])} to {pct(low["assertions"])}')
    return out


def check_calibration(outdir: pathlib.Path) -> None:
    """Main needs a finished check stage: answers mostly scoreable, and the effort knob visibly acting."""
    if not (outdir / 'ledger.jsonl').exists():
        raise Refused('run the calibration stage first')
    ledger = live.Ledger(outdir / 'ledger.jsonl')
    ledger.check_resumable()
    done = {r['call_id'] for r in ledger.of('outcome')}
    pending = [c for c in plan('calibration') if c['call_id'] not in done]
    if pending:
        raise Refused(f'calibration is unfinished ({len(pending)} calls not made)')
    rows = r3.score(r2.replay_lines(outdir, 'calibration'))
    good = sum(1 for r in rows if r['score'] and r['score']['valid_structured_response'])
    if good < MIN_WELL_FORMED:
        raise Refused(f'only {good} of {len(rows)} check-stage answers are well-formed; need {MIN_WELL_FORMED}')
    tokens = {v: [r['metrics']['actual_output_tokens'] for r in rows
                  if r['metrics']['model'] == A and variant_of(r) == v and r['metrics']['actual_output_tokens']]
              for v in ('low', 'high')}
    if not all(tokens.values()) or st.mean(tokens['low']) >= st.mean(tokens['high']):
        raise Refused('the reasoning-effort setting shows no effect on output tokens in the check stage')


# Round 2's run loop, ledger handling and head binding, pointed at round 4's plan and state.
r2.plan, r2.check_calibration, r2.MAX_CALLS, r2.attempt = plan, check_calibration, MAX_CALLS, attempt
r2.request_bytes = r3.request_bytes
live.RUN_DIR = live.ROOT / 'docs/results/round4-pilot'
live.BUDGET_MIRROR = pathlib.Path.home() / '.communications-live-pilot-r4' / 'highwater.json'
run = r2.run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['plan', 'run', 'score', 'export', 'adopt'])
    ap.add_argument('--stage', choices=['calibration', 'main'])
    ap.add_argument('--live', action='store_true', help='allow network access')
    ap.add_argument('--reviewed-head', help='exact reviewed git head required for live runs')
    ap.add_argument('--out', type=pathlib.Path, help='export or score destination')
    args = ap.parse_args(argv)
    try:
        if args.action == 'plan':
            cal, full = plan('calibration'), plan('main')
            print(f'calibration {len(cal)} calls, main {len(full) - len(cal)} more, total {len(full)} '
                  f'(cap {MAX_CALLS}); receiver calls only; no network')
        elif args.action == 'adopt':
            live.adopt(live.RUN_DIR)
        elif args.action == 'export':
            print(f'exported {r2.export(live.RUN_DIR, args.out)} trials')
        elif args.action == 'score':
            r3.build_probe()
            rows = r3.score(r2.replay_lines(live.RUN_DIR))
            table = {f'{m} {v}': s for (m, v), s in groups(rows).items()}
            text = json.dumps({'by_variant': table, 'decisions': decide(rows)}, indent=2)
            if args.out:
                args.out.write_text(text + '\n')
            print(text)
        else:
            if not (args.live and args.stage and args.reviewed_head):
                raise Refused('run needs --live, --stage and --reviewed-head')
            live.gate(args.reviewed_head)
            r3.build_probe()
            live.gate(args.reviewed_head)  # the build must not have changed the checked-out tree
            client = live.Client(live.DEFAULT_ENDPOINT, timeout=r2.TIMEOUT_S)
            print(f'attempts used: {run(client, live.RUN_DIR, args.stage, args.reviewed_head)}')
    except (Refused, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'refused/failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

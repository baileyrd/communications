#!/usr/bin/env python3
"""Round 3 for Communications #795: is JSON's advantage in round 2 just schema copying?

    plan                                  offline: stages and call counts
    run --live --stage calibration|main --reviewed-head SHA
    score [--out FILE]                    offline: tables and the decision rules, set before any run
    export --out FILE                     offline: replay lines from the ledger
    adopt                                 offline: re-create the out-of-tree budget checkpoint

Receiver calls only: the messages are rendered by code (round3/). The safety machinery is round 2's,
which is round 1's: pinned origin, write-ahead hash-chained ledger, out-of-tree checkpoint,
exclusive lock, no retries, and a run bound to the reviewed head it started on. No network without
`--live` and the reviewed head.
"""
import argparse
import importlib.util
import json
import pathlib
import random
import subprocess
import sys
import tempfile

_spec = importlib.util.spec_from_file_location('r2_for_r3', pathlib.Path(__file__).with_name('round2-pilot.py'))
r2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r2)
live = r2.live
Refused, A, B = live.Refused, live.MODEL_A, live.MODEL_B

CASES, CALIBRATION = r2.CASES, r2.CALIBRATION
ARMS = ['report', 'shaped', 'renamed']
WORDINGS = ['original', 'neutral']
MAX_CALLS = 144  # exactly the plan; nothing is retried
MIN_WELL_FORMED = 36  # of the 48 check-stage answers
MANIFEST = live.ROOT / 'round3/Cargo.toml'


def plan(stage: str) -> list[dict]:
    """`calibration` is the 4-case check stage; `main` contains it, so nothing is called twice."""
    cases = CALIBRATION if stage == 'calibration' else CASES
    ordered = []
    for model in (A, B):
        group = [dict(call_id=f'r3/{case}/{model}/{arm}+{wording}', role='receiver', case=case,
                      arm=f'{arm}+{wording}', model=model)
                 for case in cases for arm in ARMS for wording in WORDINGS]
        random.Random(f'r3/{stage}/{model}').shuffle(group)
        ordered += group
    return ordered


def request_bytes(case: str, role: str, arm: str, message: str = None) -> bytes:
    if role != 'receiver' or message is not None:
        raise Refused('round 3 makes receiver calls from code-rendered messages only')
    return subprocess.run([str(live.PROBE), 'request', case, *arm.split('+')],
                          capture_output=True, check=True).stdout


def build_probe() -> pathlib.Path:
    target = pathlib.Path(tempfile.mkdtemp(prefix='round3-probe-'))
    subprocess.run(['cargo', 'build', '--release', '--locked', '--manifest-path', str(MANIFEST),
                    '--target-dir', str(target)], cwd=live.ROOT, check=True, capture_output=True)
    live.PROBE = target / 'release' / 'communications-round3'
    return live.PROBE


def score(lines: list[str]) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        src, out, csv = (pathlib.Path(tmp) / n for n in ('replay.jsonl', 'scored.jsonl', 'scored.csv'))
        src.write_text(''.join(line + '\n' for line in lines))
        subprocess.run([str(live.PROBE), 'replay', str(src), str(out), str(csv)], check=True, capture_output=True)
        return [json.loads(line) for line in out.read_text().splitlines()]


def rates(rows: list[dict], arm: str, wording: str, model: str = None) -> dict:
    """Well-formed answers only, for both measures."""
    picked = [r for r in rows if r['arm'] == arm and r['wording'] == wording
              and (model is None or r['metrics']['model'] == model)]
    valid = [r for r in picked if r['score'] and r['score']['valid_structured_response']]
    expected = sum(r['score']['expected_assertions'] for r in valid)
    stated = sum(r['confidences_stated'] for r in valid)
    return {'answers': len(picked), 'well_formed': len(valid),
            'assertions': sum(r['score']['correct_assertions'] for r in valid) / expected if expected else None,
            'kept': sum(r['confidences_kept'] for r in valid) / stated if stated else None}


def decide(rows: list[dict]) -> dict:
    """The two rules in docs/ROUND3.md."""
    out = {}
    before, after = (rates(rows, 'report', w, A)['kept'] for w in WORDINGS)
    if before is None or after is None:
        out['schema_example'] = 'no result: missing answers'
    else:
        out['schema_example'] = ('confirmed' if after - before >= 0.50 else 'not confirmed') + \
            f' ({A} kept {before:.1%} of stated confidences with the original wording, {after:.1%} neutral)'
    report, shaped, renamed = (rates(rows, a, 'neutral')['assertions'] for a in ARMS)
    if None in (report, shaped, renamed):
        out['json'] = 'no result: missing answers'
        return out
    if shaped - renamed >= 0.10:
        verdict = 'shape copying: the answer-shaped JSON beats the same facts under other keys'
    elif shaped - report >= 0.10 and renamed - report >= 0.10:
        verdict = 'JSON helps beyond shape: both JSON forms beat the report'
    elif shaped - report < 0.10 and renamed - report < 0.10:
        verdict = 'no JSON advantage once the wording is neutral'
    else:
        verdict = 'mixed: no rule is met cleanly'
    out['json'] = f'{verdict} (report {report:.1%}, shaped {shaped:.1%}, renamed {renamed:.1%})'
    return out


def check_calibration(outdir: pathlib.Path) -> None:
    """The main stage needs a finished check stage whose answers can mostly be scored."""
    if not (outdir / 'ledger.jsonl').exists():
        raise Refused('run the calibration stage first')
    ledger = live.Ledger(outdir / 'ledger.jsonl')
    ledger.check_resumable()
    done = {r['call_id'] for r in ledger.of('outcome')}
    pending = [c for c in plan('calibration') if c['call_id'] not in done]
    if pending:
        raise Refused(f'calibration is unfinished ({len(pending)} calls not made)')
    rows = score(r2.replay_lines(outdir, 'calibration'))
    good = sum(1 for r in rows if r['score'] and r['score']['valid_structured_response'])
    if good < MIN_WELL_FORMED:
        raise Refused(f'only {good} of {len(rows)} check-stage answers are well-formed; need {MIN_WELL_FORMED}')


# Round 2's run loop, ledger handling and head binding, pointed at round 3's plan and state.
r2.plan, r2.request_bytes, r2.check_calibration, r2.MAX_CALLS = plan, request_bytes, check_calibration, MAX_CALLS
live.RUN_DIR = live.ROOT / 'docs/results/round3-pilot'
live.BUDGET_MIRROR = pathlib.Path.home() / '.communications-live-pilot-r3' / 'highwater.json'
live.PROBE = live.ROOT / 'round3/target/release/communications-round3'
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
            build_probe()
            rows = score(r2.replay_lines(live.RUN_DIR))
            table = {f'{m} {a}+{w}': rates(rows, a, w, m) for m in (A, B) for a in ARMS for w in WORDINGS}
            text = json.dumps({'by_receiver': table, 'decisions': decide(rows)}, indent=2)
            if args.out:
                args.out.write_text(text + '\n')
            print(text)
        else:
            if not (args.live and args.stage and args.reviewed_head):
                raise Refused('run needs --live, --stage and --reviewed-head')
            live.gate(args.reviewed_head)
            build_probe()
            live.gate(args.reviewed_head)  # the build must not have changed the checked-out tree
            client = live.Client(live.DEFAULT_ENDPOINT, timeout=r2.TIMEOUT_S)
            print(f'attempts used: {run(client, live.RUN_DIR, args.stage, args.reviewed_head)}')
    except (Refused, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'refused/failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

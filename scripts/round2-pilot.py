#!/usr/bin/env python3
"""Round 2 live pilot (#795): a sender model rewrites a report, a receiver answers from the message.

Standard library only. It reuses the round 1 runner's safety machinery (`live-pilot.py`): the one
approved origin, no redirects or proxies, the hash-chained write-ahead ledger with an out-of-tree
checkpoint, the exclusive lock, no retries, and the reviewed-head gate. It has its own run
directory and its own cap. No network without `--live` and the reviewed head.
"""
import argparse
import ast
import importlib.util
import json
import re
import pathlib
import random
import subprocess
import sys
import tempfile
import time

_spec = importlib.util.spec_from_file_location('live', pathlib.Path(__file__).with_name('live-pilot.py'))
live = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(live)

# This module's own copy of the round 1 code gets round 2's state locations.
live.RUN_DIR = live.ROOT / 'docs/results/round2-pilot'
MANIFEST = live.ROOT / 'round2/Cargo.toml'
live.PROBE = live.ROOT / 'round2/target/release/communications-round2'
live.BUDGET_MIRROR = pathlib.Path.home() / '.communications-live-pilot-r2' / 'highwater.json'

Refused = live.Refused
A, B = live.MODEL_A, live.MODEL_B
CASES = ['dock-pumps', 'clinic-rooms', 'rail-signals', 'cold-store', 'build-farm', 'seed-bank',
         'harbour-berths', 'grid-feeders', 'archive-boxes', 'lab-samples', 'fleet-vans', 'water-sites']
CALIBRATION = ['dock-pumps', 'build-farm', 'grid-feeders', 'water-sites']  # 8, 12, 15, 20 assertions
ARMS = ['prose', 'json', 'compact']
DIRECTIONS = (('AB', A, B), ('BA', B, A))
MAX_CALLS = 192
TOO_EASY = 0.95  # calibration assertion accuracy at or above this stops the main stage
SETTINGS = {'temperature': 0, 'max_tokens': 8192, 'stream': False}
TIMEOUT_S = 900  # a model load plus a full 8192-token reply; a timeout blocks the run for good
MIN_SCORED = 12  # of the 16 calibration answers; fewer says nothing about difficulty


def plan(stage: str) -> list[dict]:
    """Calls of one stage in send order: independent calls grouped by model, then receivers.

    `main` contains every calibration call id, so calls already made are not made again.
    """
    cases, arms = (CALIBRATION, ['prose']) if stage == 'calibration' else (CASES, ARMS)
    first, second = [], []
    for direction, sender, receiver in DIRECTIONS:
        for case in cases:
            for arm in arms:
                base = f'r2/{case}/{direction}/{arm}'
                first.append(dict(call_id=f'{base}/sender', role='sender', case=case, arm=arm, model=sender))
                second.append(dict(call_id=f'{base}/receiver', role='receiver', case=case, arm=arm,
                                   model=receiver, needs=f'{base}/sender'))
            first.append(dict(call_id=f'r2/{case}/{direction}/direct/receiver', role='receiver', case=case,
                              arm='direct', model=receiver))
    ordered = []
    for calls, models in ((first, (A, B)), (second, (B, A))):  # B stays loaded between the phases
        for model in models:
            group = [c for c in calls if c['model'] == model]
            random.Random(f'r2/{stage}/{model}/{len(ordered)}').shuffle(group)
            ordered += group
    return ordered


def build_probe() -> pathlib.Path:
    """As in round 1: build the reviewed source into a fresh directory and use only that artifact."""
    target = pathlib.Path(tempfile.mkdtemp(prefix='round2-probe-'))
    subprocess.run(['cargo', 'build', '--release', '--locked', '--manifest-path', str(MANIFEST),
                    '--target-dir', str(target)], cwd=live.ROOT, check=True, capture_output=True)
    live.PROBE = target / 'release' / 'communications-round2'
    return live.PROBE


def request_bytes(case: str, role: str, arm: str, message: str = None) -> bytes:
    tail = ['direct'] if arm == 'direct' else [role, arm]
    args = [str(live.PROBE), 'request', case, *tail]
    return subprocess.run(args, capture_output=True, check=True,
                          input=None if message is None else message.encode()).stdout


def attempt(client, ledger, call: dict) -> None:
    message = None
    if 'needs' in call:
        sent = ledger.outcome(call['needs'])
        if sent is None:
            raise Refused(f"{call['call_id']} is planned before its sender")
        if sent['status'] != 'ok':
            return  # nothing to hand over; export records the receiver as not called
        message = sent['content']
    if ledger.attempts >= MAX_CALLS:
        raise Refused(f'call cap {MAX_CALLS} reached')
    req = request_bytes(call['case'], call['role'], call['arm'], message)
    body = live.dumps({'model': call['model'], 'messages': [{'role': 'user', 'content': req.decode()}],
                       **SETTINGS}).encode()
    ledger.append({'kind': 'intent', 'call_id': call['call_id'], 'n': ledger.attempts + 1,
                   'model': call['model'], 'request_sha256': live.digest(req), 'body_bytes': len(body),
                   'body_sha256': live.digest(body), 'at': time.time()})
    start = time.monotonic()
    state, status, data = client.post_chat(body)
    out = {'kind': 'outcome', 'call_id': call['call_id'], 'wall_ms': (time.monotonic() - start) * 1000,
           'http_status': status, 'response_bytes': len(data), 'response_sha256': live.digest(data),
           'content': None, 'usage': {}, 'finish_reason': None, 'error': None}
    if state == 'uncertain':
        out.update(status='uncertain', error=data.decode())
    elif state == 'not_sent':
        out.update(status='error', error='not sent: ' + data.decode())
    elif status != 200:
        out.update(status='error', error=f'HTTP {status}')
    else:
        content, usage, error = live.parse_reply(data)
        if 'model' in usage:
            usage['model'] = call['model']  # the server reports a local file path; never record it
        out.update(status='error' if error else 'ok', content=content, usage=usage, error=error)
        if not error:
            reason = json.loads(data)['choices'][0].get('finish_reason')
            out['finish_reason'] = reason if isinstance(reason, str) else None
    ledger.append(out)
    if out['status'] == 'uncertain':
        raise Refused(f"uncertain outcome for {call['call_id']}: {out['error']}")


def provenance() -> dict:
    """Fixed requests (senders and direct) must render the same bytes in every session."""
    fixed = {f"{c['case']}/{c['role']}/{c['arm']}": live.digest(request_bytes(c['case'], c['role'], c['arm']))
             for c in plan('main') if 'needs' not in c}
    return {'probe_sha256': live.digest(live.PROBE.read_bytes()), 'requests_sha256': fixed}


# What a model-list entry may differ in between two reads of the same models: the server's clock
# and whether the model is loaded right now. Everything else must match for a run to resume.
VOLATILE_ENTRY_FIELDS = ('created', 'status')


def stable_identity(models: dict) -> dict:
    return {alias: {**info, 'entry': {k: v for k, v in info['entry'].items()
                                      if k not in VOLATILE_ENTRY_FIELDS}}
            for alias, info in models.items()}


# A rebind may only cross commits that change these files: the runner, its tests and its notes.
# Request rendering (round2/, fixtures/, the probe) must be byte-identical, and the manifest's
# request provenance is still compared on resume.
REBIND_ALLOWED = ('scripts/round2-pilot.py', 'scripts/test-round2-pilot.py', 'docs/ROUND2.md')
# Inside the runner, everything else is pinned: request building, the probe build, the plan, the
# settings, the calibration rules and the budget policy must be syntactically identical in both
# commits. Only the mechanics that this file describes may differ between them.
REBIND_MAY_DIFFER = {'VOLATILE_ENTRY_FIELDS', 'stable_identity', 'REBIND_ALLOWED', 'REBIND_MAY_DIFFER',
                     'FULL_HEAD', 'pinned_surface', 'effective_head', 'verify_recorded_requests',
                     'rebind', 'bind_head', 'REBIND_PLUMBING', '_WithoutRebindPlumbing'}
# The call loop and the CLI that gate and dispatch calls are pinned too. They are compared after
# removing exactly the reviewed plumbing: the stable-identity wrapper in `run`, and the rebind-head
# action, its argument and its choice in `main`.
REBIND_PLUMBING = ('run', 'main')
FULL_HEAD = re.compile(r'[0-9a-f]{40}')


class _WithoutRebindPlumbing(ast.NodeTransformer):
    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == 'stable_identity' and len(node.args) == 1:
            return self.visit(node.args[0])
        return self.generic_visit(node)

    def visit_If(self, node):
        node = self.generic_visit(node)
        test = node.test
        if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Attribute)
                and test.left.attr == 'action' and len(test.comparators) == 1
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value == 'rebind-head'):
            return node.orelse  # the rest of the chain takes the branch's place
        return node

    def visit_Expr(self, node):
        call = node.value
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'add_argument'
                and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == '--from-head'):
            return None
        return self.generic_visit(node)

    def visit_List(self, node):
        node = self.generic_visit(node)
        if node.elts and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            node.elts = [e for e in node.elts if e.value != 'rebind-head']
        return node


def pinned_surface(source: str) -> dict:
    """Every top-level definition of a runner source that a rebind may not change, by name.

    Imports may only be added. Names on REBIND_MAY_DIFFER are the reviewed identity and rebind
    mechanics, and are left out.
    """
    surface, unnamed, imports = {}, [], set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.add(ast.dump(node))
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if node.name in REBIND_PLUMBING:
                surface[node.name] = ast.dump(_WithoutRebindPlumbing().visit(node))
            elif node.name not in REBIND_MAY_DIFFER:
                surface[node.name] = ast.dump(node)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [ast.dump(t) if not isinstance(t, ast.Name) else t.id for t in targets]
            if not any(n in REBIND_MAY_DIFFER for n in names):
                surface['assign:' + ','.join(names)] = ast.dump(node)
        else:
            unnamed.append(ast.dump(node))
    surface['unnamed'] = sorted(unnamed)
    surface['imports'] = imports
    return surface


def effective_head(manifest: dict, ledger: 'live.Ledger') -> str:
    """The head a run is bound to: where it started, moved along its durable rebind records.

    The ledger is the record of truth, so an interrupted rebind can never leave the manifest and
    the binding disagreeing.
    """
    current = manifest.get('head')
    for record in ledger.of('rebind'):
        if record.get('from') != current:
            raise Refused('the rebind records do not form a chain from the head the run started on')
        current = record.get('to')
    return current


def verify_recorded_requests(ledger: 'live.Ledger') -> None:
    """Every request already sent must render to the same bytes under the code now checked out."""
    calls = {c['call_id']: c for c in plan('main')}
    for intent in ledger.of('intent'):
        call = calls.get(intent['call_id'])
        if call is None:
            raise Refused(f"unplanned call in the ledger: {intent['call_id']}")
        message = None
        if 'needs' in call:
            sent = ledger.outcome(call['needs'])
            message = sent['content'] if sent else None
        rendered = request_bytes(call['case'], call['role'], call['arm'], message)
        if live.digest(rendered) != intent['request_sha256']:
            raise Refused(f"{intent['call_id']} would now render a different request")


def rebind(outdir: pathlib.Path, old: str, new: str, root: pathlib.Path = None, verify: bool = True) -> list[str]:
    """Offline: move a run to a later reviewed commit that changed only runner code and notes."""
    root = root or live.ROOT
    if not all(isinstance(h, str) and FULL_HEAD.fullmatch(h) for h in (old, new)):
        raise Refused('rebind needs two full 40-character heads')
    with live.owned(outdir):
        path = outdir / 'manifest.json'
        if not path.exists() or not (outdir / 'ledger.jsonl').exists():
            raise Refused('no run to rebind')
        ledger = live.Ledger(outdir / 'ledger.jsonl')
        ledger.check_resumable()
        current = effective_head(json.loads(path.read_text()), ledger)
        if current != old:
            raise Refused(f'the run is bound to {str(current)[:12]}, not {old[:12]}')
        if old == new:
            raise Refused('already bound to that head')
        if live._git('merge-base', '--is-ancestor', old, new, root=root).returncode:
            raise Refused('the new head does not descend from the head the run is bound to')
        diff = live._git('diff', '--name-only', '-z', old, new, root=root)
        if diff.returncode:
            raise Refused('cannot compare the two heads')
        files = [f for f in diff.stdout.decode().split('\0') if f]
        foreign = [f for f in files if f not in REBIND_ALLOWED]
        if foreign:
            raise Refused(f'those commits change more than the runner and its notes: {foreign[:5]}')
        shown = [live._git('show', f'{h}:scripts/round2-pilot.py', root=root) for h in (old, new)]
        if any(p.returncode for p in shown):
            raise Refused('cannot read the runner at one of the heads')
        before, after = (pinned_surface(p.stdout.decode()) for p in shown)
        if not before.pop('imports') <= after.pop('imports'):
            raise Refused('the runner dropped or changed an import')
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        if changed:
            raise Refused(f'pinned runner code differs between the heads: {changed}')
        if verify:
            verify_recorded_requests(ledger)
        # One appended record is the whole move, so an interrupted rebind cannot half-apply.
        ledger.append({'kind': 'rebind', 'from': old, 'to': new, 'files': files, 'at': time.time()})
        return files


def bind_head(outdir: pathlib.Path, head: str) -> None:
    """A run belongs to the exact reviewed commit it started on; refuse anything else on resume.

    Runs inside the run lock, before any replay, provider discovery or appended attempt.
    """
    if not isinstance(head, str) or not re.fullmatch(r'[0-9a-f]{40}', head):
        raise Refused('a full 40-character reviewed head is required')
    path = outdir / 'manifest.json'
    if not path.exists():
        if (outdir / 'ledger.jsonl').exists():
            raise Refused('the ledger exists but the manifest is missing; not rebinding the run')
        return
    try:
        bound = effective_head(json.loads(path.read_text()), live.Ledger(outdir / 'ledger.jsonl'))
    except ValueError as exc:
        raise Refused(f'manifest is unreadable: {exc}')
    if not isinstance(bound, str) or not re.fullmatch(r'[0-9a-f]{40}', bound):
        raise Refused('the manifest does not record the head this run started on; not resuming')
    if bound != head:
        raise Refused(f'this run is bound to {bound[:12]}; refusing to resume on {head[:12]}')


def run(client, outdir: pathlib.Path, stage: str, head: str = None) -> int:
    with live.owned(outdir):
        if (outdir / 'manifest.json').exists() and not (outdir / 'ledger.jsonl').exists():
            raise Refused('manifest exists but the ledger is missing; the budget cannot be verified')
        bind_head(outdir, head)
        if stage == 'main':
            check_calibration(outdir)
        identity = live._discover(client, outdir)
        manifest = {'plan_sha256': live.digest(live.dumps([plan('calibration'), plan('main')]).encode()),
                    'cap': MAX_CALLS, 'settings': SETTINGS, 'timeout_s': TIMEOUT_S, 'models': identity,
                    'provider': live.PROVIDER, 'provenance': provenance(), 'head': head}
        path = outdir / 'manifest.json'
        if path.exists():
            old = json.loads(path.read_text())
            for key in ('plan_sha256', 'settings', 'timeout_s'):
                if old[key] != manifest[key]:
                    raise Refused(f'{key} differs from the existing run')
            if stable_identity(old['models']['models']) != stable_identity(identity['models']):
                raise Refused('exposed model identity changed since the run began; not resuming')
            if old['provenance']['requests_sha256'] != manifest['provenance']['requests_sha256']:
                raise Refused('the probe now renders different requests than at the start of the run')
        else:
            path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        ledger = live.Ledger(outdir / 'ledger.jsonl')
        ledger.check_resumable()
        ledger.append({'kind': 'session', 'head': head, 'stage': stage,
                       'probe_sha256': manifest['provenance']['probe_sha256'], 'at': time.time()})
        for call in plan(stage):
            if not ledger.outcome(call['call_id']):
                attempt(client, ledger, call)
        return ledger.attempts


def replay_lines(outdir: pathlib.Path, stage: str = 'main') -> list[str]:
    """Ledger -> `round2 replay` input, for the calls of `stage` that were made or had to be skipped."""
    manifest = json.loads((outdir / 'manifest.json').read_text())
    ledger = live.Ledger(outdir / 'ledger.jsonl')
    intents = {r['call_id']: r for r in ledger.of('intent')}
    lines = []
    for call in plan(stage):
        intent = intents.get(call['call_id'])
        sent = ledger.outcome(call['needs']) if 'needs' in call else None
        if intent:
            out = ledger.outcome(call['call_id']) or {
                'content': None, 'usage': {}, 'error': 'unfinished attempt: intent recorded, no outcome (crash)'}
        elif sent and sent['status'] != 'ok':
            out = {'content': None, 'usage': {}, 'error': 'sender failed; receiver not called'}
        else:
            continue
        usage = out['usage'] or {}
        tokens = {k: usage.get(f) for k, f in (('actual_input_tokens', 'prompt_tokens'),
                                              ('actual_output_tokens', 'completion_tokens'))}
        identifier = manifest['models']['models'][call['model']].get('identifier')
        lines.append(live.dumps({
            'version': 1, 'trial_id': call['call_id'], 'case_id': call['case'], 'role': call['role'],
            'arm': call['arm'], 'message': sent['content'] if intent and sent else None,
            'request_sha256': intent['request_sha256'] if intent else '', 'origin': 'imported_real',
            'response_json': out['content'] or '',
            'metrics': {'provider': live.PROVIDER, 'model': call['model'],
                        'model_revision': identifier or 'alias-only:' + call['model'],
                        'settings': {**SETTINGS, 'timeout_s': TIMEOUT_S},
                        'usage_evidence': 'provider response usage field (unverified)'
                        if any(v is not None for v in tokens.values()) else None,
                        **tokens, 'actual_cached_input_tokens': None, 'retry_count': 0,
                        'trial_error': out['error'], 'model_latency_ms': None,
                        'end_to_end_latency_ms': None, 'cost_usd': None, 'cost_evidence': None,
                        'cpu_time_ns': None, 'peak_rss_bytes': None}}))
    return lines


def score(lines: list[str]) -> list[dict]:
    """Score replay lines with the probe, offline."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out, csv = (pathlib.Path(tmp) / n for n in ('replay.jsonl', 'scored.jsonl', 'scored.csv'))
        src.write_text(''.join(line + '\n' for line in lines))
        subprocess.run([str(live.PROBE), 'replay', str(src), str(out), str(csv)],
                       check=True, capture_output=True)
        return [json.loads(line) for line in out.read_text().splitlines()]


def calibration_report(rows: list[dict]) -> dict:
    """One eligibility rule for both the printed report and the main-stage gate.

    Only well-formed structured answers count: a malformed reply says nothing about difficulty.
    """
    answered = [r['score'] for r in rows if r['score']]
    valid = [s for s in answered if s['valid_structured_response']]
    expected = sum(s['expected_assertions'] for s in valid)
    accuracy = sum(s['correct_assertions'] for s in valid) / expected if expected else None
    report = {'valid': len(valid), 'malformed': len(answered) - len(valid),
              'no_answer': len(rows) - len(answered), 'minimum': MIN_SCORED, 'accuracy': accuracy}
    if len(valid) < MIN_SCORED:
        report['decision'] = (f"refuse: only {len(valid)} well-formed answers; need {MIN_SCORED} "
                              'to judge difficulty (too few)')
    elif accuracy >= TOO_EASY:
        report['decision'] = (f'refuse: calibration scored {accuracy:.1%} of assertions; the cases are '
                              'too easy. Harden them and get a new approval')
    else:
        report['decision'] = 'proceed'
    return report


def assess_calibration(outdir: pathlib.Path) -> dict:
    """The decision the main stage will apply, for the printed report and the gate alike."""
    if not (outdir / 'ledger.jsonl').exists():
        return {'decision': 'refuse: run the calibration stage first', 'pending': None}
    ledger = live.Ledger(outdir / 'ledger.jsonl')
    try:
        ledger.check_resumable()
    except Refused as exc:
        return {'decision': f'refuse: {exc}', 'pending': None}
    # A call that failed cleanly is not retried and does not block; an unrun or uncertain call does.
    outcomes = {r['call_id']: r['status'] for r in ledger.of('outcome')}
    pending = [c for c in plan('calibration')
               if c['call_id'] not in outcomes and outcomes.get(c.get('needs'), 'ok') == 'ok']
    rows = [r for r in score(replay_lines(outdir, 'calibration')) if r['role'] == 'receiver']
    report = {**calibration_report(rows), 'pending': len(pending)}
    if pending:
        report['decision'] = f'refuse: calibration is unfinished ({len(pending)} calls not made)'
    return report


def check_calibration(outdir: pathlib.Path) -> float:
    """The main stage needs a finished calibration that was not too easy."""
    report = assess_calibration(outdir)
    if report['decision'] != 'proceed':
        raise Refused(report['decision'].removeprefix('refuse: '))
    return report['accuracy']


def export(outdir: pathlib.Path, dest: pathlib.Path) -> int:
    if dest is None:
        raise Refused('--out is required')
    live.check_export_target(outdir, dest)
    with live.owned(outdir, need_mirror=False):
        lines = replay_lines(outdir)
        with dest.open('x', encoding='utf-8') as fh:
            fh.write(''.join(line + '\n' for line in lines))
        return len(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action', choices=['plan', 'run', 'calibration-score', 'export', 'adopt', 'rebind-head'])
    ap.add_argument('--stage', choices=['calibration', 'main'])
    ap.add_argument('--live', action='store_true', help='allow network access')
    ap.add_argument('--from-head', help='rebind-head: the head the run is currently bound to')
    ap.add_argument('--reviewed-head', help='exact reviewed git head required for live runs')
    ap.add_argument('--out', type=pathlib.Path, help='export destination')
    args = ap.parse_args(argv)
    try:
        if args.action == 'plan':
            cal, full = plan('calibration'), plan('main')
            print(f'calibration {len(cal)} calls, main {len(full) - len(cal)} more, total {len(full)} '
                  f'(cap {MAX_CALLS}); no network')
        elif args.action == 'rebind-head':
            if not (args.from_head and args.reviewed_head):
                raise Refused('rebind-head needs --from-head and --reviewed-head')
            live.gate(args.reviewed_head)
            build_probe()
            live.gate(args.reviewed_head)
            print('rebound; files changed:', rebind(live.RUN_DIR, args.from_head, args.reviewed_head))
        elif args.action == 'adopt':
            live.adopt(live.RUN_DIR)
        elif args.action == 'export':
            print(f'exported {export(live.RUN_DIR, args.out)} trials')
        elif args.action == 'calibration-score':
            build_probe()
            rows = score(replay_lines(live.RUN_DIR, 'calibration'))
            for group in ('direct', 'prose'):
                scored = [r['score'] for r in rows
                          if r['arm'] == group and r['score'] and r['score']['valid_structured_response']]
                print(group, sum(s['correct_assertions'] for s in scored), '/',
                      sum(s['expected_assertions'] for s in scored), 'assertions (well-formed answers only)')
            report = assess_calibration(live.RUN_DIR)
            if report['pending'] is not None:
                acc = 'n/a' if report['accuracy'] is None else f"{report['accuracy']:.1%}"
                print(f"well-formed {report['valid']}, malformed {report['malformed']}, no answer "
                      f"{report['no_answer']}, not yet made {report['pending']} "
                      f"(minimum {report['minimum']}); accuracy {acc}")
            print('main stage:', report['decision'])
        else:
            if not (args.live and args.stage and args.reviewed_head):
                raise Refused('run needs --live, --stage and --reviewed-head')
            live.gate(args.reviewed_head)
            build_probe()
            live.gate(args.reviewed_head)  # the build must not have changed the checked-out tree
            client = live.Client(live.DEFAULT_ENDPOINT, timeout=TIMEOUT_S)
            print(f'attempts used: {run(client, live.RUN_DIR, args.stage, args.reviewed_head)}')
    except (Refused, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f'refused/failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

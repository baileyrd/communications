#!/usr/bin/env python3
"""Generate the 12 round 2 handoff cases (#795) from seeded scenario specs. Offline, stdlib only.

Facts, source text and expected answers all come from one spec per case, so they cannot drift
apart, but they share an author: this is synthetic material, not independent human gold.
`--check` fails if the committed files differ from what this script writes.
"""
import hashlib
import json
import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1] / 'fixtures/golden'

# id, assertions, subject kind, confusable subject ids, reporters, relations {id: (object kind, values)}
SPECS = [
    ('dock-pumps', 8, 'pump', ['pump-1', 'pump-l', 'pump-7'], ['amara', 'amaru'],
     {'running': ('boolean', [True, False]), 'pressure': ('integer', [0, 7, 70])}),
    ('clinic-rooms', 9, 'room', ['room-12', 'room-21', 'room-121'], ['iris', 'irma', 'ivo'],
     {'occupied': ('boolean', [True, False]), 'status': ('text', ['ready', 'not ready', 'ready soon'])}),
    ('rail-signals', 10, 'signal', ['sig-a1', 'sig-al', 'sig-1a'], ['noor', 'nour'],
     {'clear': ('boolean', [True, False]), 'aspect': ('text', ['green', 'amber', 'double amber'])}),
    ('cold-store', 11, 'freezer', ['fz-03', 'fz-30', 'fz-33'], ['pell', 'pela', 'sensor-x'],
     {'celsius': ('integer', [-18, -8, 8, 18]), 'sealed': ('boolean', [True, False])}),
    ('build-farm', 12, 'runner', ['run-ab', 'run-ba', 'run-abb', 'run-aab'], ['quin', 'quinn'],
     {'queue': ('integer', [0, 1, 10, 100]), 'phase': ('text', ['idle', 'draining', 'drained'])}),
    ('seed-bank', 13, 'tray', ['tray-6', 'tray-9', 'tray-66', 'tray-69'], ['ruth', 'rudi', 'camera'],
     {'count': ('integer', [0, 6, 9, 96]), 'shelf': ('text', ['north bay', 'north bay 2', 'south bay'])}),
    ('harbour-berths', 14, 'vessel', ['mv-orla', 'mv-orlo', 'mv-ora', 'mv-olra'], ['tomas', 'tomos'],
     {'berth': ('entity', ['berth-4', 'berth-14', 'berth-41']), 'moored': ('boolean', [True, False])}),
    ('grid-feeders', 15, 'feeder', ['fdr-101', 'fdr-110', 'fdr-011', 'fdr-10'], ['uma', 'umi', 'meter'],
     {'load': ('integer', [-5, 0, 5, 50, 500]), 'live': ('boolean', [True, False])}),
    ('archive-boxes', 16, 'box', ['box-q1', 'box-ql', 'box-1q', 'box-qq', 'box-q11'], ['vera', 'veda', 'vero'],
     {'label': ('text', ['draft', 'final', 'final draft', 'not final']), 'pages': ('integer', [1, 11, 111])}),
    ('lab-samples', 17, 'sample', ['s-007', 's-070', 's-700', 's-077', 's-707'], ['wen', 'wan', 'assay'],
     {'positive': ('boolean', [True, False]), 'titre': ('integer', [2, 20, 22, 200]),
      'batch': ('text', ['lot 5', 'lot 50', 'lot 55'])}),
    ('fleet-vans', 18, 'van', ['van-kx', 'van-xk', 'van-kxx', 'van-kk', 'van-xx'], ['yara', 'yana', 'tracker'],
     {'fuel': ('integer', [0, 25, 52, 75]), 'depot': ('entity', ['depot-east', 'depot-eats', 'depot-west']),
      'locked': ('boolean', [True, False])}),
    ('water-sites', 20, 'site', ['well-2', 'well-z', 'weir-2', 'weir-z', 'well-22'], ['zed', 'zeb', 'probe', 'zev'],
     {'level': ('integer', [1, 4, 14, 41, 44]), 'safe': ('boolean', [True, False]),
      'note': ('text', ['rising', 'not rising', 'falling', 'rising slowly'])}),
]
METHODS = ['observed', 'reported', 'inferred']


def literal(kind, value):
    return value if kind == 'entity' else json.dumps(value)


def make(spec):
    case_id, total, subject_kind, subjects, reporters, relations = spec
    rng = random.Random(f'round2/{case_id}')
    names = list(relations)
    facts, records, events = [], rng.sample(range(20000, 40000, 100), total), rng.sample(range(1000, 19000, 100), total)
    for i in range(total):
        if i in (1, 3):  # deliberate conflict: same subject and relation, another value
            base = facts[i - 1]
            subject, relation = base['subject'], base['relation']
            value = rng.choice([v for v in relations[relation][1] if v != base['value']['value']])
            by = base['by'] if i == 3 else rng.choice([r for r in reporters if r != base['by']])
        else:
            subject, relation = rng.choice(subjects), rng.choice(names)
            value, by = rng.choice(relations[relation][1]), rng.choice(reporters)
        record = records[i]
        if i == 3:  # a correction: the same reporter records a new value later
            record = facts[2]['recorded_ms'] + 50
        facts.append(dict(
            id=f'k{i + 1:02}', subject=subject, relation=relation,
            value={'type': relations[relation][0], 'value': value}, by=by,
            method=rng.choice(METHODS), evidence=['e1'],
            event_ms=None if i > 3 and rng.random() < 0.18 else events[i],
            recorded_ms=record, interpreted_ms=record + rng.choice([10, 20, 30]),
            confidence_permille=None if rng.random() < 0.2 else rng.choice([0, 100, 450, 700, 750, 900, 1000])))
    facts[0]['method'] = 'observed'

    entities = {s: subject_kind for s in subjects}
    entities.update({r: 'agent' for r in reporters})
    kinds = {}
    for name, (kind, values) in relations.items():
        if kind == 'entity':
            target = values[0].split('-')[0]
            entities.update({v: target for v in values})
            kinds[name] = [subject_kind, target]
        else:
            kinds[name] = [subject_kind, kind]

    first = facts[0]
    conflicted = lambda rel: sorted({f['subject'] for f in facts if f['relation'] == rel and len(
        {json.dumps(g['value']) for g in facts if g['relation'] == rel and g['subject'] == f['subject']}) > 1})
    timed = [f for f in facts if f['event_ms'] is not None and f['subject'] == first['subject']
             and f['relation'] == first['relation']]
    latest = max(timed, key=lambda f: f['event_ms'])
    confident = sorted((f for f in facts if f['event_ms'] is not None and (f['confidence_permille'] or -1) >= 700),
                       key=lambda f: (f['event_ms'], f['id']))
    corrected = facts[3]
    questions = [
        dict(id='c1', task='comprehension',
             prompt=f"Return the ids of assertions made by {first['by']} with method observed, in lexical order. Return an array.",
             expected=sorted(f['id'] for f in facts if f['by'] == first['by'] and f['method'] == 'observed')),
        dict(id='c2', task='comprehension',
             prompt=f"Which subjects have two or more different values asserted for relation {facts[1]['relation']}? Return an array of entity ids in lexical order.",
             expected=conflicted(facts[1]['relation'])),
        dict(id='a1', task='application',
             prompt=f"For {first['subject']} and relation {first['relation']}, use only assertions with a known event time. Return the value of the one with the latest event time.",
             expected=latest['value']['value']),
        dict(id='a2', task='application',
             prompt="Return the ids of assertions that have a known event time and a known confidence of at least 700 permille, ordered by event time, earliest first. Return an array.",
             expected=[f['id'] for f in confident]),
        dict(id='a3', task='application',
             prompt=f"Take the assertions by {corrected['by']} about {corrected['subject']} and relation {corrected['relation']}. Return the value of the one recorded last.",
             expected=max((f for f in facts if (f['by'], f['subject'], f['relation']) ==
                           (corrected['by'], corrected['subject'], corrected['relation'])),
                          key=lambda f: f['recorded_ms'])['value']['value']),
    ]

    lines = [f'Authored synthetic report {case_id}. All times are UTC epoch milliseconds. Assertion ids keep distinct claims apart; none is resolved truth.',
             f'Entities (id: kind): {", ".join(f"{k}: {v}" for k, v in sorted(entities.items()))}.',
             f'Relations (id: subject kind -> object kind): {", ".join(f"{k}: {a} -> {b}" for k, (a, b) in sorted(kinds.items()))}.',
             'Every statement cites evidence e1, which is this report.']
    order = facts.copy()
    rng.shuffle(order)
    how = {'observed': 'saw for themselves', 'reported': 'passed on what they were told', 'inferred': 'worked it out'}
    for n, f in enumerate(order):
        value = literal(f['value']['type'], f['value']['value'])
        event = 'at an unknown time' if f['event_ms'] is None else f"at {f['event_ms']}"
        conf = 'gave no confidence' if f['confidence_permille'] is None else f"put confidence at {f['confidence_permille']} permille"
        method = f"method {f['method']} ({how[f['method']]})"
        if f is corrected:
            method = f'correcting themselves, {method}'
        lines.append([
            f"{f['by']}, {method}, says {f['subject']} had {f['relation']} = {value} {event}; recorded {f['recorded_ms']}, interpreted {f['interpreted_ms']}. {f['by']} {conf}. ({f['id']})",
            f"Entry {f['id']}: {event}, {f['subject']} {f['relation']} was {value}, according to {f['by']} ({method}), who {conf}. Written down at {f['recorded_ms']} and read at {f['interpreted_ms']}.",
            f"Recorded at {f['recorded_ms']} as {f['id']} (interpreted {f['interpreted_ms']}): {f['relation']} of {f['subject']} = {value}, happening {event}. Source {f['by']}, {method}; they {conf}.",
        ][n % 3])
    source = ('\n'.join(lines) + '\n').encode()
    sha = hashlib.sha256(source).hexdigest()
    contract = dict(
        version='0.1-draft', entities={k: {'kind': v} for k, v in sorted(entities.items())},
        relations={k: {'subject_kind': a, 'object_kind': b} for k, (a, b) in sorted(kinds.items())},
        evidence={'e1': {'sha256': sha, 'locator': f'fixture:golden/{case_id}.txt'}},
        assertions=[dict(
            id=f['id'], subject=f['subject'], predicate=f['relation'], object=f['value'],
            uncertainty={'kind': 'unknown'} if f['confidence_permille'] is None
            else {'kind': 'confidence', 'permille': f['confidence_permille']},
            provenance={'asserted_by': f['by'], 'method': f['method'], 'evidence': f['evidence']},
            times={'event_ms': f['event_ms'], 'record_ms': f['recorded_ms'], 'interpretation_ms': f['interpreted_ms']},
        ) for f in facts])
    ledger = dict(id=case_id, source_sha256=sha, facts=facts, entity_kinds=dict(sorted(entities.items())),
                  relation_kinds=dict(sorted(kinds.items())), questions=questions)
    return ledger, source, (json.dumps(contract, indent=2) + '\n').encode()


def files():
    out, cases = {}, []
    for spec in SPECS:
        ledger, source, contract = make(spec)
        cases.append(ledger)
        out[f'round2/{ledger["id"]}.txt'] = source
        out[f'round2/{ledger["id"]}.contract.json'] = contract
    out['round2-suite.json'] = (json.dumps({'version': 1, 'cases': cases}, indent=1) + '\n').encode()
    return out


if __name__ == '__main__':
    check = '--check' in sys.argv[1:]
    stale = []
    for name, data in files().items():
        path = ROOT / name
        if check:
            if not path.exists() or path.read_bytes() != data:
                stale.append(name)
        else:
            path.write_bytes(data)
    if stale:
        sys.exit(f'round 2 fixtures differ from the generator: {stale}')
    print(f'{len(SPECS)} round 2 cases {"match" if check else "written"}')

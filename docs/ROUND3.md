# Round 3: is JSON's advantage just schema copying? (#795)

Run on 2026-12-16 at an approved cap of 144 calls; see [results](ROUND3-RESULTS.md). The text below is
the plan as set before the run.

## Why
In [round 2](ROUND2-RESULTS.md) JSON scored 33 points above prose. Nearly all of the gap is one
receiver, gpt-oss, writing `uncertainty: unknown` for stated confidences unless the message was JSON
with the answer's own shape. Two things could explain it: the answer schema's example shows
`{"kind":"unknown"}`, and a JSON message already in the answer's shape can be copied field by field.

## Design
Receiver calls only. Messages are rendered by code from the same 12 cases, so no sender model adds
its own variation and both receivers read the same text.

| Arm | Message |
|---|---|
| report | the source report itself |
| shaped | JSON with the answer's keys and nesting |
| renamed | the same facts as flat JSON under other keys (`sureness_per_thousand`, `"not stated"`, ...) |

Each arm runs under two schema wordings:

- **original:** the response schema every earlier round used. `report+original` is byte for byte
  round 2's direct request.
- **neutral:** two lines changed. The example's `{"kind":"unknown"}` becomes a placeholder, and the
  rule names both forms: confidence when one was given, unknown when none was. This removes the
  example value and states the rule at the same time, so the round cannot separate those two.

## Calls
12 cases x 3 arms x 2 wordings x 2 receivers = **144 calls, cap 144**. The `calibration` stage is the
first 48 (4 cases); `main` is refused until it is finished and at least 36 of the 48 answers are
well-formed. Failures count and nothing is retried. Settings are round 2's (temperature 0, 8192
tokens, 900 s timeout).

## Decision rules, set before any run
Well-formed answers only; malformed counts are reported beside them.

1. **The schema example caused it** if gpt-oss, reading the report, keeps at least 50 points more of
   the stated confidences under the neutral wording than under the original.
2. Under the neutral wording, both receivers together, assertions right:
   - **shape copying** if shaped beats renamed by at least 10 points;
   - otherwise **JSON helps** if shaped and renamed each beat report by at least 10 points;
   - otherwise **no JSON advantage** if neither beats report by 10 points;
   - otherwise mixed, and no claim is made.

12 cases remain a screening signal. The report arm is prose written by the case generator, not by a
model, so this says nothing about how well a model writes a handoff.

## Commands
```sh
python3 scripts/round3-pilot.py plan                       # no network
python3 scripts/round3-pilot.py run --live --stage calibration --reviewed-head SHA
python3 scripts/round3-pilot.py run --live --stage main --reviewed-head SHA
python3 scripts/round3-pilot.py score                      # offline
```
State is in `docs/results/round3-pilot/` (private, gitignored) with its checkpoint in
`~/.communications-live-pilot-r3/`.

# M04 independent validation and interoperability decision (#797)

Status: **offline half done; decision is a draft for Nano; live half not run.** No model call was made
and none is requested here. Card scope: independent implementations and model families, adversarial
semantic fidelity tests, version compatibility, failure modes, security, documentation, and a decision on
universal semantics against conventional approaches.

## What is covered and what is not
| Card item | Status | Where |
|---|---|---|
| Independent implementation | Done for JSON and CSR/1. CBOR is Rust-only: generic CBOR interoperability is not claimed. | `scripts/m04_interop.py` |
| Independent model families | **Not done.** Rounds 1 to 3 used two (gpt-oss-120b, qwen3.6-35b-a3b), both local, both by alias. | needs a capped live run |
| Adversarial semantic fidelity | Done offline (wire level). Model-level fidelity is rounds 1 to 3. | `fixtures/m04/mutants.json` |
| Version compatibility | Done: unknown version and framing revision are refused, not migrated. | `negative.json` |
| Failure modes, security | Done offline, table below. | `negative.json`, `accept.json` |
| Decision | Draft below. | this file |

## The second implementation
`scripts/m04_interop.py` (about 300 lines, standard library only) was written from
`docs/CONTRACT-SCHEMA.txt` and `docs/RECORD-SCHEMA.txt` alone; the Rust sources were not read while
writing it. Independence is limited: both come from the same two spec texts, and the author is a model.
It shows the specs are enough to build a compatible codec, not that they are free of shared blind spots.

`tests/m04_interop.rs` (Rust) and `scripts/test-m04-interop.py` check the same files in `fixtures/m04/`:
- `positive.json`, written by Rust: 8 contracts (the fixture, six golden cases, one extremes case with
  i64 limits, NFD text, an astral character, NUL, null event time). Python decodes the Rust JSON and CSR/1
  bytes and re-encodes them byte for byte.
- `negative.json`, written by Python: 113 invalid payloads (JSON and CSR/1). Both implementations reject all.
- `mutants.json`: 16 valid-to-valid edits, each of which changes meaning (swapped record and interpretation
  time, confidence 800 to 200, confidence to unknown, method, boolean, asserter, evidence reference,
  digest digit, locator, NFC to NFD, i64 neighbours, dropped assertion, added conflicting assertion). Both
  implementations produce the same canonical JSON and CSR/1 bytes, and no two mutants, or a mutant and
  its base, share a wire form. Inputs are indented with reversed key order to exercise non-canonical ingress.
- `accept.json`: valid but unusual JSON (tabs, CRLF, `\/`, escaped astral pair, escaped NUL) that must
  normalize identically.

## Findings
- **F1, spec gap (fixed in Python).** `-0` as an integer: Python's parser reads it as 0 and Rust rejects it
  (serde sees a float). Neither doc says. The stricter reading is now in the Python code and is a negative
  vector. Suggest one sentence in `CONTRACT-SCHEMA.txt`.
- **F2, translation can fail (documented).** The 4,096-per-section cap is a CSR/1 rule. JSON and CBOR accept
  4,097 entities, so a contract valid in JSON may be impossible to carry in CSR/1. The Python first version
  capped JSON too and disagreed with Rust until it was read against the spec. Suggest stating the cap in the
  contract schema or applying it to every encoding.
- No other disagreement across 113 negatives, 16 mutants and 5 lenient inputs.

## Failure modes and security (offline)
| Threat | Result |
|---|---|
| Truncation, trailing bytes, two documents, BOM, invalid UTF-8, lone surrogate | rejected by both |
| Length or count lies (2^32-1 text, 4,097 records, 65,537 bytes) | rejected before allocating |
| Payload over 1 MiB | rejected in both formats |
| Duplicate keys at any depth, duplicate ids, unsorted or duplicate records | rejected |
| Unknown field, tag, method, boolean byte, version or magic revision | rejected, no migration |
| Valid-to-valid corruption (one hex digit of a digest, 800 to 200) | **not detectable**: no signature or checksum, as WIRE-FORMATS states. Needs an external trusted digest. |
| Semantics lost in transit (times swapped, attribution moved) | every mutant is distinct on the wire, so a receiver that reads the fields cannot confuse them. A model can still confuse them (round 3: renamed keys, 94 to 154 time errors). |

## Draft decision (needs Nano; rests on rounds 1 to 3 only)
**Is a universal semantic contract justified against conventional approaches?** Proposed answer: **yes as
a validated interchange and storage schema, no as a model-facing wire format.**
- For: two independent implementations agree byte for byte on JSON and CSR/1; strict validation, three
  separate times, provenance and conflicts survive every mutant; the JSON form matches a plain report on
  the models tested (99.6% against 99.0%, round 3, neutral wording).
- Against: no measured model-side gain over a plain report; JSON costs about 1.75 times the input tokens
  (round 1); binary forms scored 0/60 and compact text lost 65 points (rounds 1, 2); message size is under
  10% of tokens (M03). The contract's value is checkability, not model comprehension.
- Not tested: a third model family, a fresh sender, unseen cases written without the scoring schema,
  latency, cost. Treat the "no model-side gain" claim as holding for two local models on 12 synthetic cases.

This is a recommendation, not an owner decision (AGENTS.md). Remaining live work, if Nano wants it:
one run with a third model family and cases authored independently of the schema, plus a cap.

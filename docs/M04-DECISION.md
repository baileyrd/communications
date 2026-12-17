# M04 interim decision: is universal semantics justified? (#797)

Draft for Nano's review. Written from existing evidence only; no experiment, implementation, model call,
new measurement or live setting. **#797 stays interim and open.** It builds on [M04-VALIDATION.md](M04-VALIDATION.md)
(PR #19), which holds the offline validation and its own draft decision; this file adds the model-facing
evidence from rounds 1 to 3 and keeps the same narrow conclusion.

## Conclusion
**As a model-facing interface, not justified on the evidence so far.** A shared semantic format has not
beaten conventional messaging on size, accuracy or tokens for the two models tested. Its demonstrated value
is checkability as a validated interchange and storage schema (see M04-VALIDATION).

| Question | Evidence | Result |
|---|---|---|
| Smaller? | [Expanded benchmark](RESULTS.md): all 240 case/context pairs | Semantic arms give larger complete requests than the conventional control, although CBOR/CSR payloads are smaller. |
| Cheaper in tokens? | [M03](M03-OPTIMIZATION.md) | Output tokens are about 80% of the total; perfect message compaction saves under 10%. |
| More accurate? | [Live pilot](LIVE-PILOT-RESULTS.md) | JSON equals plain text (both at the ceiling) at about 1.75x input tokens. CBOR and records score 0/30 per model. |
| Better handoff? | [Round 2](ROUND2-RESULTS.md) then [round 3](ROUND3-RESULTS.md) | Round 2's JSON lead (+33 points) did not hold up in round 3, which changed the answer-schema example and its instruction together, so the cause is not separated. With the neutral wording, well-formed answers only: report 99.0%, shaped JSON 99.6%. Counting every reply (malformed scored as wrong): report 93.6%, shaped JSON 86.2%. Compact loses either way. |

## Completed offline evidence (M04-VALIDATION, PR #19)
- Independent Rust and Python implementations agree byte for byte on JSON and CSR/1: 8 golden cases,
  113 rejected payloads, 16 meaning-changing mutants, 5 lenient JSON inputs.
- Unknown versions and framing revisions are refused, not migrated.
- Scoped offline failure and security fixtures (truncation, length lies, duplicates, size caps) are rejected by both.

## Not proven
- Generic CBOR interoperability: CBOR is Rust-only.
- Version migration: only refusal of unknown versions is tested.
- Broader security assurance: valid-to-valid corruption is undetectable without an external digest; the
  second implementation shares both spec texts and a model author.
- Model-family and cost generalization: two local models, 12 to 60 synthetic self-authored cases, no third
  family, no latency or cost. Screening signals, not statistics.
- #795 is incomplete and #796 is open.

## M05 (#856)
Its disposition is on the Board card. This document does not propose a change to it and edits no card.

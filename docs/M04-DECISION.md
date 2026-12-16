# M04 interim decision: is universal semantics justified? (#797)

Draft for Nano's review. Written from existing evidence only; no experiment, implementation, model call or new measurement.
The card asks for independent implementations, adversarial fidelity tests, version compatibility,
failure modes and security work as well. Those are **not done** (see "Not covered"), so this is an
interim conclusion, not a close of #797.

## Conclusion
**Not justified on the evidence so far.** A shared semantic format as a model-facing interface has
not beaten conventional messaging on size, accuracy or tokens, so adapters built on it (M05, #856)
have nothing measured to deliver.

| Question | Evidence | Result |
|---|---|---|
| Smaller? | [Expanded benchmark](RESULTS.md): all 240 case/context pairs | Semantic arms give larger complete requests than the conventional control, although CBOR/CSR payloads are smaller. |
| Cheaper in tokens? | [M03](M03-OPTIMIZATION.md) | Output tokens are about 80% of the total; perfect message compaction saves under 10%. |
| More accurate? | [Live pilot](LIVE-PILOT-RESULTS.md) | JSON equals plain text (both at the ceiling) at about 1.75x input tokens. CBOR and records score 0/30 per model. |
| Better handoff? | [Round 2](ROUND2-RESULTS.md) then [round 3](ROUND3-RESULTS.md) | Round 2's JSON lead (+33 points) did not hold up in round 3, which changed the answer-schema example and its instruction together, so the cause is not separated. With the neutral wording, well-formed answers only: report 99.0%, shaped JSON 99.6%. Counting every reply (malformed scored as wrong): report 93.6%, shaped JSON 86.2%. Compact loses either way. |

## What survives
- Typed encodings (CBOR, CSR/1) stay valid for storage and tool-to-tool exchange; they are not a model interface.
- The contract's provenance, time and uncertainty fields are worth keeping as a record discipline. The
  evidence shows no gain from a new wire format.
- Unclear key names hurt (round 3 `written_at`/`read_at`); any future format needs checked names.

## Not covered (needed before #797 can close)
- Independent implementations and a model family beyond `gpt-oss-120b` and `qwen3.6-35b-a3b`.
- Adversarial fidelity cases, version compatibility, failure modes and a security review.
- Latency, cost and cached tokens (never measured). 12 to 60 synthetic, self-authored cases; screening signals, not statistics.
- #795 is incomplete and #796 is open.

## Consequence for M05 (#856)
Its disposition is on the Board card. This document does not propose a change to it and edits no card.
Context: its dependencies are unmet, and its target interfaces (#842, #849) were closed as won't-do under B0.

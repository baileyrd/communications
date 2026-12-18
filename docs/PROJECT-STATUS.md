# Communications implementation checkpoint

2026-12-16: #796 round 4 (structured-output interface and gpt-oss reasoning effort, [plan](ROUND4.md)) was approved at up to 100 BaileyAi calls and is
reported run. Nano reports no improvement; the scored rows and ledger are not in this repo, so call count,
cap compliance and the decision rules are not established. See the outcome in [round 4](ROUND4.md). No further live calls without a new cap.
2026-12-16: #797 (M04) offline half: an independent Python codec (JSON, CSR/1) agrees with the Rust
probe on 8 positive, 113 negative and 16 semantic-mutant vectors; two spec gaps found; the decision is a draft for Nano.
See [M04 validation](M04-VALIDATION.md). No model call; a third model family needs a capped live run.

2026-12-16: [M04 interim decision](M04-DECISION.md) drafted from existing evidence (no experiment or model call), alongside the M04 validation above: not justified as a model-facing interface so far (the validated JSON/CSR/1 interchange and storage result stands); #797 not closed; M05's disposition stays on its card.

2026-12-15: #796 (M03) offline review: the [cost profile](M03-PROFILE.md) and [optimization review](M03-OPTIMIZATION.md)
find output tokens about 80% of the total and no size bottleneck; live candidates go to round 3 under #795. No model call.

2026-12-15: round 2 of #795 (real sender-to-receiver handoff) ran on BaileyAi, 168/168 calls; see
[round 2 results](ROUND2-RESULTS.md) and the [plan](ROUND2.md). JSON beat prose; compact did not beat
JSON. #795 stays incomplete. JSON's lead was later traced to one field and one receiver;
[round 3](ROUND3-RESULTS.md) (144/144 calls) confirmed the answer-schema example caused it, and found no
JSON advantage over a plain report once that is removed.

2026-12-14: the bounded #795 live pilot ran on BaileyAi (150/150 calls); see
[live pilot results](LIVE-PILOT-RESULTS.md). #795 stays incomplete: three cases, no
sender-to-receiver handoff. The 2026-11-07 notes below, including "zero model calls",
describe the state before this run.

2026-11-07: #790–#794 verified Done by coordinator. Refreshed main is
`bcac61c82540c2a7f18d584ebad85ffde869f4e4` (merged PR #6), tree
`79d69d9caf20abe4a71b9568b6f50d8e44c3c2d2`. The historical #794 pending-review
checkpoint is superseded. Issue #1 stays open: real-model understanding and
interoperability remain untested. Mill Board governs scope/dependencies/progress.

#795 worker branch: `codex/m02-795-expanded-benchmark`; independent Communications
checkout, mounted Rusty Mill untouched. Cloud execution/thread
`01a1b791-6fe5-73f9-bcf7-222032e5203a`, initial turn
`01a1b791-7959-74b0-b038-4526c45e51fc`. Actual ids/progress are in board comments.
No claim-store retry, actor impersonation or invented orchestration ids.

Delivered for draft review: the original six cases plus 54 distinct authored
synthetic designs (134 facts/120 questions); separate expanded suite/CLI, all
four existing transports and four offline contexts, explicit fifth unsupported
native capability; extended seeded serial fresh-process pilot; per-cell variability,
lossless normalized evidence, input/output/case manifests and independent audits.
See [expanded scope/design/acceptance](EXPANDED-BENCHMARK.md),
[measured results](RESULTS.md), [validation](results/expanded-validation.log).
Original six fixtures and all smoke/golden/pilot evidence remain unchanged;
original 42 integration tests and three Python regressions are retained. Three
new Rust tests and five Python regressions cover scaling, selection, capabilities,
all expanded round trips, import compatibility, statistics/export/failure counts.

Runtime metadata has no configured secrets/endpoint variables/outbound identities.
No authorized benchmark endpoint or real model pair was established; zero model
calls and no imported model evidence. Actual semantic accuracy, tokens/cost,
model/end-to-end latency, CPU/RSS and assertion efficiency remain null. No live
MCP session, model exchange or retrieval experiment ran. Model-native unsupported.
Full cross-model and live-interface acceptance for #795 is explicitly incomplete.
Needed: authorized documented endpoint, two compatible exact model revisions,
bounded call/budget/data-sharing permission and genuine run evidence. Vector
board addition remains excluded pending verified owner scope; no architecture or
semantic authority replacement. No #796 optimization, optional Protobuf, license,
publication, deployment or Rusty Mill dependency work. Durable dispatch #798
remains separate and unproven.

Next: reconcile this existing execution/branch/draft PR, exact head/tree and CI.
Do not duplicate or restart. Independent exact-head review and CI plus unresolved
acceptance assessment remain coordinator gates. Worker must not approve, merge,
mark #795 Done, close Issue #1 or launch downstream work. Corrections stay here.

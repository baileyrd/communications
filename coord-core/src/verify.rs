//! Judges a strategy's replicas against the oracle under hostile delivery:
//! per-replica shuffled order plus duplicates. Delivery faults beyond order/duplication
//! (loss, partitions, latency) belong to the simulator, not this crate.
use crate::oracle::expected;
use crate::workload::Rng;
use crate::{StampedOp, State};

/// What a strategy's replica must expose to be verified.
pub trait Replica {
    fn apply(&mut self, op: &StampedOp);
    fn state(&self) -> State;
}

/// Delivers every op to `replicas` fresh replicas (shuffled, ~25% duplicated), then compares
/// each with the oracle. `Err` names the first diverging replica and task.
pub fn check<R: Replica>(
    make: impl Fn() -> R,
    ops: &[StampedOp],
    replicas: usize,
    seed: u64,
) -> Result<(), String> {
    let want = expected(ops);
    let mut rng = Rng::new(seed);
    for n in 0..replicas {
        let mut order: Vec<&StampedOp> = ops.iter().collect();
        for i in (1..order.len()).rev() {
            order.swap(i, rng.below(i as u64 + 1) as usize);
        }
        let mut r = make();
        for o in order {
            r.apply(o);
            if rng.below(4) == 0 {
                r.apply(o);
            }
        }
        let got = r.state();
        if got != want {
            let id = want
                .keys()
                .chain(got.keys())
                .find(|id| want.get(id) != got.get(id));
            return Err(format!(
                "replica {n} diverges from oracle at task {id:?}: want {:?}, got {:?}",
                id.and_then(|i| want.get(i)),
                id.and_then(|i| got.get(i))
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::workload::{generate, Params};
    use crate::{Op, Stamp, Task, TaskId};
    use std::collections::BTreeMap;

    #[derive(Clone, Copy, PartialEq)]
    enum Flaw {
        None,
        IgnoreRemove,
        ArrivalOrderTitle,
        ResurrectOnLateOp,
        DropComplete,
    }

    #[derive(Default, Clone)]
    struct Rec {
        added: bool,
        removed: bool,
        done: bool,
        title: Option<(Stamp, String)>,
    }

    /// Incremental, per-op reference (the oracle is batch): the known-good control.
    struct Ref {
        flaw: Flaw,
        recs: BTreeMap<TaskId, Rec>,
    }

    impl Ref {
        fn new(flaw: Flaw) -> Self {
            Ref {
                flaw,
                recs: BTreeMap::new(),
            }
        }
    }

    impl Replica for Ref {
        fn apply(&mut self, o: &StampedOp) {
            let flaw = self.flaw;
            let rec = self.recs.entry(o.op.id()).or_default();
            match &o.op {
                Op::Add { title, .. } | Op::Edit { title, .. } => {
                    if matches!(o.op, Op::Add { .. }) {
                        rec.added = true;
                    }
                    let take = flaw == Flaw::ArrivalOrderTitle
                        || rec.title.as_ref().is_none_or(|(s, _)| o.stamp > *s);
                    if take {
                        rec.title = Some((o.stamp, title.clone()));
                    }
                    if flaw == Flaw::ResurrectOnLateOp {
                        rec.removed = false;
                        rec.added = true;
                    }
                }
                Op::Complete { .. } if flaw != Flaw::DropComplete => rec.done = true,
                Op::Complete { .. } => {}
                Op::Remove { .. } if flaw != Flaw::IgnoreRemove => rec.removed = true,
                Op::Remove { .. } => {}
            }
        }
        fn state(&self) -> State {
            self.recs
                .iter()
                .filter(|(_, r)| r.added && !r.removed)
                .map(|(id, r)| {
                    (
                        *id,
                        Task {
                            title: r.title.clone().map(|t| t.1).unwrap_or_default(),
                            done: r.done,
                        },
                    )
                })
                .collect()
        }
    }

    fn params(seed: u64) -> Params {
        Params {
            seed,
            replicas: 3,
            ops: 300,
            conflict_pct: 60,
        }
    }

    #[test]
    fn known_good_reference_passes_every_seed() {
        for seed in 0..50 {
            check(|| Ref::new(Flaw::None), &generate(&params(seed)), 3, seed).unwrap();
        }
    }

    #[test]
    fn every_broken_strategy_is_rejected() {
        for flaw in [
            Flaw::IgnoreRemove,
            Flaw::ArrivalOrderTitle,
            Flaw::ResurrectOnLateOp,
            Flaw::DropComplete,
        ] {
            let caught = (0..50)
                .filter(|s| check(|| Ref::new(flaw), &generate(&params(*s)), 3, *s).is_err())
                .count();
            assert!(
                caught >= 45,
                "oracle missed a broken strategy: caught {caught}/50"
            );
        }
    }

    #[test]
    fn divergence_message_names_replica_and_task() {
        let e = check(|| Ref::new(Flaw::IgnoreRemove), &generate(&params(1)), 3, 1).unwrap_err();
        assert!(e.contains("replica 0") && e.contains("task"), "{e}");
    }
}

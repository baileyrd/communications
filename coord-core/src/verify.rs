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
    crate::oracle::validate(ops)?;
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
        DropSetCompleted,
        /// `done` sticks once set, as in the first slice's monotonic flag.
        MonotonicDone,
        EraseAll,
        /// Skips the op with the highest stamp, which only the test harness knows.
        OmitFinalUpdate(Stamp),
    }

    #[derive(Default, Clone)]
    struct Rec {
        added: bool,
        removed: bool,
        done: Option<(Stamp, bool)>,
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

    fn newer<T>(slot: &mut Option<(Stamp, T)>, stamp: Stamp, v: T, always: bool) {
        if always || slot.as_ref().is_none_or(|(s, _)| stamp > *s) {
            *slot = Some((stamp, v));
        }
    }

    impl Replica for Ref {
        fn apply(&mut self, o: &StampedOp) {
            let flaw = self.flaw;
            if flaw == Flaw::OmitFinalUpdate(o.stamp) {
                return;
            }
            let rec = self.recs.entry(o.op.id()).or_default();
            match &o.op {
                Op::Add { title, .. } | Op::Edit { title, .. } => {
                    if let Op::Add { .. } = o.op {
                        rec.added = true;
                        newer(&mut rec.done, o.stamp, false, false);
                    }
                    newer(
                        &mut rec.title,
                        o.stamp,
                        title.clone(),
                        flaw == Flaw::ArrivalOrderTitle,
                    );
                    if flaw == Flaw::ResurrectOnLateOp {
                        rec.removed = false;
                        rec.added = true;
                    }
                }
                Op::SetCompleted { done, .. } => match flaw {
                    Flaw::DropSetCompleted => {}
                    Flaw::MonotonicDone => {
                        let on = *done || rec.done.is_some_and(|d| d.1);
                        newer(&mut rec.done, o.stamp, on, true);
                    }
                    _ => newer(&mut rec.done, o.stamp, *done, false),
                },
                Op::Remove { .. } if flaw != Flaw::IgnoreRemove => rec.removed = true,
                Op::Remove { .. } => {}
            }
        }
        fn state(&self) -> State {
            if self.flaw == Flaw::EraseAll {
                return State::new();
            }
            self.recs
                .iter()
                .filter(|(_, r)| r.added && !r.removed)
                .map(|(id, r)| {
                    (
                        *id,
                        Task {
                            title: r.title.clone().map(|t| t.1).unwrap_or_default(),
                            done: r.done.is_some_and(|d| d.1),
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
            stale_pct: 40,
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
            Flaw::DropSetCompleted,
            Flaw::MonotonicDone,
            Flaw::EraseAll,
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
    fn omitting_the_final_update_is_caught_when_it_is_visible() {
        // The last op only changes state if it is a winning write or a remove; count those seeds.
        let (mut visible, mut caught) = (0, 0);
        for seed in 0..50 {
            let ops = generate(&params(seed));
            let last = ops.last().unwrap();
            let l = crate::oracle::ledger(&ops);
            let flaw = Flaw::OmitFinalUpdate(last.stamp);
            let err = check(|| Ref::new(flaw), &ops, 3, seed).is_err();
            if l[&last.stamp] == crate::Outcome::Visible && !matches!(last.op, Op::Add { .. }) {
                visible += 1;
                caught += err as u32;
            }
        }
        assert!(visible > 10, "too few visible final ops: {visible}");
        assert!(caught >= visible - 3, "caught {caught}/{visible}");
    }

    #[test]
    fn divergence_message_names_replica_and_task() {
        let e = check(|| Ref::new(Flaw::IgnoreRemove), &generate(&params(1)), 3, 1).unwrap_err();
        assert!(e.contains("replica 0") && e.contains("task"), "{e}");
    }
}

//! Expected final state and per-op outcomes from the operation set alone, never from a strategy's
//! output. Order- and duplicate-insensitive by construction.
use crate::{Op, Outcome, Stamp, StampedOp, State, Task, TaskId};
use std::collections::{BTreeMap, BTreeSet};

type ByStamp<'a> = BTreeMap<Stamp, &'a StampedOp>;

/// Unique ops by stamp: a duplicate delivery is the same op.
fn dedupe(ops: &[StampedOp]) -> ByStamp<'_> {
    ops.iter().map(|o| (o.stamp, o)).collect()
}

fn membership(by: &ByStamp) -> (BTreeSet<TaskId>, BTreeSet<TaskId>) {
    let (mut added, mut removed) = (BTreeSet::new(), BTreeSet::new());
    for o in by.values() {
        match o.op {
            Op::Add { id, .. } => added.insert(id),
            Op::Remove { id } => removed.insert(id),
            _ => false,
        };
    }
    (added, removed)
}

/// Winning write per task and field: the highest stamp among `Add` and the field's writes.
struct Winners<'a> {
    title: BTreeMap<TaskId, (Stamp, &'a str)>,
    done: BTreeMap<TaskId, (Stamp, bool)>,
}

fn winners<'a>(by: &ByStamp<'a>, added: &BTreeSet<TaskId>) -> Winners<'a> {
    let mut w = Winners {
        title: BTreeMap::new(),
        done: BTreeMap::new(),
    };
    // Ascending stamp order: the last insert per key is the highest stamp.
    for o in by.values().filter(|o| added.contains(&o.op.id())) {
        match &o.op {
            Op::Add { id, title } => {
                w.title.insert(*id, (o.stamp, title));
                w.done.insert(*id, (o.stamp, false));
            }
            Op::Edit { id, title } => {
                w.title.insert(*id, (o.stamp, title));
            }
            Op::SetCompleted { id, done } => {
                w.done.insert(*id, (o.stamp, *done));
            }
            Op::Remove { .. } => {}
        }
    }
    w
}

pub fn expected(ops: &[StampedOp]) -> State {
    let by = dedupe(ops);
    let (added, removed) = membership(&by);
    let w = winners(&by, &added);
    added
        .difference(&removed)
        .map(|id| {
            (
                *id,
                Task {
                    title: w.title[id].1.to_string(),
                    done: w.done[id].1,
                },
            )
        })
        .collect()
}

/// Every op reachable through `deps` from `from`.
fn ancestors(by: &ByStamp, from: Stamp) -> BTreeSet<Stamp> {
    let (mut seen, mut stack) = (BTreeSet::new(), vec![from]);
    while let Some(s) = stack.pop() {
        for d in by.get(&s).map(|o| o.deps.as_slice()).unwrap_or(&[]) {
            if seen.insert(*d) {
                stack.push(*d);
            }
        }
    }
    seen
}

/// Classifies every accepted op. Keyed by stamp, so duplicates collapse.
pub fn ledger(ops: &[StampedOp]) -> BTreeMap<Stamp, Outcome> {
    let by = dedupe(ops);
    let (added, removed) = membership(&by);
    let w = winners(&by, &added);
    let field = |id: &TaskId, stamp: Stamp, win: Option<Stamp>| {
        if !added.contains(id) {
            return Outcome::Rejected;
        }
        if removed.contains(id) {
            return Outcome::Retired;
        }
        match win {
            Some(win) if win == stamp => Outcome::Visible,
            Some(win) if ancestors(&by, win).contains(&stamp) => Outcome::Superseded,
            _ => Outcome::ConcurrentLoser,
        }
    };
    by.iter()
        .map(|(stamp, o)| {
            let out = match &o.op {
                Op::Add { id, .. } if removed.contains(id) => Outcome::Retired,
                Op::Add { .. } => Outcome::Visible,
                Op::Remove { id } if added.contains(id) => Outcome::Visible,
                Op::Remove { .. } => Outcome::Rejected,
                Op::Edit { id, .. } => field(id, *stamp, w.title.get(id).map(|t| t.0)),
                Op::SetCompleted { id, .. } => field(id, *stamp, w.done.get(id).map(|d| d.0)),
            };
            (*stamp, out)
        })
        .collect()
}

/// Rejects a trace that cannot be real: one stamp carrying two different ops, or dependencies
/// that are unknown, on another task, not lower-stamped, not transitively closed, or missing the
/// writer's own earlier ops on the task (a writer observes its own writes). Identical duplicate
/// deliveries are fine.
pub fn validate(ops: &[StampedOp]) -> Result<(), String> {
    let mut by = ByStamp::new();
    for o in ops {
        if by.insert(o.stamp, o).is_some_and(|prev| prev != o) {
            return Err(format!("stamp {:?} carries conflicting ops", o.stamp));
        }
    }
    for o in by.values() {
        let deps: BTreeSet<Stamp> = o.deps.iter().copied().collect();
        for d in &o.deps {
            let Some(dep) = by.get(d) else {
                return Err(format!("op {:?} depends on unknown {d:?}", o.stamp));
            };
            if dep.op.id() != o.op.id() || *d >= o.stamp {
                return Err(format!("op {:?} has invalid dependency {d:?}", o.stamp));
            }
            if let Some(m) = dep.deps.iter().find(|m| !deps.contains(m)) {
                return Err(format!(
                    "op {:?} omits {m:?}, a dependency of {d:?}",
                    o.stamp
                ));
            }
        }
        let own_missing = by.values().find(|p| {
            p.stamp < o.stamp
                && p.stamp.replica == o.stamp.replica
                && p.op.id() == o.op.id()
                && !deps.contains(&p.stamp)
        });
        if let Some(p) = own_missing {
            return Err(format!(
                "op {:?} omits its writer's earlier op {:?}",
                o.stamp, p.stamp
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sr(t: u64, replica: u8) -> Stamp {
        Stamp {
            time: t,
            replica,
            seq: t as u32,
        }
    }
    fn s(t: u64) -> Stamp {
        sr(t, 0)
    }
    fn op(t: u64, op: Op) -> StampedOp {
        StampedOp {
            stamp: s(t),
            op,
            deps: vec![],
        }
    }
    fn after(t: u64, deps: &[u64], op: Op) -> StampedOp {
        StampedOp {
            stamp: s(t),
            op,
            deps: deps.iter().map(|d| s(*d)).collect(),
        }
    }
    fn add(id: TaskId, t: &str) -> Op {
        Op::Add {
            id,
            title: t.into(),
        }
    }
    fn edit(id: TaskId, t: &str) -> Op {
        Op::Edit {
            id,
            title: t.into(),
        }
    }

    #[test]
    fn highest_stamp_wins_regardless_of_order() {
        let a = [op(1, add(1, "a")), op(3, edit(1, "c")), op(2, edit(1, "b"))];
        let mut r = a.clone();
        r.reverse();
        assert_eq!(expected(&a), expected(&r));
        assert_eq!(expected(&a)[&1].title, "c");
    }

    #[test]
    fn remove_is_permanent_and_edit_without_add_is_rejected() {
        let ops = [
            op(1, add(1, "a")),
            op(2, Op::Remove { id: 1 }),
            op(3, edit(1, "z")),
            op(4, edit(9, "x")),
        ];
        assert!(expected(&ops).is_empty());
        let l = ledger(&ops);
        assert_eq!(l[&s(1)], Outcome::Retired);
        assert_eq!(l[&s(2)], Outcome::Visible);
        assert_eq!(l[&s(3)], Outcome::Retired);
        assert_eq!(l[&s(4)], Outcome::Rejected);
    }

    #[test]
    fn done_is_a_register_not_a_monotonic_flag() {
        let ops = [
            op(1, add(1, "a")),
            after(2, &[1], Op::SetCompleted { id: 1, done: true }),
            after(3, &[1, 2], Op::SetCompleted { id: 1, done: false }),
            after(4, &[1, 2, 3], Op::SetCompleted { id: 1, done: true }),
            after(5, &[1, 2, 3, 4], Op::SetCompleted { id: 1, done: false }),
        ];
        assert!(!expected(&ops)[&1].done);
        let dup: Vec<_> = ops.iter().chain(ops.iter()).cloned().collect();
        assert_eq!(expected(&ops), expected(&dup));
    }

    #[test]
    fn ledger_separates_causal_supersession_from_concurrent_loss() {
        let mut ops = vec![
            op(1, add(1, "a")),
            after(2, &[1], edit(1, "b")),
            after(3, &[1, 2], edit(1, "c")),
            after(4, &[1, 2, 3], edit(1, "d")),
        ];
        let l = ledger(&ops);
        assert_eq!(l[&s(1)], Outcome::Visible);
        assert_eq!(l[&s(2)], Outcome::Superseded);
        assert_eq!(l[&s(3)], Outcome::Superseded);
        assert_eq!(l[&s(4)], Outcome::Visible);
        // A write whose origin never saw 2 to 4 wins on stamp; those three lose concurrently.
        let mut other = after(5, &[1], edit(1, "e"));
        other.stamp = sr(5, 1); // a second writer who never saw 2 to 4
        ops.push(other);
        validate(&ops).unwrap();
        let l = ledger(&ops);
        assert_eq!(expected(&ops)[&1].title, "e");
        assert_eq!(l[&sr(5, 1)], Outcome::Visible);
        for t in 2..=4 {
            assert_eq!(l[&s(t)], Outcome::ConcurrentLoser);
        }
        assert_eq!(l.len(), ops.len());
    }

    #[test]
    fn validate_rejects_impossible_dependencies() {
        let ok = [op(1, add(1, "a")), after(2, &[1], edit(1, "b"))];
        assert!(validate(&ok).is_ok());
        let unknown = [op(2, edit(1, "b")), after(3, &[9], edit(1, "c"))];
        assert!(validate(&unknown).is_err());
        let forward = [after(1, &[2], add(1, "a")), op(2, edit(1, "b"))];
        assert!(validate(&forward).is_err());
        let other_task = [
            op(1, add(1, "a")),
            op(2, add(2, "b")),
            after(3, &[2], edit(1, "c")),
        ];
        assert!(validate(&other_task).is_err());
    }

    #[test]
    fn validate_rejects_conflicting_stamps_but_allows_identical_duplicates() {
        let a = op(1, add(1, "a"));
        let clash = op(1, Op::Remove { id: 1 });
        assert!(validate(&[a.clone(), clash.clone()]).is_err());
        assert!(validate(&[clash, a.clone()]).is_err());
        assert!(validate(&[a.clone(), a]).is_ok());
    }

    #[test]
    fn validate_requires_own_writes_and_closed_dependencies() {
        let own_omitted = [
            op(1, add(1, "a")),
            after(2, &[1], edit(1, "b")),
            after(3, &[1], edit(1, "c")), // same writer, omits its own op 2
        ];
        assert!(validate(&own_omitted).is_err());
        let mut by_two = after(3, &[2], edit(1, "c")); // other writer sees 2 but not its dep 1
        by_two.stamp = sr(3, 1);
        let open = [op(1, add(1, "a")), after(2, &[1], edit(1, "b")), by_two];
        assert!(validate(&open).is_err());
    }
}

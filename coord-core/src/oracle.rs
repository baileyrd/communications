//! Expected final state from the operation set alone, never from a strategy's output.
//! Order- and duplicate-insensitive by construction.
use crate::{Op, StampedOp, State, Task, TaskId};
use std::collections::{BTreeMap, BTreeSet};

pub fn expected(ops: &[StampedOp]) -> State {
    let mut added = BTreeSet::new();
    let mut removed = BTreeSet::new();
    let mut done = BTreeSet::new();
    let mut titles: BTreeMap<TaskId, (crate::Stamp, &str)> = BTreeMap::new();
    for o in ops {
        match &o.op {
            Op::Add { id, title } | Op::Edit { id, title } => {
                if matches!(o.op, Op::Add { .. }) {
                    added.insert(*id);
                }
                let wins = titles.get(id).is_none_or(|(s, _)| o.stamp > *s);
                if wins {
                    titles.insert(*id, (o.stamp, title));
                }
            }
            Op::Complete { id } => {
                done.insert(*id);
            }
            Op::Remove { id } => {
                removed.insert(*id);
            }
        }
    }
    added
        .difference(&removed)
        .map(|id| {
            (
                *id,
                Task {
                    title: titles[id].1.to_string(),
                    done: done.contains(id),
                },
            )
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Stamp;

    fn s(t: u64) -> Stamp {
        Stamp {
            time: t,
            replica: 0,
            seq: t as u32,
        }
    }
    fn op(t: u64, op: Op) -> StampedOp {
        StampedOp { stamp: s(t), op }
    }
    fn add(id: TaskId, t: &str) -> Op {
        Op::Add {
            id,
            title: t.into(),
        }
    }

    #[test]
    fn highest_stamp_wins_regardless_of_order() {
        let a = [
            op(1, add(1, "a")),
            op(
                3,
                Op::Edit {
                    id: 1,
                    title: "c".into(),
                },
            ),
            op(
                2,
                Op::Edit {
                    id: 1,
                    title: "b".into(),
                },
            ),
        ];
        let mut r = a.clone();
        r.reverse();
        assert_eq!(expected(&a), expected(&r));
        assert_eq!(expected(&a)[&1].title, "c");
    }

    #[test]
    fn remove_is_permanent_and_edit_without_add_is_ignored() {
        let ops = [
            op(1, add(1, "a")),
            op(2, Op::Remove { id: 1 }),
            op(
                3,
                Op::Edit {
                    id: 1,
                    title: "z".into(),
                },
            ),
            op(
                4,
                Op::Edit {
                    id: 9,
                    title: "x".into(),
                },
            ),
        ];
        assert!(expected(&ops).is_empty());
    }

    #[test]
    fn complete_is_monotonic_and_duplicates_are_idempotent() {
        let ops = [
            op(1, add(1, "a")),
            op(2, Op::Complete { id: 1 }),
            op(2, Op::Complete { id: 1 }),
        ];
        assert!(expected(&ops)[&1].done);
        assert_eq!(expected(&ops).len(), 1);
    }
}

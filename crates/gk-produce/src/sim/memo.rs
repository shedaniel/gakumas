//! One namespace per terminal seed. Worker threads are scoped to one request,
//! so library definitions and the optional policy model stay immutable.
use super::*;
use gk_exam::{CardId, DeckEvalRow, PoolVocabMap};
use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

pub(crate) struct Table<T>(Mutex<HashMap<String, Arc<OnceLock<T>>>>);
impl<T> Default for Table<T> {
    fn default() -> Self {
        Self(Mutex::default())
    }
}
impl<T> Table<T> {
    pub(super) fn slot(&self, key: String) -> Arc<OnceLock<T>> {
        self.0.lock().unwrap().entry(key).or_default().clone()
    }
}

#[derive(Default)]
pub(crate) struct Memo {
    pub(super) roots: Table<Result<(i32, bool), ProduceError>>,
    pub(super) prepared: Table<Arc<battle_pool::Prepared>>,
    pub(super) battles: Table<((i64, i32, i32), Vec<String>)>,
    rows: Table<DeckEvalRow>,
    pools: Mutex<HashMap<String, Arc<Compiled>>>,
}

thread_local! {
    static ACTIVE: std::cell::RefCell<Option<Arc<Memo>>> = const { std::cell::RefCell::new(None) };
}

pub(super) fn enter<T>(memo: Arc<Memo>, run: impl FnOnce() -> T) -> T {
    ACTIVE.set(Some(memo));
    let result = run();
    ACTIVE.set(None);
    result
}

pub(crate) fn active() -> Option<Arc<Memo>> {
    ACTIVE.with_borrow(Clone::clone)
}

pub(crate) struct Compiled {
    pub pool: Arc<CardPool>,
    pub map: Option<PoolVocabMap>,
    exceptions: Vec<CardId>,
    id: usize,
}

pub(crate) fn prepare(
    memo: Option<&Memo>,
    decks: &[Vec<Card>],
    lib: &BTreeMap<String, Card>,
    custom: &BTreeMap<String, Card>,
    model: Option<&DistillModel>,
) -> (Arc<Compiled>, Vec<CardId>) {
    if let Some(memo) = memo {
        return memo.compile(decks, lib, custom, model);
    }
    let all: Vec<_> = decks.iter().flatten().cloned().collect();
    let (pool, ids) = CardPool::build(&all, lib);
    let map = model.map(|m| m.map_pool(&pool));
    (
        Arc::new(Compiled {
            pool: Arc::new(pool),
            map,
            exceptions: Vec::new(),
            id: 0,
        }),
        ids,
    )
}

impl Memo {
    // CardPool::build inserts library cards first. Preserve every exceptional
    // occurrence in batch order, including the special slot-zero sleepy card.
    pub(crate) fn compile(
        &self,
        decks: &[Vec<Card>],
        lib: &BTreeMap<String, Card>,
        custom: &BTreeMap<String, Card>,
        model: Option<&DistillModel>,
    ) -> (Arc<Compiled>, Vec<CardId>) {
        let exceptional = |c: &Card| c.name == "眠気" || lib.get(&c.name) != Some(c);
        let exceptions: Vec<_> = decks
            .iter()
            .flatten()
            .filter(|c| exceptional(c))
            .cloned()
            .collect();
        let key = format!("{:?}", (model.is_some(), custom, &exceptions));
        let compiled = {
            let mut pools = self.pools.lock().unwrap();
            let id = pools.len();
            pools
                .entry(key)
                .or_insert_with(|| {
                    let (pool, exceptions) = CardPool::build(&exceptions, lib);
                    let map = model.map(|m| m.map_pool(&pool));
                    Arc::new(Compiled {
                        pool: Arc::new(pool),
                        map,
                        exceptions,
                        id,
                    })
                })
                .clone()
        };
        let mut extra = compiled.exceptions.iter();
        let ids = decks
            .iter()
            .flatten()
            .map(|c| {
                if exceptional(c) {
                    *extra.next().unwrap()
                } else {
                    compiled.pool.id_by_name(&c.name).unwrap()
                }
            })
            .collect();
        (compiled, ids)
    }

    pub(crate) fn row(
        &self,
        compiled: &Compiled,
        ids: &[CardId],
        stage: &StageSetup,
        drinks: &[Option<Arc<Drink>>],
        lesson: (bool, Option<i64>, Option<i64>),
        seed: u64,
        deals: usize,
        run: impl FnOnce() -> DeckEvalRow,
    ) -> DeckEvalRow {
        let key = format!(
            "{:?}",
            (compiled.id, ids, stage, drinks, lesson, seed, deals)
        );
        self.rows.slot(key).get_or_init(run).clone()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compiled_batch_matches_full_build_and_reuses_only_equal_exceptions() {
        let Some(env) = offer_tests::load_env() else {
            return;
        };
        let memo = Memo::default();
        let card = env.cards["視線の基本"].clone();
        let mut edited = card.clone();
        edited.cost += 1;
        let decks = vec![
            vec![card.clone(), edited.clone()],
            vec![env.cards["眠気"].clone(), edited],
        ];
        let all: Vec<_> = decks.iter().flatten().cloned().collect();
        let (pool, expected) = CardPool::build(&all, &env.cards);
        let (first, ids) = memo.compile(&decks, &env.cards, &BTreeMap::new(), None);
        assert_eq!(expected, ids);
        assert_eq!(pool.cards(), first.pool.cards());
        let mut other = decks.clone();
        other[0].push(card);
        let (second, _) = memo.compile(&other, &env.cards, &BTreeMap::new(), None);
        assert!(Arc::ptr_eq(&first, &second));
        other[0][1].cost += 1;
        let (third, _) = memo.compile(&other, &env.cards, &BTreeMap::new(), None);
        assert!(!Arc::ptr_eq(&first, &third));
    }

    #[test]
    fn concurrent_hits_compute_once() {
        let table = Table::default();
        let count = std::sync::atomic::AtomicUsize::new(0);
        std::thread::scope(|scope| {
            for _ in 0..12 {
                scope.spawn(|| {
                    let slot = table.slot("same".into());
                    assert_eq!(
                        *slot.get_or_init(
                            || count.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
                        ),
                        0
                    );
                });
            }
        });
        assert_eq!(count.into_inner(), 1);
    }
}

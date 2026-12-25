//! Frozen student transfer check on the second archived Agitato final.
use super::*;

pub(super) fn run(weights: &str) {
    let student = Student::load(weights);
    let data = PathBuf::from(env::var_os("GK_DATA").unwrap_or_else(|| "data".into()));
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let model = DistillModel::load(data.join("models/q_v2.npz")).unwrap();
    assert!(model.is_qmode());
    let (spec, arms, seeds): (ProduceStageSpec, Vec<Vec<String>>, Vec<u64>) =
        serde_json::from_reader(std::io::stdin()).unwrap();
    let stage = normalize_stage_spec(&spec, Some(&game.master)).unwrap();
    assert_eq!(stage.setup.turn_types, spec.turns);
    assert_eq!(stage.custom_instances.len(), 2);
    let drinks: Vec<_> = stage
        .drinks
        .iter()
        .map(|d| game.drinks[d].clone())
        .collect();
    assert_eq!(drinks.len(), 2);
    for seed in seeds {
        for (arm, deck) in arms.iter().enumerate() {
            let cards = stage.resolve_deck(deck, &game.cards).unwrap();
            assert_eq!(cards.len(), 26);
            assert!(cards
                .iter()
                .enumerate()
                .all(|(i, c)| { (c != &game.cards[&c.name]) == matches!(i, 13 | 20) }));
            let (pool, ids) = CardPool::build(&cards, &game.cards);
            let pool = Arc::new(pool);
            let fresh = || {
                let (mut s, deal) = build_keyed_state(pool.clone(), &ids, &stage.setup, seed, true);
                s.set_drinks(&drinks);
                assert_eq!(
                    (s.stamina, s.focus, s.good, s.pct_sum(&PctKind::ScoreBoost)),
                    (36, 8, 0, 15.)
                );
                s.set_utility(Some(battle_utility_for_week(
                    18, 18, 10, false, 36, 36, 0, 0, None,
                )));
                (s, deal)
            };
            let (s, deal) = fresh();
            let mut proxy = Proxy {
                model: &model,
                map: model.map_pool(&s.pool),
                scratch: DistillScratch::new(&model),
                child: s.clone(),
            };
            // All predictions are frozen before requesting the search outcomes.
            let (q, qdeal) = fresh();
            let base = greedy(q, qdeal, seed, &mut proxy, None);
            let (m, mdeal) = fresh();
            let predicted = greedy(m, mdeal, seed, &mut proxy, Some(&student));
            let mut target = teach(s, deal, seed, &mut proxy);
            target["seed"] = json!(seed);
            target["arm"] = json!(arm);
            target["q"] = base["score"].clone();
            target["student"] = predicted["score"].clone();
            println!("{target}");
        }
    }
}

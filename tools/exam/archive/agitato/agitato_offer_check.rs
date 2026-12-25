//! Fixed-deck comparison of the actual fast card evaluator and searched finals.
use gk_exam::{
    build_keyed_state, evaluate, legal_actions, shuffle_pile, step, CardPool, DistillModel,
    ExamRng, ForcedChoice, KeyedRng, OptionKey, PctKind, Rng, SearchConfig, State,
};
use gk_produce::{
    pick::{
        battle_utility_for_week, eval_deck, normalize_stage_spec, rank_cards, ProduceStageSpec,
        RolloutOptions,
    },
    sim::ProduceSimEnv,
};
use serde_json::json;
use std::{env, path::PathBuf, sync::Arc};

fn race(mut s: State, mut deal: KeyedRng, seed: u64, model: &DistillModel) -> i64 {
    assert_eq!(
        (s.stamina, s.focus, s.pct_sum(&PctKind::ScoreBoost)),
        (45, 13, 15.)
    );
    s.set_utility(Some(battle_utility_for_week(
        18, 18, 10, false, 45, 45, 0, 0, None,
    )));
    let mut hide = Rng::seed_from_u64(seed ^ 0x686964655f736565);
    let mut search = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
    for _ in 0..100 {
        let acts = legal_actions(&s);
        let action = if acts.len() == 1 {
            acts[0]
        } else {
            let mut view = s.clone();
            shuffle_pile(&mut view, &mut hide);
            let cfg = SearchConfig {
                budget_s: 0.,
                max_rollouts: Some(128),
                workers: 1,
                seed: search.next_u64(),
                collect_traces: false,
                ..Default::default()
            };
            let result = evaluate(&view, &cfg, Some(model));
            let a = result.best_action;
            s.forced = result
                .best_choices(a)
                .iter()
                .map(|k| match k {
                    OptionKey::None => ForcedChoice::None,
                    _ => ForcedChoice::Exact(k.clone()),
                })
                .collect();
            a
        };
        assert!(acts.contains(&action));
        step(&mut s, action, &mut deal);
        s.forced.clear();
        if s.done {
            return s.score;
        }
    }
    panic!("unfinished final at seed {seed}")
}

fn main() {
    let data = PathBuf::from(env::var_os("GK_DATA").unwrap_or_else(|| "data".into()));
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let model = DistillModel::load(data.join("models/q_v2.npz")).unwrap();
    let (spec, offers): (ProduceStageSpec, Vec<Vec<String>>) =
        serde_json::from_reader(std::io::stdin()).unwrap();
    let args: Vec<_> = env::args().collect();
    let seed0 = args[1].parse::<u64>().unwrap();
    let n = args[2].parse::<usize>().unwrap();
    let opts = RolloutOptions {
        seed0,
        deals: n + 2048,
        workers: 1,
    };
    let master = Some(&game.master);
    let stage = normalize_stage_spec(&spec, master).unwrap();
    assert!(stage.setup.type_counts.is_none());
    assert_eq!(stage.setup.turn_types, spec.turns);
    let drinks: Vec<_> = stage
        .drinks
        .iter()
        .map(|d| game.drinks[d].clone())
        .collect();
    let mut decks = vec![spec.deck.clone()];
    for page in offers {
        let mut before = spec.clone();
        before.deck.retain(|name| name != &page[0]);
        assert_eq!(before.deck.len(), 24);
        for card in &page[1..] {
            let mut deck = before.deck.clone();
            deck.push(card.clone());
            decks.push(deck);
        }
        // Verify that the unadjusted score is really what the picker uses on this fixture.
        let rank = |opts| {
            rank_cards(
                &before,
                &page,
                false,
                &game.cards,
                &game.drinks,
                master,
                opts,
                Some(&model),
            )
            .unwrap()
        };
        let defaults = RolloutOptions::default();
        assert_eq!((defaults.seed0, defaults.deals), (5000, 32));
        let check = rank(RolloutOptions {
            seed0: seed0 + n as u64,
            ..defaults
        });
        println!("{}", json!({"ranking":check,"default":rank(defaults)}));
    }
    for deck in decks {
        let fast = eval_deck(
            &ProduceStageSpec {
                deck: deck.clone(),
                ..spec.clone()
            },
            &game.cards,
            &game.drinks,
            master,
            opts,
            Some(&model),
        )
        .unwrap();
        let cards: Vec<_> = deck.iter().map(|c| game.cards[c].clone()).collect();
        let (pool, ids) = CardPool::build(&cards, &game.cards);
        let pool = Arc::new(pool);
        let mut scores = Vec::new();
        for seed in seed0..seed0 + n as u64 {
            let (mut s, deal) = build_keyed_state(pool.clone(), &ids, &stage.setup, seed, true);
            s.set_drinks(&drinks);
            scores.push(race(s, deal, seed, &model));
        }
        println!("{}", json!({"fast":fast.scores,"race":scores}));
    }
}

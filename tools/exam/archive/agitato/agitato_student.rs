//! Offline teacher traces and independent greedy finals. No production policy changes.
use gk_exam::{
    apply, build_keyed_state, evaluate, legal_actions, shuffle_pile, step, Action, CardPool,
    DistillModel, DistillScratch, ExamRng, ForcedChoice, KeyedRng, OptionKey, PctKind,
    PoolVocabMap, Rng, SearchConfig, State,
};
use gk_produce::{
    pick::{battle_utility_for_week, normalize_stage_spec, ProduceStageSpec},
    sim::ProduceSimEnv,
};
use serde_json::{json, Value};
use std::{env, path::PathBuf, sync::Arc, time::Instant};

// Erase any dependence on the actual order before sampling a private hypothetical deal.
fn view(s: &State, seed: u64) -> State {
    let mut v = s.clone();
    let n = v.deck.len() - v.known.min(v.deck.len());
    v.deck[..n].sort_unstable();
    shuffle_pile(&mut v, &mut Rng::seed_from_u64(seed));
    v
}

fn name(s: &State, a: Action) -> &str {
    match a {
        Action::Play(i) => &s.card(i).name,
        Action::Drink(i) => &s.drinks[i].as_ref().unwrap().name,
        Action::Rest => "rest",
    }
}

// Only same-decision counterfactuals. No step into the actual next hand.
fn features(s: &State, c: &State, a: Action, q: f64) -> Vec<f64> {
    let left = (s.max_turns - s.turn) as f64;
    let gain = (c.score - s.score) as f64;
    vec![
        q,
        gain,
        gain.sqrt(),
        (c.stamina - s.stamina) as f64,
        (c.genki - s.genki) as f64,
        (c.focus - s.focus) as f64,
        (c.good - s.good) as f64,
        (c.perfect - s.perfect) as f64,
        (c.plays_left - s.plays_left) as f64,
        c.turn_over as u8 as f64,
        c.hand.len() as f64 - s.hand.len() as f64,
        c.triggers.len() as f64 - s.triggers.len() as f64,
        c.repeat.len() as f64 - s.repeat.len() as f64,
        matches!(a, Action::Drink(_)) as u8 as f64,
        matches!(a, Action::Rest) as u8 as f64,
        left,
        (left == 0.) as u8 as f64,
        s.plays_left as f64,
        s.stamina as f64,
        s.focus as f64,
        s.good as f64,
        s.perfect as f64,
        s.mults[s.turn - 1],
    ]
}

struct Proxy<'a> {
    model: &'a DistillModel,
    map: PoolVocabMap,
    scratch: DistillScratch,
    child: State,
}

impl Proxy<'_> {
    fn candidates(&mut self, s: &State, actions: &[Action], seed: u64) -> Vec<Vec<f64>> {
        let mut rng = Rng::seed_from_u64(seed);
        self.model.prepare_base(s, &self.map, &mut self.scratch);
        actions
            .iter()
            .map(|&a| {
                self.child.clone_from_state(s);
                apply(&mut self.child, a, &mut rng);
                self.child.chosen.clear();
                let q = self
                    .model
                    .value_from_base(s, &self.child, &self.map, &mut self.scratch);
                features(s, &self.child, a, q)
            })
            .collect()
    }
}

fn teach(mut s: State, mut deal: KeyedRng, seed: u64, proxy: &mut Proxy) -> Value {
    let mut hide = Rng::seed_from_u64(seed ^ 0x686964655f736565);
    let mut search = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
    let mut sample = Rng::seed_from_u64(seed ^ 0x70726f78795f3031);
    let mut rows = Vec::new();
    for _ in 0..100 {
        let acts = legal_actions(&s);
        let a = if acts.len() == 1 {
            acts[0]
        } else {
            let v = view(&s, sample.next_u64());
            let x = proxy.candidates(&v, &acts, sample.next_u64());
            let cfg = SearchConfig {
                budget_s: 0.,
                max_rollouts: Some(128),
                workers: 1,
                seed: search.next_u64(),
                collect_traces: false,
                ..Default::default()
            };
            let teacher = view(&s, hide.next_u64());
            let start = Instant::now();
            let result = evaluate(&teacher, &cfg, Some(proxy.model));
            let ns = start.elapsed().as_nanos();
            let a = result.best_action;
            let names: Vec<_> = acts.iter().map(|&a| name(&s, a)).collect();
            rows.push(
                json!({"x":x, "names":names, "y":acts.iter().position(|&b| b==a).unwrap(),
                "teacher_ns":ns, "turn":s.turn}),
            );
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
        step(&mut s, a, &mut deal);
        s.forced.clear();
        if s.done {
            return json!({"rows":rows,"score":s.score});
        }
    }
    panic!("unfinished final at seed {seed}")
}

const ACTION: usize = 15;
struct Student {
    weights: Vec<[f64; 9]>,
    names: std::collections::HashMap<String, usize>,
}

impl Student {
    fn load(path: &str) -> Self {
        let mut model: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
        assert_eq!(model["schema"], "agitato-move-v1");
        let weights: Vec<[f64; 9]> = serde_json::from_value(model["weights"].take()).unwrap();
        let names: Vec<String> = serde_json::from_value(model["names"].take()).unwrap();
        assert_eq!(weights.len(), ACTION + names.len());
        let names = names
            .into_iter()
            .enumerate()
            .map(|(i, n)| (n, i + ACTION))
            .collect();
        Self { weights, names }
    }

    fn logit(&self, name: &str, x: &[f64]) -> f64 {
        let coefficient = |w: &[f64; 9]| {
            w[0] + w[1..]
                .iter()
                .zip(&x[ACTION..])
                .map(|(a, b)| a * b)
                .sum::<f64>()
        };
        let bias = self
            .names
            .get(name)
            .map_or(0., |&i| coefficient(&self.weights[i]));
        bias + x[..ACTION]
            .iter()
            .zip(&self.weights)
            .map(|(a, w)| a * coefficient(w))
            .sum::<f64>()
    }

    // Replay inputs alone for an independent check of the folded weights.
    fn verify(&self) {
        use std::io::BufRead;
        for line in std::io::stdin().lock().lines() {
            let (names, xs): (Vec<String>, Vec<Vec<f64>>) =
                serde_json::from_str(&line.unwrap()).unwrap();
            let values: Vec<_> = names
                .iter()
                .zip(xs)
                .map(|(n, x)| self.logit(n, &x))
                .collect();
            println!("{}", json!(values));
        }
    }
}

fn greedy(
    mut s: State,
    mut deal: KeyedRng,
    seed: u64,
    proxy: &mut Proxy,
    student: Option<&Student>,
) -> Value {
    let mut sample = Rng::seed_from_u64(seed ^ 0x70726f78795f3031);
    let mut times = Vec::new();
    for _ in 0..100 {
        let acts = legal_actions(&s);
        let a = if acts.len() == 1 {
            acts[0]
        } else {
            let start = Instant::now();
            let v = view(&s, sample.next_u64());
            let xs = proxy.candidates(&v, &acts, sample.next_u64());
            let mut best = (acts[0], f64::NEG_INFINITY);
            for (&a, x) in acts.iter().zip(xs) {
                let score = student.map_or(x[0], |m| m.logit(name(&v, a), &x));
                if score > best.1 {
                    best = (a, score);
                }
            }
            times.push(start.elapsed().as_nanos());
            best.0
        };
        step(&mut s, a, &mut deal);
        if s.done {
            return json!({"score":s.score,"ns":times});
        }
    }
    panic!("unfinished greedy final at seed {seed}")
}

#[path = "agitato_transfer.rs"]
mod transfer;

fn main() {
    let args: Vec<_> = env::args().collect();
    if args[1] == "transfer" {
        return transfer::run(&args[2]);
    }
    if args[1] == "verify" {
        return Student::load(&args[2]).verify();
    }
    let student = args.get(4).map(|path| Student::load(path));
    let data = PathBuf::from(env::var_os("GK_DATA").unwrap_or_else(|| "data".into()));
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let model = DistillModel::load(data.join("models/q_v2.npz")).unwrap();
    assert!(model.is_qmode());
    let (spec, offers): (ProduceStageSpec, Vec<Vec<String>>) =
        serde_json::from_reader(std::io::stdin()).unwrap();
    let seed0 = args[1].parse::<u64>().unwrap();
    let n = args[2].parse::<u64>().unwrap();
    let stage = normalize_stage_spec(&spec, Some(&game.master)).unwrap();
    assert_eq!(stage.setup.turn_types, spec.turns);
    let drinks: Vec<_> = stage
        .drinks
        .iter()
        .map(|d| game.drinks[d].clone())
        .collect();
    let mut decks = vec![spec.deck.clone()];
    for page in offers {
        for card in &page[1..] {
            let mut deck = spec.deck.clone();
            deck.retain(|name| name != &page[0]);
            assert_eq!(deck.len(), 24);
            deck.push(card.clone());
            decks.push(deck);
        }
    }
    for i in 0..n {
        let seed = seed0 + i;
        let id = match args[3].as_str() {
            "train" => [0, 1, 3][i as usize % 3],
            "test" => [2, 4][i as usize % 2],
            _ => panic!("expected train or test"),
        };
        let cards: Vec<_> = decks[id].iter().map(|c| game.cards[c].clone()).collect();
        let (pool, ids) = CardPool::build(&cards, &game.cards);
        let (mut s, deal) = build_keyed_state(Arc::new(pool), &ids, &stage.setup, seed, true);
        s.set_drinks(&drinks);
        assert_eq!(
            (s.stamina, s.focus, s.pct_sum(&PctKind::ScoreBoost)),
            (45, 13, 15.)
        );
        s.set_utility(Some(battle_utility_for_week(
            18, 18, 10, false, 45, 45, 0, 0, None,
        )));
        let mut proxy = Proxy {
            model: &model,
            map: model.map_pool(&s.pool),
            scratch: DistillScratch::new(&model),
            child: s.clone(),
        };
        let mut row = if let Some(student) = student.as_ref() {
            let fresh = || {
                let (mut state, rng) =
                    build_keyed_state(s.pool.clone(), &ids, &stage.setup, seed, true);
                state.set_drinks(&drinks);
                state.set_utility(s.utility().cloned());
                (state, rng)
            };
            let (base, base_deal) = fresh();
            let (mut fast, mut fast_deal) = fresh();
            let policy = gk_exam::RolloutPolicy::Distilled {
                model: &model,
                map: &proxy.map,
                eps: 0.,
                horizon: 0,
            };
            let start = Instant::now();
            gk_exam::playout_with_policy(
                &mut fast,
                &mut fast_deal,
                policy,
                Some(&mut proxy.scratch),
                None,
            );
            let ns = start.elapsed().as_nanos();
            let q = greedy(base, base_deal, seed, &mut proxy, None);
            let learned = greedy(s, deal, seed, &mut proxy, Some(student));
            json!({"fast":fast.score, "fast_ns":ns, "q":q, "student":learned})
        } else {
            teach(s, deal, seed, &mut proxy)
        };
        row["seed"] = json!(seed);
        row["deck"] = json!(id);
        println!("{row}");
    }
}

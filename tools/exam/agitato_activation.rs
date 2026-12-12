//! Paired interventions on one recorded Legend final. See agitato_activation.py.
use gk_exam::{
    apply, build_keyed_state, end_turn, evaluate, legal_actions, shuffle_pile, Action, CardPool,
    DistillModel, ExamRng, ForcedChoice, KeyedRng, OptionKey, PctKind, Rng, SearchConfig,
    SearchResult, State, HAND_MAX,
};
use gk_produce::{
    pick::{battle_utility_for_week, normalize_stage_spec, ProduceStageSpec},
    rating::{apply_exam_rank_stat_bonus, eval_legend},
    sim::ProduceSimEnv,
};
use serde_json::json;
use std::{env, path::PathBuf, sync::Arc};

const MASTER: &str = "最高傑作";
const BLACK: &str = "初星黒酢";
const WHEY: &str = "初星ホエイプロテイン";

fn is_master(s: &State, a: Action) -> bool {
    matches!(a, Action::Play(i) if s.card(i).name == MASTER)
}

fn best(r: &SearchResult, allow: impl Fn(Action) -> bool) -> Option<Action> {
    r.actions
        .iter()
        .filter(|x| allow(x.action))
        .max_by(|x, y| x.objective_value.total_cmp(&y.objective_value))
        .map(|x| x.action)
}

// Estimate only immediate, public 好調 changes. The real transition always uses the game RNG.
fn bank(s: &State, r: &SearchResult, chosen: Action) -> Action {
    let preview = |a| {
        let mut c = s.clone();
        apply(&mut c, a, &mut Rng::seed_from_u64(0));
        (
            c.turn_over,
            (c.good - i32::from(c.fresh_res & gk_exam::FRESH_GOOD == 0)).max(0),
        )
    };
    let (ends, good) = preview(chosen);
    if ends && good < 5 {
        return best(r, |a| matches!(a, Action::Play(_)) && preview(a).1 > good).unwrap_or(chosen);
    }
    chosen
}

fn decide(s: &State, r: &SearchResult, arm: &str, first: usize) -> (Action, Vec<ForcedChoice>) {
    let mut a = r.best_action;
    if s.turn <= 6 && first == 0 {
        let pile = s.deck.len() + s.discard.len();
        let available = best(r, |x| is_master(s, x) && pile >= 9);
        if arm == "defer" && is_master(s, a) {
            a = best(r, |x| !is_master(s, x)).unwrap();
        } else if matches!(arm, "rush" | "bank" | "fetch") {
            if let Some(play) = available {
                a = play;
            } else if arm == "bank" {
                a = bank(s, r, a);
            } else if arm == "fetch" && s.drinks[0].is_some() {
                let d = Action::Drink(0);
                // Only choose a real, enumerated target. Pulling it removes one pile card.
                if s.good >= 5 && pile >= 10 && s.hand.len() < HAND_MAX {
                    for v in &r.variants {
                        if v.action == d
                            && matches!(v.forced.as_slice(), [OptionKey::Card { name, .. }] if name == MASTER)
                        {
                            return (d, vec![ForcedChoice::Exact(v.forced[0].clone())]);
                        }
                    }
                }
                if a == d {
                    a = best(r, |x| x != d).unwrap();
                }
            }
        }
    }
    (a, answers(r, a))
}

fn answers(r: &SearchResult, a: Action) -> Vec<ForcedChoice> {
    r.best_choices(a)
        .iter()
        .map(|k| match k {
            OptionKey::None => ForcedChoice::None,
            _ => ForcedChoice::Exact(k.clone()),
        })
        .collect()
}

fn run(
    mut s: State,
    mut deal: KeyedRng,
    model: &DistillModel,
    arm: &str,
    seed: u64,
    n: usize,
) -> serde_json::Value {
    let mut hide = Rng::seed_from_u64(seed ^ 0x686964655f736565);
    let mut search = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
    let (mut first, mut by9, mut installs, mut missed, mut overrides) = (0, 0, 0, 0, 0);
    let (mut low, mut lost, mut in_hand) = (0, 0, 0);
    let mut pick = String::new();
    let mut decisions = 0;
    let mut pick_turn = 0;
    let mut from_discard = false;
    let mut plays_master = 0;
    let mut points = [0i64; 12];
    let mut plays = [0; 12];
    let mut opening = [(0, 0); 12];
    let mut previous = 0;
    while !s.done {
        let t = s.turn - 1;
        if plays[t] == 0 && opening[t] == (0, 0) {
            opening[t] = (s.good, s.focus);
        }
        let mut view = s.clone();
        // The engine lists every occupied slot. Require the fixed HP cost and room to fetch.
        if (s.stamina < 2 || s.hand.len() == HAND_MAX) && matches!(arm, "vinegar" | "fetch") {
            view.drinks[0] = None;
        }
        // Canonicalize the unknown portion before randomizing, including for target generation.
        let unknown = view.deck.len() - view.known;
        view.deck[..unknown].sort_unstable();
        shuffle_pile(&mut view, &mut hide);
        let cfg = SearchConfig {
            budget_s: 0.,
            max_rollouts: Some(n),
            workers: 1,
            seed: search.next_u64(),
            collect_traces: false,
            ..Default::default()
        };
        let r = evaluate(&view, &cfg, Some(model));
        let (a, choices) = decide(&view, &r, arm, first);
        assert!(legal_actions(&s).contains(&a));
        overrides += i32::from(a != r.best_action || choices != answers(&r, a));
        let master = is_master(&s, a);
        let in_hand_now = s.hand.iter().any(|&i| s.card(i).name == MASTER);
        if in_hand_now && s.turn <= 9 {
            in_hand |= 1u32 << t;
            if s.good < 5 {
                low |= 1u32 << t;
            }
        }
        let black = a == Action::Drink(0) && s.drinks[0].as_ref().unwrap().name == BLACK;
        let hp = s.stamina;
        if black {
            pick_turn = s.turn;
            from_discard = s.discard.iter().any(|&i| s.card(i).name == MASTER);
        }
        let gate = s.deck.len() + s.discard.len() >= 9;
        // Newly installed triggers count repeated effects, even on a single play.
        let count = s.triggers.len();
        plays[t] += i32::from(matches!(a, Action::Play(_)));
        s.forced = choices;
        apply(&mut s, a, &mut deal);
        if black {
            assert!(hp >= 2 && hp - s.stamina == 2);
            if let Some(c) = s.chosen.last().filter(|c| c.kind == "hand_pick") {
                if let OptionKey::Card { name, .. } = &c.chosen {
                    pick = name.clone();
                }
            }
            assert!(!pick.is_empty() && pick != "眠気");
            if pick == MASTER {
                assert!(s.hand.iter().any(|&i| s.card(i).name == MASTER));
            }
        }
        s.chosen.clear();
        s.forced.clear();
        if master {
            plays_master += 1;
            let gained = s.triggers.len() - count;
            assert_eq!(gained > 0, gate);
            if gate {
                if first == 0 {
                    first = s.turn;
                }
                if s.turn <= 9 {
                    by9 += 1;
                    installs += gained;
                }
            } else {
                missed += 1;
            }
        }
        if s.turn_over {
            if !master && in_hand_now && s.turn <= 9 && s.good < 5 {
                lost += 1;
            }
            // Include this turn’s opening effects. No end-of-turn points in this fixture.
            points[t] = s.score - previous;
            previous = s.score;
            end_turn(&mut s, &mut deal);
        }
        decisions += 1;
        assert!(decisions < 100);
    }
    assert_eq!(points.iter().sum::<i64>(), s.score);
    let rank = 1 + [387596, 256693, 143025, 121901]
        .iter()
        .filter(|&&v| v >= s.score)
        .count() as u8;
    let post = apply_exam_rank_stat_bonus([1361, 928, 2422 + 37], 0, rank);
    let grade = eval_legend(post, 74393, 1, s.score, rank).total;
    json!({
        "seed": seed, "arm": arm, "score": s.score, "grade": grade, "rank": rank,
        "first": first, "by9": by9, "installs": installs, "missed": missed, "overrides": overrides,
        "pick": pick, "pick_turn": pick_turn, "recall": pick == MASTER && from_discard,
        "master": plays_master, "seen": in_hand.count_ones(), "low": low.count_ones(),
        "lost": lost, "points": points, "plays": plays, "opening": opening, "hp": s.stamina
    })
}

fn main() {
    let data = PathBuf::from(env::var_os("GK_DATA").unwrap_or_else(|| "data".into()));
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let model = DistillModel::load(data.join("models/q_v2.npz")).unwrap();
    let spec: ProduceStageSpec = serde_json::from_reader(std::io::stdin()).unwrap();
    let stage = normalize_stage_spec(&spec, Some(&game.master)).unwrap();
    let cards: Vec<_> = stage.deck.iter().map(|c| game.cards[c].clone()).collect();
    // The archived N-rarity 眠気 has extra metadata. Use the engine's Trouble ID
    // for it too, so hand_pick excludes it exactly like generated copies.
    let (pool, mut ids) = CardPool::build(&cards, &game.cards);
    for (id, card) in ids.iter_mut().zip(&cards) {
        if card.name == "眠気" {
            *id = pool.sleepy_id();
        }
    }
    let pool = Arc::new(pool);
    let args: Vec<_> = env::args().collect();
    let start = args[1].parse::<u64>().unwrap();
    let n = args[2].parse::<u64>().unwrap();
    for seed in start..start + n {
        for arm in args[4].split(',') {
            let (mut s, deal) = build_keyed_state(pool.clone(), &ids, &stage.setup, seed, true);
            assert_eq!(
                (s.focus, s.good, s.pct_sum(&PctKind::ScoreBoost)),
                (13, 0, 15.)
            );
            let mut drinks: Vec<_> = stage
                .drinks
                .iter()
                .map(|d| game.drinks[d].clone())
                .collect();
            assert_eq!(drinks.len(), 3);
            let mut cash = 445;
            if matches!(arm, "vinegar" | "fetch" | "whey") {
                drinks[0] = game.drinks[if arm == "whey" { WHEY } else { BLACK }].clone();
                let price = game
                    .master
                    .consult_cost("drink", 0, Some(&drinks[0].rarity))
                    .unwrap();
                assert_eq!(price, 80);
                cash -= price;
            }
            s.set_drinks(&drinks);
            s.set_utility(Some(battle_utility_for_week(
                18, 18, 10, false, 45, 45, 0, 0, None,
            )));
            let mut row = run(s, deal, &model, arm, seed, args[3].parse().unwrap());
            row["cash"] = cash.into();
            println!("{row}");
        }
    }
}

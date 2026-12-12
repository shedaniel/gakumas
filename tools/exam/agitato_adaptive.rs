//! Offline paired quick deals for the two archived final-deck offer pages.
use gk_exam::DistillModel;
use gk_produce::{
    pick::{eval_deck, rank_cards, ProduceStageSpec, RolloutOptions},
    sim::ProduceSimEnv,
};
use serde_json::json;
use std::{env, path::PathBuf, time::Instant};

const SHORT: &[usize] = &[16, 32, 36];
const LONG: &[usize] = &[32, 64, 128, 256];
const PAGES: [[usize; 3]; 2] = [[0, 1, 2], [0, 3, 4]];

fn main() {
    if env::args().nth(1).as_deref() == Some("replay") {
        return replay();
    }
    let data = PathBuf::from(env::var_os("GK_DATA").unwrap_or_else(|| "data".into()));
    let game = ProduceSimEnv::load(data.join("master"), "server/gk/exam/rules").unwrap();
    let model = DistillModel::load(data.join("models/q_v2.npz")).unwrap();
    let (spec, pages): (ProduceStageSpec, Vec<Vec<String>>) =
        serde_json::from_reader(std::io::stdin()).unwrap();
    let args: Vec<_> = env::args().collect();
    let seed0 = args[1].parse::<u64>().unwrap();
    let blocks = args[2].parse::<usize>().unwrap();
    let deals = blocks * 256 + 8192;
    let opts = RolloutOptions {
        seed0,
        deals,
        workers: 1,
    };
    let master = Some(&game.master);
    let before_offer = |card: &String| {
        let mut before = spec.clone();
        before.deck.retain(|name| name != card);
        assert_eq!(before.deck.len(), 24);
        before
    };
    let mut decks = vec![spec.deck.clone()];
    for page in &pages {
        let before = before_offer(&page[0]);
        for card in &page[1..] {
            let mut deck = before.deck.clone();
            deck.push(card.clone());
            decks.push(deck);
        }
    }
    let evaluate = |i: usize, opts| {
        eval_deck(
            &ProduceStageSpec {
                deck: decks[i].clone(),
                ..spec.clone()
            },
            &game.cards,
            &game.drinks,
            master,
            opts,
            Some(&model),
        )
        .unwrap()
        .scores
    };
    if args.len() > 3 {
        // Check replay costs and picks against true incremental evaluation.
        let fixed = [args[3].parse::<usize>().unwrap()];
        let mut timings = serde_json::Map::new();
        for (name, looks) in [
            ("old", &[32][..]),
            ("adaptive", LONG),
            ("uniform", &fixed[..]),
        ] {
            let start = Instant::now();
            let rows = PAGES.map(|indices| {
                (0..blocks)
                    .map(|block| {
                        screen(looks, |i, range| {
                            evaluate(
                                indices[i],
                                RolloutOptions {
                                    seed0: seed0 + (block * 256 + range.start) as u64,
                                    deals: range.len(),
                                    ..opts
                                },
                            )
                        })
                    })
                    .collect::<Vec<_>>()
            });
            timings.insert(
                name.to_owned(),
                json!([start.elapsed().as_secs_f64(), rows]),
            );
        }
        println!("{}", json!(timings));
        return;
    }
    let start = Instant::now();
    let scores: Vec<_> = (0..decks.len()).map(|i| evaluate(i, opts)).collect();
    let seconds = start.elapsed().as_secs_f64();
    for (i, page) in pages.iter().enumerate() {
        let before = before_offer(&page[0]);
        let ranking = rank_cards(
            &before,
            page,
            false,
            &game.cards,
            &game.drinks,
            master,
            RolloutOptions { deals: 32, ..opts },
            Some(&model),
        )
        .unwrap();
        for (card, index) in page.iter().zip(PAGES[i]) {
            let mean = scores[index][..32].iter().sum::<f64>() / 32.;
            let row = ranking
                .iter()
                .find(|r| r.candidate.as_ref() == Some(card))
                .unwrap();
            assert_eq!(row.mean_score, mean);
        }
    }
    println!(
        "{}",
        json!({"seed": seed0, "blocks": blocks, "pages": pages,
        "seconds": seconds, "scores": scores})
    );
}

// Prefixes of the same deals across all surviving candidates. Only examined
// candidate-deals count against the budget. Screen thresholds are heuristics,
// not sequential confidence bounds.
fn screen(
    looks: &[usize],
    mut deal: impl FnMut(usize, std::ops::Range<usize>) -> Vec<f64>,
) -> (usize, usize, usize, usize) {
    let mut scores: [Vec<f64>; 3] = Default::default();
    let mut active = vec![0, 1, 2];
    let mut dropped = None;
    let mut cost = 0;
    let mut previous = 0;
    for &n in looks {
        cost += (n - previous) * active.len();
        for &i in &active {
            scores[i].extend(deal(i, previous..n));
            assert_eq!(scores[i].len(), n);
        }
        previous = n;
        let sum = |i: usize| scores[i].iter().sum::<f64>();
        active.sort_by(|&i, &j| sum(j).total_cmp(&sum(i)).then(i.cmp(&j)));
        let leader = active[0];
        let separated = |i: usize, threshold: f64| {
            let gap = (sum(leader) - sum(i)) / n as f64;
            let ss: f64 = (0..n)
                .map(|k| {
                    let d = scores[leader][k] - scores[i][k];
                    (d - gap).powi(2)
                })
                .sum();
            gap > threshold * (ss / (n * (n - 1)) as f64).sqrt()
        };
        if n == *looks.last().unwrap() || active[1..].iter().all(|&i| separated(i, 1.65)) {
            let last = dropped.unwrap_or(*active.last().unwrap());
            return (leader, cost, n, last);
        }
        // With three offers, at least one rival remains close or we already stopped.
        if let Some(i) = active.iter().copied().find(|&i| separated(i, 2.5)) {
            dropped = Some(i);
            active.retain(|&j| j != i);
        }
    }
    unreachable!()
}

// Fixed December 12 field. Rental +37 Vi after the final, ties lose.
fn grade(score: i64) -> (i32, u8) {
    use gk_produce::rating::{apply_exam_rank_stat_bonus, eval_legend};
    let rank = 1 + [387596, 256693, 143025, 121901]
        .iter()
        .filter(|&&v| v >= score)
        .count() as u8;
    let stats = apply_exam_rank_stat_bonus([1361, 928, 2422 + 37], 0, rank);
    (eval_legend(stats, 74393, 1, score, rank).total, rank)
}

fn replay() {
    let (scores, race): ([Vec<f64>; 5], [Vec<i64>; 5]) =
        serde_json::from_reader(std::io::stdin()).unwrap();
    let grades = race.map(|row| row.into_iter().map(grade).collect::<Vec<_>>());
    let trials = |looks: &[usize]| {
        let width = *looks.last().unwrap();
        let decisions = |plan: &[usize]| {
            PAGES.map(|indices| {
                (0..scores[0].len() / width)
                    .map(|block| {
                        let page = indices.map(|i| &scores[i][block * width..(block + 1) * width]);
                        screen(plan, |i, r| page[i][r].to_vec())
                    })
                    .collect::<Vec<_>>()
            })
        };
        let adaptive = decisions(looks);
        // Retrospective cost control. No reference or outcome enters its budget.
        let cost: usize = adaptive.iter().flatten().map(|r| r.1).sum();
        let matched = (cost as f64 / (6 * adaptive[0].len()) as f64).round() as usize;
        json!({"old": decisions(&[32]), "adaptive": adaptive,
               "uniform": decisions(&[matched]), "cap": decisions(&[width])})
    };
    println!(
        "{}",
        json!({"grades": grades, "short": trials(SHORT),
        "long": trials(LONG)})
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn early_stop_and_cap_ignore_future() {
        let a = [10.; 32];
        let b = [9.; 32];
        assert_eq!(
            screen(&[32, 64], |i, r| [a, b, b][i][r].to_vec()),
            (0, 96, 32, 2)
        );
        assert_eq!(screen(&[16, 32], |_, r| a[r].to_vec()), (0, 96, 32, 2));
    }

    #[test]
    fn close_challenger_can_win_after_distant_one_drops() {
        let a = [10.; 64];
        let mut b = a;
        b[32..].fill(11.);
        let c = [0.; 64];
        assert_eq!(
            screen(&[32, 64], |i, r| [a, b, c][i][r].to_vec()),
            (1, 160, 64, 2)
        );
    }

    #[test]
    fn compare_differences_on_the_same_deal() {
        // Huge common variation, but the paired margin is exactly one.
        let rows = [vec![0., 1000.], vec![1., 1001.], vec![0., 1000.]];
        assert_eq!(screen(&[2, 4], |i, r| rows[i][r].to_vec()), (1, 6, 2, 2));
    }

    #[test]
    fn recorded_grades() {
        assert_eq!(grade(175135), (15893, 3));
        assert!(grade(272133).0 < 18000 && grade(272134).0 >= 18000);
    }
}

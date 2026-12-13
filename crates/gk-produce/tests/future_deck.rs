//! Matched decision-time observations, without account or game access.
use gk_produce::sim::early_shop::future_deck::{evaluate, Action, Design, Observation};
use gk_produce::{formation, ProduceSimEnv};
use std::{path::PathBuf, sync::OnceLock};

fn env() -> &'static ProduceSimEnv {
    static ENV: OnceLock<ProduceSimEnv> = OnceLock::new();
    ENV.get_or_init(|| {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap()
    })
}
fn observed(week: u32) -> Observation {
    serde_json::from_str(match week {
        5 => include_str!("../fixtures/agitato/future_w5.json"),
        13 => include_str!("../fixtures/agitato/future_w13.json"),
        17 => include_str!("../fixtures/agitato/future_w17.json"),
        _ => unreachable!(),
    })
    .unwrap()
}

#[test]
fn observed_shops_use_only_at_decision_evidence() {
    let env = env();
    let mut cfg = formation::second(env).unwrap();
    for week in [5, 13] {
        let obs = observed(week);
        let design = Design::default();
        let r = evaluate(env, &cfg, None, &obs, design).unwrap();
        assert_eq!(r.rare_before, if week == 5 { 8 } else { 16 });
        assert_eq!(r.ranked.len(), 4);
        assert!(r
            .ranked
            .windows(2)
            .all(|p| p[0].expected_grade >= p[1].expected_grade));
        for row in &r.ranked {
            assert_eq!(row.samples.len(), if week == 5 { 4 } else { 1 });
            assert_eq!(
                row.rare_after,
                match row.action {
                    Action::Buy { .. } => r.rare_before + 1,
                    Action::Remove { .. } if week == 5 => r.rare_before - 1,
                    _ => r.rare_before,
                }
            );
            let mut total = 0.;
            for (trial, control) in row.samples.iter().zip(&r.ranked[0].samples) {
                assert_eq!(
                    (trial.seed, &trial.item_if_passed),
                    (control.seed, &control.item_if_passed)
                );
                assert!(trial.remaining >= 0);
                if week == 13 {
                    assert_eq!(
                        trial.item_if_passed.as_deref(),
                        Some("はつぼしメダル（橙）")
                    );
                    assert!(trial.last_visit.is_some());
                }
                total += trial.weight * trial.grade as f64;
            }
            assert_eq!(total, row.expected_grade);
        }
        // The scenario's realized item cannot leak into the earlier comparison.
        cfg.midterm_item = None;
        assert_eq!(r, evaluate(env, &cfg, None, &obs, design).unwrap());
    }
}

#[test]
fn boundary_counts_changes_without_duplicating_cards_or_awards() {
    let env = env();
    let cfg = formation::second(env).unwrap();
    let mut obs = observed(17);
    let card = String::from("情熱ターン");
    obs.actions.extend([
        Action::Change {
            index: 0,
            card: card.clone(),
        },
        Action::Change {
            index: 1,
            card: card.clone(),
        },
        Action::Remove {
            index: 1,
            price: 100,
        },
        Action::Upgrade {
            index: 0,
            price: 100,
        },
        Action::Buy { card, price: 50 },
    ]);
    let run = |obs: &Observation| evaluate(env, &cfg, None, obs, Design::default()).unwrap();
    let result = run(&obs);
    assert_eq!(result.rare_before, 20);
    for est in &result.ranked {
        let n = match est.action {
            Action::Take { .. } | Action::Buy { .. } | Action::Change { index: 0, .. } => 21,
            Action::Remove { .. } => 19,
            _ => 20,
        };
        let sample = &est.samples[0];
        assert_eq!(sample.final_rare, Some(n));
        assert_eq!(sample.active, n == 21);
    }
    // Paid and free acquisition have identical value with no later spend
    // and no purchase passive. Neither gets a bonus just for crossing.
    obs.items.retain(|n| n != "はつぼしメダル（橙）");
    let no_item = run(&obs);
    assert!(no_item.ranked.iter().all(|r| !r.samples[0].active));
    let grades = |result: &gk_produce::sim::early_shop::future_deck::Comparison| {
        result
            .ranked
            .iter()
            .filter(|r| matches!(r.action, Action::Buy { .. } | Action::Take { .. }))
            .map(|r| r.expected_grade)
            .collect::<Vec<_>>()
    };
    let pair = grades(&no_item);
    assert_eq!(pair[0], pair[1]);
    obs.deck.push("情熱ターン".into());
    obs.items.push("はつぼしメダル（橙）".into());
    obs.actions = vec![
        Action::Skip,
        Action::Remove {
            index: 1,
            price: 100,
        },
    ];
    let active = run(&obs);
    assert_eq!(active.rare_before, 21);
    for r in active.ranked {
        assert_eq!(r.samples[0].active, r.action == Action::Skip);
    }
}

#[test]
fn no_skip_on_mandatory_page_and_no_money_or_duplicates_invented() {
    let env = env();
    let cfg = formation::second(env).unwrap();
    let mut obs = observed(17);
    let design = Design::default();
    for action in [
        Action::Buy {
            card: "情熱ターン".into(),
            price: 271,
        },
        Action::Buy {
            card: "情熱ターン".into(),
            price: 0,
        },
        Action::Take {
            card: "国民的アイドル".into(),
        },
        Action::Take {
            card: "最高傑作".into(),
        },
        Action::Change {
            index: 1,
            card: "国民的アイドル+".into(),
        },
        Action::Change {
            index: 15,
            card: "楽観的".into(),
        },
        Action::Remove {
            index: 26,
            price: 0,
        },
        Action::Upgrade {
            index: 0,
            price: -1,
        },
    ] {
        obs.actions = vec![action.clone()];
        assert!(
            evaluate(env, &cfg, None, &obs, design).is_err(),
            "{action:?}"
        );
    }
    obs.actions = vec![Action::Take {
        card: "楽観的".into(),
    }];
    let r = evaluate(env, &cfg, None, &obs, design).unwrap();
    assert_eq!(r.ranked.len(), 1);
    assert_eq!(r.ranked[0].action, obs.actions[0]);
    obs.midterm_result = None;
    assert!(evaluate(env, &cfg, None, &obs, design).is_err());
}

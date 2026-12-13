//! Replay recorded choices and receipts through the simulator, bypassing
//! policy, hidden event sampling and battles. See about/agitato-simulator.md.
use super::*;
use crate::shop_forecast::rare;
use serde_json::{Value, json};

type Stats = [i32; 3];
// End of each interval in the second campaign ledger. Null if grouped.
// W11 Dance inferred, W13 reconciled, W17 carried to exam entry.
const HUD: [Option<Stats>; 18] = [
    Some([357, 186, 325]),
    None,
    Some([469, 190, 346]),
    Some([533, 260, 589]),
    Some([573, 260, 589]),
    Some([755, 260, 670]),
    None,
    None,
    Some([832, 466, 764]),
    None,
    Some([968, 546, 912]),
    Some([1050, 634, 1250]),
    Some([1050, 642, 1252]),
    Some([1161, 775, 1720]),
    Some([1361, 775, 1737]),
    Some([1488, 1390, 1866]),
    Some([1488, 1390, 1896]),
    Some([1488, 1390, 1896]),
];

fn award_drink(s: &mut SimState, name: &str) {
    assert!(s.env.drinks.contains_key(name));
    s.drinks.push(name.into());
    s.fire(MapEvent::DrinkGet);
}
fn upgrade(s: &mut SimState, name: &str) {
    let i = s.deck.iter().position(|n| n == name).unwrap();
    s.upgrade_card(i);
}
fn lesson(s: &mut SimState, stat: usize, sp: bool, score: i32, drink: &str, card: &str) -> Stats {
    let ls = s
        .env
        .master
        .lesson_spec(Some(s.week), sp, Some(&s.info.family), None)
        .unwrap();
    assert!(score <= ls.perfect_score + s.challenge.lesson_limit_up);
    let direct = s.lesson_gains(
        stat,
        score,
        ls.clear_score,
        ls.overflow_split == "equal_all_three",
    );
    s.settle_lesson(&ls, stat, sp, score);
    award_drink(s, drink);
    s.acquire_card(card);
    direct
}
fn inventory(s: &SimState) -> [usize; 2] {
    [
        s.deck.len(),
        s.deck.iter().filter(|n| rare(&s.env.cards[*n])).count(),
    ]
}

fn replay(env: &ProduceSimEnv, legacy: bool) -> Vec<Value> {
    let mut cfg = crate::formation::second(env).unwrap();
    cfg.legacy_mechanics = legacy;
    let mut s = initial_state(env, &cfg, None, 0).unwrap();
    if !legacy {
        assert_eq!(s.stats, [257, 186, 323]);
    }
    assert!(!s.deck.iter().any(|c| c == "眠気"));
    // Only dated item arrivals. Missing story/stat events stay residuals.
    s.event_weeks.clear();
    let mut rows = Vec::new();
    for week in 1..=18 {
        s.begin_week(week);
        let before = s.trig_counts.clone();
        let mut direct = None;
        let mut notes = "";
        if let Some(check) = match week {
            10 => Some([17, 11]),
            12 => Some([21, 15]),
            14 => Some([23, 17]),
            16 => Some([25, 19]),
            18 => Some([26, 20]),
            _ => None,
        } {
            assert_eq!(inventory(&s), check, "W{week} entry");
        }
        match week {
            1 | 2 | 6 | 15 => {
                if week == 1 {
                    s.gain_item("ピークタイムフラッグ");
                    s.deck.push("眠気".into());
                    s.on_card_acquired();
                    let pos = s.deck.iter().position(|n| n == "視線の基本").unwrap();
                    s.change_card(pos, "一発勝負");
                } else {
                    if week == 2 {
                        s.gain_item("とうちょーのきろく");
                    }
                    s.acquire_card(match week {
                        2 => "楽観的+",
                        6 => "ひと呼吸",
                        _ => "始まりの合図+",
                    });
                }
                s.add_stat(
                    "vo",
                    match week {
                        6 => 150,
                        15 => 200,
                        _ => 100,
                    },
                );
                s.fire(MapEvent::SchoolEnd);
                if s.triggers.on_school_end(&s.challenge) {
                    s.acquire_card(match week {
                        1 => "楽観的",
                        2 => "大胆不敵+",
                        6 => "楽観的+",
                        _ => unreachable!(),
                    });
                }
            }
            3 => {
                s.fire(MapEvent::Present);
                s.p_points += 180;
                award_drink(&mut s, "パワフル漢方ドリンク");
                s.acquire_card("演出計画");
            }
            4 => {
                s.drinks.clear();
                direct = Some(lesson(&mut s, 2, true, 250, "初星水", "大声援+"));
                s.gain_item("仲良しアルバム");
            }
            5 => {
                s.fire(MapEvent::ShopStart);
                notes = "canceled preview";
            }
            7 => {
                direct = Some(lesson(
                    &mut s,
                    1,
                    false,
                    246,
                    "初星ホエイプロテイン",
                    "スリリング+",
                ));
                notes = "246 inferred";
            }
            8 | 11 => {
                s.fire(MapEvent::Rest);
                if week == 11 {
                    notes = "Dance inferred";
                }
            }
            9 => {
                s.fire(MapEvent::CustomizeStart);
                notes = "no charges";
            }
            10 => {
                if !legacy {
                    assert_eq!((s.triggers.school_end, s.triggers.every3), (3, 3));
                }
                s.drinks.clear();
                s.fire(MapEvent::AuditionEnd);
                for k in ["vo", "da", "vi"] {
                    s.add_stat(k, midterm_rank_stat_bonus(1));
                }
                if !legacy {
                    s.grant_midterm_memories();
                }
                s.gain_item(cfg.midterm_item.as_deref().unwrap());
                s.acquire_card("天下無双");
                if legacy {
                    s.grant_midterm_memories();
                }
            }
            12 => {
                s.gain_item("星のリトルプリンス");
                direct = Some(lesson(
                    &mut s,
                    2,
                    true,
                    400,
                    "ミックススムージー",
                    "成功への道筋",
                ));
            }
            13 => {
                s.fire(MapEvent::ShopStart);
                for (name, price) in [("初星ホエイプロテイン", 70), ("厳選初星マキアート", 100)]
                {
                    s.p_points -= price;
                    award_drink(&mut s, name);
                    s.fire(MapEvent::ShopBuyDrink);
                }
                s.p_points -= 100;
                upgrade(&mut s, "タイミングの基本");
                s.p_points -= 110;
                s.acquire_card_from("静かな意志+", "shop");
                s.fire(MapEvent::ShopBuyCard);
                upgrade(&mut s, "成功への道筋");
                notes = "reconciled, separate free upgrade";
            }
            14 => {
                s.drinks.retain(|n| n == "厳選初星マキアート");
                direct = Some(lesson(
                    &mut s,
                    2,
                    true,
                    550,
                    "パワフル漢方ドリンク",
                    "天真爛漫",
                ));
                upgrade(&mut s, "ステージングの基本");
                notes = "cap inferred";
            }
            16 => {
                s.drinks.retain(|n| n == "厳選初星マキアート");
                direct = Some(lesson(
                    &mut s,
                    1,
                    false,
                    720,
                    "アイスコーヒー",
                    "トークタイム",
                ));
            }
            17 => {
                s.fire(MapEvent::CustomizeStart);
                if legacy {
                    notes = "four edits unsupported, carry receipt cost only";
                    s.p_points -= 190;
                } else {
                    for (name, picks) in [("楽観的+", vec![0, 2, 1]), ("存在感+", vec![1, 0])]
                    {
                        let i = s.deck.iter().position(|n| n == name).unwrap();
                        let (edit, rule) = s
                            .priced_edits(i)
                            .into_iter()
                            .find(|(e, _)| e.picks == picks)
                            .unwrap();
                        s.apply_edit(edit, rule);
                    }
                    assert_eq!((s.trained.len(), s.custom_count), (2, 4));
                }
            }
            18 => {
                assert_eq!((s.triggers.school_end, s.triggers.every3), (3, 5));
                assert_eq!(s.p_points, 80);
                assert_eq!(s.drinks, ["厳選初星マキアート", "アイスコーヒー"]);
                notes = "entry only, retained sixth";
            }
            _ => unreachable!(),
        }
        let fired = s
            .support
            .triggers
            .iter()
            .enumerate()
            .filter_map(|(i, t)| {
                let n = s.trig_counts[i] - before[i];
                (n > 0).then(|| json!([t.source, t.text, n]))
            })
            .collect::<Vec<_>>();
        let observed = HUD[week as usize - 1];
        let receipt_balance = [
            70, 70, 250, 330, 330, 330, 410, 410, 410, 410, 410, 490, 110, 190, 190, 270, 80, 80,
        ];
        assert_eq!(
            s.p_points,
            receipt_balance[week as usize - 1],
            "balance W{week}"
        );
        // Independent end-point sensitivity only. No exact event week is
        // inferred from aggregate differences, and no bonus leaks to replay.
        let with_second_events = (week == 18).then(|| {
            let mut scenario = s.clone();
            let mut count = 0;
            for (i, event) in s.support.events.iter().enumerate() {
                if event.number == 2 {
                    assert!(matches!(
                        event.effects.as_slice(),
                        [EventEffect::Stat { .. }]
                    ));
                    scenario.apply_support_event(i);
                    count += 1;
                }
            }
            assert_eq!(count, 6);
            scenario.stats
        });
        rows.push(json!({"week":week,"stats":s.stats,"observed":observed,
            "unexplained":observed.map(|v|std::array::from_fn::<_,3,_>(|i|v[i]-s.stats[i])),
            "points":s.p_points,"total_rare":inventory(&s),"direct":direct,
            "drinks":s.drinks,"challenge":s.triggers,"notes":notes,"support":fired,"with_second_events":with_second_events}));
    }
    rows
}

#[test]
fn second_receipts() {
    let Some(mut env) = super::super::offer_tests::load_env() else {
        return;
    };
    let current = replay(&env, false);
    let prior = replay(&env, true);
    assert_eq!(current[17]["with_second_events"], current[17]["observed"]);
    assert_eq!(current[17]["unexplained"], json!([70, 30, 90]));
    assert_eq!(current[6]["direct"], json!([61, 172, 61]));
    assert_eq!(current[13]["direct"], json!([106, 109, 436]));
    assert_eq!(current[15]["direct"], json!([127, 611, 127]));
    // Sensitivity only. Neither card grants 好調 directly. Removing its
    // 絶好調 gain from the offline effect-group scan has no battle side
    // effects here because the replay runs no battles or picker rollouts.
    for name in ["タイミングの基本", "演出計画"] {
        let card = env.cards.get_mut(name).unwrap();
        card.effects.retain(|e| {
            !matches!(
                e,
                Effect::Gain {
                    res: Resource::Perfect,
                    ..
                }
            )
        });
    }
    let strict = replay(&env, false);
    assert_eq!(strict[2]["unexplained"], json!([0, 0, 0]));
    assert_eq!(strict[3]["unexplained"], json!([0, 0, 30]));
    assert_eq!(current[0]["unexplained"], json!([0, 0, 0]));
    assert_eq!(current[11]["direct"], json!([82, 84, 306]));
    for i in 11..=15 {
        assert_eq!(
            current[i]["unexplained"],
            current[10]["unexplained"],
            "W{} delta",
            i + 1
        );
    }
    for (i, (row, old)) in current.iter().zip(&prior).enumerate() {
        println!(
            "\nWEEK {}",
            json!({"current":row,"legacy":old,"strict_good_stats":strict[i]["stats"]})
        );
    }
}

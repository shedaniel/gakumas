//! Parity & regression tests for `card_mod` `field = "impression"` (`究極スマイル`:
//! `すべてのスキルカードの好印象値増加+6`) and live trace verification against
//! Wave 18E (`1797814878.jsonl`) and Wave 17D (`1797778520.jsonl`).

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

use gk_exam::{
    Action, ExamRng, ForcedChoice, Objective, OptionKey, PctKind, Rng, SearchConfig,
    SearchWorkspace, State, add_stage, apply, begin, end_turn, legal_actions, new_state, playout,
    shuffle_pile, step, weights_for,
};
use gk_rules::{
    Card, CardModData, CardRule, CardType, CmpOp, Cond, Effect, Resource, RuleAliases, TurnType,
    ValueSource, load_cards, load_drinks,
};

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("server")
        .join("gk")
        .join("exam")
        .join("rules")
}

fn find_card_inst(s: &State, name: &str, used: &mut Vec<usize>) -> usize {
    for (i, &cid) in s.cards.iter().enumerate() {
        if s.pool.get(cid).name == name && !used.contains(&i) {
            used.push(i);
            return i;
        }
    }
    panic!("missing card instance for {name}");
}

/// Move `inst` into `s.hand` from whichever pile currently holds it (used to replay observed live draws).
fn force_into_hand(s: &mut State, inst: usize) {
    if s.hand.contains(&inst) {
        return;
    }
    s.deck.retain(|x| *x != inst);
    s.discard.retain(|x| *x != inst);
    s.removed.retain(|x| *x != inst);
    s.held.retain(|x| *x != inst);
    s.hand.push(inst);
}

fn find_in_hand_or_pull(s: &mut State, name: &str) -> usize {
    if let Some(&inst) = s.hand.iter().find(|&&i| s.card(i).name == name) {
        return inst;
    }
    if let Some(&inst) = s
        .deck
        .iter()
        .chain(s.discard.iter())
        .chain(s.held.iter())
        .find(|&&i| s.card(i).name == name)
    {
        force_into_hand(s, inst);
        return inst;
    }
    panic!("card {name} not available in hand/deck/discard/held");
}

fn play_named(s: &mut State, rng: &mut Rng, name: &str) {
    let inst = find_in_hand_or_pull(s, name);
    apply(s, Action::Play(inst), rng);
}

fn make_gain_imp(amount: f64) -> Effect {
    Effect::Gain {
        res: Resource::Impression,
        amount,
        mot_mult: 1.0,
        fixed: false,
        per_used: None,
        turns: None,
    }
}

#[test]
fn ultimate_smile_mod_all_impression_unit_mechanics() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");

    // Deck with 究極スマイル, 幸せのおまじない+, オトメゴコロ+, もう怖くないから+, ファンシーチャーム+, 星屑センセーション+, 止められない想い+, ノートの端の決意
    let deck = vec![
        lib["究極スマイル"].clone(),
        lib["幸せのおまじない+"].clone(),
        lib["オトメゴコロ+"].clone(),
        lib["もう怖くないから+"].clone(),
        lib["ファンシーチャーム+"].clone(),
        lib["星屑センセーション+"].clone(),
        lib["止められない想い+"].clone(),
        lib["ノートの端の決意"].clone(),
    ];

    let mut rng = Rng::seed_from_u64(7);
    let mut s = new_state(&deck, &[1.0; 10], 45, &mut rng, None, Some(&lib), false);

    // Install the Wave 18E P-item: every 2 card uses in a turn (max 1): gain impression +2; boost_impression +25%
    let p_item = vec![Effect::Trigger(gk_rules::TriggerData {
        event: gk_rules::TriggerEvent::EveryUse,
        then: vec![
            make_gain_imp(2.0),
            Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 25.0,
                turns: None,
                per: String::new(),
            },
        ],
        filter: "turn".to_string(),
        n: 2,
        limit: Some(1),
        turns: None,
        cond: None,
        until: None,
        direct: false,
    })];
    add_stage(&mut s, &BTreeMap::new(), &[p_item], None, 0, 0);
    begin(&mut s, &mut rng);

    // Match Wave 18E Turn 2 start: imp=15, mot=12
    s.impression = 15;
    s.motivation = 12;

    // 1. Play 究極スマイル: boost_impression +100%, mod all impression +6, plays +1, zero skipped!
    play_named(&mut s, &mut rng, "究極スマイル");
    assert!(
        s.skipped.is_empty(),
        "究極スマイル must have zero skipped ops, got: {:?}",
        s.skipped
    );
    assert_eq!(s.impression, 15);
    assert_eq!(s.plays_left, 1);

    // 2. Play 幸せのおまじない+ (+9 base + 6 card_mod = +15) + P-item (+2, NOT +8!) -> 15 + 15 + 2 = 32
    play_named(&mut s, &mut rng, "幸せのおまじない+");
    assert_eq!(s.impression, 32, "幸せのおまじない+ (+15) + P-item (+2) = 32");
    assert!(s.turn_over);

    // End turn: tick -1 -> 31 (exact match to Wave 18E Turn 3 live 好印象=31)
    end_turn(&mut s, &mut rng);
    assert_eq!(s.impression, 31);

    // 3. オトメゴコロ+ (+5 base + 6 = +11, and if>=10: +2 base + 6 = +8 -> +19 total)
    play_named(&mut s, &mut rng, "オトメゴコロ+");
    assert_eq!(s.impression, 31 + 19, "both direct gain effects on オトメゴコロ+ get +6");

    // 4. もう怖くないから+ (+4 base + 6 = +10 direct; turn_end trigger +1 must NOT get +6!)
    play_named(&mut s, &mut rng, "もう怖くないから+");
    assert_eq!(s.impression, 50 + 10);
    end_turn(&mut s, &mut rng);
    // Turn end: +1 from もう怖くないから+ trigger, -1 tick -> stays 60
    assert_eq!(s.impression, 60, "turn_end trigger must gain +1, not +7");

    // 5. ファンシーチャーム+ (+5 base + 6 = +11; mental-use trigger +1 must NOT get +6!)
    play_named(&mut s, &mut rng, "ファンシーチャーム+");
    assert_eq!(s.impression, 71);
    end_turn(&mut s, &mut rng);
    assert_eq!(s.impression, 71);

    // 6. 星屑センセーション+ (+7 base + 6 = +13) + ファンシーチャーム+ trigger (+1), installs gain_impression +50% (5 turns)
    play_named(&mut s, &mut rng, "星屑センセーション+");
    assert_eq!(s.impression, 71 + 1 + 13);

    // 7. Under gain_impression +50%:
    //    ファンシーチャーム+ mental trigger: ceil(1 * 1.5) = +2
    //    止められない想い+ (+5 base): ceil((5 + 6) * 1.5) = ceil(16.5) = +17
    play_named(&mut s, &mut rng, "止められない想い+");
    assert_eq!(
        s.impression,
        85 + 2 + 17,
        "card_mod +6 must apply BEFORE gain_impression +50% multiplier"
    );

    // 8. Under gain_impression +50%:
    //    ファンシーチャーム+ mental trigger: +2
    //    ノートの端の決意 (+3 base): ceil((3 + 6) * 1.5) = ceil(13.5) = +14
    play_named(&mut s, &mut rng, "ノートの端の決意");
    assert_eq!(s.impression, 104 + 2 + 14);

    // 9. Verify clone_from_state preserves card impression modifier cleanly
    let mut scratch = new_state(&deck, &[1.0; 10], 45, &mut rng, None, Some(&lib), true);
    scratch.clone_from_state(&s);
    assert_eq!(scratch.pct, s.pct);
}

#[test]
fn scoped_card_mod_impression_only_affects_target_instance() {
    let mod_hand = Card {
        name: "mod_hand_imp".to_string(),
        plan: "ロジック".to_string(),
        card_type: CardType::Mental,
        rarity: "SR".to_string(),
        upgraded: false,
        cost: 0,
        direct: false,
        res_costs: vec![],
        conds: vec![],
        effects: vec![
            Effect::CardMod(CardModData {
                scope: "hand".to_string(),
                field: "impression".to_string(),
                delta: 4,
                limit: None,
            }),
            Effect::ExtraPlay { n: 1 },
        ],
        once: false,
        unique: false,
        start_in_hand: false,
        lines: vec![],
        unknown: vec![],
        tags: Default::default(),
    };
    let gainer = Card {
        name: "imp_gainer".to_string(),
        plan: "ロジック".to_string(),
        card_type: CardType::Mental,
        rarity: "R".to_string(),
        upgraded: false,
        cost: 0,
        direct: false,
        res_costs: vec![],
        conds: vec![],
        effects: vec![make_gain_imp(3.0), Effect::ExtraPlay { n: 1 }],
        once: false,
        unique: false,
        start_in_hand: false,
        lines: vec![],
        unknown: vec![],
        tags: Default::default(),
    };
    let deck = vec![mod_hand, gainer.clone(), gainer];
    let mut rng = Rng::seed_from_u64(1);
    let mut s = new_state(&deck, &[1.0; 3], 30, &mut rng, None, None, true);

    // Put mod_hand (0) and gainer (1) in hand, keep gainer (2) in deck
    s.hand = vec![0, 1].into();
    s.deck = vec![2].into();
    s.discard.clear();

    apply(&mut s, Action::Play(0), &mut rng);
    assert!(s.skipped.is_empty());

    // Instance 1 was in hand -> gets +4 -> gains 3 + 4 = 7
    apply(&mut s, Action::Play(1), &mut rng);
    assert_eq!(s.impression, 7);

    // Instance 2 was in deck -> NOT affected -> gains 3
    force_into_hand(&mut s, 2);
    apply(&mut s, Action::Play(2), &mut rng);
    assert_eq!(s.impression, 7 + 3);
}

fn hakusen_stage_events() -> BTreeMap<usize, Vec<Effect>> {
    let mut events = BTreeMap::new();
    events.insert(2, vec![make_gain_imp(8.0)]);
    events.insert(
        4,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 14.0,
            },
            then: vec![make_gain_imp(15.0)],
        }],
    );
    events.insert(
        6,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 24.0,
            },
            then: vec![Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 50.0,
                turns: None,
                per: String::new(),
            }],
        }],
    );
    events.insert(
        8,
        vec![Effect::If {
            cond: Cond::Res {
                res: ValueSource::Impression,
                op: CmpOp::Ge,
                value: 28.0,
            },
            then: vec![Effect::MulRes {
                res: Resource::Impression,
                factor: 1.3,
            }],
        }],
    );
    events
}

fn hakusen_common_items(with_vi_genki: bool, with_stage_start_mot5: bool) -> Vec<Vec<Effect>> {
    let mut items = Vec::new();
    // Turn-end genki>=7: imp x1.5, score 100% imp (max 1)
    let turn_end_x15 = vec![Effect::Trigger(gk_rules::TriggerData {
        event: gk_rules::TriggerEvent::TurnEnd,
        then: vec![
            Effect::MulRes {
                res: Resource::Impression,
                factor: 1.5,
            },
            Effect::ScorePct {
                res: ValueSource::Impression,
                pct: 100.0,
                per: String::new(),
            },
        ],
        filter: String::new(),
        n: 1,
        limit: Some(1),
        turns: None,
        cond: Some(Cond::Res {
            res: ValueSource::Genki,
            op: CmpOp::Ge,
            value: 7.0,
        }),
        until: None,
        direct: false,
    })];
    let every2_imp = vec![Effect::Trigger(gk_rules::TriggerData {
        event: gk_rules::TriggerEvent::EveryUse,
        then: vec![
            make_gain_imp(2.0),
            Effect::Buff {
                kind: "boost_impression".to_string(),
                value: 25.0,
                turns: None,
                per: String::new(),
            },
        ],
        filter: "turn".to_string(),
        n: 2,
        limit: Some(1),
        turns: None,
        cond: None,
        until: None,
        direct: false,
    })];
    let da_turn_start = vec![Effect::Trigger(gk_rules::TriggerData {
        event: gk_rules::TriggerEvent::TurnStart,
        then: vec![Effect::ScorePct {
            res: ValueSource::Motivation,
            pct: 50.0,
            per: String::new(),
        }],
        filter: String::new(),
        n: 1,
        limit: None,
        turns: None,
        cond: Some(Cond::TurnType {
            name: TurnType::Da,
            negate: false,
        }),
        until: None,
        direct: false,
    })];
    let stage_start_basic = vec![Effect::StageStart {
        then: vec![Effect::If {
            cond: Cond::DeckRarityGe {
                name: "R".to_string(),
                op: CmpOp::Ge,
                value: 21,
                negate: false,
            },
            then: vec![
                if with_stage_start_mot5 {
                    Effect::Gain {
                        res: Resource::Motivation,
                        amount: 5.0,
                        mot_mult: 1.0,
                        fixed: false,
                        per_used: None,
                        turns: None,
                    }
                } else {
                    Effect::Heal {
                        amount: 7,
                        pct_max: 0.0,
                    }
                },
                Effect::Zone {
                    op: "remove_basic".to_string(),
                    n: 0,
                    src: String::new(),
                    where_: String::new(),
                    name: String::new(),
                },
            ],
        }],
    }];
    let challenge_imp3 = vec![make_gain_imp(3.0)];
    let challenge_mot5_sb15 = vec![
        Effect::Gain {
            res: Resource::Motivation,
            amount: 5.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        },
        Effect::Buff {
            kind: "score_boost".to_string(),
            value: 15.0,
            turns: None,
            per: String::new(),
        },
    ];

    items.push(da_turn_start);
    items.push(stage_start_basic);
    items.push(every2_imp);
    items.push(challenge_imp3);
    items.push(challenge_mot5_sb15);
    items.push(turn_end_x15);
    if with_vi_genki {
        items.push(vec![Effect::Trigger(gk_rules::TriggerData {
            event: gk_rules::TriggerEvent::TurnStart,
            then: vec![Effect::Gain {
                res: Resource::Genki,
                amount: 2.0,
                mot_mult: 1.0,
                fixed: true,
                per_used: None,
                turns: None,
            }],
            filter: String::new(),
            n: 1,
            limit: None,
            turns: None,
            cond: Some(Cond::TurnType {
                name: TurnType::Vi,
                negate: false,
            }),
            until: None,
            direct: false,
        })]);
    }
    items
}

/// Exact Turn 1–13 replay of live Wave 18E (`葛城リーリヤ【白線】-produce-final-1797814878.jsonl`).
/// Verifies bit-for-bit parity on both `好印象` and `score` across every turn through the final 180,478 score.
#[test]
fn wave18e_1797814878_turn_by_turn_parity() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let drinks_db = load_drinks(&dir).expect("load drinks");

    let deck_names = [
        "キラメキ+",
        "本番前夜+",
        "本番前夜+",
        "開花",
        "輝くキミへ+",
        "みんな大好き+",
        "手拍子+",
        "ゆるふわおしゃべり",
        "みんな大好き",
        "手拍子+",
        "究極スマイル",
        "もう怖くないから+",
        "私がスター",
        "ノートの端の決意+",
        "止められない想い",
        "ファンシーチャーム+",
        "オトメゴコロ+",
        "冒険心+",
        "成長痛+",
        "励まし+",
        "幸せのおまじない+",
        "テレビ出演+",
        "眠気",
        "ファンサの基本",
        "笑顔の基本+",
        "笑顔の基本+",
        "盛り上げの基本+",
    ];
    let mut deck: Vec<Card> = deck_names
        .iter()
        .map(|&n| {
            if n == "眠気" {
                gk_exam::sleepy_card()
            } else {
                lib[n].clone()
            }
        })
        .collect();

    // Custom instances from 1797814878.config.json:
    // idx 0 キラメキ+: score_pct 250 -> 285, add gain impression +2
    for e in &mut deck[0].effects {
        if let Effect::ScorePct { pct, .. } = e {
            *pct = 285.0;
        }
    }
    deck[0].effects.push(make_gain_imp(2.0));
    // idx 5 みんな大好き+: score_pct 120 -> 200
    for e in &mut deck[5].effects {
        if let Effect::ScorePct { pct, .. } = e {
            *pct = 200.0;
        }
    }
    // idx 16 オトメゴコロ+: motivation cost 3 -> 2
    for (res, amt) in &mut deck[16].res_costs {
        if *res == Resource::Motivation {
            *amt = 2;
        }
    }
    // idx 2 (second 本番前夜+, listed in custom_unresolved): training copy had 好印象+9 (vs base +5)
    for e in &mut deck[2].effects {
        if let Effect::Gain {
            res: Resource::Impression,
            amount,
            ..
        } = e
        {
            *amount = 9.0;
        }
    }

    let tts = [
        TurnType::Vi,
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vo,
        TurnType::Vi,
        TurnType::Vi,
        TurnType::Da,
        TurnType::Da,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vi,
    ];
    let mults: Vec<f64> = tts
        .iter()
        .map(|t| match t {
            TurnType::Vo => 7.58,
            TurnType::Da => 15.60,
            TurnType::Vi => 17.37,
        })
        .collect();

    let mut rng = Rng::seed_from_u64(42);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(&lib), false);
    s.set_drinks(&[drinks_db["ホットコーヒー"].clone()]);
    add_stage(
        &mut s,
        &hakusen_stage_events(),
        &hakusen_common_items(false, false),
        Some(&tts),
        0,
        0,
    );
    begin(&mut s, &mut rng);

    // Turn 1 (vi): imp=3, mot=5, score=0
    assert_eq!((s.impression, s.motivation, s.score), (3, 5, 0));
    apply(&mut s, Action::Drink(0), &mut rng);
    assert_eq!(s.motivation, 8);
    // Play idx 1 (base 本番前夜+, 好印象+5)
    force_into_hand(&mut s, 1);
    apply(&mut s, Action::Play(1), &mut rng);
    end_turn(&mut s, &mut rng);

    // Turn 2 (vi): live imp=15, score=174
    assert_eq!((s.impression, s.score), (15, 174), "Turn 2 start");
    play_named(&mut s, &mut rng, "究極スマイル");
    play_named(&mut s, &mut rng, "幸せのおまじない+");
    assert!(s.skipped.is_empty(), "skipped ops: {:?}", s.skipped);
    end_turn(&mut s, &mut rng);

    // Turn 3 (vo): live imp=31, score=1616
    assert_eq!((s.impression, s.score), (31, 1616), "Turn 3 start");
    force_into_hand(&mut s, 5); // custom みんな大好き+ (200%)
    apply(&mut s, Action::Play(5), &mut rng);
    assert_eq!(s.score, 2162, "Turn 3 after みんな大好き+");
    play_named(&mut s, &mut rng, "ノートの端の決意+");
    end_turn(&mut s, &mut rng);

    // Turn 4 (da): live imp=56, score=3137
    assert_eq!((s.impression, s.score), (56, 3137), "Turn 4 start");
    play_named(&mut s, &mut rng, "輝くキミへ+");
    play_named(&mut s, &mut rng, "もう怖くないから+");
    end_turn(&mut s, &mut rng);

    // Turn 5 (vo): live imp=66, score=6367
    assert_eq!((s.impression, s.score), (66, 6367), "Turn 5 start");
    force_into_hand(&mut s, 16); // custom オトメゴコロ+
    apply(&mut s, Action::Play(16), &mut rng);
    assert_eq!(s.score, 6656, "Turn 5 after オトメゴコロ+");
    play_named(&mut s, &mut rng, "テレビ出演+");
    end_turn(&mut s, &mut rng);

    // Turn 6 (vi): live imp=128, score=10697
    assert_eq!((s.impression, s.score), (128, 10697), "Turn 6 start");
    play_named(&mut s, &mut rng, "成長痛+");
    assert_eq!(s.score, 11983, "Turn 6 after 成長痛+");
    play_named(&mut s, &mut rng, "止められない想い");
    assert_eq!(s.score, 13390, "Turn 6 after 止められない想い");
    play_named(&mut s, &mut rng, "励まし+");
    end_turn(&mut s, &mut rng);

    // Turn 7 (vi): live imp=159, score=23674
    assert_eq!((s.impression, s.score), (159, 23674), "Turn 7 start");
    play_named(&mut s, &mut rng, "私がスター");
    assert_eq!(s.score, 25255, "Turn 7 after 私がスター");
    play_named(&mut s, &mut rng, "ファンシーチャーム+");
    end_turn(&mut s, &mut rng);

    // Turn 8 (da): live imp=219, score=36301
    assert_eq!((s.impression, s.score), (219, 36301), "Turn 8 start");
    play_named(&mut s, &mut rng, "冒険心+");
    assert_eq!(s.score, 38283, "Turn 8 after 冒険心+");
    play_named(&mut s, &mut rng, "励まし+");
    end_turn(&mut s, &mut rng);

    // Turn 9 (da): live imp=245, score=52745
    assert_eq!((s.impression, s.score), (245, 52745), "Turn 9 start");
    force_into_hand(&mut s, 5);
    apply(&mut s, Action::Play(5), &mut rng);
    assert_eq!(s.score, 63760, "Turn 9 after みんな大好き+");
    // Play idx 2 (second 本番前夜+, custom 好印象+9)
    force_into_hand(&mut s, 2);
    apply(&mut s, Action::Play(2), &mut rng);
    end_turn(&mut s, &mut rng);

    // Turn 10 (vo): live imp=261, score=78924
    assert_eq!((s.impression, s.score), (261, 78924), "Turn 10 start");
    force_into_hand(&mut s, 16);
    apply(&mut s, Action::Play(16), &mut rng);
    assert_eq!(s.score, 80069, "Turn 10 after オトメゴコロ+");
    play_named(&mut s, &mut rng, "励まし+");
    end_turn(&mut s, &mut rng);

    // Turn 11 (da): live imp=293, score=88596
    assert_eq!((s.impression, s.score), (293, 88596), "Turn 11 start");
    play_named(&mut s, &mut rng, "成長痛+");
    assert_eq!(s.score, 91248, "Turn 11 after 成長痛+");
    play_named(&mut s, &mut rng, "手拍子+");
    end_turn(&mut s, &mut rng);

    // Turn 12 (vi): live imp=305, score=120063
    assert_eq!((s.impression, s.score), (305, 120063), "Turn 12 start");
    force_into_hand(&mut s, 0); // custom キラメキ+ (+2 imp -> +8 with mod!)
    apply(&mut s, Action::Play(0), &mut rng);
    end_turn(&mut s, &mut rng);

    // Turn 13 (vi, extra turn from 私がスター): live imp=313, score=157775
    assert_eq!((s.impression, s.score), (313, 157775), "Turn 13 start");
    // In live, 開花 (idx 3) was upgraded to 開花+ by support on draw!
    gk_exam::upgrade_inst(&mut s, 3);
    force_into_hand(&mut s, 3);
    apply(&mut s, Action::Play(3), &mut rng);
    end_turn(&mut s, &mut rng);

    // Final live score: 180,478!
    assert_eq!(s.score, 180478, "Wave 18E final score must match live 180,478 exactly");
    assert!(s.done);
}

/// Exact Turn 3–13 replay of live Wave 17D (`葛城リーリヤ【白線】-produce-final-1797778520.jsonl`).
/// Tests `星屑センセーション+` (`gain_impression +50%`) stacked with `究極スマイル` (`mod all impression +6`).
#[test]
fn wave17d_1797778520_turn3_to_final_parity() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let drinks_db = load_drinks(&dir).expect("load drinks");

    let deck_names = [
        "手拍子+",
        "オトメゴコロ+",
        "幸せのおまじない+",
        "キセキの魔法",
        "ラブリーウインク+",
        "ラブリーウインク",
        "ラブリーウインク",
        "みんな大好き+",
        "ゆるふわおしゃべり+",
        "ゆるふわおしゃべり",
        "おまもりミラクル+",
        "おまもりミラクル+",
        "がむしゃら+",
        "究極スマイル",
        "もう怖くないから+",
        "私がスター",
        "星屑センセーション+",
        "ノートの端の決意",
        "止められない想い+",
        "ゆめみごこち+",
        "ファンシーチャーム+",
        "成長痛+",
        "幸せのおまじない+",
        "ファンサの基本+",
        "ファンサの基本",
        "笑顔の基本+",
        "笑顔の基本",
        "セリフの基本",
    ];
    let mut deck: Vec<Card> = deck_names.iter().map(|&n| lib[n].clone()).collect();

    // Custom instances from 1797778520.config.json:
    // idx 1 オトメゴコロ+: +7, if>=10: +4
    for e in &mut deck[1].effects {
        match e {
            Effect::Gain {
                res: Resource::Impression,
                amount,
                ..
            } => *amount = 7.0,
            Effect::If { then, .. } => {
                for te in then {
                    if let Effect::Gain {
                        res: Resource::Impression,
                        amount,
                        ..
                    } = te
                    {
                        *amount = 4.0;
                    }
                }
            }
            _ => {}
        }
    }
    // idx 4 ラブリーウインク+: +6, score_pct 115
    for e in &mut deck[4].effects {
        match e {
            Effect::Gain {
                res: Resource::Impression,
                amount,
                ..
            } => *amount = 6.0,
            Effect::ScorePct { pct, .. } => *pct = 115.0,
            _ => {}
        }
    }
    // idx 7 みんな大好き+: score_pct 200
    for e in &mut deck[7].effects {
        if let Effect::ScorePct { pct, .. } = e {
            *pct = 200.0;
        }
    }
    // idx 18 止められない想い+: mot +7
    for e in &mut deck[18].effects {
        if let Effect::Gain {
            res: Resource::Motivation,
            amount,
            ..
        } = e
        {
            *amount = 7.0;
        }
    }

    let tts = [
        TurnType::Da,
        TurnType::Vi,
        TurnType::Vi,
        TurnType::Da,
        TurnType::Vo,
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vi,
        TurnType::Vo,
        TurnType::Da,
        TurnType::Vi,
    ];
    let mults: Vec<f64> = tts
        .iter()
        .map(|t| match t {
            TurnType::Vo => 6.51,
            TurnType::Da => 9.18,
            TurnType::Vi => 18.23,
        })
        .collect();

    let mut rng = Rng::seed_from_u64(99);
    let mut s = new_state(&deck, &mults, 45, &mut rng, None, Some(&lib), false);
    s.set_drinks(&[
        drinks_db["厳選初星ブレンド"].clone(),
        drinks_db["ブーストエキス"].clone(),
    ]);
    // Start directly at Turn 3 with live observed Turn 3 state (every_use P-item already spent on Turn 1).
    let mut items = hakusen_common_items(true, true);
    // Remove every2_imp (idx 2) and stage_start/challenge one-shots since we fast-forward to Turn 3 start
    items.retain(|effs| {
        matches!(
            effs.first(),
            Some(Effect::Trigger(t)) if matches!(t.event, gk_rules::TriggerEvent::TurnStart | gk_rules::TriggerEvent::TurnEnd)
        )
    });
    add_stage(&mut s, &hakusen_stage_events(), &items, Some(&tts), 0, 3);
    // Apply 厳選初星ブレンド drink (used on Turn 2: whenever turn end: gain motivation +1)
    apply(&mut s, Action::Drink(0), &mut rng);

    s.turn = 3;
    s.score = 1353;
    s.stamina = 37;
    s.genki = 4;
    s.impression = 36;
    s.motivation = 11;
    s.plays_left = 1;
    s.add_pct(PctKind::ScoreBoost, 15.0, None);
    s.add_pct(PctKind::BoostImpression, 25.0, None);
    // Start Turn 3 clean (non-fresh permanent buffs)
    for p in &mut s.pct {
        p.fresh = false;
    }

    // Turn 3 (vi): 星屑センセーション+ -> 究極スマイル -> もう怖くないから+
    play_named(&mut s, &mut rng, "星屑センセーション+");
    play_named(&mut s, &mut rng, "究極スマイル");
    play_named(&mut s, &mut rng, "もう怖くないから+");
    end_turn(&mut s, &mut rng);

    // Turn 4 (da): live imp=82, score=4253
    assert_eq!((s.impression, s.score), (82, 4253), "Turn 4 start");
    play_named(&mut s, &mut rng, "私がスター");
    force_into_hand(&mut s, 18); // custom 止められない想い+
    apply(&mut s, Action::Play(18), &mut rng);
    play_named(&mut s, &mut rng, "ゆるふわおしゃべり");
    end_turn(&mut s, &mut rng);

    // Turn 5 (vo): live imp=98, score=6613
    assert_eq!((s.impression, s.score), (98, 6613), "Turn 5 start");
    play_named(&mut s, &mut rng, "成長痛+");
    play_named(&mut s, &mut rng, "ファンシーチャーム+");
    end_turn(&mut s, &mut rng);

    // Turn 6 (vi): live imp=199, score=11471
    assert_eq!((s.impression, s.score), (199, 11471), "Turn 6 start");
    apply(&mut s, Action::Drink(1), &mut rng); // ブーストエキス
    force_into_hand(&mut s, 4); // custom ラブリーウインク+
    apply(&mut s, Action::Play(4), &mut rng);
    end_turn(&mut s, &mut rng);

    // Turn 7 (vo): live imp=218, score=34041
    assert_eq!((s.impression, s.score), (218, 34041), "Turn 7 start");
    force_into_hand(&mut s, 7); // custom みんな大好き+
    apply(&mut s, Action::Play(7), &mut rng);
    assert_eq!(s.score, 38162, "Turn 7 after みんな大好き+");
    play_named(&mut s, &mut rng, "ゆるふわおしゃべり+");
    end_turn(&mut s, &mut rng);

    // Turn 8 (da): live imp=285, score=44224
    assert_eq!((s.impression, s.score), (285, 44224), "Turn 8 start");
    play_named(&mut s, &mut rng, "ゆめみごこち+");
    play_named(&mut s, &mut rng, "ノートの端の決意");
    end_turn(&mut s, &mut rng);

    // Turn 9 (vi): live imp=303, score=55360
    assert_eq!((s.impression, s.score), (303, 55360), "Turn 9 start");
    play_named(&mut s, &mut rng, "成長痛+");
    force_into_hand(&mut s, 4); // custom ラブリーウインク+
    apply(&mut s, Action::Play(4), &mut rng);
    end_turn(&mut s, &mut rng);

    // Turn 10 (vo): live imp=327, score=89177
    assert_eq!((s.impression, s.score), (327, 89177), "Turn 10 start");
    force_into_hand(&mut s, 1); // custom オトメゴコロ+
    apply(&mut s, Action::Play(1), &mut rng);
    play_named(&mut s, &mut rng, "手拍子+");
    end_turn(&mut s, &mut rng);

    // Turn 11 (da): live imp=351, score=101921
    assert_eq!((s.impression, s.score), (351, 101921), "Turn 11 start");
    play_named(&mut s, &mut rng, "おまもりミラクル+");
    end_turn(&mut s, &mut rng);

    // Turn 12 (vi): live imp=360, score=116977
    assert_eq!((s.impression, s.score), (360, 116977), "Turn 12 start");
    force_into_hand(&mut s, 7);
    apply(&mut s, Action::Play(7), &mut rng);
    assert_eq!(s.score, 132072, "Turn 12 after みんな大好き+");
    play_named(&mut s, &mut rng, "キセキの魔法");
    end_turn(&mut s, &mut rng);

    // Turn 13 (vi, extra turn): live imp=360, score=213269
    assert_eq!((s.impression, s.score), (360, 213269), "Turn 13 start");
    force_into_hand(&mut s, 1);
    apply(&mut s, Action::Play(1), &mut rng);
    let mut used = Vec::new();
    let omamori = find_card_inst(&s, "おまもりミラクル+", &mut used);
    let omamori2 = if s.removed.contains(&omamori) {
        find_card_inst(&s, "おまもりミラクル+", &mut used)
    } else {
        omamori
    };
    force_into_hand(&mut s, omamori2);
    apply(&mut s, Action::Play(omamori2), &mut rng);
    end_turn(&mut s, &mut rng);

    assert_eq!(
        s.score, 245938,
        "Wave 17D final score must match live 245,938 exactly"
    );
    assert!(s.done);
}

// ───────────────────── Matched n=24 Benchmark Harness ─────────────────────

fn load_state_from_trace_config(
    config_path: &str,
    lib: &BTreeMap<String, Card>,
    drinks_db: &BTreeMap<String, gk_rules::Drink>,
    aliases: &RuleAliases,
    seed: u64,
) -> (State, Rng) {
    let raw: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(config_path).expect("read config"))
            .expect("parse config");

    let stamina = raw["stamina"].as_i64().unwrap_or(45) as i32;
    let extra_draw = raw["extra_draw"].as_i64().unwrap_or(0) as i32;
    let mults_map = raw["mults"].as_object().expect("mults");
    let vo = mults_map["vo"].as_f64().unwrap();
    let da = mults_map["da"].as_f64().unwrap();
    let vi = mults_map["vi"].as_f64().unwrap();

    let mut tts = Vec::new();
    let mut mults = Vec::new();
    for t in raw["turns"].as_array().expect("turns") {
        let s = t.as_str().unwrap();
        let (tt, m) = match s {
            "vo" => (TurnType::Vo, vo),
            "da" => (TurnType::Da, da),
            "vi" => (TurnType::Vi, vi),
            other => panic!("unknown turn type {other}"),
        };
        tts.push(tt);
        mults.push(m);
    }

    let custom_instances = raw["rules"]["custom_instances"].as_object();
    let mut deck = Vec::new();
    for (idx, name_val) in raw["deck"].as_array().expect("deck").iter().enumerate() {
        let idx_str = idx.to_string();
        if let Some(ci) = custom_instances.and_then(|m| m.get(&idx_str)) {
            let cname = ci["name"].as_str().unwrap().to_string();
            let rule: CardRule = serde_json::from_value(ci["rule"].clone()).expect("custom rule");
            deck.push(rule.to_card(cname));
            continue;
        }
        let raw_name = name_val.as_str().unwrap();
        let name = aliases.card(raw_name);
        if name == "眠気" {
            deck.push(gk_exam::sleepy_card());
        } else {
            let card = lib
                .get(name)
                .or_else(|| {
                    let alt = name.replace('一', "ー");
                    lib.get(&alt)
                })
                .unwrap_or_else(|| panic!("missing card {name} in rules"));
            deck.push(card.clone());
        }
    }

    let mut events = BTreeMap::new();
    if let Some(ev_map) = raw["rules"]["events"].as_object() {
        for (k, v) in ev_map {
            let turn: usize = k.parse().unwrap();
            let effs: Vec<Effect> = serde_json::from_value(v.clone()).expect("event effects");
            events.insert(turn, effs);
        }
    }
    let mut items = Vec::new();
    if let Some(it_arr) = raw["rules"]["items"].as_array() {
        for v in it_arr {
            let effs: Vec<Effect> = serde_json::from_value(v.clone()).expect("item effects");
            items.push(effs);
        }
    }

    let mut drinks = Vec::new();
    if let Some(dr_arr) = raw["drinks"].as_array() {
        for v in dr_arr {
            if let Some(raw_d) = v.as_str() {
                let name = aliases.drink(raw_d);
                let drink = drinks_db
                    .get(name)
                    .or_else(|| {
                        let alt = name.replace('一', "ー");
                        drinks_db.get(&alt)
                    })
                    .unwrap_or_else(|| panic!("missing drink {name}"));
                drinks.push(drink.clone());
            }
        }
    }

    let mut rng = Rng::seed_from_u64(seed);
    let mut s = new_state(&deck, &mults, stamina, &mut rng, None, Some(lib), false);
    if !drinks.is_empty() {
        s.set_drinks(&drinks);
    }
    add_stage(&mut s, &events, &items, Some(&tts), extra_draw, 0);
    begin(&mut s, &mut rng);
    (s, rng)
}

fn run_searched_battle(mut s: State, mut brng: Rng, seed: u64, rollouts: usize) -> i64 {
    let mut hide_rng = Rng::seed_from_u64(seed ^ 0x686964655f736565);
    let mut search_rng = Rng::seed_from_u64(seed ^ 0x7365617263685f30);
    let mut ws = SearchWorkspace::for_state(&s, None);
    let mut view = s.clone();
    while !s.done {
        let acts = legal_actions(&s);
        if acts.is_empty() {
            break;
        }
        let (chosen, forced) = if acts.len() == 1 {
            (acts[0], Vec::new())
        } else {
            view.clone_from_state(&s);
            shuffle_pile(&mut view, &mut hide_rng);
            let cfg = SearchConfig {
                budget_s: 0.0,
                max_rollouts: Some(rollouts),
                objective: Objective::Mean,
                workers: 1,
                seed: search_rng.next_u64(),
                collect_traces: false,
                ..Default::default()
            };
            let res = ws.evaluate(&view, &cfg, None);
            let forced = res
                .best_choices(res.best_action)
                .iter()
                .map(|k| match k {
                    OptionKey::None => ForcedChoice::None,
                    OptionKey::Card { .. } => ForcedChoice::Exact(k.clone()),
                })
                .collect();
            (res.best_action, forced)
        };
        s.forced = forced;
        step(&mut s, chosen, &mut brng);
        s.forced.clear();
    }
    s.score
}

fn summarize(label: &str, mut scores: Vec<i64>, elapsed_ms: f64) {
    scores.sort_unstable();
    let n = scores.len();
    let mean = scores.iter().sum::<i64>() as f64 / n as f64;
    let p50 = scores[n / 2];
    let p90 = scores[(n * 9) / 10];
    let ms_per = elapsed_ms / n as f64;
    println!(
        "{label:38} | mean={mean:9.1} | p50={p50:7} | p90={p90:7} | {ms_per:6.1} ms/battle (n={n})"
    );
}

#[test]
#[ignore = "matched n=24 benchmark on live Wave 18E / 17D / Agitato configs"]
fn bench_wave19a_matched_configs() {
    let dir = rules_dir();
    let lib = load_cards(&dir).expect("load cards");
    let drinks_db = load_drinks(&dir).expect("load drinks");
    let aliases = RuleAliases::load(&dir).expect("load aliases");

    let configs = [
        (
            "1797814878 (W18E 白線 Logic 好印象)",
            "/home/shedaniel/.t3/projects/gakumas/data/road/traces/葛城リーリヤ【白線】-produce-final-1797814878.config.json",
        ),
        (
            "1797778520 (W17D 白線 Logic 好印象)",
            "/home/shedaniel/.t3/projects/gakumas/data/road/traces/葛城リーリヤ【白線】-produce-final-1797778520.config.json",
        ),
        (
            "1797720871 (Agitato Sense 好調)",
            "/home/shedaniel/.t3/projects/gakumas/data/road/traces/葛城リーリヤ【Agitato】-produce-final-1797720871.config.json",
        ),
    ];

    println!("=== Wave 19A Matched n=24 Benchmark ===");
    for (label, path) in configs {
        let (sample, _) = load_state_from_trace_config(path, &lib, &drinks_db, &aliases, 0);
        let w = weights_for(&sample);
        println!("\n--- {label} ---");

        let t0 = Instant::now();
        let mut playout_scores = Vec::with_capacity(24);
        for seed in 0..24u64 {
            let (mut s, mut rng) =
                load_state_from_trace_config(path, &lib, &drinks_db, &aliases, seed);
            playout_scores.push(playout(&mut s, &mut rng, &w, 0.0, 1, None));
        }
        summarize(
            "  playout (0-search heuristic)",
            playout_scores,
            t0.elapsed().as_secs_f64() * 1000.0,
        );

        let t0 = Instant::now();
        let mut search_scores = Vec::with_capacity(24);
        for seed in 0..24u64 {
            let (s, rng) = load_state_from_trace_config(path, &lib, &drinks_db, &aliases, seed);
            search_scores.push(run_searched_battle(s, rng, seed, 16));
        }
        summarize(
            "  search (rollouts=16)",
            search_scores,
            t0.elapsed().as_secs_f64() * 1000.0,
        );
    }
}

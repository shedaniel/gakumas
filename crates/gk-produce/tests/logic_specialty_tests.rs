use std::collections::{BTreeMap, HashSet};
use std::path::PathBuf;

use gk_produce::pick::{
    LogicSpecialty, ProduceStageSpec, infer_logic_specialty_for_stage,
    infer_logic_specialty_from_deck, is_plan_engine_card_for_specialty,
    logic_specialty_from_idol_info, normalize_stage_spec, select_logic_mature_proxies,
    select_logic_mature_proxies_for_deck, should_use_heuristic_for_deck,
};
use gk_rules::{Card, Effect, Resource, ValueSource, load_cards, load_item_db};

fn rules_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("server")
        .join("gk")
        .join("exam")
        .join("rules")
}

fn has_imp_effect(c: &Card) -> bool {
    let mut found = false;
    gk_rules::walk_effects(&c.effects, &mut |e| match e {
        Effect::Gain {
            res: Resource::Impression,
            amount,
            ..
        } if *amount > 0.0 => found = true,
        Effect::ScorePct {
            res: ValueSource::Impression,
            pct,
            ..
        } if *pct > 0.0 => found = true,
        _ => {}
    });
    found
}

fn has_mot_or_genki_finisher_effect(c: &Card) -> bool {
    let mut found = false;
    gk_rules::walk_effects(&c.effects, &mut |e| match e {
        Effect::Gain {
            res: Resource::Motivation,
            amount,
            ..
        } if *amount > 0.0 => found = true,
        Effect::ScorePct {
            res: ValueSource::Genki | ValueSource::Motivation,
            pct,
            ..
        } if *pct > 0.0 => found = true,
        _ => {}
    });
    found
}

#[test]
fn infer_logic_specialty_distinguishes_impression_motivation_and_mixed() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let custom = BTreeMap::new();

    // W1 白線 starter deck: basic cards + unique card もう怖くないから (好印象)
    let hakusen_w1: Vec<String> = vec![
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "もう怖くないから",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&hakusen_w1, &lib, &custom),
        LogicSpecialty::Impression
    );

    // やる気 starter deck: basic cards + イメトレ+ + 元気な挨拶+
    let mot_deck: Vec<String> = vec![
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "イメトレ+",
        "元気な挨拶+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&mot_deck, &lib, &custom),
        LogicSpecialty::Motivation
    );

    // Basic-only deck -> Mixed
    let basic_only: Vec<String> = vec!["笑顔の基本", "セリフの基本", "ファンサの基本"]
        .into_iter()
        .map(String::from)
        .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&basic_only, &lib, &custom),
        LogicSpecialty::Mixed
    );

    // 花海佑芽【The Rolling Riceball】 starter deck: おっきなおにぎり (per_used Genki) -> Motivation
    let rolling_riceball_w1: Vec<String> = vec![
        "笑顔の基本",
        "笑顔の基本",
        "セリフの基本",
        "ファンサの基本",
        "目線の基本",
        "おっきなおにぎり",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&rolling_riceball_w1, &lib, &custom),
        LogicSpecialty::Motivation
    );

    // 葛城リーリヤ【白線】 with Genki cards in deck must still stay Impression
    let hakusen_with_genki: Vec<String> = vec![
        "笑顔の基本",
        "セリフの基本",
        "もう怖くないから",
        "深呼吸+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&hakusen_with_genki, &lib, &custom),
        LogicSpecialty::Impression
    );

    // 花海佑芽【Star-mine】 signature card つかみ取った未来 has per_used Genki + Impression -> Impression
    let starmine_w1: Vec<String> = vec![
        "笑顔の基本",
        "セリフの基本",
        "つかみ取った未来",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert_eq!(
        infer_logic_specialty_from_deck(&starmine_w1, &lib, &custom),
        LogicSpecialty::Impression
    );

    // Stage inference with P-item 転がり続ける元気の源 resolves even a basic-only deck to Motivation
    let items = load_item_db(rules_dir()).expect("load items");
    let riceball_item = items
        .get("転がり続ける元気の源")
        .expect("転がり続ける元気の源")
        .rules
        .clone();
    let spec_with_item = ProduceStageSpec {
        deck: basic_only.clone(),
        items: vec![riceball_item],
        plan: Some("ロジック".into()),
        ..Default::default()
    };
    let norm_with_item = normalize_stage_spec(&spec_with_item, None).expect("normalize");
    assert_eq!(
        infer_logic_specialty_for_stage(&norm_with_item, &lib),
        LogicSpecialty::Motivation
    );
}

#[test]
fn idol_plan_specialty_resolves_all_logic_idols_and_stage_fallback() {
    let data = std::env::var_os("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../..")
                .join("data")
        });
    let master_path = data.join("master/produce_hajime_legend.json");
    if !master_path.is_file() {
        eprintln!("skipping: no masterdata extract at {}", master_path.display());
        return;
    }
    let master = gk_produce::master::ProduceMaster::from_file(&master_path).expect("load master");
    let lib = load_cards(rules_dir()).expect("load cards");

    // Every Logic idol in masterdata must resolve cleanly via specialty/family.
    let mut logic_count = 0usize;
    for info in master.idols.values() {
        if info.plan != "ロジック" {
            continue;
        }
        logic_count += 1;
        let expected = match info.specialty.as_str() {
            "やる気" => LogicSpecialty::Motivation,
            "好印象" => LogicSpecialty::Impression,
            other => panic!("unexpected Logic specialty {other:?} on {}", info.full_name),
        };
        assert_eq!(
            logic_specialty_from_idol_info(info),
            Some(expected),
            "idol {} failed specialty lookup",
            info.full_name
        );
    }
    assert!(logic_count >= 50, "expected >= 50 Logic idols, got {logic_count}");

    // Basic-only deck with idol metadata falls back to idol_logic_specialty cleanly.
    let spec_riceball = ProduceStageSpec {
        deck: vec!["笑顔の基本".into(), "セリフの基本".into()],
        idol: Some("花海佑芽【The Rolling Riceball】".into()),
        ..Default::default()
    };
    let norm_riceball = normalize_stage_spec(&spec_riceball, Some(&master)).expect("normalize");
    assert_eq!(
        norm_riceball.idol_logic_specialty,
        Some(LogicSpecialty::Motivation)
    );
    assert_eq!(
        infer_logic_specialty_for_stage(&norm_riceball, &lib),
        LogicSpecialty::Motivation
    );

    let spec_hakusen = ProduceStageSpec {
        deck: vec!["笑顔の基本".into(), "セリフの基本".into()],
        idol: Some("葛城リーリヤ【白線】".into()),
        ..Default::default()
    };
    let norm_hakusen = normalize_stage_spec(&spec_hakusen, Some(&master)).expect("normalize");
    assert_eq!(
        norm_hakusen.idol_logic_specialty,
        Some(LogicSpecialty::Impression)
    );
    assert_eq!(
        infer_logic_specialty_for_stage(&norm_hakusen, &lib),
        LogicSpecialty::Impression
    );
}

#[test]
fn select_logic_mature_proxies_derives_pure_specialty_cards_without_hardcoding() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let empty: HashSet<&str> = HashSet::new();

    let imp_proxies = select_logic_mature_proxies(LogicSpecialty::Impression, &empty, &lib);
    assert_eq!(imp_proxies.len(), 5, "expected 5 impression proxies: {imp_proxies:?}");
    for name in &imp_proxies {
        let card = lib.get(name).expect("proxy exists in cards.json");
        assert_eq!(card.plan, "ロジック");
        assert!(card.upgraded);
        assert!(!card.unique);
        assert!(has_imp_effect(card), "impression proxy {name} should have impression effect");
        assert!(
            !has_mot_or_genki_finisher_effect(card),
            "impression proxy {name} should not dilute with motivation/genki finisher"
        );
    }

    let mot_proxies = select_logic_mature_proxies(LogicSpecialty::Motivation, &empty, &lib);
    assert_eq!(mot_proxies.len(), 5, "expected 5 motivation proxies: {mot_proxies:?}");
    let mut seen_effects: Vec<&Vec<Effect>> = Vec::new();
    for name in &mot_proxies {
        let card = lib.get(name).expect("proxy exists in cards.json");
        assert_eq!(card.plan, "ロジック");
        assert!(card.upgraded);
        assert!(!card.unique);
        assert!(
            !has_imp_effect(card),
            "motivation proxy {name} should not dilute with impression effect"
        );
        assert!(
            !seen_effects.iter().any(|prev| *prev == &card.effects),
            "motivation proxies should deduplicate identical-effect aliases: {mot_proxies:?}"
        );
        seen_effects.push(&card.effects);
    }

    // Candidate exclusion: offering 手拍子 must exclude 手拍子+ from proxies
    let cands: HashSet<&str> = HashSet::from(["手拍子"]);
    let imp_excl = select_logic_mature_proxies(LogicSpecialty::Impression, &cands, &lib);
    assert!(
        !imp_excl.iter().any(|n| n.trim_end_matches('+') == "手拍子"),
        "candidate base must be excluded from proxies: {imp_excl:?}"
    );
}

#[test]
fn is_plan_engine_card_respects_logic_specialty() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let imp_card = lib.get("幸せのおまじない+").expect("幸せのおまじない+");
    let mot_card = lib.get("イメトレ+").expect("イメトレ+");
    let basic_card = lib.get("笑顔の基本").expect("笑顔の基本");

    assert!(is_plan_engine_card_for_specialty(
        imp_card,
        "ロジック",
        LogicSpecialty::Impression
    ));
    assert!(!is_plan_engine_card_for_specialty(
        imp_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));

    assert!(is_plan_engine_card_for_specialty(
        mot_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));
    assert!(!is_plan_engine_card_for_specialty(
        mot_card,
        "ロジック",
        LogicSpecialty::Impression
    ));

    assert!(!is_plan_engine_card_for_specialty(
        basic_card,
        "ロジック",
        LogicSpecialty::Impression
    ));
    assert!(!is_plan_engine_card_for_specialty(
        basic_card,
        "ロジック",
        LogicSpecialty::Motivation
    ));
}

#[test]
fn select_logic_mature_proxies_for_deck_avoids_finisher_saturation() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let custom = BTreeMap::new();
    let empty: HashSet<&str> = HashSet::new();

    let count_pure_imp_fin = |names: &[String]| -> usize {
        names
            .iter()
            .filter(|n| {
                lib.get(n.as_str()).is_some_and(|c| {
                    let mut has_fin = false;
                    let mut has_bld = false;
                    gk_rules::walk_effects(&c.effects, &mut |e| match e {
                        Effect::ScorePct {
                            res: ValueSource::Impression,
                            pct,
                            ..
                        } if *pct > 0.0 => has_fin = true,
                        Effect::Gain {
                            res: Resource::Impression,
                            amount,
                            ..
                        } if *amount > 0.0 => has_bld = true,
                        _ => {}
                    });
                    has_fin && !has_bld
                })
            })
            .count()
    };

    // Starter deck with 0 finishers -> at most 1 pure finisher proxy (4 builders + 1 finisher)
    let starter_no_fin: Vec<String> = vec!["笑顔の基本".into(), "もう怖くないから".into()];
    let p0 = select_logic_mature_proxies_for_deck(
        LogicSpecialty::Impression,
        &starter_no_fin,
        &empty,
        &lib,
        &custom,
    );
    assert_eq!(p0.len(), 5, "expected 5 proxies: {p0:?}");
    assert_eq!(
        count_pure_imp_fin(&p0),
        1,
        "0-finisher deck should get exactly 1 pure finisher proxy: {p0:?}"
    );

    // Deck already holding a %Impression finisher (e.g. memory 手拍子+) -> 0 pure finisher proxies
    let deck_with_fin: Vec<String> = vec![
        "笑顔の基本".into(),
        "もう怖くないから".into(),
        "手拍子+".into(),
    ];
    let p1 = select_logic_mature_proxies_for_deck(
        LogicSpecialty::Impression,
        &deck_with_fin,
        &empty,
        &lib,
        &custom,
    );
    assert_eq!(p1.len(), 5, "expected 5 proxies: {p1:?}");
    assert_eq!(
        count_pure_imp_fin(&p1),
        0,
        "deck with existing finisher should get 0 pure finisher proxies: {p1:?}"
    );
}

#[test]
fn should_use_heuristic_for_deck_targets_all_logic_decks() {
    let lib = load_cards(rules_dir()).expect("load cards");
    let custom = BTreeMap::new();

    let imp_deck: Vec<String> = vec!["笑顔の基本".into(), "もう怖くないから".into()];
    let mot_deck: Vec<String> = vec!["笑顔の基本".into(), "イメトレ+".into(), "元気な挨拶+".into()];
    let basic_deck: Vec<String> = vec!["笑顔の基本".into(), "セリフの基本".into()];

    assert!(should_use_heuristic_for_deck(
        Some("ロジック"),
        &imp_deck,
        &lib,
        &custom
    ));
    assert!(should_use_heuristic_for_deck(
        Some("ロジック"),
        &mot_deck,
        &lib,
        &custom
    ));
    assert!(should_use_heuristic_for_deck(
        Some("ロジック"),
        &basic_deck,
        &lib,
        &custom
    ));
    assert!(!should_use_heuristic_for_deck(
        Some("センス"),
        &imp_deck,
        &lib,
        &custom
    ));
    assert!(!should_use_heuristic_for_deck(
        Some("アノマリー"),
        &imp_deck,
        &lib,
        &custom
    ));
    assert!(!should_use_heuristic_for_deck(
        None,
        &imp_deck,
        &lib,
        &custom
    ));
}

#[test]
#[ignore = "Wave 18D offline matched-seed benchmark across Hakusen, Agitato, and Logic Motivation"]
fn wave18d_matched_produce_benchmark() {
    use gk_exam::DistillModel;
    use gk_produce::loadout::Inventory;
    use gk_produce::loadout_search::candidates;
    use gk_produce::pick::WeekHeuristicParams;
    use gk_produce::sim::{ProduceSimConfig, ProduceSimEnv, run_batch};

    let data_dir = std::env::var("GK_DATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("/home/shedaniel/.t3/projects/gakumas/data"));
    let env = ProduceSimEnv::load(data_dir.join("master"), rules_dir()).expect("load ProduceSimEnv");
    let model_path = data_dir.join("models/q_v2.npz");
    let use_model = std::env::var("WAVE18D_NO_MODEL").is_err();
    let model = if use_model {
        let m = DistillModel::load(&model_path).ok();
        assert!(m.is_some(), "expected q_v2.npz at {}", model_path.display());
        m
    } else {
        None
    };

    let inv_dir = data_dir.join("inventory");
    let inv = Inventory::load(&inv_dir).expect("load inventory");
    let cats = env.catalogs.as_ref().expect("support catalogs");

    let runs: usize = std::env::var("WAVE18D_RUNS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(24);
    let deals: usize = std::env::var("WAVE18D_DEALS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(8);
    let exam_rollouts: usize = std::env::var("WAVE18D_EXAM_ROLLOUTS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(64);
    let seed0: u64 = 42;

    let count_imp_finishers = |deck: &[String]| -> usize {
        deck.iter()
            .filter(|name| {
                env.cards.get(name.as_str()).is_some_and(|c| {
                    let mut hit = false;
                    gk_rules::walk_effects(&c.effects, &mut |e| {
                        if matches!(
                            e,
                            Effect::ScorePct {
                                res: ValueSource::Impression,
                                pct,
                                ..
                            } if *pct > 0.0
                        ) {
                            hit = true;
                        }
                    });
                    hit
                })
            })
            .count()
    };

    let run_arm = |label: &str, idol: &str, formation: Option<(&[&str], &[u32])>| {
        let info = env.master.idol_plan(idol).expect("idol plan");
        let support = formation.map(|(sids, mids)| {
            let s_vec: Vec<String> = sids.iter().map(|s| s.to_string()).collect();
            candidates(&env, cats, &inv, &info.plan)
                .comparison_loadout(cats, &info.plan, &s_vec, mids, None)
                .expect("comparison_loadout")
        });
        let cfg = ProduceSimConfig {
            idol: idol.to_string(),
            deals,
            exam_rollouts: Some(exam_rollouts),
            support,
            week_params: WeekHeuristicParams::legend(),
            ..ProduceSimConfig::default()
        };
        let (results, summary) =
            run_batch(&env, &cfg, model.as_ref(), runs, seed0, 0).expect("run_batch");
        let sss_count = results.iter().filter(|r| r.eval_score >= 20_000).count();
        let ss_plus_count = results.iter().filter(|r| r.eval_score >= 18_000).count();
        let mean_rank = results.iter().map(|r| r.final_rank as f64).sum::<f64>() / results.len() as f64;
        let mean_fin = results
            .iter()
            .map(|r| count_imp_finishers(&r.final_deck) as f64)
            .sum::<f64>()
            / results.len() as f64;
        let mean_stats = summary.mean_stats[0] + summary.mean_stats[1] + summary.mean_stats[2];
        println!(
            "[{label}] n={runs} eval: mean={:.1} p50={:.0} p90={:.0} | SS+={:.1}% SSS={:.1}% | mid_pass={:.1}% fin_pass={:.1}% | fin_pt={:.0} fin_rank={:.2} | stats={:.0} ({:.0}/{:.0}/{:.0}) | deck={:.1} imp_fin={:.2}",
            summary.mean_eval,
            summary.p50_eval,
            summary.p90_eval,
            100.0 * ss_plus_count as f64 / runs as f64,
            100.0 * sss_count as f64 / runs as f64,
            100.0 * summary.midterm_pass_rate,
            100.0 * summary.final_pass_rate,
            summary.mean_final_score,
            mean_rank,
            mean_stats,
            summary.mean_stats[0],
            summary.mean_stats[1],
            summary.mean_stats[2],
            summary.mean_deck_size,
            mean_fin,
        );
    };

    let only = std::env::var("WAVE18D_ONLY").unwrap_or_default();
    if only.is_empty() || only == "hakusen" {
        run_arm(
            "Logic 白線 (loadout_hakusen)",
            "i_card-kllj-3-000",
            Some((
                &[
                    "s_card-3-0007",
                    "s_card-3-0025",
                    "s_card-3-0026",
                    "s_card-3-0038",
                    "s_card-3-0092",
                ],
                &[44, 67, 169, 171],
            )),
        );
    }
    if only.is_empty() || only == "agitato" {
        run_arm(
            "Sense Agitato (loadout)",
            "i_card-kllj-3-022",
            Some((
                &[
                    "s_card-3-0007",
                    "s_card-3-0025",
                    "s_card-3-0070",
                    "s_card-3-0111",
                    "s_card-3-0115",
                ],
                &[56, 82, 172, 174],
            )),
        );
    }
    if only.is_empty() || only == "motivation" {
        run_arm("Logic やる気 (i_card-kllj-3-005)", "i_card-kllj-3-005", None);
    }
}

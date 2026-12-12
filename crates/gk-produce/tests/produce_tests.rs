use std::path::{Path, PathBuf};

use gk_exam::DistillModel;
use gk_produce::master::{challenge_p_item_r_fallback, recommend_challenge_p_items};
use gk_produce::pick::rank_customs;
use gk_produce::{
    EventChoiceInput, EventEvalState, IdolPlanInfo, ProduceError, ProduceMaster, ProduceStageSpec,
    RolloutOptions, SceneItem, StatInts, StatMap, WeekHeuristicParams, WeekOptionInput, WeekStatus,
    add_card_to_deck, default_turns, eval_deck, fallback_stat_mults, idol_stat_weights,
    parse_week_status, rank_cards, rank_deletes, rank_drinks, rank_event_choices, rank_upgrades,
    StatPlanInputs, StatPlanner, recommend_week_action, score_event_choice,
};
use gk_rules::{CardRule, CardType, Cost, Effect, Resource, TurnType, load_cards, load_drinks};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

fn rules_dir() -> PathBuf {
    repo_root().join("server/gk/exam/rules")
}

fn find_real_master_json() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("master/produce_hajime_legend.json");
        if p.is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/master/produce_hajime_legend.json");
    if local.is_file() {
        return Some(local);
    }
    None
}

fn find_q_v2_npz() -> Option<PathBuf> {
    if let Ok(d) = std::env::var("GK_DATA") {
        let p = Path::new(&d).join("models/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    let local = repo_root().join("data/models/q_v2.npz");
    if local.is_file() {
        return Some(local);
    }
    if let Ok(home) = std::env::var("HOME") {
        let p = Path::new(&home).join(".cache/gk-research/q_v2.npz");
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

const SYNTHETIC_MASTER_JSON: &str = r#"{
  "commit": "0000000000000000000000000000000000000000",
  "scenario": {
    "id": "produce-006",
    "group_id": "produce_group-001",
    "group_name": "定期公演『初』",
    "name": "レジェンド",
    "total_weeks": 18,
    "midterm_week": 10,
    "final_week": 18,
    "stat_cap": 3000,
    "ap_cost": 20,
    "rank_thresholds": [
      {"grade": "F", "threshold": 0},
      {"grade": "A", "threshold": 10000},
      {"grade": "S", "threshold": 13000},
      {"grade": "SSSS", "threshold": 26000}
    ]
  },
  "schedule": [
    {"week": 1, "phase": "early", "steps": ["school"], "labels": ["授業"], "lesson_tier": null, "exam_kind": null, "event_phase": "early"},
    {"week": 4, "phase": "early", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 1, "exam_kind": null, "event_phase": null},
    {"week": 10, "phase": "midterm", "steps": ["midterm"], "labels": ["中間試験"], "lesson_tier": null, "exam_kind": "midterm", "event_phase": null},
    {"week": 18, "phase": "final", "steps": ["final"], "labels": ["最終試験"], "lesson_tier": null, "exam_kind": "final", "event_phase": null}
  ],
  "lessons": {
    "tiers": {
      "1": {
        "tier": 1,
        "week": 4,
        "name": "レジェンドレッスン",
        "turns": 8,
        "normal": {"clear_score": 60, "perfect_score": 120, "stamina_cost": 0, "stat_gain_clear": 60, "stat_gain_perfect": 120, "overflow_split": "equal_all_three", "p_point_gain": 0},
        "sp": {"clear_score": 85, "perfect_score": 160, "stamina_cost": 0, "stat_gain_clear": 85, "stat_gain_perfect": 160, "overflow_split": "equal_all_three", "p_point_gain": 0}
      }
    },
    "by_family": {
      "lesson_buff": {
        "gimmicks": [{"turn": 4, "priority": 1, "positive": true, "cond": null, "text": "集中+5"}]
      }
    }
  },
  "exams": {
    "battle_configs": {
      "p_exam_battle_config-vovi-01-produce_006_mid": {
        "kind": "midterm",
        "turns": 10,
        "criteria": {"vo": 500, "da": 200, "vi": 300},
        "weights": {"vo": 0.5, "da": 0.2, "vi": 0.3},
        "curve": [[0, 2000, 1000, 1500], [500, 6000, 3000, 4500]]
      },
      "p_exam_battle_config-vovi-01-produce_006_final": {
        "kind": "final",
        "turns": 12,
        "criteria": {"vo": 2000, "da": 1000, "vi": 1000},
        "weights": {"vo": 0.5, "da": 0.25, "vi": 0.25},
        "curve": [[0, 1000, 500, 500], [1000, 8000, 4000, 4000]]
      }
    },
    "gimmicks": {
      "p_exam_gimmick-produce_006_mid-lesson_buff": [{"turn": 3, "priority": 1, "positive": true, "text": "集中+2"}],
      "p_exam_gimmick-produce_006_final-lesson_buff": [{"turn": 3, "priority": 1, "positive": true, "text": "集中+3"}]
    },
    "rivals": {
      "p_npc_group-fake-produce_006_mid": [{"place": 1, "min": 10000, "max": 12000}, {"place": 3, "min": 3000, "max": 5000}],
      "p_npc_group-fake-produce_006_final": [{"place": 1, "min": 150000, "max": 180000}, {"place": 3, "min": 50000, "max": 70000}]
    },
    "auditions": {
      "p_step_audition_difficulty-fake": {
        "midterm": {"rank_threshold": 3, "parameter_baseline": 300, "base_score": 12000, "battle_config_id": "p_exam_battle_config-vovi-01-produce_006_mid", "npc_group_id": "p_npc_group-fake-produce_006_mid", "gimmick_group_id": "p_exam_gimmick-produce_006_mid-lesson_buff"},
        "final": {"rank_threshold": 3, "parameter_baseline": 950, "base_score": 175000, "battle_config_id": "p_exam_battle_config-vovi-01-produce_006_final", "npc_group_id": "p_npc_group-fake-produce_006_final", "gimmick_group_id": "p_exam_gimmick-produce_006_final-lesson_buff"}
      }
    }
  },
  "consult": {
    "upgrade": {"base_cost": 100, "step_cost": 25, "max_per_visit": 1},
    "delete": {"base_cost": 100, "step_cost": 25, "max_per_visit": 1},
    "card_prices": {"R": 50, "SR": 85, "SSR": 140},
    "drink_prices": {"R": 30, "SR": 50, "SSR": 80}
  },
  "events": {
    "suggestions": [
      {
        "id": "p_s_e_s-activity-early-plan1-heal",
        "kind": "activity",
        "phase": "early",
        "plan": "センス",
        "stat": null,
        "action": "get_lesson_buff",
        "p_point_cost": 80,
        "stamina_cost": 0,
        "always_successful": true,
        "success_rate": 1.0,
        "text": "最大体力の40%分回復 / Pドリンク（SR以上）を選択して獲得 / 集中関係のスキルカードを選択して獲得",
        "lines": ["最大体力の40%分回復", "Pドリンク（SR以上）を選択して獲得", "集中関係のスキルカードを選択して獲得"],
        "effects": [
          {"type": "stamina_recover_pct", "pct": 40.0},
          {"type": "drink_select", "min_rarity": "SR"},
          {"type": "card_select", "family": "lesson_buff"}
        ]
      },
      {
        "id": "p_s_e_s-school-early-plan1-vo100",
        "kind": "school",
        "phase": "early",
        "plan": "センス",
        "stat": "vo",
        "action": "change_lesson_buff",
        "p_point_cost": 0,
        "stamina_cost": 0,
        "always_successful": true,
        "success_rate": 1.0,
        "text": "ボーカル上昇+100 / スキルカードを選択して異なる集中関係のスキルカードにチェンジ",
        "lines": ["ボーカル上昇+100", "スキルカードを選択して異なる集中関係のスキルカードにチェンジ"],
        "effects": [
          {"type": "stat_gain", "stat": "vo", "min": 100, "max": 100},
          {"type": "card_change", "family": "lesson_buff"}
        ]
      }
    ]
  },
  "idols": {
    "i_card-fake-3-001": {
      "id": "i_card-fake-3-001",
      "character_id": "fake",
      "character_name": "架空花子",
      "card_name": "架空のステージ",
      "full_name": "架空花子【架空のステージ】",
      "rarity": "SSR",
      "plan": "センス",
      "specialty": "集中",
      "family": "lesson_buff",
      "base_stats": {"vo": 90, "da": 60, "vi": 75},
      "growth_rate_permil": {"vo": 240, "da": 80, "vi": 160},
      "stat_bias": ["vo", "vi", "da"],
      "stamina": 32,
      "signature_card_id": "p_card-fake-sig-1",
      "signature_card_name": "架空固有札",
      "signature_item_id": "p_item-fake-before",
      "signature_item_name": "架空Pアイテム",
      "signature_item_upgraded_id": "p_item-fake-after",
      "signature_item_upgraded_name": "架空Pアイテム+",
      "audition_difficulty_id": "p_step_audition_difficulty-fake"
    }
  }
}"#;

fn sense_stage_spec(drinks: Vec<String>) -> ProduceStageSpec {
    let deck = vec![
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
        "ポーズの基本",
        "ファンサ",
        "軽い足取り",
        "挑戦",
        "試行錯誤",
        "魅惑の視線",
        "ハイタッチ",
        "深呼吸",
        "静かな意志",
        "バズワード",
        "シュプレヒコール",
    ]
    .into_iter()
    .map(String::from)
    .collect();

    ProduceStageSpec {
        deck,
        stamina: 36,
        max_stamina: Some(36),
        mults: Some(StatMap::new(4.2, 2.8, 3.5)),
        turns: vec![
            TurnType::Vo,
            TurnType::Da,
            TurnType::Vi,
            TurnType::Vo,
            TurnType::Vi,
            TurnType::Da,
            TurnType::Vo,
            TurnType::Vi,
            TurnType::Vo,
            TurnType::Da,
            TurnType::Vi,
            TurnType::Vo,
        ],
        drinks,
        plan: Some("センス".to_string()),
        ..Default::default()
    }
}

#[test]
fn empty_master_handles_all_queries_gracefully() {
    let m = ProduceMaster::from_json("{}").unwrap();
    assert_eq!(m.stat_cap(), 3000);
    assert!(m.week_schedule(4).is_none());
    assert!(m.lesson_spec(Some(4), false, None, None).is_none());
    assert!(m.exam_spec("final", None, None, None).is_none());
    assert!(m.consult_cost("upgrade", 0, None).is_none());
    assert!(m.event_choice_effects("ボーカル上昇+100", None, None, None, 0.55, 1).is_empty());
    assert!(m.idol_plan("架空花子").is_none());
    assert!(m.rank_for_score(10_000).is_none());
}

#[test]
fn master_queries_match_spec_exactly() {
    let m = ProduceMaster::from_json(SYNTHETIC_MASTER_JSON).unwrap();
    assert_eq!(m.scenario_meta().id, "produce-006");
    assert_eq!(m.stat_cap(), 3000);
    assert_eq!(m.total_weeks(), 18);
    assert_eq!(m.midterm_week(), 10);

    let w4 = m.week_schedule(4).unwrap();
    assert_eq!(w4.lesson_tier, Some(1));
    assert!(m.week_schedule(99).is_none());

    let norm = m.lesson_spec(Some(4), false, Some("集中"), None).unwrap();
    assert_eq!(norm.tier, 1);
    assert_eq!(norm.turns, 8);
    assert_eq!(norm.clear_score, 60);
    assert_eq!(norm.perfect_score, 120);
    assert_eq!(norm.gimmicks.len(), 1);
    assert_eq!(norm.gimmicks[0]["turn"], 4);

    let sp = m.lesson_spec(Some(4), true, None, None).unwrap();
    assert_eq!(sp.kind, "sp");
    assert_eq!(sp.clear_score, 85);
    assert_eq!(sp.perfect_score, 160);
    assert!(m.lesson_spec(Some(1), false, None, None).is_none());
    assert!(m.lesson_spec(None, false, None, Some(1)).is_some());

    let mid = m.exam_spec("midterm", Some("架空花子"), None, None).unwrap();
    assert_eq!(mid.turns, 10);
    assert_eq!(mid.target_score(1), Some(12001));
    assert_eq!(mid.target_score(3), Some(5001));
    // curve ‰ 4000 / 2000 / 3000; Vo and Vi under criteria → factor 1000 − 175 − 125 = 700;
    // % = ceil((base·0.7 + 1000) / 10) = 380 / 240 / 310, × 1.5 (PRODUCE_EXAM_MULT_SCALE).
    assert_eq!(mid.score_mults(250.0, 250.0, 250.0), StatMap::new(5.7, 3.6, 4.65));

    let fin = m.exam_spec("最終試験", Some("i_card-fake-3-001"), None, None).unwrap();
    assert_eq!(fin.turns, 12);
    assert_eq!(fin.target_score(1), Some(180001));
    // ‰ 8000 / 500 / 2250, factor 1000 − 175 − 250 − 175 = 400 → % 420 / 120 / 190, × 1.5.
    assert_eq!(fin.score_mults(1000.0, 0.0, 500.0), StatMap::new(6.3, 1.8, 2.85));
    // Every stat at its criterion: no shortfall, ‰ 8000 / 4000 / 4000 → % 900 / 500 / 500, × 1.5.
    assert_eq!(fin.score_mults(2000.0, 1000.0, 1000.0), StatMap::new(13.5, 7.5, 7.5));
    // Turn types follow the 審査基準 weights (Vo .5 / Da .25 / Vi .25), not the player's multipliers.
    let tt = gk_produce::exam_turns(fin.weights, 12);
    assert_eq!(tt.len(), 12);
    assert_eq!(tt.iter().filter(|t| t.as_str() == "vo").count(), 6);

    assert_eq!(m.consult_cost("upgrade", 0, None), Some(100));
    assert_eq!(m.consult_cost("upgrade", 2, None), Some(150));
    assert_eq!(m.consult_cost("削除", 1, None), Some(125));
    assert_eq!(m.consult_cost("card", 0, Some("SSR")), Some(140));
    assert_eq!(m.consult_cost("drink", 0, Some("SR")), Some(50));
    assert_eq!(m.consult_cost("unknown", 0, None), None);

    assert_eq!(m.rank_for_score(0).as_deref(), Some("F"));
    assert_eq!(m.rank_for_score(10500).as_deref(), Some("A"));
    assert_eq!(m.rank_for_score(13000).as_deref(), Some("S"));
    assert_eq!(m.rank_for_score(28000).as_deref(), Some("SSSS"));

    for q in ["i_card-fake-3-001", "架空花子【架空のステージ】", "架空のステージ", "架空花子", "fake"] {
        let info = m.idol_plan(q).unwrap_or_else(|| panic!("missing idol for {q}"));
        assert_eq!(info.plan, "センス");
        assert_eq!(info.specialty, "集中");
        assert_eq!(info.stat_bias, vec!["vo", "vi", "da"]);
    }

    let w = idol_stat_weights("架空花子", &m).unwrap();
    assert_eq!(w, StatMap::new(1.5, 0.75, 0.75));

    let ev = m.event_choice_effects(
        "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得",
        Some("activity"),
        Some("early"),
        Some("センス"),
        0.55,
        1,
    );
    assert_eq!(ev.len(), 1);
    assert_eq!(ev[0].p_point_cost, 80);
    assert_eq!(ev[0].score, 1.0);
}

#[test]
fn idol_plan_strips_brackets_and_resolves_exact_card_names() {
    let m = ProduceMaster::from_json(
        r#"{
          "idols": {
            "i_card-kllj-3-000": {
              "id": "i_card-kllj-3-000",
              "character_id": "kllj",
              "character_name": "葛城リーリヤ",
              "card_name": "白線",
              "full_name": "葛城リーリヤ【白線】",
              "rarity": "SSR",
              "plan": "ロジック",
              "specialty": "好印象",
              "family": "review"
            },
            "i_card-kllj-3-022": {
              "id": "i_card-kllj-3-022",
              "character_id": "kllj",
              "character_name": "葛城リーリヤ",
              "card_name": "Agitato",
              "full_name": "葛城リーリヤ【Agitato】",
              "rarity": "SSR",
              "plan": "センス",
              "specialty": "好調",
              "family": "parameter_buff"
            },
            "i_card-ssmk-3-000": {
              "id": "i_card-ssmk-3-000",
              "character_id": "ssmk",
              "character_name": "紫雲清夏",
              "card_name": "Tame-Lie-One-Step",
              "full_name": "紫雲清夏【Tame-Lie-One-Step】",
              "rarity": "SSR",
              "plan": "センス",
              "specialty": "集中",
              "family": "lesson_buff"
            },
            "i_card-ssmk-3-001": {
              "id": "i_card-ssmk-3-001",
              "character_id": "ssmk",
              "character_name": "紫雲清夏",
              "card_name": "キミとセミブルー",
              "full_name": "紫雲清夏【キミとセミブルー】",
              "rarity": "SSR",
              "plan": "ロジック",
              "specialty": "やる気",
              "family": "card_play_aggressive"
            }
          }
        }"#,
    )
    .unwrap();

    // Bracketed card-only OCR boxes resolve cleanly to the exact card.
    assert_eq!(m.idol_plan("[Agitato]").unwrap().id, "i_card-kllj-3-022");
    assert_eq!(m.idol_plan("【Agitato】").unwrap().id, "i_card-kllj-3-022");
    assert_eq!(
        m.idol_plan("[キミとセミブルー]").unwrap().id,
        "i_card-ssmk-3-001"
    );

    // Combined character + bracketed card queries resolve to the exact card (not default SSR).
    assert_eq!(
        m.idol_plan("紫雲清夏【キミとセミブルー】").unwrap().id,
        "i_card-ssmk-3-001"
    );
    assert_eq!(
        m.idol_plan("紫雲 清夏[キミとセミブルー]").unwrap().id,
        "i_card-ssmk-3-001"
    );
    assert_eq!(
        m.idol_plan("葛城 リーリヤ【Agitato】").unwrap().id,
        "i_card-kllj-3-022"
    );
    assert_eq!(
        m.idol_plan("紫雲清夏【Tame-Lie-One-Step】").unwrap().id,
        "i_card-ssmk-3-000"
    );
}

#[test]
fn real_hajime_legend_master_loads_if_present() {
    let Some(path) = find_real_master_json() else {
        return;
    };
    let m = ProduceMaster::from_file(&path).unwrap();
    assert_eq!(m.scenario_meta().id, "produce-006");
    assert_eq!(m.stat_cap(), 3000);
    assert_eq!(m.schedule.len(), 18);
    assert_eq!(m.events.suggestions.len(), 132);
    assert!(m.idols.len() >= 150);
    assert_eq!(m.rank_for_score(26_000).as_deref(), Some("SSSS"));

    let kotone_w = idol_stat_weights("藤田ことね", &m).unwrap();
    assert!(kotone_w.da > kotone_w.vi && kotone_w.vi > kotone_w.vo);
    let temari_w = idol_stat_weights("月村手毬", &m).unwrap();
    assert!(temari_w.vo > temari_w.da);
}

#[test]
fn default_turns_and_fallback_mults_match_python() {
    let mults = fallback_stat_mults(StatMap::new(650.0, 900.0, 720.0));
    assert!(mults.da > mults.vi && mults.vi > mults.vo && mults.vo > 1.0);
    let turns = default_turns(mults, 10);
    assert_eq!(turns.len(), 10);
    assert_eq!(&turns[7..10], &[TurnType::Vo, TurnType::Vi, TurnType::Da]);
}

#[test]
fn unique_card_deduplication_and_upgrade_replacement() {
    let cards = load_cards(&rules_dir()).unwrap();
    let custom = std::collections::BTreeMap::new();
    let deck = vec!["国民的アイドル".to_string(), "アピールの基本".to_string()];
    // Adding same unique base card keeps deck length unchanged
    let d1 = add_card_to_deck(&deck, "国民的アイドル", &cards, &custom);
    assert_eq!(d1, deck);
    // Adding upgraded unique card replaces un-upgraded copy in place
    let d2 = add_card_to_deck(&deck, "国民的アイドル+", &cards, &custom);
    assert_eq!(d2, vec!["国民的アイドル+".to_string(), "アピールの基本".to_string()]);
}

#[test]
fn drink_reserve_forecasts_scheduled_rewards_and_respects_capacity() {
    use gk_produce::pick::drink_reserve;

    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let mut m = ProduceMaster::from_json(SYNTHETIC_MASTER_JSON).unwrap();
    for week in [7, 12, 14, 16] {
        let mut row = m.week_schedule(4).unwrap().clone();
        row.week = week;
        m.schedule.push(row);
    }
    let opts = RolloutOptions { deals: 3, seed0: 2, workers: 1 };
    let mut spec = sense_stage_spec(vec!["初星水".into()]);
    spec.week = Some(4);
    let price = |s: &ProduceStageSpec| {
        drink_reserve(s, &cards, &drinks, Some(&m), opts, None).unwrap()
    };
    let sparse = price(&spec);
    assert_eq!(sparse.exam_kind, "midterm");
    assert_eq!(sparse.offer_weeks, [4, 7]);
    assert_eq!(sparse.capacity, 3);
    assert_eq!(sparse.drink_values, sparse.exam_values);
    assert_eq!(sparse.replacement_chance, [0.0]);
    spec.week = Some(12);
    spec.drinks.extend(["ブーストエキス".into(), "センブリソーダ".into()]);
    let full = price(&spec);
    assert_eq!(full.exam_kind, "final");
    assert_eq!(full.offer_weeks, [12, 14, 16]);
    assert_eq!(full.drinks, spec.drinks);
    assert_eq!(full, price(&spec));
    assert!(full.exam_values.iter().any(|v| *v > 0.0));
    assert!(full.drink_values.iter().zip(&full.exam_values).all(|(v, raw)| *v >= 0.0 && *v <= *raw + 1e-9));
    assert!(full.drink_values.iter().zip(&full.exam_values).any(|(v, raw)| *v < *raw));
    assert!(full.replacement_chance.iter().any(|p| *p > 0.0));
}

#[test]
fn rank_cards_upgrades_deletes_drinks_and_eval_deck() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let spec = sense_stage_spec(vec![]);
    let opts = RolloutOptions {
        deals: 16,
        seed0: 5000,
        workers: 2,
    };

    // eval_deck deterministic
    let r1 = eval_deck(&spec, &cards, &drinks, None, opts, None).unwrap();
    let r2 = eval_deck(&spec, &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(r1.scores, r2.scores);
    assert!(r1.mean > 0.0);

    // rank_cards: strong SSR beats weak basic
    let card_cands = vec![
        "国民的アイドル+".to_string(),
        "魅惑の視線+".to_string(),
        "アピールの基本".to_string(),
    ];
    let ranked = rank_cards(&spec, &card_cands, true, &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(ranked.len(), 4);
    let ssr = ranked.iter().find(|r| r.candidate.as_deref() == Some("国民的アイドル+")).unwrap();
    let basic = ranked.iter().find(|r| r.candidate.as_deref() == Some("アピールの基本")).unwrap();
    let skip = ranked.iter().find(|r| r.candidate.is_none()).unwrap();
    assert_eq!(skip.delta_vs_base, 0.0);
    assert_eq!(skip.win_rate_vs_base, 0.5);
    assert!(ssr.delta_vs_base > basic.delta_vs_base);

    // rank_cards with drinks present (multi-threaded pure Rust path)
    let spec_drinks = sense_stage_spec(vec!["初星水".to_string()]);
    let ranked_d = rank_cards(
        &spec_drinks,
        &card_cands[..2],
        false,
        &cards,
        &drinks,
        None,
        RolloutOptions { deals: 8, seed0: 5000, workers: 2 },
        None,
    )
    .unwrap();
    assert_eq!(ranked_d.len(), 2);

    // rank_upgrades explicit & error on missing card
    let upgs = vec!["ファンサ".to_string(), "魅惑の視線".to_string(), "アピールの基本".to_string()];
    let r_up = rank_upgrades(&spec, Some(&upgs), &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(r_up.len(), 3);
    assert!(r_up[0].delta_vs_base > 0.0);
    let err = rank_upgrades(&spec, Some(&["可愛い仕草".to_string()]), &cards, &drinks, None, opts, None);
    assert!(matches!(err, Err(ProduceError::CardNotInDeck(_))));

    // rank_deletes
    let dels = vec!["アピールの基本".to_string(), "ファンサ".to_string()];
    let r_del = rank_deletes(&spec, Some(&dels), true, &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(r_del.len(), 3);

    // rank_drinks empty slots & full slots replacement
    let drink_cands = vec!["初星水".to_string(), "ブーストエキス".to_string(), "センブリソーダ".to_string()];
    let r_dr = rank_drinks(&spec, &drink_cands, 3, true, &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(r_dr.len(), 4);
    assert!(r_dr[0].candidate.is_some());
    assert!(r_dr[0].delta_vs_base > 0.0);

    let full_spec = sense_stage_spec(vec![
        "烏龍茶".to_string(),
        "烏龍茶".to_string(),
        "リカバリドリンク".to_string(),
    ]);
    let r_full = rank_drinks(
        &full_spec,
        &["ブーストエキス".to_string(), "センブリソーダ".to_string()],
        3,
        true,
        &cards,
        &drinks,
        None,
        RolloutOptions { deals: 12, seed0: 5000, workers: 2 },
        None,
    )
    .unwrap();
    assert_eq!(r_full.len(), 5);
    assert!(r_full[0].replace_slot.is_some());
    assert!(r_full[0].delta_vs_base > 0.0);

    let bad_dr = rank_drinks(
        &spec,
        &["存在しないドリンク".to_string()],
        3,
        true,
        &cards,
        &drinks,
        None,
        opts,
        None,
    );
    assert!(matches!(bad_dr, Err(ProduceError::UnknownDrinks(_))));
}

#[test]
fn rank_cards_with_real_q_v2_model_if_present() {
    let Some(model_path) = find_q_v2_npz() else {
        return;
    };
    let model = DistillModel::load(&model_path).unwrap();
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let spec = sense_stage_spec(vec!["初星水".to_string()]);
    let cands = vec!["国民的アイドル+".to_string(), "アピールの基本".to_string()];
    let opts = RolloutOptions {
        deals: 12,
        seed0: 5000,
        workers: 2,
    };
    let ranked = rank_cards(&spec, &cands, true, &cards, &drinks, None, opts, Some(&model)).unwrap();
    assert_eq!(ranked.len(), 3);
    let ssr = ranked.iter().find(|r| r.candidate.as_deref() == Some("国民的アイドル+")).unwrap();
    let basic = ranked.iter().find(|r| r.candidate.as_deref() == Some("アピールの基本")).unwrap();
    assert!(ssr.delta_vs_base > basic.delta_vs_base);
}

#[test]
fn recommend_week_action_and_event_choices() {
    let m = ProduceMaster::from_json(SYNTHETIC_MASTER_JSON).unwrap();

    // 1. Low stamina -> rest
    let low_hp = WeekStatus {
        week: 4,
        total_weeks: Some(12),
        stamina: Some(8),
        max_stamina: Some(40),
        stats: StatMap::new(300.0, 250.0, 280.0),
        p_points: 90,
        ..Default::default()
    };
    let opts = vec![
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("vo".into()), sp: true, ..Default::default() },
        WeekOptionInput { kind: Some("rest".into()), ..Default::default() },
    ];
    let rec = recommend_week_action(&low_hp, &opts, Some(&m), WeekHeuristicParams::default()).unwrap();
    assert_eq!(rec.kind, "rest");
    assert_eq!(rec.best_index, 1);

    // 2. Legend 3000 stat cap avoids nearly-capped stat (old rule and StatPlanner alike)
    let capped = WeekStatus {
        week: 14,
        difficulty: Some("legend".into()),
        idol: Some("架空花子".into()),
        stamina: Some(32),
        max_stamina: Some(40),
        stats: StatMap::new(2980.0, 1400.0, 1350.0),
        p_points: 80,
        ..Default::default()
    };
    let opts2 = vec![
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("vo".into()), sp: true, ..Default::default() },
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("da".into()), sp: false, ..Default::default() },
        WeekOptionInput { kind: Some("rest".into()), ..Default::default() },
    ];
    for params in [WeekHeuristicParams::default(), WeekHeuristicParams { use_stat_plan: false, ..WeekHeuristicParams::default() }] {
        let rec2 = recommend_week_action(&capped, &opts2, Some(&m), params).unwrap();
        assert_eq!(rec2.kind, "lesson");
        assert_eq!(rec2.stat.as_deref(), Some("da"), "{params:?}: {rec2:?}");
    }

    // 3. Event choice scoring: low HP prefers recovery; tooltip trouble penalty penalizes bad choice
    let low_ev_state = EventEvalState {
        stamina: 8,
        max_stamina: 40,
        p_points: 100,
        drinks_count: 0,
        max_drinks: 3,
        stats: StatMap::new(400.0, 400.0, 400.0),
        stat_weights: StatMap::new(1.5, 0.75, 0.75),
        stat_cap: 3000.0,
        week: 1,
        plan: Some("センス".into()),
        family: Some("lesson_buff".into()),
        event_phase: Some("early".into()),
    };
    let choices = vec![
        EventChoiceInput {
            text: "ボーカル上昇+100 / スキルカードを選択して異なる集中関係のスキルカードにチェンジ".into(),
            tooltip: None,
        },
        EventChoiceInput {
            text: "最大体力の40%分回復 / Pドリンク（SR以上）を選択して獲得 / 集中関係のスキルカードを選択して獲得".into(),
            tooltip: None,
        },
    ];
    // A class and an outing never appear together. Cross-kind evidence
    // must not receive a score just because the effect text is identical.
    let school = rank_event_choices(&choices, &low_ev_state, Some(&m));
    assert_eq!(school[0].choice_index, 0);
    assert!(school[0].trouble_penalty);
    assert_eq!(school[1].score, None);
    let mut outing = m.clone();
    outing.schedule[0].steps = vec!["activity".into()];
    let ranked_ev = rank_event_choices(&choices, &low_ev_state, Some(&outing));
    assert_eq!(ranked_ev[0].choice_index, 1);
    assert!(ranked_ev[0].score.unwrap() > 100.0);
    assert!(ranked_ev[0].matched_effect_id.is_some());
    assert_eq!(ranked_ev[1].score, None);
    let mut wrong_plan = low_ev_state.clone();
    wrong_plan.plan = Some("ロジック".into());
    assert!(rank_event_choices(&choices, &wrong_plan, Some(&m)).iter().all(|r| r.score.is_none()));
    let mut duplicate = m.clone();
    duplicate.events.suggestions.push(m.events.suggestions[1].clone());
    assert_eq!(rank_event_choices(&choices, &low_ev_state, Some(&duplicate))[0].score, None);
    let mut capped = low_ev_state.clone();
    capped.stats.vo = capped.stat_cap;
    assert_eq!(score_event_choice("Vo+40", None, &capped, None).score, Some(0.0));
    assert_eq!(score_event_choice("知らない", None, &capped, None).score, None);

    let tip_bad = score_event_choice("強引に練習する", Some("トラブル追加"), &low_ev_state, Some(&m));
    let tip_ok = score_event_choice("落ち着いて整える", Some("Vo+40"), &low_ev_state, Some(&m));
    assert!(tip_bad.trouble_penalty);
    assert!(tip_ok.score > tip_bad.score);
}

#[test]
fn rank_cards_starter_sense_deck_values_active_finishers() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let starter_deck: Vec<String> = [
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "アピールの基本",
        "ポーズの基本",
        "ポーズの基本",
    ]
    .into_iter()
    .map(String::from)
    .collect();

    let spec = ProduceStageSpec {
        deck: starter_deck,
        stamina: 30,
        max_stamina: Some(30),
        stats: Some(StatMap::new(100.0, 100.0, 100.0)),
        turn_count: Some(10),
        plan: Some("センス".to_string()),
        ..Default::default()
    };
    let cands: Vec<String> = [
        "王者の風格",
        "天下無双",
        "舞台の支配者",
        "最高傑作",
        "魅惑の視線+",
        "シュプレヒコール+",
        "静かな意志+",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let opts = RolloutOptions {
        deals: 24,
        seed0: 5000,
        workers: 2,
    };

    let ranked = rank_cards(&spec, &cands, true, &cards, &drinks, None, opts, None).unwrap();
    let ranked2 = rank_cards(&spec, &cands, true, &cards, &drinks, None, opts, None).unwrap();
    assert_eq!(ranked, ranked2, "rank_cards must be deterministic");

    let by_name = |name: &str| {
        ranked
            .iter()
            .find(|r| r.candidate.as_deref() == Some(name))
            .unwrap_or_else(|| panic!("missing candidate {name}"))
    };

    // Scaling Active finishers & resource-gated payoffs must NOT score negative on a bare starter deck.
    for name in ["舞台の支配者", "最高傑作", "天下無双", "魅惑の視線+", "シュプレヒコール+"] {
        let ev = by_name(name);
        assert!(
            ev.delta_vs_base > 0.0,
            "expected {name} to have positive delta on starter Sense deck, got {:.2} (full: {ranked:#?})",
            ev.delta_vs_base
        );
    }
}

#[test]
fn developed_final_offers_match_the_same_decks_played_directly() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let mut spec = sense_stage_spec(vec![]);
    spec.exam_kind = Some("final".into());
    spec.deck = [
        "静かな意志+", "静かな意志", "眠気", "最高傑作", "魅惑のパフォーマンス+", "覚醒+",
        "至高のエンタメ+", "シュプレヒコール+", "準備運動+", "勢い任せ+", "エキサイト+",
        "無自覚チャーム+", "国民的アイドル+", "鳴り止まない拍手+", "なりきりデビル+",
        "スポットライト", "ひと呼吸+", "大声援", "アイドル宣言", "一発勝負", "存在感+",
        "始まりの合図", "楽観的", "スリリング",
    ].into_iter().map(String::from).collect();
    let opts = RolloutOptions { deals: 8, seed0: 10501, workers: 1 };
    let candidates = ["静かな意志", "バズワード", "大声援"].map(String::from);
    let base = eval_deck(&spec, &cards, &drinks, None, opts, None).unwrap();
    let ranked = rank_cards(&spec, &candidates, true, &cards, &drinks, None, opts, None).unwrap();
    for option in &ranked {
        let mut chosen = spec.clone();
        if let Some(ref name) = option.candidate {
            chosen.deck.push(name.clone());
        }
        let added = eval_deck(&chosen, &cards, &drinks, None, opts, None).unwrap();
        assert_eq!(option.mean_score, added.mean);
        assert!((option.delta_vs_base - (added.mean - base.mean)).abs() < 1e-6);
        // Removing the same card must undo the gain, even for a unique SSR.
        if option.candidate.as_deref() == Some("バズワード") {
            let deleted = rank_deletes(
                &chosen, Some(&["バズワード".into()]), false, &cards, &drinks, None, opts, None,
            ).unwrap();
            assert_eq!(deleted[0].mean_score, base.mean);
            assert_eq!(deleted[0].delta_vs_base, -option.delta_vs_base);
        }
    }
}

#[test]
fn rank_cards_penalizes_third_duplicate_mental_card_vs_active_finisher() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let deck: Vec<String> = [
        "表情の基本",
        "リアクションの基本",
        "ステージングの基本",
        "振る舞いの基本",
        "アピールの基本",
        "ポーズの基本",
        "静かな意志+",
        "静かな意志+",
        "深呼吸+",
        "存在感+",
        "魅惑の視線+",
        "王者の風格",
        "ファンサ+",
        "軽い足取り+",
    ]
    .into_iter()
    .map(String::from)
    .collect();

    let spec = ProduceStageSpec {
        deck,
        stamina: 36,
        max_stamina: Some(36),
        mults: Some(StatMap::new(4.2, 2.8, 3.5)),
        turn_count: Some(12),
        plan: Some("センス".to_string()),
        ..Default::default()
    };
    let cands = vec![
        "静かな意志+".to_string(),
        "舞台の支配者".to_string(),
        "ハイタッチ+".to_string(),
    ];
    let opts = RolloutOptions {
        deals: 24,
        seed0: 5000,
        workers: 2,
    };

    let ranked = rank_cards(&spec, &cands, true, &cards, &drinks, None, opts, None).unwrap();
    let by_name = |name: &str| {
        ranked
            .iter()
            .find(|r| r.candidate.as_deref() == Some(name))
            .unwrap()
    };

    let third_mental = by_name("静かな意志+");
    let finisher_legend = by_name("舞台の支配者");
    let finisher_active = by_name("ハイタッチ+");
    assert!(
        finisher_legend.delta_vs_base > third_mental.delta_vs_base,
        "expected 舞台の支配者 ({:.2}) to beat 3rd 静かな意志+ ({:.2})",
        finisher_legend.delta_vs_base,
        third_mental.delta_vs_base
    );
    assert!(
        finisher_active.delta_vs_base > third_mental.delta_vs_base,
        "expected ハイタッチ+ ({:.2}) to beat 3rd 静かな意志+ ({:.2})",
        finisher_active.delta_vs_base,
        third_mental.delta_vs_base
    );
}

#[test]
fn rank_deletes_protects_unique_ssr_signature_card_over_basic_cards() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let deck: Vec<String> = [
        "ステージングの基本",
        "ステップの基本",
        "ステップの基本",
        "視線の基本",
        "思考の基本",
        "無自覚チャーム",
    ]
    .into_iter()
    .map(String::from)
    .collect();

    let spec = ProduceStageSpec {
        deck,
        stamina: 36,
        max_stamina: Some(36),
        stats: Some(StatMap::new(100.0, 120.0, 140.0)),
        turn_count: Some(12),
        plan: Some("センス".to_string()),
        week: Some(2),
        ..Default::default()
    };
    let removable: Vec<String> = [
        "無自覚チャーム",
        "ステージングの基本",
        "ステップの基本",
        "視線の基本",
        "思考の基本",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    let opts = RolloutOptions {
        deals: 24,
        seed0: 5000,
        workers: 2,
    };

    let ranked =
        rank_deletes(&spec, Some(&removable), false, &cards, &drinks, None, opts, None).unwrap();
    assert!(!ranked.is_empty());
    let top = ranked[0].candidate.as_deref().unwrap();
    assert_ne!(
        top, "無自覚チャーム",
        "unique SSR signature card must never be #1 deletion/change candidate: {ranked:?}"
    );
    assert!(
        top.contains("の基本"),
        "expected a Basic card as #1 deletion/change candidate, got {top} ({ranked:?})"
    );
    let sig_delta = ranked
        .iter()
        .find(|r| r.candidate.as_deref() == Some("無自覚チャーム"))
        .unwrap()
        .delta_vs_base;
    for row in &ranked {
        if row.candidate.as_deref().is_some_and(|n| n.contains("の基本")) {
            assert!(
                row.delta_vs_base > sig_delta,
                "expected {} ({:.2}) to rank ahead of 無自覚チャーム ({:.2}) for deletion",
                row.candidate.as_deref().unwrap(),
                row.delta_vs_base,
                sig_delta
            );
        }
    }
}

#[test]
fn legend_week8_consult_and_sp_lesson_masterdata_tier_gains_end_to_end() {
    let m = ProduceMaster::from_json(
        r#"{
          "scenario": {
            "id": "produce-006",
            "name": "レジェンド",
            "total_weeks": 18,
            "midterm_week": 10,
            "final_week": 18,
            "stat_cap": 3000
          },
          "schedule": [
            {"week": 4, "phase": "early", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 1, "exam_kind": null, "event_phase": null},
            {"week": 7, "phase": "early", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 2, "exam_kind": null, "event_phase": null},
            {"week": 8, "phase": "early", "steps": ["consult"], "labels": ["相談"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 9, "phase": "early", "steps": ["special_guidance"], "labels": ["特別指導"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 10, "phase": "midterm", "steps": ["midterm_exam"], "labels": ["中間試験"], "lesson_tier": null, "exam_kind": "midterm", "event_phase": null},
            {"week": 12, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 3, "exam_kind": null, "event_phase": null},
            {"week": 14, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 4, "exam_kind": null, "event_phase": null},
            {"week": 16, "phase": "late", "steps": ["legend_lesson"], "labels": ["レジェンドレッスン"], "lesson_tier": 5, "exam_kind": null, "event_phase": null},
            {"week": 17, "phase": "late", "steps": ["consult", "special_guidance"], "labels": ["相談", "特別指導"], "lesson_tier": null, "exam_kind": null, "event_phase": null},
            {"week": 18, "phase": "final", "steps": ["final_exam"], "labels": ["最終試験"], "lesson_tier": null, "exam_kind": "final", "event_phase": null}
          ],
          "lessons": {
            "tiers": {
              "1": {"tier": 1, "week": 4, "turns": 8, "normal": {"clear_score": 60, "perfect_score": 120, "stat_gain_perfect": 120}, "sp": {"clear_score": 85, "perfect_score": 160, "stat_gain_perfect": 160}},
              "2": {"tier": 2, "week": 7, "turns": 8, "normal": {"clear_score": 80, "perfect_score": 160, "stat_gain_perfect": 160}, "sp": {"clear_score": 105, "perfect_score": 210, "stat_gain_perfect": 210}},
              "3": {"tier": 3, "week": 12, "turns": 8, "normal": {"clear_score": 120, "perfect_score": 240, "stat_gain_perfect": 240}, "sp": {"clear_score": 155, "perfect_score": 310, "stat_gain_perfect": 310}},
              "4": {"tier": 4, "week": 14, "turns": 8, "normal": {"clear_score": 190, "perfect_score": 380, "stat_gain_perfect": 380}, "sp": {"clear_score": 230, "perfect_score": 460, "stat_gain_perfect": 460}},
              "5": {"tier": 5, "week": 16, "turns": 8, "normal": {"clear_score": 315, "perfect_score": 630, "stat_gain_perfect": 630}, "sp": {"clear_score": 355, "perfect_score": 710, "stat_gain_perfect": 710}}
            }
          }
        }"#,
    )
    .unwrap();

    // 1. Android Week 8 (`中間まで 2週`, stamina 18/40, P-points 700 shifted to cy=0.135):
    //    Must parse p_points=700, next_is_oikomi=false, and pick `consult` instead of `rest`.
    let w8_scene = vec![
        SceneItem::with_box("text", "中間まで 2週", [0.05, 0.07, 0.25, 0.04]),
        SceneItem::with_box("text", "18/40", [0.45, 0.08, 0.15, 0.03]),
        SceneItem::with_box("text", "700", [0.50, 0.12, 0.09, 0.03]), // cy = 0.135
        SceneItem::with_box("button", "相談", [0.30, 0.74, 0.22, 0.06]),
        SceneItem::with_box("button", "休む", [0.64, 0.74, 0.22, 0.06]),
    ];
    let parsed_w8 = parse_week_status(&w8_scene, 18, 10);
    assert_eq!(parsed_w8.week, Some(8));
    assert_eq!(parsed_w8.p_points, Some(700));
    assert!(!parsed_w8.next_is_oikomi);

    let to_inputs = |opts: &[gk_produce::ParsedWeekOption]| -> Vec<WeekOptionInput> {
        opts.iter()
            .map(|o| WeekOptionInput {
                kind: Some(o.kind.clone()),
                stat: o.stat.clone(),
                sp: o.sp,
                stamina_cost: o.stamina_cost,
                expected_gain: o.expected_gain,
                raw_label: None,
            })
            .collect()
    };

    let status_w8 = WeekStatus {
        week: parsed_w8.week.unwrap(),
        total_weeks: Some(parsed_w8.total_weeks),
        midterm_week: Some(parsed_w8.midterm_week),
        weeks_to_exam: parsed_w8.weeks_to_exam,
        difficulty: Some("legend".into()),
        stamina: parsed_w8.stamina,
        max_stamina: parsed_w8.max_stamina,
        stats: StatMap::new(500.0, 480.0, 520.0),
        p_points: parsed_w8.p_points.unwrap_or(0),
        next_is_oikomi: parsed_w8.next_is_oikomi,
        next_is_exam: parsed_w8.next_is_exam,
        ..Default::default()
    };
    let rec_w8 = recommend_week_action(
        &status_w8,
        &to_inputs(&parsed_w8.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w8.kind, "consult", "W8 with 700P must choose 相談 over 休む: {rec_w8:?}");

    // Defense-in-depth: even if caller mistakenly passes next_is_oikomi=true on Legend W8,
    // `recommend_week_action` checks `master.week_schedule(9)` (特別指導) and still chooses `consult`.
    let mut forced_flag = status_w8.clone();
    forced_flag.next_is_oikomi = true;
    let rec_w8_forced = recommend_week_action(
        &forced_flag,
        &to_inputs(&parsed_w8.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w8_forced.kind, "consult");

    // 2. Android Week 16 (Tier 5: SP +710 vs Normal +630) with floating `SP` badge above Da.レッス:
    //    `parse_week_status` sets sp=true and expected_gain=None so `recommend_week_action` uses
    //    `master.lesson_spec(16, true)` (+710) and strongly prefers SP Da over normal Vo and consult.
    let w16_scene = vec![
        SceneItem::with_box("text", "最終まで 2週", [0.05, 0.07, 0.25, 0.04]),
        SceneItem::with_box("text", "26/40", [0.45, 0.08, 0.15, 0.03]),
        SceneItem::with_box("text", "620", [0.50, 0.113, 0.09, 0.03]), // cy = 0.128
        SceneItem::with_box("text", "SP", [0.455, 0.720, 0.075, 0.030]),
        SceneItem::with_box("text", "Vo.レッスン", [0.176, 0.831, 0.193, 0.025]),
        SceneItem::with_box("text", "Da.レッス", [0.398, 0.830, 0.202, 0.028]),
        SceneItem::with_box("button", "相談", [0.680, 0.800, 0.200, 0.050]),
    ];
    let parsed_w16 = parse_week_status(&w16_scene, 18, 10);
    assert_eq!(parsed_w16.week, Some(16));
    assert_eq!(parsed_w16.p_points, Some(620));
    assert!(!parsed_w16.next_is_oikomi);
    let da_opt = parsed_w16
        .options
        .iter()
        .find(|o| o.stat.as_deref() == Some("da"))
        .unwrap();
    assert!(da_opt.sp);
    assert_eq!(da_opt.expected_gain, None);

    let status_w16 = WeekStatus {
        week: 16,
        total_weeks: Some(18),
        midterm_week: Some(10),
        weeks_to_exam: Some(2),
        difficulty: Some("legend".into()),
        stamina: parsed_w16.stamina,
        max_stamina: parsed_w16.max_stamina,
        stats: StatMap::new(1400.0, 1400.0, 1400.0),
        stat_weights: Some(StatMap::new(1.0, 1.0, 1.0)),
        p_points: parsed_w16.p_points.unwrap_or(0),
        next_is_oikomi: parsed_w16.next_is_oikomi,
        next_is_exam: parsed_w16.next_is_exam,
        ..Default::default()
    };
    let rec_w16 = recommend_week_action(
        &status_w16,
        &to_inputs(&parsed_w16.options),
        Some(&m),
        WeekHeuristicParams::default(),
    )
    .unwrap();
    assert_eq!(rec_w16.kind, "lesson");
    assert_eq!(rec_w16.stat.as_deref(), Some("da"));
    assert!(
        rec_w16.reason.contains("+710"),
        "W16 SP lesson must use masterdata tier-5 gain (+710), got: {}",
        rec_w16.reason
    );
    let vo_score = rec_w16
        .ranked
        .iter()
        .find(|r| r.kind == "lesson" && r.stat.as_deref() == Some("vo"))
        .unwrap();
    assert!(
        vo_score.reason.contains("+630"),
        "W16 normal lesson must use masterdata tier-5 gain (+630), got: {}",
        vo_score.reason
    );
    assert!(rec_w16.ranked[0].score > vo_score.score + 100.0);
}

#[test]
fn rank_customs_coupled_deals_deterministic_and_prefers_strong_customizations() {
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let spec = sense_stage_spec(vec![]);

    let make_fansa_rule = |stamina: i32, score_val: i32, extra_genki: Option<f64>| -> CardRule {
        let mut rules = vec![Effect::Score {
            value: score_val,
            times: 1,
            focus_mult: 1.0,
            good_mult: 1.0,
            enth_mult: 1.0,
            fp_pct: 0,
            per_used: None,
        }];
        if let Some(g) = extra_genki {
            rules.push(Effect::Gain {
                res: Resource::Genki,
                amount: g,
                mot_mult: 1.0,
                fixed: false,
                per_used: None,
                turns: None,
            });
        }
        CardRule {
            plan: "センス".to_string(),
            card_type: CardType::Active,
            rarity: "R".to_string(),
            upgraded: false,
            cost: Cost {
                stamina,
                ..Default::default()
            },
            flags: Vec::new(),
            use_if: Vec::new(),
            rules,
            rule_text: None,
            source_text: Vec::new(),
            status: Some("ok".to_string()),
            icon: None,
            alias_of: None,
            search_tag: String::new(),
        }
    };

    let variants: Vec<(String, CardRule)> = vec![
        ("パラメータ+".to_string(), make_fansa_rule(2, 24, None)),
        ("元気+".to_string(), make_fansa_rule(2, 10, Some(10.0))),
        ("消費体力減少".to_string(), make_fansa_rule(0, 10, None)),
        ("無変更".to_string(), make_fansa_rule(2, 10, None)),
    ];

    let opts = RolloutOptions {
        deals: 24,
        seed0: 5000,
        workers: 2,
    };

    let r1 = rank_customs(&spec, "ファンサ", &variants, true, &cards, &drinks, None, opts, None)
        .unwrap();
    let r2 = rank_customs(&spec, "ファンサ", &variants, true, &cards, &drinks, None, opts, None)
        .unwrap();
    assert_eq!(r1, r2, "rank_customs must be deterministic across coupled deals");
    assert_eq!(r1.len(), variants.len() + 1);

    // Sorted descending by delta_vs_base.
    for w in r1.windows(2) {
        assert!(w[0].delta_vs_base >= w[1].delta_vs_base);
    }

    let skip = r1.iter().find(|r| r.candidate.is_none()).unwrap();
    assert_eq!(skip.delta_vs_base, 0.0);
    assert_eq!(skip.win_rate_vs_base, 0.5);
    assert_eq!(skip.se, 0.0);

    // Identical-to-base variant must have exact 0 delta & 0.5 win-rate on coupled deals.
    let same = r1
        .iter()
        .find(|r| r.candidate.as_deref() == Some("無変更"))
        .unwrap();
    assert_eq!(same.delta_vs_base, 0.0);
    assert_eq!(same.win_rate_vs_base, 0.5);
    assert_eq!(same.se, 0.0);

    // Strong customization (`パラメータ+`) must clearly beat base with positive delta and >0.5 win rate.
    let param = r1
        .iter()
        .find(|r| r.candidate.as_deref() == Some("パラメータ+"))
        .unwrap();
    assert!(
        param.delta_vs_base > 0.0,
        "expected パラメータ+ delta > 0, got {:.2} (full: {r1:#?})",
        param.delta_vs_base
    );
    assert!(
        param.win_rate_vs_base > 0.5,
        "expected パラメータ+ win_rate > 0.5, got {:.3}",
        param.win_rate_vs_base
    );
    assert!(r1[0].delta_vs_base > 0.0);

    // allow_skip=false omits None row.
    let no_skip =
        rank_customs(&spec, "ファンサ", &variants, false, &cards, &drinks, None, opts, None)
            .unwrap();
    assert_eq!(no_skip.len(), variants.len());
    assert!(no_skip.iter().all(|r| r.candidate.is_some()));

    // Missing card returns CardNotInDeck.
    let missing = rank_customs(
        &spec,
        "可愛い仕草",
        &variants,
        true,
        &cards,
        &drinks,
        None,
        opts,
        None,
    );
    assert!(matches!(missing, Err(ProduceError::CardNotInDeck(_))));

    // Also works with P-drinks (multi-threaded pure-Rust path) and distilled q_v2 model if present.
    let spec_drinks = sense_stage_spec(vec!["初星水".to_string()]);
    let r_dr = rank_customs(
        &spec_drinks,
        "ファンサ",
        &variants[..2],
        true,
        &cards,
        &drinks,
        None,
        RolloutOptions {
            deals: 12,
            seed0: 5000,
            workers: 2,
        },
        None,
    )
    .unwrap();
    assert_eq!(r_dr.len(), 3);
    assert!(r_dr[0].delta_vs_base > 0.0);

    if let Some(model_path) = find_q_v2_npz() {
        let model = DistillModel::load(&model_path).unwrap();
        let r_m = rank_customs(
            &spec_drinks,
            "ファンサ",
            &variants[..3],
            true,
            &cards,
            &drinks,
            None,
            RolloutOptions {
                deals: 12,
                seed0: 5000,
                workers: 2,
            },
            Some(&model),
        )
        .unwrap();
        assert_eq!(r_m.len(), 4);
        let p_m = r_m
            .iter()
            .find(|r| r.candidate.as_deref() == Some("パラメータ+"))
            .unwrap();
        assert!(
            p_m.delta_vs_base > 0.0,
            "expected パラメータ+ delta > 0 with q_v2 model, got {:.2}",
            p_m.delta_vs_base
        );
    }
}

#[test]
fn recommend_challenge_p_items_agitato_liliya_and_all_families() {
    let agitato = IdolPlanInfo {
        id: "i_card-kllj-3-022".to_string(),
        character_id: "kllj".to_string(),
        character_name: "葛城リーリヤ".to_string(),
        card_name: "Agitato".to_string(),
        full_name: "葛城リーリヤ【Agitato】".to_string(),
        rarity: "SSR".to_string(),
        plan: "センス".to_string(),
        specialty: "好調".to_string(),
        family: "parameter_buff".to_string(),
        base_stats: StatInts::new(55, 55, 65),
        growth_rate_permil: StatInts::new(140, 160, 180),
        stat_bias: vec!["vi".to_string(), "da".to_string(), "vo".to_string()],
        ..Default::default()
    };
    assert_eq!(
        recommend_challenge_p_items(&agitato),
        vec![
            "メイクアップミラー".to_string(),
            "はつぼし手鏡（紫）".to_string(),
            "初星名刺ケース（橙）".to_string(),
        ]
    );
    assert_eq!(challenge_p_item_r_fallback(&agitato), "ビジュアルの教科書");

    // Verify against real masterdata when present.
    if let Some(path) = find_real_master_json() {
        let master = ProduceMaster::from_file(&path).unwrap();
        let real_agitato = master.idol_plan("i_card-kllj-3-022").unwrap();
        assert_eq!(
            recommend_challenge_p_items(real_agitato),
            vec![
                "メイクアップミラー".to_string(),
                "はつぼし手鏡（紫）".to_string(),
                "初星名刺ケース（橙）".to_string(),
            ]
        );
        assert_eq!(
            master.recommend_challenge_p_items("葛城リーリヤ【Agitato】"),
            Some(vec![
                "メイクアップミラー".to_string(),
                "はつぼし手鏡（紫）".to_string(),
                "初星名刺ケース（橙）".to_string(),
            ])
        );
    }

    // Lesson-buff (集中) with Da growth rate primary stat (no stat_bias).
    let sense_da = IdolPlanInfo {
        plan: "センス".to_string(),
        specialty: "集中".to_string(),
        family: "lesson_buff".to_string(),
        growth_rate_permil: StatInts::new(100, 220, 120),
        ..Default::default()
    };
    assert_eq!(
        recommend_challenge_p_items(&sense_da),
        vec![
            "ポータブルスピーカー".to_string(),
            "プロデュース本（紫）".to_string(),
            "初星名刺ケース（橙）".to_string(),
        ]
    );
    assert_eq!(challenge_p_item_r_fallback(&sense_da), "ダンスの教科書");

    // Logic (review) Vo primary.
    let logic_vo = IdolPlanInfo {
        plan: "ロジック".to_string(),
        specialty: "好印象".to_string(),
        family: "review".to_string(),
        growth_rate_permil: StatInts::new(240, 100, 120),
        ..Default::default()
    };
    assert_eq!(
        recommend_challenge_p_items(&logic_vo),
        vec![
            "ボイスレコーダー".to_string(),
            "初星チャーム（黄）".to_string(),
            "初星名刺ケース（白）".to_string(),
        ]
    );
    assert_eq!(challenge_p_item_r_fallback(&logic_vo), "ボーカルの教科書");

    // Anomaly (full_power) Vi primary.
    let anomaly_vi = IdolPlanInfo {
        plan: "アノマリー".to_string(),
        specialty: "全力".to_string(),
        family: "full_power".to_string(),
        stat_bias: vec!["vi".to_string()],
        ..Default::default()
    };
    assert_eq!(
        recommend_challenge_p_items(&anomaly_vi),
        vec![
            "メイクアップミラー".to_string(),
            "業界レポ（水色）".to_string(),
            "初星名刺ケース（黒）".to_string(),
        ]
    );
}

#[test]
fn marginal_hp_eval_and_battle_utility_for_week() {
    use gk_exam::ScoreCurve;
    use gk_produce::{battle_utility_for_week, marginal_hp_eval};

    // Final week: HP is worthless (spend it all).
    assert_eq!(marginal_hp_eval(18, 18, 10, 20, 36, 2), 0.0);
    // W9 with HP above the pre-exam +70% heal's free cap: excess HP is erased by the heal.
    assert_eq!(marginal_hp_eval(9, 18, 10, 30, 36, 2), 0.5);
    // Low HP is worth more than high HP in the same week, and fewer rests left raises it.
    for week in [3, 7, 11, 13, 16] {
        let low = marginal_hp_eval(week, 18, 10, 4, 36, 2);
        let high = marginal_hp_eval(week, 18, 10, 34, 36, 2);
        assert!(low > high, "W{week}: low-HP v_hp {low} must exceed high-HP {high}");
        assert!(marginal_hp_eval(week, 18, 10, 4, 36, 0) >= low);
    }

    // Lessons: no HP price (it made the search miss PERFECT), drink_weight 200, linear score.
    let lesson = battle_utility_for_week(12, 18, 10, true, 10, 36, 1, 0, None);
    assert_eq!(lesson.hp_weight, 0.0);
    assert_eq!(lesson.drink_weight, 200.0);
    assert_eq!(lesson.score_curve, ScoreCurve::Linear);

    // Midterm: legend_midterm curve with the fail threshold, +504 clear bonus, no HP/drink price.
    let mid = battle_utility_for_week(10, 18, 10, false, 20, 36, 2, 12_345, None);
    assert_eq!(mid.score_curve, ScoreCurve::legend_midterm(12_345));
    assert_eq!(mid.clear_bonus, 504.0);
    assert_eq!((mid.hp_weight, mid.drink_weight), (0.0, 0.0));

    // Final: legend_final, HP and drinks worthless.
    let fin = battle_utility_for_week(18, 18, 10, false, 20, 36, 2, 0, None);
    assert_eq!(fin.score_curve, ScoreCurve::legend_final());
    assert_eq!((fin.hp_weight, fin.drink_weight), (0.0, 0.0));
}

#[test]
fn recommend_week_action_hp_opt_trains_lagging_stat() {
    // Vi-heavy idol weights with Vo/Da far behind: the HP/balance-aware schedule must not
    // keep feeding Vi (the starvation the live run showed: Vo 938 / Da 532 / Vi 1941).
    let status = WeekStatus {
        week: 12,
        total_weeks: Some(18),
        stamina: Some(30),
        max_stamina: Some(36),
        stats: StatMap::new(600.0, 450.0, 1600.0),
        stat_weights: Some(StatMap::new(0.8, 0.9, 1.3)),
        p_points: 80,
        ..Default::default()
    };
    let opts = vec![
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("vo".into()), sp: true, ..Default::default() },
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("da".into()), sp: true, ..Default::default() },
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("vi".into()), sp: true, ..Default::default() },
    ];
    let rec = recommend_week_action(&status, &opts, None, WeekHeuristicParams::default()).unwrap();
    assert_eq!(rec.kind, "lesson");
    assert_eq!(rec.stat.as_deref(), Some("da"));

    // Full HP and no reason to rest: rest must not win over a lesson.
    let full = WeekStatus { stamina: Some(36), ..status.clone() };
    let mut opts_rest = opts.clone();
    opts_rest.push(WeekOptionInput { kind: Some("rest".into()), ..Default::default() });
    let rec_full = recommend_week_action(&full, &opts_rest, None, WeekHeuristicParams::default()).unwrap();
    assert_eq!(rec_full.kind, "lesson");
}

fn synthetic_plan_inputs(week: u32) -> StatPlanInputs {
    StatPlanInputs {
        week,
        cap: 3000.0,
        growth_pct: StatMap::uniform(0.0),
        sp_rate: StatMap::uniform(0.5),
        lesson_limit_up: 0.0,
        rival_mult_midterm: 1.0,
        rival_mult_final: 1.0,
        midterm_k: 240.0,
        final_k: 610.0,
        score_spread: 1.0,
    }
}

#[test]
fn stat_planner_prices_stats_and_the_criterion_jump() {
    let m = ProduceMaster::from_json(SYNTHETIC_MASTER_JSON).unwrap();
    // W17: only the final is left (synthetic final criteria Vo 2000 / Da 1000 / Vi 1000).
    let p = StatPlanner::new(&m, Some("架空花子"), synthetic_plan_inputs(17)).expect("planner");
    let s = [1500.0, 950.0, 1200.0];
    let base = p.value(s);
    // Every stat point is worth at least its direct 2.1 評価値 (the exam can only add).
    for t in 0..3 {
        let mut g = [0.0; 3];
        g[t] = 40.0;
        let d = p.value_after(s, g) - base;
        assert!(d >= 2.1 * 40.0 - 1e-6, "stat {t}: Δ{d:.1} < direct 84");
    }
    // Da 950 → 1010 crosses its 審査基準 (the shortfall factor drops for every type): worth more than the same
    // gain on Vi, which is already past its criterion.
    let da = p.value_after(s, [0.0, 60.0, 0.0]) - base;
    let vi = p.value_after(s, [0.0, 0.0, 60.0]) - base;
    assert!(da > vi + 50.0, "Da crossing {da:.1} vs Vi {vi:.1}");
    // Past the 3000 cap the planner counts the gain as lost (it never relies on the emulator's overflow).
    let capped = [2990.0, 1500.0, 1500.0];
    let over = p.value_after(capped, [100.0, 0.0, 0.0]) - p.value(capped);
    let open = p.value_after(capped, [0.0, 100.0, 0.0]) - p.value(capped);
    assert!(over < open && over < 2.1 * 20.0, "capped Δ{over:.1} vs open Δ{open:.1}");
}

#[test]
fn recommend_week_action_uses_stat_planner_on_legend() {
    let m = ProduceMaster::from_json(SYNTHETIC_MASTER_JSON).unwrap();
    let status = WeekStatus {
        week: 16,
        total_weeks: Some(18),
        midterm_week: Some(10),
        difficulty: Some("legend".into()),
        idol: Some("架空花子".into()),
        stamina: Some(30),
        max_stamina: Some(40),
        stats: StatMap::new(1500.0, 950.0, 1200.0),
        // Weights tilted hard toward Vi: the old rule follows them, the planner follows the criteria.
        stat_weights: Some(StatMap::new(1.0, 0.5, 1.5)),
        growth_pct: Some(StatMap::uniform(0.0)),
        p_points: 0,
        ..Default::default()
    };
    let opts = vec![
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("da".into()), expected_gain: Some(60.0), ..Default::default() },
        WeekOptionInput { kind: Some("lesson".into()), stat: Some("vi".into()), expected_gain: Some(60.0), ..Default::default() },
    ];
    let rec = recommend_week_action(&status, &opts, Some(&m), WeekHeuristicParams::default()).unwrap();
    assert_eq!(rec.stat.as_deref(), Some("da"), "{rec:?}");
    assert!(rec.reason.contains("Δ評価値"), "{}", rec.reason);
    let old = WeekHeuristicParams { use_stat_plan: false, ..WeekHeuristicParams::default() };
    let rec_old = recommend_week_action(&status, &opts, Some(&m), old).unwrap();
    assert!(!rec_old.reason.contains("Δ評価値"));
}

#[test]
fn decide_offer_reroll_values_pool_with_real_rollouts() {
    use gk_produce::{RerollParams, decide_offer_reroll};
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let spec = sense_stage_spec(vec![]);
    let opts = RolloutOptions { deals: 8, seed0: 5000, workers: 2 };
    let offers = vec!["国民的アイドル+".to_string(), "魅惑の視線+".to_string()];
    let p = RerollParams::default();

    // No rerolls: only the offers are ranked, no pool is valued.
    let none = decide_offer_reroll(&spec, &offers, true, 0, 0, &cards, &drinks, None, opts, None, p).unwrap();
    assert_eq!(none.pool_size, 0);
    assert_ne!(none.action, "reroll");
    assert!(none.ranked.iter().any(|r| r.candidate.is_none()));

    // With rerolls left a pool sample is rolled out alongside the offers, deterministically.
    let a = decide_offer_reroll(&spec, &offers, true, 2, 0, &cards, &drinks, None, opts, None, p).unwrap();
    let b = decide_offer_reroll(&spec, &offers, true, 2, 0, &cards, &drinks, None, opts, None, p).unwrap();
    assert!(a.pool_size >= 3, "pool_size={}", a.pool_size);
    assert_eq!(a, b);
    assert!(a.ev_reroll.is_finite() && a.ev_reroll >= 0.0, "skip floor keeps EV >= 0");
    // Offers' Δ equals what rank_cards would give for the same candidate set only up to the
    // extra pool candidates; the skip row stays at exactly zero.
    let skip = a.ranked.iter().find(|r| r.candidate.is_none()).unwrap();
    assert_eq!(skip.delta_vs_base, 0.0);
    // Per-page cap
    let capped = decide_offer_reroll(&spec, &offers, true, 2, 1, &cards, &drinks, None, opts, None, p).unwrap();
    assert_eq!(capped.pool_size, 0);
    assert_ne!(capped.action, "reroll");
}
#[test]
fn midterm_reward_removes_basics_before_draw_only_at_twenty_one_r_plus() {
    use gk_exam::{CardPool, build_keyed_state};
    use gk_produce::pick::normalize_stage_spec;
    use std::sync::Arc;
    let cards = load_cards(&rules_dir()).unwrap();
    let items = gk_rules::load_item_db(rules_dir()).unwrap();
    let mut spec = sense_stage_spec(vec![]);
    spec.items = vec![items["ガラスはつみ（橙）"].rules.clone()];
    spec.deck = vec!["楽観的".into(); 20];
    spec.deck.extend(["ステップの基本", "視線の基本+", "眠気"].map(String::from));
    for count in [20, 21] {
        if count == 21 {
            spec.deck.push("最高傑作".into());
        }
        let norm = normalize_stage_spec(&spec, None).unwrap();
        let deck: Vec<_> = norm.deck.iter().map(|n| cards[n].clone()).collect();
        let (pool, ids) = CardPool::build(&deck, &cards);
        let (state, _) = build_keyed_state(Arc::new(pool), &ids, &norm.setup, 31, true);
        assert_eq!(state.focus, if count == 21 { 5 } else { 0 });
        assert_eq!(state.removed.len(), if count == 21 { 2 } else { 0 });
        assert!(state.removed.iter().all(|&i| state.card(i).name.contains("基本")));
        assert!(state.hand.iter().chain(&state.deck).any(|&i| state.card(i).name == "眠気"));
        assert_eq!(state.hand.len(), 3);
    }
}

#[test]
fn exam_triggers_are_priced_only_when_an_extra_card_enters_the_deck() {
    use gk_produce::{ChallengeLoadout, ChallengeTriggers};
    use gk_produce::pick::normalize_stage_spec;
    let cards = load_cards(&rules_dir()).unwrap();
    let drinks = load_drinks(&rules_dir()).unwrap();
    let mut spec = sense_stage_spec(vec![]);
    spec.exam_kind = Some("final".into());
    spec.deck = vec!["楽観的".into(); 16];
    spec.deck.push("バズワード".into());
    spec.challenge = Some(ChallengeLoadout::from_items(
        vec!["はつぼし手鏡（紫）".into(), "初星名刺ケース（橙）".into()],
        &Default::default(),
    ));
    spec.challenge_triggers = ChallengeTriggers {
        cards_acquired: 14, school_end: 3, every3: 4, ..Default::default()
    };
    let norm = normalize_stage_spec(&spec, None).unwrap();
    let after = norm.after_acquisition.unwrap();
    let effects = after.items.last().unwrap();
    assert!(matches!(effects[0], Effect::Gain { res: Resource::Focus, amount: 8.0, .. }));
    assert!(matches!(effects[1], Effect::Buff { value: 15.0, .. }));
    let opts = RolloutOptions { deals: 4, seed0: 72, workers: 1 };
    let ranked = rank_cards(
        &spec, &["バズワード".into(), "最高傑作".into()], true, &cards, &drinks, None, opts, None,
    ).unwrap();
    let get = |name| ranked.iter().find(|r| r.candidate.as_deref() == Some(name)).unwrap();
    assert_eq!(get("バズワード").delta_vs_base, 0.0);
    spec.deck.push("最高傑作".into());
    spec.challenge_triggers.on_card_acquired(spec.challenge.as_ref().unwrap(), spec.deck.len());
    assert_eq!(get("最高傑作").mean_score, eval_deck(&spec, &cards, &drinks, None, opts, None).unwrap().mean);
    assert!(normalize_stage_spec(&spec, None).unwrap().after_acquisition.is_none());
    spec.is_lesson = true;
    assert!(normalize_stage_spec(&spec, None).unwrap().setup.items.is_empty());
}

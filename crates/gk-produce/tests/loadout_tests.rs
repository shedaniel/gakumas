//! Real support / memory loadouts and the offline loadout search, against the inventory
//! fixture in `tests/fixtures/inventory` (the scraper's exact format). The parts that need the
//! masterdata extract (`$GK_DATA/master` or `data/master`) are skipped without it.

mod common;

use std::path::PathBuf;

use common::{
    find_master_dir_with_supports as find_master_dir, load_env_with_supports as load_env,
    repo_root,
};
use gk_produce::loadout::{
    EventEffect, Inventory, LoadoutSpec, build_loadout, plan_allows,
};
use gk_produce::loadout_search::{SearchOptions, candidates, search_loadout};
use gk_produce::sim::{ProduceSimConfig, SupportLoadout, simulate_produce_run};

fn fixture_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/inventory")
}

#[test]
fn inventory_fixture_parses_with_nulls() {
    let inv = Inventory::load(fixture_dir()).expect("fixture inventory");
    assert_eq!(inv.supports.supports.len(), 16);
    assert_eq!(inv.memories.memories.len(), 10);
    let null_level = inv
        .supports
        .supports
        .iter()
        .find(|s| s.id.as_deref() == Some("s_card-2-0084"))
        .unwrap();
    assert_eq!(null_level.level, None);
    let bare = &inv.memories.memories[9];
    assert!(bare.cards.is_empty() && bare.abilities.is_empty() && bare.plan.is_none());
    assert!(Inventory::load(repo_root().join("crates/gk-produce/src")).is_err());
}

#[test]
fn candidates_are_plan_filtered_and_resolved() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let cats = env.catalogs.as_ref().expect("catalogs");
    let inv = Inventory::load(fixture_dir()).unwrap();
    let c = candidates(&env, cats, &inv, "センス");
    // Plan filter: nothing but センス / フリー survives.
    assert!(c.supports.iter().all(|s| plan_allows("センス", &s.plan)));
    assert!(c.memories.iter().all(|m| plan_allows("センス", &m.plan)));
    assert!(c.supports.iter().all(|s| s.id != "s_card-3-0009"));
    assert!(c
        .rejected
        .iter()
        .any(|r| r.label.contains("s_card-3-0009") && r.reason.contains("ロジック")));
    assert!(c.memories.iter().all(|m| m.idx != 6 && m.idx != 7));
    // Duplicates keep the higher level; a name-only entry resolves; unknown level → 1.
    let dup: Vec<_> = c.supports.iter().filter(|s| s.id == "s_card-3-0064").collect();
    assert_eq!(dup.len(), 1);
    assert_eq!(dup[0].level, 55);
    assert!(c.supports.iter().any(|s| s.id == "s_card-3-0087" && s.level == 50));
    assert!(c.supports.iter().any(|s| s.id == "s_card-2-0084" && s.level == 1));
    // Memory #3 has no plan in the scrape: its idol card (藤田ことね, センス) gives it.
    let m3 = c.memories.iter().find(|m| m.idx == 3).expect("memory #3");
    assert_eq!(m3.plan, "センス");
    // Memory #1 carries a customised シュプレヒコール+.
    let m1 = c.memories.iter().find(|m| m.idx == 1).unwrap();
    let card = m1.card.as_ref().unwrap();
    assert_eq!(card.name, "シュプレヒコール+");
    assert_eq!(card.custom_picks, vec![1, 0]);

    // Saved formations use the same plan gate and slot limits.
    for indices in [&[1, 1][..], &[6], &[0, 1, 2, 3, 4]] {
        assert!(c.comparison_loadout(cats, "センス", &[], indices, None).is_err());
    }
    let six: Vec<_> = c.supports.iter().take(6).map(|s| s.id.clone()).collect();
    assert!(c.comparison_loadout(cats, "センス", &six, &[], None).is_err());

    // A wrong-plan loadout cannot be built.
    let mut logic = c.supports[0].clone();
    logic.plan = "ロジック".into();
    logic.id = "s_card-3-0009".into();
    assert!(build_loadout(cats, &LoadoutSpec { supports: vec![logic], memories: vec![] }, "センス").is_err());
}

#[test]
fn real_loadout_runs_and_tracks_acquisitions() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let cats = env.catalogs.as_ref().unwrap();
    let inv = Inventory::load(fixture_dir()).unwrap();
    let c = candidates(&env, cats, &inv, "センス");
    let spec = LoadoutSpec {
        supports: c.supports.iter().take(5).cloned().collect(),
        memories: c.memories.iter().filter(|m| m.idx == 1 || m.idx == 2).cloned().collect(),
    };
    let lo = build_loadout(cats, &spec, "センス").unwrap();
    assert_eq!(lo.battle_upgrades.len(), 5);
    assert!(lo.battle_upgrades.iter().all(|u| u.permil >= 28));
    assert!(lo.sp_rate_by_stat.is_some());
    assert!(!lo.triggers.is_empty());
    assert!(!lo.events.is_empty());
    assert_eq!(lo.memory_customs.get("シュプレヒコール+"), Some(&vec![1, 0]));
    let cfg = ProduceSimConfig {
        support: Some(lo.clone()),
        deals: 1,
        exam_rollouts: Some(16),
        lesson_rollouts: Some(8),
        ..ProduceSimConfig::default()
    };
    let r1 = simulate_produce_run(&env, &cfg, None, 7).unwrap();
    let r2 = simulate_produce_run(&env, &cfg, None, 7).unwrap();
    assert_eq!(r1, r2, "same seed, same run");
    assert!(r1.eval_score > 0);
    assert!(r1
        .acquisitions
        .iter()
        .any(|a| a.card == "シュプレヒコール" && a.week == 0 && a.source == "memory" && a.upgraded));
    assert!(!r1.offers.is_empty());
    // No offered card comes from a support event or an idol's own pool; legend cards come only
    // from the after-midterm pick.
    let pool = env.offer_pool.as_ref().unwrap();
    let is_legend = |c: &str| env.cards.get(c).is_some_and(|x| x.rarity.eq_ignore_ascii_case("legend"));
    assert!(
        r1.offers.iter().all(|o| pool.contains(&o.card) || (is_legend(&o.card) && o.week == 10)),
        "offers outside the pool"
    );

    // The legacy preset still runs.
    let cfg = ProduceSimConfig {
        support: Some(SupportLoadout::agitato_live_preset()),
        deals: 1,
        exam_rollouts: Some(16),
        lesson_rollouts: Some(8),
        ..ProduceSimConfig::default()
    };
    assert!(simulate_produce_run(&env, &cfg, None, 7).unwrap().eval_score > 0);
}

#[test]
fn tiny_search_completes_plan_legal() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let mut inv = Inventory::load(fixture_dir()).unwrap();
    // Keep it small for a debug build: 7 support rows (one ロジック), 3 memories (one ロジック).
    inv.supports.supports.truncate(6);
    inv.supports.supports.push(inv.supports.supports.last().unwrap().clone());
    let logic = Inventory::load(fixture_dir()).unwrap().supports.supports[15].clone();
    inv.supports.supports.push(logic);
    inv.memories.memories = inv
        .memories
        .memories
        .into_iter()
        .filter(|m| matches!(m.idx, Some(1) | Some(2) | Some(6)))
        .collect();
    let base = ProduceSimConfig {
        deals: 1,
        exam_rollouts: Some(16),
        lesson_rollouts: Some(8),
        ..ProduceSimConfig::default()
    };
    let opts = SearchOptions {
        first_rung_runs: 2,
        workers: 2,
        rungs: 1,
        swap_rounds: 1,
        final_runs: 2,
        search_deals: 1,
        confirm_runs: 3,
        ..SearchOptions::default()
    };
    let report = search_loadout(
        &env,
        &inv,
        &base,
        None,
        ("agitato-live".into(), SupportLoadout::agitato_live_preset()),
        opts,
    )
    .expect("search");
    assert_eq!(report.plan, "センス");
    assert_eq!(report.supports.len(), 5);
    assert!(report.supports.iter().all(|s| plan_allows("センス", &s.plan)));
    assert!(report.memories.iter().all(|m| plan_allows("センス", &m.plan)));
    assert!(report.memories.len() <= 2);
    assert_eq!(report.expected.runs, 2);
    assert!(report.acquisition.iter().any(|r| r.card == "国民的アイドル"));
    let json = serde_json::to_string(&report).unwrap();
    assert!(json.contains("\"preset_slot\":20"));
    // Memory takes and swaps are decided on fresh held-out seeds, not the race's.
    for st in &report.steps {
        if st.step.starts_with("support slot") {
            assert!(st.confirm.is_none());
            continue;
        }
        let Some(c) = &st.confirm else {
            assert!(st.step.starts_with("swap") && st.chosen.is_none(), "{}", st.step);
            continue;
        };
        assert_eq!(c.runs, 3, "{}", st.step);
        if st.step.starts_with("memory") {
            assert_eq!(st.chosen.is_some(), c.mean > 0.0, "{}", st.step);
            assert!(!st.confirms.is_empty() && st.confirms.len() <= 3);
            // Every refused try before the take had no positive gain on its own fresh seeds.
            let n = st.confirms.len();
            assert!(st.confirms[..n - 1].iter().all(|(_, d)| d.mean <= 0.0));
            assert_eq!(st.confirms[n - 1].1, *c);
        } else {
            assert_eq!(st.chosen.is_some(), c.mean > 1.645 * c.se && c.mean > 0.0, "{}", st.step);
        }
    }
    // The winner is compared with the pre-swap formation on the final seeds.
    assert_eq!(report.pre_swap_expected.runs, 2);
    if report.swaps.is_empty() {
        assert_eq!(report.delta_vs_pre_swap.mean, 0.0);
        assert_eq!(report.pre_swap_expected, report.expected);
    }
}

#[test]
fn ocr_memory_plan_never_overrides_the_idol_card() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let cats = env.catalogs.as_ref().unwrap();
    let mut inv = Inventory::load(fixture_dir()).unwrap();
    // Memory #6 is 倉本千奈 i_card-kcna-1-000 (ロジック); an OCR slip reads it as センス.
    let m6 = inv.memories.memories.iter_mut().find(|m| m.idx == Some(6)).unwrap();
    assert_eq!(m6.idol_card_id.as_deref(), Some("i_card-kcna-1-000"));
    m6.plan = Some("センス".into());
    let c = candidates(&env, cats, &inv, "センス");
    assert!(c.memories.iter().all(|m| m.idx != 6), "a ロジック memory passed the センス filter");
    assert!(c
        .rejected
        .iter()
        .any(|r| r.label.contains("#6") && r.reason.contains("ロジック")));
    let resolved = gk_produce::loadout::resolve_memory(
        cats,
        env.customs.as_ref(),
        &env.cards,
        &env.master.idols,
        inv.memories.memories.iter().find(|m| m.idx == Some(6)).unwrap(),
        6,
    )
    .unwrap();
    assert_eq!(resolved.plan, "ロジック");
    assert!(resolved.notes.iter().any(|n| n.contains("differs")), "{:?}", resolved.notes);
}

#[test]
fn live_inventory_recovers_logic_memories_without_false_positives() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let Some(inv_dir) = std::env::var("GK_DATA")
        .ok()
        .map(|d| PathBuf::from(d).join("inventory"))
        .filter(|p| p.join("memories.json").is_file())
    else {
        eprintln!("skipping: no $GK_DATA/inventory/memories.json");
        return;
    };
    let cats = env.catalogs.as_ref().unwrap();
    let inv = Inventory::load(&inv_dir).unwrap();

    let mut logic_count = 0usize;
    let mut by_idx = std::collections::BTreeMap::new();
    for (i, m) in inv.memories.memories.iter().enumerate() {
        let resolved = gk_produce::loadout::resolve_memory(
            cats,
            env.customs.as_ref(),
            &env.cards,
            &env.master.idols,
            m,
            i as u32,
        )
        .expect("live memory should resolve");
        if resolved.plan == "ロジック" {
            logic_count += 1;
            // Zero false positives: no センス or アノマリー exclusive card may appear in a ロジック memory.
            for c in &m.cards {
                if let Some(row) = c.id.as_deref().and_then(|id| cats.cards.by_id.get(id)) {
                    assert!(
                        row.plan.is_empty() || row.plan == "フリー" || row.plan == "ロジック",
                        "memory #{} resolved as ロジック but carries {} ({})",
                        resolved.idx,
                        row.name,
                        row.plan
                    );
                }
            }
        }
        by_idx.insert(resolved.idx, resolved);
    }

    assert!(
        logic_count >= 100,
        "expected >= 100 Logic memories recovered from live inventory, got {logic_count}"
    );
    // Select live memories by signature card rather than fragile array indices (which shift
    // whenever new memories are scraped at the front of `memories.json`).
    let mut hakusen_checked = 0usize;
    let mut kotone_checked = 0usize;
    for (i, raw) in inv.memories.memories.iter().enumerate() {
        let idx = raw.idx.unwrap_or(i as u32);
        let has_card = |prefix: &str| {
            raw.cards
                .iter()
                .any(|c| c.name.as_deref().is_some_and(|n| n.starts_with(prefix)))
        };
        if has_card("もう怖くないから") {
            let m = &by_idx[&idx];
            assert_eq!(m.plan, "ロジック", "memory #{idx} with もう怖くないから should be ロジック");
            assert_eq!(
                m.idol_name.as_deref(),
                Some("葛城リーリヤ【白線】"),
                "memory #{idx} with もう怖くないから should resolve to 葛城リーリヤ【白線】"
            );
            hakusen_checked += 1;
        }
        if has_card("アルバイター") {
            let m = &by_idx[&idx];
            assert_eq!(m.plan, "ロジック", "memory #{idx} with アルバイター should be ロジック");
            assert!(
                m.idol_name.as_deref().unwrap_or("").starts_with("藤田ことね"),
                "memory #{idx} with アルバイター should resolve to 藤田ことね, got {:?}",
                m.idol_name
            );
            kotone_checked += 1;
        }
    }
    assert!(
        hakusen_checked >= 5,
        "expected >= 5 葛城リーリヤ【白線】 memories with もう怖くないから in live inventory, found {hakusen_checked}"
    );
    assert!(
        kotone_checked >= 2,
        "expected >= 2 藤田ことね Logic memories with アルバイター in live inventory, found {kotone_checked}"
    );
}

#[test]
fn select_delete_event_deletes_best_card_and_fires_delete_triggers() {
    let Some(env) = load_env() else {
        eprintln!("skipping: no masterdata extract");
        return;
    };
    let cats = env.catalogs.as_ref().unwrap();
    let inv = Inventory::load(fixture_dir()).unwrap();
    let c = candidates(&env, cats, &inv, "センス");
    let pick = |id: &str| c.supports.iter().find(|s| s.id == id).cloned().unwrap();
    // s_card-3-0020 Lv40: event 3 「スキルカードを選択して削除」 (search p_card_search-deck_all);
    // s_card-3-0064: 「スキルカード削除時、ビジュアル上昇+11」.
    let spec = LoadoutSpec { supports: vec![pick("s_card-3-0020"), pick("s_card-3-0064")], memories: vec![] };
    let mut lo = build_loadout(cats, &spec, "センス").unwrap();
    let ev3 = lo
        .events
        .iter()
        .find(|e| e.source == "support:s_card-3-0020" && e.number == 3)
        .expect("event 3 at Lv40");
    assert_eq!(ev3.effects, vec![EventEffect::DeleteSelect]);
    assert!(lo.events.iter().all(|e| !e.effects.contains(&EventEffect::DeleteTrouble)));
    // Only the delete event, moved to the first window so it fires early.
    let mut ev = ev3.clone();
    ev.number = 1;
    lo.events = vec![ev];
    let cfg = ProduceSimConfig {
        support: Some(lo),
        deals: 1,
        exam_rollouts: Some(8),
        lesson_rollouts: Some(4),
        ..ProduceSimConfig::default()
    };
    let mut seen = false;
    for seed in 1..8 {
        let r = simulate_produce_run(&env, &cfg, None, seed).unwrap();
        let Some(fired) = r.support_events.iter().find(|e| e.source == "support:s_card-3-0020") else {
            continue;
        };
        assert_eq!(fired.deleted.len(), 1, "a free choice deletes one card");
        assert!(r
            .trigger_fires
            .iter()
            .any(|(src, text, n)| src == "support:s_card-3-0064" && text.contains("削除時") && *n >= 1));
        seen = true;
        break;
    }
    assert!(seen, "the event never fired");
}

#[test]
fn fast_search_bounds_work_and_scores_on_fresh_seeds() {
    use gk_produce::loadout_search::{fast_search_loadout, SearchReport};
    let Some(env) = load_env() else { return };
    let inv = Inventory::load(fixture_dir()).unwrap();
    let base = ProduceSimConfig {
        deals: 1,
        exam_rollouts: Some(2),
        lesson_rollouts: Some(2),
        ..ProduceSimConfig::default()
    };
    let opts = SearchOptions {
        first_rung_runs: 2,
        workers: 2,
        rungs: 1,
        final_runs: 2,
        search_deals: 1,
        ..SearchOptions::default()
    };
    let preset = SupportLoadout::agitato_live_preset();
    let r = fast_search_loadout(&env, &inv, &base, None, ("preset".into(), preset.clone()), opts)
        .expect("fast search");
    assert!(r.steps.len() >= 1 && r.steps.len() <= 5);
    assert!(r.steps[0].candidates <= 2);
    assert!(r.search_runs <= (r.steps.iter().map(|s| s.candidates).sum::<usize>()) * 2);
    assert_eq!(r.final_runs, 6);
    assert_eq!(r.supports.len(), 5);
    assert_eq!(r.memories.len(), 4);
    assert!(r.supports.iter().all(|s| plan_allows("センス", &s.plan)));
    assert!(r.memories.iter().all(|m| plan_allows("センス", &m.plan)));
    assert!(r.swaps.is_empty());
    let json = serde_json::to_string(&r).unwrap();
    let saved: SearchReport = serde_json::from_str(&json).unwrap();
    assert_eq!(saved.expected.runs, 2);
    assert_eq!(saved.preset_slot, 20);

    let cfg = ProduceSimConfig { support: Some(preset), inner_workers: 1, ..base };
    let expected = (101_002..101_004)
        .map(|seed| simulate_produce_run(&env, &cfg, None, seed).unwrap().eval_score as f64)
        .sum::<f64>() / 2.0;
    assert_eq!(r.preset_expected.mean, expected);
}

#[test]
fn cli_compares_with_the_same_rental_and_rejects_duplicates() {
    use gk_produce::loadout_search::SearchReport;
    use std::{fs, process::Command};

    let Some(master) = find_master_dir() else { return };
    // Only one legal formation. The owned 0093 (Lv45) must yield to the Lv60 rental.
    let dir = std::env::temp_dir().join(format!("gk-loadout-test-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("supports.json"), r#"{"supports":[
        {"id":"s_card-3-0093","level":45,"limit_break":1},
        {"id":"s_card-3-0111","level":40,"limit_break":0}
    ]}"#).unwrap();
    fs::write(dir.join("memories.json"), r#"{"memories":[]}"#).unwrap();
    let compare = |formation: &str| {
        Command::new(env!("CARGO_BIN_EXE_produce_sim"))
            .arg("--data-dir").arg(&master)
            .arg("--rules-dir").arg(repo_root().join("server/gk/exam/rules"))
            .arg("--inventory").arg(&dir)
            .args([
                "--search-loadout", "--rental-support", "s_card-3-0093:60:4",
                "--compare-formation", formation, "--first-rung", "2", "--rungs", "1",
                "--final-runs", "2", "--deals", "1", "--workers", "2",
                "--exam-rollouts", "2", "--lesson-rollouts", "2", "--offer-rerolls", "1",
            ])
            .output().unwrap()
    };
    let ok = compare("s_card-3-0111:");
    let collision = compare("s_card-3-0111,s_card-3-0093:");
    let duplicate = compare("s_card-3-0111,s_card-3-0111:");
    fs::remove_dir_all(dir).unwrap();
    assert!(ok.status.success(), "{}", String::from_utf8_lossy(&ok.stderr));
    let report: SearchReport = serde_json::from_slice(&ok.stdout).unwrap();
    assert_eq!(report.supports.len(), 1);
    assert_eq!(report.supports[0].id, "s_card-3-0111");
    assert_eq!(report.rental_support.unwrap().level, 60);
    assert_eq!(report.candidates.supports.len(), 1);
    assert_eq!(report.delta_vs_preset.ties, 2);
    assert_eq!(report.expected, report.preset_expected);
    for bad in [collision, duplicate] {
        assert_eq!(bad.status.code(), Some(2));
        assert!(String::from_utf8_lossy(&bad.stderr).contains("equipped twice"));
    }
}

#[test]
fn cli_loadout_and_rental_support_in_normal_mode() {
    use std::process::Command;

    let Some(master) = find_master_dir() else { return };
    let loadout = PathBuf::from("/media/gakumas/data/produce/loadout_hakusen.json");
    if !loadout.is_file() {
        return;
    }
    let out = Command::new(env!("CARGO_BIN_EXE_produce_sim"))
        .arg("--data-dir").arg(&master)
        .arg("--rules-dir").arg(repo_root().join("server/gk/exam/rules"))
        .args([
            "--idol", "葛城リーリヤ【白線】",
            "--loadout", loadout.to_str().unwrap(),
            "--rental-support", "s_card-3-0099:60:4",
            "--runs", "1", "--deals", "1", "--workers", "1",
            "--exam-rollouts", "2", "--lesson-rollouts", "2", "--trace",
        ])
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("s_card-3-0099"), "banner missing rental: {stdout}");
    assert!(stdout.contains("/45"), "W1 trace missing max_stamina 45: {stdout}");
}

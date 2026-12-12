//! Real support / memory loadouts and the offline loadout search, against the inventory
//! fixture in `tests/fixtures/inventory` (the scraper's exact format). The parts that need the
//! masterdata extract (`$GK_DATA/master` or `data/master`) are skipped without it.

use std::path::PathBuf;

use gk_produce::loadout::{
    Inventory, LoadoutSpec, build_loadout, plan_allows,
};
use gk_produce::loadout_search::{SearchOptions, candidates, search_loadout};
use gk_produce::sim::{ProduceSimConfig, ProduceSimEnv, SupportLoadout, simulate_produce_run};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn fixture_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/inventory")
}

fn find_master_dir() -> Option<PathBuf> {
    let mut cands = Vec::new();
    if let Ok(d) = std::env::var("GK_DATA") {
        cands.push(PathBuf::from(d).join("master"));
    }
    cands.push(repo_root().join("data/master"));
    cands
        .into_iter()
        .find(|p| p.join("produce_hajime_legend.json").is_file() && p.join("supports.json").is_file())
}

fn load_env() -> Option<ProduceSimEnv> {
    let m = find_master_dir()?;
    Some(ProduceSimEnv::load(&m, repo_root().join("server/gk/exam/rules")).expect("load env"))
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
        rungs: 1,
        swap_rounds: 1,
        final_runs: 2,
        search_deals: 1,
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
}

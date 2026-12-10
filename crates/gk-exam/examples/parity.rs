//! Fast parity check and rollout benchmark harness for `gk-exam`.
//!
//! Run with: `cargo run --release -p gk-exam --example parity`

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

use gk_exam::{CardPool, ExamRng, Rng, legal_actions, new_state_with_pool, step};
use gk_rules::{Card, load_cards, load_item_db};

fn main() {
    let rules_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../server/gk/exam/rules");
    let cards = load_cards(&rules_dir).expect("load cards.json + overrides.json");
    let items = load_item_db(&rules_dir).expect("load items.json");
    println!("Loaded {} cards and {} items from {}", cards.len(), items.len(), rules_dir.display());

    let deck_names = [
        "リアクションの基本",
        "ハッスル",
        "存在感+",
        "ひと呼吸+",
        "表情の基本",
        "立ち位置チェック+",
        "アピールの基本",
        "ポーズの基本",
        "ステップの基本",
        "パフォーマンスの基本",
        "アピールの基本",
        "ポーズの基本",
    ];
    let deck: Vec<Card> = deck_names
        .iter()
        .map(|n| cards.get(*n).unwrap_or_else(|| panic!("missing card {n}")).clone())
        .collect();
    let (pool, deck_ids) = CardPool::build(&deck, &cards);
    let pool = Arc::new(pool);
    let turns = [18.99, 16.5, 19.2, 22.0, 25.0, 28.0, 30.0, 35.0, 40.0, 45.0];

    let n_playouts = 50_000usize;
    let mut total_score = 0i64;
    let t0 = Instant::now();
    for seed in 0..n_playouts {
        let mut rng = Rng::seed_from_u64(seed as u64);
        let mut s = new_state_with_pool(Arc::clone(&pool), &deck_ids, &turns, 45, &mut rng, None, true);
        while !s.done {
            let acts = legal_actions(&s);
            let a = if acts.len() > 1 {
                acts[rng.gen_range(acts.len() - 1)]
            } else {
                acts[0]
            };
            step(&mut s, a, &mut rng);
        }
        total_score += s.score;
    }
    let elapsed = t0.elapsed();
    let per_playout_us = elapsed.as_secs_f64() * 1e6 / n_playouts as f64;
    println!(
        "{n_playouts} playouts in {:.3}s ({:.2} us/playout, {:.0} playouts/s, mean score {:.1})",
        elapsed.as_secs_f64(),
        per_playout_us,
        n_playouts as f64 / elapsed.as_secs_f64(),
        total_score as f64 / n_playouts as f64,
    );
}

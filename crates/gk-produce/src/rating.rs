//! Exact `評価値` (produce evaluation score) & grade calculators for 学マス.
//!
//! Verified against `ProduceGrade.yaml`, `produce_hajime_legend.json`, and JP evaluation tables
//! for both **定期公演『初』 レジェンド** and **Regular / Pro / Master** scenarios.

use serde::{Deserialize, Serialize};

use crate::master::LEGEND_STAT_CAP;

/// `ProduceGrade.yaml` (`produce_group-001`) rank thresholds in ascending order.
pub const PRODUCE_GRADE_THRESHOLDS: [(i32, &str); 16] = [
    (0, "F"),
    (1_000, "E"),
    (2_000, "D"),
    (3_000, "C"),
    (4_500, "C+"),
    (6_000, "B"),
    (8_000, "B+"),
    (10_000, "A"),
    (11_500, "A+"),
    (13_000, "S"),
    (14_500, "S+"),
    (16_000, "SS"),
    (18_000, "SS+"),
    (20_000, "SSS"),
    (23_000, "SSS+"),
    (26_000, "SSSS"),
];

/// Detailed breakdown of a produce `評価値` calculation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct EvalBreakdown {
    /// Per-stat capped `[vo, da, vi]` used in `stats_eval`.
    pub capped_stats: [i32; 3],
    /// Sum of capped `[vo, da, vi]`.
    pub stats_sum: i32,
    /// Parameter evaluation component (`floor(2.1 * sum)` for Legend; `floor(2.3 * sum)` for RPM).
    pub stats_eval: i32,
    /// Midterm exam score evaluation component (`0` for RPM).
    pub midterm_eval: i32,
    /// Final exam score evaluation component.
    pub final_eval: i32,
    /// Final exam rank bonus (`1700` / `900` / `500` / `0`).
    pub rank_bonus: i32,
    /// Total `評価値` (`stats_eval + midterm_eval + final_eval + rank_bonus`).
    pub total: i32,
}

impl EvalBreakdown {
    /// Produce grade label (`"F"` .. `"SSSS"`) for `self.total`.
    #[inline]
    pub fn grade(&self) -> &'static str {
        grade_for_eval(self.total)
    }
}

/// Stat bonus added to **each** of Vo, Da, and Vi after 中間試験 (`rank` 1..=3).
#[inline]
pub fn midterm_rank_stat_bonus(rank: u8) -> i32 {
    match rank {
        1 => 80,
        2 => 40,
        3 => 20,
        _ => 0,
    }
}

/// Stat bonus added to **each** of Vo, Da, and Vi after 最終試験 (`rank` 1..=3).
#[inline]
pub fn final_rank_stat_bonus(rank: u8) -> i32 {
    match rank {
        1 => 160,
        2 => 80,
        3 => 40,
        _ => 0,
    }
}

/// Apply exam rank stat bonuses (`mid_rank`: `+80/+40/+20`, `final_rank`: `+160/+80/+40`)
/// to pre-exam stats `[vo, da, vi]`. Pass `0` (or `4+`) for an exam that gave no bonus.
///
/// Bonuses are added before per-stat capping in [`eval_legend`].
#[inline]
pub fn apply_exam_rank_stat_bonus(stats: [i32; 3], mid_rank: u8, final_rank: u8) -> [i32; 3] {
    let bonus = midterm_rank_stat_bonus(mid_rank) + final_rank_stat_bonus(final_rank);
    [stats[0] + bonus, stats[1] + bonus, stats[2] + bonus]
}

/// Final exam placement bonus added directly to `評価値`.
#[inline]
pub fn final_rank_bonus(rank: u8) -> i32 {
    match rank {
        1 => 1700,
        2 => 900,
        3 => 500,
        _ => 0,
    }
}

/// Piecewise Midterm exam score contribution to `評価値` for **定期公演『初』 レジェンド**.
///
/// Passing ranks (`1..=3`) use the compressed Legend curve (capped at `2670` above `200,000`);
/// failing ranks (`>= 4` or `0`) use `floor(0.22 * score)`.
#[inline]
pub fn midterm_eval_legend(score: i64, rank: u8) -> i32 {
    if score <= 0 {
        return 0;
    }
    let s = score as f64;
    if rank == 0 || rank >= 4 {
        return (0.22 * s).floor() as i32;
    }
    if score <= 10_000 {
        (0.11 * s).floor() as i32
    } else if score <= 20_000 {
        (0.08 * s + 300.0).floor() as i32
    } else if score <= 30_000 {
        (0.05 * s + 900.0).floor() as i32
    } else if score <= 40_000 {
        (0.008 * s + 2160.0).floor() as i32
    } else if score <= 50_000 {
        (0.003 * s + 2360.0).floor() as i32
    } else if score <= 60_000 {
        (0.002 * s + 2410.0).floor() as i32
    } else if score <= 200_000 {
        (0.001 * s + 2470.0).floor() as i32
    } else {
        2670
    }
}

/// Piecewise Final exam score contribution to `評価値` for **定期公演『初』 レジェンド**.
///
/// Capped at `8700` above `2,000,000`.
#[inline]
pub fn final_eval_legend(score: i64) -> i32 {
    if score <= 0 {
        return 0;
    }
    let s = score as f64;
    if score <= 300_000 {
        (0.015 * s).floor() as i32
    } else if score <= 500_000 {
        (0.01 * s + 1500.0).floor() as i32
    } else if score <= 600_000 {
        (0.008 * s + 2500.0).floor() as i32
    } else if score <= 2_000_000 {
        (0.001 * s + 6700.0).floor() as i32
    } else {
        8700
    }
}

/// Exact `評価値` calculator for **定期公演『初』 レジェンド**.
///
/// **Important:** `stats` (`[vo, da, vi]`) are **post-exam-bonus** stats (i.e. already
/// including Midterm `+80/+40/+20` and Final `+160/+80/+40` rank stat bonuses, as shown
/// on the result screen or after a full produce run). Each stat is capped at `3000` here
/// before computing `floor(2.1 * sum)`. If starting from pre-exam stats, call
/// [`apply_exam_rank_stat_bonus`] first (or use [`eval_legend_pre_bonus`]).
pub fn eval_legend(
    stats: [i32; 3],
    mid_score: i64,
    mid_rank: u8,
    final_score: i64,
    final_rank: u8,
) -> EvalBreakdown {
    eval_legend_with_cap(stats, mid_score, mid_rank, final_score, final_rank, LEGEND_STAT_CAP)
}

/// Use the loaded scenario cap when available.
pub fn eval_legend_with_cap(
    stats: [i32; 3],
    mid_score: i64,
    mid_rank: u8,
    final_score: i64,
    final_rank: u8,
    stat_cap: i32,
) -> EvalBreakdown {
    let capped_stats = stats.map(|v| v.clamp(0, stat_cap.max(0)));
    let stats_sum = capped_stats[0] + capped_stats[1] + capped_stats[2];
    // Exact integer floor(2.1 * stats_sum) avoids IEEE-754 boundary drift like 2099.9999999999995.
    let stats_eval = ((stats_sum as i64 * 21) / 10) as i32;
    let midterm_eval = midterm_eval_legend(mid_score, mid_rank);
    let final_eval = final_eval_legend(final_score);
    let rank_bonus = final_rank_bonus(final_rank);
    let total = stats_eval + midterm_eval + final_eval + rank_bonus;
    EvalBreakdown {
        capped_stats,
        stats_sum,
        stats_eval,
        midterm_eval,
        final_eval,
        rank_bonus,
        total,
    }
}

/// Convenience wrapper for [`eval_legend`] when `pre_exam_stats` do **not** yet include
/// Midterm (`+80/+40/+20`) and Final (`+160/+80/+40`) rank stat bonuses.
pub fn eval_legend_pre_bonus(
    pre_exam_stats: [i32; 3],
    mid_score: i64,
    mid_rank: u8,
    final_score: i64,
    final_rank: u8,
) -> EvalBreakdown {
    let post = apply_exam_rank_stat_bonus(pre_exam_stats, mid_rank, final_rank);
    eval_legend(post, mid_score, mid_rank, final_score, final_rank)
}

/// Exact `評価値` calculator for **Regular / Pro / Master** produces (`× 2.3` stat multiplier, `0` midterm).
///
/// `stats` are post-exam stats capped per-stat at `stat_cap`.
pub fn eval_regular_pro_master(
    stat_cap: i32,
    stats: [i32; 3],
    final_score: i64,
    final_rank: u8,
) -> EvalBreakdown {
    let cap = stat_cap.max(0);
    let capped_stats = [
        stats[0].clamp(0, cap),
        stats[1].clamp(0, cap),
        stats[2].clamp(0, cap),
    ];
    let stats_sum = capped_stats[0] + capped_stats[1] + capped_stats[2];
    let stats_eval = ((stats_sum as i64 * 23) / 10) as i32;
    let final_eval = if final_score <= 0 {
        0
    } else if final_score <= 5_000 {
        (0.30 * final_score as f64).floor() as i32
    } else if final_score <= 10_000 {
        (0.15 * final_score as f64 + 750.0).floor() as i32
    } else if final_score <= 20_000 {
        (0.08 * final_score as f64 + 1450.0).floor() as i32
    } else if final_score <= 30_000 {
        (0.04 * final_score as f64 + 2250.0).floor() as i32
    } else if final_score <= 40_000 {
        (0.02 * final_score as f64 + 2850.0).floor() as i32
    } else if final_score < 200_000 {
        (0.01 * final_score as f64 + 3250.0).floor() as i32
    } else {
        5250
    };
    let rank_bonus = final_rank_bonus(final_rank);
    let total = stats_eval + final_eval + rank_bonus;
    EvalBreakdown {
        capped_stats,
        stats_sum,
        stats_eval,
        midterm_eval: 0,
        final_eval,
        rank_bonus,
        total,
    }
}

/// Produce grade label (`"F"` .. `"SSSS"`) for `eval_score` matching `ProduceGrade.yaml`.
pub fn grade_for_eval(eval_score: i32) -> &'static str {
    let mut grade = "F";
    for &(threshold, label) in &PRODUCE_GRADE_THRESHOLDS {
        if eval_score >= threshold {
            grade = label;
        } else {
            break;
        }
    }
    grade
}

/// Marginal `評価値` gained per point of passing Midterm exam score in **初 レジェンド**.
#[inline]
pub fn marginal_midterm_eval(score: i64) -> f64 {
    if score < 0 {
        0.0
    } else if score < 10_000 {
        0.11
    } else if score < 20_000 {
        0.08
    } else if score < 30_000 {
        0.05
    } else if score < 40_000 {
        0.008
    } else if score < 50_000 {
        0.003
    } else if score < 60_000 {
        0.002
    } else if score < 200_000 {
        0.001
    } else {
        0.0
    }
}

/// Marginal `評価値` gained per point of Final exam score in **初 レジェンド**.
#[inline]
pub fn marginal_final_eval(score: i64) -> f64 {
    if score < 0 {
        0.0
    } else if score < 300_000 {
        0.015
    } else if score < 500_000 {
        0.01
    } else if score < 600_000 {
        0.008
    } else if score < 2_000_000 {
        0.001
    } else {
        0.0
    }
}

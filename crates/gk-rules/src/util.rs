//! Shared pure scalar and plan-name normalization helpers used across `gk-*` crates.

/// Round `v` to 2 decimal places using IEEE 754 round-half-to-even (matches Python `round(v, 2)`).
#[inline]
pub fn round2(v: f64) -> f64 {
    (v * 100.0).round_ties_even() / 100.0
}

/// Round `v` to 3 decimal places using IEEE 754 round-half-to-even (matches Python `round(v, 3)`).
#[inline]
pub fn round3(v: f64) -> f64 {
    (v * 1_000.0).round_ties_even() / 1_000.0
}

/// Round `v` to 4 decimal places using IEEE 754 round-half-to-even (matches Python `round(v, 4)`).
#[inline]
pub fn round4(v: f64) -> f64 {
    (v * 10_000.0).round_ties_even() / 10_000.0
}

/// Canonicalize a plan string into one of the four canonical Japanese plan names:
/// `"センス"`, `"ロジック"`, `"アノマリー"`, or `"フリー"`.
///
/// Accepts Japanese names, English names (`sense`/`logic`/`anomaly`/`free`/`common`),
/// internal plan IDs (`plan1`/`plan2`/`plan3`), archetype keywords (`集中`/`好調`,
/// `好印象`/`やる気`, `強気`/`全力`), and strings containing a canonical plan name
/// (e.g. `"センス専用"`). Returns `None` for empty or unrecognized inputs.
pub fn normalize_plan(raw: &str) -> Option<&'static str> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    match trimmed.to_ascii_lowercase().as_str() {
        "free" | "common" | "フリー" => Some("フリー"),
        "sense" | "plan1" | "センス" | "集中" | "好調" => Some("センス"),
        "logic" | "plan2" | "ロジック" | "好印象" | "やる気" => Some("ロジック"),
        "anomaly" | "plan3" | "アノマリー" | "強気" | "全力" => Some("アノマリー"),
        _ => {
            if trimmed.contains("センス") {
                Some("センス")
            } else if trimmed.contains("ロジック") {
                Some("ロジック")
            } else if trimmed.contains("アノマリー") {
                Some("アノマリー")
            } else {
                None
            }
        }
    }
}

/// Canonicalize a plan string into one of the three concrete battle plans:
/// `"センス"`, `"ロジック"`, or `"アノマリー"`.
///
/// Unlike [`normalize_plan`], `"フリー"` / `"free"` / `"common"` returns `None`.
pub fn normalize_battle_plan(raw: &str) -> Option<&'static str> {
    normalize_plan(raw).filter(|&p| p != "フリー")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounding_uses_ties_to_even() {
        assert_eq!(round2(2.5 / 100.0), 0.02);
        assert_eq!(round2(3.5 / 100.0), 0.04);
        assert_eq!(round3(2.5 / 1_000.0), 0.002);
        assert_eq!(round3(3.5 / 1_000.0), 0.004);
        assert_eq!(round4(2.5 / 10_000.0), 0.0002);
        assert_eq!(round4(3.5 / 10_000.0), 0.0004);
        assert_eq!(round4(1.23456), 1.2346);
    }

    #[test]
    fn plan_normalization_covers_all_aliases() {
        for s in ["センス", "sense", "SENSE", "plan1", "集中", "好調", "センス専用"] {
            assert_eq!(normalize_plan(s), Some("センス"), "input={s}");
            assert_eq!(normalize_battle_plan(s), Some("センス"), "input={s}");
        }
        for s in ["ロジック", "logic", "plan2", "好印象", "やる気", "ロジック専用"] {
            assert_eq!(normalize_plan(s), Some("ロジック"), "input={s}");
            assert_eq!(normalize_battle_plan(s), Some("ロジック"), "input={s}");
        }
        for s in ["アノマリー", "anomaly", "plan3", "強気", "全力", "アノマリー専用"] {
            assert_eq!(normalize_plan(s), Some("アノマリー"), "input={s}");
            assert_eq!(normalize_battle_plan(s), Some("アノマリー"), "input={s}");
        }
        for s in ["フリー", "free", "common", " FREE "] {
            assert_eq!(normalize_plan(s), Some("フリー"), "input={s}");
            assert_eq!(normalize_battle_plan(s), None, "input={s}");
        }
        for s in ["", "   ", "unknown"] {
            assert_eq!(normalize_plan(s), None, "input={s}");
            assert_eq!(normalize_battle_plan(s), None, "input={s}");
        }
    }
}

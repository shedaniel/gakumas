//! Weekly schedule, HUD stat/stamina/P-point, and SP-badge parsers.

use crate::guard::SceneItem;
use gk_produce::master::{LEGEND_MIDTERM_WEEK, LEGEND_TOTAL_WEEKS};
use gk_rules::{round2, round4};

use super::helpers::*;
use super::types::*;

// ───────────────────────────── weekly schedule parser ─────────────────────────────

pub(super) fn detect_stat_token(text: &str) -> Option<&'static str> {
    let ct = clean_text(text);
    let low = ct.to_lowercase();
    if ct.contains("ボーカル")
        || has_ascii_word(&low, "vo")
        || has_ascii_word(&low, "spvo")
        || has_ascii_word(&low, "vosp")
    {
        return Some("vo");
    }
    if ct.contains("ダンス")
        || has_ascii_word(&low, "da")
        || has_ascii_word(&low, "spda")
        || has_ascii_word(&low, "dasp")
    {
        return Some("da");
    }
    if ct.contains("ビジュアル")
        || has_ascii_word(&low, "vi")
        || has_ascii_word(&low, "spvi")
        || has_ascii_word(&low, "visp")
    {
        return Some("vi");
    }
    None
}

pub(super) fn parse_ppoints_from_elements(items: &[SceneItem]) -> Option<i32> {
    // 1. Explicit `所持Pポイント 180` / `Pポイント 180` / `180 Pポイント`.
    for e in items {
        let ct = clean_text(&e.text);
        if let Some(v) = find_ppoint_label_re(&ct) {
            return Some(v);
        }
        if let Some(v) = find_ppoint_trailing_re(&ct) {
            return Some(v);
        }
    }

    // 2. Separate label (`Pポイント`) + adjacent numeric box.
    for (i, e) in items.iter().enumerate() {
        let ct = clean_text(&e.text);
        if matches!(ct.as_str(), "Pポイント" | "所持Pポイント" | "Ppt") {
            let [ex, ey] = e.centre();
            let mut best: Option<(f64, i32)> = None;
            for (j, other) in items.iter().enumerate() {
                if j == i || !e.near(other, 0.16) {
                    continue;
                }
                let oct = clean_text(&other.text);
                if !is_pure_int(&oct, 1, 4) {
                    continue;
                }
                if let Ok(val) = oct.parse::<i32>() {
                    let [ox, oy] = other.centre();
                    let dist = (ox - ex).abs() + (oy - ey).abs();
                    if best.is_none_or(|(bd, _)| dist < bd) {
                        best = Some((dist, val));
                    }
                }
            }
            if let Some((_, val)) = best {
                return Some(val);
            }
        }
    }

    // 3. Top-center P-coin HUD counter directly under stamina bar (or merged `'45/45 370'` pill).
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((_, _, pp)) = parse_merged_hud_stamina_pp(&e.text) {
                return Some(pp);
            }
        }
    }

    // On DMM PC this sits around cy ≈ 0.0875; on Android ADB (cutout_top ≈ 135px)
    // the top HUD shifts down so P-points sit around cy ≈ 0.122..0.145.
    // Widening to 0.06..=0.165 covers both while staying safely above body stats (y > 0.17).
    let mut stamina_anchor: Option<(f64, i32, i32)> = items
        .iter()
        .filter_map(|e| {
            let cy = e.centre()[1];
            if cy >= 0.16 {
                return None;
            }
            let (cur, mx) = find_stamina_re(&clean_text(&e.text))?;
            if 0 <= cur && cur <= mx && mx <= 250 && mx >= 10 {
                Some((cy, cur, mx))
            } else {
                None
            }
        })
        .min_by(|a, b| a.0.total_cmp(&b.0));
    if stamina_anchor.is_none() {
        if let Some((cur, mx, cy, _)) = parse_split_stamina_from_elements(items) {
            stamina_anchor = Some((cy, cur, mx));
        }
    }
    if stamina_anchor.is_none() {
        stamina_anchor = items
            .iter()
            .filter_map(|e| {
                if !is_top_hud_bar_item(e, items, true) {
                    return None;
                }
                let (cur, mx) = parse_slash_misread_stamina(&e.text)?;
                Some((e.centre()[1], cur, mx))
            })
            .min_by(|a, b| a.0.total_cmp(&b.0));
    }

    let mut hud_p_cands: Vec<(u8, f64, i32)> = Vec::new();
    for e in items {
        let ct = clean_text(&e.text);
        if !is_pure_int(&ct, 1, 4) {
            continue;
        }
        let [cx, cy] = e.centre();
        if !(0.38..=0.63).contains(&cx) || !(0.06..=0.165).contains(&cy) {
            continue;
        }
        let Ok(val) = ct.parse::<i32>() else {
            continue;
        };
        if let Some((scy, cur, mx)) = stamina_anchor {
            // Never confuse a duplicate/split stamina readout on the stamina row with P-points.
            if (cy - scy).abs() < 0.015
                && (val == cur || val == mx || parse_slash_misread_stamina(&ct) == Some((cur, mx)))
            {
                continue;
            }
            let dy = cy - scy;
            if dy > 0.008 && dy <= 0.095 {
                // Directly under the stamina bar (ideal anchor match for both DMM PC and Android).
                hud_p_cands.push((0, (dy - 0.038).abs() + (cx - 0.50).abs() * 0.25, val));
            } else {
                hud_p_cands.push((1, (cy - 0.105).abs() + (cx - 0.50).abs() * 0.25, val));
            }
        } else {
            hud_p_cands.push((1, (cy - 0.105).abs() + (cx - 0.50).abs() * 0.25, val));
        }
    }
    if !hud_p_cands.is_empty() {
        hud_p_cands.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
        return Some(hud_p_cands[0].2);
    }

    // 4. Compact HUD `180P` or `P 180` in the top bar (y < 0.35).
    let mut by_y: Vec<&SceneItem> = items.iter().collect();
    by_y.sort_by(|a, b| a.centre()[1].total_cmp(&b.centre()[1]));
    for e in by_y {
        if e.centre()[1] >= 0.35 {
            continue;
        }
        let ct = clean_text(&e.text);
        let up = ct.to_uppercase();
        if up.contains("PLV") || up.contains("AP") || up.contains("SP") || up.contains("PT") {
            continue;
        }
        if let Some((v, _, _)) = find_price_p_re(&ct) {
            return Some(v);
        }
        if let Some(v) = find_ppoint_short_re(&ct) {
            return Some(v);
        }
    }
    None
}

/// Recovers top-HUD stamina when OCR splits `cur/max` across horizontally adjacent
/// top-bar boxes (e.g. `"22"` + `"/44"`, `"22/"` + `"44"`, or `"22"` + `"/"` + `"44"`).
/// Anchor-relative (`is_top_hud_bar_item(..., true)`); zero hardcoded coordinates.
pub(super) fn parse_split_stamina_from_elements(
    items: &[SceneItem],
) -> Option<(i32, i32, f64, [f64; 4])> {
    let parse_u = |s: &str| -> Option<i32> {
        if !is_pure_int(s, 1, 3) || (s.len() >= 2 && s.starts_with('0')) {
            return None;
        }
        s.parse::<i32>().ok()
    };
    let top_els: Vec<([f64; 4], String)> = items
        .iter()
        .filter(|e| {
            matches!(e.kind.as_str(), "text" | "button") && is_top_hud_bar_item(e, items, true)
        })
        .filter_map(|e| {
            let b = e.box_xywh?.map(f64::from);
            if b[2] <= 0.0 || b[3] <= 0.0 {
                return None;
            }
            let ct = clean_text(&e.text);
            if ct.is_empty() {
                return None;
            }
            Some((b, ct))
        })
        .collect();

    let aligned_pair = |lb: [f64; 4], rb: [f64; 4]| -> Option<f64> {
        let lcy = lb[1] + lb[3] / 2.0;
        let rcy = rb[1] + rb[3] / 2.0;
        let max_h = lb[3].max(rb[3]);
        if (lcy - rcy).abs() > max_h * 0.85 {
            return None;
        }
        if rb[0] < lb[0] {
            return None;
        }
        let gap = rb[0] - (lb[0] + lb[2]);
        let min_w = lb[2].min(rb[2]);
        if gap < -min_w * 0.6 || gap > max_h * 1.5 {
            return None;
        }
        Some(gap.abs())
    };

    let merge_boxes = |a: [f64; 4], b: [f64; 4]| -> [f64; 4] {
        let x0 = a[0].min(b[0]);
        let y0 = a[1].min(b[1]);
        let x1 = (a[0] + a[2]).max(b[0] + b[2]);
        let y1 = (a[1] + a[3]).max(b[1] + b[3]);
        [x0, y0, x1 - x0, y1 - y0]
    };

    let mut matches: Vec<(f64, i32, i32, [f64; 4])> = Vec::new();
    for (i, (lb, lt)) in top_els.iter().enumerate() {
        // Pattern A: `"22"` + `"/44"`
        if let Some(cur) = parse_u(lt) {
            for (j, (rb, rt)) in top_els.iter().enumerate() {
                if j == i {
                    continue;
                }
                if let Some(rest) = rt.strip_prefix('/').or_else(|| rt.strip_prefix('／')) {
                    if let Some(mx) = parse_u(rest) {
                        if 0 <= cur && cur <= mx && (10..=250).contains(&mx) {
                            if let Some(cost) = aligned_pair(*lb, *rb) {
                                matches.push((cost, cur, mx, merge_boxes(*lb, *rb)));
                            }
                        }
                    }
                }
            }
            // Pattern C: `"22"` + `"/"` + `"44"`
            for (m, (mb, mt)) in top_els.iter().enumerate() {
                if m == i || !matches!(mt.as_str(), "/" | "／") {
                    continue;
                }
                let Some(c1) = aligned_pair(*lb, *mb) else {
                    continue;
                };
                for (j, (rb, rt)) in top_els.iter().enumerate() {
                    if j == i || j == m {
                        continue;
                    }
                    if let Some(mx) = parse_u(rt) {
                        if 0 <= cur && cur <= mx && (10..=250).contains(&mx) {
                            if let Some(c2) = aligned_pair(*mb, *rb) {
                                matches.push((c1 + c2, cur, mx, merge_boxes(*lb, *rb)));
                            }
                        }
                    }
                }
            }
        }
        // Pattern B: `"22/"` + `"44"`
        if let Some(lhs) = lt.strip_suffix('/').or_else(|| lt.strip_suffix('／')) {
            if let Some(cur) = parse_u(lhs) {
                for (j, (rb, rt)) in top_els.iter().enumerate() {
                    if j == i {
                        continue;
                    }
                    if let Some(mx) = parse_u(rt) {
                        if 0 <= cur && cur <= mx && (10..=250).contains(&mx) {
                            if let Some(cost) = aligned_pair(*lb, *rb) {
                                matches.push((cost, cur, mx, merge_boxes(*lb, *rb)));
                            }
                        }
                    }
                }
            }
        }
    }

    if matches.is_empty() {
        return None;
    }
    matches.sort_by(|a, b| a.0.total_cmp(&b.0));
    let (_, cur, mx, bbox) = matches[0];
    // Fail closed if top HUD contains conflicting split stamina readings.
    if matches.iter().any(|m| m.1 != cur || m.2 != mx) {
        return None;
    }
    let cy = bbox[1] + bbox[3] / 2.0;
    Some((cur, mx, cy, bbox))
}

pub(super) fn parse_stamina_from_elements(items: &[SceneItem]) -> (Option<i32>, Option<i32>) {
    let mut candidates: Vec<(i32, i32, i32)> = Vec::new();
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((cur, mx, _)) = parse_merged_hud_stamina_pp(&e.text) {
                candidates.push((2, cur, mx));
                continue;
            }
        }
        let ct = clean_text(&e.text);
        let Some((cur, mx)) = find_stamina_re(&ct) else {
            continue;
        };
        if !(0 <= cur && cur <= mx && mx <= 250 && mx >= 10) {
            continue;
        }
        let prio = if ct.contains("体力") {
            3
        } else if e.centre()[1] < 0.35 {
            2
        } else {
            1
        };
        candidates.push((prio, cur, mx));
    }
    if !candidates.is_empty() {
        candidates.sort_by(|a, b| b.0.cmp(&a.0));
        let (_, cur, mx) = candidates[0];
        return (Some(cur), Some(mx));
    }

    // Separate `体力` label + adjacent `cur/max` element.
    for (i, e) in items.iter().enumerate() {
        if clean_text(&e.text).contains("体力") {
            for (j, other) in items.iter().enumerate() {
                if j == i || !e.near(other, 0.18) {
                    continue;
                }
                if let Some((cur, mx)) = find_stamina_re(&clean_text(&other.text)) {
                    if 0 <= cur && cur <= mx && mx <= 250 && mx >= 10 {
                        return (Some(cur), Some(mx));
                    }
                }
            }
        }
    }

    // Horizontally adjacent split stamina tokens in the top HUD bar (e.g. `"22"` + `"/44"`).
    if let Some((cur, mx, _, _)) = parse_split_stamina_from_elements(items) {
        return (Some(cur), Some(mx));
    }

    // Fallback: top-HUD stamina slash misread (e.g. `'33745'` -> `33/45`) when no `/`
    // stamina token was read in the top HUD.
    for e in items {
        if is_top_hud_bar_item(e, items, true) {
            if let Some((cur, mx)) = parse_slash_misread_stamina(&e.text) {
                return (Some(cur), Some(mx));
            }
        }
    }
    (None, None)
}

pub(super) fn parse_stats_from_elements(items: &[SceneItem]) -> [Option<i32>; 3] {
    let mut stats: [Option<i32>; 3] = [None, None, None];
    const INLINE_LABELS: [&[&str]; 3] = [
        &["Vo", "VO", "ボーカル"],
        &["Da", "DA", "ダンス"],
        &["Vi", "VI", "ビジュアル"],
    ];
    const EXACT_LABELS: [&[&str]; 3] = [
        &["VO", "ボーカル"],
        &["DA", "ダンス"],
        &["VI", "ビジュアル"],
    ];

    // Pass 1: inline `Vo 350` / `ボーカル 350`.
    for e in items {
        let ct = clean_text(&e.text);
        if ct.contains("レッスン") || ct.contains("試験") {
            continue;
        }
        for k in 0..3 {
            if stats[k].is_none() {
                if let Some(val) = find_stat_inline(&ct, INLINE_LABELS[k]) {
                    if (0..=3500).contains(&val) {
                        stats[k] = Some(val);
                    }
                }
            }
        }
    }

    // Pass 2: label element + nearby numeric box (respecting neighbor columns and avoiding duplicate claims).
    let mut used_num_indices: [Option<usize>; 3] = [None, None, None];
    let mut label_positions: Vec<(usize, f64, f64)> = Vec::new();
    for (k, labels) in EXACT_LABELS.iter().enumerate() {
        for e in items {
            let ct_up = clean_text(&e.text).to_uppercase();
            if labels.contains(&ct_up.as_str()) {
                let [ex, ey] = e.centre();
                label_positions.push((k, ex, ey));
                break;
            }
        }
    }
    // Collect `/cap` x-anchors so Pass 2 does not reach across a stat-ring column boundary.
    let mut ring_cap_anchors: Vec<(f64, f64)> = Vec::new();
    for e in items {
        let [cx, cy] = e.centre();
        if !(0.24..=0.68).contains(&cy) {
            continue;
        }
        let ct = clean_text(&e.text);
        if ["/3000", "13000", "/1500", "/1800"]
            .iter()
            .any(|&tok| ct.contains(tok))
        {
            ring_cap_anchors.push((cx, cy));
        }
    }
    for k in 0..3 {
        if stats[k].is_some() {
            continue;
        }
        for (i, e) in items.iter().enumerate() {
            let ct_up = clean_text(&e.text).to_uppercase();
            if !EXACT_LABELS[k].contains(&ct_up.as_str()) {
                continue;
            }
            let [ex, ey] = e.centre();
            // Cap rightward reach at the midpoint to any right-hand neighbor label or `/cap` column.
            let mut max_right_x = ex + 0.22;
            for &(k2, lx, ly) in &label_positions {
                if k2 != k && lx > ex + 0.08 && (ly - ey).abs() <= 0.10 {
                    max_right_x = max_right_x.min((ex + lx) / 2.0);
                }
            }
            for &(ax, ay) in &ring_cap_anchors {
                if ax > ex + 0.08 && (ay - ey).abs() <= 0.14 {
                    max_right_x = max_right_x.min((ex + ax) / 2.0);
                }
            }
            let mut near_nums: Vec<(f64, usize, i32)> = Vec::new();
            for (j, other) in items.iter().enumerate() {
                if j == i || used_num_indices.contains(&Some(j)) {
                    continue;
                }
                let oct = clean_text(&other.text);
                if !is_pure_int(&oct, 1, 4) {
                    continue;
                }
                let Ok(val) = oct.parse::<i32>() else {
                    continue;
                };
                if !(0..=3500).contains(&val) {
                    continue;
                }
                let [ox, oy] = other.centre();
                let dx = ox - ex;
                let dy = oy - ey;
                if (-0.04..=0.22).contains(&dx) && ox <= max_right_x && (-0.03..=0.08).contains(&dy)
                {
                    near_nums.push((dx.abs() + dy.abs(), j, val));
                }
            }
            if !near_nums.is_empty() {
                near_nums.sort_by(|a, b| a.0.total_cmp(&b.0));
                used_num_indices[k] = Some(near_nums[0].1);
                stats[k] = Some(near_nums[0].2);
                break;
            }
        }
    }

    // Pass 3: 3-column Vo/Da/Vi stat rings above `/3000` or `13000` cap
    // (including tall circular ring `icon` detections such as `icon '/3000'` or `icon '734/3000'`).
    if stats.iter().any(|s| s.is_none()) {
        let parse_stat_cap = |raw: &str| -> Option<(Option<i32>, i32)> {
            let norm = nfkc_preserve_spaces(raw).replace(',', "");
            let compact: String = norm.chars().filter(|c| !c.is_whitespace()).collect();
            if let Some((lhs, rhs)) = compact.split_once('/') {
                if is_pure_int(rhs, 3, 4) {
                    if let Ok(cap) = rhs.parse::<i32>() {
                        if (1000..=3500).contains(&cap) {
                            let inline_stat = if lhs.is_empty() {
                                None
                            } else if is_pure_int(lhs, 1, 4)
                                && !(lhs.len() >= 2 && lhs.starts_with('0'))
                            {
                                lhs.parse::<i32>().ok().filter(|&v| (0..=3500).contains(&v))
                            } else {
                                return None;
                            };
                            return Some((inline_stat, cap));
                        }
                    }
                }
            }
            let ct = clean_text(raw);
            if ["/3000", "13000", "3000", "/1500", "/1800"]
                .iter()
                .any(|&tok| ct.contains(tok))
            {
                return Some((None, 3000));
            }
            None
        };

        let mut cap_anchors: Vec<(f64, f64, Option<i32>)> = Vec::new();
        for e in items {
            let [cx, cy] = e.centre();
            if !(0.24..=0.68).contains(&cy) {
                continue;
            }
            let Some((inline_stat, _cap)) = parse_stat_cap(&e.text) else {
                continue;
            };
            // A full stat-ring `icon` spans the circular ring (`h > 0.45 * w`), so its `/cap`
            // footer sits near the bottom edge (`y + 0.88 * h`) rather than the ring midpoint.
            let eff_y = if e.kind == "icon" {
                match e.box_xywh {
                    Some([_, y, w, h]) if w > 0.0 && h > w * 0.45 => {
                        f64::from(y) + 0.88 * f64::from(h)
                    }
                    _ => cy,
                }
            } else {
                cy
            };
            cap_anchors.push((cx, eff_y, inline_stat));
        }
        if !cap_anchors.is_empty() {
            let cap_y =
                cap_anchors.iter().map(|a| a.1).sum::<f64>() / cap_anchors.len() as f64;
            let mut distinct_xs: Vec<f64> = cap_anchors.iter().map(|a| a.0).collect();
            distinct_xs.sort_by(|a, b| a.total_cmp(b));
            distinct_xs.dedup_by(|a, b| (*a - *b).abs() < 0.06);
            let col_bounds: [(usize, f64, f64); 3] = if distinct_xs.len() == 3 {
                let g01 = distinct_xs[1] - distinct_xs[0];
                let g12 = distinct_xs[2] - distinct_xs[1];
                if g01 >= 0.10 && g12 >= 0.10 && (g01 - g12).abs() <= 0.35 * g01.max(g12) {
                    let m01 = (distinct_xs[0] + distinct_xs[1]) / 2.0;
                    let m12 = (distinct_xs[1] + distinct_xs[2]) / 2.0;
                    let half = (m12 - m01) / 2.0;
                    [
                        (0, distinct_xs[0] - half, m01),
                        (1, m01, m12),
                        (2, m12, distinct_xs[2] + half),
                    ]
                } else {
                    [(0usize, 0.15, 0.39), (1, 0.39, 0.60), (2, 0.60, 0.85)]
                }
            } else {
                [(0usize, 0.15, 0.39), (1, 0.39, 0.60), (2, 0.60, 0.85)]
            };
            for (k, x_lo, x_hi) in col_bounds {
                if stats[k].is_some() {
                    continue;
                }
                let mut cands: Vec<(f64, i32)> = Vec::new();
                for &(cx, _, inline_stat) in &cap_anchors {
                    if cx >= x_lo && cx < x_hi {
                        if let Some(val) = inline_stat {
                            cands.push((0.0, val));
                        }
                    }
                }
                for (j, e) in items.iter().enumerate() {
                    if used_num_indices.contains(&Some(j)) {
                        continue;
                    }
                    let [cx, cy] = e.centre();
                    if !(cx >= x_lo && cx < x_hi && cy >= cap_y - 0.14 && cy <= cap_y - 0.01) {
                        continue;
                    }
                    let ct = clean_text(&e.text);
                    if ct.contains('%') || ct.contains('％') {
                        continue;
                    }
                    let chars: Vec<char> = ct.chars().collect();
                    let mut idx = 0;
                    while idx < chars.len() {
                        if !chars[idx].is_ascii_digit() {
                            idx += 1;
                            continue;
                        }
                        let start = idx;
                        while idx < chars.len() && chars[idx].is_ascii_digit() {
                            idx += 1;
                        }
                        let dlen = idx - start;
                        if !(1..=4).contains(&dlen) {
                            continue;
                        }
                        let tok: String = chars[start..idx].iter().collect();
                        let Ok(val) = tok.parse::<i32>() else {
                            continue;
                        };
                        if matches!(val, 3000 | 1500 | 1800) || val > 3500 {
                            continue;
                        }
                        if dlen >= 2 && tok.starts_with('0') {
                            continue;
                        }
                        if start > 0 && matches!(chars[start - 1], '/' | '／') {
                            continue;
                        }
                        // `+16` is a gain preview, not the stat (live run 20261211-115758 read Vi 938 -> 16).
                        if start > 0 && matches!(chars[start - 1], '+' | '＋') {
                            continue;
                        }
                        cands.push(((cy - (cap_y - 0.05)).abs(), val));
                    }
                }
                if !cands.is_empty() {
                    cands.sort_by(|a, b| a.0.total_cmp(&b.0));
                    stats[k] = Some(cands[0].1);
                }
            }
        }
    }

    stats
}

pub(super) fn is_sp_badge_item(e: &SceneItem) -> bool {
    if e.centre()[1] < 0.20 {
        return false;
    }
    let up = clean_text(&e.text).to_uppercase();
    if up.is_empty() || up.chars().count() > 14 {
        return false;
    }
    if up.contains("率")
        || up.contains("確率")
        || up.contains("おすすめ")
        || up.contains("上限")
        || up.contains('%')
        || up.contains("UP")
        || up.contains("上昇")
        || up.contains("終了")
    {
        return false;
    }
    let trimmed = up.trim_matches(|c: char| {
        matches!(
            c,
            '!' | '！' | '.' | '・' | '+' | '★' | '☆' | '◆' | '◇' | '[' | ']' | '【' | '】'
                | '(' | ')' | '（' | '）'
        )
    });
    if trimmed == "SP"
        || matches!(
            trimmed,
            "SP発生"
                | "SP発生中"
                | "SPレッスン"
                | "SPレッス"
                | "SPレジェンド"
                | "SPレジェンドレッスン"
        )
    {
        return true;
    }
    if let Some(rest) = trimmed.strip_prefix("SP") {
        let rest = rest.trim_start_matches(|c: char| matches!(c, '.' | '・' | ':' | '：' | '-'));
        if matches!(
            rest,
            "VO" | "DA" | "VI" | "ボーカル" | "ダンス" | "ビジュアル" | "発生" | "発生中"
        ) || rest.contains("レッスン")
            || rest.contains("レッス")
            || rest.contains("発生")
        {
            return true;
        }
    }
    if let Some(prefix) = trimmed.strip_suffix("SP") {
        let prefix = prefix.trim_end_matches(|c: char| matches!(c, '.' | '・' | ':' | '：' | '-'));
        if matches!(
            prefix,
            "VO" | "DA" | "VI" | "ボーカル" | "ダンス" | "ビジュアル"
        ) {
            return true;
        }
    }
    false
}

pub(super) fn sp_badge_matches_tile(tile: &SceneItem, badge: &SceneItem) -> Option<f64> {
    let [tx, ty, tw, th] = tile.box_or_default();
    let [cx, cy] = tile.centre();
    let [bcx, bcy] = badge.centre();
    let x_lo = (tx as f64) - 0.06;
    let x_hi = (tx as f64) + (tw as f64) + 0.06;
    let y_lo = (ty as f64) - 0.20;
    let y_hi = (ty as f64) + (th as f64) + 0.10;
    let in_tile_band = ((bcx >= x_lo && bcx <= x_hi) || (bcx - cx).abs() <= 0.18)
        && bcy >= y_lo
        && bcy <= y_hi;
    if in_tile_band || tile.near(badge, 0.14) {
        Some((bcx - cx).abs() + (bcy - cy).abs() * 0.5)
    } else {
        None
    }
}

pub(super) fn find_explicit_gain(ct: &str) -> Option<f64> {
    let chars: Vec<char> = ct.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c != '+' {
            continue;
        }
        let mut j = i + 1;
        let start = j;
        while j < chars.len() && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j == start || (j - start) > 4 {
            continue;
        }
        if j < chars.len() && matches!(chars[j], '%' | '％') {
            continue;
        }
        let num: String = chars[start..j].iter().collect();
        if let Ok(v) = num.parse::<i32>() {
            if (20..=2000).contains(&v) {
                return Some(v as f64);
            }
        }
    }
    None
}

pub(super) fn classify_week_button(
    idx: usize,
    e: &SceneItem,
    all_els: &[SceneItem],
) -> Option<ParsedWeekOption> {
    let ct = clean_text(&e.text);
    if ct.is_empty() {
        return None;
    }
    let [cx, cy] = e.centre();
    if cy < 0.25 {
        return None;
    }
    if WEEK_NON_ACTION_MARKERS.iter().any(|&w| ct.contains(w)) {
        return None;
    }
    let low = ct.to_lowercase();
    let mut stat = detect_stat_token(&ct).map(|s| s.to_string());
    let is_legend_lesson = ct.contains("レジェンドレッスン");
    let mut sp = is_legend_lesson || low.contains("sp");

    let kind: &'static str;
    if ct.contains("中間試験")
        || ct.contains("最終試験")
        || ocr_close_label(&ct, "中間試験")
        || ocr_close_label(&ct, "最終試験")
    {
        kind = "exam";
        stat = None;
        sp = false;
    } else if ct.contains("追い込み") || ct.contains("おいこみ") || ocr_close_label(&ct, "追い込み")
    {
        kind = "oikomi";
        sp = false;
    } else if ct.contains("レッスン") || ct.contains("レッス") {
        kind = "lesson";
    } else if ocr_close_label(&ct, "特別指導") {
        kind = "special_guidance";
        stat = None;
        sp = false;
    } else if ct.contains("お出かけ")
        || ct.contains("おでかけ")
        || ocr_close_label(&ct, "おでかけ")
        || ocr_close_label(&ct, "お出かけ")
    {
        kind = "outing";
        stat = None;
        sp = false;
    } else if ct.trim() == "相談" {
        kind = "consult";
        stat = None;
        sp = false;
    } else if ct.contains("授業") {
        kind = "class";
        sp = false;
    } else if ct.contains("活動支給") || ocr_close_label(&ct, "活動支給") {
        kind = "allowance";
        stat = None;
        sp = false;
    } else if ct.contains("休む") {
        kind = "rest";
        stat = None;
        sp = false;
    } else {
        return None;
    }

    if matches!(kind, "lesson" | "oikomi") && stat.is_none() {
        for (j, other) in all_els.iter().enumerate() {
            if j == idx || !e.near(other, 0.14) {
                continue;
            }
            if let Some(st) = detect_stat_token(&other.text) {
                stat = Some(st.to_string());
                break;
            }
        }
    }

    let cost = match kind {
        "rest" | "consult" | "special_guidance" | "allowance" | "outing" | "exam" | "oikomi" => Some(0),
        "class" => Some(4),
        "lesson" => Some(if is_legend_lesson {
            10
        } else if sp {
            8
        } else {
            7
        }),
        _ => None,
    };
    // Leave expected_gain as None on lessons when OCR didn't read an explicit `+NNN` gain so
    // `pick::recommend_week_action` uses `ProduceMaster::lesson_spec(week, sp)` tier gains.
    let expected_gain = if kind == "lesson" {
        find_explicit_gain(&ct)
    } else if kind == "oikomi" {
        find_explicit_gain(&ct).or(Some(260.0))
    } else {
        None
    };

    Some(ParsedWeekOption {
        kind: kind.to_string(),
        stat,
        sp,
        label: e.text.trim().to_string(),
        box_xywh: e.box_or_default(),
        point: [round4(cx), round4(cy)],
        element_index: idx,
        stamina_cost: cost,
        expected_gain,
    })
}

/// A final-week price needs a unique label or a number just below
/// the detected HP fraction. Never use a screen-position-only guess.
pub(super) fn visit_budget(items: &[SceneItem], stamina: Option<(i32, i32)>) -> Option<i32> {
    let mut values = std::collections::BTreeSet::new();
    for e in items {
        if is_top_hud_bar_item(e, items, false) {
            if let Some((cur, mx, pp)) = parse_merged_hud_stamina_pp(&e.text) {
                if stamina == Some((cur, mx)) {
                    values.insert(pp);
                    continue;
                }
            }
        }
        let text = clean_text(&e.text);
        if let Some(n) = find_ppoint_label_re(&text).or_else(|| find_ppoint_trailing_re(&text)) {
            values.insert(n);
        }
        let hp = stamina.is_some()
            && (find_stamina_re(&text) == stamina
                || (is_top_hud_bar_item(e, items, true)
                    && parse_slash_misread_stamina(&e.text) == stamina));
        if !hp && !matches!(text.as_str(), "Pポイント" | "所持Pポイント" | "Ppt") {
            continue;
        }
        let [x, y] = e.centre();
        let Some(b) = e.box_xywh else { continue };
        let [_, _, w, h] = b.map(f64::from);
        for num in items {
            let [nx, ny] = num.centre();
            let label = clean_text(&num.text);
            if !is_pure_int(&label, 1, 4) {
                continue;
            }
            let adjacent = if hp {
                (nx - x).abs() <= w / 2.0 && ny > y && ny - y <= 2.5 * h
            } else {
                (nx - x).abs() <= w && (ny - y).abs() <= h
            };
            if adjacent {
                values.insert(label.parse().ok()?);
            }
        }
    }
    if let Some((cur, mx, y, [bx, by, w, h])) = parse_split_stamina_from_elements(items) {
        if stamina == Some((cur, mx)) {
            let x = bx + w / 2.0;
            for num in items {
                let [nx, ny] = num.centre();
                let label = clean_text(&num.text);
                if !is_pure_int(&label, 1, 4) {
                    continue;
                }
                if (nx - x).abs() <= w / 2.0 && ny > by + h * 0.85 && ny - y <= 2.5 * h {
                    values.insert(label.parse().ok()?);
                }
            }
        }
    }
    (values.len() == 1).then(|| *values.first().unwrap())
}

/// Parse weekly HUD counters (week, stamina, P-points, Vo/Da/Vi) and schedule buttons.
pub fn parse_week_status(
    items: &[SceneItem],
    total_weeks: u32,
    midterm_week: u32,
) -> ParsedWeekStatus {
    let total_weeks = if total_weeks == 0 {
        LEGEND_TOTAL_WEEKS
    } else {
        total_weeks
    };
    let midterm_week = if midterm_week == 0 {
        LEGEND_MIDTERM_WEEK
    } else {
        midterm_week
    };

    let joined = all_clean_texts(items).join(" ");
    let mut top_left_items: Vec<(f64, f64, String)> = items
        .iter()
        .filter(|e| {
            matches!(e.kind.as_str(), "button" | "text")
                && e.centre()[0] < 0.30
                && e.centre()[1] < 0.16
        })
        .filter_map(|e| {
            let ct = clean_text(&e.text);
            if ct.is_empty() {
                None
            } else {
                Some((e.centre()[1], e.box_or_default()[0] as f64, ct))
            }
        })
        .collect();
    top_left_items.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
    let top_left_joined = top_left_items
        .into_iter()
        .map(|(_, _, t)| t)
        .collect::<Vec<_>>()
        .join(" ");
    let mut week: Option<u32> = None;
    let mut weeks_remaining: Option<u32> = None;
    let mut weeks_to_exam: Option<u32> = None;
    let mut phase = "unknown".to_string();

    if let Some(rem_exam) = find_exam_weeks_re(&joined, "中間")
        .or_else(|| find_exam_weeks_re(&top_left_joined, "中間"))
    {
        phase = "midterm".to_string();
        weeks_to_exam = Some(rem_exam);
        let wk = midterm_week.saturating_sub(rem_exam).max(1);
        week = Some(wk);
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    } else if let Some(rem_exam) = find_exam_weeks_re(&joined, "最終")
        .or_else(|| find_exam_weeks_re(&top_left_joined, "最終"))
    {
        phase = "final".to_string();
        weeks_to_exam = Some(rem_exam);
        let wk = total_weeks.saturating_sub(rem_exam).max(1);
        week = Some(wk);
        weeks_remaining = Some(rem_exam);
    } else if let Some(rem) = find_remaining_weeks_re(&joined) {
        weeks_remaining = Some(rem);
        let wk = total_weeks.saturating_sub(rem).max(1);
        week = Some(wk);
        phase = if wk <= midterm_week {
            "midterm"
        } else {
            "final"
        }
        .to_string();
        weeks_to_exam = Some(if wk < midterm_week {
            midterm_week - wk
        } else {
            total_weeks.saturating_sub(wk)
        });
    } else if let Some(wk) = find_week_num_re(&joined) {
        week = Some(wk);
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
        phase = if wk <= midterm_week {
            "midterm"
        } else {
            "final"
        }
        .to_string();
        weeks_to_exam = Some(if wk < midterm_week {
            midterm_week - wk
        } else {
            total_weeks.saturating_sub(wk)
        });
    } else if joined.contains("明日は最終試験") {
        phase = "final".to_string();
        let wk = total_weeks.saturating_sub(1).max(1);
        week = Some(wk);
        weeks_to_exam = Some(total_weeks.saturating_sub(wk));
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    } else if joined.contains("明日は中間試験") {
        phase = "midterm".to_string();
        let wk = midterm_week.saturating_sub(1).max(1);
        week = Some(wk);
        weeks_to_exam = Some(midterm_week.saturating_sub(wk));
        weeks_remaining = Some(total_weeks.saturating_sub(wk));
    }

    let (stamina, max_stamina) = parse_stamina_from_elements(items);
    let p_points = if total_weeks == LEGEND_TOTAL_WEEKS && week == Some(17) {
        visit_budget(items, stamina.zip(max_stamina))
    } else {
        parse_ppoints_from_elements(items)
    };
    let [vo, da, vi] = parse_stats_from_elements(items);

    let sp_badges: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| is_sp_badge_item(e))
        .collect();

    let mut raw_opts: Vec<ParsedWeekOption> = Vec::new();
    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text" | "icon") {
            continue;
        }
        if let Some(opt) = classify_week_button(idx, e, items) {
            raw_opts.push(opt);
        }
    }

    raw_opts.sort_by_key(|o| {
        let el = &items[o.element_index];
        let is_pure_sp_badge_text = o.kind == "lesson"
            && el.kind != "button"
            && is_sp_badge_item(el)
            && detect_stat_token(&el.text).is_none();
        (
            el.kind != "button",
            is_pure_sp_badge_text,
            !o.sp,
            o.stat.is_none(),
        )
    });

    let mut dedup: Vec<ParsedWeekOption> = Vec::new();
    for opt in raw_opts {
        let opt_el = &items[opt.element_index];
        let [ox, oy] = opt_el.centre();
        let is_sp_badge_text = opt.kind == "lesson"
            && opt_el.kind != "button"
            && is_sp_badge_item(opt_el);
        let mut merged_into: Option<usize> = None;
        for (pi, prev) in dedup.iter().enumerate() {
            let [px, py] = items[prev.element_index].centre();
            let same_spot = (ox - px).abs() < 0.08 && (oy - py).abs() < 0.08;
            let same_action = opt.kind == prev.kind && opt.stat == prev.stat && opt.sp == prev.sp;
            // A distinct venue or a second disjoint copy must survive for
            // the desktop ambiguity check. Only collapse co-located OCR.
            if matches!(opt.kind.as_str(), "consult" | "special_guidance")
                || matches!(prev.kind.as_str(), "consult" | "special_guidance")
            {
                let prev_el = &items[prev.element_index];
                let co_located = opt_el.box_xywh.zip(prev_el.box_xywh).is_some_and(|(a, b)| {
                    (ox - px).abs() <= f64::from(a[2].max(b[2])) / 2.0
                        && (oy - py).abs() <= f64::from(a[3].max(b[3])) / 2.0
                });
                if same_action && co_located && opt_el.state == prev_el.state {
                    merged_into = Some(pi);
                    break;
                }
                continue;
            }
            let badge_over_tile = is_sp_badge_text
                && prev.kind == "lesson"
                && (ox - px).abs() < 0.10
                && (oy - py).abs() < 0.14;
            if same_spot || badge_over_tile || (same_action && !matches!(opt.kind.as_str(), "lesson" | "oikomi")) {
                merged_into = Some(pi);
                break;
            }
        }
        if let Some(pi) = merged_into {
            let prev = &mut dedup[pi];
            if prev.kind == "lesson" && opt.kind == "lesson" {
                if opt.sp && !prev.sp {
                    prev.sp = true;
                    if prev.stamina_cost == Some(7) {
                        prev.stamina_cost = Some(8);
                    }
                }
                if prev.stat.is_none() {
                    prev.stat = opt.stat;
                }
                if prev.expected_gain.is_none() {
                    prev.expected_gain = opt.expected_gain;
                }
            }
        } else {
            dedup.push(opt);
        }
    }

    // Attach floating SP badges (`SP`, `ＳＰ`, `SP発生`, `SPレッスン`, etc.) to their nearest
    // matching lesson tile so badges never miss on Android or leak onto adjacent tiles.
    for (badge_idx, badge) in &sp_badges {
        if dedup.iter().any(|o| o.element_index == *badge_idx) {
            continue;
        }
        let mut best: Option<(usize, f64)> = None;
        for (di, opt) in dedup.iter().enumerate() {
            if opt.kind != "lesson" {
                continue;
            }
            if let Some(dist) = sp_badge_matches_tile(&items[opt.element_index], badge) {
                if best.is_none_or(|(_, bd)| dist < bd) {
                    best = Some((di, dist));
                }
            }
        }
        if let Some((di, _)) = best {
            let opt = &mut dedup[di];
            if !opt.sp {
                opt.sp = true;
                if opt.stamina_cost == Some(7) {
                    opt.stamina_cost = Some(8);
                }
            }
        }
    }

    dedup.sort_by(|a, b| {
        let [ax, ay] = items[a.element_index].centre();
        let [bx, by] = items[b.element_index].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });

    let mut next_is_exam = false;
    let mut next_is_oikomi = false;
    if let Some(wte) = weeks_to_exam {
        next_is_exam = wte == 1 && !dedup.iter().any(|o| o.kind == "exam");
        // In 初 レジェンド (total_weeks >= 18), Week 9 and Week 17 (wte == 1) are 特別指導
        // (0 stamina cost), NOT 追い込みレッスン. Only Regular/Pro/Master (total_weeks <= 16)
        // have an 追い込み week directly before exams.
        next_is_oikomi = total_weeks < LEGEND_TOTAL_WEEKS
            && wte == 2
            && !dedup.iter().any(|o| o.kind == "oikomi");
    }

    ParsedWeekStatus {
        week,
        total_weeks,
        midterm_week,
        weeks_remaining,
        weeks_to_exam,
        phase,
        stamina,
        max_stamina,
        p_points,
        stats: ParsedStats { vo, da, vi },
        next_is_oikomi,
        next_is_exam,
        options: dedup,
    }
}

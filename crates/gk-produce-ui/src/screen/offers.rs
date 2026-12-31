//! Card offer, P-drink offer/overflow, deck picker, and bottom-bar drink parsers.

use std::collections::{HashMap, HashSet};

use crate::guard::SceneItem;
use gk_produce::pick::DEFAULT_MAX_DRINK_SLOTS;
use gk_rules::{round2, round3, round4};

use super::catalog::*;
use super::classify::{
    contains_acquire_header, is_drink_overflow_screen, is_upgrade_confirm_text,
};
use super::helpers::*;
use super::types::*;

// ───────────────────────────── card / drink / deck / consult / event / result parsers ─────────────────────────────

/// P-coin icon glyphs emitted by OCR before `相談` tile and service prices.
pub(super) const CONSULT_COIN_PREFIXES: &[char] = &['P', '?', '℗', '©', '®', '$', '¥', '☃', '○', '●', '◎'];

pub(super) fn strip_consult_coin_prefix(s: &str) -> &str {
    let s = s.trim_start();
    if let Some(rest) = s
        .strip_prefix("Pポイント")
        .or_else(|| s.strip_prefix("Ppt"))
    {
        return rest.trim_start();
    }
    let mut chars = s.chars();
    if let Some(first) = chars.next() {
        if CONSULT_COIN_PREFIXES.contains(&first) {
            return chars.as_str().trim_start();
        }
    }
    s
}

/// Parses a single unambiguous consult P-point price (`10..=500`), stripping an optional
/// leading coin-icon glyph (`[P?℗©®$¥☃○●◎]`) and/or trailing `P`/`Ppt`/`Pポイント`.
pub(super) fn parse_single_consult_price(raw_tok: &str) -> Option<i32> {
    let s = strip_consult_coin_prefix(raw_tok).trim();
    let stem = s
        .strip_suffix("Pポイント")
        .or_else(|| s.strip_suffix("Ppt"))
        .or_else(|| s.strip_suffix('P'))
        .unwrap_or(s)
        .trim();
    if !is_pure_int(stem, 2, 3) || stem.starts_with('0') {
        return None;
    }
    stem.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n))
}

/// Parses a `相談` tile price pill (single price like `'©100'` / `'P 110'` / `'50P'` or a
/// two-token SALE pill `'P 75 52'` / `'? 100 70'` where `sale < orig`), rejecting ambiguous
/// or malformed numbers (`'P 10070'`, `'© 100 200'`, `'12.5'`, `'50%'`, `'©100abc'`).
pub(super) fn parse_consult_price_pill(raw: &str) -> Option<i32> {
    let norm = nfkc_preserve_spaces(raw);
    if norm.is_empty() {
        return None;
    }
    let stripped = strip_consult_coin_prefix(&norm);
    let toks: Vec<&str> = stripped.split_whitespace().collect();
    match toks.as_slice() {
        [only] => parse_single_consult_price(only),
        [num, unit] if matches!(*unit, "P" | "Ppt" | "Pポイント") => {
            parse_single_consult_price(num)
        }
        [orig_s, sale_s] => {
            let orig = parse_single_consult_price(orig_s)?;
            let sale = parse_single_consult_price(sale_s)?;
            (sale < orig).then_some(sale)
        }
        _ => None,
    }
}

/// Parses an inline price from a `相談` service button (`'強化 100'`, `'削除 ©100'`,
/// `'☃ 強化 100'`, `'強化 ℗ 50'`, `'削除 100P'`) while rejecting ambiguous or malformed
/// numbers (`'削除 10070'`, `'削除 100 200'`, `'強化 50%'`, `'削除 12.5'`).
pub(super) fn inline_price(target: &SceneItem) -> Option<i32> {
    let norm = nfkc_preserve_spaces(&target.text);
    if norm.is_empty() {
        return None;
    }
    if let Some(v) = parse_consult_price_pill(&norm) {
        return Some(v);
    }
    let toks: Vec<&str> = norm.split_whitespace().collect();
    if toks.len() >= 2 {
        // Two-token trailing price: `... © 100` or `... 100 P`.
        if toks.len() >= 3 {
            let prefix_has_digit = toks[..toks.len() - 2]
                .iter()
                .any(|t| t.chars().any(|c| c.is_ascii_digit()));
            if !prefix_has_digit {
                let a = toks[toks.len() - 2];
                let b = toks[toks.len() - 1];
                let is_coin_tok = {
                    let mut cs = a.chars();
                    matches!((cs.next(), cs.next()), (Some(c), None) if CONSULT_COIN_PREFIXES.contains(&c))
                };
                if is_coin_tok {
                    if let Some(v) = parse_single_consult_price(b) {
                        return Some(v);
                    }
                }
                if matches!(b, "P" | "Ppt" | "Pポイント") {
                    if let Some(v) = parse_single_consult_price(a) {
                        return Some(v);
                    }
                }
            }
        }
        // Single-token trailing price: `... ©100`, `... 100`, `... 100P`.
        let prefix_has_digit = toks[..toks.len() - 1]
            .iter()
            .any(|t| t.chars().any(|c| c.is_ascii_digit()));
        if !prefix_has_digit {
            if let Some(v) = parse_single_consult_price(toks[toks.len() - 1]) {
                return Some(v);
            }
        }
        return None;
    }

    // Single unspaced token such as `強化©100` or `削除100P`.
    let only = toks[0];
    let first_digit_byte = only.find(|c: char| c.is_ascii_digit())?;
    let tail = &only[first_digit_byte..];
    // Reject if a malformed non-coin punctuation char (e.g. `.` or `/`) immediately precedes digits.
    if let Some(prev) = only[..first_digit_byte].chars().next_back() {
        if matches!(prev, '.' | '/' | '%' | '％' | '-' | '+') {
            return None;
        }
    }
    parse_single_consult_price(tail)
}

pub(super) fn nearby_price(items: &[SceneItem], target_idx: usize) -> Option<i32> {
    let target = &items[target_idx];
    if let Some(p) = inline_price(target) {
        return Some(p);
    }
    let [tx, ty] = target.centre();
    let tbox = target.box_xywh.map(|b| b.map(f64::from));
    let mut best: Option<(f64, f64, i32)> = None;
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let Some(val) = parse_consult_price_pill(&other.text) else {
            continue;
        };
        let [ox, oy] = other.centre();
        let dx = (ox - tx).abs();
        let dy = oy - ty;
        let same_row_adjacent = match (tbox, other.box_xywh.map(|b| b.map(f64::from))) {
            (Some([tbx, tby, tbw, tbh]), Some([obx, oby, obw, obh]))
                if tbw > 0.0 && tbh > 0.0 && obw > 0.0 && obh > 0.0 =>
            {
                let horiz_gap = obx - (tbx + tbw);
                (oby - tby).abs() <= tbh.max(obh) * 0.6
                    && horiz_gap >= -tbh * 0.5
                    && horiz_gap <= tbh.max(obh) * 1.5
            }
            _ => false,
        };
        if (dx <= 0.16 && (-0.04..=0.14).contains(&dy)) || same_row_adjacent {
            let k0 = round2(dy.abs());
            let k1 = if dx <= 0.12 { -ox } else { dx };
            let better = match best {
                None => true,
                Some((b0, b1, _)) => (k0, k1) < (b0, b1),
            };
            if better {
                best = Some((k0, k1, val));
            }
        }
    }
    best.map(|(_, _, v)| v)
}

pub(super) fn extract_offers(
    items: &[SceneItem],
    entries: &[(String, String)],
    descs: &HashMap<String, DescEntry>,
    other_entries: &[&[(String, String)]],
    kind: &str,
    with_prices: bool,
) -> Vec<OfferCandidate> {
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });

    let mut found: Vec<OfferCandidate> = Vec::new();
    let mut seen_spots: Vec<[f64; 2]> = Vec::new();
    for idx in order {
        let e = &items[idx];
        if e.kind == "dialog" {
            continue;
        }
        // Respect detector tile classification: e.g. a `drink` or `item` tile
        // must never be extracted as a skill card offer (and vice versa).
        if e.kind == "tile" && !e.tile_class.is_empty() && e.tile_class != kind {
            continue;
        }
        let pt = e.centre();
        // Exclude top screen header chrome (`cy < 0.065`, or top-left header `button`)
        // and bottom HUD / held-drinks bar (`cy >= 0.88`): never a selectable offer or card title.
        // Prevents clipped headers like `チェン` / `チェンジ` from fuzzy-matching cards (`イメチェン`).
        if pt[1] < 0.065 || pt[1] >= 0.88 || (e.kind == "button" && pt[1] < 0.12 && pt[0] < 0.45) {
            continue;
        }
        // Exclude deck-picker chrome headers/toggles in the upper preview band from card matching.
        if kind == "card" && pt[1] < 0.30 {
            let ct = clean_text(&e.text);
            if matches!(
                ct.as_str(),
                "チェンジ"
                    | "チェン"
                    | "チエンジ"
                    | "チエン"
                    | "スキルカードチェンジ"
                    | "削除"
                    | "強化"
                    | "強化確認"
                    | "カスタマイズ確認"
            ) {
                continue;
            }
        }
        let region = if kind == "card" && pt[1] < 0.30 {
            DescRegion::TopPreview
        } else if kind == "drink" && e.kind == "text" && (0.34..=0.48).contains(&pt[1]) {
            DescRegion::MidPreview
        } else {
            DescRegion::OfferBox
        };
        // A detector-confirmed card tile can have an exact catalogue title containing
        // an effect keyword. Never extend this exception to fuzzy hits or free text.
        let title = e.text.trim();
        let exact_effect_title = kind == "card"
            && e.kind == "tile"
            && e.tile_class == kind
            && !is_ui_noise_exact(&clean_text(title))
            && EFFECT_LINE_MARKERS.iter().any(|m| title.contains(m))
            && entries.iter().any(|(name, _)| name == title);
        let (matched, score) = if exact_effect_title {
            (title.to_owned(), 1.0)
        } else {
            let desc = collect_nearby_desc(items, idx, region);
            let Some(hit) =
                match_catalogue_with_desc(title, desc.as_deref(), entries, descs, 0.68)
            else {
                continue;
            };
            hit
        };
        // Reject cross-catalog fuzzy collisions: e.g. known P-drink `ブーストエキス`
        // must never substring-match the shorter skill card `ブースト` (0.7273).
        if score < 1.0
            && other_entries.iter().any(|other| {
                match_catalogue_name(&e.text, other, 0.85)
                    .is_some_and(|(_, other_score)| other_score > score)
            })
        {
            continue;
        }
        if seen_spots
            .iter()
            .any(|s| (pt[0] - s[0]).abs() < 0.05 && (pt[1] - s[1]).abs() < 0.05)
        {
            continue;
        }
        seen_spots.push(pt);
        let price = if with_prices {
            nearby_price(items, idx)
        } else {
            None
        };
        found.push(OfferCandidate {
            name: matched,
            raw_text: e.text.trim().to_string(),
            match_score: score,
            box_xywh: e.box_or_default(),
            point: [round4(pt[0]), round4(pt[1])],
            element_index: idx,
            price,
            kind: kind.to_string(),
        });
    }
    found
}

pub(super) fn is_sold_out_el(items: &[SceneItem], target_idx: usize) -> bool {
    let target = &items[target_idx];
    if target.state == "dim" {
        return true;
    }
    let ct = clean_text(&target.text).to_uppercase();
    if SOLD_OUT_MARKERS.iter().any(|&m| ct.contains(m)) {
        return true;
    }
    let [tx, ty] = target.centre();
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let oct = clean_text(&other.text).to_uppercase();
        if !SOLD_OUT_MARKERS.iter().any(|&m| oct.contains(m)) {
            continue;
        }
        let [ox, oy] = other.centre();
        if (ox - tx).abs() <= 0.10 && (oy - ty).abs() <= 0.08 {
            return true;
        }
    }
    false
}

pub(super) fn find_bottom_cancel(items: &[SceneItem]) -> Option<usize> {
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let cleaned = clean_text(&e.text);
        let stripped = cleaned
            .trim_start_matches(&['×', '✕', 'X', 'x', ' '][..])
            .trim();
        if stripped == "キャンセル" {
            return Some(i);
        }
    }
    None
}

pub(super) fn find_picker_skip(items: &[SceneItem], extra: &[&str]) -> Option<usize> {
    let mut exact: HashSet<String> = PICKER_SKIP_EXACT
        .iter()
        .map(|w| clean_text(w).to_lowercase())
        .collect();
    for &w in extra {
        exact.insert(clean_text(w).to_lowercase());
    }

    let mut matches: Vec<(u8, u8, u8, i64, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let raw_clean = clean_text(&e.text);
        let stripped = raw_clean
            .trim_start_matches(&['×', '✕', 'X', 'x', '□', '☐', '☑', '✓', '✔', '[', ']', ' '][..])
            .trim();
        let low = stripped.to_lowercase();
        if low.is_empty() {
            continue;
        }
        let is_exact = exact.contains(&low);
        let is_short_btn = e.kind == "button"
            && stripped.chars().count() <= 8
            && exact.iter().any(|w| low.contains(w.as_str()))
            && !["ターン", "以降", "効果", "使用"]
                .iter()
                .any(|&m| raw_clean.contains(m));
        let is_decline_checkbox = e.kind == "text"
            && (0.74..=0.81).contains(&e.centre()[1])
            && stripped.chars().count() <= 8
            && low.contains("受け取らない");
        if is_exact || is_short_btn || is_decline_checkbox {
            let state_rank = if e.state == "primary" {
                0
            } else if e.state != "dim" {
                1
            } else {
                2
            };
            let neg_y = -(round3(e.centre()[1]) * 1000.0).round() as i64;
            matches.push((
                if is_exact { 0 } else { 1 },
                if e.kind == "button" { 0 } else { 1 },
                state_rank,
                neg_y,
                i,
            ));
        }
    }
    matches.sort_by_key(|t| (t.0, t.1, t.2, t.3));
    matches.first().map(|t| t.4)
}

/// Parse candidate skill cards and action buttons on a card-pick / upgrade / delete / change screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_card_offers`.
pub fn parse_card_offers(items: &[SceneItem], catalog: &ScreenCatalog) -> CardOffers {
    let all_cands = extract_offers(
        items,
        &catalog.card_entries,
        &catalog.card_descs,
        &[&catalog.drink_entries, &catalog.item_entries],
        "card",
        false,
    );
    let preview_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].centre()[1] < 0.30)
        .cloned()
        .collect();
    let grid_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].centre()[1] >= 0.30)
        .cloned()
        .collect();

    let bottom_btns: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| e.kind == "button" && e.centre()[1] >= 0.78)
        .map(|(i, _)| i)
        .collect();
    const CONFIRM_WORDS_EXACT: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "強化する",
        "+強化する",
        "削除する",
        "チェンジする",
        "チエンジする",
        "決定する",
        "決定",
        "強化",
        "+強化",
        "削除",
        "チェンジ",
        "チエンジ",
        "チェン",
        "チエン",
    ];
    let mut confirm_idx: Option<usize> = None;
    'exact_loop: for &w in CONFIRM_WORDS_EXACT {
        let cw = clean_text(w);
        for &bi in &bottom_btns {
            if clean_text(&items[bi].text) == cw {
                confirm_idx = Some(bi);
                break 'exact_loop;
            }
        }
    }
    const CONFIRM_WORDS_CONTAINS: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "強化する",
        "削除する",
        "チェンジする",
        "チエンジする",
        "チェンジ",
        "チエンジ",
        "チェン",
        "チエン",
        "決定する",
        "決定",
    ];
    if confirm_idx.is_none() {
        for &bi in &bottom_btns {
            let ct = clean_text(&items[bi].text);
            if is_upgrade_confirm_text(&ct) {
                confirm_idx = Some(bi);
                break;
            }
        }
    }
    if confirm_idx.is_none() {
        'contains_loop: for &w in CONFIRM_WORDS_CONTAINS {
            let cw = clean_text(w);
            for &bi in &bottom_btns {
                let ct = clean_text(&items[bi].text);
                if ct.contains(&cw) && !ct.contains("ガイド") && !ct.contains("ない") {
                    confirm_idx = Some(bi);
                    break 'contains_loop;
                }
            }
        }
    }
    if confirm_idx.is_none() {
        let non_header_btns: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                e.kind == "button" && !(e.centre()[1] < 0.12 && e.centre()[0] < 0.45)
            })
            .map(|(i, _)| i)
            .collect();
        'fallback_loop: for &w in CONFIRM_WORDS_CONTAINS {
            let cw = clean_text(w);
            for &bi in &non_header_btns {
                if clean_text(&items[bi].text) == cw {
                    confirm_idx = Some(bi);
                    break 'fallback_loop;
                }
            }
        }
    }

    let selected_name = if let Some(first) = preview_cands.first() {
        Some(first.name.clone())
    } else if let Some(ci) = confirm_idx {
        if items[ci].state == "primary" && grid_cands.len() == 1 {
            Some(grid_cands[0].name.clone())
        } else {
            None
        }
    } else {
        None
    };

    let candidates = if !grid_cands.is_empty() {
        grid_cands
    } else if confirm_idx.is_some_and(|ci| items[ci].centre()[1] >= 0.78) {
        Vec::new()
    } else {
        all_cands
    };

    let is_select_acquire = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        let ct = clean_text(&e.text);
        cy < 0.10 && cx < 0.45 && ct.to_uppercase().contains("SELECT") && ct.contains("獲得")
    });

    let skip_el = find_picker_skip(items, &[]).map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let reroll_el = find_any(items, &["再抽選", "引き直す"], BUTTON_TEXT_KINDS)
        .map(|i| UiTarget::from_item(i, &items[i]));
    let recommended_el =
        find_any(items, &["おすすめ"], BUTTON_TEXT_KINDS).map(|i| UiTarget::from_item(i, &items[i]));

    let can_skip = skip_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state != "dim");
    let has_reroll = reroll_el.is_some();
    let rerolls_left = parse_rerolls_left(items, reroll_el.as_ref());
    let has_recommended = recommended_el.is_some();

    CardOffers {
        candidates,
        preview_candidates: preview_cands,
        skip_el,
        confirm_el,
        reroll_el,
        recommended_el,
        selected_name,
        is_select_acquire,
        can_skip,
        has_confirm,
        confirm_enabled,
        has_reroll,
        rerolls_left,
        has_recommended,
    }
}

/// Count of rerolls left: `0` when the button is dim, else the `あとN回` text inside the button
/// or within a small box around it (the card-removal counter sits on the other side of the screen).
pub(super) fn parse_rerolls_left(items: &[SceneItem], reroll: Option<&UiTarget>) -> Option<u32> {
    let rr = reroll?;
    if rr.state == "dim" {
        return Some(0);
    }
    let parse = |text: &str| -> Option<u32> {
        let t = clean_text(text);
        let idx = t.find("あと")?;
        let digits: String = t[idx + "あと".len()..]
            .chars()
            .skip_while(|c| !c.is_ascii_digit())
            .take_while(|c| c.is_ascii_digit())
            .collect();
        if !t[idx..].contains('回') {
            return None;
        }
        digits.parse().ok()
    };
    if let Some(n) = parse(&rr.text) {
        return Some(n);
    }
    let [rx, ry] = rr.point;
    items
        .iter()
        .filter(|e| {
            let [cx, cy] = e.centre();
            (cx - rx).abs() < 0.2 && (cy - ry).abs() < 0.12
        })
        .find_map(|e| parse(&e.text))
}

pub(super) fn extract_picker_selected_title(items: &[SceneItem]) -> Option<String> {
    extract_picker_selected_title_idx(items).map(|i| items[i].text.trim().to_string())
}

pub(super) fn extract_picker_selected_title_idx(items: &[SceneItem]) -> Option<usize> {
    let mut cands: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let [cx, cy] = e.centre();
            e.kind == "text" && (0.35..=0.43).contains(&cy) && (0.20..=0.80).contains(&cx)
        })
        .collect();
    cands.sort_by(|(_, a), (_, b)| {
        let [ax, ay] = a.centre();
        let [bx, by] = b.centre();
        ay.total_cmp(&by)
            .then_with(|| (ax - 0.5).abs().total_cmp(&(bx - 0.5).abs()))
    });
    for (i, e) in cands {
        let txt = e.text.trim();
        if !txt.is_empty() && !is_ui_or_effect_text(txt) {
            return Some(i);
        }
    }
    None
}

pub(super) fn extract_picker_selected_pitem_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let idx = extract_picker_selected_title_idx(items)?;
    let txt = items[idx].text.trim();
    let desc = collect_nearby_desc(items, idx, DescRegion::MidPreview);
    if let Some((matched, _)) = match_catalogue_with_desc(
        txt,
        desc.as_deref(),
        &catalog.item_entries,
        &catalog.item_descs,
        0.70,
    ) {
        if name_key(txt, false) == name_key(&matched, false) {
            return Some(txt.to_string());
        }
        return Some(matched);
    }
    Some(txt.to_string())
}

// POLICY[OFFER-04] Add keyword points instead of simulating the retained set.
/// Heuristic priority score for a `Pドリンク所持上限` row's effect description.
pub fn score_overflow_row_text(text: &str) -> f64 {
    let ct = clean_text(text);
    if ct.is_empty() {
        return 0.0;
    }
    let mut score = 0.0;
    let mut matched_extra_play = false;
    for &(kw, weight) in OVERFLOW_EFFECT_WEIGHTS {
        if ct.contains(kw) {
            if kw == "使用数追加" && matched_extra_play {
                continue;
            }
            if kw == "パラメータ上昇量" && ct.contains("パラメータ上昇量増加") {
                continue;
            }
            if kw == "スキルカード使用数追加" {
                matched_extra_play = true;
            }
            score += weight;
        }
    }
    score
}

pub(super) fn parse_overflow_drink_rows(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    confirm_idx: Option<usize>,
) -> Vec<OverflowDrinkRow> {
    let recv_hdr = find_any(items, &["受け取ったドリンク"], BUTTON_TEXT_KINDS);
    let held_hdr = find_any(items, &["手持ちのドリンク"], BUTTON_TEXT_KINDS);

    let recv_bottom = recv_hdr.map_or(0.295, |i| {
        let b = items[i].box_or_default();
        b[1] as f64 + b[3] as f64
    });
    let held_top = held_hdr.map_or(0.445, |i| items[i].box_or_default()[1] as f64);
    let held_bottom = held_hdr.map_or(0.473, |i| {
        let b = items[i].box_or_default();
        b[1] as f64 + b[3] as f64
    });
    let bottom_limit = confirm_idx.map_or(0.855, |i| items[i].box_or_default()[1] as f64 - 0.01);

    let mut selected_bands: Vec<(f64, f64, Vec<String>)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        let b = e.box_or_default();
        let cy = e.centre()[1];
        if e.kind == "button"
            && b[2] as f64 >= 0.65
            && cy >= recv_bottom - 0.02
            && cy <= bottom_limit
        {
            let y1 = b[1] as f64;
            let y2 = b[1] as f64 + b[3] as f64;
            let mut texts = Vec::new();
            let ct = clean_text(&e.text);
            if !ct.is_empty() {
                texts.push(ct);
            }
            for (j, other) in items.iter().enumerate() {
                if j == i || !matches!(other.kind.as_str(), "text" | "button") {
                    continue;
                }
                if (other.box_or_default()[0] as f64) < 0.15 {
                    continue;
                }
                let ocy = other.centre()[1];
                if ocy >= y1 - 0.005 && ocy <= y2 + 0.005 {
                    let ot = clean_text(&other.text);
                    if !ot.is_empty() && !texts.contains(&ot) {
                        texts.push(ot);
                    }
                }
            }
            selected_bands.push((y1, y2, texts));
        }
    }

    let in_selected_band = |cy: f64| -> bool {
        selected_bands
            .iter()
            .any(|&(y1, y2, _)| cy >= y1 - 0.005 && cy <= y2 + 0.005)
    };

    let mut raw_rows: Vec<(f64, &'static str, String, bool)> = Vec::new();
    for (y1, y2, texts) in &selected_bands {
        let cy = (y1 + y2) / 2.0;
        let section = if cy < held_top { "received" } else { "held" };
        raw_rows.push((cy, section, texts.join(" "), true));
    }

    // Unselected received drink row.
    let mut recv_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "text" | "button")
                && (e.box_or_default()[0] as f64) >= 0.15
                && cy >= recv_bottom
                && cy < held_top - 0.005
                && !in_selected_band(cy)
                && !clean_text(&e.text).is_empty()
        })
        .collect();
    if !recv_els.is_empty() {
        recv_els.sort_by(|a, b| {
            let ab = a.box_or_default();
            let bb = b.box_or_default();
            let a_line = ((ab[1] as f64 + ab[3] as f64 * 0.5) / 0.015).round() as i32;
            let b_line = ((bb[1] as f64 + bb[3] as f64 * 0.5) / 0.015).round() as i32;
            a_line.cmp(&b_line).then_with(|| ab[0].total_cmp(&bb[0]))
        });
        let y1 = recv_els
            .iter()
            .map(|e| e.box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let y2 = recv_els
            .iter()
            .map(|e| {
                let b = e.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let text = recv_els
            .iter()
            .map(|e| clean_text(&e.text))
            .collect::<Vec<_>>()
            .join(" ");
        raw_rows.push(((y1 + y2) / 2.0, "received", text, false));
    }

    // Unselected held drink rows.
    let mut held_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "text" | "button")
                && (e.box_or_default()[0] as f64) >= 0.15
                && cy >= held_bottom
                && cy < bottom_limit
                && !in_selected_band(cy)
                && !clean_text(&e.text).is_empty()
        })
        .collect();
    held_els.sort_by(|a, b| {
        let ab = a.box_or_default();
        let bb = b.box_or_default();
        let a_line = ((ab[1] as f64 + ab[3] as f64 * 0.5) / 0.015).round() as i32;
        let b_line = ((bb[1] as f64 + bb[3] as f64 * 0.5) / 0.015).round() as i32;
        a_line.cmp(&b_line).then_with(|| ab[0].total_cmp(&bb[0]))
    });
    let mut clusters: Vec<Vec<&SceneItem>> = Vec::new();
    for e in held_els {
        if clusters.is_empty() {
            clusters.push(vec![e]);
            continue;
        }
        let prev_bottom = clusters
            .last()
            .unwrap()
            .iter()
            .map(|item| {
                let b = item.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        if (e.box_or_default()[1] as f64) - prev_bottom > 0.030 {
            clusters.push(vec![e]);
        } else {
            clusters.last_mut().unwrap().push(e);
        }
    }
    for cl in clusters {
        let y1 = cl
            .iter()
            .map(|e| e.box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let y2 = cl
            .iter()
            .map(|e| {
                let b = e.box_or_default();
                b[1] as f64 + b[3] as f64
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let text = cl
            .iter()
            .map(|e| clean_text(&e.text))
            .collect::<Vec<_>>()
            .join(" ");
        raw_rows.push(((y1 + y2) / 2.0, "held", text, false));
    }

    for (idx, &fy) in OVERFLOW_ROW_FALLBACK_Y.iter().enumerate() {
        if !raw_rows.iter().any(|(cy, _, _, _)| (cy - fy).abs() < 0.055) {
            raw_rows.push((
                fy,
                if idx == 0 { "received" } else { "held" },
                String::new(),
                false,
            ));
        }
    }

    raw_rows.sort_by(|a, b| a.0.total_cmp(&b.0));
    raw_rows
        .into_iter()
        .enumerate()
        .map(|(i, (cy, section, text, selected))| {
            let drink_name = if text.is_empty() {
                None
            } else {
                match_catalogue_with_desc(
                    &text,
                    Some(&text),
                    &catalog.drink_entries,
                    &catalog.drink_descs,
                    0.68,
                )
                .map(|(n, _)| n)
            };
            OverflowDrinkRow {
                index: i,
                section: section.to_string(),
                text,
                point: [OVERFLOW_ROW_TAP_X, round4(cy)],
                selected,
                drink_name,
            }
        })
        .collect()
}

/// Parse candidate P-drinks (or P-items) and action buttons on a P-drink / P-item pick / swap / overflow screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_drink_offers`.
pub fn parse_drink_offers(items: &[SceneItem], catalog: &ScreenCatalog) -> DrinkOffers {
    let joined = all_clean_texts(items).join(" ");
    let is_overflow = is_drink_overflow_screen(items, &joined);
    if is_overflow {
        let confirm_idx = find_any(
            items,
            &["残す", "決定する", "決定", "交換する", "交換"],
            BUTTON_ONLY_KINDS,
        )
        .or_else(|| {
            let held_y = find_any(items, &["手持ちのドリンク"], BUTTON_TEXT_KINDS)
                .map_or(0.0, |i| items[i].box_or_default()[1] as f64);
            let words = ["残す", "決定する", "決定", "交換する", "交換"];
            items
                .iter()
                .enumerate()
                .filter(|(_, e)| {
                    e.kind == "text"
                        && (e.box_or_default()[1] as f64) > held_y
                        && words.iter().any(|w| clean_text(&e.text) == *w)
                })
                .max_by(|(_, a), (_, b)| a.centre()[1].total_cmp(&b.centre()[1]))
                .map(|(i, _)| i)
        });
        let remaining_select = find_overflow_remaining_re(&joined);
        let overflow_rows = parse_overflow_drink_rows(items, catalog, confirm_idx);
        let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| {
            c.state != "dim" && (c.kind == "button" || remaining_select == Some(0))
        });
        let slot_count = overflow_rows.len();
        return DrinkOffers {
            candidates: extract_offers(
                items,
                &catalog.drink_entries,
                &catalog.drink_descs,
                &[&catalog.card_entries, &catalog.item_entries],
                "drink",
                false,
            ),
            skip_el: None,
            confirm_el,
            replace_els: Vec::new(),
            slot_count,
            is_pitem: false,
            selected_name: None,
            is_overflow: true,
            overflow_rows,
            remaining_select,
            receive_blocked_by_cap: false,
            can_skip: false,
            has_confirm,
            confirm_enabled,
            replace_slots: 0,
        };
    }

    let replace_els: Vec<UiTarget> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            e.kind == "button" && {
                let ct = clean_text(&e.text);
                ["入れ替え", "交換", "破棄して獲得"]
                    .iter()
                    .any(|&w| ct.contains(w))
            }
        })
        .map(|(i, e)| UiTarget::from_item(i, e))
        .collect();

    let new_badges: Vec<&SceneItem> = items
        .iter()
        .filter(|e| clean_text(&e.text) == "NEW" && (0.58..=0.66).contains(&e.centre()[1]))
        .collect();
    let slot_count = if new_badges.len() == 2
        && new_badges
            .iter()
            .all(|b| (0.32..=0.68).contains(&b.centre()[0]))
    {
        2
    } else {
        3
    };

    let all_cands = extract_offers(
        items,
        &catalog.drink_entries,
        &catalog.drink_descs,
        &[&catalog.card_entries, &catalog.item_entries],
        "drink",
        false,
    );
    let bottom_btns: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| e.kind == "button" && e.centre()[1] >= 0.78)
        .map(|(i, _)| i)
        .collect();
    const CONFIRM_WORDS: &[&str] = &[
        "受け取る",
        "獲得する",
        "獲得",
        "交換する",
        "交換",
        "決定する",
        "決定",
    ];
    let mut confirm_idx: Option<usize> = None;
    'exact_loop: for &w in CONFIRM_WORDS {
        let cw = clean_text(w);
        for &bi in &bottom_btns {
            if clean_text(&items[bi].text) == cw {
                confirm_idx = Some(bi);
                break 'exact_loop;
            }
        }
    }
    if confirm_idx.is_none() {
        'contains_loop: for &w in CONFIRM_WORDS {
            let cw = clean_text(w);
            for &bi in &bottom_btns {
                let ct = clean_text(&items[bi].text);
                if contains_acquire_header(&ct, &cw) && !ct.contains("ガイド") && !ct.contains("ない")
                {
                    confirm_idx = Some(bi);
                    break 'contains_loop;
                }
            }
        }
    }
    if confirm_idx.is_none() {
        if let Some(cand) = find_any(items, CONFIRM_WORDS, BUTTON_ONLY_KINDS) {
            let ct = clean_text(&items[cand].text);
            if !ct.contains("ない") && !ct.contains("獲得時") {
                confirm_idx = Some(cand);
            }
        }
    }
    if confirm_idx.is_none() {
        confirm_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "text"
                && e.centre()[1] >= 0.78
                && ct.contains("受け取る")
                && !ct.contains("受け取らない")
            {
                Some(i)
            } else {
                None
            }
        });
    }

    let has_receive_confirm = confirm_idx.is_some_and(|ci| {
        let ct = clean_text(&items[ci].text);
        ct.contains("受け取る") && !ct.contains("受け取らない") && items[ci].centre()[1] >= 0.75
    });

    let tile_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| items[c.element_index].kind == "tile")
        .cloned()
        .collect();
    let preview_cands: Vec<OfferCandidate> = all_cands
        .iter()
        .filter(|c| {
            let e = &items[c.element_index];
            e.kind == "text" && (0.34..=0.56).contains(&e.centre()[1])
        })
        .cloned()
        .collect();

    let candidates = if !tile_cands.is_empty() {
        tile_cands.clone()
    } else if has_receive_confirm && !preview_cands.is_empty() {
        all_cands
            .iter()
            .filter(|c| !preview_cands.contains(c))
            .cloned()
            .collect()
    } else {
        all_cands.clone()
    };

    let joined_no_passive_pitem = joined.replace("Pアイテム獲得時", "");
    let explicit_pitem = ["受け取るPアイテム", "Pアイテム選択", "Pアイテム獲得", "Pアイテム"]
        .iter()
        .any(|&w| joined_no_passive_pitem.contains(w))
        || matches_receive_pick_prompt(
            &joined_no_passive_pitem,
            8,
            &["Pアイテム", "アイテム", "アイテ"],
        );
    let explicit_drink = ["Pドリンク", "Pドリン", "ドリンク"]
        .iter()
        .any(|&w| joined.contains(w))
        || matches_receive_pick_prompt(&joined, 8, &["Pドリンク", "ドリンク"])
        || matches_drink_skip_prompt(&joined);

    let confirm_receive_primary =
        has_receive_confirm && confirm_idx.is_some_and(|ci| items[ci].state == "primary");
    let confirm_receive_enabled = has_receive_confirm
        && confirm_idx.is_some_and(|ci| {
            items[ci].state == "primary"
                || (items[ci].state != "dim" && !preview_cands.is_empty())
        });
    let has_bottom_cap_pill = items
        .iter()
        .any(|e| clean_text(&e.text).contains("Pドリンク所持上限") && e.centre()[1] >= 0.80);
    let receive_blocked_by_cap = has_receive_confirm
        && confirm_idx.is_some_and(|ci| items[ci].state == "dim")
        && has_bottom_cap_pill;
    let is_pitem =
        explicit_pitem || (!explicit_drink && all_cands.is_empty() && confirm_receive_primary);

    let mut selected_name: Option<String> =
        if !preview_cands.is_empty() && (!tile_cands.is_empty() || has_receive_confirm) {
            Some(preview_cands[0].name.clone())
        } else {
            None
        };
    if selected_name.is_none() && confirm_receive_enabled {
        selected_name = if is_pitem {
            extract_picker_selected_pitem_name(items, catalog)
        } else if let Some(first) = candidates.first() {
            Some(first.name.clone())
        } else {
            extract_picker_selected_title(items)
        };
    }

    let skip_el = find_picker_skip(items, &["破棄"]).map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let can_skip = skip_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state != "dim");
    let replace_slots = replace_els.len();

    DrinkOffers {
        candidates: if explicit_pitem { Vec::new() } else { candidates },
        skip_el,
        confirm_el,
        replace_els,
        slot_count,
        is_pitem,
        selected_name,
        is_overflow: false,
        overflow_rows: Vec::new(),
        remaining_select: None,
        receive_blocked_by_cap,
        can_skip,
        has_confirm,
        confirm_enabled,
        replace_slots,
    }
}

/// Shared structured parser for `upgrade_pick`, `delete_pick`, and `change_pick`.
pub fn parse_deck_picker(items: &[SceneItem], catalog: &ScreenCatalog, kind: &str) -> DeckPicker {
    let canonical_kind = match kind {
        "upgrade" | "upgrade_pick" => "upgrade_pick",
        "delete" | "delete_pick" => "delete_pick",
        "change" | "change_pick" => "change_pick",
        other => other,
    };
    let is_change = canonical_kind == "change_pick";
    let cp = parse_card_offers(items, catalog);
    let cancel_el = find_bottom_cancel(items).map(|i| UiTarget::from_item(i, &items[i]));
    let skip_el = cp.skip_el.clone().or_else(|| cancel_el.clone());
    let joined = all_clean_texts(items).join(" ");

    let mut trouble_candidates: Vec<String> = Vec::new();
    let mut selectable_candidates: Vec<OfferCandidate> = Vec::new();
    for c in &cp.candidates {
        let trouble = catalog.is_trouble_card(&c.name);
        if trouble && !trouble_candidates.contains(&c.name) {
            trouble_candidates.push(c.name.clone());
        }
        if is_change && (trouble || items[c.element_index].state == "dim") {
            continue;
        }
        selectable_candidates.push(c.clone());
    }

    let no_card_selected = joined.contains("スキルカードが選択されていません");
    let selected_name = if no_card_selected {
        None
    } else {
        cp.selected_name
    };
    let selected_base_name = selected_name
        .as_deref()
        .map(|s| base_card_name(s).to_string());
    let confirm_enabled = cp
        .confirm_el
        .as_ref()
        .is_some_and(|c| c.state != "dim")
        && !no_card_selected;
    let is_confirm_modal = match canonical_kind {
        "upgrade_pick" => joined.contains("スキルカードを強化しますか"),
        "delete_pick" => joined.contains("スキルカードを削除しますか"),
        "change_pick" => {
            joined.contains("スキルカードをチェンジしますか")
                || joined.contains("スキルカードチェンジ確認")
                || joined.contains("チェンジ確認")
        }
        _ => false,
    };

    DeckPicker {
        kind: canonical_kind.to_string(),
        candidates: cp.candidates,
        selectable_candidates,
        trouble_candidates,
        selected_name,
        selected_base_name,
        confirm_el: cp.confirm_el,
        confirm_enabled,
        can_skip: skip_el.is_some(),
        has_confirm: cp.has_confirm,
        skip_el,
        cancel_el,
        is_confirm_modal,
    }
}


/// Extract held P-drink names from bottom-bar `tile` elements (up to 3 slots).
///
/// Exact Rust port of `server/gk/agent/produce.py:extract_bottom_bar_drinks`.
pub fn extract_bottom_bar_drinks(items: &[SceneItem], catalog: &ScreenCatalog) -> Vec<String> {
    let mut found: Vec<(f64, String)> = Vec::new();
    for e in items {
        if e.kind != "tile" {
            continue;
        }
        if !e.tile_class.is_empty() && e.tile_class != "drink" {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.88 || cx > 0.42 {
            continue;
        }
        if let Some((matched, _)) = match_catalogue_name(&e.text, &catalog.drink_entries, 0.72) {
            found.push((cx, matched));
        }
    }
    found.sort_by(|a, b| a.0.total_cmp(&b.0));
    found
        .into_iter()
        .take(DEFAULT_MAX_DRINK_SLOTS)
        .map(|(_, name)| name)
        .collect()
}

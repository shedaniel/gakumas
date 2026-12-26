//! Consult / tokubetsu shop, event choice, and result screen parsers.

use std::collections::{BTreeMap, HashSet};

use crate::guard::SceneItem;
use gk_produce::master::ProduceMaster;
use gk_rules::{round2, round4};

use super::catalog::*;
use super::classify::{
    find_bottom_next_el, find_bottom_tap_el, find_tap_to_next_el, is_fast_forward_item,
    is_generated_memory_detail_view, is_produce_complete_view,
};
use super::helpers::*;
use super::offers::{find_bottom_cancel, is_sold_out_el, nearby_price, parse_deck_picker};
use super::types::*;
use super::week::parse_ppoints_from_elements;

pub(super) fn fallback_consult_item_price(
    kind: &str,
    name: &str,
    catalog: &ScreenCatalog,
    master: Option<&ProduceMaster>,
) -> Option<i32> {
    let m = master?;
    let rarity = if kind == "drink" {
        catalog.drink_rarity(name)
    } else {
        catalog.card_rarity(name)
    };
    let mut cost = m.consult_cost(kind, 0, Some(rarity));
    if cost.is_none() && rarity == "N" {
        cost = m.consult_cost(kind, 0, Some("R"));
    }
    cost
}

pub(super) const CUSTOM_OPTION_KEYWORDS: &[&str] = &[
    "パラメータ",
    "元気",
    "消費体力",
    "体力消費",
    "開始時手札",
    "好印象",
    "集中",
    "やる気",
    "好調",
    "絶好調",
    "全力値",
    "強気",
    "温存",
    "コスト値",
    "保留追加",
    "スキルカード使用数",
    "スキルカード強化追加",
    "レッスン中1回の制限",
    "制限削除",
    "持続効果",
    "効果追加",
    "効果変更",
    "条件変更",
    "成長追加",
    "成長変更",
    "上昇回数",
];

pub(super) fn is_tokubetsu_customize_confirm_text(joined: &str) -> bool {
    (joined.contains("カスタマイズ確認")
        || joined.contains("スキルカードカスタマイズ確認")
        || joined.contains("カスタマイズしますか"))
        && joined.contains("Pポイント")
}

pub(super) fn is_custom_option_label(ct: &str) -> bool {
    if ct.is_empty() || ct.chars().count() > 60 {
        return false;
    }
    if [
        "キャンセル",
        "戻る",
        "終了",
        "カスタマイズするスキルカード",
        "カスタマイズ確認",
        "詳細",
        "閉じる",
        "ガイド",
        "特別指導",
        "強化確認",
        "スキルカード強化",
        "スキルカード削除",
    ]
    .iter()
    .any(|&bad| ct.contains(bad))
    {
        return false;
    }
    CUSTOM_OPTION_KEYWORDS.iter().any(|&kw| ct.contains(kw))
}

pub(super) fn parse_p_prefixed_price(ct: &str) -> Option<i32> {
    for prefix in ["Pポイント", "Ppt", "P"] {
        if let Some(rest) = ct.strip_prefix(prefix) {
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            if (2..=4).contains(&digits.len()) && digits.len() == rest.chars().count() {
                return digits.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n));
            }
        }
    }
    None
}

pub(super) fn custom_option_price_in_text(raw: &str) -> Option<i32> {
    let ct = clean_text(raw);
    if let Some((v, _, _)) = find_price_p_re(&ct) {
        return Some(v);
    }
    if let Some(v) = parse_p_prefixed_price(&ct) {
        return Some(v);
    }
    let toks: Vec<&str> = raw.split_whitespace().collect();
    if let Some(last) = toks.last() {
        let lt = clean_text(last);
        if let Some(v) = parse_p_prefixed_price(&lt) {
            return Some(v);
        }
        if is_pure_int(&lt, 2, 3) {
            return lt.parse::<i32>().ok().filter(|&n| (10..=500).contains(&n));
        }
    }
    None
}

pub(super) fn nearby_custom_option_price(items: &[SceneItem], target_idx: usize) -> Option<i32> {
    if let Some(v) = custom_option_price_in_text(&items[target_idx].text) {
        return Some(v);
    }
    let [tx, ty] = items[target_idx].centre();
    let mut best: Option<(u8, f64, i32)> = None;
    for (j, other) in items.iter().enumerate() {
        if j == target_idx {
            continue;
        }
        let [ox, oy] = other.centre();
        let dy = (oy - ty).abs();
        if dy > 0.045 || oy >= 0.82 || (ox - tx).abs() > 0.75 {
            continue;
        }
        let oct = clean_text(&other.text);
        if let Some((v, _, _)) = find_price_p_re(&oct) {
            let key = (0, dy);
            if best.is_none_or(|b| key < (b.0, b.1)) {
                best = Some((0, dy, v));
            }
        } else if let Some(v) = parse_p_prefixed_price(&oct) {
            let key = (0, dy);
            if best.is_none_or(|b| key < (b.0, b.1)) {
                best = Some((0, dy, v));
            }
        } else if ox >= tx && is_pure_int(&oct, 2, 3) {
            if let Ok(v) = oct.parse::<i32>() {
                if (10..=500).contains(&v) {
                    let key = (1, dy);
                    if best.is_none_or(|b| key < (b.0, b.1)) {
                        best = Some((1, dy, v));
                    }
                }
            }
        }
    }
    best.map(|(_, _, v)| v)
}

pub(super) fn find_custom_picker_cancel_idx(items: &[SceneItem]) -> Option<usize> {
    if let Some(idx) = find_bottom_cancel(items) {
        return Some(idx);
    }
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") || e.centre()[1] < 0.72 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.contains("終了確認") || ct.chars().count() > 10 {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['×', '✕', 'X', 'x', '←', 'メ', '・', ' '][..])
            .trim();
        if matches!(stripped, "キャンセル" | "戻る") || ct.ends_with("キャンセル") {
            return Some(i);
        }
    }
    None
}

pub(super) fn find_custom_picker_confirm_idx(items: &[SceneItem]) -> Option<usize> {
    let bottom: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.centre()[1] >= 0.78
                && !ct.contains("キャンセル")
                && !ct.contains("戻る")
                && !ct.contains("終了")
                && !ct.contains("確認")
                && !ct.contains("ガイド")
        })
        .map(|(i, _)| i)
        .collect();
    const WORDS: &[&str] = &["カスタマイズする", "カスタマイズ", "決定する", "決定"];
    for &w in WORDS {
        let cw = clean_text(w);
        for &bi in &bottom {
            let stripped = clean_text(&items[bi].text)
                .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
                .trim()
                .to_string();
            if stripped == cw {
                return Some(bi);
            }
        }
    }
    for &w in WORDS {
        let cw = clean_text(w);
        for &bi in &bottom {
            let ct = clean_text(&items[bi].text);
            if items[bi].centre()[0] >= 0.40 && ct.chars().count() <= 12 && ct.contains(&cw) {
                return Some(bi);
            }
        }
    }
    None
}

pub(super) fn extract_custom_options(items: &[SceneItem], p_points: Option<i32>) -> Vec<CustomOptionRow> {
    let mut rows: Vec<(u8, CustomOptionRow)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.28 || cy > 0.82 || (cy < 0.12 && cx < 0.45) {
            continue;
        }
        let b = e.box_or_default();
        let mut label_text = e.text.trim().to_string();
        let mut ct = clean_text(&label_text);
        if e.kind == "button" && !is_custom_option_label(&ct) && b[2] >= 0.35 {
            let bx1 = b[0] as f64 - 0.02;
            let bx2 = (b[0] + b[2]) as f64 + 0.02;
            let by1 = b[1] as f64 - 0.015;
            let by2 = (b[1] + b[3]) as f64 + 0.015;
            for other in items {
                if other.kind != "text" {
                    continue;
                }
                let [ox, oy] = other.centre();
                if (bx1..=bx2).contains(&ox) && (by1..=by2).contains(&oy) {
                    let oct = clean_text(&other.text);
                    if is_custom_option_label(&oct) {
                        label_text = other.text.trim().to_string();
                        ct = oct;
                        break;
                    }
                }
            }
        }
        if !is_custom_option_label(&ct) {
            continue;
        }
        let cost = nearby_custom_option_price(items, i);
        if e.kind == "text" && (cy < 0.32 || cost.is_none()) {
            continue;
        }
        let mut has_maxed_marker = false;
        for (j, other) in items.iter().enumerate() {
            let [ox, oy] = other.centre();
            if (oy - cy).abs() > 0.045 || ox < 0.04 || ox > 0.96 {
                continue;
            }
            let oct = clean_text(&other.text).to_uppercase();
            if ["カスタマイズ済", "取得済", "MAX", "上限", "選択不可", "購入済", "SOLD"]
                .iter()
                .any(|&m| oct.contains(m))
            {
                has_maxed_marker = true;
                break;
            }
            if j != i && e.kind == "text" && other.kind == "button" && other.state == "dim" {
                has_maxed_marker = true;
                break;
            }
        }
        let unaffordable = p_points.is_some_and(|p| cost.is_some_and(|c| c > p));
        let dimmed = e.state == "dim" || has_maxed_marker || unaffordable;
        let selected = e.state == "primary";
        let kind_rank = if e.kind == "button" { 0 } else { 1 };
        rows.push((
            kind_rank,
            CustomOptionRow {
                text: label_text,
                cost,
                dimmed,
                selected,
                box_xywh: b,
                point: [round4(cx), round4(cy)],
                element_index: i,
                state: e.state.clone(),
            },
        ));
    }
    rows.sort_by(|a, b| {
        round2(a.1.point[1])
            .total_cmp(&round2(b.1.point[1]))
            .then_with(|| a.0.cmp(&b.0))
            .then_with(|| a.1.point[0].total_cmp(&b.1.point[0]))
    });
    let mut dedup: Vec<CustomOptionRow> = Vec::new();
    for (_, row) in rows {
        if let Some(prev) = dedup
            .iter_mut()
            .find(|p| (p.point[1] - row.point[1]).abs() < 0.04)
        {
            if prev.cost.is_none() && row.cost.is_some() {
                prev.cost = row.cost;
            }
            if row.dimmed {
                prev.dimmed = true;
            }
            if row.selected {
                prev.selected = true;
            }
            continue;
        }
        dedup.push(row);
    }
    dedup
}

pub(super) fn is_full_hp_recovery_confirm_modal(items: &[SceneItem], joined: &str) -> bool {
    let has_confirm_header = items.iter().any(|e| {
        matches!(e.kind.as_str(), "button" | "text" | "dialog") && clean_text(&e.text) == "確認"
    });
    let has_full_hp_copy = (joined.contains("体力が最大")
        || joined.contains("最大なので")
        || joined.contains("最大のため"))
        && joined.contains("回復効果は発動しません")
        && joined.contains("次に進みますか");
    let has_cancel_left = items.iter().any(|e| {
        e.kind == "button"
            && e.state != "dim"
            && e.centre()[0] < 0.50
            && e.centre()[1] >= 0.75
            && clean_text(&e.text).contains("キャンセル")
    });
    let has_select_right = items.iter().any(|e| {
        e.kind == "button"
            && e.state != "dim"
            && e.centre()[0] >= 0.50
            && e.centre()[1] >= 0.75
            && clean_text(&e.text) == "選択する"
    });
    let has_disqualifier = FULL_HP_RECOVERY_MODAL_DISQUALIFIERS
        .iter()
        .any(|&bad| joined.contains(bad));
    has_confirm_header
        && has_full_hp_copy
        && has_cancel_left
        && has_select_right
        && !has_disqualifier
}

pub(super) fn detect_custom_picker(items: &[SceneItem], joined: &str, p_points: Option<i32>) -> bool {
    if joined.contains("カスタマイズするスキルカード")
        || is_tokubetsu_customize_confirm_text(joined)
        || CONSULT_EXIT_CONFIRM_MARKERS
            .iter()
            .any(|&w| joined.contains(w))
    {
        return false;
    }
    let has_cancel = find_custom_picker_cancel_idx(items).is_some();
    if !has_cancel {
        return false;
    }
    let has_confirm = find_custom_picker_confirm_idx(items).is_some();
    let options = extract_custom_options(items, p_points);
    !options.is_empty()
        || (has_confirm && (joined.contains("特別指導") || joined.contains("カスタマイズ")))
}

pub(super) fn find_modal_confirm_idx(
    items: &[SceneItem],
    words: &[&str],
    min_y: f64,
) -> Option<usize> {
    let mut bottom: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.centre()[1] >= min_y
                && e.state != "dim"
                && !ct.contains("確認")
                && !ct.contains("キャンセル")
                && !ct.contains("いいえ")
        })
        .map(|(i, _)| i)
        .collect();
    if bottom.is_empty() {
        bottom = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                let ct = clean_text(&e.text);
                e.kind == "button"
                    && e.state != "dim"
                    && !ct.contains("確認")
                    && !ct.contains("キャンセル")
                    && !ct.contains("いいえ")
                    && !ct.contains("特別指導")
            })
            .map(|(i, _)| i)
            .collect();
    }
    for &w in words {
        let cw = clean_text(w);
        for &bi in &bottom {
            if clean_text(&items[bi].text) == cw {
                return Some(bi);
            }
        }
    }
    for &w in words {
        let cw = clean_text(w);
        for &bi in &bottom {
            if clean_text(&items[bi].text).contains(&cw) {
                return Some(bi);
            }
        }
    }
    bottom
        .iter()
        .copied()
        .find(|&bi| items[bi].state == "primary")
}

pub(super) fn find_tokubetsu_hub_customize_idx(items: &[SceneItem]) -> Option<usize> {
    let mut candidates: Vec<(u8, u8, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if !BUTTON_TEXT_KINDS.contains(&e.kind.as_str()) {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.12 && cx < 0.45 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty()
            || ct.contains("カスタマイズするスキルカード")
            || ct.contains("確認")
            || ct.contains("済")
        {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
            .trim();
        let exact_rank = match stripped {
            "スキルカードをカスタマイズ" | "カスタマイズする" | "カスタマイズ" => Some(0u8),
            _ if cy >= 0.55 && ct.chars().count() <= 14 && ct.contains("カスタマイズ") => {
                Some(1u8)
            }
            _ => None,
        };
        if let Some(rank) = exact_rank {
            let kind_rank = if e.kind == "button" { 0 } else { 1 };
            candidates.push((kind_rank, rank, i));
        }
    }
    candidates.sort_by_key(|t| (t.0, t.1));
    candidates.first().map(|t| t.2)
}

pub(super) fn find_tokubetsu_hub_upgrade_idx(items: &[SceneItem]) -> Option<usize> {
    let mut candidates: Vec<(u8, u8, usize)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if e.kind != "button" || e.state == "dim" || is_sold_out_el(items, i) {
            continue;
        }
        let [cx, cy] = e.centre();
        if cy < 0.12 && cx < 0.45 {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty()
            || ct.contains("確認")
            || ct.contains("できません")
            || ct.contains("追加")
            || ct.contains("カスタマイズ")
            || ct.contains("終了")
        {
            continue;
        }
        let stripped = ct
            .trim_start_matches(&['→', '⇒', '▶', '・', ' '][..])
            .trim();
        let exact_rank = match stripped {
            "スキルカードを強化" | "スキルカード強化" | "強化する" | "強化" => Some(0u8),
            _ if cy >= 0.55 && ct.chars().count() <= 12 && ct.contains("強化") => Some(1u8),
            _ => None,
        };
        if let Some(rank) = exact_rank {
            let kind_rank = if e.kind == "button" { 0 } else { 1 };
            candidates.push((kind_rank, rank, i));
        }
    }
    candidates.sort_by_key(|t| (t.0, t.1));
    candidates.first().map(|t| t.2)
}

pub(super) fn extract_top_preview_card_name(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    max_y: f64,
) -> Option<String> {
    let mut order: Vec<usize> = (0..items.len()).collect();
    order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        (items[a].kind != "text")
            .cmp(&(items[b].kind != "text"))
            .then_with(|| round2(ay).total_cmp(&round2(by)))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    for idx in order {
        let e = &items[idx];
        let [cx, cy] = e.centre();
        if cy >= max_y || e.kind == "dialog" {
            continue;
        }
        if cy < 0.12 && cx < 0.45 && e.kind == "button" {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.contains("カスタマイズするスキルカード") || ct.contains("特別指導") {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::TopPreview);
        if let Some((c_match, _)) = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        ) {
            return Some(c_match);
        }
    }
    None
}

/// Parse the in-produce 相談 / 特別指導 shop screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_consult_screen`.
pub fn parse_consult_shop(
    items: &[SceneItem],
    catalog: &ScreenCatalog,
    master: Option<&ProduceMaster>,
    upgrade_count: i32,
    delete_count: i32,
) -> ConsultShop {
    let joined = all_clean_texts(items).join(" ");
    let p_points = parse_ppoints_from_elements(items);
    let is_exit_confirm = CONSULT_EXIT_CONFIRM_MARKERS
        .iter()
        .any(|&w| joined.contains(w));
    let is_exchange_confirm = joined.contains("交換確認") && joined.contains("Pポイント");
    let is_customize_confirm = is_tokubetsu_customize_confirm_text(&joined);

    if is_exit_confirm {
        let mut bottom: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                let ct = clean_text(&e.text);
                e.kind == "button"
                    && e.centre()[1] >= 0.82
                    && e.centre()[0] >= 0.45
                    && e.state != "dim"
                    && !ct.contains("終了確認")
                    && !ct.contains("キャンセル")
                    && !ct.contains("いいえ")
            })
            .map(|(i, _)| i)
            .collect();
        bottom.sort_by(|&a, &b| {
            (items[a].state != "primary")
                .cmp(&(items[b].state != "primary"))
                .then_with(|| items[b].centre()[0].total_cmp(&items[a].centre()[0]))
        });
        let mut confirm_idx: Option<usize> = None;
        'exit_loop: for &w in &["終了する", "決定", "決定する", "はい", "終了"] {
            let cw = clean_text(w);
            for &bi in &bottom {
                if clean_text(&items[bi].text) == cw {
                    confirm_idx = Some(bi);
                    break 'exit_loop;
                }
            }
        }
        if confirm_idx.is_none() {
            confirm_idx = bottom
                .iter()
                .copied()
                .find(|&bi| items[bi].state == "primary");
        }
        let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            confirm_el,
            is_exit_confirm: true,
            is_tokubetsu_shido: joined.contains("特別指導"),
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if is_customize_confirm {
        let confirm_el = find_modal_confirm_idx(
            items,
            &["カスタマイズする", "カスタマイズ", "決定", "決定する", "はい"],
            0.78,
        )
        .map(|i| UiTarget::from_item(i, &items[i]));
        let cancel_el = find_custom_picker_cancel_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        let selected_name = extract_top_preview_card_name(items, catalog, 0.40);
        return ConsultShop {
            p_points,
            cancel_el,
            confirm_el,
            selected_name,
            is_customize_confirm: true,
            is_tokubetsu_shido: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if is_exchange_confirm {
        let confirm_el = find_modal_confirm_idx(
            items,
            &["交換", "交換する", "購入", "決定", "はい"],
            0.78,
        )
        .map(|i| UiTarget::from_item(i, &items[i]));
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            confirm_el,
            is_exchange_confirm: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if detect_custom_picker(items, &joined, p_points) {
        let custom_options = extract_custom_options(items, p_points);
        let cancel_el =
            find_custom_picker_cancel_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let confirm_el =
            find_custom_picker_confirm_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let selected_name = extract_top_preview_card_name(items, catalog, 0.40);
        let has_confirm = confirm_el.is_some();
        let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");
        return ConsultShop {
            p_points,
            custom_options,
            cancel_el,
            confirm_el,
            selected_name,
            is_tokubetsu_shido: true,
            is_custom_picker: true,
            has_confirm,
            confirm_enabled,
            ..ConsultShop::default()
        };
    }

    if joined.contains("カスタマイズするスキルカード")
        || (joined.contains("特別指導")
            && (joined.contains("カスタマイズ") || joined.contains("終了")))
    {
        let dp = parse_deck_picker(items, catalog, "upgrade_pick");
        let cards: Vec<OfferCandidate> = dp
            .candidates
            .into_iter()
            .filter(|c| items[c.element_index].centre()[1] >= 0.30 || items[c.element_index].kind == "tile")
            .collect();
        let no_card_selected = joined.contains("スキルカードが選択されていません")
            || joined.contains("カスタマイズするスキルカードを");
        let selected_name = if no_card_selected {
            None
        } else {
            dp.selected_name
                .or_else(|| extract_top_preview_card_name(items, catalog, 0.30))
        };
        let customize_el =
            find_tokubetsu_hub_customize_idx(items).map(|i| UiTarget::from_item(i, &items[i]));
        let upgrade_idx = find_tokubetsu_hub_upgrade_idx(items);
        let mut up_price = upgrade_idx.and_then(|i| nearby_price(items, i));
        if upgrade_idx.is_some() && up_price.is_none() {
            up_price = master.and_then(|m| m.consult_cost("upgrade", upgrade_count, None));
        }
        let upgrade_el = upgrade_idx.map(|i| UiTarget::from_item(i, &items[i]));
        let exit_el = find_consult_exit(items, &["終了", "戻る"]);
        let can_customize = customize_el.is_some();
        let can_upgrade = upgrade_el.is_some();
        let can_exit = exit_el.is_some();
        return ConsultShop {
            p_points,
            cards,
            upgrade_el,
            customize_el,
            exit_el,
            upgrade_cost: up_price,
            selected_name,
            is_tokubetsu_shido: true,
            can_upgrade,
            can_customize,
            can_exit,
            ..ConsultShop::default()
        };
    }

    let mut upgrade_idx = find_exact_or_contains(items, &["スキルカード強化"], BUTTON_TEXT_KINDS);
    if upgrade_idx.is_none() {
        upgrade_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "button"
                && (0.65..=0.82).contains(&e.centre()[1])
                && ct.contains("強化")
                && !ct.contains("削除")
            {
                Some(i)
            } else {
                None
            }
        });
    }
    if upgrade_idx.is_some_and(|i| is_sold_out_el(items, i)) {
        upgrade_idx = None;
    }

    let mut delete_idx = find_exact_or_contains(items, &["スキルカード削除"], BUTTON_TEXT_KINDS);
    if delete_idx.is_none() {
        delete_idx = items.iter().enumerate().find_map(|(i, e)| {
            let ct = clean_text(&e.text);
            if e.kind == "button"
                && (0.65..=0.82).contains(&e.centre()[1])
                && ct.contains("削除")
                && !ct.contains("強化")
            {
                Some(i)
            } else {
                None
            }
        });
    }
    if delete_idx.is_some_and(|i| is_sold_out_el(items, i)) {
        delete_idx = None;
    }

    let exchange_idx = find_exact_or_contains(
        items,
        &["スキルカード交換", "スキルカードチェンジ"],
        BUTTON_TEXT_KINDS,
    );
    let exit_idx = find_consult_exit_idx(items, &["相談を終了", "相談終了", "終了", "戻る"]);
    let confirm_idx = find_exact_or_contains(
        items,
        &["交換する", "購入する", "購入", "決定する", "決定", "はい"],
        BUTTON_ONLY_KINDS,
    );

    // Top preview box (y < 0.27).
    let mut preview_order: Vec<usize> = (0..items.len()).collect();
    preview_order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        (items[a].kind != "text")
            .cmp(&(items[b].kind != "text"))
            .then_with(|| round2(ay).total_cmp(&round2(by)))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    let mut selected_name: Option<String> = None;
    for idx in preview_order {
        let e = &items[idx];
        if e.centre()[1] >= 0.27 || e.kind == "dialog" {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::TopPreview);
        let c_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        );
        let d_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.drink_entries,
            &catalog.drink_descs,
            0.68,
        );
        let c_score = c_hit.as_ref().map_or(0.0, |(_, s)| *s);
        if let Some((d_match, d_score)) = d_hit {
            if d_score >= c_score {
                selected_name = Some(d_match);
                break;
            }
        }
        if let Some((c_match, _)) = c_hit {
            selected_name = Some(c_match);
            break;
        }
    }

    // Shop grid items (y >= 0.27).
    let mut grid_order: Vec<usize> = (0..items.len()).collect();
    grid_order.sort_by(|&a, &b| {
        let [ax, ay] = items[a].centre();
        let [bx, by] = items[b].centre();
        round2(ay)
            .total_cmp(&round2(by))
            .then_with(|| round2(ax).total_cmp(&round2(bx)))
    });
    let mut cards: Vec<OfferCandidate> = Vec::new();
    let mut drinks: Vec<OfferCandidate> = Vec::new();
    let mut seen_spots: Vec<[f64; 2]> = Vec::new();
    for idx in grid_order {
        let e = &items[idx];
        if e.kind == "dialog" || e.centre()[1] < 0.27 {
            continue;
        }
        if is_sold_out_el(items, idx) {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::OfferBox);
        let c_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.card_entries,
            &catalog.card_descs,
            0.68,
        );
        let d_hit = match_catalogue_with_desc(
            &e.text,
            desc.as_deref(),
            &catalog.drink_entries,
            &catalog.drink_descs,
            0.68,
        );
        if c_hit.is_none() && d_hit.is_none() {
            continue;
        }
        let pt = e.centre();
        if seen_spots
            .iter()
            .any(|s| (pt[0] - s[0]).abs() < 0.05 && (pt[1] - s[1]).abs() < 0.05)
        {
            continue;
        }
        seen_spots.push(pt);
        let price = nearby_price(items, idx);
        let c_score = c_hit.as_ref().map_or(0.0, |(_, s)| *s);
        if let Some((d_match, d_score)) = d_hit {
            if d_score >= c_score {
                let eff_price = price.or_else(|| {
                    fallback_consult_item_price("drink", &d_match, catalog, master)
                });
                drinks.push(OfferCandidate {
                    name: d_match,
                    raw_text: e.text.trim().to_string(),
                    match_score: d_score,
                    box_xywh: e.box_or_default(),
                    point: [round4(pt[0]), round4(pt[1])],
                    element_index: idx,
                    price: eff_price,
                    kind: "drink".to_string(),
                });
                continue;
            }
        }
        if let Some((c_match, c_score)) = c_hit {
            let eff_price =
                price.or_else(|| fallback_consult_item_price("card", &c_match, catalog, master));
            cards.push(OfferCandidate {
                name: c_match,
                raw_text: e.text.trim().to_string(),
                match_score: c_score,
                box_xywh: e.box_or_default(),
                point: [round4(pt[0]), round4(pt[1])],
                element_index: idx,
                price: eff_price,
                kind: "card".to_string(),
            });
        }
    }

    let mut up_price = upgrade_idx.and_then(|i| nearby_price(items, i));
    if upgrade_idx.is_some() && up_price.is_none() {
        up_price = master.and_then(|m| m.consult_cost("upgrade", upgrade_count, None));
    }
    let mut del_price = delete_idx.and_then(|i| nearby_price(items, i));
    if delete_idx.is_some() && del_price.is_none() {
        del_price = master.and_then(|m| m.consult_cost("delete", delete_count, None));
    }

    let upgrade_el = upgrade_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let delete_el = delete_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let exchange_el = exchange_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let exit_el = exit_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let confirm_el = confirm_idx.map(|i| UiTarget::from_item(i, &items[i]));

    let can_upgrade = upgrade_el.is_some();
    let can_delete = delete_el.is_some();
    let can_exchange = exchange_el.is_some();
    let can_exit = exit_el.is_some();
    let has_confirm = confirm_el.is_some();
    let confirm_enabled = confirm_el.as_ref().is_some_and(|c| c.state == "primary");

    ConsultShop {
        p_points,
        cards,
        drinks,
        custom_options: Vec::new(),
        upgrade_el,
        delete_el,
        exchange_el,
        customize_el: None,
        exit_el,
        cancel_el: None,
        confirm_el,
        upgrade_cost: up_price,
        delete_cost: del_price,
        selected_name,
        is_exchange_confirm: false,
        is_customize_confirm: false,
        is_exit_confirm: false,
        is_tokubetsu_shido: false,
        is_custom_picker: false,
        can_upgrade,
        can_delete,
        can_exchange,
        can_customize: false,
        can_exit,
        has_confirm,
        confirm_enabled,
    }
}

pub(super) const EVENT_CONTROL_WORDS: &[&str] = &[
    "スキップ",
    "SKIP",
    "早送り",
    "オート",
    "AUTO",
    "ログ",
    "メニュー",
    "非表示",
    "次へ",
    "OK",
    "閉じる",
];

pub(super) const CHOICE_EFFECT_KEYWORDS: &[&str] = &[
    "体力",
    "回復",
    "上昇",
    "獲得",
    "Pドリンク",
    "スキルカード",
    "Pポイント",
    "チェンジ",
];

pub(super) fn is_japanese_char(c: char) -> bool {
    matches!(c, '\u{3040}'..='\u{30FF}' | '\u{4E00}'..='\u{9FFF}')
}

pub(super) fn assemble_loose_event_tooltip(
    items: &[SceneItem],
    choice_indices: &[usize],
    control_indices: &HashSet<usize>,
) -> Option<String> {
    let min_choice_top = choice_indices
        .iter()
        .map(|&ci| items[ci].box_or_default()[1] as f64)
        .fold(f64::INFINITY, f64::min);
    if !min_choice_top.is_finite() {
        return None;
    }
    let mut top_bound = 0.32_f64;
    for e in items {
        if e.kind != "text" {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.24..=0.33).contains(&cy) {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.starts_with('/') || ct == "13000" || ct.ends_with("3000") {
            let b = e.box_or_default();
            top_bound = top_bound.max((b[1] as f64) + (b[3] as f64) + 0.005);
        }
    }

    let mut collected: Vec<usize> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if control_indices.contains(&i) || e.kind != "text" {
            continue;
        }
        let ct = clean_text(&e.text);
        let char_count = ct.chars().count();
        let is_single_jp = char_count == 1 && ct.chars().next().is_some_and(is_japanese_char);
        if ct.is_empty()
            || EVENT_CONTROL_WORDS.contains(&ct.as_str())
            || (char_count <= 1 && !is_single_jp)
            || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
            || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
            || is_pure_int(&ct, 1, 4)
            || ct.starts_with('/')
            || MEMORY_ABILITY_ROW_MARKERS
                .iter()
                .any(|&m| ct.contains(&clean_text(m)))
        {
            continue;
        }
        let cy = e.centre()[1];
        if cy < top_bound || cy > min_choice_top - 0.015 {
            continue;
        }
        let b = e.box_or_default();
        if (b[0] as f64) >= 0.48
            && (b[2] as f64) <= 0.48
            && (b[3] as f64) <= 0.055
            && (cy - min_choice_top).abs() < 0.04
        {
            continue;
        }
        collected.push(i);
    }
    if collected.is_empty() {
        return None;
    }

    collected.sort_by(|&a, &b| {
        items[a]
            .centre()[1]
            .total_cmp(&items[b].centre()[1])
            .then_with(|| items[a].box_or_default()[0].total_cmp(&items[b].box_or_default()[0]))
    });

    let mut rows: Vec<(f64, f64, Vec<usize>)> = Vec::new();
    for idx in collected {
        let cy = items[idx].centre()[1];
        let h = items[idx].box_or_default()[3] as f64;
        if let Some((row_cy, row_h, group)) = rows.last_mut() {
            if (cy - *row_cy).abs() <= 0.6 * h.max(*row_h).max(1e-6) {
                let n = group.len() as f64;
                *row_cy = (*row_cy * n + cy) / (n + 1.0);
                *row_h = row_h.max(h);
                group.push(idx);
                continue;
            }
        }
        rows.push((cy, h, vec![idx]));
    }

    let mut line_texts: Vec<String> = Vec::new();
    let mut prev_row_bottom: Option<f64> = None;
    for (_, _, mut group) in rows {
        group.sort_by(|&a, &b| {
            items[a].box_or_default()[0].total_cmp(&items[b].box_or_default()[0])
        });
        if (items[group[0]].box_or_default()[0] as f64) >= 0.48 {
            continue;
        }
        let row_top = group
            .iter()
            .map(|&idx| items[idx].box_or_default()[1] as f64)
            .fold(f64::INFINITY, f64::min);
        let row_bottom = group
            .iter()
            .map(|&idx| {
                let b = items[idx].box_or_default();
                (b[1] as f64) + (b[3] as f64)
            })
            .fold(f64::NEG_INFINITY, f64::max);
        let row_chars: usize = group
            .iter()
            .map(|&idx| clean_text(&items[idx].text).chars().count())
            .sum();
        if row_chars <= 1 {
            // Only keep a single-character wrapped line (e.g. trailing `ジ` in
            // `...にチェン` + `ジ`) when it directly continues a preceding line.
            if prev_row_bottom.is_none_or(|pb| row_top - pb > 0.06) {
                continue;
            }
        }
        prev_row_bottom = Some(row_bottom);
        for idx in group {
            let t = items[idx].text.trim();
            if !t.is_empty() {
                line_texts.push(t.to_string());
            }
        }
    }
    let joined = line_texts.join(" ");
    if joined.is_empty() {
        return None;
    }
    let norm = clean_text(&joined);
    if EVENT_TOOLTIP_MARKERS.iter().any(|&m| norm.contains(m))
        || CHOICE_EFFECT_KEYWORDS.iter().any(|&k| norm.contains(k))
    {
        Some(joined)
    } else {
        None
    }
}

/// Parse produce dialogue / event options, two-tap preview state, and skip controls.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_event_screen`.
pub fn parse_event_choices(items: &[SceneItem]) -> EventChoices {
    let skip_idx = find_any(items, &["スキップ", "SKIP"], BUTTON_TEXT_ICON_KINDS);
    let fast_idx = items.iter().position(is_fast_forward_item);
    let advance_idx = find_any(items, &["次へ", "OK", "閉じる"], BUTTON_ONLY_KINDS);

    let mut control_indices: HashSet<usize> = HashSet::new();
    for idx in [skip_idx, fast_idx, advance_idx].into_iter().flatten() {
        control_indices.insert(idx);
    }

    let arrow_ys: Vec<f64> = items
        .iter()
        .filter(|e| {
            matches!(clean_text(&e.text).as_str(), ">>" | ">" | "»" | "》")
                && (0.46..=0.78).contains(&e.centre()[1])
        })
        .map(|e| e.centre()[1])
        .collect();

    let centered_reveal_tile: Option<([f64; 4], String)> = items.iter().find_map(|e| {
        let [cx, cy] = e.centre();
        (e.kind == "tile"
            && e.tile_class != "drink"
            && (0.25..=0.75).contains(&cx)
            && (0.32..=0.66).contains(&cy))
        .then(|| {
            (
                e.box_or_default().map(f64::from),
                base_card_name(&clean_text(&e.text)).to_string(),
            )
        })
    });

    let mut raw_choices: Vec<usize> = Vec::new();
    let mut tooltip_indices: Vec<usize> = Vec::new();
    let mut right_badge_indices: Vec<usize> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if control_indices.contains(&i) || e.kind != "button" {
            continue;
        }
        let ct = clean_text(&e.text);
        if ct.is_empty() || EVENT_CONTROL_WORDS.contains(&ct.as_str()) {
            continue;
        }
        if ct.chars().count() <= 1
            || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
            || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
            || is_pure_int(&ct, 1, 4)
            || MEMORY_ABILITY_ROW_MARKERS
                .iter()
                .any(|&m| ct.contains(&clean_text(m)))
        {
            continue;
        }
        let cy = e.centre()[1];
        if let Some((tile_box, ref tile_base)) = centered_reveal_tile {
            if (0.56..=0.78).contains(&cy) {
                let stripped = strip_trailing_badge_suffix(
                    ct.trim_matches(is_pitem_title_trim_char).trim(),
                )
                .trim();
                let is_non_primary_reveal = e.state != "primary"
                    && (matches!(ct.as_str(), "レッスン中1回" | "重複不可" | "消去")
                        || match_trouble_card_name(stripped).is_some());
                let matches_tile_card = !tile_base.is_empty() && base_card_name(stripped) == tile_base;
                let matches_reveal_title_text = items.iter().any(|t| {
                    t.kind == "text"
                        && clean_text(&t.text) == ct
                        && t.centre()[1] >= tile_box[1] + tile_box[3] * 0.5
                        && t.centre()[1] < cy
                });
                if is_non_primary_reveal || matches_tile_card || matches_reveal_title_text {
                    continue;
                }
            }
        }
        let b = e.box_or_default();
        if e.state != "primary"
            && (0.44..=0.78).contains(&cy)
            && (b[0] as f64) >= 0.48
            && (b[2] as f64) <= 0.48
            && (b[3] as f64) <= 0.055
        {
            right_badge_indices.push(i);
            continue;
        }
        if EVENT_TOOLTIP_MARKERS.iter().any(|&m| ct.contains(m)) {
            if (0.35..=0.78).contains(&cy) {
                tooltip_indices.push(i);
            }
            continue;
        }
        if (0.46..=0.78).contains(&cy) {
            raw_choices.push(i);
        }
    }

    let has_left_aligned_pill = raw_choices
        .iter()
        .any(|&i| (items[i].box_or_default()[0] as f64) < 0.18);

    let mut choice_indices: Vec<usize> = Vec::new();
    for &i in &raw_choices {
        let e = &items[i];
        let b = e.box_or_default();
        if has_left_aligned_pill && (b[0] as f64) >= 0.25 {
            tooltip_indices.push(i);
            continue;
        }
        let ct = clean_text(&e.text);
        let cy = e.centre()[1];
        let has_arrow = arrow_ys.iter().any(|&ay| (ay - cy).abs() < 0.04);
        let is_speaker_zone = (0.68..=0.78).contains(&cy)
            && (b[0] as f64) < 0.25
            && ((b[2] as f64) < 0.55 || (e.state == "dim" && (b[3] as f64) <= 0.045))
            && !has_arrow
            && !matches_event_delta_re(&ct)
            && !CHOICE_EFFECT_KEYWORDS.iter().any(|&k| ct.contains(k));
        if is_speaker_zone {
            let has_dialogue_below = items.iter().enumerate().any(|(j, t)| {
                j != i
                    && t.kind == "text"
                    && {
                        let tcy = t.centre()[1];
                        tcy >= cy + 0.01 && tcy <= 0.90
                    }
                    && clean_text(&t.text).chars().count() >= 2
            });
            if has_dialogue_below || (raw_choices.len() == 1 && ct.chars().count() <= 10) {
                continue;
            }
        }
        choice_indices.push(i);
    }

    // Recover unaffordable/dimmed choice pills emitted as `kind == "text"` (e.g. `-80 P`
    // `おでかけ` or stamina-cost `授業` choices when greyed out) so scheduled 3-choice
    // activity menus keep a stable 3-row layout with `state = "dim"` on disabled rows.
    let mut recovered_dim_indices: HashSet<usize> = HashSet::new();
    if fast_idx.is_some() && !choice_indices.is_empty() && choice_indices.len() < 3 {
        let anchor_cys: Vec<f64> = choice_indices
            .iter()
            .filter_map(|&ci| {
                let b = items[ci].box_or_default();
                ((b[0] as f64) < 0.18 && (b[2] as f64) >= 0.50).then(|| items[ci].centre()[1])
            })
            .collect();
        if !anchor_cys.is_empty() {
            let is_scheduled_activity_event = items.iter().any(|e| {
                e.centre()[1] < 0.16
                    && matches!(clean_text(&e.text).as_str(), "授業" | "おでかけ" | "お出かけ")
            });
            let mut dim_candidates: Vec<(f64, usize)> = Vec::new();
            for (i, e) in items.iter().enumerate() {
                if control_indices.contains(&i) || e.kind != "text" {
                    continue;
                }
                let ct = clean_text(&e.text);
                if ct.is_empty()
                    || ct.chars().count() < 2
                    || EVENT_CONTROL_WORDS.contains(&ct.as_str())
                    || RANK_TOKEN_EXACT.contains(&ct.to_uppercase().as_str())
                    || matches!(ct.as_str(), ">>" | ">" | "»" | "》")
                    || is_pure_int(&ct, 1, 4)
                    || ct.starts_with('/')
                    || MEMORY_ABILITY_ROW_MARKERS
                        .iter()
                        .any(|&m| ct.contains(&clean_text(m)))
                    || EVENT_TOOLTIP_MARKERS.iter().any(|&m| ct.contains(m))
                    || CHOICE_EFFECT_KEYWORDS.iter().any(|&k| ct.contains(k))
                    || matches_event_delta_re(&ct)
                {
                    continue;
                }
                let b = e.box_or_default();
                let bx = b[0] as f64;
                let by = b[1] as f64;
                let bw = b[2] as f64;
                let bh = b[3] as f64;
                let cy = e.centre()[1];
                if !(0.06..=0.22).contains(&bx)
                    || !(0.08..=0.85).contains(&bw)
                    || !(0.015..=0.055).contains(&bh)
                    || !(0.50..=0.735).contains(&cy)
                {
                    continue;
                }
                if choice_indices
                    .iter()
                    .any(|&ci| (cy - items[ci].centre()[1]).abs() < 0.055)
                {
                    continue;
                }
                let pitch_aligned = anchor_cys.iter().any(|&acy| {
                    let dy = (cy - acy).abs();
                    (0.060..=0.100).contains(&dy) || (0.140..=0.180).contains(&dy)
                });
                if !pitch_aligned {
                    continue;
                }
                let has_row_cost_badge = items.iter().any(|badge| {
                    let bb = badge.box_or_default();
                    let [bcx, bcy] = badge.centre();
                    if bcx < 0.68 {
                        return false;
                    }
                    let bct = clean_text(&badge.text);
                    let is_cost_tok = matches!(bct.as_str(), "P" | "p")
                        || bct
                            .strip_prefix('P')
                            .or_else(|| bct.strip_prefix('p'))
                            .unwrap_or(&bct)
                            .strip_prefix('-')
                            .is_some_and(|d| !d.is_empty() && d.chars().all(|c| c.is_ascii_digit()));
                    if !is_cost_tok {
                        return false;
                    }
                    let badge_top = bb[1] as f64;
                    let badge_bot = (bb[1] + bb[3]) as f64;
                    (bcy >= by - 0.05 && bcy <= by + 0.025)
                        || (badge_bot >= by - 0.02 && badge_top <= by + 0.02)
                });
                if !is_scheduled_activity_event && !has_row_cost_badge {
                    continue;
                }
                dim_candidates.push((cy, i));
            }
            dim_candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
            let mut kept_cys: Vec<f64> = Vec::new();
            for (cy, idx) in dim_candidates {
                if choice_indices.len() >= 3 {
                    break;
                }
                if kept_cys.iter().any(|&prev_cy| (cy - prev_cy).abs() < 0.035) {
                    continue;
                }
                kept_cys.push(cy);
                recovered_dim_indices.insert(idx);
                choice_indices.push(idx);
            }
        }
    }
    choice_indices.sort_by(|&a, &b| items[a].centre()[1].total_cmp(&items[b].centre()[1]));

    let mut ambiguous_selection = false;
    let mut selected_choice: Option<UiTarget> = None;
    let mut selected_index: Option<usize> = None;
    for (pos, &ci) in choice_indices.iter().enumerate() {
        if recovered_dim_indices.contains(&ci) {
            continue;
        }
        let e = &items[ci];
        let cy = e.centre()[1];
        let has_arrow = arrow_ys.iter().any(|&ay| (ay - cy).abs() < 0.04);
        if e.state == "primary" || has_arrow {
            if selected_index.is_some() {
                ambiguous_selection = true;
                break;
            }
            selected_choice = Some(UiTarget::from_item(ci, e));
            selected_index = Some(pos);
        }
    }

    let loose_tip = if tooltip_indices.is_empty()
        && !ambiguous_selection
        && !choice_indices.is_empty()
    {
        selected_index
            .and_then(|_| assemble_loose_event_tooltip(items, &choice_indices, &control_indices))
    } else {
        None
    };

    if let Some(sel_pos) = selected_index {
        let sel_box = items[choice_indices[sel_pos]].box_or_default();
        for &bi in &right_badge_indices {
            let be = &items[bi];
            let bb = be.box_or_default();
            let [bcx, bcy] = be.centre();
            let bct = clean_text(&be.text);
            let rest = bct
                .strip_prefix('P')
                .or_else(|| bct.strip_prefix('p'))
                .unwrap_or(&bct);
            let is_cost_badge = rest
                .strip_prefix('-')
                .is_some_and(|d| !d.is_empty() && d.chars().all(|c| c.is_ascii_digit()));
            if is_cost_badge
                && (sel_box[0] as f64) <= bcx
                && bcx <= (sel_box[0] + sel_box[2]) as f64
                && (bcy - sel_box[1] as f64).abs() < (bb[3] as f64)
            {
                tooltip_indices.push(bi);
            }
        }
    }

    let mut choice_tooltips: BTreeMap<usize, String> = BTreeMap::new();
    let mut tip_parts: Vec<String> = Vec::new();
    if let (Some(sel_pos), Some(loose)) = (selected_index, loose_tip) {
        choice_tooltips.insert(sel_pos, loose.clone());
        tip_parts.push(loose);
    }
    for &ti in &tooltip_indices {
        let tip = &items[ti];
        let tip_txt = tip.text.trim();
        if tip_txt.is_empty() {
            continue;
        }
        let mut target_idx = selected_index;
        if target_idx.is_none() && !choice_indices.is_empty() {
            let tip_y = tip.centre()[1];
            let mut below: Vec<(f64, usize)> = choice_indices
                .iter()
                .enumerate()
                .filter_map(|(pos, &ci)| {
                    let dy = items[ci].centre()[1] - tip_y;
                    if (0.0..=0.14).contains(&dy) {
                        Some((dy, pos))
                    } else {
                        None
                    }
                })
                .collect();
            if !below.is_empty() {
                below.sort_by(|a, b| a.0.total_cmp(&b.0));
                target_idx = Some(below[0].1);
            }
        }
        if let Some(pos) = target_idx {
            choice_tooltips
                .entry(pos)
                .and_modify(|prev| {
                    prev.push_str(" / ");
                    prev.push_str(tip_txt);
                })
                .or_insert_with(|| tip_txt.to_string());
        }
    }

    tip_parts.extend(
        tooltip_indices
            .iter()
            .map(|&ti| items[ti].text.trim())
            .filter(|s| !s.is_empty())
            .map(str::to_string),
    );
    let tooltip_text = if tip_parts.is_empty() {
        None
    } else {
        Some(tip_parts.join(" / "))
    };

    let choices: Vec<UiTarget> = choice_indices
        .iter()
        .map(|&ci| {
            let mut target = UiTarget::from_item(ci, &items[ci]);
            if recovered_dim_indices.contains(&ci) {
                target.state = "dim".to_string();
            }
            target
        })
        .collect();
    let skip_el = skip_idx.map(|i| {
        let mut target = UiTarget::from_item(i, &items[i]);
        let [bx, by, bw, bh] = target.box_xywh;
        let cy = (by as f64) + (bh as f64) / 2.0;
        if bw >= 0.25 && cy >= 0.85 {
            let ct_up = clean_text(&target.text).to_uppercase();
            let pill_w = 0.16_f32.min(bw);
            let at_end = !ct_up.starts_with("SKIP")
                && !ct_up.starts_with("スキップ")
                && (ct_up.ends_with("SKIP") || ct_up.ends_with("スキップ"));
            let new_x = if at_end { bx + bw - pill_w } else { bx };
            target.box_xywh = [new_x, by, pill_w, bh];
            target.point = [
                round4((new_x as f64) + (pill_w as f64) / 2.0),
                round4(cy),
            ];
            target.text = if ct_up.contains("スキップ") {
                "スキップ".to_string()
            } else {
                "SKIP".to_string()
            };
        }
        target
    });
    let fast_forward_el = fast_idx.map(|i| UiTarget::from_item(i, &items[i]));
    let advance_el = advance_idx.map(|i| UiTarget::from_item(i, &items[i]));

    EventChoices {
        choices,
        selected_choice,
        selected_index,
        ambiguous_selection,
        choice_tooltips,
        tooltip_text,
        has_skip: skip_el.is_some(),
        has_fast_forward: fast_forward_el.is_some(),
        has_advance: advance_el.is_some(),
        skip_el,
        fast_forward_el,
        advance_el,
    }
}

/// Extract final rank, score, memory generation flags, and exit/next button from a result screen.
///
/// Exact Rust port of `server/gk/agent/produce.py:parse_result_screen`.
pub fn parse_result_screen(items: &[SceneItem]) -> ResultScreen {
    let joined = all_clean_texts(items).join(" ");
    let mut rank = find_rank_labeled_re(&joined);
    if rank.is_none() {
        for e in items {
            let ct = clean_text(&e.text).to_uppercase();
            if RANK_TOKEN_EXACT.contains(&ct.as_str()) {
                rank = Some(ct);
                break;
            }
        }
    }
    if rank.is_none() {
        for e in items {
            let ct = clean_text(&e.text);
            if let Some(r) = find_rank_re(&ct) {
                rank = Some(r);
                break;
            }
        }
    }

    let is_memory_photo_select = joined.contains("メモリーにするフォト")
        || joined.contains("このフォトをアルバムに保存");
    let joined_upper = joined.to_uppercase();
    let is_memory_generate = joined.contains("メモリー生成")
        || (items
            .iter()
            .any(|e| e.kind == "button" && matches!(clean_text(&e.text).as_str(), "生成" | "生成する"))
            && (joined_upper.contains("MEMORY") || joined.contains("メモリー")));

    let tap_to_next_idx = find_tap_to_next_el(items);
    let bottom_tap_idx = find_bottom_tap_el(items);
    let has_memory_ability_cue = MEMORY_REVEAL_ABILITY_CUES
        .iter()
        .any(|&w| joined_upper.contains(&clean_text(w).to_uppercase()));
    let is_memory_reveal = (bottom_tap_idx.is_some() || tap_to_next_idx.is_some()) && has_memory_ability_cue;
    let is_generated_memory_detail = is_generated_memory_detail_view(items, &joined);
    let is_produce_complete = is_produce_complete_view(items, &joined);
    let is_terminal_text = RESULT_TERMINAL_PHRASES
        .iter()
        .any(|&w| joined.contains(&clean_text(w)));

    let mut score = find_score_re(&joined).or_else(|| find_pt_score_value(&joined));
    if score.is_none()
        && !(is_memory_photo_select
            || is_memory_generate
            || is_memory_reveal
            || is_generated_memory_detail
            || is_produce_complete)
    {
        let mut best: Option<i64> = None;
        for e in items {
            if e.kind == "button" {
                continue;
            }
            let ct = clean_text(&e.text);
            if is_standalone_score_re(&ct) {
                if let Ok(v) = ct.replace(',', "").parse::<i64>() {
                    best = Some(best.map_or(v, |b| b.max(v)));
                }
            }
        }
        score = best;
    }

    // The animated grade emblem is artwork and can be absent from OCR. Infer
    // it only on the final evaluation panel with one unambiguous point total.
    if rank.is_none()
        && items.iter().any(|e| e.kind == "text" && clean_text(&e.text) == "最終プロデュース評価")
        && !is_memory_photo_select && !is_memory_generate && !is_generated_memory_detail
        && !is_produce_complete && !is_memory_reveal
    {
        let mut totals = items.iter().filter(|e| e.kind == "text")
            .map(|e| clean_text(&e.text))
            .filter(|t| is_standalone_score_re(t))
            .filter_map(|t| t.replace(',', "").parse::<i32>().ok());
        if let (Some(value), None) = (totals.next(), totals.next()) {
            if score == Some(i64::from(value)) {
                rank = Some(gk_produce::rating::grade_for_eval(value).to_owned());
            }
        }
    }

    let done_idx = if is_generated_memory_detail {
        find_bottom_next_el(items)
    } else {
        const RESULT_BTN_WORDS: &[&str] = &[
            "生成",
            "生成する",
            "完了",
            "終了",
            "プロデュース終了",
            "次へ",
            "ホームへ",
            "プロデュースへ",
            "決定",
            "OK",
            "閉じる",
        ];
        let result_btn_clean: Vec<String> = RESULT_BTN_WORDS.iter().map(|w| clean_text(w)).collect();
        let bottom_btns: Vec<usize> = items
            .iter()
            .enumerate()
            .filter(|(_, e)| e.kind == "button" && e.state != "dim" && e.centre()[1] >= 0.65)
            .map(|(i, _)| i)
            .collect();
        let mut found: Option<usize> = None;
        'bot_loop: for w in &result_btn_clean {
            for &bi in &bottom_btns {
                if clean_text(&items[bi].text) == *w {
                    found = Some(bi);
                    break 'bot_loop;
                }
            }
        }
        if found.is_none() {
            let active_btns: Vec<usize> = items
                .iter()
                .enumerate()
                .filter(|(_, e)| e.kind == "button" && e.state != "dim")
                .map(|(i, _)| i)
                .collect();
            'act_loop: for w in &result_btn_clean {
                for &bi in &active_btns {
                    if clean_text(&items[bi].text) == *w {
                        found = Some(bi);
                        break 'act_loop;
                    }
                }
            }
        }
        if found.is_none() && is_produce_complete {
            const COMPLETE_TEXT_WORDS: &[&str] =
                &["終了", "完了", "次へ", "ホームへ", "プロデュースへ", "OK"];
            let bottom_texts: Vec<usize> = items
                .iter()
                .enumerate()
                .filter(|(_, e)| e.kind == "text" && e.centre()[1] >= 0.78)
                .map(|(i, _)| i)
                .collect();
            'txt_loop: for &w in COMPLETE_TEXT_WORDS {
                let cw = clean_text(w);
                for &bi in &bottom_texts {
                    if clean_text(&items[bi].text) == cw {
                        found = Some(bi);
                        break 'txt_loop;
                    }
                }
            }
        }
        found.or(tap_to_next_idx).or(bottom_tap_idx)
    };

    let memory_generated = is_memory_photo_select
        || is_memory_generate
        || is_memory_reveal
        || is_generated_memory_detail
        || joined.contains("メモリー獲得");

    ResultScreen {
        rank,
        score,
        memory_generated,
        is_produce_complete,
        is_generated_memory_detail,
        is_memory_photo_select,
        is_memory_generate,
        is_memory_reveal,
        is_terminal_text,
        done_el: done_idx.map(|i| UiTarget::from_item(i, &items[i])),
    }
}

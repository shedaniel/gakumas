//! Evidence for controls which cannot be identified by a generic button label.
use super::{
    active, contains, guard, norm_guard_text, recognized, screen, Capability, Lease, SceneItem,
    ScreenKind, TapRequest, TapTarget,
};
use crate::ocr_norm::{has_plv_token, lesson_stat, strip_icon_glyphs};

fn rental_picker(items: &[SceneItem]) -> bool {
    let (norm, dialogs) = guard::prepare_items(items);
    let joined = norm
        .iter()
        .map(|e| e.norm_text.as_str())
        .collect::<Vec<_>>()
        .join(" ");
    guard::is_rental_picker_screen(&norm, &dialogs, &joined)
}

fn unique(items: &[SceneItem], label: &str) -> bool {
    items
        .iter()
        .filter(|e| norm_guard_text(&e.text) == label)
        .count()
        == 1
}

fn setup_step(items: &[SceneItem], step: &str) -> bool {
    let info = screen::inspect_produce_screen(items, &Default::default(), Default::default());
    info.kind == ScreenKind::SetupWizard && info.setup_step.as_deref() == Some(step)
}

struct OverflowModalAnchors<'a> {
    footer: &'a SceneItem,
    held_hdr: &'a SceneItem,
    recv_hdr: Option<&'a SceneItem>,
    min_tile_y: f32,
    row_left: f32,
    row_w: f32,
    recv_tiles: Vec<&'a SceneItem>,
    held_tiles: Vec<&'a SceneItem>,
}

fn overflow_modal_anchors(items: &[SceneItem]) -> Option<OverflowModalAnchors<'_>> {
    if items.iter().any(|e| e.kind == "dialog") || !recognized(items, ScreenKind::DrinkPick) {
        return None;
    }
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    if !has("Pドリンク所持上限")
        || !(has("保持しておくドリンク") || has("Pドリンク所持数が上限"))
    {
        return None;
    }
    let mut held_hdrs = items
        .iter()
        .filter(|e| e.kind == "text" && active(e) && norm_guard_text(&e.text) == "手持ちのドリンク");
    let held_hdr = held_hdrs.next()?;
    if held_hdrs.next().is_some() {
        return None;
    }
    let [hx, hy, _, hh] = held_hdr.box_xywh.filter(|b| guard::valid_box_xywh(*b))?;

    let mut recv_hdrs = items.iter().filter(|e| {
        e.kind == "text" && active(e) && norm_guard_text(&e.text) == "受け取ったドリンク"
    });
    let recv_hdr = recv_hdrs.next();
    if recv_hdrs.next().is_some() {
        return None;
    }
    let recv_box = match recv_hdr {
        Some(r) => {
            let b = r.box_xywh.filter(|b| guard::valid_box_xywh(*b))?;
            if r.centre()[1] >= held_hdr.centre()[1] {
                return None;
            }
            Some(b)
        }
        None => None,
    };

    let mut footers = items.iter().filter(|e| {
        matches!(e.kind.as_str(), "button" | "text") && norm_guard_text(&e.text) == "残す"
    });
    let footer = footers.next()?;
    if footers.next().is_some() {
        return None;
    }
    let [fx, fy, fw, _] = footer.box_xywh.filter(|b| guard::valid_box_xywh(*b))?;
    let footer_cx = fx + fw / 2.0;
    let held_bottom = hy + hh;
    if fy <= held_bottom {
        return None;
    }

    let prompt_bottom = items
        .iter()
        .filter_map(|e| {
            if !matches!(e.kind.as_str(), "text" | "button") || std::ptr::eq(e, footer) {
                return None;
            }
            let [_, ey, _, eh] = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))?;
            if ey + eh > hy + 0.005 {
                return None;
            }
            let nt = norm_guard_text(&e.text);
            (nt.contains("Pドリンク所持上限")
                || nt.contains("所持数が上限に達して")
                || nt.contains("保持しておくドリンク"))
            .then_some(ey + eh)
        })
        .fold(0.0_f32, f32::max);

    let min_tile_y = match recv_box {
        Some([_, ry, _, rh]) => (ry + rh).min(held_bottom),
        None => prompt_bottom,
    };

    let mut recv_tiles = Vec::new();
    let mut held_tiles = Vec::new();
    for e in items {
        if e.kind != "tile"
            || (!e.tile_class.is_empty() && e.tile_class != "drink")
            || norm_guard_text(&e.text).is_empty()
        {
            continue;
        }
        let Some([_, ty, _, th]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            continue;
        };
        if ty < min_tile_y - 0.01 || ty + th > fy + 0.01 {
            continue;
        }
        let cy = ty + th / 2.0;
        if cy >= held_bottom && cy < fy {
            held_tiles.push(e);
        } else if let Some([_, ry, _, rh]) = recv_box {
            if cy >= ry + rh && cy < hy {
                recv_tiles.push(e);
            }
        }
    }

    let widest_row_btn = items
        .iter()
        .filter_map(|e| {
            if e.kind != "button" || std::ptr::eq(e, footer) {
                return None;
            }
            let [bx, by, bw, bh] = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))?;
            (bw >= 0.65 && by >= min_tile_y - 0.01 && by + bh <= fy + 0.02).then_some((bx, bw))
        })
        .max_by(|a, b| a.1.total_cmp(&b.1));

    let (row_left, row_w) = if let Some((l, w)) = widest_row_btn {
        (l, w)
    } else {
        let min_hx = recv_box.map_or(hx, |[rx, _, _, _]| hx.min(rx));
        (min_hx, 2.0 * (footer_cx - min_hx))
    };
    if !(0.0..=1.0).contains(&row_left)
        || !(0.0..=1.0).contains(&(row_left + row_w))
        || row_w <= fw
    {
        return None;
    }

    Some(OverflowModalAnchors {
        footer,
        held_hdr,
        recv_hdr,
        min_tile_y,
        row_left,
        row_w,
        recv_tiles,
        held_tiles,
    })
}

fn is_safe_overflow_row_card(e: &SceneItem, anchors: &OverflowModalAnchors<'_>) -> bool {
    if e.kind != "button" || e.state != "dim" || std::ptr::eq(e, anchors.footer) {
        return false;
    }
    let Some([_, by, bw, bh]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let Some([_, fy, _, _]) = anchors.footer.box_xywh else {
        return false;
    };
    if bw < 0.65 || by < anchors.min_tile_y - 0.01 || by + bh > fy + 0.02 {
        return false;
    }
    let nt = norm_guard_text(&e.text);
    guard::match_forbidden_label(&nt, false).is_none()
        && !guard::is_escape_label(&nt)
        && !matches!(
            nt.as_str(),
            "OK" | "はい"
                | "決定"
                | "決定する"
                | "購入"
                | "購入する"
                | "交換"
                | "交換する"
                | "削除"
                | "削除する"
                | "変換"
                | "変換する"
                | "実行"
                | "実行する"
                | "残す"
                | "受け取らない"
        )
}

fn overflow_layout_matches(items: &[SceneItem], target: &TapTarget) -> bool {
    let Some(anchors) = overflow_modal_anchors(items) else {
        return false;
    };
    let point = target.point;
    let label = norm_guard_text(&target.label);
    let Some([fx, fy, fw, _]) = anchors.footer.box_xywh else {
        return false;
    };
    let footer_cx = fx + fw / 2.0;

    if let Some([ex, ey]) = target.drag_to {
        if label != "手持ちのドリンク" || ex != point[0] || ey == point[1] {
            return false;
        }
        if anchors.held_tiles.len() < 2 {
            return false;
        }
        let Some([_, hy, _, hh]) = anchors.held_hdr.box_xywh else {
            return false;
        };
        let band_top = hy + hh;
        let max_tile_bottom = anchors
            .held_tiles
            .iter()
            .filter_map(|t| t.box_xywh.map(|[_, y, _, h]| y + h))
            .fold(0.0_f32, f32::max);
        let max_tile_right = anchors
            .held_tiles
            .iter()
            .filter_map(|t| t.box_xywh.map(|[x, _, w, _]| x + w))
            .fold(0.0_f32, f32::max);
        let band_bottom = fy.min(max_tile_bottom);
        let band_h = band_bottom - band_top;
        if band_h < 0.12 || (ex - footer_cx).abs() > 0.01 || ex < max_tile_right + 0.04 {
            return false;
        }
        let (lo, hi) = (point[1].min(ey), point[1].max(ey));
        if lo < band_top || hi > band_bottom || hi - lo < 0.5 * band_h {
            return false;
        }
        return !items.iter().any(|e| {
            if e.kind != "button" || is_safe_overflow_row_card(e, &anchors) {
                return false;
            }
            let Some([left, top, w, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
                return true;
            };
            (left..=left + w).contains(&ex) && top <= hi && top + h >= lo
        });
    }

    // Overflow row checkbox toggle: point must be on the anchor-derived right checkbox column
    // aligned vertically with a unique visible matching drink tile, with no active/unsafe button.
    if label.is_empty()
        || guard::match_forbidden_label(&label, false).is_some()
        || guard::is_confirm_label(&label)
        || guard::is_escape_label(&label)
        || matches!(label.as_str(), "残す" | "受け取らない" | "手持ちのドリンク" | "受け取ったドリンク")
    {
        return false;
    }
    if items.iter().any(|e| {
        e.kind == "button" && contains(e, point) && !is_safe_overflow_row_card(e, &anchors)
    }) {
        return false;
    }
    let expected_x = anchors.row_left + 0.94 * anchors.row_w;
    if (point[0] - expected_x).abs() > 0.04 {
        return false;
    }
    let mut visible_tiles = anchors.held_tiles.iter().copied().collect::<Vec<_>>();
    if anchors.recv_hdr.is_some() {
        visible_tiles.extend(anchors.recv_tiles.iter().copied());
    }
    let mut aligned = visible_tiles.into_iter().filter(|t| {
        if norm_guard_text(&t.text) != label {
            return false;
        }
        let Some([tx, ty, tw, th]) = t.box_xywh else {
            return false;
        };
        point[0] > tx + tw && point[1] >= ty - 0.01 && point[1] <= ty + th + 0.01
    });
    aligned.next().is_some() && aligned.next().is_none()
}

pub(super) fn layout_matches(items: &[SceneItem], cap: &Capability, target: &TapTarget) -> bool {
    if *cap == Capability::SelectOffer {
        return overflow_layout_matches(items, target);
    }
    let label = target.label.as_str();
    let point = target.point;
    let filter = label.ends_with("適正");
    let mut buttons = items
        .iter()
        .filter(|e| e.kind == "button" && contains(e, point));
    if items.iter().any(|e| e.kind == "dialog")
        || buttons.next().is_some_and(|e| {
            !filter
                || !active(e)
                || !(matches!(e.text.as_str(), "✔" | "✓" | "√") || e.text == label)
        })
        || buttons.next().is_some()
    {
        return false;
    }
    if *cap == Capability::FinishMemory && label == "自動撮影" {
        return items
            .iter()
            .any(|e| e.text.contains("メモリーにするフォト"))
            && items
                .iter()
                .filter(|e| e.text == label && active(e))
                .count()
                >= 2;
    }
    if *cap == Capability::FinishMemory && matches!(label, "<" | ">") {
        if target.drag_to.is_some() || !is_memory_comparison(items) {
            return false;
        }
        let mut anchors = items
            .iter()
            .filter(|e| active(e) && is_reroll_carousel_anchor(&norm_guard_text(&e.text)));
        let Some(anchor) = anchors.next() else {
            return false;
        };
        if anchors.next().is_some() {
            return false;
        }
        let Some([ax, ay, aw, ah]) = anchor.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        let offset = if label == "<" { -0.65 * aw } else { 1.65 * aw };
        let expected_x = (ax + offset).clamp(0.05, 0.95);
        let expected_y = (ay + ah).clamp(0.05, 0.95);
        let tol_x = (0.35 * aw).max(0.04);
        let tol_y = (1.5 * ah).max(0.04);
        return (point[0] - expected_x).abs() <= tol_x && (point[1] - expected_y).abs() <= tol_y;
    }
    if *cap != Capability::NavigateSetup {
        return false;
    }
    if let Some([x, y]) = target.drag_to {
        let (lo, hi) = (y.min(point[1]), y.max(point[1]));
        return label == "フレンドリスト"
            && x == point[0]
            && rental_picker(items)
            && items.iter().filter(|e| has_plv_token(&e.text)).count() >= 2
            && !items.iter().any(|e| {
                if e.kind != "button" {
                    return false;
                }
                let Some([left, top, w, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))
                else {
                    return true;
                };
                (left..=left + w).contains(&x) && top <= hi && top + h >= lo
            });
    }
    match label {
        "前のアイドル" | "次のアイドル" => setup_step(items, "step1_idol"),
        "リスト更新" => rental_picker(items),
        _ => {
            filter
                && rental_picker(items)
                && items
                    .iter()
                    .any(|e| active(e) && e.text == label && contains(e, point))
        }
    }
}

pub(super) fn training_receipt(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    if !label.ends_with(crate::TRAINING_SUCCESS_SUFFIX)
        || guard::match_forbidden_label(label, false).is_some()
        || !items.iter().any(|e| norm_guard_text(&e.text) == "特別指導")
        || items
            .iter()
            .any(|e| e.kind == "dialog" || (e.kind == "button" && contains(e, point)))
    {
        return false;
    }
    let matches = crate::extract_training_success_matches(items);
    let [(idx, joined)] = matches.as_slice() else {
        return false;
    };
    let e = &items[*idx];
    active(e)
        && e.kind == "text"
        && contains(e, point)
        && norm_guard_text(joined.as_ref().unwrap_or(&e.text)) == label
}

fn is_reroll_carousel_anchor(text: &str) -> bool {
    let Some(pos) = text.find("再生成") else {
        return false;
    };
    let rest = &text[pos + "再生成".len()..];
    let digits = rest.bytes().take_while(|b| b.is_ascii_digit()).count();
    digits > 0 && rest[digits..].starts_with("回目")
}

fn is_memory_comparison(items: &[SceneItem]) -> bool {
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    has("獲得するメモリーを選択")
        && has("再生成")
        && !has("再生成確認")
        && !has("再生成しますか")
        && !has("再生成する")
        && !has("メモリー確定確認")
        && !has("メモリー確定")
}

fn is_memory_contest_reveal(items: &[SceneItem], tap_item: &SceneItem) -> bool {
    const DISQUALIFIERS: &[&str] = &[
        "ホーム",
        "ガシャ",
        "ショップ",
        "アイドル",
        "コミュ",
        "対戦",
        "シーズン",
        "編成",
        "報酬",
        "購入",
        "削除",
        "再生成",
        "キャンセル",
        "決定",
        "OK",
        "はい",
        "閉じる",
    ];
    let has_contest = items
        .iter()
        .any(|e| e.kind == "text" && norm_guard_text(&e.text) == "コンテスト");
    if !has_contest {
        return false;
    }
    if items.iter().any(|e| {
        let nt = norm_guard_text(&e.text);
        DISQUALIFIERS.iter().any(|bad| nt.contains(bad))
    }) {
        return false;
    }
    items
        .iter()
        .filter(|e| {
            !std::ptr::eq(*e, tap_item) && {
                let nt = norm_guard_text(&e.text);
                !nt.is_empty() && nt != "コンテスト"
            }
        })
        .count()
        >= 2
}

fn is_memory_sparkle_reveal(items: &[SceneItem], tap_item: &SceneItem) -> bool {
    if items.iter().any(|e| e.kind == "button") {
        return false;
    }
    let mut sparkles = 0usize;
    for e in items {
        if std::ptr::eq(e, tap_item) {
            continue;
        }
        let nt = norm_guard_text(&e.text);
        if nt.is_empty() {
            continue;
        }
        if nt.chars().all(|c| c == '■') {
            sparkles += 1;
            continue;
        }
        if guard::has_japanese_or_alpha_word(&nt)
            && !matches!(nt.as_str(), "プロデュース" | "コンテスト")
        {
            return false;
        }
    }
    sparkles >= 3
}

pub(super) fn is_verified_ranking_next(
    items: &[SceneItem],
    item: &SceneItem,
    label: &str,
) -> bool {
    if item.kind != "button"
        || item.state != "primary"
        || !matches!(label, "次" | "次ヘ" | "刁" | "7")
        || !recognized(items, ScreenKind::ExamRanking)
    {
        return false;
    }
    let Some([_, _, w, _]) = item.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let [cx, cy] = item.centre();
    if w < 0.25 || !(0.35..=0.65).contains(&cx) || cy < 0.80 {
        return false;
    }
    let mut primaries = items
        .iter()
        .filter(|e| e.kind == "button" && e.state == "primary" && active(e));
    if !primaries.next().is_some_and(|e| std::ptr::eq(e, item)) || primaries.next().is_some() {
        return false;
    }
    items.iter().any(|e| {
        !std::ptr::eq(e, item)
            && e.centre()[1] < cy
            && {
                let nt = norm_guard_text(&e.text);
                nt.contains("ログ")
                    || nt.contains("Pt")
                    || nt.contains("pt")
                    || ["1st", "2nd", "3rd", "4th", "5th"]
                        .iter()
                        .any(|rank| nt.contains(rank))
            }
    })
}

pub(super) fn is_passive_memory_ability_overlap(
    items: &[SceneItem],
    label: &str,
    point: [f32; 2],
    other: &SceneItem,
) -> bool {
    if !matches!(label, "次へ" | "次") || other.kind != "button" || other.state != "secondary" {
        return false;
    }
    let detail = is_memory_comparison(items)
        || screen::inspect_produce_screen(items, &Default::default(), Default::default())
            .is_generated_memory_detail;
    if !detail {
        return false;
    }
    let Some([ox, oy, ow, _]) = other.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    if ow < 0.65 {
        return false;
    }
    let ont = norm_guard_text(&other.text);
    if guard::match_forbidden_label(&ont, false).is_some()
        || guard::is_confirm_label(&ont)
        || guard::is_escape_label(&ont)
        || ont.contains("再生成")
        || ont.contains("削除")
        || ont.contains("変換")
        || ont.contains("購入")
        || ont.contains("フォロ")
    {
        return false;
    }
    let mut primaries = items.iter().filter(|e| {
        e.kind == "button"
            && e.state == "primary"
            && active(e)
            && contains(e, point)
            && norm_guard_text(&e.text) == label
    });
    let Some(primary_btn) = primaries.next() else {
        return false;
    };
    if primaries.next().is_some() {
        return false;
    }
    let Some([px, py, pw, _]) = primary_btn.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let pcx = px + pw / 2.0;
    py >= 0.82
        && pw >= 0.20
        && (0.35..=0.65).contains(&pcx)
        && oy < py
        && ox < px
        && ox + ow > px + pw
}

pub(super) fn is_inner_tile_art_button(
    items: &[SceneItem],
    label: &str,
    point: [f32; 2],
    other: &SceneItem,
) -> bool {
    if other.kind != "button" || other.state != "secondary" {
        return false;
    }
    let Some([bx, by, bw, bh]) = other.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let ont = norm_guard_text(&other.text);
    if ont.is_empty()
        || ont.chars().count() > 2
        || ont
            .chars()
            .any(|c| ('\u{3040}'..='\u{30FF}').contains(&c) || ('\u{4E00}'..='\u{9FFF}').contains(&c))
        || guard::match_forbidden_label(&ont, false).is_some()
        || guard::is_confirm_label(&ont)
        || guard::is_escape_label(&ont)
    {
        return false;
    }
    let mut tiles = items.iter().filter(|e| {
        e.kind == "tile" && active(e) && contains(e, point) && norm_guard_text(&e.text) == label
    });
    let Some(tile) = tiles.next() else {
        return false;
    };
    if tiles.next().is_some() {
        return false;
    }
    let Some([tx, ty, tw, th]) = tile.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    tx - 0.01 <= bx && bx + bw <= tx + tw + 0.01 && ty - 0.01 <= by && by + bh <= ty + th + 0.01
}

fn has_schedule_tooltip_above(
    items: &[SceneItem],
    point: [f32; 2],
    cue_a: &str,
    cue_b: &str,
) -> bool {
    items.iter().any(|e| {
        if !active(e) {
            return false;
        }
        let nt = norm_guard_text(&e.text);
        if !(nt.contains(cue_a) && nt.contains(cue_b)) {
            return false;
        }
        let Some([tx, ty, tw, th]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        ty + th <= point[1] + 0.02 && (tx..=tx + tw).contains(&point[0])
    })
}

pub(super) fn selected_consult_tile(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    if label != "相談"
        || items.iter().any(|e| e.kind == "dialog")
        || !recognized(items, ScreenKind::WeekSchedule)
        || !has_schedule_tooltip_above(items, point, "Pポイントを消費し", "メリット効果")
    {
        return false;
    }
    let mut buttons = items
        .iter()
        .filter(|e| e.kind == "button" && active(e) && contains(e, point));
    buttons
        .next()
        .is_some_and(|e| matches!(norm_guard_text(&e.text).as_str(), "相談" | "旧談"))
        && buttons.next().is_none()
}

pub(super) fn selected_class_tile(items: &[SceneItem], label: &str, point: [f32; 2]) -> bool {
    if label != "授業"
        || items.iter().any(|e| e.kind == "dialog")
        || !recognized(items, ScreenKind::WeekSchedule)
        || items
            .iter()
            .any(|e| e.kind == "button" && contains(e, point))
        || !has_schedule_tooltip_above(items, point, "選択肢により様々な効果が発生", "パラメータを獲得")
    {
        return false;
    }
    let mut badges = items.iter().filter(|e| {
        matches!(
            norm_guard_text(&e.text).as_str(),
            "SELECT" | "SELEC" | "SELE" | "選択中"
        )
    });
    let Some(badge) = badges.next() else {
        return false;
    };
    if badges.next().is_some() || !active(badge) {
        return false;
    }
    let Some([x, y, w, h]) = badge.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    (x..=x + w).contains(&point[0]) && point[1] < y && y - point[1] <= w.max(3.0 * h)
}

pub(super) fn dialogs_are_safe(
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    consult: bool,
) -> bool {
    dialogs.iter().all(|&idx| {
        let mut title = &norm[idx];
        if !guard::has_japanese_or_alpha_word(&title.norm_text) {
            let Some(header) = guard::resolve_dialog_header(idx, norm) else {
                return false;
            };
            title = header;
        }
        guard::is_safe_dialog_title(&title.norm_text, consult)
    })
}

/// Strictly fail-closed gate for labels containing `削除`.
/// Permits ONLY verified in-produce `相談` skill-card deletion controls and passive deletion
/// receipts; memory/account/setup/post-produce `削除` controls remain unconditionally denied.
pub(super) fn is_verified_consult_delete(
    items: &[SceneItem],
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    item: &SceneItem,
    label: &str,
    cap: &Capability,
    consult: bool,
    req: &TapRequest,
) -> bool {
    use Capability::*;
    if req.lease != Lease::InProduce
        || !consult
        || req.target.drag_to.is_some()
        || guard::has_consult_delete_disqualifier(norm)
    {
        return false;
    }
    let has = |text: &str| norm.iter().any(|e| e.norm_text.contains(text));
    match cap {
        AdvanceReward => {
            dialogs.is_empty()
                && item.kind == "text"
                && label.ends_with("を削除しました")
                && has("相談")
                && unique(items, label)
        }
        SelectOffer => {
            if !dialogs.is_empty() || item.kind != "button" {
                return false;
            }
            let stripped = strip_icon_glyphs(label, true);
            let cost = stripped.strip_prefix("削除").or_else(|| {
                let mut cs = stripped.chars();
                let first = cs.next()?;
                (!first.is_ascii_digit())
                    .then(|| cs.as_str().strip_prefix("削除"))
                    .flatten()
            });
            let Some(cost) = cost else {
                return false;
            };
            let cost_ok = cost.is_empty()
                || ((1..=4).contains(&cost.len()) && cost.bytes().all(|b| b.is_ascii_digit()));
            cost_ok
                && has("相談")
                && (has("スキルカードの強化や削除")
                    || (has("Pポイントと交換するものを選んでください") && has("交換する")))
                && !has("削除確認")
                && !has("削除しますか")
        }
        ConfirmOffer => {
            dialogs.is_empty()
                && item.kind == "button"
                && item.state == "primary"
                && matches!(label, "削除" | "削除する")
                && guard::is_consult_delete_picker_items(norm, dialogs)
                && guard::is_bottom_right_delete_confirm_item(item)
        }
        SpendPPoints => {
            item.kind == "button"
                && item.state == "primary"
                && matches!(label, "削除" | "削除する")
                && guard::is_bottom_right_delete_confirm_item(item)
                && dialogs_are_safe(norm, dialogs, true)
                && has("スキルカード削除")
                && has("Pポイント")
                && (has("Pポイントを使用してスキルカードを削除")
                    || has("Pポイントを消費してスキルカードを削除"))
                && items.iter().any(|e| {
                    e.kind == "button" && active(e) && norm_guard_text(&e.text).contains("キャンセル")
                })
        }
        _ => false,
    }
}

fn is_retry_remaining_badge(text: &str) -> bool {
    let Some(rest) = text.strip_prefix("あと").and_then(|s| s.strip_suffix('回')) else {
        return false;
    };
    rest.len() == 1 && matches!(rest.as_bytes()[0], b'1'..=b'9')
}

fn is_nonzero_retry_ratio(text: &str) -> bool {
    let Some((left, right)) = text.split_once('/') else {
        return false;
    };
    left.len() == 1
        && right.len() == 1
        && matches!(left.as_bytes()[0], b'1'..=b'9')
        && matches!(right.as_bytes()[0], b'1'..=b'9')
}

fn is_zero_retry_ratio(text: &str) -> bool {
    let Some((left, right)) = text.split_once('/') else {
        return false;
    };
    left == "0" && !right.is_empty() && right.bytes().all(|b| b.is_ascii_digit())
}

fn has_multi_ticket_cue(text: &str) -> bool {
    let bytes = text.as_bytes();
    for (i, ch) in text.char_indices() {
        if matches!(ch, 'x' | 'X' | '×') {
            let after = &text[i + ch.len_utf8()..];
            let digits: String = after.chars().take_while(|c| c.is_ascii_digit()).collect();
            if digits.parse::<u32>().is_ok_and(|n| n >= 2) {
                return true;
            }
        }
        if ch == '枚' && i > 0 {
            let mut start = i;
            while start > 0 && bytes[start - 1].is_ascii_digit() {
                start -= 1;
            }
            if text[start..i].parse::<u32>().is_ok_and(|n| n >= 2) {
                return true;
            }
        }
    }
    false
}

fn has_retry_blocked_cue(items: &[SceneItem], norm: &[guard::NormItem<'_>]) -> bool {
    const BLOCK: &[&str] = &[
        "ガシャ",
        "ガチャ",
        "購入",
        "不足",
        "チャージ",
        "補充",
        "ショップ",
        "交換",
        "ジュエル",
        "マニー",
        "コイン",
        "有償",
        "無償",
        "課金",
        "AP",
        "回復する",
        "同じ編成",
        "中間試験",
        "レッスン終了",
        "アイドルへの道",
        "一覧に戻る",
        "あきらめる",
        "リタイア",
        "￥",
        "¥",
        "あと0回",
    ];
    for it in norm {
        let nt = it.norm_text.as_str();
        let without_stamina = nt.replace("体力不足", "");
        if BLOCK.iter().any(|bad| without_stamina.contains(bad))
            || guard::matches_stone_re(nt)
            || guard::matches_standalone_stone_re(nt)
            || is_zero_retry_ratio(nt)
            || has_multi_ticket_cue(nt)
        {
            return true;
        }
    }
    items.iter().any(|e| guard::matches_price_re(&e.text))
}

fn is_retry_cancel_label(nt: &str) -> bool {
    matches!(nt, "キャンセル" | "×キャンセル" | "Xキャンセル" | "メキャンセル")
}

/// Strictly fail-closed gate for `Capability::FreeRetry`.
/// Permits ONLY verified in-produce `本日あと1回無料` retries (never ticket/jewel retries).
pub(super) fn is_verified_free_retry(
    items: &[SceneItem],
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    item: &SceneItem,
    label: &str,
    req: &TapRequest,
) -> bool {
    const FREE: &str = "本日あと1回無料";
    if req.lease != Lease::InProduce
        || req.target.drag_to.is_some()
        || item.kind != "button"
        || !active(item)
        || !dialogs.iter().all(|&i| norm[i].norm_text == "再挑戦確認")
        || has_retry_blocked_cue(items, norm)
        || !norm.iter().any(|e| e.norm_text == FREE)
    {
        return false;
    }
    let has_modal_hdr = norm.iter().any(|e| e.norm_text == "再挑戦確認");
    if !has_modal_hdr {
        return dialogs.is_empty()
            && label == "再挑戦"
            && matches!(item.state.as_str(), "primary" | "secondary")
            && recognized(items, ScreenKind::ExamRanking)
            && items
                .iter()
                .filter(|e| e.kind == "button" && norm_guard_text(&e.text) == "再挑戦")
                .count()
                == 1;
    }
    let failed_exit = norm
        .iter()
        .any(|e| e.norm_text.contains("再挑戦が可能ですが本当に終了しますか"));
    if failed_exit {
        return label == "再挑戦"
            && matches!(item.state.as_str(), "primary" | "secondary")
            && item.centre()[1] >= 0.75
            && item.centre()[0] >= 0.50;
    }
    matches!(label, "決定" | "再挑戦" | "はい" | "OK")
        && item.state == "primary"
        && items
            .iter()
            .filter(|e| {
                e.kind == "button"
                    && e.state == "secondary"
                    && is_retry_cancel_label(&norm_guard_text(&e.text))
            })
            .count()
            == 1
}

/// Strictly fail-closed gate for `Capability::TicketRetry`.
/// Permits ONLY verified non-jewel final retry requests (`あと[1-9]回` attached above `再挑戦`
/// on `ExamRanking`) and verified non-jewel `再挑戦確認` ticket/allowance confirmations.
/// Unconditionally denies jewel/stone/price/free/zero-balance/multi-ticket/missing-cue retries.
pub(super) fn is_verified_ticket_retry(
    items: &[SceneItem],
    norm: &[guard::NormItem<'_>],
    dialogs: &[usize],
    item: &SceneItem,
    label: &str,
    req: &TapRequest,
) -> bool {
    if req.lease != Lease::InProduce
        || req.target.drag_to.is_some()
        || item.kind != "button"
        || !active(item)
        || !dialogs.iter().all(|&i| norm[i].norm_text == "再挑戦確認")
        || has_retry_blocked_cue(items, norm)
        || norm.iter().any(|e| e.norm_text.contains("無料"))
    {
        return false;
    }
    let has_modal_hdr = norm.iter().any(|e| e.norm_text == "再挑戦確認");
    if !has_modal_hdr {
        if !dialogs.is_empty()
            || label != "再挑戦"
            || !matches!(item.state.as_str(), "primary" | "secondary")
            || !recognized(items, ScreenKind::ExamRanking)
            || norm
                .iter()
                .any(|e| e.norm_text.contains("確認") || e.norm_text.contains("終了"))
            || items
                .iter()
                .filter(|e| e.kind == "button" && norm_guard_text(&e.text) == "再挑戦")
                .count()
                != 1
        {
            return false;
        }
        let Some([bx, _, bw, bh]) = item.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        let mut badges = items
            .iter()
            .filter(|e| is_retry_remaining_badge(&norm_guard_text(&e.text)));
        let Some(badge) = badges.next() else {
            return false;
        };
        if badges.next().is_some() {
            return false;
        }
        let Some([rx, _, rw, _]) = badge.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
            return false;
        };
        let x_tol = (bw * 0.25).max(0.05);
        let horiz_ok = rx <= bx + bw + x_tol && rx + rw >= bx - x_tol;
        let dy = item.centre()[1] - badge.centre()[1];
        let vert_ok = dy > 0.0 && dy <= (f64::from(bh) * 2.5).max(0.12);
        return horiz_ok && vert_ok;
    }

    // Verified `再挑戦確認` ticket / remaining-count confirmation modal.
    if norm
        .iter()
        .any(|e| e.norm_text.contains("再挑戦が可能ですが本当に終了しますか"))
        || items
            .iter()
            .any(|e| e.kind == "button" && norm_guard_text(&e.text).contains("終了"))
    {
        return false;
    }
    let mut headers = items
        .iter()
        .filter(|e| norm_guard_text(&e.text) == "再挑戦確認");
    let Some(header) = headers.next() else {
        return false;
    };
    if headers.next().is_some() {
        return false;
    }
    let Some([_, hy, _, _]) = header.box_xywh.filter(|b| guard::valid_box_xywh(*b)) else {
        return false;
    };
    let mut cancels = items.iter().filter(|e| {
        e.kind == "button"
            && e.state == "secondary"
            && is_retry_cancel_label(&norm_guard_text(&e.text))
    });
    let Some(cancel) = cancels.next() else {
        return false;
    };
    if cancels.next().is_some() {
        return false;
    }
    if !matches!(label, "決定" | "再挑戦" | "はい" | "OK")
        || !matches!(item.state.as_str(), "primary" | "secondary")
    {
        return false;
    }
    let confirms = items
        .iter()
        .filter(|e| {
            e.kind == "button"
                && matches!(e.state.as_str(), "primary" | "secondary")
                && matches!(
                    norm_guard_text(&e.text).as_str(),
                    "決定" | "再挑戦" | "はい" | "OK"
                )
        })
        .count();
    if confirms != 1 {
        return false;
    }
    let bh = item.box_or_default()[3];
    let ch = cancel.box_or_default()[3];
    if header.centre()[1] >= item.centre()[1]
        || cancel.centre()[0] >= item.centre()[0]
        || (cancel.centre()[1] - item.centre()[1]).abs() > f64::from(bh.max(ch).max(0.06))
    {
        return false;
    }
    let modal_els: Vec<&SceneItem> = items
        .iter()
        .filter(|e| !norm_guard_text(&e.text).is_empty() && e.centre()[1] >= f64::from(hy) - 0.01)
        .collect();
    let modal_labels: Vec<String> = modal_els.iter().map(|e| norm_guard_text(&e.text)).collect();
    let joined_modal = modal_labels.concat();
    let has_prompt = joined_modal.contains("再挑戦しますか");
    if !has_prompt {
        return false;
    }
    let has_ticket = modal_labels.iter().any(|t| t.contains("再挑戦チケット"));
    if has_ticket {
        if modal_labels.iter().any(|t| t == "残り再挑戦回数")
            && !modal_labels.iter().any(|t| is_nonzero_retry_ratio(t))
        {
            return false;
        }
        return ticket_modal_balance_valid(&modal_els, &modal_labels);
    }
    // Non-ticket remaining-count confirmation modal (`あと[1-9]回` or `[1-9]/[1-9]`, zero `消費`).
    if modal_labels
        .iter()
        .any(|t| t.contains("チケット") || t.contains("消費"))
    {
        return false;
    }
    modal_labels
        .iter()
        .filter(|t| is_retry_remaining_badge(t) || is_nonzero_retry_ratio(t))
        .count()
        == 1
}

fn parse_arrow_balance_pair(s: &str) -> Option<(u32, u32)> {
    let (lhs, rhs) = s.split_once('→').or_else(|| s.split_once("->"))?;
    let before = lhs.strip_suffix('枚').unwrap_or(lhs).parse::<u32>().ok()?;
    let after = rhs.strip_suffix('枚').unwrap_or(rhs).parse::<u32>().ok()?;
    Some((before, after))
}

fn is_zero_mai_token(nt: &str) -> bool {
    let bytes = nt.as_bytes();
    for (idx, _) in nt.match_indices("0枚") {
        if idx == 0 || !bytes[idx - 1].is_ascii_digit() {
            return true;
        }
    }
    false
}

fn parse_inline_inventory_balance(nt: &str) -> Option<Result<(u32, Option<u32>), ()>> {
    if nt == "所持" || !nt.starts_with("所持") {
        return None;
    }
    let rest = nt
        .strip_prefix("所持チケット")
        .or_else(|| nt.strip_prefix("所持枚数"))
        .or_else(|| nt.strip_prefix("所持数"))
        .or_else(|| nt.strip_prefix("所持"))?;
    let rest = rest
        .strip_prefix(':')
        .or_else(|| rest.strip_prefix('：'))
        .unwrap_or(rest);
    if let Some((before, after)) = parse_arrow_balance_pair(rest) {
        return Some(Ok((before, Some(after))));
    }
    let digits = rest.strip_suffix('枚').unwrap_or(rest);
    match digits.parse::<u32>() {
        Ok(val) => Some(Ok((val, None))),
        Err(_) => Some(Err(())),
    }
}

fn ticket_modal_balance_valid(modal_els: &[&SceneItem], modal_labels: &[String]) -> bool {
    let mut inline_balances = 0usize;
    for t in modal_labels {
        if is_zero_mai_token(t) {
            return false;
        }
        if let Some((before, after)) = parse_arrow_balance_pair(t) {
            if before == 0 || before.saturating_sub(after) != 1 {
                return false;
            }
        }
        if let Some(parsed) = parse_inline_inventory_balance(t) {
            inline_balances += 1;
            let Ok((before, after_opt)) = parsed else {
                return false;
            };
            if before == 0 || after_opt.is_some_and(|after| before.saturating_sub(after) != 1) {
                return false;
            }
        }
    }
    if inline_balances > 1 {
        return false;
    }
    let inv_hits: Vec<&SceneItem> = modal_els
        .iter()
        .copied()
        .filter(|e| norm_guard_text(&e.text) == "所持")
        .collect();
    if inv_hits.len() > 1 || (inv_hits.len() == 1 && inline_balances > 0) {
        return false;
    }
    if let [inv] = inv_hits.as_slice() {
        let inv_h = f64::from(inv.box_or_default()[3]);
        let next_row_mid_y = modal_els
            .iter()
            .filter(|e| {
                e.centre()[1] > inv.centre()[1] + inv_h * 0.5
                    && norm_guard_text(&e.text) == "残り再挑戦回数"
            })
            .map(|e| 0.5 * (inv.centre()[1] + e.centre()[1]))
            .fold(f64::INFINITY, f64::min);
        let y_tol = (inv_h * 0.9).max(0.022);
        let mut row_items: Vec<(f64, String)> = modal_els
            .iter()
            .filter_map(|e| {
                let nt = norm_guard_text(&e.text);
                (e.centre()[0] > inv.centre()[0]
                    && (e.centre()[1] - inv.centre()[1]).abs() <= y_tol
                    && e.centre()[1] < next_row_mid_y)
                .then_some((e.centre()[0], nt))
            })
            .collect();
        row_items.sort_by(|a, b| a.0.total_cmp(&b.0));
        let mut vals: Vec<u32> = Vec::new();
        for (_, nt) in row_items {
            if matches!(nt.as_str(), "→" | "->") {
                continue;
            }
            if let Some((before, after)) = parse_arrow_balance_pair(&nt) {
                vals.push(before);
                vals.push(after);
            } else if let Ok(v) = nt.strip_suffix('枚').unwrap_or(&nt).parse::<u32>() {
                vals.push(v);
            } else {
                return false;
            }
        }
        match vals.as_slice() {
            [before] => {
                if *before == 0 {
                    return false;
                }
            }
            [before, after] => {
                if *before == 0 || before.saturating_sub(*after) != 1 {
                    return false;
                }
            }
            _ => return false,
        }
    }
    true
}

fn memory(items: &[SceneItem], item: &SceneItem, label: &str) -> bool {
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    let comparison = is_memory_comparison(items);
    let detail = comparison
        || screen::inspect_produce_screen(items, &Default::default(), Default::default())
            .is_generated_memory_detail;
    if !unique(items, label) {
        return false;
    }
    match label {
        "TAP" => {
            item.kind == "text"
                && screen::find_bottom_tap_el(items).is_some_and(|i| std::ptr::eq(item, &items[i]))
                && (has("メモリー生成完")
                    || has("オーディション後に獲得")
                    || has("開始時に獲得")
                    || screen::inspect_produce_screen(
                        items,
                        &Default::default(),
                        Default::default(),
                    )
                    .cues
                    .iter()
                    .any(|c| c == "memory_reveal")
                    || is_memory_contest_reveal(items, item)
                    || is_memory_sparkle_reveal(items, item))
        }
        "生成" | "生成する" => {
            matches!(item.kind.as_str(), "button" | "text")
                && !has("再生成")
                && (has("メモリー生成")
                    || items
                        .iter()
                        .any(|e| norm_guard_text(&e.text).eq_ignore_ascii_case("MEMORY")))
        }
        "次" => {
            item.kind == "button"
                && item.state == "primary"
                && (has("メモリーにするフォト") || detail)
        }
        "ステージ" | "プロデュース" => {
            detail
                && item.kind == "button"
                && item.state == "secondary"
                && ["ステージ", "プロデュース"]
                    .iter()
                    .all(|tab| items.iter().any(|e| e.kind == "button" && e.text == *tab))
        }
        "<" | ">" => comparison && item.kind == "button" && item.state == "secondary",
        _ => false,
    }
}

fn navigation(items: &[SceneItem], item: &SceneItem, label: &str) -> bool {
    let primary = item.kind == "button" && item.state == "primary";
    match label {
        "次" => primary && unique(items, label) && recognized(items, ScreenKind::SetupWizard),
        "×切り替えない" => {
            item.kind == "button"
                && item.state == "secondary"
                && items.iter().any(|e| e.text == "プロデュースアイドル変更")
                && items
                    .iter()
                    .any(|e| e.text == "切り替える" && e.state == "primary")
        }
        "emptyrentalslot" => {
            item.kind == "icon"
                && unique(items, label)
                && setup_step(items, "step2_support")
                && matches!(
                    guard::detect_setup_preset_counter(&guard::prepare_items(items).0),
                    Some((20, 20, _))
                )
        }
        _ if matches!(label, "EGEN" | "EGEND" | "LEGEN") => {
            primary
                && unique(items, label)
                && recognized(items, ScreenKind::ScenarioSelect)
                && items.iter().any(|e| {
                    let nt = norm_guard_text(&e.text);
                    nt.contains("LEGEND") || nt.contains("レジェンド") || nt.contains("レシェンド")
                })
        }
        _ if label.contains("LEGEND") => {
            primary
                && recognized(items, ScreenKind::ScenarioSelect)
                && label.split_once("LEGEND").is_some_and(|(prefix, suffix)| {
                    matches!(prefix, "レジエンド" | "レジェンド")
                        && suffix
                            .strip_prefix('B')
                            .is_some_and(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
                })
        }
        // Friend names are not stable labels. Require a unique adjacent PLv field
        // to the right in the same row, away from the follow controls.
        _ => {
            item.kind == "text"
                && !guard::is_confirm_label(label)
                && !guard::is_escape_label(label)
                && !guard::is_setup_modification_tap(label, "")
                && rental_picker(items)
                && items
                    .iter()
                    .filter(|e| {
                        let Some([x, y, _, h]) = e.box_xywh.filter(|b| guard::valid_box_xywh(*b))
                        else {
                            return false;
                        };
                        let Some([left, top, w, height]) = item.box_xywh else {
                            return false;
                        };
                        e.kind == "text"
                            && active(e)
                            && has_plv_token(&e.text)
                            && left + w < x
                            && y >= top
                            && y - top <= 2.0 * height.max(h)
                    })
                    .count()
                    == 1
        }
    }
}

pub(super) fn accepts(
    items: &[SceneItem],
    item: &SceneItem,
    label: &str,
    cap: &Capability,
    consult: bool,
    catalog: Option<&screen::ScreenCatalog>,
) -> bool {
    use Capability::*;
    let has = |text: &str| {
        items
            .iter()
            .any(|e| norm_guard_text(&e.text).contains(text))
    };
    let primary = item.kind == "button" && item.state == "primary";
    let secondary = item.kind == "button" && item.state == "secondary";
    match cap {
        FinishMemory => memory(items, item, label),
        NavigateSetup => navigation(items, item, label),
        StartProduce => setup_step(items, "step4_confirm")
            && (item.kind == "text" && label == "プロデュース開始" ||
                primary && label.strip_prefix("プロデュース開始").and_then(|s| s.split_once('→'))
                    .is_some_and(|(a,b)| matches!((a.parse::<u32>(),b.parse::<u32>()), (Ok(from),Ok(to)) if from > to))),
        AdvanceRanking => is_verified_ranking_next(items, item, label),
        AdvanceResult => item.kind == "text" && label == "TAPで次" && has("最終プロデュース評価"),
        AdvanceDialogue => matches!(label,"立SKIP" | "KIP" | "SKIF") && item.kind == "text"
            && has("早送り") && has("AUTO") && recognized(items, ScreenKind::EventChoice)
            && screen::parse_event_choices(items).choices.is_empty(),
        ExitVisit => consult && secondary && label == "×終了",
        Cancel => consult && secondary && label == "一覧に戻る" && has("特別指導") && has("カスタマイズメニュー"),
        SkipOffer => item.kind == "text" && label == "受け取らない" && has("Pドリンク所持上限")
            && recognized(items, ScreenKind::DrinkPick),
        ConfirmOffer => item.kind == "text" && label == "残す" && has("Pドリンク所持上限")
            && has("あと0個選択") && has("保持しておくドリンクを選んでください") && recognized(items, ScreenKind::DrinkPick),
        SelectSchedule => item.kind == "text" && lesson_stat(label).is_some() && recognized(items, ScreenKind::WeekSchedule),
        AdvanceReward => match label {
            "支給ボックス" => item.kind == "icon" && unique(items, label) && (has("活動支給") || has("差し入れ"))
                && recognized(items, ScreenKind::PopupReward),
            "メモリー効果" => primary && unique(items, label) && recognized(items, ScreenKind::PopupReward)
                && items.iter().any(|e| e.kind == "button" && active(e) && e.centre()[1] > item.centre()[1]),
            "決定" => primary && unique(items, label) && has("レジェンドスキルカード獲得確認")
                && has("獲得しますか") && has("キャンセル") && recognized(items, ScreenKind::SetupModal),
            _ => !guard::is_confirm_label(label) && !guard::is_escape_label(label)
                && catalog.is_some_and(|c| screen::reward_banner(items, item, c)),
        },
        _ => false,
    }
}

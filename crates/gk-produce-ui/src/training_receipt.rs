//! A quoted transition is an expectation, never proof that an edit succeeded.
//! The desktop controller separately binds the campaign, tile, previous receipt,
//! before/after frames and a single-use execution token.
use std::collections::HashSet;

use crate::guard::{ElementInput, SceneItem, norm_guard_text as norm};
use crate::ocr_norm::{
    collapse_double_plus, fold_jp_ocr, is_jp_char, norm_ocr, strip_icon_glyphs,
};
use gk_produce::sim::{CustomCardEntry, CustomCatalog};
use serde::Deserialize;

/// Suffix of the `特別指導` customization completion popup message.
pub const TRAINING_SUCCESS_SUFFIX: &str = "をカスタマイズしました";

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrainingDebit {
    pub name: String,
    pub card_id: String,
    pub previous: Vec<usize>,
    pub option: String,
    pub next: Vec<usize>,
    pub cost: i32,
    pub balance: i32,
    /// Independent controller evidence for a retained preview on this same paid copy.
    #[serde(default)]
    pub automatic_preview: bool,
    /// Normalized measured bounds of the digit on the current, verified result tile.
    #[serde(default)]
    pub zero_tile: Option<[f32; 4]>,
}

impl TrainingDebit {
    fn expected<'a>(&self, catalog: &'a CustomCatalog, reason: &str) -> Option<&'a [String]> {
        let entry = catalog.get(&self.name)?;
        let total = self
            .next
            .iter()
            .try_fold(0usize, |n, &v| n.checked_add(v))?;
        if self.name.strip_suffix('+')?.is_empty()
            || entry.upgrade != 1
            || entry.id.is_empty()
            || self.card_id != entry.id
            || self.cost <= 0
            || self.balance < self.cost
            || self.previous.len() != entry.options.len()
            || self.next.len() != entry.options.len()
            || total == 0
            || total > entry.max
        {
            return None;
        }
        let mut matching = entry
            .options
            .iter()
            .enumerate()
            .filter(|(_, op)| op.label == self.option);
        let (index, option) = matching.next()?;
        let level = self.previous[index];
        if self.automatic_preview && level == 0 {
            return None;
        }
        if matching.next().is_some()
            || option.label.is_empty()
            || option.points.get(level) != Some(&self.cost)
            || option.grow.get(level)?.is_empty()
            || self.next.iter().enumerate().any(|(i, &v)| {
                entry.options[i].points.len() < v
                    || self.previous[i].checked_add(usize::from(i == index)) != Some(v)
            })
        {
            return None;
        }
        let levels = self
            .next
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(",");
        if reason
            != format!(
                "confirm verified training at {}P {} {} {}",
                self.cost, self.name, self.option, levels
            )
        {
            return None;
        }
        let variant = |picks: &[usize]| {
            let mut matches = entry.variants.iter().filter(|v| v.picks == picks);
            let result = matches.next()?;
            matches.next().is_none().then_some(result)
        };
        let next_var = variant(&self.next)?;
        let prev = if total == 1 {
            &entry.lines
        } else {
            &variant(&self.previous)?.lines
        };
        let lines = &next_var.lines;
        // Cost-only or flag-only transitions require separate proof of those
        // fields. Identical rendered lines cannot establish the new levels.
        if lines.is_empty()
            || lines == prev
            || lines == &entry.lines
            || lines.iter().any(|s| norm(s).is_empty())
            || entry.variants.iter().any(|v| {
                v.picks != self.next
                    && &v.lines == lines
                    && (v.picks[index] != self.next[index]
                        || v.picks.iter().sum::<usize>() == total
                        || (v.stamina == next_var.stamina
                            && v.force_stamina == next_var.force_stamina
                            && v.cost == next_var.cost
                            && v.flags == next_var.flags))
            })
        {
            return None;
        }
        Some(lines)
    }
}

fn aligned(a: &SceneItem, b: &SceneItem) -> bool {
    (a.centre()[1] - b.centre()[1]).abs() < f64::from(a.box_or_default()[3]) / 2.0
}

fn is_kana(c: char) -> bool {
    ('\u{3040}'..='\u{30ff}').contains(&c)
}

/// Match an in-tile multi-hit card artwork stat badge such as `40×2` (or `40x2` / `40X2`).
/// Strictly requires `<1..=3 digits><×|x|X><1..=2 digits>` with non-zero base (`>= 1`)
/// and multiplier `>= 2`, with no leading zeros.
fn is_tile_multiplier_badge(s: &str) -> bool {
    let Some((lhs, rhs)) = s
        .split_once('×')
        .or_else(|| s.split_once('x'))
        .or_else(|| s.split_once('X'))
    else {
        return false;
    };
    if lhs.is_empty()
        || lhs.len() > 3
        || rhs.is_empty()
        || rhs.len() > 2
        || lhs.starts_with('0')
        || rhs.starts_with('0')
        || !lhs.bytes().all(|b| b.is_ascii_digit())
        || !rhs.bytes().all(|b| b.is_ascii_digit())
    {
        return false;
    }
    matches!(lhs.parse::<u32>(), Ok(a) if a >= 1)
        && matches!(rhs.parse::<u32>(), Ok(b) if b >= 2)
}

/// Match the split multiplier suffix of an in-tile multi-hit card artwork stat badge
/// (e.g. `×2`, `x2`, `X2`) when OCR splits `40×2` into `"40"` and `"×2"`.
/// Strictly requires `<×|x|X><1..=2 digits>` with multiplier `>= 2` and no leading zeros.
fn is_tile_multiplier_suffix(s: &str) -> bool {
    let Some(rhs) = s
        .strip_prefix('×')
        .or_else(|| s.strip_prefix('x'))
        .or_else(|| s.strip_prefix('X'))
    else {
        return false;
    };
    !rhs.is_empty()
        && rhs.len() <= 2
        && !rhs.starts_with('0')
        && rhs.bytes().all(|b| b.is_ascii_digit())
        && matches!(rhs.parse::<u32>(), Ok(b) if b >= 2)
}

/// Fold classic single-character digit OCR confusables (`S→5`, `O→0`, `I/l→1`, `B→8`)
/// for a blurred top-HUD P-balance token. Rejects single-character pure letters
/// (e.g. `"P"`, `"S"`, `"M"`) and multi-character leading zeros (e.g. `"OO"`, `"O5"`),
/// while allowing 2+ char blurred numbers such as `"SO"` → `50`.
pub fn fold_blurred_hud_digits(s: &str) -> Option<i32> {
    if s.is_empty()
        || !s.is_ascii()
        || (s.len() < 2 && !s.bytes().any(|b| b.is_ascii_digit()))
    {
        return None;
    }
    let mut buf = String::with_capacity(s.len());
    for b in s.bytes() {
        let ch = match b {
            b'0'..=b'9' => b as char,
            b'S' => '5',
            b'O' => '0',
            b'I' | b'l' => '1',
            b'B' => '8',
            _ => return None,
        };
        buf.push(ch);
    }
    if buf.len() >= 2 && buf.starts_with('0') {
        return None;
    }
    buf.parse::<i32>().ok().filter(|&n| n >= 0)
}

fn zero_cost_resource(line: &str) -> Option<&'static str> {
    match line {
        "好調消費0ターン" => Some("ExamParameterBuff"),
        "好印象消費0" => Some("ExamReview"),
        "やる気消費0" => Some("ExamCardPlayAggressive"),
        "全力値消費0" => Some("ExamFullPowerPoint"),
        "絶好調消費0" => Some("ExamParameterBuffMultiplePerTurn"),
        _ => None,
    }
}

fn matches_positive_cost_line(before: &str, after_zero: &str) -> bool {
    let Some((prefix, suffix)) = after_zero.split_once("消費0") else {
        return false;
    };
    let Some(rest) = before
        .strip_prefix(prefix)
        .and_then(|s| s.strip_prefix("消費"))
    else {
        return false;
    };
    let Some(digits) = rest.strip_suffix(suffix) else {
        return false;
    };
    !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) && !digits.starts_with('0')
}

/// Match every nondecorative element against the quoted transaction. The sole
/// action is the enabled control next to Cancel, never the price description.
pub(crate) fn verified(
    items: &[SceneItem],
    reason: &str,
    catalog: &CustomCatalog,
    quote: &TrainingDebit,
) -> bool {
    let Some(lines) = quote.expected(catalog, reason) else {
        return false;
    };
    let entry = catalog.get(&quote.name).unwrap();
    let variant = entry
        .variants
        .iter()
        .find(|v| v.picks == quote.next)
        .unwrap();
    let prior = entry.variants.iter().find(|v| v.picks == quote.previous);
    let prior_flags = prior.map_or(&entry.flags, |v| &v.flags);
    let mut visible = lines;
    if quote.zero_tile.is_some() {
        let before = prior.map_or(entry.lines.as_slice(), |v| v.lines.as_slice());
        let Some(first_after) = lines.first().map(String::as_str) else {
            return false;
        };
        let Some(expected_res) = zero_cost_resource(first_after) else {
            return false;
        };
        let Some(first_before) = before.first().map(String::as_str) else {
            return false;
        };
        if !matches_positive_cost_line(first_before, first_after)
            || before[1..] != lines[1..]
            || lines.len() < 2
            || !matches!(&variant.cost, Some((res, 0)) if res == expected_res)
            || quote.automatic_preview
        {
            return false;
        }
        visible = &lines[1..];
    }
    let debit = format!("-{}", quote.cost);
    let debit_p = format!("{debit}P");
    let blurred_debit = format!("*{}", quote.cost);
    let blurred_debit_p = format!("{blurred_debit}P");
    let title = norm(&quote.name);
    let Some(base) = title.strip_suffix('+') else {
        return false;
    };
    let option = norm(&quote.option);
    let option_candidates: Vec<String> = entry
        .options
        .iter()
        .map(|op| norm(&op.label))
        .filter(|lbl| !lbl.is_empty())
        .collect();
    let option_matches = |candidate: &str| -> bool {
        tokubetsu_match_option_label(candidate, &option_candidates)
            .is_some_and(|matched| norm(&matched) == option)
    };
    let required = [
        ("button", "カスタマイズ実行確認"),
        ("text", "Pポイントを消費して以下のカスタマイズを実行します"),
        ("text", "実行後"),
        ("text", title.as_str()),
        ("tile", base),
        ("button", "→"),
        ("button", "キャンセル"),
        ("button", "実行する"),
    ];
    let total_picks: usize = quote.next.iter().sum();
    let total_picks_text = total_picks.to_string();
    let mut fields = required.map(|_| None);
    let mut option_buttons = Vec::new();
    let mut nums = Vec::new();
    let mut effects = Vec::new();
    let mut inline_effect_buttons = Vec::new();
    let mut preview_icons = Vec::new();
    let mut tile_custom_count_icon = None;
    let mut drink_tiles = Vec::new();
    let mut p_glyphs = Vec::new();
    let mut projection = None;
    let mut projection_has_p = false;
    let mut glyph = None;
    let mut unique = None;
    let mut once = None;
    let mut focus_icon = None;
    for item in items {
        let Some([x, y, w, h]) = item.box_xywh else {
            return false;
        };
        if ![x, y, w, h].iter().all(|v| v.is_finite())
            || x < 0.0
            || y < 0.0
            || w <= 0.0
            || h <= 0.0
            || x + w > 1.001
            || y + h > 1.001
        {
            return false;
        }
        let mut text = norm(&item.text);
        if item.kind == "button"
            && matches!(
                text.as_str(),
                "Xキャンセル" | "メキャンセル" | "×キャンセル"
            )
        {
            text = "キャンセル".into();
        }
        if let Some(i) = required.iter().position(|&(kind, label)| {
            (if kind == "tile" {
                text == base || text == title
            } else {
                label == text
            }) && (kind != "tile" || item.tile_class != "drink")
                && kind == item.kind
        }) {
            if fields[i].replace(item).is_some() {
                return false;
            }
            continue;
        }
        if item.kind == "button" && option_matches(&text) {
            option_buttons.push(item);
            continue;
        }
        match (item.kind.as_str(), text.as_str()) {
            ("text" | "button", label)
                if (label == debit
                    || label == debit_p
                    || label == blurred_debit
                    || label == blurred_debit_p)
                    && projection.is_none() =>
            {
                projection_has_p = label == debit_p || label == blurred_debit_p;
                projection = Some(item);
            }
            ("tile", _) if item.tile_class == "drink" => drink_tiles.push(item),
            ("text" | "button", "P") if p_glyphs.len() < 2 => p_glyphs.push(item),
            ("text", "重複不可") if unique.is_none() => unique = Some(item),
            ("text", "レッスン中1回") if once.is_none() => once = Some(item),
            ("text", "M") if focus_icon.is_none() => focus_icon = Some(item),
            ("text", "M") => return false,
            ("text", "0") if quote.zero_tile.is_some() && glyph.is_none() => glyph = Some(item),
            ("badge", "")
            | (
                "text" | "button",
                "↓"
                | "次回以降表示しない"
                | "「メニュー>設定」からいつでも変更できます。"
                | "「メニュ>設定」からいつでも変更できます。"
                | "「メ二ュ>設定」からいつでも変更できます。",
            ) => (),
            ("text" | "button", s)
                if s.split_once('/')
                    .is_some_and(|(a, b)| a.parse::<u32>().is_ok() && b.parse::<u32>().is_ok()) =>
            {
                ()
            }
            ("text" | "button", s) if !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) => {
                let Ok(n) = s.parse::<i32>() else {
                    return false;
                };
                nums.push((item, n));
            }
            ("icon", s)
                if item.state.is_empty()
                    && s == total_picks_text
                    && tile_custom_count_icon.is_none() =>
            {
                tile_custom_count_icon = Some(item);
            }
            ("icon", s)
                if !s.chars().any(|c| {
                    c.is_ascii_alphanumeric()
                        || matches!(c, '+' | '-' | '−' | '%')
                        || is_jp_char(c)
                }) =>
            {
                preview_icons.push(item);
            }
            ("button", s) if s.chars().count() == 1 && s.chars().all(is_kana) => {
                inline_effect_buttons.push((item, text));
            }
            ("text", s) if !s.is_empty() => effects.push((item, text)),
            _ => return false,
        }
    }
    let [
        Some(header),
        Some(payment),
        Some(result),
        Some(title),
        Some(tile),
        arrow_field,
        Some(cancel),
        Some(confirm),
    ] = fields
    else {
        return false;
    };
    // Fold classic digit OCR confusables (`S→5`, `O→0`, `I/l→1`, `B→8`) ONLY for
    // a blurred top-center HUD balance token strictly above `header` (`0.28..=0.72`).
    // Single pure letters (`"S"`, `"O"`, `"M"`), leading zeros (`"OO"`, `"O5"`), and
    // non-numeric garbage (`"3?0"`) stay in `effects` and are rejected.
    let header_top = header.box_or_default()[1];
    let mut remaining_effects = Vec::with_capacity(effects.len());
    for (item, text) in effects {
        let [_, y, _, h] = item.box_or_default();
        if y + h < header_top && (0.28..=0.72).contains(&item.centre()[0]) {
            if let Some(val) = fold_blurred_hud_digits(&text) {
                nums.push((item, val));
                continue;
            }
        }
        remaining_effects.push((item, text));
    }
    effects = remaining_effects;
    let (mut opt_frags, rest): (Vec<_>, Vec<_>) = effects.into_iter().partition(|(item, _)| {
        let cy = item.centre()[1];
        cy > payment.centre()[1] && cy < result.centre()[1]
    });
    effects = rest;
    let (opt_x0, opt_x1, opt_top_cy, opt_bot_cy) = if !option_buttons.is_empty() {
        if option_buttons.len() != 1 || !opt_frags.is_empty() {
            return false;
        }
        let opt = option_buttons[0];
        let [ox, _, ow, _] = opt.box_or_default();
        let cy = opt.centre()[1];
        (ox, ox + ow, cy, cy)
    } else if opt_frags.len() == 1 {
        if !option_matches(&opt_frags[0].1) {
            return false;
        }
        let opt = opt_frags[0].0;
        let [ox, _, ow, _] = opt.box_or_default();
        let cy = opt.centre()[1];
        (ox, ox + ow, cy, cy)
    } else {
        if !(2..=3).contains(&opt_frags.len()) {
            return false;
        }
        opt_frags.sort_by(|a, b| {
            a.0.centre()[1]
                .total_cmp(&b.0.centre()[1])
                .then_with(|| a.0.centre()[0].total_cmp(&b.0.centre()[0]))
        });
        let first_cx = opt_frags[0].0.centre()[0];
        if !opt_frags
            .iter()
            .all(|(item, _)| (item.centre()[0] - first_cx).abs() < 0.25)
            || !opt_frags.windows(2).all(|pair| {
                let dy = pair[1].0.centre()[1] - pair[0].0.centre()[1];
                let line_h = f64::from(pair[0].0.box_or_default()[3])
                    .max(f64::from(pair[1].0.box_or_default()[3]));
                dy >= 0.0 && dy <= 2.2 * line_h
            })
        {
            return false;
        }
        let joined_option: String = opt_frags.iter().map(|(_, t)| t.as_str()).collect();
        if !option_matches(&joined_option) {
            return false;
        }
        let ux0 = opt_frags
            .iter()
            .map(|(it, _)| it.box_or_default()[0])
            .fold(f32::INFINITY, f32::min);
        let ux1 = opt_frags
            .iter()
            .map(|(it, _)| {
                let b = it.box_or_default();
                b[0] + b[2]
            })
            .fold(f32::NEG_INFINITY, f32::max);
        (
            ux0,
            ux1,
            opt_frags[0].0.centre()[1],
            opt_frags.last().unwrap().0.centre()[1],
        )
    };
    // Filter card-artwork stat badges anchored inside the upper half (or overlapping
    // the top-left corner) of the card tile, plus at most one non-zero bottom-right
    // card cost glyph that strictly matches `variant`'s stamina/resource cost (when
    // `quote.zero_tile` is not in use).
    let [tx, ty, tw, th] = tile.box_or_default();
    let in_tile_stat_badge = |item: &SceneItem| {
        if item.kind != "text" || item.text == "0" {
            return false;
        }
        let [x, y, w, h] = item.box_or_default();
        let inside = x >= tx
            && x + w <= tx + tw
            && y >= ty
            && y + h <= ty + th * 0.60
            && w < tw * 0.30
            && h < th * 0.30;
        let top_left_corner = x >= tx - tw * 0.15
            && x < tx + tw * 0.20
            && x + w <= tx + tw * 0.65
            && x + w > tx
            && y >= ty - th * 0.12
            && y + h > ty
            && y + h <= ty + th * 0.60
            && w < tw * 0.55
            && h < th * 0.45;
        inside || top_left_corner
    };
    let matches_variant_cost = |n: i32| {
        n > 0
            && (variant.stamina == Some(n)
                || variant.force_stamina == Some(n)
                || matches!(&variant.cost, Some((_, c)) if *c == n))
    };
    let mut tile_cost_glyph_seen = false;
    let mut in_tile_cost_badge = |item: &SceneItem, n: i32| {
        if tile_cost_glyph_seen
            || quote.zero_tile.is_some()
            || item.kind != "text"
            || !matches_variant_cost(n)
        {
            return false;
        }
        let [x, y, w, h] = item.box_or_default();
        let in_cost_corner = x > tx + tw * 0.65
            && y > ty + th * 0.65
            && x + w <= tx + tw
            && y + h <= ty + th
            && (0.04..0.25).contains(&(w / tw))
            && (0.06..0.28).contains(&(h / th));
        if in_cost_corner {
            tile_cost_glyph_seen = true;
            true
        } else {
            false
        }
    };
    // Filter at most one multi-hit card-artwork stat badge anchored inside the upper
    // portion of the card tile (never in the lower-right cost corner or outside the
    // tile): either a combined token (e.g. `40×2`) in the upper-left corner, or a
    // split multiplier suffix (e.g. `×2`) sitting directly right of an in-tile
    // numeric stat badge (`40`) on the same baseline.
    let mut tile_multiplier_badge_seen = false;
    let mut in_tile_multiplier_badge = |item: &SceneItem, text: &str| {
        if tile_multiplier_badge_seen || item.kind != "text" || !item.state.is_empty() {
            return false;
        }
        let [x, y, w, h] = item.box_or_default();
        let matched = if is_tile_multiplier_badge(text) {
            x >= tx - tw * 0.15
                && x < tx + tw * 0.20
                && x + w <= tx + tw * 0.75
                && x + w > tx
                && y >= ty - th * 0.12
                && y + h > ty
                && y + h <= ty + th * 0.60
                && w < tw * 0.75
                && h < th * 0.45
        } else if is_tile_multiplier_suffix(text) {
            x >= tx
                && x + w <= tx + tw * 0.80
                && y >= ty - th * 0.12
                && y + h > ty
                && y + h <= ty + th * 0.60
                && w < tw * 0.55
                && h < th * 0.45
                && nums.iter().any(|&(num_item, n)| {
                    if n < 1 || !in_tile_stat_badge(num_item) {
                        return false;
                    }
                    let [nx, _, nw, _] = num_item.box_or_default();
                    aligned(num_item, item)
                        && num_item.centre()[0] < item.centre()[0]
                        && x <= nx + nw + tw * 0.20
                })
        } else {
            false
        };
        if matched {
            tile_multiplier_badge_seen = true;
            true
        } else {
            false
        }
    };
    effects.retain(|(item, text)| !in_tile_multiplier_badge(item, text));
    // Locate the transaction row by its arrow, or by two horizontally adjacent
    // same-row numeric buttons when OCR drops the thin `→` glyph.
    let filtered_nums: Vec<_> = nums
        .into_iter()
        .filter(|&(item, n)| !in_tile_stat_badge(item) && !in_tile_cost_badge(item, n))
        .collect();
    let (mut balances, mut other): (Vec<_>, Vec<_>) = if let Some(arrow) = arrow_field {
        filtered_nums
            .into_iter()
            .partition(|(item, _)| aligned(arrow, item))
    } else {
        filtered_nums.into_iter().partition(|(item, _)| {
            let cy = item.centre()[1];
            item.kind == "button" && cy > title.centre()[1] && cy < confirm.centre()[1]
        })
    };
    balances.sort_by(|a, b| a.0.centre()[0].total_cmp(&b.0.centre()[0]));
    other.sort_by(|a, b| a.0.centre()[1].total_cmp(&b.0.centre()[1]));
    let (hud_opt, fee, cost) = match other[..] {
        [(hud, hud_val), (fee, cost)] => {
            // The dimmed/blurred top HUD balance behind the modal can misread digits
            // under Unity's modal backdrop blur (e.g. `133` -> `153`) just as it can
            // drop completely in 1x OCR; the unblurred foreground modal still proves
            // `cost == quote.cost`, `from == quote.balance`, and `from - to == cost`.
            let [_, hy, _, hh] = hud.box_or_default();
            let hud_norm = norm(&hud.text);
            let leading_zero = hud_norm.len() >= 2 && hud_norm.starts_with('0');
            let in_blurred_hud_band = hud.kind == "text"
                && !leading_zero
                && hy + hh < header_top
                && (0.28..=0.72).contains(&hud.centre()[0]);
            if hud_val != quote.balance && !in_blurred_hud_band {
                return false;
            }
            (Some(hud), fee, cost)
        }
        // The dimmed/blurred top HUD balance behind the modal can drop completely in 1x OCR;
        // the unblurred modal still proves cost, from == quote.balance, and from - to == cost.
        [(fee, cost)] if fee.centre()[1] > payment.centre()[1] => (None, fee, cost),
        _ => return false,
    };
    let [(before, from), (after, to)] = balances[..] else {
        return false;
    };
    let (row_top, row_cy, arrow_geometry_ok) = if let Some(arrow) = arrow_field {
        let ok = aligned(arrow, before)
            && aligned(arrow, after)
            && before.centre()[0] < arrow.centre()[0]
            && arrow.centre()[0] < after.centre()[0];
        (arrow.box_or_default()[1], arrow.centre()[1], ok)
    } else {
        let [bx, by, bw, bh] = before.box_or_default();
        let [ax, ay, _, ah] = after.box_or_default();
        let gap = ax - (bx + bw);
        let ok = bx < ax
            && before.centre()[0] < after.centre()[0]
            && (by - ay).abs() <= 0.02
            && (bh - ah).abs() <= 0.02
            && (before.centre()[1] - after.centre()[1]).abs() <= 0.02
            && (-0.02..=0.02).contains(&gap);
        (by.min(ay), (before.centre()[1] + after.centre()[1]) / 2.0, ok)
    };
    // Partition `"P"` currency glyphs into at most one top-HUD glyph above `header`
    // and at most one fee-row glyph (`kind == "text"`, no state) inside the option pill
    // band `(payment.cy..result.cy)`. Any other or duplicate `"P"` rejects.
    let mut currency: Option<&SceneItem> = None;
    let mut fee_currency: Option<&SceneItem> = None;
    for p in p_glyphs {
        let [_, py, _, ph] = p.box_or_default();
        let pcy = p.centre()[1];
        if py + ph < header_top {
            if currency.replace(p).is_some() {
                return false;
            }
        } else if p.kind == "text"
            && p.state.is_empty()
            && pcy > payment.centre()[1]
            && pcy < result.centre()[1]
        {
            if fee_currency.replace(p).is_some() {
                return false;
            }
        } else {
            return false;
        }
    }
    let ordered_bot = [
        fee.centre()[1],
        result.centre()[1],
        title.centre()[1],
        row_cy,
        confirm.centre()[1],
    ];
    if !(header.centre()[1] < payment.centre()[1]
        && hud_opt.is_none_or(|hud| hud.centre()[1] < header.centre()[1])
        && payment.centre()[1] < opt_top_cy
        && opt_top_cy <= opt_bot_cy
        && opt_bot_cy < fee.centre()[1]
        && ordered_bot.windows(2).all(|p| p[0] < p[1])
        && confirm.state == "primary"
        && cancel.state == "secondary"
        && currency.is_none_or(|p| {
            let [x, y, w, h] = p.box_or_default();
            if let Some(hud) = hud_opt {
                if aligned(hud, p) && p.centre()[0] < hud.centre()[0] {
                    return true;
                }
                // A segmented HUD background can group the P glyph with the HP row.
                // It must sit between the signed projection and the actual balance.
                !projection_has_p
                    && projection.is_some_and(|fee| {
                        let [fx, _, fw, _] = fee.box_or_default();
                        (fx + fw - x).abs() < w * 0.1 && aligned(fee, p)
                    }) && x + w < hud.box_or_default()[0]
                    && w < hud.box_or_default()[2]
                    && (f64::from(y)..=f64::from(y + h)).contains(&hud.centre()[1])
                    && y + h < header.box_or_default()[1]
            } else {
                // When the blurred HUD balance next to `P` was dropped by OCR, `P` must still
                // sit in the top-center HUD band strictly above the modal header.
                y + h < header.box_or_default()[1]
                    && (0.28..=0.72).contains(&p.centre()[0])
                    && w < 0.10
                    && h < 0.08
            }
        })
        && fee_currency.is_none_or(|p| {
            let [px, _, pw, ph] = p.box_or_default();
            let gap = fee.box_or_default()[0] - (px + pw);
            aligned(fee, p)
                && p.centre()[0] < fee.centre()[0]
                && (0.0..=0.10).contains(&gap)
                && (f64::from(opt_x0) - 0.10..=f64::from(opt_x1)).contains(&p.centre()[0])
                && pw < 0.10
                && ph < 0.08
        })
        && cancel.centre()[0] < confirm.centre()[0]
        && aligned(confirm, cancel)
        && arrow_geometry_ok
        && projection.is_none_or(|p| p.centre()[1] < header.centre()[1])
        && tile.centre()[0] < title.centre()[0]
        && tile.centre()[1] > result.centre()[1]
        && tile.centre()[1] < row_cy
        && (f64::from(opt_x0)..=f64::from(opt_x1)).contains(&fee.centre()[0])
        && from == quote.balance
        && cost == quote.cost
        && from.checked_sub(to) == Some(cost)
        && drink_tiles.len() <= 3
        && drink_tiles.iter().all(|d| {
            let [_, dy, _, dh] = d.box_or_default();
            dy >= confirm.box_or_default()[1]
                && d.centre()[1] > confirm.centre()[1]
                && dh < tile.box_or_default()[3]
        }))
    {
        return false;
    }

    if let Some([x, y, w, h]) = quote.zero_tile {
        let [tx, ty, tw, th] = tile.box_or_default();
        if !(x > tx + tw * 0.65
            && y > ty + th * 0.65
            && x + w <= tx + tw
            && y + h <= ty + th
            && (0.04..0.25).contains(&(w / tw))
            && (0.06..0.28).contains(&(h / th)))
        {
            return false;
        }
        if let Some(read) = glyph {
            let [cx, cy] = read.centre().map(|c| c as f32);
            if !(x <= cx && cx <= x + w && y <= cy && cy <= y + h) {
                return false;
            }
        }
    }
    let last_y = effects
        .iter()
        .map(|(item, _)| item.centre()[1])
        .fold(title.centre()[1], f64::max);
    for (label, tag) in [(unique, "unique"), (once, "once")] {
        if let Some(el) = label {
            if !prior_flags.iter().any(|f| f == tag)
                || !variant.flags.iter().any(|f| f == tag)
                || el.centre()[0] <= f64::from(tile.box_or_default()[0] + tile.box_or_default()[2])
                || el.centre()[1] <= last_y
                || el.centre()[1] >= row_cy
            {
                return false;
            }
        } else if quote.zero_tile.is_some() && variant.flags.iter().any(|f| f == tag) {
            return false;
        }
    }
    if let Some(icon) = focus_icon {
        let [ix, _, iw, ih] = icon.box_or_default();
        if iw >= tile.box_or_default()[2] * 0.30
            || ih >= tile.box_or_default()[3] * 0.25
            || ix < tile.box_or_default()[0] + tile.box_or_default()[2]
            || effects
                .iter()
                .filter(|(item, text)| {
                    text.starts_with("集中+")
                        && aligned(item, icon)
                        && icon.centre()[0] < item.centre()[0]
                        && (item.box_or_default()[0] - (ix + iw)).abs() < iw
                })
                .count()
                != 1
        {
            return false;
        }
    }
    if let Some(icon) = tile_custom_count_icon {
        let [ix, iy, iw, ih] = icon.box_or_default();
        if ix < tx
            || ix + iw > tx + tw
            || iy < ty
            || iy + ih > ty + th
            || iw >= tw * 0.65
            || ih >= th * 0.70
        {
            return false;
        }
    }
    if preview_icons.iter().any(|icon| {
        let [ix, iy, iw, ih] = icon.box_or_default();
        ix < tx + tw
            || iw >= tw * 0.65
            || iy < title.box_or_default()[1]
            || iy + ih > row_top
    }) {
        return false;
    }
    let expected_norm: Vec<String> = visible.iter().map(|line| norm(line)).collect();
    if !inline_effect_buttons.is_empty() {
        let [_, _, confirm_w, confirm_h] = confirm.box_or_default();
        let base_effects_len = effects.len();
        let mut matched_btn_peers: HashSet<usize> = HashSet::new();
        for (btn, ch_text) in inline_effect_buttons {
            let [bx, by, bw, bh] = btn.box_or_default();
            let [bcx, bcy] = btn.centre();
            if bx <= tx + tw
                || bcy <= title.centre()[1]
                || bcy >= row_cy
                || by + bh > row_top
                || bw >= tw * 0.50
                || bh >= th * 0.45
                || bw >= confirm_w * 0.40
                || bh >= confirm_h * 0.65
            {
                return false;
            }
            // A tiny single-kana button aligned right of an effect line inside the card
            // preview is an inline stat-icon + wrap-tail kana (e.g. `[やる気icon] や` in
            // `好印象が3以上の場合、やる気+3`) misclassified as a button by perception.
            let Some((peer_idx, (peer, peer_text))) = effects[..base_effects_len]
                .iter()
                .enumerate()
                .filter(|(_, (item, _))| aligned(item, btn) && item.centre()[0] < bcx)
                .max_by(|(_, (a, _)), (_, (b, _))| a.centre()[0].total_cmp(&b.centre()[0]))
            else {
                return false;
            };
            let [px, _, pw, _] = peer.box_or_default();
            let gap = bx - (px + pw);
            if !(-0.02..=tw * 0.60).contains(&gap) || !matched_btn_peers.insert(peer_idx) {
                return false;
            }
            let combined = format!("{peer_text}{ch_text}");
            if expected_norm.iter().any(|eff| eff.starts_with(&combined)) {
                effects.push((btn, ch_text));
            } else if expected_norm
                .iter()
                .any(|eff| eff == peer_text && eff.contains(ch_text.as_str()))
            {
                // Already merged into the complete catalogued effect line by `receipt_lines`.
            } else {
                return false;
            }
        }
    }
    effects.sort_by(|a, b| a.0.centre()[1].total_cmp(&b.0.centre()[1]));
    let mut rows: Vec<Vec<(&SceneItem, String)>> = Vec::new();
    for (item, text) in effects {
        let [x, y] = item.centre();
        if x <= f64::from(tile.box_or_default()[0] + tile.box_or_default()[2])
            || y <= title.centre()[1]
            || y >= row_cy
        {
            return false;
        }
        if !rows.last().is_some_and(|row| aligned(row[0].0, item)) {
            rows.push(Vec::new());
        }
        rows.last_mut().unwrap().push((item, text));
    }
    if rows.len() < visible.len() {
        return false;
    }
    let mut row_texts: Vec<String> = Vec::with_capacity(rows.len());
    let mut row_cy: Vec<f64> = Vec::with_capacity(rows.len());
    let mut row_h: Vec<f64> = Vec::with_capacity(rows.len());
    for row in &mut rows {
        row.sort_by(|a, b| a.0.centre()[0].total_cmp(&b.0.centre()[0]));
        if !row
            .windows(2)
            .all(|p| p[0].0.centre()[0] < p[1].0.centre()[0])
        {
            return false;
        }
        // Drop a tiny 1-char OCR misread of an inline stat pictogram (e.g. `に` from the
        // thumbs-up diamond) sitting directly left of a catalogued effect line on the same
        // visual baseline.
        if row.len() >= 2 {
            let (first_item, first_text) = &row[0];
            let (peer_item, peer_text) = &row[1];
            let [fx, _, fw, fh] = first_item.box_or_default();
            let gap = peer_item.box_or_default()[0] - (fx + fw);
            let combined_prefix = format!("{first_text}{peer_text}");
            if first_text.chars().count() == 1
                && !matches!(first_text.as_str(), "+" | "-" | "−" | "0")
                && fw < 0.48 * tw
                && fh < 0.48 * th
                && (-0.35 * fw..=1.2 * fw).contains(&gap)
                && peer_text.chars().count() >= 2
                && expected_norm
                    .iter()
                    .any(|eff| eff == peer_text || eff.starts_with(peer_text.as_str()))
                && !expected_norm
                    .iter()
                    .any(|eff| eff.starts_with(&combined_prefix))
            {
                row.remove(0);
            }
        }
        row_texts.push(row.iter().map(|(_, t)| t.as_str()).collect());
        let cy = row.iter().map(|(it, _)| it.centre()[1]).sum::<f64>() / (row.len() as f64);
        let max_h = row
            .iter()
            .map(|(it, _)| f64::from(it.box_or_default()[3]))
            .fold(0.0f64, f64::max);
        row_cy.push(cy);
        row_h.push(max_h);
    }
    if row_texts.len() == expected_norm.len() {
        return row_texts == expected_norm;
    }
    fn wrapped_line_matches(parts: &[String], expected: &str) -> bool {
        let joined: String = parts.iter().map(String::as_str).collect();
        if joined == expected {
            return true;
        }
        if parts.len() < 2 || expected.chars().count() < 6 {
            return false;
        }
        // Allow a single non-digit Japanese kana dropped at an inline-icon line wrap
        // (e.g. `好印象が3以上の場合、` + `る気+3` for `好印象が3以上の場合、やる気+3`).
        // All digits, signs, ASCII, and kanji must still match verbatim.
        for split in 1..parts.len() {
            let prefix: String = parts[..split].iter().map(String::as_str).collect();
            let suffix: String = parts[split..].iter().map(String::as_str).collect();
            if let Some(gap) = expected
                .strip_prefix(&prefix)
                .and_then(|rest| rest.strip_suffix(&suffix))
            {
                let mut chars = gap.chars();
                if chars.next().is_some_and(is_kana) && chars.next().is_none() {
                    return true;
                }
            }
        }
        false
    }
    fn wrapped_prefix_plausible(parts: &[String], expected: &str) -> bool {
        let joined: String = parts.iter().map(String::as_str).collect();
        if expected.starts_with(&joined) {
            return true;
        }
        if parts.len() < 2 {
            return false;
        }
        for split in 1..parts.len() {
            let prefix: String = parts[..split].iter().map(String::as_str).collect();
            let suffix: String = parts[split..].iter().map(String::as_str).collect();
            if let Some(rest) = expected.strip_prefix(&prefix) {
                let mut chars = rest.chars();
                if chars.next().is_some_and(is_kana) && chars.as_str().starts_with(&suffix) {
                    return true;
                }
            }
        }
        false
    }
    fn match_wrapped(
        row_idx: usize,
        vis_idx: usize,
        row_texts: &[String],
        row_cy: &[f64],
        row_h: &[f64],
        expected: &[String],
    ) -> bool {
        if row_idx == row_texts.len() && vis_idx == expected.len() {
            return true;
        }
        if row_idx >= row_texts.len() || vis_idx >= expected.len() {
            return false;
        }
        let max_span = (row_texts.len() - row_idx).min(3);
        for span in 1..=max_span {
            let cur = row_idx + span - 1;
            if span > 1 {
                let gap = row_cy[cur] - row_cy[cur - 1];
                let line_h = row_h[cur - 1].max(row_h[cur]);
                if gap <= 0.0 || gap > 2.2 * line_h {
                    break;
                }
            }
            let slice = &row_texts[row_idx..row_idx + span];
            if wrapped_line_matches(slice, &expected[vis_idx])
                && match_wrapped(
                    row_idx + span,
                    vis_idx + 1,
                    row_texts,
                    row_cy,
                    row_h,
                    expected,
                )
            {
                return true;
            }
            if !wrapped_prefix_plausible(slice, &expected[vis_idx]) {
                break;
            }
        }
        false
    }
    match_wrapped(0, 0, &row_texts, &row_cy, &row_h, &expected_norm)
}

// ───────────────────────────── pure 特別指導 box parsers ─────────────────────────────

fn is_cjk_kanji(c: char) -> bool {
    ('\u{4E00}'..='\u{9FFF}').contains(&c)
}

/// True when `a` and `b` differ by exactly one single-character edit (substitution,
/// insertion, or deletion) where every differing character is a CJK kanji
/// (`is_cjk_kanji`). Preserves all katakana, hiragana, digits, ASCII letters, signs
/// (`+`, `-`, `−`, `%`), and punctuation verbatim.
fn kanji_only_edit_distance_one(a: &str, b: &str) -> bool {
    let ac: Vec<char> = a.chars().collect();
    let bc: Vec<char> = b.chars().collect();
    let (la, lb) = (ac.len(), bc.len());
    if la.abs_diff(lb) > 1 {
        return false;
    }
    if la == lb {
        let mut diff_pair: Option<(char, char)> = None;
        for (&ca, &cb) in ac.iter().zip(bc.iter()) {
            if ca != cb {
                if diff_pair.is_some() {
                    return false;
                }
                diff_pair = Some((ca, cb));
            }
        }
        return matches!(diff_pair, Some((ca, cb)) if is_cjk_kanji(ca) && is_cjk_kanji(cb));
    }
    let (short, long) = if la < lb { (&ac, &bc) } else { (&bc, &ac) };
    let mut i = 0usize;
    let mut j = 0usize;
    let mut skipped: Option<char> = None;
    while i < short.len() && j < long.len() {
        if short[i] == long[j] {
            i += 1;
            j += 1;
        } else {
            if skipped.is_some() {
                return false;
            }
            skipped = Some(long[j]);
            j += 1;
        }
    }
    if skipped.is_none() {
        skipped = Some(long[long.len() - 1]);
    }
    matches!(skipped, Some(ch) if is_cjk_kanji(ch))
}

/// Resolve an OCR'd `特別指導` customization option label against a card's masterdata
/// candidate option labels.
///
/// Resolution order (all fail-closed on ambiguity):
/// 1. Unique exact normalized (`norm`) match.
/// 2. Unique `fold_jp_ocr` match (e.g. `夕`↔`タ`, dakuten/dash confusables).
/// 3. Unique 1-character CJK-kanji-only edit-distance match (`kanji_only_edit_distance_one`)
///    for folded labels of length >= 5 chars, preserving katakana, hiragana, digits,
///    ASCII letters, signs (`+`, `-`, `−`, `%`), and punctuation verbatim.
pub fn tokubetsu_match_option_label<S: AsRef<str>>(
    observed: &str,
    candidates: &[S],
) -> Option<String> {
    let obs = norm(observed);
    if obs.is_empty() {
        return None;
    }
    let mut unique: Vec<String> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for cand in candidates {
        let c = norm(cand.as_ref());
        if c.is_empty() || !seen.insert(c.clone()) {
            continue;
        }
        unique.push(c);
    }
    if unique.is_empty() {
        return None;
    }
    if let Some(exact) = unique.iter().find(|c| c.as_str() == obs) {
        return Some(exact.clone());
    }
    let obs_folded = fold_jp_ocr(&obs);
    if obs_folded.is_empty() {
        return None;
    }
    let folded_hits: Vec<&String> = unique
        .iter()
        .filter(|c| fold_jp_ocr(c) == obs_folded)
        .collect();
    if folded_hits.len() == 1 {
        return Some(folded_hits[0].clone());
    }
    if folded_hits.len() > 1 {
        return None;
    }
    if obs_folded.chars().count() < 5 {
        return None;
    }
    let edit_hits: Vec<&String> = unique
        .iter()
        .filter(|c| {
            let cf = fold_jp_ocr(c);
            cf.chars().count() >= 5 && kanji_only_edit_distance_one(&obs_folded, &cf)
        })
        .collect();
    if edit_hits.len() == 1 {
        Some(edit_hits[0].clone())
    } else {
        None
    }
}

/// Drop the price and P-coin/icon glyph from a `特別指導` option label while keeping
/// the effect text, sign, and any explicit level.
///
/// Mirrors `server/gk/agent/training.py:option_label`.
pub fn tokubetsu_option_label(text: &str) -> String {
    let cleaned = strip_icon_glyphs(text, true);
    let without_digits = cleaned.trim_end_matches(|c: char| c.is_ascii_digit());
    if without_digits.len() < cleaned.len() {
        without_digits
            .strip_suffix("ポイント")
            .unwrap_or(without_digits)
            .to_string()
    } else {
        cleaned
    }
}

fn fold_small_kana(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            'ァ' => 'ア',
            'ィ' => 'イ',
            'ゥ' => 'ウ',
            'ェ' => 'エ',
            'ォ' => 'オ',
            'ャ' => 'ヤ',
            'ュ' => 'ユ',
            'ョ' => 'ヨ',
            'ッ' => 'ツ',
            _ => c,
        })
        .collect()
}

/// Normalize a candidate `特別指導` card title read from OCR without a catalog.
///
/// Repairs a leading horizontal stroke misread as `'-'`/`'−'` before Japanese text
/// (e.g. `"-呼吸+"` -> `"一呼吸+"`), collapses trailing `++` -> `+`, and rejects empty
/// strings, prices/debits, ratios, arrows, and single-letter stat icons.
pub fn tokubetsu_card_title(text: &str) -> Option<String> {
    let cleaned = norm_ocr(text);
    if cleaned.is_empty() {
        return None;
    }
    let fixed = if let Some(rest) = cleaned
        .strip_prefix('-')
        .or_else(|| cleaned.strip_prefix('−'))
    {
        if rest.chars().next().is_some_and(is_jp_char) {
            format!("一{rest}")
        } else {
            cleaned
        }
    } else {
        cleaned
    };
    let collapsed = collapse_double_plus(&fixed);
    if collapsed.is_empty() {
        return None;
    }
    // Reject pure numbers, signed debits (`-70`, `-70P`), and `N/M` ratios.
    let debit_body = collapsed
        .strip_prefix('-')
        .or_else(|| collapsed.strip_prefix('−'))
        .unwrap_or(&collapsed);
    let debit_num = debit_body.strip_suffix('P').unwrap_or(debit_body);
    if !debit_num.is_empty() && debit_num.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    if let Some((a, b)) = collapsed.split_once('/') {
        if !a.is_empty()
            && !b.is_empty()
            && a.bytes().all(|x| x.is_ascii_digit())
            && b.bytes().all(|x| x.is_ascii_digit())
        {
            return None;
        }
    }
    let has_jp = collapsed.chars().any(is_jp_char);
    let ascii_alpha_count = collapsed
        .chars()
        .filter(|c| c.is_ascii_alphabetic())
        .count();
    if !has_jp && ascii_alpha_count < 2 {
        return None;
    }
    Some(collapsed)
}

/// Resolve an OCR'd `特別指導` card title against a candidate card catalog.
///
/// Mirrors `server/gk/agent/training.py:card_title` (leading `'-'` -> `'一'`,
/// deduplicated candidates, exact normalized match first, then unique `fold_jp_ocr`
/// + small-kana folded match).
pub fn tokubetsu_match_card_title<S: AsRef<str>>(
    text: &str,
    candidates: &[S],
) -> Option<String> {
    let cleaned = tokubetsu_card_title(text)?;
    let mut unique: Vec<&str> = Vec::new();
    let mut seen: HashSet<&str> = HashSet::new();
    for cand in candidates {
        let c = cand.as_ref();
        if c.is_empty() || !seen.insert(c) {
            continue;
        }
        unique.push(c);
    }
    if unique.is_empty() {
        return None;
    }
    let exact: Vec<&str> = unique
        .iter()
        .copied()
        .filter(|c| collapse_double_plus(&norm_ocr(c)) == cleaned)
        .collect();
    if exact.len() == 1 {
        return Some(exact[0].to_string());
    }
    if exact.len() > 1 {
        return None;
    }
    let folded = fold_small_kana(&fold_jp_ocr(&cleaned));
    let matches: Vec<&str> = unique
        .iter()
        .copied()
        .filter(|c| fold_small_kana(&fold_jp_ocr(&norm_ocr(c))) == folded)
        .collect();
    if matches.len() == 1 {
        Some(matches[0].to_string())
    } else {
        None
    }
}

/// Group preview text boxes into top-to-bottom visual rows, sorted left-to-right,
/// returning indices into `boxes`.
///
/// Mirrors `server/gk/agent/training.py:group_preview_rows` (median line height `typ_h`,
/// `<= 1.6 * typ_h` normal row pass with horizontal overlap splitting, tall-box vertical
/// overlap attachment, final row sort by median `cy` and element sort by `cx`).
pub fn group_preview_rows(boxes: &[ElementInput]) -> Vec<Vec<usize>> {
    if boxes.is_empty() {
        return Vec::new();
    }
    let rects: Vec<[f64; 4]> = boxes
        .iter()
        .map(|el| el.box_or_default().map(f64::from))
        .collect();
    let centres: Vec<[f64; 2]> = rects
        .iter()
        .map(|&[x, y, w, h]| [x + w / 2.0, y + h / 2.0])
        .collect();

    let mut heights: Vec<f64> = rects.iter().map(|r| r[3]).collect();
    heights.sort_by(f64::total_cmp);
    let typ_h = heights[(heights.len() - 1) / 2];

    let mut normal: Vec<usize> = Vec::new();
    let mut tall: Vec<usize> = Vec::new();
    for (idx, r) in rects.iter().enumerate() {
        if r[3] <= 1.6 * typ_h {
            normal.push(idx);
        } else {
            tall.push(idx);
        }
    }
    if normal.is_empty() {
        normal = (0..boxes.len()).collect();
        tall.clear();
    }

    let x_overlaps = |row: &[usize], el: usize| -> bool {
        let ex0 = rects[el][0];
        let ew = rects[el][2];
        let ex1 = ex0 + ew;
        row.iter().any(|&p| {
            let px0 = rects[p][0];
            let pw = rects[p][2];
            let px1 = px0 + pw;
            px1.min(ex1) - px0.max(ex0) > 0.15 * pw.min(ew)
        })
    };

    normal.sort_by(|&a, &b| {
        centres[a][1]
            .total_cmp(&centres[b][1])
            .then_with(|| centres[a][0].total_cmp(&centres[b][0]))
    });

    let mut rows: Vec<Vec<usize>> = Vec::new();
    for e in normal {
        let start_new = match rows.last() {
            None => true,
            Some(last) => {
                let first = last[0];
                (centres[e][1] - centres[first][1]).abs() > rects[first][3].max(rects[e][3]) / 2.0
                    || x_overlaps(last, e)
            }
        };
        if start_new {
            rows.push(Vec::new());
        }
        rows.last_mut().unwrap().push(e);
    }

    tall.sort_by(|&a, &b| {
        centres[a][1]
            .total_cmp(&centres[b][1])
            .then_with(|| centres[a][0].total_cmp(&centres[b][0]))
    });

    let normal_row_count = rows.len();
    let mut effective_cy: Vec<f64> = centres.iter().map(|c| c[1]).collect();

    for el in tall {
        let etop = rects[el][1];
        let ebot = etop + rects[el][3];
        let ecy = centres[el][1];
        let mut best_idx: Option<usize> = None;
        let mut best_score: Option<(f64, f64)> = None;
        for (idx, row) in rows.iter().enumerate() {
            if x_overlaps(row, el) {
                continue;
            }
            let rtop = row.iter().map(|&p| rects[p][1]).fold(f64::INFINITY, f64::min);
            let rbot = row
                .iter()
                .map(|&p| rects[p][1] + rects[p][3])
                .fold(f64::NEG_INFINITY, f64::max);
            let v_ov = ebot.min(rbot) - etop.max(rtop);
            if v_ov <= 0.0 {
                continue;
            }
            let rcy = row.iter().map(|&p| centres[p][1]).sum::<f64>() / (row.len() as f64);
            let align_err = (ebot - rbot)
                .abs()
                .min((etop - rtop).abs())
                .min((ecy - rcy).abs());
            let score = (v_ov / (rbot - rtop).max(1e-6), -align_err);
            let better = match best_score {
                None => true,
                Some(cur) => score
                    .0
                    .total_cmp(&cur.0)
                    .then_with(|| score.1.total_cmp(&cur.1))
                    .is_gt(),
            };
            if better {
                best_idx = Some(idx);
                best_score = Some(score);
            }
        }
        if let Some(idx) = best_idx {
            rows[idx].push(el);
        } else {
            // A vertically-inflated `icon` box (merged with stacked inline stat icons
            // above/below) overlaps normal rows horizontally; recover its true vertical
            // centre from the widest unoccupied band inside `[etop, ebot]`.
            if boxes[el].kind == "icon" && normal_row_count > 0 {
                let mut occ: Vec<(f64, f64)> = Vec::new();
                for row in &rows[..normal_row_count] {
                    if x_overlaps(row, el) {
                        let rtop = row.iter().map(|&p| rects[p][1]).fold(f64::INFINITY, f64::min);
                        let rbot = row
                            .iter()
                            .map(|&p| rects[p][1] + rects[p][3])
                            .fold(f64::NEG_INFINITY, f64::max);
                        if rbot > etop && rtop < ebot {
                            occ.push((etop.max(rtop), ebot.min(rbot)));
                        }
                    }
                }
                if !occ.is_empty() {
                    occ.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.total_cmp(&b.1)));
                    let mut gaps: Vec<(f64, f64)> = Vec::new();
                    let mut cur = etop;
                    for (otop, obot) in occ {
                        if otop > cur {
                            gaps.push((cur, otop));
                        }
                        cur = cur.max(obot);
                    }
                    if cur < ebot {
                        gaps.push((cur, ebot));
                    }
                    if let Some(&(mut g0, mut g1)) = gaps
                        .iter()
                        .filter(|&&(g0, g1)| g1 - g0 >= 0.5 * typ_h)
                        .max_by(|a, b| (a.1 - a.0).total_cmp(&(b.1 - b.0)))
                    {
                        if g1 - g0 > 1.5 * typ_h {
                            if (g1 - ebot).abs() < 1e-6 {
                                g0 = g1 - typ_h;
                            } else if (g0 - etop).abs() < 1e-6 {
                                g1 = g0 + typ_h;
                            }
                        }
                        effective_cy[el] = (g0 + g1) / 2.0;
                    }
                }
            }
            rows.push(vec![el]);
        }
    }

    rows.sort_by(|a, b| {
        let mut a_ys: Vec<f64> = a.iter().map(|&p| effective_cy[p]).collect();
        let mut b_ys: Vec<f64> = b.iter().map(|&p| effective_cy[p]).collect();
        a_ys.sort_by(f64::total_cmp);
        b_ys.sort_by(f64::total_cmp);
        a_ys[a_ys.len() / 2].total_cmp(&b_ys[b_ys.len() / 2])
    });

    for row in &mut rows {
        row.sort_by(|&a, &b| centres[a][0].total_cmp(&centres[b][0]));
    }
    rows
}

/// True when a 1-step training transition on `entry` (`prev_counts` -> `next_picks`)
/// satisfies the typed `guard_check_training` provability contract.
///
/// Mirrors `server/gk/agent/training_debit.py:provable_option`.
pub fn is_provable_transition(
    entry: &CustomCardEntry,
    prev_counts: &[usize],
    next_picks: &[usize],
    allow_zero_tile: bool,
) -> bool {
    if entry.upgrade != 1 || entry.id.is_empty() {
        return false;
    }
    let opts = &entry.options;
    if prev_counts.len() != opts.len() || next_picks.len() != opts.len() {
        return false;
    }
    let mut diff_index: Option<usize> = None;
    for (i, (&prev, &next)) in prev_counts.iter().zip(next_picks.iter()).enumerate() {
        if next != prev {
            if diff_index.is_some() || prev.checked_add(1) != Some(next) {
                return false;
            }
            diff_index = Some(i);
        }
    }
    let Some(index) = diff_index else {
        return false;
    };
    let level = prev_counts[index];
    let opt = &opts[index];
    if opt.label.is_empty()
        || opts.iter().filter(|o| o.label == opt.label).count() != 1
        || !opt.points.get(level).is_some_and(|&cost| cost > 0)
        || !opt.grow.get(level).is_some_and(|g| !g.is_empty())
    {
        return false;
    }
    let Some(total) = next_picks
        .iter()
        .try_fold(0usize, |acc, &v| acc.checked_add(v))
    else {
        return false;
    };
    if total == 0 || total > entry.max {
        return false;
    }
    let prev_var = entry.variants.iter().find(|v| v.picks == prev_counts);
    if total > 1 && prev_var.is_none() {
        return false;
    }
    let mut next_vars = entry.variants.iter().filter(|v| v.picks == next_picks);
    let Some(next_var) = next_vars.next() else {
        return false;
    };
    if next_vars.next().is_some() {
        return false;
    }
    let prev_lines = if total == 1 {
        &entry.lines
    } else {
        &prev_var.unwrap().lines
    };
    let lines = &next_var.lines;
    if lines.is_empty()
        || lines == prev_lines
        || lines == &entry.lines
        || lines.iter().any(|s| norm(s).is_empty())
    {
        return false;
    }
    if let Some(expected_res) = lines.first().map(String::as_str).and_then(zero_cost_resource) {
        if !allow_zero_tile
            || lines.len() < 2
            || !prev_lines
                .first()
                .map(String::as_str)
                .is_some_and(|b| matches_positive_cost_line(b, &lines[0]))
            || lines[1..] != prev_lines[1..]
            || !matches!(&next_var.cost, Some((res, 0)) if res == expected_res)
        {
            return false;
        }
    }
    !entry.variants.iter().any(|v| {
        v.picks != next_picks
            && &v.lines == lines
            && (v.picks.get(index) != Some(&next_picks[index])
                || v.picks.iter().sum::<usize>() == total
                || (v.stamina == next_var.stamina
                    && v.force_stamina == next_var.force_stamina
                    && v.cost == next_var.cost
                    && v.flags == next_var.flags))
    })
}

fn is_ascii_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

/// Locate the `(from_idx, to_idx, row_top, row_cy)` balance transition row between
/// `title_cy` and `execute_cy`.
///
/// Uses the sole `→` element when present. When OCR drops the thin `→` arrow,
/// accepts two horizontally adjacent same-row numeric buttons (`from` left of `to`,
/// same `y` and `h` within `0.02`, gap within `[-0.02, 0.02]`) strictly between
/// `title_cy` and `execute_cy` with no extra numeric elements on that row.
///
/// Mirrors `server/gk/agent/training_debit.py:_balance_row`.
pub fn find_balance_row(
    elements: &[ElementInput],
    title_cy: f64,
    execute_cy: f64,
) -> Option<(usize, usize, f64, f64)> {
    let mut arrow_hit: Option<&ElementInput> = None;
    for el in elements {
        if norm(&el.text) == "→" {
            if arrow_hit.is_some() {
                return None;
            }
            arrow_hit = Some(el);
        }
    }
    if let Some(arrow) = arrow_hit {
        let [acx, acy] = arrow.centre();
        if !(title_cy < acy && acy < execute_cy) {
            return None;
        }
        let half_h = f64::from(arrow.box_or_default()[3]) / 2.0;
        let mut amounts: Vec<(usize, &ElementInput)> = elements
            .iter()
            .enumerate()
            .filter(|(_, e)| {
                let t = norm(&e.text);
                is_ascii_digits(&t) && (e.centre()[1] - acy).abs() < half_h
            })
            .collect();
        amounts.sort_by(|(_, a), (_, b)| a.centre()[0].total_cmp(&b.centre()[0]));
        if amounts.len() != 2
            || !(amounts[0].1.centre()[0] < acx && acx < amounts[1].1.centre()[0])
        {
            return None;
        }
        return Some((
            amounts[0].0,
            amounts[1].0,
            f64::from(arrow.box_or_default()[1]),
            acy,
        ));
    }

    let mut cands: Vec<(usize, &ElementInput)> = elements
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            if e.kind != "button" {
                return false;
            }
            let cy = e.centre()[1];
            let t = norm(&e.text);
            is_ascii_digits(&t) && title_cy < cy && cy < execute_cy
        })
        .collect();
    cands.sort_by(|(_, a), (_, b)| a.centre()[0].total_cmp(&b.centre()[0]));
    if cands.len() != 2 {
        return None;
    }
    let (from_idx, from_el) = cands[0];
    let (to_idx, to_el) = cands[1];
    let [bx, by, bw, bh] = from_el.box_or_default().map(f64::from);
    let [ax, ay, _aw, ah] = to_el.box_or_default().map(f64::from);
    let gap = ax - (bx + bw);
    if !(bx < ax
        && from_el.centre()[0] < to_el.centre()[0]
        && (by - ay).abs() <= 0.02
        && (bh - ah).abs() <= 0.02
        && (from_el.centre()[1] - to_el.centre()[1]).abs() <= 0.02
        && (-0.02..=0.02).contains(&gap))
    {
        return None;
    }
    let row_cy = (from_el.centre()[1] + to_el.centre()[1]) / 2.0;
    let row_h = bh.max(ah);
    let row_nums = elements
        .iter()
        .filter(|e| {
            let t = norm(&e.text);
            is_ascii_digits(&t) && (e.centre()[1] - row_cy).abs() < row_h / 2.0
        })
        .count();
    if row_nums != 2 {
        return None;
    }
    Some((from_idx, to_idx, by.min(ay), row_cy))
}

/// Extract single-line or vertically wrapped `…をカスタマイズしました` completion matches
/// as `(element_index, optional_joined_text)` pairs, where `None` preserves the element's
/// original text and `Some(joined)` supplies the concatenated wrapped line text.
///
/// Mirrors `server/gk/agent/training_debit.py:_success_lines`.
pub fn extract_training_success_matches(
    elements: &[ElementInput],
) -> Vec<(usize, Option<String>)> {
    let single_hits: Vec<(usize, Option<String>)> = elements
        .iter()
        .enumerate()
        .filter_map(|(idx, e)| {
            let t = norm_ocr(&e.text);
            (t.ends_with(TRAINING_SUCCESS_SUFFIX) && t != TRAINING_SUCCESS_SUFFIX)
                .then_some((idx, None))
        })
        .collect();
    if !single_hits.is_empty() {
        return single_hits;
    }

    let mut texts: Vec<(usize, &ElementInput, String)> = elements
        .iter()
        .enumerate()
        .filter(|(_, e)| e.kind == "text")
        .filter_map(|(idx, e)| {
            let t = norm_ocr(&e.text);
            (!t.is_empty()).then_some((idx, e, t))
        })
        .collect();
    texts.sort_by(|(_, a, _), (_, b, _)| {
        let [acx, acy] = a.centre();
        let [bcx, bcy] = b.centre();
        acy.total_cmp(&bcy).then_with(|| acx.total_cmp(&bcx))
    });

    let mut out: Vec<(usize, Option<String>)> = Vec::new();
    for (i, &(_, b, ref tb)) in texts.iter().enumerate() {
        if !TRAINING_SUCCESS_SUFFIX.ends_with(tb.as_str()) {
            continue;
        }
        let [bx, _by, bw, bh] = b.box_or_default().map(f64::from);
        let b_left = bx;
        let b_right = bx + bw;
        let b_cy = b.centre()[1];
        for &(a_idx, a, ref ta) in texts[..i].iter().rev() {
            let [ax, _ay, aw, ah] = a.box_or_default().map(f64::from);
            let dy = b_cy - a.centre()[1];
            let line_h = ah.max(bh);
            if line_h <= 0.0 || !(dy > 0.0 && dy <= line_h * 2.5) {
                continue;
            }
            let a_left = ax;
            let a_right = ax + aw;
            if a_right.min(b_right) < a_left.max(b_left) {
                continue;
            }
            let joined = format!("{ta}{tb}");
            if joined.ends_with(TRAINING_SUCCESS_SUFFIX) && joined != TRAINING_SUCCESS_SUFFIX {
                out.push((a_idx, Some(joined)));
                break;
            }
        }
    }
    if !out.is_empty() {
        return out;
    }

    elements
        .iter()
        .enumerate()
        .filter_map(|(idx, e)| {
            (norm_ocr(&e.text) == TRAINING_SUCCESS_SUFFIX).then_some((idx, None))
        })
        .collect()
}

/// Extract single-line or vertically wrapped `…をカスタマイズしました` completion messages
/// using suffix-anchored adjacent-line geometry without hardcoded vertical bands.
///
/// Mirrors `server/gk/agent/training_debit.py:_success_lines`.
pub fn extract_training_success_lines(elements: &[ElementInput]) -> Vec<String> {
    extract_training_success_matches(elements)
        .into_iter()
        .map(|(idx, joined)| joined.unwrap_or_else(|| norm_ocr(&elements[idx].text)))
        .collect()
}

#[cfg(test)]
mod parser_tests {
    use super::*;

    #[test]
    fn tokubetsu_option_label_strips_p_coin_and_price_suffixes() {
        assert_eq!(tokubetsu_option_label("? 元気追加 70"), "元気追加");
        assert_eq!(
            tokubetsu_option_label("スキルカード強化 P 追加 70"),
            "スキルカード強化追加"
        );
        assert_eq!(tokubetsu_option_label("削除 ©100"), "削除");
        assert_eq!(tokubetsu_option_label("☃ 集中+ 40"), "集中+");
        assert_eq!(tokubetsu_option_label("℗ パラメータ+ 40"), "パラメータ+");
        assert_eq!(
            tokubetsu_option_label("パラメータ上昇回数+ 70"),
            "パラメータ上昇回数+"
        );
        assert_eq!(tokubetsu_option_label("パラメータ+ ポイント40"), "パラメータ+");
        assert_eq!(tokubetsu_option_label("® 集中+"), "集中+");
        assert_eq!(tokubetsu_option_label("Ⓟ 好調+ 40"), "好調+");
    }

    #[test]
    fn tokubetsu_card_title_normalizes_dec16_variants_and_rejects_noise() {
        // Leading horizontal stroke misread as '-' or '−' before JP text
        assert_eq!(tokubetsu_card_title("-呼吸+").as_deref(), Some("一呼吸+"));
        assert_eq!(tokubetsu_card_title("−生懸命+").as_deref(), Some("一生懸命+"));
        // Trailing '++' collapsed to '+'
        assert_eq!(tokubetsu_card_title("アドリブ++").as_deref(), Some("アドリブ+"));
        // Non-title UI tokens rejected
        for noise in ["", "   ", "-70", "-70P", "−40", "270", "1/3", "→", "↓", "M", "C", "P", "©"] {
            assert_eq!(tokubetsu_card_title(noise), None, "noise={noise:?}");
        }
        // English card titles still accepted
        assert_eq!(tokubetsu_card_title("POW!+").as_deref(), Some("POW!+"));

        // Catalog resolution handles dakuten, dash variants ('ー'/'―'/'一'), small kana, and '++'
        let catalog = ["アドリブ+", "スタンドプレー+", "一呼吸+", "ショット+", "楽観的+"];
        assert_eq!(
            tokubetsu_match_card_title("アドリプ++", &catalog).as_deref(),
            Some("アドリブ+")
        );
        assert_eq!(
            tokubetsu_match_card_title("スタンドプレ一+", &catalog).as_deref(),
            Some("スタンドプレー+")
        );
        assert_eq!(
            tokubetsu_match_card_title("スタンドプレ―+", &catalog).as_deref(),
            Some("スタンドプレー+")
        );
        assert_eq!(
            tokubetsu_match_card_title("-呼吸+", &catalog).as_deref(),
            Some("一呼吸+")
        );
        assert_eq!(
            tokubetsu_match_card_title("シヨット+", &catalog).as_deref(),
            Some("ショット+")
        );
        // Duplicate entries in deck/catalog must still resolve uniquely
        let dup_deck = ["アドリブ+", "アドリブ+", "楽観的+"];
        assert_eq!(
            tokubetsu_match_card_title("アドリブ+", &dup_deck).as_deref(),
            Some("アドリブ+")
        );
        assert_eq!(
            tokubetsu_match_card_title("アドリプ++", &dup_deck).as_deref(),
            Some("アドリブ+")
        );
        assert_eq!(tokubetsu_match_card_title("→", &catalog), None);
    }

    #[test]
    fn group_preview_rows_handles_wrapped_two_line_preview_and_tall_fragments() {
        // Dec 16 wrapped 2-line preview text (`パラメータ上昇回数+` / effect fragments)
        let elems = vec![
            ElementInput::with_box("text", "上昇回数+", [0.35, 0.455, 0.20, 0.025]),
            ElementInput::with_box("text", "パラメータ", [0.35, 0.425, 0.22, 0.025]),
            ElementInput::with_box("text", "+6", [0.58, 0.426, 0.06, 0.024]),
            ElementInput::with_box("text", "好調4ターン", [0.35, 0.488, 0.25, 0.025]),
        ];
        let rows = group_preview_rows(&elems);
        assert_eq!(rows, vec![vec![1, 2], vec![0], vec![3]]);
        let joined: Vec<String> = rows
            .iter()
            .map(|r| r.iter().map(|&i| elems[i].text.as_str()).collect())
            .collect();
        assert_eq!(joined, vec!["パラメータ+6", "上昇回数+", "好調4ターン"]);

        // Tall bounding box (> 1.6 * typ_h) attaches to its vertically aligned non-overlapping row
        let with_tall = vec![
            ElementInput::with_box("text", "パラメータ", [0.32, 0.420, 0.20, 0.024]),
            ElementInput::with_box("text", "+12", [0.53, 0.408, 0.09, 0.048]), // tall = 2.0 * typ_h
            ElementInput::with_box("text", "好調4ターン", [0.32, 0.465, 0.26, 0.024]),
            ElementInput::with_box("text", "集中+3", [0.32, 0.505, 0.16, 0.024]),
        ];
        let tall_rows = group_preview_rows(&with_tall);
        assert_eq!(tall_rows, vec![vec![0, 1], vec![2], vec![3]]);

        assert!(group_preview_rows(&[]).is_empty());
    }

    #[test]
    fn extract_training_success_lines_single_and_two_line_dec16_fixtures() {
        // 1. Single-line completion message (including fullwidth `＋` / spacing normalization)
        let single = vec![
            ElementInput::with_box("text", "楽観的＋ をカスタマイズしました", [0.15, 0.72, 0.70, 0.03]),
            ElementInput::with_box("text", "270", [0.50, 0.08, 0.10, 0.03]),
            ElementInput::with_box("text", "-70", [0.08, 0.05, 0.10, 0.03]),
        ];
        assert_eq!(
            extract_training_success_lines(&single),
            vec!["楽観的+をカスタマイズしました"]
        );

        // 2. High-Y shifted two-line split inside suffix ("を" + "カスタマイズしました")
        let shifted_split = vec![
            ElementInput::with_box("text", "楽観的+を", [0.18, 0.22, 0.44, 0.03]),
            ElementInput::with_box("text", "カスタマイズしました", [0.26, 0.26, 0.30, 0.03]),
        ];
        assert_eq!(
            extract_training_success_lines(&shifted_split),
            vec!["楽観的+をカスタマイズしました"]
        );

        // 3. High-Y shifted two-line split right before suffix ("楽観的+" + "をカスタマイズしました")
        let shifted_exact = vec![
            ElementInput::with_box("text", "楽観的+", [0.12, 0.20, 0.76, 0.03]),
            ElementInput::with_box("text", "をカスタマイズしました", [0.30, 0.24, 0.40, 0.03]),
        ];
        assert_eq!(
            extract_training_success_lines(&shifted_exact),
            vec!["楽観的+をカスタマイズしました"]
        );

        // 4. Interleaved unrelated element in another column does not break pairing
        let interleaved = vec![
            ElementInput::with_box("text", "楽観的+を", [0.15, 0.30, 0.45, 0.03]),
            ElementInput::with_box("text", "270", [0.78, 0.32, 0.12, 0.03]),
            ElementInput::with_box("text", "カスタマイズしました", [0.20, 0.34, 0.36, 0.03]),
        ];
        assert_eq!(
            extract_training_success_lines(&interleaved),
            vec!["楽観的+をカスタマイズしました"]
        );

        // 5. Distant lines (> 2.5 * line_h) or non-overlapping columns must NOT pair
        let too_far = vec![
            ElementInput::with_box("text", "楽観的+を", [0.18, 0.15, 0.44, 0.03]),
            ElementInput::with_box("text", "カスタマイズしました", [0.20, 0.40, 0.36, 0.03]),
        ];
        assert!(extract_training_success_lines(&too_far).is_empty());

        let other_col = vec![
            ElementInput::with_box("text", "楽観的+を", [0.05, 0.30, 0.20, 0.03]),
            ElementInput::with_box("text", "カスタマイズしました", [0.60, 0.34, 0.35, 0.03]),
        ];
        assert!(extract_training_success_lines(&other_col).is_empty());

        // 6. Bare suffix fallback when card title was not read
        let bare = vec![ElementInput::with_box(
            "text",
            "をカスタマイズしました",
            [0.25, 0.74, 0.50, 0.03],
        )];
        assert_eq!(
            extract_training_success_lines(&bare),
            vec!["をカスタマイズしました"]
        );
        assert_eq!(extract_training_success_matches(&bare), vec![(0, None)]);
    }

    #[test]
    fn fold_blurred_hud_digits_and_balance_row_parity() {
        assert_eq!(fold_blurred_hud_digits("270"), Some(270));
        assert_eq!(fold_blurred_hud_digits("SO"), Some(50));
        assert_eq!(fold_blurred_hud_digits("I5B"), Some(158));
        assert_eq!(fold_blurred_hud_digits("0"), Some(0));
        for bad in ["", "S", "O", "P", "M", "OO", "05", "O5", "3?0", "５０"] {
            assert_eq!(fold_blurred_hud_digits(bad), None, "bad={bad:?}");
        }

        // Arrow-based balance row
        let with_arrow = vec![
            ElementInput::with_box("button", "370", [0.074, 0.661, 0.415, 0.075]),
            ElementInput::with_box("button", "→", [0.489, 0.661, 0.146, 0.075]),
            ElementInput::with_box("button", "300", [0.635, 0.661, 0.293, 0.075]),
        ];
        let (f, t, top, cy) = find_balance_row(&with_arrow, 0.37, 0.90).unwrap();
        assert_eq!((f, t), (0, 2));
        assert!((top - 0.661).abs() < 1e-3 && (cy - 0.6985).abs() < 1e-3);

        // Arrowless adjacent button pair
        let no_arrow = vec![
            ElementInput::with_box("button", "370", [0.074, 0.661, 0.415, 0.075]),
            ElementInput::with_box("button", "300", [0.495, 0.661, 0.293, 0.075]),
        ];
        let (f2, t2, _, _) = find_balance_row(&no_arrow, 0.37, 0.90).unwrap();
        assert_eq!((f2, t2), (0, 1));

        // Extra numeric element on the same row fails closed
        let mut extra = no_arrow.clone();
        extra.push(ElementInput::with_box("text", "99", [0.80, 0.67, 0.08, 0.03]));
        assert!(find_balance_row(&extra, 0.37, 0.90).is_none());
    }

    #[test]
    fn is_provable_transition_enforces_zero_tile_and_uniqueness() {
        let entry: CustomCardEntry = serde_json::from_str(
            r#"{
                "id": "card_1",
                "upgrade": 1,
                "max": 2,
                "lines": ["好調消費1ターン", "集中+5"],
                "options": [
                    {"id": "o1", "label": "好調コスト値-", "points": [40], "grow": [[["cost", -1]]]},
                    {"id": "o2", "label": "集中+", "points": [40, 40], "grow": [[["focus", 1]], [["focus", 1]]]}
                ],
                "variants": [
                    {"picks": [1, 0], "lines": ["好調消費0ターン", "集中+5"], "cost": ["ExamParameterBuff", 0]},
                    {"picks": [0, 1], "lines": ["好調消費1ターン", "集中+6"]}
                ]
            }"#,
        )
        .unwrap();
        assert!(is_provable_transition(&entry, &[0, 0], &[1, 0], true));
        assert!(!is_provable_transition(&entry, &[0, 0], &[1, 0], false));
        assert!(is_provable_transition(&entry, &[0, 0], &[0, 1], false));
        assert!(!is_provable_transition(&entry, &[0, 0], &[1, 1], true));
    }

    #[test]
    fn is_provable_transition_generalizes_standalone_zero_cost_resources() {
        for (before, after, res, wrong_res) in [
            ("好印象消費1", "好印象消費0", "ExamReview", "ExamParameterBuff"),
            (
                "やる気消費1",
                "やる気消費0",
                "ExamCardPlayAggressive",
                "ExamReview",
            ),
            (
                "全力値消費1",
                "全力値消費0",
                "ExamFullPowerPoint",
                "ExamCardPlayAggressive",
            ),
            (
                "絶好調消費1",
                "絶好調消費0",
                "ExamParameterBuffMultiplePerTurn",
                "ExamParameterBuff",
            ),
        ] {
            let ok_json = format!(
                r#"{{
                    "id": "card_zero",
                    "upgrade": 1,
                    "max": 1,
                    "lines": ["{before}", "やる気+5"],
                    "options": [
                        {{"id": "o1", "label": "コスト値-", "points": [40], "grow": [[["cost", -1]]]}}
                    ],
                    "variants": [
                        {{"picks": [1], "lines": ["{after}", "やる気+5"], "cost": ["{res}", 0]}}
                    ]
                }}"#
            );
            let entry: CustomCardEntry = serde_json::from_str(&ok_json).unwrap();
            assert!(is_provable_transition(&entry, &[0], &[1], true), "{after}");
            assert!(!is_provable_transition(&entry, &[0], &[1], false), "{after}");

            // Mismatched resource ID fails closed.
            let bad_res_json = ok_json.replace(res, wrong_res);
            let bad_res: CustomCardEntry = serde_json::from_str(&bad_res_json).unwrap();
            assert!(!is_provable_transition(&bad_res, &[0], &[1], true), "{after} bad res");

            // Extra text changed in remaining lines fails closed.
            let bad_lines_json = ok_json.replace(r#""やる気+5"], "cost""#, r#""やる気+6"], "cost""#);
            let bad_lines: CustomCardEntry = serde_json::from_str(&bad_lines_json).unwrap();
            assert!(!is_provable_transition(&bad_lines, &[0], &[1], true), "{after} bad lines");
        }

        // Conditional zero-cost lines are not standalone omissions and must not match zero_cost_resource.
        assert_eq!(zero_cost_resource("好調消費0ターン3ターン目以降の場合、使用可"), None);
        assert_eq!(zero_cost_resource("絶好調消費0好調が8ターン以上の場合、使用可"), None);
        assert!(!matches_positive_cost_line("好印象消費0", "好印象消費0"));
        assert!(!matches_positive_cost_line("好調消費1ターン", "好印象消費0"));
    }

    #[test]
    fn tokubetsu_match_option_label_handles_unique_single_jp_ocr_edit_and_fails_closed() {
        let opts = ["パラメータ+", "パラメータ上昇回数+", "元気+"];
        // Exact match
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上昇回数+", &opts).as_deref(),
            Some("パラメータ上昇回数+")
        );
        // Unique fold_jp_ocr match (`夕` -> `タ`)
        assert_eq!(
            tokubetsu_match_option_label("パラメー夕上昇回数+", &opts).as_deref(),
            Some("パラメータ上昇回数+")
        );
        // Live Run #24 W9 PP-OCRv5 single-kanji misread (`昇` -> `鼻`)
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上鼻回数+", &opts).as_deref(),
            Some("パラメータ上昇回数+")
        );
        // Single dropped JP kanji on long label still uniquely matches
        assert_eq!(
            tokubetsu_match_option_label("パラメータ昇回数+", &opts).as_deref(),
            Some("パラメータ上昇回数+")
        );
        // Two-char corruption must fail closed
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上鼻回教+", &opts),
            None
        );
        // Sign mismatch or dropped sign must fail closed
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上昇回数-", &opts),
            None
        );
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上昇回数", &opts),
            None
        );
        // Digit mismatch must fail closed
        let lv_opts = ["パラメータ+Lv1", "パラメータ+Lv2"];
        assert_eq!(
            tokubetsu_match_option_label("パラメータ+Lv3", &lv_opts),
            None
        );
        // Ambiguous 1-edit match across two candidates must fail closed
        let ambig_opts = ["パラメータ上昇回数+", "パラメータ下降回数+"];
        assert_eq!(
            tokubetsu_match_option_label("パラメータ上降回数+", &ambig_opts),
            None
        );
        // Katakana substitution (`チ` vs `タ`) is NOT a kanji edit and must fail closed
        assert_eq!(
            tokubetsu_match_option_label("パラメーチ+", &opts),
            None
        );
        // Short (< 5 chars) labels must not fuzzy-match across distinct stats
        let short_opts = ["好調追加", "絶好調追加"];
        assert_eq!(
            tokubetsu_match_option_label("好調追力", &short_opts),
            None
        );
        // Exact match on short label still works
        assert_eq!(
            tokubetsu_match_option_label("好調追加", &short_opts).as_deref(),
            Some("好調追加")
        );
    }

    #[test]
    fn short_option_fee_currency_p_glyph_and_fail_closed() {
        let Some(data_dir) = std::env::var_os("GK_DATA").map(std::path::PathBuf::from) else {
            return;
        };
        let catalog_path = data_dir.join("master/customs.json");
        let Ok(catalog) = CustomCatalog::from_file(&catalog_path) else {
            return;
        };
        let entry = catalog.get("静かな意志+").unwrap();
        let quote = TrainingDebit {
            name: "静かな意志+".into(),
            card_id: entry.id.clone(),
            previous: vec![1, 0, 0],
            option: "好調+".into(),
            next: vec![1, 1, 0],
            cost: 40,
            balance: 310,
            automatic_preview: false,
            zero_tile: None,
        };
        let reason = "confirm verified training at 40P 静かな意志+ 好調+ 1,1,0";
        let make_items = |fee_p: Option<[f32; 4]>, fee: &str, opt: &str, after: &str| {
            let mut items = vec![
                SceneItem::with_box("button", "-40", [0.0556, 0.025, 0.3259, 0.099]).with_state("secondary"),
                SceneItem::with_box("button", "P", [0.3815, 0.025, 0.0704, 0.099]).with_state("secondary"),
                SceneItem::with_box("button", "カスタマイズ実行確認", [0.037, 0.1417, 0.7667, 0.049]).with_state("secondary"),
                SceneItem::with_box("text", opt, [0.4444, 0.2771, 0.1093, 0.0302]),
                SceneItem::with_box("text", fee, [0.4889, 0.3167, 0.0593, 0.025]),
                SceneItem::with_box("button", "310", [0.0741, 0.6604, 0.4185, 0.075]).with_state("secondary"),
                SceneItem::with_box("button", "→", [0.4926, 0.6604, 0.1389, 0.075]).with_state("secondary"),
                SceneItem::with_box("button", after, [0.6315, 0.6604, 0.2944, 0.075]).with_state("secondary"),
                SceneItem::with_box("button", "×キャンセル", [0.1259, 0.875, 0.3556, 0.0625]).with_state("secondary"),
                SceneItem::with_box("button", "実行する", [0.5222, 0.8771, 0.35, 0.0583]).with_state("primary"),
                SceneItem::with_box("text", "11/36", [0.4481, 0.0531, 0.15, 0.0281]),
                SceneItem::with_box("text", "310", [0.5037, 0.0844, 0.1037, 0.0302]),
                SceneItem::with_box("text", "Pポイントを消費して以下のカスタマイズを実行します", [0.0852, 0.2188, 0.8222, 0.0208]),
                SceneItem::with_box("text", "実行後", [0.0759, 0.3573, 0.1204, 0.0302]),
                SceneItem::with_box("text", "静かな意志+", [0.287, 0.401, 0.237, 0.0312]),
                SceneItem::with_box("text", "レッスン開始時手札に入る", [0.2926, 0.4281, 0.4093, 0.0271]),
                SceneItem::with_box("text", "集中+4", [0.4204, 0.4562, 0.1278, 0.026]),
                SceneItem::with_box("text", "好調4ターン", [0.4167, 0.4833, 0.2037, 0.0281]),
                SceneItem::with_box("text", "元気+9", [0.3667, 0.5094, 0.1796, 0.0312]),
                SceneItem::with_box("text", "レッスン中1回", [0.2981, 0.5417, 0.2259, 0.024]),
                SceneItem::with_box("text", "次回以降表示しない", [0.3574, 0.7708, 0.3148, 0.024]),
                SceneItem::with_box("text", "「メニュー>設定」からいつでも変更できます。", [0.187, 0.8094, 0.6278, 0.025]),
                SceneItem::with_box("tile", "静かな意志", [0.0778, 0.4031, 0.2, 0.1125]).with_tile_class("card"),
            ];
            if let Some(pbox) = fee_p {
                items.push(SceneItem::with_box("text", "P", pbox));
            }
            items
        };

        // Live Run #25 W9 raw modal: short option `好調+` (`opt_x0=0.4444`) with in-pill `P` coin (`x=0.413`).
        assert!(verified(&make_items(Some([0.413, 0.3219, 0.0259, 0.0156]), "40", "好調+", "270"), reason, &catalog, &quote));

        // Fail-closed negatives: far-left stray P, right-of-fee P, duplicate pill P, wrong fee/option/balance.
        assert!(!verified(&make_items(Some([0.20, 0.3219, 0.0259, 0.0156]), "40", "好調+", "270"), reason, &catalog, &quote));
        assert!(!verified(&make_items(Some([0.56, 0.3219, 0.0259, 0.0156]), "40", "好調+", "270"), reason, &catalog, &quote));
        let mut dup_p = make_items(Some([0.413, 0.3219, 0.0259, 0.0156]), "40", "好調+", "270");
        dup_p.push(SceneItem::with_box("text", "P", [0.445, 0.3219, 0.0259, 0.0156]));
        assert!(!verified(&dup_p, reason, &catalog, &quote));
        assert!(!verified(&make_items(Some([0.413, 0.3219, 0.0259, 0.0156]), "70", "好調+", "270"), reason, &catalog, &quote));
        assert!(!verified(&make_items(Some([0.413, 0.3219, 0.0259, 0.0156]), "40", "集中+", "270"), reason, &catalog, &quote));
        assert!(!verified(&make_items(Some([0.413, 0.3219, 0.0259, 0.0156]), "40", "好調+", "280"), reason, &catalog, &quote));
    }
}

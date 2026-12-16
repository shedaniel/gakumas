//! A quoted transition is an expectation, never proof that an edit succeeded.
//! The desktop controller separately binds the campaign, tile, previous receipt,
//! before/after frames and a single-use execution token.
use crate::guard::{SceneItem, norm_guard_text as norm};
use crate::sim::CustomCatalog;
use serde::Deserialize;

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
        if self.automatic_preview && (level == 0 || total != entry.max) {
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
        if before.first().map(String::as_str) != Some("好調消費1ターン")
            || lines.first().map(String::as_str) != Some("好調消費0ターン")
            || before[1..] != lines[1..]
            || lines.len() < 2
            || !matches!(&variant.cost, Some((res, 0)) if res == "ExamParameterBuff")
            || quote.automatic_preview
        {
            return false;
        }
        visible = &lines[1..];
    }
    let debit = format!("-{}", quote.cost);
    let debit_p = format!("{debit}P");
    let title = norm(&quote.name);
    let Some(base) = title.strip_suffix('+') else {
        return false;
    };
    let option = norm(&quote.option);
    let required = [
        ("button", "カスタマイズ実行確認"),
        ("text", "Pポイントを消費して以下のカスタマイズを実行します"),
        ("option", option.as_str()),
        ("text", "実行後"),
        ("text", title.as_str()),
        ("tile", base),
        ("button", "→"),
        ("button", "キャンセル"),
        ("button", "実行する"),
    ];
    let mut fields = required.map(|_| None);
    let mut nums = Vec::new();
    let mut effects = Vec::new();
    let mut drink_tiles = Vec::new();
    let mut currency = None;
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
            label == text
                && (kind != "tile" || item.tile_class != "drink")
                && (kind == item.kind
                    || kind == "option" && matches!(item.kind.as_str(), "button" | "text"))
        }) {
            if fields[i].replace(item).is_some() {
                return false;
            }
            continue;
        }
        match (item.kind.as_str(), text.as_str()) {
            ("text" | "button", label)
                if (label == debit || label == debit_p) && projection.is_none() =>
            {
                projection_has_p = label == debit_p;
                projection = Some(item);
            }
            ("tile", _) if item.tile_class == "drink" => drink_tiles.push(item),
            ("text" | "button", "P") if currency.is_none() => currency = Some(item),
            ("text", "重複不可") if unique.is_none() => unique = Some(item),
            ("text", "レッスン中1回") if once.is_none() => once = Some(item),
            ("text", "M") if focus_icon.is_none() => focus_icon = Some(item),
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
            ("text", s) if !s.is_empty() => effects.push((item, text)),
            _ => return false,
        }
    }
    if fields.iter().any(Option::is_none) {
        return false;
    }
    let [
        header,
        payment,
        option,
        result,
        title,
        tile,
        arrow,
        cancel,
        confirm,
    ] = fields.map(Option::unwrap);
    // Filter card-artwork stat badges anchored inside the upper half (or overlapping
    // the top-left corner) of the card tile while keeping the bottom-right cost zone
    // strictly validated as zero_tile.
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
    // Locate the transaction row by its arrow, independently of OCR widget tags.
    let (mut balances, mut other): (Vec<_>, Vec<_>) = nums
        .into_iter()
        .filter(|(item, _)| !in_tile_stat_badge(item))
        .partition(|(item, _)| aligned(arrow, item));
    balances.sort_by(|a, b| a.0.centre()[0].total_cmp(&b.0.centre()[0]));
    other.sort_by(|a, b| a.0.centre()[1].total_cmp(&b.0.centre()[1]));
    let [(hud, balance), (fee, cost)] = other[..] else {
        return false;
    };
    let [(before, from), (after, to)] = balances[..] else {
        return false;
    };
    let ordered = [
        hud, header, payment, option, fee, result, title, arrow, confirm,
    ];
    let [ox, _, ow, _] = option.box_or_default();
    if !(ordered
        .windows(2)
        .all(|p| p[0].centre()[1] < p[1].centre()[1])
        && confirm.state == "primary"
        && cancel.state == "secondary"
        && currency.is_none_or(|p| {
            if aligned(hud, p) && p.centre()[0] < hud.centre()[0] {
                return true;
            }
            // A segmented HUD background can group the P glyph with the HP row.
            // It must sit between the signed projection and the actual balance.
            let [x, y, w, h] = p.box_or_default();
            !projection_has_p
                && projection.is_some_and(|fee| {
                    let [fx, _, fw, _] = fee.box_or_default();
                    (fx + fw - x).abs() < w * 0.1 && aligned(fee, p)
                }) && x + w < hud.box_or_default()[0]
                && w < hud.box_or_default()[2]
                && (f64::from(y)..=f64::from(y + h)).contains(&hud.centre()[1])
                && y + h < header.box_or_default()[1]
        })
        && cancel.centre()[0] < confirm.centre()[0]
        && aligned(confirm, cancel)
        && aligned(arrow, before)
        && aligned(arrow, after)
        && before.centre()[0] < arrow.centre()[0]
        && arrow.centre()[0] < after.centre()[0]
        && projection.map_or(quote.automatic_preview, |p| {
            p.centre()[1] < header.centre()[1]
        })
        && tile.centre()[0] < title.centre()[0]
        && tile.centre()[1] > result.centre()[1]
        && tile.centre()[1] < arrow.centre()[1]
        && (f64::from(ox)..=f64::from(ox + ow)).contains(&fee.centre()[0])
        && balance == quote.balance
        && from == balance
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
                || el.centre()[1] >= arrow.centre()[1]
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
    effects.sort_by(|a, b| a.0.centre()[1].total_cmp(&b.0.centre()[1]));
    let mut rows: Vec<Vec<(&SceneItem, String)>> = Vec::new();
    for (item, text) in effects {
        let [x, y] = item.centre();
        if x <= f64::from(tile.box_or_default()[0] + tile.box_or_default()[2])
            || y <= title.centre()[1]
            || y >= arrow.centre()[1]
        {
            return false;
        }
        if !rows.last().is_some_and(|row| aligned(row[0].0, item)) {
            rows.push(Vec::new());
        }
        rows.last_mut().unwrap().push((item, text));
    }
    if rows.len() != visible.len() {
        return false;
    }
    rows.iter_mut().zip(visible).all(|(row, line)| {
        row.sort_by(|a, b| a.0.centre()[0].total_cmp(&b.0.centre()[0]));
        row.windows(2)
            .all(|p| p[0].0.centre()[0] < p[1].0.centre()[0])
            && row.iter().map(|(_, t)| t.as_str()).collect::<String>() == norm(line)
    })
}

//! Text normalization, fuzzy OCR matching, element finders, and pure-Rust pattern matchers.

use crate::guard::{SceneItem, norm_guard_text};
use crate::ocr_norm::{TextNormOptions, normalize_text};
use gk_produce::master::sequence_matcher_ratio;

use super::types::*;

// ───────────────────────────── rounding & text helpers ─────────────────────────────

/// Normalize OCR text matching Python `produce._clean` = `norm(fix_ocr(text))`.
pub fn clean_text(text: &str) -> String {
    norm_guard_text(text)
}

/// Normalize scene text matching Python `scene.norm(text)` (NFKC + `OCR_FIXES`, strip spaces, no `KATA_TA`).
pub fn norm_scene_text(text: &str) -> String {
    normalize_text(text, &TextNormOptions::SCENE_STRIP_SPACES)
}

/// Canonical comparison key matching Python `road.name_key(text)`.
pub fn name_key(text: &str, apply_fix_ocr: bool) -> String {
    let base = if apply_fix_ocr {
        clean_text(text)
    } else {
        norm_scene_text(text)
    };
    let upper = base.replace('！', "!").replace('＋', "+").to_uppercase();
    let chars: Vec<char> = upper.chars().collect();
    let mut out = String::with_capacity(upper.len());
    for (i, &c) in chars.iter().enumerate() {
        if matches!(c, '一' | '—' | '―' | '−')
            && i > 0
            && ('\u{30A1}'..='\u{30F6}').contains(&chars[i - 1])
        {
            out.push('ー');
        } else {
            out.push(c);
        }
    }
    out
}

/// OCR-tolerant substring/similarity check matching `gk.agent.scene.like(text, word)`.
pub fn like_text(text: &str, word: &str) -> bool {
    let t = norm_scene_text(text);
    let w = norm_scene_text(word);
    !t.is_empty() && (t.contains(&w) || sequence_matcher_ratio(&t, &w) >= 0.7)
}

pub(super) fn ascii_digits(s: &str) -> String {
    norm_scene_text(s)
        .chars()
        .filter(|c| c.is_ascii_digit())
        .collect()
}

pub(super) fn char_edit_distance(a: &[char], b: &[char]) -> usize {
    let m = b.len();
    let mut prev: Vec<usize> = (0..=m).collect();
    let mut cur = vec![0; m + 1];
    for &ca in a {
        cur[0] = prev[0] + 1;
        for (j, &cb) in b.iter().enumerate() {
            let cost = usize::from(ca != cb);
            cur[j + 1] = (prev[j + 1] + 1).min(cur[j] + 1).min(prev[j] + cost);
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    prev[m]
}

/// Digit-strict OCR similarity over [`gk_produce::resolve::fold_key`], keeping `< 5`-char labels exact.
pub fn ocr_similar(a: &str, b: &str) -> bool {
    if ascii_digits(a) != ascii_digits(b) {
        return false;
    }
    let fa = gk_produce::resolve::fold_key(a);
    let fb = gk_produce::resolve::fold_key(b);
    if fa.is_empty() || fb.is_empty() {
        return false;
    }
    if fa == fb {
        return true;
    }
    let ac: Vec<char> = fa.chars().collect();
    let bc: Vec<char> = fb.chars().collect();
    let min_len = ac.len().min(bc.len());
    let max_len = ac.len().max(bc.len());
    if max_len < 5 || min_len < 4 {
        return false;
    }
    let d = char_edit_distance(&ac, &bc);
    (max_len <= 8 && d <= 1) || (max_len >= 9 && d <= 2 && sequence_matcher_ratio(&fa, &fb) >= 0.80)
}

/// Digit-strict 1-edit tolerance for whole `>= 4`-char UI tile labels over [`gk_produce::resolve::fold_key`].
pub fn ocr_close_label(text: &str, expected: &str) -> bool {
    if ascii_digits(text) != ascii_digits(expected) {
        return false;
    }
    let ft = gk_produce::resolve::fold_key(text);
    let fe = gk_produce::resolve::fold_key(expected);
    if ft.is_empty() || fe.is_empty() {
        return false;
    }
    if ft == fe {
        return true;
    }
    let tc: Vec<char> = ft.chars().collect();
    let ec: Vec<char> = fe.chars().collect();
    ec.len() >= 4 && tc.len().abs_diff(ec.len()) <= 1 && char_edit_distance(&tc, &ec) <= 1
}


pub(super) fn find_el(items: &[SceneItem], word: &str, kinds: &[&str]) -> Option<usize> {
    let target = norm_scene_text(word);
    let mut first: Option<usize> = None;
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        if like_text(&e.text, word) {
            if norm_scene_text(&e.text) == target {
                return Some(i);
            }
            if first.is_none() {
                first = Some(i);
            }
        }
    }
    first
}

pub(super) fn find_any(items: &[SceneItem], words: &[&str], kinds: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &w in words {
        if let Some(idx) = find_el(items, w, kinds) {
            return Some(idx);
        }
    }
    None
}

pub(super) fn find_exact_or_contains(items: &[SceneItem], words: &[&str], kinds: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for (i, e) in items.iter().enumerate() {
        if !kinds.contains(&e.kind.as_str()) {
            continue;
        }
        let ct = clean_text(&e.text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    None
}

/// Find the active consult / 特別指導 exit button, never matching dimmed `…終了確認` modal headers.
///
/// Falls back to a dimmed bottom-right footer button (`cx >= 0.65 && cy >= 0.78`, e.g. `×終了`
/// behind a post-purchase item-acquired overlay scrim on Android) when no active exit button is
/// present, still excluding `…終了確認` modal headers.
pub fn find_consult_exit(items: &[SceneItem], words: &[&str]) -> Option<UiTarget> {
    find_consult_exit_idx(items, words).map(|i| UiTarget::from_item(i, &items[i]))
}

pub(super) fn find_consult_exit_idx(items: &[SceneItem], words: &[&str]) -> Option<usize> {
    let targets: Vec<String> = words.iter().map(|w| clean_text(w)).collect();
    let eligible: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            BUTTON_TEXT_ICON_KINDS.contains(&e.kind.as_str())
                && e.state != "dim"
                && !clean_text(&e.text).contains("終了確認")
        })
        .map(|(i, _)| i)
        .collect();
    for &i in &eligible {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &i in &eligible {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    // Fallback: bottom-right consult footer `×終了` / `終了` button that is temporarily dimmed
    // (e.g. behind a post-purchase drink/card reveal scrim or low-contrast Android pill).
    let dimmed_footer: Vec<usize> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let [cx, cy] = e.centre();
            let ct = clean_text(&e.text);
            e.kind == "button"
                && e.state == "dim"
                && cx >= 0.65
                && cy >= 0.78
                && !ct.contains("終了確認")
                && ct.chars().count() <= 10
        })
        .map(|(i, _)| i)
        .collect();
    for &i in &dimmed_footer {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| t == &ct) {
            return Some(i);
        }
    }
    for &i in &dimmed_footer {
        let ct = clean_text(&items[i].text);
        if targets.iter().any(|t| !t.is_empty() && ct.contains(t.as_str())) {
            return Some(i);
        }
    }
    None
}

/// Return an explicit reward/gift banner element in the main body (`0.25 <= cy <= 0.80`).
///
/// Never matches top-left header pills (`cy < 0.15`) or negative labels like `受け取らない`.
pub fn find_supply_gift_target(items: &[SceneItem]) -> Option<UiTarget> {
    let candidates: Vec<(usize, &SceneItem)> = items
        .iter()
        .enumerate()
        .filter(|(_, e)| {
            let cy = e.centre()[1];
            matches!(e.kind.as_str(), "button" | "text" | "icon" | "tile")
                && e.state != "dim"
                && (0.25..=0.80).contains(&cy)
                && !clean_text(&e.text).contains("受け取らない")
        })
        .collect();
    for &marker in SUPPLY_GIFT_BANNER_MARKERS {
        let cm = clean_text(marker);
        for &(i, e) in &candidates {
            if clean_text(&e.text) == cm {
                return Some(UiTarget::from_item(i, e));
            }
        }
    }
    for &marker in SUPPLY_GIFT_BANNER_MARKERS {
        let cm = clean_text(marker);
        for &(i, e) in &candidates {
            if clean_text(&e.text).contains(&cm) {
                return Some(UiTarget::from_item(i, e));
            }
        }
    }
    None
}

pub(super) fn is_oshigoto_subscreen_view(items: &[SceneItem]) -> bool {
    let has_oshigoto_header = items.iter().any(|e| {
        let [cx, cy] = e.centre();
        let b = e.box_or_default();
        (cy < 0.10 || (b[1] as f64) < 0.10) && cx < 0.45 && clean_text(&e.text).contains("お仕事")
    });
    if !has_oshigoto_header {
        return false;
    }
    items.iter().any(|e| {
        let cy = e.centre()[1];
        let b = e.box_or_default();
        if cy < 0.85 && (b[1] as f64) < 0.85 {
            return false;
        }
        let low = clean_text(&e.text).to_lowercase();
        matches!(low.as_str(), "home" | "back" | "ホーム" | "戻る")
    })
}

pub(super) fn all_clean_texts(items: &[SceneItem]) -> Vec<String> {
    items
        .iter()
        .map(|e| clean_text(&e.text))
        .filter(|s| !s.is_empty())
        .collect()
}

pub(super) fn is_home_view(items: &[SceneItem]) -> bool {
    if items.iter().any(|e| e.kind == "dialog") {
        return false;
    }
    find_el(items, "プロデュース", DEFAULT_FIND_KINDS).is_some()
        && (find_el(items, "ミッション", DEFAULT_FIND_KINDS).is_some()
            || find_el(items, "プレゼント", DEFAULT_FIND_KINDS).is_some())
}

pub(super) fn is_battle_skip_control(item: &SceneItem) -> bool {
    let up = clean_text(&item.text).to_uppercase();
    let trimmed = up.trim();
    if trimmed.is_empty() || trimmed.chars().count() > 8 {
        return false;
    }
    let [cx, cy] = item.centre();
    if !(cx >= 0.70 && (0.45..=0.80).contains(&cy)) {
        return false;
    }
    let first = trimmed.split_whitespace().next().unwrap_or("");
    matches!(trimmed, "SKIP" | "スキップ")
        || matches!(first, "SKIP" | "スキップ")
        || (trimmed.starts_with("SKIP") && trimmed.chars().count() <= 6)
}

pub(super) fn road_in_battle(items: &[SceneItem]) -> bool {
    let text: String = items.iter().map(|e| norm_scene_text(&e.text)).collect();
    let has_skip = items.iter().any(is_battle_skip_control)
        || find_el(items, "SKIP", DEFAULT_FIND_KINDS).is_some();
    has_skip
        && (text.contains("残りター")
            || text.contains("残り夕")
            || text.contains("残ター")
            || text.contains("残夕")
            || has_battle_rank_re(&text))
}

// ───────────────────────────── pure-Rust pattern matchers ─────────────────────────────

pub(super) fn is_pure_int(s: &str, min_digits: usize, max_digits: usize) -> bool {
    let len = s.len();
    len >= min_digits && len <= max_digits && s.bytes().all(|b| b.is_ascii_digit())
}

/// Matches `\d(st|nd|rd|th)` (case-insensitive).
pub(super) fn has_battle_rank_re(s: &str) -> bool {
    let bytes = s.as_bytes();
    if bytes.len() < 3 {
        return false;
    }
    for i in 0..bytes.len() - 2 {
        if bytes[i].is_ascii_digit() {
            let a = bytes[i + 1].to_ascii_lowercase();
            let b = bytes[i + 2].to_ascii_lowercase();
            if matches!((a, b), (b's', b't') | (b'n', b'd') | (b'r', b'd') | (b't', b'h')) {
                return true;
            }
        }
    }
    false
}

/// Matches `\d[\d,]*\s*Pt` (case-insensitive).
pub(super) fn has_pt_score_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        let mut j = i + 1;
        while j < n && (chars[j].is_ascii_digit() || chars[j] == ',') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j + 1 < n
            && chars[j].eq_ignore_ascii_case(&'p')
            && chars[j + 1].eq_ignore_ascii_case(&'t')
        {
            return true;
        }
    }
    false
}

/// Matches `(?:CLEAR|PERFECT)\s*.{0,2}で` (case-insensitive).
pub(super) fn has_top_hud_lesson_target_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let kw_len = if starts_with_ascii_ci(&chars, i, "CLEAR") {
            5
        } else if starts_with_ascii_ci(&chars, i, "PERFECT") {
            7
        } else {
            continue;
        };
        let mut j = i + kw_len;
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        for skip in 0..=2 {
            if j + skip < n && chars[j + skip] == 'で' {
                return true;
            }
        }
    }
    false
}

pub(super) fn starts_with_ascii_ci(chars: &[char], idx: usize, kw: &str) -> bool {
    let kb = kw.as_bytes();
    if idx + kb.len() > chars.len() {
        return false;
    }
    for (k, &b) in kb.iter().enumerate() {
        if !chars[idx + k].eq_ignore_ascii_case(&(b as char)) {
            return false;
        }
    }
    true
}

pub(super) fn starts_with_str(chars: &[char], idx: usize, pat: &str) -> Option<usize> {
    let mut j = idx;
    for pc in pat.chars() {
        if j >= chars.len() || chars[j] != pc {
            return None;
        }
        j += 1;
    }
    Some(j)
}

pub(super) fn read_uint_digits(chars: &[char], start: usize, min_d: usize, max_d: usize) -> Option<(i32, usize)> {
    let mut j = start;
    let mut val: i32 = 0;
    let mut count = 0usize;
    while j < chars.len() && chars[j].is_ascii_digit() && count < max_d {
        val = val * 10 + (chars[j] as u8 - b'0') as i32;
        j += 1;
        count += 1;
    }
    if count >= min_d {
        Some((val, j))
    } else {
        None
    }
}

/// Matches `(?<!\d)(\d{1,4})\s*(?:Pポイント|Ppt|P)(?![A-Za-z])`.
/// Returns `Some((value, start_char, end_char))`.
pub(super) fn find_price_p_re(s: &str) -> Option<(i32, usize, usize)> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        if i > 0 && chars[i - 1].is_ascii_digit() {
            continue;
        }
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        let dcount = j - i;
        if !(1..=4).contains(&dcount) {
            continue;
        }
        let val: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        for unit in ["Pポイント", "Ppt", "P"] {
            if let Some(end) = starts_with_str(&chars, k, unit) {
                if end == n || !chars[end].is_ascii_alphabetic() {
                    return Some((val, i, end));
                }
            }
        }
    }
    None
}

pub(super) fn fullmatch_price_p_re(s: &str) -> bool {
    let len = s.chars().count();
    matches!(find_price_p_re(s), Some((_, 0, end)) if end == len)
}

/// Matches `(?:所持)?Pポイント\s*[:：]?\s*(\d{1,5})`.
pub(super) fn find_ppoint_label_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let after = starts_with_str(&chars, i, "所持Pポイント")
            .or_else(|| starts_with_str(&chars, i, "Pポイント"));
        let Some(mut j) = after else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], ':' | '：') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, _)) = read_uint_digits(&chars, j, 1, 5) {
            return Some(val);
        }
    }
    None
}

/// Matches `(?<!\d)(\d{1,5})\s*(?:Pポイント|Ppt)(?![A-Za-z])`, excluding shortfall/cost/delta
/// phrases such as `5Pポイント不足`, `50Pポイント消費`, `100Pポイント獲得`, or `+50Pポイント`.
pub(super) fn find_ppoint_trailing_re(s: &str) -> Option<i32> {
    const NON_BALANCE_SUFFIXES: [&str; 12] = [
        "不足",
        "消費",
        "を消費",
        "必要",
        "獲得",
        "を獲得",
        "使用",
        "を使用",
        "減少",
        "増加",
        "アップ",
        "ダウン",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit()
            || (i > 0
                && (chars[i - 1].is_ascii_digit()
                    || matches!(chars[i - 1], '+' | '-' | '＋' | '－')))
        {
            continue;
        }
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if !(1..=5).contains(&(j - i)) {
            continue;
        }
        let val: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        for unit in ["Pポイント", "Ppt"] {
            if let Some(mut end) = starts_with_str(&chars, k, unit) {
                if end < n && chars[end].is_ascii_alphabetic() {
                    continue;
                }
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if NON_BALANCE_SUFFIXES
                    .iter()
                    .any(|suf| starts_with_str(&chars, end, suf).is_some())
                {
                    continue;
                }
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(?:^|[^A-Za-z0-9])P\s*[:：]?\s*(\d{1,5})(?!\d)`.
pub(super) fn find_ppoint_short_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if chars[i] != 'P' {
            continue;
        }
        if i > 0 && chars[i - 1].is_ascii_alphanumeric() {
            continue;
        }
        let mut j = i + 1;
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], ':' | '：') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, end)) = read_uint_digits(&chars, j, 1, 5) {
            if end == n || !chars[end].is_ascii_digit() {
                return Some(val);
            }
        }
    }
    None
}

/// Normalize fullwidth ASCII/currency symbols to ASCII while preserving whitespace boundaries.
pub(super) fn nfkc_preserve_spaces(raw: &str) -> String {
    normalize_text(raw, &TextNormOptions::NFKC_PRESERVE_SPACES)
}

/// Parses a merged top-HUD stamina + P-point pill (e.g. `'45/45 370'`).
pub(super) fn parse_merged_hud_stamina_pp(raw: &str) -> Option<(i32, i32, i32)> {
    let norm = nfkc_preserve_spaces(raw);
    let toks: Vec<&str> = norm.split_whitespace().collect();
    let (stam_tok, pp_tok) = match toks.as_slice() {
        [a, b] => (*a, *b),
        [a, mid, b] if matches!(*mid, "P" | "℗" | "©" | "®") => (*a, *b),
        _ => return None,
    };
    let (cur_s, mx_s) = stam_tok.split_once('/')?;
    if !is_pure_int(cur_s, 1, 3) || !is_pure_int(mx_s, 1, 3) {
        return None;
    }
    let cur: i32 = cur_s.parse().ok()?;
    let mx: i32 = mx_s.parse().ok()?;
    if !(0 <= cur && cur <= mx && (10..=250).contains(&mx)) {
        return None;
    }
    let pp_stem = pp_tok
        .strip_prefix("Pポイント")
        .or_else(|| pp_tok.strip_prefix("Ppt"))
        .or_else(|| pp_tok.strip_prefix('P'))
        .or_else(|| pp_tok.strip_suffix("Pポイント"))
        .or_else(|| pp_tok.strip_suffix("Ppt"))
        .or_else(|| pp_tok.strip_suffix('P'))
        .unwrap_or(pp_tok);
    if !is_pure_int(pp_stem, 1, 4) {
        return None;
    }
    let pp: i32 = pp_stem.parse().ok()?;
    Some((cur, mx, pp))
}

/// Recovers top-HUD stamina when OCR misreads `/` as `1`/`7`/`I`/`l`/`|` (e.g. `'33745'` -> `33/45`).
pub(super) fn parse_slash_misread_stamina(raw: &str) -> Option<(i32, i32)> {
    let norm = nfkc_preserve_spaces(raw);
    if norm.chars().any(char::is_whitespace) {
        return None;
    }
    let chars: Vec<char> = norm.chars().collect();
    if !(4..=5).contains(&chars.len()) {
        return None;
    }
    let sep = chars.len() - 3;
    if !matches!(chars[sep], '1' | '7' | 'I' | 'l' | '|') {
        return None;
    }
    if !chars[..sep].iter().all(char::is_ascii_digit)
        || !chars[sep + 1..].iter().all(char::is_ascii_digit)
    {
        return None;
    }
    if sep == 2 && chars[0] == '0' {
        return None;
    }
    let cur: i32 = chars[..sep].iter().collect::<String>().parse().ok()?;
    let cap: i32 = chars[sep + 1..].iter().collect::<String>().parse().ok()?;
    if (30..=85).contains(&cap) && (0..=cap).contains(&cur) {
        Some((cur, cap))
    } else {
        None
    }
}

/// Anchor-relative top-HUD bar check (zero hardcoded coordinates).
///
/// When `upper_half_only` is true, requires `item` to lie in the upper stamina row
/// of the top HUD bar (above the P-point row directly underneath it).
pub(super) fn is_top_hud_bar_item(item: &SceneItem, items: &[SceneItem], upper_half_only: bool) -> bool {
    let Some([ix, iy, iw, ih]) = item.box_xywh.map(|b| b.map(f64::from)) else {
        return !upper_half_only;
    };
    if iw <= 0.0 || ih <= 0.0 {
        return false;
    }
    let icx = ix + iw / 2.0;
    let icy = iy + ih / 2.0;

    let mut hud_top = f64::INFINITY;
    let mut hud_bot = f64::NEG_INFINITY;
    let mut left_anchor_right: Option<f64> = None;
    let mut right_anchor_left: Option<f64> = None;

    for other in items {
        let Some([ox, oy, ow, oh]) = other.box_xywh.map(|b| b.map(f64::from)) else {
            continue;
        };
        if ow <= 0.0 || oh <= 0.0 {
            continue;
        }
        let ct = clean_text(&other.text);
        let is_criteria = ct.contains("審査基準")
            || ct.contains("審查基準")
            || ct.contains("審査基准")
            || ct.contains("審查基准");
        let is_left_hdr = other.kind == "button"
            && (ct == "相談"
                || ct.contains("特別指導")
                || ct.contains("中間まで")
                || ct.contains("最終まで")
                || ct == "授業"
                || ct == "お出かけ"
                || ct == "おでかけ"
                || ct == "活動支給"
                || ct.contains("レッスン"));
        if is_criteria {
            hud_top = hud_top.min(oy);
            hud_bot = hud_bot.max(oy + oh);
            right_anchor_left = Some(right_anchor_left.map_or(ox, |r| r.min(ox)));
        } else if is_left_hdr {
            // Only consider a header button aligned near the top of the scene, not lower schedule cards.
            let is_top_btn = !items.iter().any(|above| {
                above.box_xywh.is_some_and(|ab| {
                    let ay = f64::from(ab[1]);
                    let ah = f64::from(ab[3]);
                    ah > 0.0 && ay + ah < oy - oh * 0.5
                })
            });
            if is_top_btn {
                hud_top = hud_top.min(oy);
                hud_bot = hud_bot.max(oy + oh);
                left_anchor_right = Some(left_anchor_right.map_or(ox + ow, |l| l.max(ox + ow)));
            }
        }
    }

    let has_pp_below = || {
        items.iter().any(|other| {
            if std::ptr::eq(item, other) {
                return false;
            }
            let Some([ox, oy, ow, oh]) = other.box_xywh.map(|b| b.map(f64::from)) else {
                return false;
            };
            if ow <= 0.0 || oh <= 0.0 {
                return false;
            }
            let oct = clean_text(&other.text);
            let ocx = ox + ow / 2.0;
            let ocy = oy + oh / 2.0;
            is_pure_int(&oct, 1, 4)
                && (ocx - icx).abs() <= iw.max(ow) * 0.75
                && ocy > icy
                && ocy - icy <= ih.max(oh) * 3.0
        })
    };

    if hud_top.is_finite() && hud_bot > hud_top {
        let hud_h = hud_bot - hud_top;
        let horiz_ok = right_anchor_left.is_none_or(|rx| icx < rx)
            && left_anchor_right.is_none_or(|lx| icx > lx - iw * 0.25);
        if !horiz_ok {
            return false;
        }
        if upper_half_only {
            if icy >= hud_top && icy <= hud_top + hud_h * 0.68 {
                return true;
            }
            // When the only flanking HUD anchor is a single-line text label (e.g. `審査基準`
            // read as `text` rather than the full 2-row HUD button), `hud_bot` only reaches
            // the bottom of that top caption, whereas the stamina row sits slightly lower
            // (overlapping `hud_top..=hud_bot`) with the P-point integer directly underneath.
            return hud_h < ih * 1.5 && iy <= hud_bot && icy >= hud_top && has_pp_below();
        }
        return iy <= hud_bot && icy >= hud_top && icy <= hud_bot + hud_h * 0.25;
    }

    // Fallback without flanking header anchors: must sit at the top of the scene
    // (no non-HUD element strictly above it).
    let has_element_strictly_above = items.iter().any(|other| {
        other.box_xywh.is_some_and(|ob| {
            let oy = f64::from(ob[1]);
            let oh = f64::from(ob[3]);
            oh > 0.0 && oy + oh < iy - ih * 0.25
        })
    });
    if has_element_strictly_above {
        return false;
    }
    if !upper_half_only {
        return true;
    }
    // For slash-misread stamina without flanking HUD anchors, corroborate with an adjacent
    // P-point integer directly underneath or a multi-row scene where `item` is at the top.
    has_pp_below()
}

/// Matches `(?:体力\s*[:：]?\s*)?(\d{1,3})\s*[/／]\s*(\d{1,3})`.
pub(super) fn find_stamina_re(s: &str) -> Option<(i32, i32)> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        // Check greedily (1..=3 digits)
        let mut j = i;
        while j < n && chars[j].is_ascii_digit() && j - i < 3 {
            j += 1;
        }
        let cur: i32 = chars[i..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        let mut k = j;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if k >= n || !matches!(chars[k], '/' | '／') {
            continue;
        }
        k += 1;
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if let Some((mx, _)) = read_uint_digits(&chars, k, 1, 3) {
            return Some((cur, mx));
        }
    }
    None
}

/// Matches `(?:<prefix>(?:試験)?まで(?:あと|残り)?\s*(\d{1,2})\s*週|(\d{1,2})\s*週\s*<prefix>(?:試験)?まで)`.
pub(super) fn find_exam_weeks_re(s: &str, prefix: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        // Branch 1: prefix + optional 試験 + まで + optional (あと|残り) + \s* + (\d{1,2}) + \s* + 週
        if let Some(mut j) = starts_with_str(&chars, i, prefix) {
            if let Some(after_shiken) = starts_with_str(&chars, j, "試験") {
                j = after_shiken;
            }
            if let Some(mut k) = starts_with_str(&chars, j, "まで") {
                if let Some(after_rem) = starts_with_str(&chars, k, "あと")
                    .or_else(|| starts_with_str(&chars, k, "残り"))
                {
                    k = after_rem;
                }
                while k < n && chars[k].is_whitespace() {
                    k += 1;
                }
                if let Some((val, mut end)) = read_uint_digits(&chars, k, 1, 2) {
                    while end < n && chars[end].is_whitespace() {
                        end += 1;
                    }
                    if end < n && chars[end] == '週' {
                        return Some(val as u32);
                    }
                }
            }
        }
        // Branch 2: (\d{1,2})\s*週\s*prefix(?:試験)?まで
        if chars[i].is_ascii_digit() {
            if let Some((val, mut j)) = read_uint_digits(&chars, i, 1, 2) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < n && chars[j] == '週' {
                    j += 1;
                    while j < n && chars[j].is_whitespace() {
                        j += 1;
                    }
                    if let Some(mut k) = starts_with_str(&chars, j, prefix) {
                        if let Some(after_shiken) = starts_with_str(&chars, k, "試験") {
                            k = after_shiken;
                        }
                        if starts_with_str(&chars, k, "まで").is_some() {
                            return Some(val as u32);
                        }
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?:残り|あと)\s*(\d{1,2})\s*週`.
pub(super) fn find_remaining_weeks_re(s: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "残り")
            .or_else(|| starts_with_str(&chars, i, "あと"))
        else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 2) {
            while end < n && chars[end].is_whitespace() {
                end += 1;
            }
            if end < n && chars[end] == '週' {
                return Some(val as u32);
            }
        }
    }
    None
}

/// Matches `(?:(\d{1,2})\s*週目|WEEK\s*(\d{1,2}))` (case-insensitive).
pub(super) fn find_week_num_re(s: &str) -> Option<u32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if chars[i].is_ascii_digit() {
            if let Some((val, mut j)) = read_uint_digits(&chars, i, 1, 2) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if starts_with_str(&chars, j, "週目").is_some() {
                    return Some(val as u32);
                }
            }
        }
        if starts_with_ascii_ci(&chars, i, "WEEK") {
            let mut j = i + 4;
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, _)) = read_uint_digits(&chars, j, 1, 2) {
                return Some(val as u32);
            }
        }
    }
    None
}

/// Matches `受け取る.{0,max_gap}(?:targets...).*選`.
pub(super) fn matches_receive_pick_prompt(s: &str, max_gap: usize, targets: &[&str]) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(after_recv) = starts_with_str(&chars, i, "受け取る") else {
            continue;
        };
        let limit = (after_recv + max_gap).min(n);
        for j in after_recv..=limit {
            for &tgt in targets {
                if let Some(after_tgt) = starts_with_str(&chars, j, tgt) {
                    if chars[after_tgt..].contains(&'選') {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// Matches `(?:Pドリンク|Pドリン|ドリンク).*受け取らない`.
pub(super) fn matches_drink_skip_prompt(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for pat in ["Pドリンク", "Pドリン", "ドリンク"] {
            if let Some(after) = starts_with_str(&chars, i, pat) {
                let tail: String = chars[after..].iter().collect();
                if tail.contains("受け取らない") {
                    return true;
                }
            }
        }
    }
    false
}

/// Matches `(?:Vo|Da|Vi)\.?が\d+上昇`.
pub(super) fn matches_stat_gain_popup_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "Vo")
            .or_else(|| starts_with_str(&chars, i, "Da"))
            .or_else(|| starts_with_str(&chars, i, "Vi"))
        else {
            continue;
        };
        if j < n && chars[j] == '.' {
            j += 1;
        }
        if j >= n || chars[j] != 'が' {
            continue;
        }
        j += 1;
        let dstart = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j > dstart && starts_with_str(&chars, j, "上昇").is_some() {
            return true;
        }
    }
    false
}

/// Matches `(?:体力|Vo|Da|Vi|ボーカル|ダンス|ビジュアル|Pポイント|やる気|好印象|集中)\s*[+\-＋－]\s*\d+`.
pub(super) fn matches_event_delta_re(s: &str) -> bool {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    const KEYS: &[&str] = &[
        "体力",
        "Vo",
        "Da",
        "Vi",
        "ボーカル",
        "ダンス",
        "ビジュアル",
        "Pポイント",
        "やる気",
        "好印象",
        "集中",
    ];
    for i in 0..n {
        for &kw in KEYS {
            if let Some(mut j) = starts_with_str(&chars, i, kw) {
                while j < n && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < n && matches!(chars[j], '+' | '-' | '＋' | '－') {
                    j += 1;
                    while j < n && chars[j].is_whitespace() {
                        j += 1;
                    }
                    if j < n && chars[j].is_ascii_digit() {
                        return true;
                    }
                }
            }
        }
    }
    false
}

/// Matches `あと\s*(\d+)\s*(?:個|つ)?\s*選択`.
pub(super) fn find_overflow_remaining_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(mut j) = starts_with_str(&chars, i, "あと") else {
            continue;
        };
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        let dstart = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j == dstart {
            continue;
        }
        let val: i32 = chars[dstart..j]
            .iter()
            .fold(0, |acc, &c| acc * 10 + (c as u8 - b'0') as i32);
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if j < n && matches!(chars[j], '個' | 'つ') {
            j += 1;
        }
        while j < n && chars[j].is_whitespace() {
            j += 1;
        }
        if starts_with_str(&chars, j, "選択").is_some() {
            return Some(val);
        }
    }
    None
}

/// Matches `(?:Vo|VO|ボーカル)\s*[:：]?\s*(\d{1,4})(?!\s*[%％])` (or Da/Vi variants).
pub(super) fn find_stat_inline(s: &str, labels: &[&str]) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &lbl in labels {
            let Some(mut j) = starts_with_str(&chars, i, lbl) else {
                continue;
            };
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 4) {
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if end < n && matches!(chars[end], '%' | '％') {
                    continue;
                }
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(?<![a-z])<tok>(?![a-z])` on lowercase ASCII.
pub(super) fn has_ascii_word(low: &str, tok: &str) -> bool {
    let bytes = low.as_bytes();
    let tb = tok.as_bytes();
    if bytes.len() < tb.len() {
        return false;
    }
    for i in 0..=bytes.len() - tb.len() {
        if &bytes[i..i + tb.len()] == tb {
            let prev_ok = i == 0 || !bytes[i - 1].is_ascii_lowercase();
            let next_ok = i + tb.len() == bytes.len() || !bytes[i + tb.len()].is_ascii_lowercase();
            if prev_ok && next_ok {
                return true;
            }
        }
    }
    false
}

/// Matches `(?:評価ランク|最終評価|総合評価|ランク)\s*[:：]?\s*(SS\+|...|F)(?![A-Za-z])`.
pub(super) fn find_rank_labeled_re(s: &str) -> Option<String> {
    const PREFIXES: &[&str] = &["評価ランク", "最終評価", "総合評価", "ランク"];
    const RANKS: &[&str] = &[
        "SS+", "SS", "S+", "S", "A+", "A", "B+", "B", "C+", "C", "D+", "D", "E+", "E", "F+", "F",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &pref in PREFIXES {
            let Some(mut j) = starts_with_str(&chars, i, pref) else {
                continue;
            };
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            for &rk in RANKS {
                if let Some(end) = starts_with_str(&chars, j, rk) {
                    if end == n || !chars[end].is_ascii_alphabetic() {
                        return Some(rk.to_string());
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?<![A-Za-z])(SS\+|SS|S\+|S|A\+|A|B\+|B|C\+|C)(?![A-Za-z])`.
pub(super) fn find_rank_re(s: &str) -> Option<String> {
    const RANKS: &[&str] = &["SS+", "SS", "S+", "S", "A+", "A", "B+", "B", "C+", "C"];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if i > 0 && chars[i - 1].is_ascii_alphabetic() {
            continue;
        }
        for &rk in RANKS {
            if let Some(end) = starts_with_str(&chars, i, rk) {
                if end == n || !chars[end].is_ascii_alphabetic() {
                    return Some(rk.to_string());
                }
            }
        }
    }
    None
}

pub(super) fn parse_comma_int(chars: &[char], start: usize, min_tail: usize, max_tail: usize) -> Option<(i64, usize)> {
    let n = chars.len();
    if start >= n || !chars[start].is_ascii_digit() {
        return None;
    }
    let mut j = start + 1;
    while j < n && (chars[j].is_ascii_digit() || chars[j] == ',') && (j - start - 1) < max_tail {
        j += 1;
    }
    let tail_len = j - start - 1;
    if tail_len < min_tail {
        return None;
    }
    let digits: String = chars[start..j].iter().filter(|&&c| c != ',').collect();
    digits.parse::<i64>().ok().map(|v| (v, j))
}

/// Matches `(?:最終プロデュース評価|最終評価|総合評価|評価値|スコア|Pt)\D{0,6}(\d[\d,]{2,7})`.
pub(super) fn find_score_re(s: &str) -> Option<i64> {
    const PREFIXES: &[&str] = &[
        "最終プロデュース評価",
        "最終評価",
        "総合評価",
        "評価値",
        "スコア",
        "Pt",
    ];
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        for &pref in PREFIXES {
            let Some(after) = starts_with_str(&chars, i, pref) else {
                continue;
            };
            let mut j = after;
            let mut skipped = 0usize;
            while j < n && !chars[j].is_ascii_digit() && skipped < 6 {
                j += 1;
                skipped += 1;
            }
            if let Some((val, _)) = parse_comma_int(&chars, j, 2, 7) {
                return Some(val);
            }
        }
    }
    None
}

/// Matches `(\d[\d,]{2,7})\s*Pt` (case-insensitive).
pub(super) fn find_pt_score_value(s: &str) -> Option<i64> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        if !chars[i].is_ascii_digit() {
            continue;
        }
        if let Some((val, mut end)) = parse_comma_int(&chars, i, 2, 7) {
            while end < n && chars[end].is_whitespace() {
                end += 1;
            }
            if end + 1 < n
                && chars[end].eq_ignore_ascii_case(&'p')
                && chars[end + 1].eq_ignore_ascii_case(&'t')
            {
                return Some(val);
            }
        }
    }
    None
}

/// Matches `^(?:\d{1,3},\d{3}|\d{3,6})$`.
pub(super) fn is_standalone_score_re(s: &str) -> bool {
    let bytes = s.as_bytes();
    if (3..=6).contains(&bytes.len()) && bytes.iter().all(|b| b.is_ascii_digit()) {
        return true;
    }
    if let Some(comma) = bytes.iter().position(|&b| b == b',') {
        let left = &bytes[..comma];
        let right = &bytes[comma + 1..];
        return (1..=3).contains(&left.len())
            && right.len() == 3
            && left.iter().all(|b| b.is_ascii_digit())
            && right.iter().all(|b| b.is_ascii_digit());
    }
    false
}

/// Returns true when the parsed integer ending at `end` is immediately followed by
/// a fraction slash (`/` / `／`), a percentage sign (`%` / `％`), a decimal percentage
/// (e.g. `31.4%`), or a turn/week/count unit (e.g. `3ターン後`, `3週`), so stamina
/// fractions, percentages, and turn timers are never mistaken for a lesson target score.
pub(super) fn is_rejected_lesson_target_suffix(chars: &[char], end: usize) -> bool {
    let n = chars.len();
    if end >= n {
        return false;
    }
    if matches!(chars[end], '/' | '／' | '%' | '％') {
        return true;
    }
    if chars[end] == '.' {
        let mut j = end + 1;
        let start = j;
        while j < n && chars[j].is_ascii_digit() {
            j += 1;
        }
        if j > start && j < n && matches!(chars[j], '%' | '％') {
            return true;
        }
    }
    let mut k = end;
    while k < n && chars[k].is_whitespace() {
        k += 1;
    }
    if k < n
        && (starts_with_str(chars, k, "ターン").is_some()
            || starts_with_str(chars, k, "夕ーン").is_some()
            || matches!(chars[k], '週' | '回' | '枚' | '位'))
    {
        return true;
    }
    false
}

/// Anchor-relative recovery for a pure multi-digit (`>= 20`) `CLEARまで` / `PERFECTまで`
/// dial target aligned with or enclosing the label element (zero hardcoded coordinates).
pub(super) fn find_lesson_dial_target(items: &[SceneItem], is_perfect: bool) -> Option<f64> {
    let en_kw = if is_perfect { "PERFECT" } else { "CLEAR" };
    let is_target_label = |e: &SceneItem| {
        let ct = clean_text(&e.text);
        let chars: Vec<char> = ct.chars().collect();
        let n = chars.len();
        for i in 0..n {
            if starts_with_ascii_ci(&chars, i, en_kw) {
                let j = i + en_kw.len();
                for skip in 0..=2 {
                    if j + skip < n && chars[j + skip] == 'で' {
                        return true;
                    }
                }
            }
        }
        false
    };
    let labels: Vec<usize> = items
        .iter()
        .enumerate()
        .filter_map(|(idx, e)| is_target_label(e).then_some(idx))
        .collect();
    if labels.len() != 1 {
        return None;
    }
    let lbl_idx = labels[0];
    let Some([lx, ly, lw, lh]) = items[lbl_idx].box_xywh.map(|b| b.map(f64::from)) else {
        return None;
    };
    if lw <= 0.0 || lh <= 0.0 {
        return None;
    }
    let lcx = lx + lw / 2.0;
    let lbot = ly + lh;

    let mut best: Option<(f64, i32)> = None;
    for (idx, e) in items.iter().enumerate() {
        if idx == lbl_idx {
            continue;
        }
        let ct = clean_text(&e.text);
        if !is_pure_int(&ct, 2, 4) {
            continue;
        }
        let Ok(val) = ct.parse::<i32>() else {
            continue;
        };
        if val < 20 {
            continue;
        }
        let Some([ex, ey, ew, eh]) = e.box_xywh.map(|b| b.map(f64::from)) else {
            continue;
        };
        if ew <= 0.0 || eh <= 0.0 {
            continue;
        }
        let ecx = ex + ew / 2.0;
        let ecy = ey + eh / 2.0;
        let horiz_aligned = (ecx - lcx).abs() <= lw.max(ew) * 0.75;
        let encloses_label = ey <= ly && ey + eh >= lbot;
        let below_label = ey <= lbot + lw.max(eh) * 0.75;
        if horiz_aligned && ecy > ly && (encloses_label || below_label) {
            let dist = (ecx - lcx).abs() + (ecy - lbot).abs();
            if best.is_none_or(|(bd, _)| dist < bd) {
                best = Some((dist, val));
            }
        }
    }
    best.map(|(_, val)| val as f64)
}

/// Matches `(?:クリア(?:目標)?|CLEAR.{0,2}で)\s*[:：]?\s*(\d[\d,]*)` (case-insensitive)
/// and `(\d[\d,]*)\s*CLEAR.{0,2}で`.
pub(super) fn find_lesson_target_score(joined: &str, texts: &[String], is_perfect: bool) -> Option<f64> {
    let chars: Vec<char> = joined.chars().collect();
    let n = chars.len();
    let jp_kw = if is_perfect { "パーフェクト" } else { "クリア" };
    let en_kw = if is_perfect { "PERFECT" } else { "CLEAR" };

    // Forward form on joined
    for i in 0..n {
        let after = if let Some(mut j) = starts_with_str(&chars, i, jp_kw) {
            if let Some(after_mok) = starts_with_str(&chars, j, "目標") {
                j = after_mok;
            }
            Some(j)
        } else if starts_with_ascii_ci(&chars, i, en_kw) {
            let j = i + en_kw.len();
            if is_perfect {
                if let Some(after_mok) = starts_with_str(&chars, j, "目標") {
                    Some(after_mok)
                } else {
                    let mut found_de = None;
                    for skip in 0..=2 {
                        if j + skip < n && chars[j + skip] == 'で' {
                            found_de = Some(j + skip + 1);
                            break;
                        }
                    }
                    Some(found_de.unwrap_or(j))
                }
            } else {
                let mut found_de = None;
                for skip in 0..=2 {
                    if j + skip < n && chars[j + skip] == 'で' {
                        found_de = Some(j + skip + 1);
                        break;
                    }
                }
                found_de
            }
        } else {
            None
        };
        let Some(mut k) = after else {
            continue;
        };
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if k < n && matches!(chars[k], ':' | '：') {
            k += 1;
        }
        while k < n && chars[k].is_whitespace() {
            k += 1;
        }
        if let Some((val, end)) = parse_comma_int(&chars, k, 0, 12) {
            if !is_rejected_lesson_target_suffix(&chars, end) {
                return Some(val as f64);
            }
        }
    }

    // Prefix form on individual elements: `(\d[\d,]*)\s*(?:CLEAR|PERFECT).{0,2}で`
    for t in texts {
        let tc: Vec<char> = t.chars().collect();
        let tn = tc.len();
        for i in 0..tn {
            if !tc[i].is_ascii_digit() {
                continue;
            }
            if i > 0 && (tc[i - 1].is_ascii_digit() || matches!(tc[i - 1], '/' | '／')) {
                continue;
            }
            if let Some((val, mut end)) = parse_comma_int(&tc, i, 0, 12) {
                if is_rejected_lesson_target_suffix(&tc, end) {
                    continue;
                }
                while end < tn && tc[end].is_whitespace() {
                    end += 1;
                }
                if starts_with_ascii_ci(&tc, end, en_kw) {
                    let j = end + en_kw.len();
                    for skip in 0..=2 {
                        if j + skip < tn && tc[j + skip] == 'で' {
                            return Some(val as f64);
                        }
                    }
                }
            }
        }
    }
    None
}

/// Matches `(?:残り?\s*(\d{1,2})\s*ターン|残り?ター(?:ン|数)?\s*[:：]?\s*(\d{1,2}))`.
pub(super) fn find_battle_turns_left_re(s: &str) -> Option<i32> {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    for i in 0..n {
        let Some(after_zan) = starts_with_str(&chars, i, "残り")
            .or_else(|| starts_with_str(&chars, i, "残"))
        else {
            continue;
        };
        // Branch 1: 残り?\s*(\d{1,2})\s*ターン
        {
            let mut j = after_zan;
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, mut end)) = read_uint_digits(&chars, j, 1, 2) {
                while end < n && chars[end].is_whitespace() {
                    end += 1;
                }
                if starts_with_str(&chars, end, "ターン").is_some() {
                    return Some(val);
                }
            }
        }
        // Branch 2: 残り?(?:ター|夕ー|夕)(?:ン|数)?\s*[:：]?\s*(\d{1,2})
        if let Some(mut j) = starts_with_str(&chars, after_zan, "ター")
            .or_else(|| starts_with_str(&chars, after_zan, "夕ー"))
            .or_else(|| starts_with_str(&chars, after_zan, "夕"))
        {
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && chars[j] == 'ン' {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && chars[j] == '数' {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if j < n && matches!(chars[j], ':' | '：') {
                j += 1;
            }
            while j < n && chars[j].is_whitespace() {
                j += 1;
            }
            if let Some((val, _)) = read_uint_digits(&chars, j, 1, 2) {
                return Some(val);
            }
        }
    }
    None
}

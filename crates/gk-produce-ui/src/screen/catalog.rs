//! Card, P-drink, and P-item catalogue matching, description similarity, and popup/reveal extractors.

use std::collections::{BTreeMap, HashMap, HashSet};

use gk_produce::master::sequence_matcher_ratio;
use gk_rules::{Card, CardType, Drink, ItemRule, RuleAliases, round2, round4};

use crate::guard::SceneItem;

use super::helpers::*;
use super::types::*;

/// Normalized `source_text` entry used for joint `(OCR name + OCR description)` DB matching.
#[derive(Debug, Clone, Default)]
pub(super) struct DescEntry {
    norm: String,
    nums: Vec<String>,
    bigrams: Vec<(char, char)>,
}

pub(super) const DESC_EFFECT_MARKERS: &[&str] = &[
    "パラメータ",
    "スコア",
    "体力",
    "元気",
    "好印象",
    "集中",
    "やる気",
    "好調",
    "絶好調",
    "全力",
    "ターン",
    "重複不可",
    "レッスン",
    "試験",
    "オーディション",
    "使用",
    "手札",
    "山札",
    "捨札",
    "除外",
    "生成",
    "引く",
    "%",
    "％",
    "消費",
    "上昇",
    "増加",
    "回復",
    "強化",
    "削除",
    "チェンジ",
    "開始時",
    "終了時",
    "選択時",
    "以上の場合",
    "以下の場合",
    "移動",
    "指針",
    "温存",
    "強気",
    "熱意",
    "低下",
    "軽減",
    "無効",
    "ランダム",
    "スキルカード",
    "Pポイント",
    "ほしのきらめき",
    "ドリンク",
    "アイテム",
    "営業",
    "授業",
    "お出かけ",
];

pub(super) fn looks_like_effect_desc(text: &str) -> bool {
    let ct = clean_text(text);
    if ct.chars().count() < 3 {
        return false;
    }
    if is_ui_noise_exact(&ct) {
        return false;
    }
    DESC_EFFECT_MARKERS.iter().any(|&m| ct.contains(m))
}

pub(super) fn norm_desc_text(text: &str) -> String {
    let mut s = clean_text(text);
    s = s.replace("試験・ステージ", "レッスン");
    s = s.replace("スコア", "パラメータ");
    // Strip card-flag phrases that appear in OCR but are stored as flags (not source_text) in cards.json.
    for pat in ["レッスン中1回", "レッスン中2回", "重複不可"] {
        s = s.replace(pat, "");
    }
    let chars: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    for (i, &c) in chars.iter().enumerate() {
        let is_decimal_dot = c == '.'
            && i > 0
            && i + 1 < chars.len()
            && chars[i - 1].is_ascii_digit()
            && chars[i + 1].is_ascii_digit();
        if is_decimal_dot {
            out.push(c);
            continue;
        }
        if c.is_whitespace()
            || matches!(
                c,
                '、' | '。'
                    | ','
                    | '.'
                    | '・'
                    | '（'
                    | '）'
                    | '('
                    | ')'
                    | '「'
                    | '」'
                    | '『'
                    | '』'
                    | '：'
                    | ':'
                    | '！'
                    | '!'
                    | '？'
                    | '?'
                    | '['
                    | ']'
                    | '【'
                    | '】'
                    | '…'
                    | '　'
            )
        {
            continue;
        }
        out.push(c);
    }
    out
}

pub(super) fn extract_desc_nums(norm: &str) -> Vec<String> {
    let chars: Vec<char> = norm.chars().collect();
    let mut nums = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_ascii_digit() {
            let start = i;
            i += 1;
            while i < chars.len()
                && (chars[i].is_ascii_digit()
                    || (chars[i] == '.'
                        && i + 1 < chars.len()
                        && chars[i + 1].is_ascii_digit()))
            {
                i += 1;
            }
            nums.push(chars[start..i].iter().collect());
        } else {
            i += 1;
        }
    }
    nums
}

pub(super) fn sorted_bigrams(s: &str) -> Vec<(char, char)> {
    let chars: Vec<char> = s.chars().collect();
    if chars.len() < 2 {
        return Vec::new();
    }
    let mut out: Vec<(char, char)> = chars.windows(2).map(|w| (w[0], w[1])).collect();
    out.sort_unstable();
    out
}

pub(super) fn bigram_dice(a: &[(char, char)], b: &[(char, char)]) -> f64 {
    if a.is_empty() || b.is_empty() {
        return 0.0;
    }
    let (mut i, mut j, mut common) = (0usize, 0usize, 0usize);
    while i < a.len() && j < b.len() {
        match a[i].cmp(&b[j]) {
            std::cmp::Ordering::Equal => {
                common += 1;
                i += 1;
                j += 1;
            }
            std::cmp::Ordering::Less => i += 1,
            std::cmp::Ordering::Greater => j += 1,
        }
    }
    (2.0 * common as f64) / ((a.len() + b.len()) as f64)
}

pub(super) fn num_overlap_ratio(a: &[String], b: &[String]) -> f64 {
    if a.is_empty() || b.is_empty() {
        return 0.0;
    }
    let m = a.len();
    let n = b.len();
    let mut prev = vec![0usize; n + 1];
    let mut curr = vec![0usize; n + 1];
    for x in a {
        for (j, y) in b.iter().enumerate() {
            curr[j + 1] = if x == y {
                prev[j] + 1
            } else {
                prev[j + 1].max(curr[j])
            };
        }
        std::mem::swap(&mut prev, &mut curr);
    }
    let lcs = prev[n];
    (2.0 * lcs as f64) / ((m + n) as f64)
}

impl DescEntry {
    fn from_text(text: &str) -> Option<Self> {
        let norm = norm_desc_text(text);
        if norm.chars().count() < 2 {
            return None;
        }
        let nums = extract_desc_nums(&norm);
        let bigrams = sorted_bigrams(&norm);
        Some(Self {
            norm,
            nums,
            bigrams,
        })
    }

    fn from_lines(lines: &[String]) -> Option<Self> {
        if lines.is_empty() {
            return None;
        }
        Self::from_text(&lines.join(""))
    }
}

pub(super) fn desc_similarity(ocr: &DescEntry, db: &DescEntry) -> f64 {
    if ocr.norm.chars().count() < 4 || db.norm.is_empty() {
        return 0.0;
    }
    let dice = bigram_dice(&ocr.bigrams, &db.bigrams);
    let seq = sequence_matcher_ratio(&ocr.norm, &db.norm);
    let text_sim = 0.55 * dice + 0.45 * seq;
    if !ocr.nums.is_empty() && !db.nums.is_empty() {
        let n_sim = num_overlap_ratio(&ocr.nums, &db.nums);
        0.76 * text_sim + 0.24 * n_sim
    } else {
        text_sim
    }
}

/// Optional catalogue of known card, P-drink, and P-item names plus metadata
/// (rarities, trouble-card flags, and `source_text` descriptions) used for fuzzy OCR matching.
#[derive(Debug, Clone, Default)]
pub struct ScreenCatalog {
    pub(super) card_entries: Vec<(String, String)>,
    pub(super) drink_entries: Vec<(String, String)>,
    pub(super) item_entries: Vec<(String, String)>,
    pub(super) card_descs: HashMap<String, DescEntry>,
    pub(super) drink_descs: HashMap<String, DescEntry>,
    pub(super) item_descs: HashMap<String, DescEntry>,
    pub(super) trouble_cards: HashSet<String>,
    pub(super) card_rarities: HashMap<String, String>,
    pub(super) drink_rarities: HashMap<String, String>,
}

impl ScreenCatalog {
    /// Build a [`ScreenCatalog`] directly from loaded `gk-rules` tables.
    pub fn from_rules(
        cards: &BTreeMap<String, Card>,
        drinks: &BTreeMap<String, Drink>,
        items: &BTreeMap<String, ItemRule>,
    ) -> Self {
        let card_names: Vec<String> = cards.keys().cloned().collect();
        let drink_names: Vec<String> = drinks.keys().cloned().collect();
        let item_names: Vec<String> = items.keys().cloned().collect();
        let mut cat = Self::from_names(&card_names, &drink_names, &item_names);
        for (name, card) in cards {
            if card.card_type == CardType::Trouble {
                cat.trouble_cards.insert(name.clone());
                cat.trouble_cards
                    .insert(base_card_name(name).to_string());
            }
            if !card.rarity.is_empty() {
                cat.card_rarities
                    .insert(name.clone(), card.rarity.to_uppercase());
            }
            if let Some(desc) = DescEntry::from_lines(card.source_text()) {
                cat.card_descs.insert(name.clone(), desc);
            }
        }
        for (name, drink) in drinks {
            if !drink.rarity.is_empty() {
                cat.drink_rarities
                    .insert(name.clone(), drink.rarity.to_uppercase());
            }
            if let Some(desc) = DescEntry::from_lines(drink.source_text()) {
                cat.drink_descs.insert(name.clone(), desc);
            }
        }
        for (name, item) in items {
            if let Some(desc) = DescEntry::from_lines(&item.source_text) {
                cat.item_descs.insert(name.clone(), desc);
            }
        }
        cat
    }

    /// Build a [`ScreenCatalog`] from plain name slices (useful in tests or lightweight clients).
    pub fn from_names(
        card_names: &[String],
        drink_names: &[String],
        item_names: &[String],
    ) -> Self {
        let card_entries: Vec<(String, String)> = card_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();

        // Deduplicate OCR-alias drink entries (`アイスコーヒ一` vs `アイスコーヒー`), preferring katakana `ー`.
        let mut drink_by_key: HashMap<String, usize> = HashMap::new();
        let mut dedup_drinks: Vec<(String, String)> = Vec::new();
        for name in drink_names {
            let key = name_key(name, false);
            if let Some(&idx) = drink_by_key.get(&key) {
                let prev = &dedup_drinks[idx].0;
                if prev.contains('一') && !name.contains('一') {
                    dedup_drinks[idx].0 = name.clone();
                }
            } else {
                let idx = dedup_drinks.len();
                drink_by_key.insert(key.clone(), idx);
                dedup_drinks.push((name.clone(), key));
            }
        }

        let item_entries: Vec<(String, String)> = item_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();

        Self {
            card_entries,
            drink_entries: dedup_drinks,
            item_entries,
            card_descs: HashMap::new(),
            drink_descs: HashMap::new(),
            item_descs: HashMap::new(),
            trouble_cards: HashSet::new(),
            card_rarities: HashMap::new(),
            drink_rarities: HashMap::new(),
        }
    }

    pub fn with_card_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.card_descs.insert(name, d);
            }
        }
        self
    }

    pub fn with_drink_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.drink_descs.insert(name, d);
            }
        }
        self
    }

    pub fn with_item_descs<I, S>(mut self, descs: I) -> Self
    where
        I: IntoIterator<Item = (String, Vec<S>)>,
        S: AsRef<str>,
    {
        for (name, lines) in descs {
            let owned: Vec<String> = lines.into_iter().map(|s| s.as_ref().to_string()).collect();
            if let Some(d) = DescEntry::from_lines(&owned) {
                self.item_descs.insert(name, d);
            }
        }
        self
    }

    /// Make every matched name the canonical (master) spelling: an OCR-alias key of the rule DB
    /// (`POW!`, `ハッピー♪ +`, `步`) still matches what the screen shows, but the catalogue returns the
    /// name it is an alias of (`POW！`, `ハッピー♪+`, `一歩`), the one spelling produce state, battle specs
    /// and the resolver use.
    pub fn with_aliases(mut self, aliases: &RuleAliases) -> Self {
        for (name, _) in &mut self.card_entries {
            if let Some(c) = aliases.cards.get(name.as_str()) {
                *name = c.clone();
            }
        }
        for (name, _) in &mut self.drink_entries {
            if let Some(c) = aliases.drinks.get(name.as_str()) {
                *name = c.clone();
            }
        }
        for (name, _) in &mut self.item_entries {
            if let Some(c) = aliases.items.get(name.as_str()) {
                *name = c.clone();
            }
        }
        self
    }

    pub fn with_card_names(mut self, card_names: &[String]) -> Self {
        self.card_entries = card_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();
        self
    }

    pub fn with_drink_names(mut self, drink_names: &[String]) -> Self {
        let other = Self::from_names(&[], drink_names, &[]);
        self.drink_entries = other.drink_entries;
        self
    }

    pub fn with_item_names(mut self, item_names: &[String]) -> Self {
        self.item_entries = item_names
            .iter()
            .map(|n| (n.clone(), name_key(n, false)))
            .collect();
        self
    }

    /// Match an OCR'd card name against this catalogue (as the pickers do).
    pub fn match_card(&self, text: &str, min_score: f64) -> Option<(String, f64)> {
        match_catalogue_name(text, &self.card_entries, min_score)
    }

    pub fn card_rarity(&self, name: &str) -> &str {
        self.card_rarities
            .get(name)
            .map(|s| s.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("SR")
    }

    pub fn drink_rarity(&self, name: &str) -> &str {
        self.drink_rarities
            .get(name)
            .map(|s| s.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("SR")
    }

    pub fn is_trouble_card(&self, name: &str) -> bool {
        let base = base_card_name(name);
        if base.is_empty() {
            return false;
        }
        if TROUBLE_CARD_NAMES.contains(&base) {
            return true;
        }
        self.trouble_cards.contains(base) || self.trouble_cards.contains(name)
    }
}

/// Strip trailing upgrade `+` / `＋` markers for tile-vs-preview card matching.
pub fn base_card_name(name: &str) -> &str {
    name.trim().trim_end_matches(&['+', '＋'][..]).trim()
}

/// Return true if `name` refers to a Trouble card (`眠気`, etc. or `CardType::Trouble`).
pub fn is_trouble_card(name: &str, catalog: &ScreenCatalog) -> bool {
    catalog.is_trouble_card(name)
}


// ───────────────────────────── catalogue matching ─────────────────────────────

pub(super) fn is_ui_noise_exact(cleaned: &str) -> bool {
    UI_NOISE_EXACT_RAW.iter().any(|&raw| clean_text(raw) == cleaned)
}

pub(super) fn is_ui_or_effect_text(text: &str) -> bool {
    let cleaned = clean_text(text);
    if cleaned.is_empty() || cleaned.chars().count() < 2 {
        return true;
    }
    if is_ui_noise_exact(&cleaned) {
        return true;
    }
    if is_pure_int(&cleaned, 1, 4) || fullmatch_price_p_re(&cleaned) {
        return true;
    }
    if cleaned.ends_with('、') || cleaned.ends_with('。') {
        return true;
    }
    if EFFECT_LINE_MARKERS.iter().any(|&m| cleaned.contains(m)) {
        return true;
    }
    false
}

pub(super) fn strip_trailing_badge_suffix(s: &str) -> &str {
    let trimmed = s.trim_end();
    for suf in ["NEW", "所持中", "強化済"] {
        if let Some(rest) = trimmed.strip_suffix(suf) {
            return rest.trim_end();
        }
    }
    s
}

/// Fuzzy-match OCR `text` against catalogue `(canonical_name, name_key)` pairs.
///
/// Exact match to Python `produce.match_catalogue_name`.
pub fn match_catalogue_name(
    text: &str,
    entries: &[(String, String)],
    min_score: f64,
) -> Option<(String, f64)> {
    let raw = text.trim();
    if raw.is_empty() || is_ui_or_effect_text(raw) {
        return None;
    }
    let stripped = raw.trim_matches(&['「', '」', '『', '』', '[', ']', '(', ')', ' '][..]);
    let stripped = strip_trailing_badge_suffix(stripped);
    if stripped.is_empty() || is_ui_or_effect_text(stripped) {
        return None;
    }

    let key = name_key(stripped, true);
    if key.chars().count() < 2 {
        return None;
    }
    let want_plus = key.ends_with('+');

    let mut best: Option<&str> = None;
    let mut best_score = 0.0f64;
    for (name, nkey) in entries {
        if key == *nkey {
            return Some((name.clone(), 1.0));
        }
        let mut ratio = sequence_matcher_ratio(&key, nkey);
        if want_plus != nkey.ends_with('+') {
            ratio -= 0.12;
        }
        let needed = if nkey.chars().count() <= 3 {
            0.85
        } else {
            min_score
        };
        if ratio >= needed && ratio > best_score {
            best = Some(name.as_str());
            best_score = ratio;
        }
    }
    best.map(|name| (name.to_string(), round4(best_score)))
}

/// Joint `(OCR name + OCR description)` DB matching against `gakumasu-diff` `source_text`.
///
/// - Never remaps an exact clean name to an unrelated entry (only checks its own `+` upgrade
///   counterpart when the title omitted `+` and the description clearly matches the `+` entry).
/// - Disambiguates base vs `+` when title OCR drops `+` or clips a prefix (e.g. `発勝負` → `一発勝負+`).
/// - Recovers a severely clipped/garbled title when `desc_sim >= 0.72` with a clear margin over
///   the runner-up.
pub(super) fn match_catalogue_with_desc(
    text: &str,
    desc_text: Option<&str>,
    entries: &[(String, String)],
    descs: &HashMap<String, DescEntry>,
    min_score: f64,
) -> Option<(String, f64)> {
    let raw = text.trim();
    if raw.is_empty() || is_ui_or_effect_text(raw) {
        return None;
    }
    let stripped = raw.trim_matches(&['「', '」', '『', '』', '[', ']', '(', ')', ' '][..]);
    let stripped = strip_trailing_badge_suffix(stripped);
    if stripped.is_empty() || is_ui_or_effect_text(stripped) {
        return None;
    }

    let key = name_key(stripped, true);
    if key.chars().count() < 2 {
        return None;
    }

    let ocr_desc = desc_text
        .and_then(DescEntry::from_text)
        .filter(|d| d.norm.chars().count() >= 4);
    let Some(ocr_desc) = ocr_desc else {
        return match_catalogue_name(text, entries, min_score);
    };
    if descs.is_empty() {
        return match_catalogue_name(text, entries, min_score);
    }

    let want_plus = key.ends_with('+');

    // 1. Exact name match: never remap to an unrelated entry; only check its own `+` pair
    //    when OCR title omitted `+` and description matches the `+` entry significantly better.
    if let Some((exact_name, _)) = entries.iter().find(|(_, nkey)| key == *nkey) {
        if !want_plus {
            let plus_name = format!("{exact_name}+");
            if entries.iter().any(|(n, _)| *n == plus_name) {
                if let (Some(base_d), Some(plus_d)) =
                    (descs.get(exact_name.as_str()), descs.get(plus_name.as_str()))
                {
                    let base_sim = desc_similarity(&ocr_desc, base_d);
                    let plus_sim = desc_similarity(&ocr_desc, plus_d);
                    if plus_sim >= 0.60 && plus_sim >= base_sim + 0.04 {
                        return Some((plus_name, 1.0));
                    }
                }
            }
        }
        return Some((exact_name.clone(), 1.0));
    }

    // 2. Evaluate all entries for name-eligible candidates and desc-recovered candidates.
    let mut name_cands: Vec<(&str, f64)> = Vec::new();
    let mut desc_cands: Vec<(&str, f64, f64, f64, bool)> = Vec::new();

    for (name, nkey) in entries {
        let nkey_base = nkey.trim_end_matches('+');
        let is_plus_entry = nkey.ends_with('+');
        let raw_ratio = sequence_matcher_ratio(&key, nkey);
        let base_ratio = if !want_plus && is_plus_entry {
            sequence_matcher_ratio(&key, nkey_base)
        } else {
            raw_ratio
        };
        let penalized_ratio = if want_plus != is_plus_entry {
            raw_ratio - 0.12
        } else {
            raw_ratio
        };
        let needed = if nkey.chars().count() <= 3 {
            0.85
        } else {
            min_score
        };
        let d_sim = descs
            .get(name.as_str())
            .map(|d| desc_similarity(&ocr_desc, d))
            .unwrap_or(0.0);

        let key_len = key.chars().count();
        let base_len = nkey_base.chars().count();
        let is_clipped_sub =
            key_len >= 2 && base_len >= key_len && nkey_base.contains(&key) && key_len * 2 >= base_len;

        let name_eligible = penalized_ratio >= needed
            || (!want_plus && is_plus_entry && base_ratio >= needed && d_sim >= 0.55)
            || (is_clipped_sub && d_sim >= 0.60);

        if name_eligible {
            let combined = if d_sim > 0.0 {
                let eff_name = if !want_plus && is_plus_entry && d_sim >= 0.55 {
                    base_ratio - 0.015
                } else if is_clipped_sub && d_sim >= 0.60 {
                    base_ratio - if !want_plus && is_plus_entry { 0.015 } else { 0.0 }
                } else {
                    penalized_ratio
                };
                0.55 * eff_name + 0.45 * d_sim
            } else {
                penalized_ratio
            };
            name_cands.push((name.as_str(), combined));
        }

        if d_sim >= 0.72 && ocr_desc.norm.chars().count() >= 8 {
            let eff_name = if !want_plus && is_plus_entry {
                base_ratio - 0.015
            } else {
                raw_ratio
            };
            let combined = 0.25 * eff_name + 0.75 * d_sim;
            let has_name_link = base_ratio >= 0.45 || (key_len >= 2 && nkey_base.contains(&key));
            desc_cands.push((name.as_str(), combined, d_sim, base_ratio, has_name_link));
        }
    }

    if let Some(&(best_name, best_score)) = name_cands
        .iter()
        .max_by(|a, b| a.1.total_cmp(&b.1))
    {
        return Some((best_name.to_string(), round4(best_score.min(1.0))));
    }

    if !desc_cands.is_empty() {
        desc_cands.sort_by(|a, b| b.1.total_cmp(&a.1));
        let (best_name, best_combined, best_d, _best_n, has_link) = desc_cands[0];
        let margin_ok = desc_cands
            .get(1)
            .map_or(true, |second| best_combined - second.1 >= 0.04);
        if best_d >= 0.72 && margin_ok && has_link {
            return Some((best_name.to_string(), round4(best_combined.min(1.0))));
        }
    }

    None
}

#[derive(Debug, Clone, Copy)]
pub(super) enum DescRegion {
    /// Preview banner at the top (`y < 0.30`) of card/deck/consult screens.
    TopPreview,
    /// Preview banner in the middle (`y in 0.34..=0.58`) of drink/P-item pick screens.
    MidPreview,
    /// Single offer box in a grid (`y >= 0.30`).
    OfferBox,
    /// Single-card / P-item reward popup (`y in 0.50..=0.88`).
    RewardPopup,
    /// AccountGuard checks the text against the named effect. Include lines
    /// with Japanese particles that would otherwise look like dialogue.
    RewardReceipt,
}

pub(super) fn collect_nearby_desc(items: &[SceneItem], title_idx: usize, region: DescRegion) -> Option<String> {
    let [cx, cy] = items[title_idx].centre();
    let mut lines: Vec<(f64, f64, &str)> = Vec::new();
    for (i, e) in items.iter().enumerate() {
        if i == title_idx || e.kind == "dialog" {
            continue;
        }
        let [ex, ey] = e.centre();
        let in_region = match region {
            DescRegion::TopPreview => {
                matches!(e.kind.as_str(), "text" | "button")
                    && ey >= cy - 0.01
                    && ey <= 0.31
                    && (ex - cx).abs() <= 0.50
            }
            DescRegion::MidPreview => {
                e.kind == "text" && ey > cy + 0.005 && ey <= 0.60 && (ex - cx).abs() <= 0.45
            }
            DescRegion::OfferBox => {
                e.kind == "text"
                    && ey > cy + 0.005
                    && ey <= cy + 0.24
                    && (ex - cx).abs() <= 0.16
            }
            DescRegion::RewardPopup | DescRegion::RewardReceipt => {
                matches!(e.kind.as_str(), "text" | "button")
                    && ey > cy + 0.005
                    && ey <= 0.88
                    && (matches!(region, DescRegion::RewardReceipt)
                        || !is_dialogue_prose_text(e, &clean_text(&e.text)))
            }
        };
        if !in_region {
            continue;
        }
        if looks_like_effect_desc(&e.text) {
            lines.push((ey, ex, e.text.trim()));
        }
    }
    if lines.is_empty() {
        return None;
    }
    lines.sort_by(|a, b| round2(a.0).total_cmp(&round2(b.0)).then_with(|| a.1.total_cmp(&b.1)));
    let joined: String = lines.into_iter().map(|(_, _, s)| s).collect();
    if joined.is_empty() {
        None
    } else {
        Some(joined)
    }
}

pub(super) fn is_pitem_title_trim_char(c: char) -> bool {
    c.is_whitespace()
        || matches!(
            c,
            '?' | '？'
                | '!'
                | '！'
                | '✦'
                | '★'
                | '☆'
                | '◆'
                | '◇'
                | '・'
                | '•'
                | '·'
                | '|'
                | '/'
                | '\\'
                | '['
                | ']'
                | '('
                | ')'
                | '「'
                | '」'
                | '『'
                | '』'
                | '.'
                | ','
                | ':'
                | ';'
                | '~'
                | '～'
                | '_'
        )
}

pub(super) fn extract_pitem_popup_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let mut best_name: Option<String> = None;
    let mut best_score = 0.0f64;
    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.50..=0.78).contains(&cy) {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        let stripped = raw.trim_matches(is_pitem_title_trim_char).trim();
        if stripped.chars().count() < 2 {
            continue;
        }
        let desc = collect_nearby_desc(items, idx, DescRegion::RewardPopup);
        if let Some((matched, score)) = match_catalogue_with_desc(
            stripped,
            desc.as_deref(),
            &catalog.item_entries,
            &catalog.item_descs,
            0.75,
        ) {
            if score > best_score {
                best_name = Some(matched);
                best_score = score;
            }
        }
    }
    best_name
}

pub(super) fn extract_drink_popup_match(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<(usize, String)> {
    let mut best: Option<(usize, String, f64)> = None;
    let mut distinct_drinks: HashSet<String> = HashSet::new();
    for (idx, e) in items.iter().enumerate() {
        let Some([_, _, w, _]) = e.box_xywh else {
            continue;
        };
        let [cx, cy] = e.centre();
        if !(0.56..=0.75).contains(&cy) {
            continue;
        }
        // Match either the wide primary reveal banner (same geometry as SSR card reveals) or a
        // horizontally centered non-dim text banner when the orange gradient bar is not segmented
        // as a button (e.g., post-lesson P-drink reveal overlays).
        let is_wide_primary_banner =
            e.kind == "button" && e.state == "primary" && f64::from(w) >= 0.40;
        let is_centered_text_banner = e.kind == "text"
            && e.state != "dim"
            && e.state != "disabled"
            && (0.30..=0.70).contains(&cx);
        if !is_wide_primary_banner && !is_centered_text_banner {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        // Require corroborating effect description lines below the banner so bare drink names
        // in event choices never trigger `drink_popup`.
        let Some(desc) = collect_nearby_desc(items, idx, DescRegion::RewardPopup) else {
            continue;
        };
        let icon_stripped = crate::ocr_norm::strip_icon_glyphs(raw, false);
        let stripped = icon_stripped.trim_matches(is_pitem_title_trim_char).trim();
        let after_first_char = stripped
            .char_indices()
            .nth(1)
            .map(|(byte_idx, _)| stripped[byte_idx..].trim());
        for cand_str in [Some(stripped), after_first_char].into_iter().flatten() {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some((matched, score)) = match_catalogue_with_desc(
                cand_str,
                Some(desc.as_str()),
                &catalog.drink_entries,
                &catalog.drink_descs,
                0.75,
            ) {
                distinct_drinks.insert(matched.clone());
                // For non-button text banners, also require description corroboration whenever
                // the catalogue carries `source_text` for the matched drink.
                if is_centered_text_banner {
                    if let Some(db_desc) = catalog.drink_descs.get(matched.as_str()) {
                        let desc_ok = DescEntry::from_text(&desc)
                            .is_some_and(|ocr_d| desc_similarity(&ocr_d, db_desc) >= 0.65);
                        if !desc_ok {
                            break;
                        }
                    }
                }
                if best.as_ref().is_none_or(|(_, _, prev)| score > *prev) {
                    best = Some((idx, matched, score));
                }
                break;
            }
        }
    }
    if distinct_drinks.len() != 1 {
        return None;
    }
    best.map(|(idx, name, _)| (idx, name))
}

pub(super) fn match_trouble_card_name(stripped: &str) -> Option<&'static str> {
    let key = name_key(stripped, true);
    if let Some(&cand) = TROUBLE_CARD_NAMES
        .iter()
        .find(|&&t| name_key(t, false) == key)
    {
        return Some(cand);
    }
    let key_len = key.chars().count();
    TROUBLE_CARD_NAMES
        .iter()
        .copied()
        .find(|&t| {
            let tk = name_key(t, false);
            let tk_len = tk.chars().count();
            key_len > tk_len && key_len <= tk_len + 2 && key.ends_with(&tk)
        })
}

pub(super) fn is_dialogue_prose_text(e: &SceneItem, ct: &str) -> bool {
    if e.kind != "text" {
        return false;
    }
    const PROSE_MARKERS: &[&str] = &[
        "。", "、", "？", "！", "…", "「", "」",
        "って", "の", "は", "が", "を", "に", "も",
        "かな", "だよ", "だね", "ですね", "ます",
    ];
    PROSE_MARKERS.iter().any(|&m| ct.contains(m))
}

pub(crate) fn is_week_action_item(e: &SceneItem, min_y: f64) -> bool {
    let ct = clean_text(&e.text);
    e.centre()[1] >= min_y
        && !is_dialogue_prose_text(e, &ct)
        && !WEEK_NON_ACTION_MARKERS.iter().any(|&w| ct.contains(w))
        && WEEK_ACTION_WORDS
            .iter()
            .any(|&w| ct.contains(&clean_text(w)))
}

pub(super) const CARD_REVEAL_FLAG_TOKENS: &[&str] = &[
    "レッスン中1回",
    "レッスン中2回",
    "重複不可",
    "使用時、消去",
    "使用時消去",
    "消去",
];

pub(super) fn strip_card_reveal_flags(s: &str) -> &str {
    let mut cur = s.trim_matches(is_pitem_title_trim_char).trim();
    loop {
        let mut changed = false;
        let next = strip_trailing_badge_suffix(cur)
            .trim_matches(is_pitem_title_trim_char)
            .trim();
        if next.len() != cur.len() {
            cur = next;
            changed = true;
        }
        for &tok in CARD_REVEAL_FLAG_TOKENS {
            if let Some(rest) = cur.strip_suffix(tok) {
                cur = rest.trim_matches(is_pitem_title_trim_char).trim();
                changed = true;
                break;
            }
            if let Some(rest) = cur.strip_prefix(tok) {
                cur = rest.trim_matches(is_pitem_title_trim_char).trim();
                changed = true;
                break;
            }
        }
        if !changed {
            break;
        }
    }
    cur
}

pub(super) fn extract_card_popup_name(items: &[SceneItem], catalog: &ScreenCatalog) -> Option<String> {
    let mut best_name: Option<String> = None;
    let mut best_score = 0.0f64;
    let mut fallback_trouble: Option<String> = None;

    for (idx, e) in items.iter().enumerate() {
        if !matches!(e.kind.as_str(), "button" | "text") {
            continue;
        }
        let cy = e.centre()[1];
        if !(0.56..=0.82).contains(&cy) {
            continue;
        }
        let raw = e.text.trim();
        if raw.is_empty() {
            continue;
        }
        let icon_stripped = crate::ocr_norm::strip_icon_glyphs(raw, false);
        let stripped = icon_stripped.trim_matches(is_pitem_title_trim_char).trim();
        let stripped = strip_trailing_badge_suffix(stripped).trim();
        let cleaned = clean_text(&icon_stripped);
        let flag_stripped = strip_card_reveal_flags(&cleaned);
        let desc = collect_nearby_desc(items, idx, DescRegion::RewardPopup);

        let mut matched_catalog = false;
        for cand_str in [stripped, flag_stripped] {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some((matched, score)) = match_catalogue_with_desc(
                cand_str,
                desc.as_deref(),
                &catalog.card_entries,
                &catalog.card_descs,
                0.75,
            ) {
                if score > best_score {
                    best_name = Some(matched);
                    best_score = score;
                }
                matched_catalog = true;
                break;
            }
        }
        if matched_catalog {
            continue;
        }
        for cand_str in [stripped, flag_stripped] {
            if cand_str.chars().count() < 2 {
                continue;
            }
            if let Some(cand) = match_trouble_card_name(cand_str) {
                if fallback_trouble.is_none()
                    || (fallback_trouble.as_deref() == Some("トラブル") && cand != "トラブル")
                {
                    fallback_trouble = Some(cand.to_string());
                }
                break;
            }
        }
    }
    best_name.or(fallback_trouble)
}

pub(super) fn extract_changed_card_name(
    before_marker: &str,
    items: &[SceneItem],
    catalog: &ScreenCatalog,
) -> Option<String> {
    if let Some((_, after_wo)) = before_marker.rsplit_once('を') {
        let cand = after_wo.trim_matches(is_pitem_title_trim_char).trim();
        let cand = strip_trailing_badge_suffix(cand).trim();
        if cand.chars().count() >= 2 {
            if let Some((matched, _)) = match_catalogue_name(cand, &catalog.card_entries, 0.75) {
                return Some(matched);
            }
            return Some(cand.to_string());
        }
    }
    extract_card_popup_name(items, catalog)
}

pub(super) fn detect_card_action_announcement(
    items: &[SceneItem],
    joined: &str,
    catalog: &ScreenCatalog,
) -> Option<(String, Option<String>)> {
    let joined_compact: String = joined.chars().filter(|c| !c.is_whitespace()).collect();
    let has_mashita = joined_compact.contains("ました");

    // 1. `...を<card>にチェ[ン]?ジ` (+ `ました` or `を` in the same element).
    for &marker in CARD_CHANGE_TO_MARKERS {
        let mut matched_before: Option<String> = None;
        for e in items {
            let ct = clean_text(&e.text);
            let compact: String = ct.chars().filter(|c| !c.is_whitespace()).collect();
            if let Some(pos) = compact.find(marker) {
                let before = &compact[..pos];
                if (before.contains('を') || has_mashita)
                    && !before.contains("を選択して")
                    && !before.contains("異なる")
                    && !(e.kind == "button" && !has_mashita)
                {
                    matched_before = Some(before.to_string());
                    break;
                }
            }
        }
        if matched_before.is_none() && has_mashita {
            if let Some(pos) = joined_compact.find(marker) {
                matched_before = Some(joined_compact[..pos].to_string());
            }
        }
        if let Some(before) = matched_before {
            let acquired_card = extract_changed_card_name(&before, items, catalog);
            return Some((marker.to_string(), acquired_card));
        }
    }

    // 2. Explicit past-tense card change / delete / upgrade / acquire banners
    //    (matched on whitespace-stripped text so line-wrapped `...を削除` + `しました` match).
    for &marker in CARD_ACTION_ANNOUNCEMENT_MARKERS {
        let cm = clean_text(marker);
        if joined_compact.contains(&cm) {
            let acquired_card = if marker.contains("削除") {
                None
            } else {
                extract_card_popup_name(items, catalog)
            };
            return Some((marker.to_string(), acquired_card));
        }
    }

    None
}

/// Bind the actual banner, not just the presence of a reward somewhere on screen.
/// The classifier can see the schedule, consult or picker behind a receipt.
pub(crate) fn reward_banner(
    items: &[SceneItem],
    item: &SceneItem,
    catalog: &ScreenCatalog,
) -> bool {
    let Some(idx) = items.iter().position(|e| std::ptr::eq(e, item)) else {
        return false;
    };
    let [cx, cy] = item.centre();
    if !matches!(item.kind.as_str(), "button" | "text")
        || !(0.30..=0.70).contains(&cx)
        || !(0.56..=0.75).contains(&cy)
        || items.iter().any(|e| {
            e.kind == "button"
                && !matches!(e.state.as_str(), "dim" | "disabled")
                && matches!(
                    clean_text(&e.text).as_str(),
                    "決定" | "獲得" | "受け取る" | "交換する" | "購入" | "選択する"
                )
        })
    {
        return false;
    }
    let title = crate::ocr_norm::strip_icon_glyphs(&item.text, false);
    let title = strip_card_reveal_flags(&title);
    let desc = collect_nearby_desc(items, idx, DescRegion::RewardReceipt);
    let effect = desc.as_deref().and_then(DescEntry::from_text);
    let has_repeated_title = |name: &str| -> bool {
        let key = name_key(base_card_name(name), false);
        items.iter().any(|other| {
            if std::ptr::eq(item, other)
                || !matches!(other.kind.as_str(), "tile" | "button" | "text")
            {
                return false;
            }
            let text = crate::ocr_norm::strip_icon_glyphs(&other.text, false);
            name_key(base_card_name(&text), true) == key
        })
    };
    for (entries, descs) in [
        (&catalog.card_entries, &catalog.card_descs),
        (&catalog.item_entries, &catalog.item_descs),
        (&catalog.drink_entries, &catalog.drink_descs),
    ] {
        let Some((name, _)) = match_catalogue_name(title, entries, 0.75) else {
            continue;
        };
        // Require independent evidence for this name. An unrelated matching
        // effect alone must never turn an unknown control into a title.
        if descs.get(&name).is_some_and(|db| {
            effect
                .as_ref()
                .is_some_and(|ocr| desc_similarity(ocr, db) >= 0.65)
        }) {
            return true;
        }
        if has_repeated_title(&name)
            && (desc.is_some()
                || (item.kind == "text"
                    && extract_card_popup_name(items, catalog).as_ref() == Some(&name)))
        {
            return true;
        }
    }
    // Trouble-card reveal banners (e.g. `眠気 レッスン中1回`) carry no effect description lines;
    // require trouble-card name match, repeated title, card-popup confirmation, and a card tile above.
    if let Some(trouble_name) = match_trouble_card_name(title) {
        if has_repeated_title(trouble_name)
            && extract_card_popup_name(items, catalog).as_deref() == Some(trouble_name)
            && items
                .iter()
                .any(|t| t.kind == "tile" && t.centre()[1] < cy)
        {
            return true;
        }
    }
    false
}

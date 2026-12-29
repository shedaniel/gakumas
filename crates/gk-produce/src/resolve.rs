//! Masterdata name resolver: snap every OCR'd name to the closest masterdata entry.
//!
//! The live agent reads skill cards, P-items, P-drinks, idols (and, when a catalog is registered,
//! memories, support cards and event titles) off the screen. OCR misreads them
//! (`王子様隠しかほちや` for `王子様隠しかぼちゃ`) or captures a description line instead of the name
//! (`名前に「基本」を含むスドを除`). Every read is treated as a *query*: [`MasterResolver::resolve`]
//! always returns the closest entry of the requested [`CatalogKind`] (an id, the canonical name and
//! a `confidence` in `0..=1`), never the raw string.
//!
//! Ranking = name similarity (on a Japanese-OCR fold: dakuten/handakuten, small kana, katakana vs
//! hiragana, ー/一/-, full/half width, `+`/`＋`, a few kanji/kana look-alikes) plus description
//! similarity (an explicit description read, or the query itself read as a description fragment),
//! narrowed by [`Constraints`] (plan, rarity, upgrade state, a plausible id set). A constraint that
//! leaves no candidate is relaxed (and reported) rather than failing: a guess is better than a
//! garbage string.
//!
//! [`MasterResolver::resolve_list`] resolves a whole on-screen list at once: it folds description
//! fragments into the listed entry they describe and, for lists that cannot hold duplicates
//! (P-items), marks repeated ids (and base/`+` pairs) as duplicates.
//!
//! The safety guard (`guard.rs`) never sees resolved names: it inspects raw OCR text only.

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::master::{MasterError, sequence_matcher_ratio};

/// Below this confidence a caller may re-read the name from a fresh frame once; a read that is
/// still below it is logged and snapped anyway.
pub const LOW_CONFIDENCE: f64 = 0.6;

/// A plan filter only breaks near-ties: an entry outside the plan that scores more than this above
/// the plan's best wins (`relaxed`).
pub const PLAN_TIE_MARGIN: f64 = 0.05;

/// Minimum folded length for a query to be tried as a description fragment.
const MIN_DESC_QUERY_LEN: usize = 6;

/// Which masterdata catalog a query resolves against.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CatalogKind {
    Card,
    Item,
    Drink,
    Idol,
    Memory,
    /// A memory's rolled ability (masterdata `MemoryAbility`), keyed by its effect text.
    MemoryAbility,
    Support,
    Event,
}

impl CatalogKind {
    pub const ALL: [CatalogKind; 8] = [
        CatalogKind::Card,
        CatalogKind::Item,
        CatalogKind::Drink,
        CatalogKind::Idol,
        CatalogKind::Memory,
        CatalogKind::MemoryAbility,
        CatalogKind::Support,
        CatalogKind::Event,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            CatalogKind::Card => "card",
            CatalogKind::Item => "item",
            CatalogKind::Drink => "drink",
            CatalogKind::Idol => "idol",
            CatalogKind::Memory => "memory",
            CatalogKind::MemoryAbility => "memory_ability",
            CatalogKind::Support => "support",
            CatalogKind::Event => "event",
        }
    }

    /// Parse `card`/`skill_card`, `item`/`p_item`/`pitem`, `drink`/`p_drink`, `idol`, `memory`,
    /// `support`/`support_card`, `event`/`event_title` (case-insensitive).
    pub fn parse(s: &str) -> Option<Self> {
        match s.trim().to_ascii_lowercase().as_str() {
            "card" | "cards" | "skill_card" | "skillcard" => Some(CatalogKind::Card),
            "item" | "items" | "p_item" | "pitem" | "p-item" => Some(CatalogKind::Item),
            "drink" | "drinks" | "p_drink" | "pdrink" | "p-drink" => Some(CatalogKind::Drink),
            "idol" | "idols" | "idol_card" => Some(CatalogKind::Idol),
            "memory" | "memories" => Some(CatalogKind::Memory),
            "memory_ability" | "memory_abilities" | "ability" => Some(CatalogKind::MemoryAbility),
            "support" | "supports" | "support_card" => Some(CatalogKind::Support),
            "event" | "events" | "event_title" => Some(CatalogKind::Event),
            _ => None,
        }
    }

    /// Whether an on-screen list of this kind can hold the same entry twice.
    pub fn list_allows_duplicates(self) -> bool {
        matches!(self, CatalogKind::Card | CatalogKind::Drink)
    }
}

/// One masterdata row a query can snap to.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct CatalogEntry {
    pub id: String,
    pub name: String,
    /// `センス` / `ロジック` / `アノマリー` / `フリー` (empty = unknown, passes every plan filter).
    #[serde(default)]
    pub plan: String,
    #[serde(default)]
    pub rarity: String,
    /// Description text (masterdata `lines` joined).
    #[serde(default)]
    pub desc: String,
    /// Other names the same entry is read as (an idol card's character name or card title).
    #[serde(default)]
    pub aliases: Vec<String>,
}

/// Filters narrowing the candidate set. Empty / `None` fields do not filter.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Constraints {
    /// Allowed plans. `フリー` (and plan-less) entries always pass when this is non-empty.
    #[serde(default)]
    pub plans: Vec<String>,
    /// Allowed rarities (`N`, `R`, `SR`, `SSR`, …; case-insensitive).
    #[serde(default)]
    pub rarities: Vec<String>,
    /// Required upgrade state; `None` = take it from the query's trailing `+` (as a soft hint).
    #[serde(default)]
    pub upgraded: Option<bool>,
    /// Restrict to these ids (what is plausible on this screen).
    #[serde(default)]
    pub ids: Vec<String>,
    /// Ids to prefer on near ties (e.g. entries already known to be held).
    #[serde(default)]
    pub prefer_ids: Vec<String>,
}

/// How the winning candidate matched.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatchedBy {
    /// Folded name equal to the canonical name (or an alias).
    Exact,
    /// Fuzzy name similarity.
    Name,
    /// The query text was a fragment of the entry's description.
    Description,
}

/// A query snapped to a masterdata entry.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Resolution {
    pub kind: CatalogKind,
    pub id: String,
    /// Canonical masterdata name (with `+` for upgraded entries).
    pub name: String,
    pub plan: String,
    pub rarity: String,
    pub desc: String,
    pub upgraded: bool,
    /// Combined score in `0..=1`.
    pub confidence: f64,
    pub name_score: f64,
    pub desc_score: f64,
    pub matched_by: MatchedBy,
    /// `confidence < LOW_CONFIDENCE`.
    pub low_confidence: bool,
    /// A constraint emptied the candidate set and was dropped.
    pub relaxed: bool,
    /// The best different-name candidate, `(id, name, confidence)`, for logs.
    pub runner_up: Option<(String, String, f64)>,
}

/// Where a list row ended up after [`MasterResolver::resolve_list`].
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ListRole {
    /// A real entry of the list.
    Entry,
    /// A description line of the entry at `of_index` (not an entry by itself).
    Description,
    /// The same entry as `of_index` in a list that cannot hold duplicates.
    Duplicate,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ListEntry {
    pub index: usize,
    pub role: ListRole,
    pub of_index: Option<usize>,
    pub resolution: Resolution,
}

/// One OCR read: the name line plus, when the screen showed it, the description text.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct ResolveQuery {
    pub text: String,
    #[serde(default)]
    pub desc: Option<String>,
}

impl ResolveQuery {
    pub fn new(text: impl Into<String>) -> Self {
        Self {
            text: text.into(),
            desc: None,
        }
    }

    pub fn with_desc(text: impl Into<String>, desc: impl Into<String>) -> Self {
        Self {
            text: text.into(),
            desc: Some(desc.into()),
        }
    }
}

// ───────────────────────────── text folding ─────────────────────────────

/// Width-normalise and strip separators: full-width ASCII → ASCII, `（）` → `()`, whitespace,
/// `/・【】［］` removed, dashes and the kanji 一 after kana → `ー`. Keeps kana distinctions.
pub fn raw_key(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut prev_kana = false;
    for c in s.chars() {
        let c = width_fold(c);
        if c.is_whitespace()
            || matches!(
                c,
                '/' | '・' | '･' | '·' | '[' | ']' | '【' | '】' | '「' | '」' | '『' | '』'
                    | '"' | '\'' | '“' | '”' | '、' | ',' | '。' | '.'
            )
        {
            continue;
        }
        let c = match c {
            'ｰ' | '－' | '-' | '‐' | '‑' | '–' | '—' | '―' | '−' | '～' | '~' | '〜' => 'ー',
            '一' if prev_kana => 'ー',
            _ => c,
        };
        prev_kana = is_kana(c);
        out.push(c);
    }
    out
}

/// The OCR-robust fold used for similarity: [`raw_key`], then katakana → hiragana, voiced /
/// semi-voiced kana → plain, small kana → large, and common kanji/kana look-alikes merged.
pub fn fold_key(s: &str) -> String {
    raw_key(s).chars().map(fold_char).collect()
}

/// Split a trailing upgrade marker: `("名前", true)` for `名前+` / `名前＋`.
pub fn split_upgrade(s: &str) -> (&str, bool) {
    let t = s.trim();
    let stripped = t.trim_end_matches(['+', '＋']);
    (stripped.trim_end(), stripped.len() != t.len())
}

fn width_fold(c: char) -> char {
    match c {
        '\u{3000}' => ' ',
        '（' => '(',
        '）' => ')',
        '\u{FF01}'..='\u{FF5E}' => char::from_u32(c as u32 - 0xFEE0).unwrap_or(c),
        _ => c,
    }
}

fn is_kana(c: char) -> bool {
    matches!(c, '\u{3041}'..='\u{309F}' | '\u{30A0}'..='\u{30FF}')
}

fn fold_char(c: char) -> char {
    // katakana → hiragana (ァ..ヶ)
    let c = match c {
        '\u{30A1}'..='\u{30F6}' => char::from_u32(c as u32 - 0x60).unwrap_or(c),
        _ => c,
    };
    match c {
        // small kana
        'ぁ' => 'あ',
        'ぃ' => 'い',
        'ぅ' => 'う',
        'ぇ' => 'え',
        'ぉ' => 'お',
        'っ' => 'つ',
        'ゃ' => 'や',
        'ゅ' => 'ゆ',
        'ょ' => 'よ',
        'ゎ' => 'わ',
        'ゕ' => 'か',
        'ゖ' => 'け',
        // voiced / semi-voiced
        'が' => 'か',
        'ぎ' => 'き',
        'ぐ' => 'く',
        'げ' => 'け',
        'ご' => 'こ',
        'ざ' => 'さ',
        'じ' => 'し',
        'ず' => 'す',
        'ぜ' => 'せ',
        'ぞ' => 'そ',
        'だ' => 'た',
        'ぢ' => 'ち',
        'づ' => 'つ',
        'で' => 'て',
        'ど' => 'と',
        'ば' | 'ぱ' => 'は',
        'び' | 'ぴ' => 'ひ',
        'ぶ' | 'ぷ' => 'ふ',
        'べ' | 'ぺ' => 'へ',
        'ぼ' | 'ぽ' => 'ほ',
        'ゔ' => 'う',
        // shape look-alikes OCR swaps (after the katakana fold: カ→か, エ→え, ロ→ろ, ニ→に, …)
        '力' => 'か',
        '工' => 'え',
        '口' | '囗' => 'ろ',
        '二' => 'に',
        '夕' => 'た',
        '卜' => 'と',
        '八' => 'は',
        '三' => 'み',
        '〇' | 'O' | 'o' => '0',
        'l' | 'I' | '|' => '1',
        _ => c,
    }
}

// ───────────────────────────── similarity ─────────────────────────────

/// How well `q` occurs inside `d` (`0..=1`): one minus the cheapest edit cost of `q` against any
/// substring of `d`, per query char. A char of `d` that the read skipped costs 0.5 (OCR drops
/// chars), a wrong or extra char costs 1.
pub fn fuzzy_substring_score(q: &[char], d: &[char]) -> f64 {
    let n = q.len();
    if n == 0 {
        return 0.0;
    }
    if d.is_empty() {
        return 0.0;
    }
    let m = d.len();
    let mut prev: Vec<f64> = vec![0.0; m + 1];
    let mut cur: Vec<f64> = vec![0.0; m + 1];
    for i in 1..=n {
        cur[0] = i as f64;
        for j in 1..=m {
            let sub = prev[j - 1] + if q[i - 1] == d[j - 1] { 0.0 } else { 1.0 };
            let del = prev[j] + 1.0;
            let skip = cur[j - 1] + 0.5;
            cur[j] = sub.min(del).min(skip);
        }
        std::mem::swap(&mut prev, &mut cur);
    }
    let best = prev.iter().copied().fold(f64::INFINITY, f64::min);
    (1.0 - best / n as f64).max(0.0)
}

fn char_ratio(a: &[char], b: &[char]) -> f64 {
    if a == b {
        return 1.0;
    }
    let sa: String = a.iter().collect();
    let sb: String = b.iter().collect();
    sequence_matcher_ratio(&sa, &sb)
}

/// Folded-name similarity of a query against one candidate name (`0..=1`), robust to a
/// truncated read (a prefix / fragment of the name).
fn name_similarity(q: &[char], e: &[char]) -> f64 {
    if q.is_empty() || e.is_empty() {
        return 0.0;
    }
    if q == e {
        return 1.0;
    }
    let sm = char_ratio(q, e);
    let trunc = if q.len() >= 3 && q.len() < e.len() {
        fuzzy_substring_score(q, e) * (0.6 + 0.4 * q.len() as f64 / e.len() as f64)
    } else {
        0.0
    };
    sm.max(trunc)
}

fn desc_fold(s: &str) -> Vec<char> {
    // The battle shows 「試験・ステージ内N回」 where masterdata says 「レッスン内N回」.
    fold_key(&s.replace("試験・ステージ", "レッスン").replace("試験ステージ", "レッスン"))
        .chars()
        .filter(|c| !matches!(c, '(' | ')'))
        .collect()
}

fn norm_plan(p: &str) -> String {
    gk_rules::normalize_plan(p)
        .map(str::to_string)
        .unwrap_or_else(|| p.trim().to_string())
}

// ───────────────────────────── index ─────────────────────────────

#[derive(Clone, Debug)]
struct Indexed {
    entry: CatalogEntry,
    upgraded: bool,
    /// Folded base name (no `+`) and folded aliases.
    folds: Vec<Vec<char>>,
    /// Raw base name (no `+`) and raw aliases.
    raws: Vec<Vec<char>>,
    /// Folded base name as a string (family key for de-duplication).
    family: String,
    desc_idx: usize,
    plan: String,
}

#[derive(Clone, Debug, Default)]
struct Catalog {
    entries: Vec<Indexed>,
    /// Unique folded descriptions; `entries[i].desc_idx` points here (index 0 = empty).
    descs: Vec<Vec<char>>,
}

impl Catalog {
    fn build(entries: Vec<CatalogEntry>) -> Self {
        let mut descs: Vec<Vec<char>> = vec![Vec::new()];
        let mut desc_pos: HashMap<Vec<char>, usize> = HashMap::new();
        desc_pos.insert(Vec::new(), 0);
        let mut out = Vec::with_capacity(entries.len());
        for entry in entries {
            let (base, upgraded) = split_upgrade(&entry.name);
            let mut folds: Vec<Vec<char>> = vec![fold_key(base).chars().collect()];
            let mut raws: Vec<Vec<char>> = vec![raw_key(base).chars().collect()];
            for a in &entry.aliases {
                let a_base = split_upgrade(a).0;
                let f: Vec<char> = fold_key(a_base).chars().collect();
                if !f.is_empty() && !folds.contains(&f) {
                    folds.push(f);
                }
                let r: Vec<char> = raw_key(a_base).chars().collect();
                if !r.is_empty() && !raws.contains(&r) {
                    raws.push(r);
                }
            }
            let d = desc_fold(&entry.desc);
            let desc_idx = *desc_pos.entry(d.clone()).or_insert_with(|| {
                descs.push(d);
                descs.len() - 1
            });
            out.push(Indexed {
                upgraded,
                raws,
                family: fold_key(base),
                folds,
                desc_idx,
                plan: norm_plan(&entry.plan),
                entry,
            });
        }
        Catalog {
            entries: out,
            descs,
        }
    }
}

/// Precomputed, normalised masterdata index for every [`CatalogKind`].
#[derive(Clone, Debug, Default)]
pub struct MasterResolver {
    catalogs: BTreeMap<CatalogKind, Catalog>,
}

#[derive(Deserialize)]
struct MasterRow {
    #[serde(default)]
    id: String,
    #[serde(default)]
    name: String,
    #[serde(default)]
    plan: String,
    #[serde(default)]
    rarity: String,
    #[serde(default)]
    lines: Vec<String>,
}

#[derive(Deserialize)]
struct IdolRow {
    #[serde(default)]
    id: String,
    #[serde(default)]
    full_name: String,
    #[serde(default)]
    character_name: String,
    #[serde(default)]
    card_name: String,
    #[serde(default)]
    plan: String,
    #[serde(default)]
    rarity: String,
}

fn rows_from_value(v: serde_json::Value) -> Result<Vec<CatalogEntry>, MasterError> {
    let rows: Vec<MasterRow> = match v {
        serde_json::Value::Array(_) => serde_json::from_value(v)?,
        serde_json::Value::Object(map) => map
            .into_iter()
            .map(|(k, mut val)| {
                if let Some(o) = val.as_object_mut() {
                    o.entry("name").or_insert_with(|| serde_json::Value::String(k.clone()));
                    o.entry("id").or_insert(serde_json::Value::String(k));
                }
                serde_json::from_value(val)
            })
            .collect::<Result<_, _>>()?,
        _ => Vec::new(),
    };
    Ok(rows
        .into_iter()
        .filter(|r| !r.name.trim().is_empty())
        .map(|r| CatalogEntry {
            id: if r.id.is_empty() { r.name.clone() } else { r.id },
            name: r.name,
            plan: r.plan,
            rarity: r.rarity,
            desc: r.lines.concat(),
            aliases: Vec::new(),
        })
        .collect())
}

/// In-memory JSON slices matching the masterdata files under `$GK_DATA/master`.
#[derive(Debug, Clone, Copy, Default)]
pub struct MasterJsonBundle<'a> {
    pub cards: Option<&'a str>,
    pub items: Option<&'a str>,
    pub drinks: Option<&'a str>,
    pub legend: Option<&'a str>,
    pub supports: Option<&'a str>,
    pub memories: Option<&'a str>,
}

fn read_opt_text(path: &Path) -> Result<Option<String>, MasterError> {
    if !path.is_file() {
        return Ok(None);
    }
    fs::read_to_string(path)
        .map(Some)
        .map_err(|source| MasterError::Io {
            path: path.display().to_string(),
            source,
        })
}

impl MasterResolver {
    pub fn new() -> Self {
        Self::default()
    }

    /// Build from in-memory masterdata JSON slices (portable across native and `wasm32`).
    /// `None` fields leave the corresponding catalog empty.
    pub fn from_json_bundle(bundle: &MasterJsonBundle<'_>) -> Result<Self, MasterError> {
        let mut r = Self::new();
        for (kind, raw) in [
            (CatalogKind::Card, bundle.cards),
            (CatalogKind::Item, bundle.items),
            (CatalogKind::Drink, bundle.drinks),
        ] {
            if let Some(raw) = raw {
                let v: serde_json::Value = serde_json::from_str(raw)?;
                r.set_catalog(kind, rows_from_value(v)?);
            }
        }
        if let Some(raw) = bundle.legend {
            let v: serde_json::Value = serde_json::from_str(raw)?;
            r.set_catalog(CatalogKind::Idol, idols_from_legend(&v)?);
        }
        if let Some(raw) = bundle.supports {
            let mut v: serde_json::Value = serde_json::from_str(raw)?;
            if let Some(rows) = v.get_mut("supports").map(serde_json::Value::take) {
                r.set_catalog(CatalogKind::Support, rows_from_value(rows)?);
            }
        }
        if let Some(raw) = bundle.memories {
            let mut v: serde_json::Value = serde_json::from_str(raw)?;
            for (key, kind) in [
                ("gifts", CatalogKind::Memory),
                ("abilities", CatalogKind::MemoryAbility),
            ] {
                if let Some(rows) = v.get_mut(key).map(serde_json::Value::take) {
                    r.set_catalog(kind, rows_from_value(rows)?);
                }
            }
        }
        Ok(r)
    }

    /// Load the masterdata extract written by `tools/exam/masterdata.py`: `cards.json`,
    /// `items.json`, `drinks.json`, the idol cards of `produce_hajime_legend.json`, `supports.json`
    /// (support cards) and `memories.json` (memory gifts and abilities) under `dir`
    /// (`$GK_DATA/master`). Missing files leave that catalog empty.
    pub fn from_dir(dir: impl AsRef<Path>) -> Result<Self, MasterError> {
        let dir = dir.as_ref();
        let cards = read_opt_text(&dir.join("cards.json"))?;
        let items = read_opt_text(&dir.join("items.json"))?;
        let drinks = read_opt_text(&dir.join("drinks.json"))?;
        let legend = read_opt_text(&dir.join("produce_hajime_legend.json"))?;
        let supports = read_opt_text(&dir.join("supports.json"))?;
        let memories = read_opt_text(&dir.join("memories.json"))?;
        Self::from_json_bundle(&MasterJsonBundle {
            cards: cards.as_deref(),
            items: items.as_deref(),
            drinks: drinks.as_deref(),
            legend: legend.as_deref(),
            supports: supports.as_deref(),
            memories: memories.as_deref(),
        })
    }

    /// Replace one catalog (also how memory / support / event catalogs are registered).
    pub fn set_catalog(&mut self, kind: CatalogKind, entries: Vec<CatalogEntry>) {
        self.catalogs.insert(kind, Catalog::build(entries));
    }

    /// Register extra spellings (`(alias, canonical name)`) for entries of `kind`: the OCR-alias keys of
    /// the rule DB (`POW!` → `POW！`, `步` → `一歩`). An alias then matches exactly and resolves to the
    /// entry it names, whatever the plan filter. Pairs whose canonical name is not in the catalog are
    /// skipped; returns how many were added.
    pub fn add_aliases<'a, I>(&mut self, kind: CatalogKind, pairs: I) -> usize
    where
        I: IntoIterator<Item = (&'a str, &'a str)>,
    {
        let Some(cat) = self.catalogs.get(&kind) else {
            return 0;
        };
        let mut entries: Vec<CatalogEntry> = cat.entries.iter().map(|e| e.entry.clone()).collect();
        let mut by_name: HashMap<String, Vec<usize>> = HashMap::new();
        for (i, e) in entries.iter().enumerate() {
            by_name.entry(e.name.clone()).or_default().push(i);
        }
        let mut added = 0;
        for (alias, canonical) in pairs {
            let alias = alias.trim();
            if alias.is_empty() || alias == canonical {
                continue;
            }
            let Some(idx) = by_name.get(canonical) else {
                continue;
            };
            for &i in idx {
                if !entries[i].aliases.iter().any(|a| a == alias) {
                    entries[i].aliases.push(alias.to_string());
                }
            }
            added += 1;
        }
        if added > 0 {
            self.catalogs.insert(kind, Catalog::build(entries));
        }
        added
    }

    /// Register the rule DB's OCR-alias keys (`alias_of`) for cards, items and drinks.
    pub fn add_rule_aliases(&mut self, aliases: &gk_rules::RuleAliases) -> usize {
        let pairs = |m: &'_ BTreeMap<String, String>| -> Vec<(String, String)> {
            m.iter().map(|(a, c)| (a.clone(), c.clone())).collect()
        };
        let mut n = 0;
        for (kind, m) in [
            (CatalogKind::Card, pairs(&aliases.cards)),
            (CatalogKind::Item, pairs(&aliases.items)),
            (CatalogKind::Drink, pairs(&aliases.drinks)),
        ] {
            n += self.add_aliases(kind, m.iter().map(|(a, c)| (a.as_str(), c.as_str())));
        }
        n
    }

    pub fn len(&self, kind: CatalogKind) -> usize {
        self.catalogs.get(&kind).map_or(0, |c| c.entries.len())
    }

    pub fn is_empty(&self, kind: CatalogKind) -> bool {
        self.len(kind) == 0
    }

    /// The entry with this id, if any.
    pub fn entry(&self, kind: CatalogKind, id: &str) -> Option<&CatalogEntry> {
        self.catalogs
            .get(&kind)?
            .entries
            .iter()
            .find(|e| e.entry.id == id)
            .map(|e| &e.entry)
    }

    pub fn resolve_card(&self, text: &str, desc: Option<&str>, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Card, &query(text, desc), c)
    }
    pub fn resolve_item(&self, text: &str, desc: Option<&str>, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Item, &query(text, desc), c)
    }
    pub fn resolve_drink(&self, text: &str, desc: Option<&str>, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Drink, &query(text, desc), c)
    }
    pub fn resolve_idol(&self, text: &str, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Idol, &query(text, None), c)
    }
    pub fn resolve_memory(&self, text: &str, desc: Option<&str>, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Memory, &query(text, desc), c)
    }
    pub fn resolve_support(&self, text: &str, desc: Option<&str>, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Support, &query(text, desc), c)
    }
    pub fn resolve_event(&self, text: &str, c: &Constraints) -> Option<Resolution> {
        self.resolve(CatalogKind::Event, &query(text, None), c)
    }

    /// Snap one read to the closest entry of `kind`. `None` only when the catalog is empty or the
    /// read folds to nothing.
    ///
    /// A cleanly read name outranks a guessed constraint: when the constrained winner is not an
    /// exact (folded) match but an entry outside the plan / rarity / id filters is, that entry wins
    /// with `relaxed` set.
    pub fn resolve(&self, kind: CatalogKind, q: &ResolveQuery, c: &Constraints) -> Option<Resolution> {
        let mut res = self.resolve_constrained(kind, q, c)?;
        if !c.plans.is_empty() && !res.relaxed {
            // The plan is a hint, never a reason to take a worse name: resolve without it too, and keep
            // the plan's pick only when it is within PLAN_TIE_MARGIN of the unconstrained best (and that
            // best is not a name read exactly as written).
            let no_plan = Constraints {
                plans: Vec::new(),
                ..c.clone()
            };
            if let Some(mut free) = self.resolve_constrained(kind, q, &no_plan) {
                let verbatim = |r: &Resolution| r.matched_by == MatchedBy::Exact && r.name_score >= 0.9999;
                if free.id != res.id
                    && (free.confidence > res.confidence + PLAN_TIE_MARGIN || (verbatim(&free) && !verbatim(&res)))
                {
                    free.relaxed = true;
                    res = free;
                }
            }
        }
        let filtered = !c.plans.is_empty() || !c.rarities.is_empty() || !c.ids.is_empty();
        if res.matched_by == MatchedBy::Exact || res.relaxed || !filtered {
            return Some(res);
        }
        let open = Constraints {
            upgraded: c.upgraded,
            prefer_ids: c.prefer_ids.clone(),
            ..Default::default()
        };
        match self.resolve_constrained(kind, q, &open) {
            Some(mut free) if free.matched_by == MatchedBy::Exact => {
                free.relaxed = true;
                Some(free)
            }
            _ => Some(res),
        }
    }

    fn resolve_constrained(&self, kind: CatalogKind, q: &ResolveQuery, c: &Constraints) -> Option<Resolution> {
        let cat = self.catalogs.get(&kind)?;
        if cat.entries.is_empty() {
            return None;
        }
        let (base, q_plus) = split_upgrade(&q.text);
        let qf: Vec<char> = fold_key(base).chars().collect();
        let qd: Vec<char> = q.desc.as_deref().map(desc_fold).unwrap_or_default();
        if qf.is_empty() && qd.is_empty() {
            return None;
        }
        let qr: Vec<char> = raw_key(base).chars().collect();
        let want_upgraded = c.upgraded.unwrap_or(q_plus);
        let upgrade_hard = c.upgraded.is_some();

        let (cands, relaxed) = candidates(cat, c, upgrade_hard.then_some(want_upgraded));

        // Description scores, once per unique description.
        let q_as_desc = qf.len() >= MIN_DESC_QUERY_LEN;
        let mut desc_of_desc: HashMap<usize, f64> = HashMap::new();
        let mut desc_of_name: HashMap<usize, f64> = HashMap::new();
        for &i in &cands {
            let di = cat.entries[i].desc_idx;
            if di == 0 {
                continue;
            }
            let d = &cat.descs[di];
            if !qd.is_empty() {
                desc_of_desc
                    .entry(di)
                    .or_insert_with(|| fuzzy_substring_score(&qd, d));
            }
            if q_as_desc {
                desc_of_name
                    .entry(di)
                    .or_insert_with(|| fuzzy_substring_score(&qf, d));
            }
        }

        let mut scored: Vec<(f64, f64, f64, MatchedBy, usize)> = Vec::with_capacity(cands.len());
        for &i in &cands {
            let e = &cat.entries[i];
            let mut ns = 0.0f64;
            let mut exact = false;
            if !qf.is_empty() {
                for f in &e.folds {
                    let s = name_similarity(&qf, f);
                    if s > ns {
                        ns = s;
                    }
                    exact |= *f == qf;
                }
                // Raw (unfolded) agreement breaks ties between names the fold merges.
                let raw = e.raws.iter().map(|r| char_ratio(&qr, r)).fold(0.0f64, f64::max);
                ns = 0.85 * ns + 0.15 * raw;
            }
            let dd = desc_of_desc.get(&e.desc_idx).copied();
            let mut score = match dd {
                Some(ds) if !qf.is_empty() => 0.7 * ns + 0.3 * ds,
                Some(ds) => 0.8 * ds,
                None => ns,
            };
            let mut by = if exact { MatchedBy::Exact } else { MatchedBy::Name };
            let mut ds_out = dd.unwrap_or(0.0);
            if let Some(&dn) = desc_of_name.get(&e.desc_idx) {
                let as_desc = 0.92 * dn;
                if as_desc > score {
                    score = as_desc;
                    by = MatchedBy::Description;
                    ds_out = dn;
                }
            }
            if e.upgraded != want_upgraded {
                score -= 0.03;
            }
            if !c.prefer_ids.is_empty() && c.prefer_ids.iter().any(|p| p == &e.entry.id) {
                score += 0.03;
            }
            scored.push((score.clamp(0.0, 1.0), ns, ds_out, by, i));
        }
        // Highest score; ties keep catalog order (masterdata order, lowest id first).
        scored.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal).then(a.4.cmp(&b.4)));
        let &(score, ns, ds, by, best) = scored.first()?;
        let be = &cat.entries[best];
        let runner_up = scored
            .iter()
            .find(|s| cat.entries[s.4].entry.name != be.entry.name)
            .map(|s| {
                let e = &cat.entries[s.4].entry;
                (e.id.clone(), e.name.clone(), round4(s.0))
            });
        Some(Resolution {
            kind,
            id: be.entry.id.clone(),
            name: be.entry.name.clone(),
            plan: be.entry.plan.clone(),
            rarity: be.entry.rarity.clone(),
            desc: be.entry.desc.clone(),
            upgraded: be.upgraded,
            confidence: round4(score),
            name_score: round4(ns),
            desc_score: round4(ds),
            matched_by: by,
            low_confidence: score < LOW_CONFIDENCE,
            relaxed,
            runner_up,
        })
    }

    /// Resolve every row of one on-screen list. Rows that read as a description fragment of
    /// another listed entry become [`ListRole::Description`]; with `unique` (or a kind whose lists
    /// cannot repeat, see [`CatalogKind::list_allows_duplicates`]) a repeated entry — same id, or
    /// the base and `+` of one entry — becomes [`ListRole::Duplicate`] and the kept row takes the
    /// upgraded resolution. Rows that fold to nothing are left out.
    pub fn resolve_list(
        &self,
        kind: CatalogKind,
        rows: &[ResolveQuery],
        c: &Constraints,
        unique: Option<bool>,
    ) -> Vec<ListEntry> {
        let unique = unique.unwrap_or(!kind.list_allows_duplicates());
        let Some(cat) = self.catalogs.get(&kind) else {
            return Vec::new();
        };
        let mut out: Vec<ListEntry> = rows
            .iter()
            .enumerate()
            .filter_map(|(i, q)| {
                self.resolve(kind, q, c).map(|r| ListEntry {
                    index: i,
                    role: ListRole::Entry,
                    of_index: None,
                    resolution: r,
                })
            })
            .collect();

        // Description fragments: fold into the listed entry whose description they are.
        // A low-confidence name read that occurs in a confidently listed entry's description is
        // a wrapped tail line (`外に移動`), not an entry either.
        let is_anchor = |le: &ListEntry| {
            le.resolution.matched_by != MatchedBy::Description && !le.resolution.low_confidence
        };
        let anchors: Vec<(usize, String)> = out
            .iter()
            .filter(|le| is_anchor(le))
            .map(|le| (le.index, le.resolution.id.clone()))
            .collect();
        for le in out.iter_mut() {
            if is_anchor(le) {
                continue;
            }
            let tail = le.resolution.matched_by != MatchedBy::Description;
            let (base, _) = split_upgrade(&rows[le.index].text);
            let qf: Vec<char> = fold_key(base).chars().collect();
            if qf.len() < 3 {
                continue;
            }
            let mut best: Option<(f64, usize, usize)> = None; // (score, -distance, index)
            for (ai, aid) in &anchors {
                let Some(ae) = cat.entries.iter().find(|e| &e.entry.id == aid) else {
                    continue;
                };
                let s = fuzzy_substring_score(&qf, &cat.descs[ae.desc_idx]);
                let dist = if *ai < le.index { le.index - ai } else { 1000 + ai - le.index };
                let better = match best {
                    None => true,
                    Some((bs, bd, _)) => s > bs + 1e-9 || ((s - bs).abs() <= 1e-9 && dist < bd),
                };
                if better {
                    best = Some((s, dist, *ai));
                }
            }
            if let Some((s, _, ai)) = best {
                let need = if tail { 0.85 } else { 0.6f64.max(le.resolution.desc_score - 0.05) };
                if s >= need {
                    le.role = ListRole::Description;
                    le.of_index = Some(ai);
                }
            }
        }

        if unique {
            let mut kept: HashMap<String, usize> = HashMap::new(); // family -> position in `out`
            for pos in 0..out.len() {
                if out[pos].role != ListRole::Entry {
                    continue;
                }
                let fam = cat
                    .entries
                    .iter()
                    .find(|e| e.entry.id == out[pos].resolution.id)
                    .map(|e| e.family.clone())
                    .unwrap_or_else(|| out[pos].resolution.id.clone());
                match kept.get(&fam) {
                    None => {
                        kept.insert(fam, pos);
                    }
                    Some(&kp) => {
                        if out[pos].resolution.upgraded && !out[kp].resolution.upgraded {
                            out[kp].resolution = out[pos].resolution.clone();
                        }
                        out[pos].role = ListRole::Duplicate;
                        out[pos].of_index = Some(out[kp].index);
                    }
                }
            }
        }
        out
    }
}

fn query(text: &str, desc: Option<&str>) -> ResolveQuery {
    ResolveQuery {
        text: text.to_string(),
        desc: desc.map(str::to_string),
    }
}

use gk_rules::round4;

/// Candidate indices after constraints; a filter that empties the set is dropped (`relaxed`).
fn candidates(cat: &Catalog, c: &Constraints, upgraded: Option<bool>) -> (Vec<usize>, bool) {
    let all: Vec<usize> = (0..cat.entries.len()).collect();
    let mut relaxed = false;
    let mut cur = all;
    let plans: Vec<String> = c.plans.iter().map(|p| norm_plan(p)).filter(|p| !p.is_empty()).collect();
    let rarities: Vec<String> = c.rarities.iter().map(|r| r.trim().to_ascii_uppercase()).collect();
    type Filter<'a> = Box<dyn Fn(&Indexed) -> bool + 'a>;
    let mut filters: Vec<Filter> = Vec::new();
    if !c.ids.is_empty() {
        filters.push(Box::new(|e: &Indexed| c.ids.iter().any(|id| id == &e.entry.id)));
    }
    if !plans.is_empty() {
        filters.push(Box::new(move |e: &Indexed| {
            e.plan.is_empty() || e.plan == "フリー" || plans.contains(&e.plan)
        }));
    }
    if !rarities.is_empty() {
        filters.push(Box::new(move |e: &Indexed| {
            rarities.contains(&e.entry.rarity.trim().to_ascii_uppercase())
        }));
    }
    if let Some(u) = upgraded {
        filters.push(Box::new(move |e: &Indexed| e.upgraded == u));
    }
    for f in filters {
        let next: Vec<usize> = cur.iter().copied().filter(|&i| f(&cat.entries[i])).collect();
        if next.is_empty() {
            relaxed = true;
        } else {
            cur = next;
        }
    }
    (cur, relaxed)
}

fn idols_from_legend(v: &serde_json::Value) -> Result<Vec<CatalogEntry>, MasterError> {
    let Some(idols) = v.get("idols") else {
        return Ok(Vec::new());
    };
    let rows: Vec<IdolRow> = match idols {
        serde_json::Value::Object(map) => map
            .values()
            .map(|x| serde_json::from_value(x.clone()))
            .collect::<Result<_, _>>()?,
        serde_json::Value::Array(_) => serde_json::from_value(idols.clone())?,
        _ => Vec::new(),
    };
    Ok(rows
        .into_iter()
        .filter(|r| !r.full_name.is_empty() || !r.card_name.is_empty())
        .map(|r| {
            let name = if r.full_name.is_empty() {
                format!("{}【{}】", r.character_name, r.card_name)
            } else {
                r.full_name
            };
            let mut aliases = Vec::new();
            if !r.card_name.is_empty() {
                aliases.push(r.card_name);
            }
            CatalogEntry {
                id: if r.id.is_empty() { name.clone() } else { r.id },
                name,
                plan: r.plan,
                rarity: r.rarity,
                desc: String::new(),
                aliases,
            }
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn e(id: &str, name: &str, plan: &str, rarity: &str, desc: &str) -> CatalogEntry {
        CatalogEntry {
            id: id.into(),
            name: name.into(),
            plan: plan.into(),
            rarity: rarity.into(),
            desc: desc.into(),
            aliases: Vec::new(),
        }
    }

    // Hand-typed from the in-game P-item list (what the screen shows), not copied from masterdata.
    const DROP_BASIC: &str = "名前に「基本」を含むスキルカードを除外に移動";

    fn fixture() -> MasterResolver {
        let mut r = MasterResolver::new();
        r.set_catalog(
            CatalogKind::Item,
            vec![
                e("it-kisho", "はつぼし記章", "フリー", "Ssr", &format!("レッスン開始時、スキルカード（R以上）が21枚以上の場合、体力回復7{DROP_BASIC}")),
                e("it-medal-or", "はつぼしメダル（橙）", "センス", "Ssr", &format!("レッスン開始時、スキルカード（R以上）が21枚以上の場合、好調5ターン{DROP_BASIC}")),
                e("it-glass-or", "ガラスはつみ（橙）", "センス", "Ssr", &format!("レッスン開始時、スキルカード（R以上）が21枚以上の場合、集中+5{DROP_BASIC}")),
                e("it-medal-wh", "はつぼしメダル（白）", "ロジック", "Ssr", &format!("レッスン開始時、スキルカード（R以上）が21枚以上の場合、好印象+5{DROP_BASIC}")),
                e("it-pumpkin", "王子様隠しかぼちゃ", "センス", "Sr", "好調効果のスキルカード強化時、ダンスが700以上の場合、ダンス上昇+20Pポイント+10（プロデュース中3回）"),
                e("it-talent", "天性の才能", "センス", "Ssr", "試験・ステージ開始時、好調3ターン"),
                e("it-album", "仲良しアルバム", "フリー", "Sr", "レッスン終了時、Pポイント+5"),
                e("it-hanky", "紳士風ハンカチーフ", "フリー", "R", "ターン開始時、好調状態の場合、パラメータ+3（レッスン内1回）"),
                e("it-hanky+", "紳士風ハンカチーフ+", "フリー", "R", "ターン開始時、好調状態の場合、パラメータ+5（レッスン内1回）"),
            ],
        );
        r.set_catalog(
            CatalogKind::Card,
            vec![
                e("c-appeal", "アピールの基本", "フリー", "N", "パラメータ+9"),
                e("c-appeal+", "アピールの基本+", "フリー", "N", "パラメータ+14"),
                e("c-stand", "スタンドプレー", "センス", "R", "パラメータ+12"),
                e("c-kimi", "輝くキミへ", "ロジック", "SSR", "好印象+4"),
                e("c-kiai", "気合十分！", "フリー", "N", "元気+2"),
            ],
        );
        r.set_catalog(
            CatalogKind::Drink,
            vec![
                e("d-water", "初星水", "フリー", "R", "パラメータ+10"),
                e("d-coffee", "アイスコーヒー", "センス", "R", "好調2ターン"),
                e("d-tea", "ルイボスティー", "ロジック", "R", "好印象+3"),
            ],
        );
        r
    }

    #[test]
    fn folds_dakuten_small_kana_and_width() {
        assert_eq!(fold_key("王子様隠しかぼちゃ"), fold_key("王子様隠しかほちや"));
        assert_eq!(fold_key("アイスコーヒ一"), fold_key("アイスコーヒー"));
        assert_eq!(fold_key("気合十分!"), fold_key("気合十分！"));
        assert_eq!(fold_key("ポーチ(赤)"), fold_key("ポーチ（赤）"));
        assert_eq!(split_upgrade("アピールの基本＋"), ("アピールの基本", true));
    }

    #[test]
    fn misread_pumpkin_snaps_to_canonical() {
        let r = fixture();
        let res = r.resolve_item("王子様隠しかほちや", None, &Constraints::default()).unwrap();
        assert_eq!(res.id, "it-pumpkin");
        assert_eq!(res.name, "王子様隠しかぼちゃ");
        assert!(res.confidence > 0.9, "{res:?}");
        assert!(!res.low_confidence);
    }

    #[test]
    fn exact_name_is_exact() {
        let r = fixture();
        let res = r.resolve_item("天性の才能", None, &Constraints::default()).unwrap();
        assert_eq!(res.matched_by, MatchedBy::Exact);
        assert!(res.confidence >= 0.99);
    }

    #[test]
    fn upgrade_marker_picks_upgraded_entry() {
        let r = fixture();
        let c = Constraints::default();
        assert_eq!(r.resolve_card("アピールの基本＋", None, &c).unwrap().id, "c-appeal+");
        assert_eq!(r.resolve_card("アピールの基本", None, &c).unwrap().id, "c-appeal");
        let hard = Constraints { upgraded: Some(true), ..Default::default() };
        assert_eq!(r.resolve_card("アピールの基本", None, &hard).unwrap().id, "c-appeal+");
    }

    #[test]
    fn long_vowel_kanji_and_lookalikes() {
        let r = fixture();
        let c = Constraints::default();
        assert_eq!(r.resolve_drink("アイスコーヒ一", None, &c).unwrap().name, "アイスコーヒー");
        assert_eq!(r.resolve_card("スタンドプレ一", None, &c).unwrap().name, "スタンドプレー");
        assert_eq!(r.resolve_card("輝くキ三へ", None, &c).unwrap().name, "輝くキミへ");
        assert_eq!(r.resolve_card("気合十分!+", None, &c).unwrap().name, "気合十分！");
    }

    #[test]
    fn truncated_and_garbage_reads_still_snap() {
        let r = fixture();
        let c = Constraints::default();
        let res = r.resolve_item("紳士風ハンカ", None, &c).unwrap();
        assert_eq!(res.name, "紳士風ハンカチーフ");
        // garbage always snaps (never None) but flags low confidence
        let g = r.resolve_item("ゑゑゑ", None, &c).unwrap();
        assert!(g.low_confidence, "{g:?}");
    }

    #[test]
    fn description_fragment_resolves_by_description() {
        let r = fixture();
        let c = Constraints { plans: vec!["センス".into()], ..Default::default() };
        let res = r.resolve_item("名前に「基本」を含むスドを除", None, &c).unwrap();
        assert_eq!(res.matched_by, MatchedBy::Description);
        assert!(res.desc_score > 0.8, "{res:?}");
        // plan filter: never a ロジック item
        assert_ne!(res.id, "it-medal-wh");
    }

    #[test]
    fn explicit_description_disambiguates_same_family() {
        let r = fixture();
        let c = Constraints::default();
        let res = r
            .resolve_item("ガラスはつみ", Some("レッスン開始時、スキルカード（R以上）が21枚以上の場合、集中+5"), &c)
            .unwrap();
        assert_eq!(res.id, "it-glass-or");
    }

    #[test]
    fn exact_name_beats_a_wrong_plan_guess() {
        let r = fixture();
        let c = Constraints { plans: vec!["ロジック".into()], ..Default::default() };
        let res = r.resolve_item("王子様隠しかほちや", None, &c).unwrap();
        assert_eq!(res.id, "it-pumpkin");
        assert!(res.relaxed);
    }

    #[test]
    fn plan_only_breaks_near_ties() {
        let mut r = fixture();
        r.set_catalog(
            CatalogKind::Card,
            vec![
                e("c-tenkan", "気分転換", "ロジック", "N", "元気の100%分パラメータ上昇"),
                e("c-kiai", "気合十分！", "センス", "N", "元気+2"),
            ],
        );
        let c = Constraints { plans: vec!["センス".into()], ..Default::default() };
        // `换` (simplified) for `換`: a strong unconstrained name match beats the plan's guess.
        let res = r.resolve_card("気分転换", None, &c).unwrap();
        assert_eq!(res.name, "気分転換");
        assert!(res.relaxed);
        // Without a plan the same read is the same card.
        let res = r.resolve_card("気分転换", None, &Constraints::default()).unwrap();
        assert_eq!(res.name, "気分転換");
    }

    #[test]
    fn plan_breaks_a_near_tie() {
        let mut r = MasterResolver::new();
        r.set_catalog(
            CatalogKind::Card,
            vec![
                e("c-a", "ハイタッチA", "ロジック", "R", ""),
                e("c-b", "ハイタッチB", "センス", "R", ""),
            ],
        );
        let c = Constraints { plans: vec!["センス".into()], ..Default::default() };
        assert_eq!(r.resolve_card("ハイタッチ", None, &c).unwrap().id, "c-b");
        let c = Constraints { plans: vec!["ロジック".into()], ..Default::default() };
        assert_eq!(r.resolve_card("ハイタッチ", None, &c).unwrap().id, "c-a");
    }

    #[test]
    fn rule_db_aliases_resolve_to_their_entry() {
        let mut r = MasterResolver::new();
        r.set_catalog(
            CatalogKind::Card,
            vec![
                e("c-sleepy", "眠気", "フリー", "N", ""),
                e("c-ippo", "一歩", "アノマリー", "R", "パラメータ+15"),
                e("c-ippo+", "一歩+", "アノマリー", "R", "パラメータ+23"),
                e("c-pow", "POW！", "ロジック", "SSR", ""),
            ],
        );
        // Without the alias `步` is nothing like `一歩`.
        assert_ne!(r.resolve_card("步", None, &Constraints::default()).unwrap().id, "c-ippo");
        let n = r.add_aliases(CatalogKind::Card, [("步", "一歩"), ("步+", "一歩+"), ("POW!", "POW！"), ("x", "missing")]);
        assert_eq!(n, 3);
        let sense = Constraints { plans: vec!["センス".into()], ..Default::default() };
        for c in [Constraints::default(), sense] {
            let res = r.resolve_card("步", None, &c).unwrap();
            assert_eq!((res.id.as_str(), res.matched_by), ("c-ippo", MatchedBy::Exact));
            assert_eq!(res.confidence, 1.0);
            assert_eq!(r.resolve_card("步+", None, &c).unwrap().id, "c-ippo+");
            assert_eq!(r.resolve_card("POW!", None, &c).unwrap().name, "POW！");
        }
    }

    #[test]
    fn plan_constraint_relaxes_when_empty() {
        let r = fixture();
        let c = Constraints { plans: vec!["ロジック".into()], ids: vec!["it-pumpkin".into()], ..Default::default() };
        let res = r.resolve_item("王子様隠しかぼちゃ", None, &c).unwrap();
        assert_eq!(res.id, "it-pumpkin");
        assert!(res.relaxed);
    }

    #[test]
    fn last_battle_item_list_is_cleaned() {
        // The P-item list of the failed run's `last_battle_spec`.
        let r = fixture();
        let rows: Vec<ResolveQuery> = [
            "天性の才能",
            "王子様隠しかぼちゃ",
            "仲良しアルバム",
            "はつぼし記章",
            "名前に「基本」を含むスドを除",
            "名前に「基本」を含むスカドを除",
            "王子様隠しかほちや",
        ]
        .iter()
        .map(|s| ResolveQuery::new(*s))
        .collect();
        let c = Constraints { plans: vec!["センス".into()], ..Default::default() };
        let out = r.resolve_list(CatalogKind::Item, &rows, &c, None);
        let entries: Vec<&str> = out
            .iter()
            .filter(|l| l.role == ListRole::Entry)
            .map(|l| l.resolution.name.as_str())
            .collect();
        assert_eq!(entries, ["天性の才能", "王子様隠しかぼちゃ", "仲良しアルバム", "はつぼし記章"]);
        assert_eq!(out[4].role, ListRole::Description);
        assert_eq!(out[4].of_index, Some(3));
        assert_eq!(out[5].role, ListRole::Description);
        assert_eq!(out[5].of_index, Some(3));
        assert_eq!(out[6].role, ListRole::Duplicate);
        assert_eq!(out[6].of_index, Some(1));
    }

    #[test]
    fn wrapped_tail_line_is_not_an_item() {
        let r = fixture();
        let rows = vec![
            ResolveQuery::with_desc("はつぼし記章", "試・ステー開始時、スルカード(R以上)が21枚以上の場合、体力回復7"),
            ResolveQuery::new("外に移動"),
        ];
        let out = r.resolve_list(CatalogKind::Item, &rows, &Constraints::default(), None);
        assert_eq!(out[0].role, ListRole::Entry);
        assert_eq!(out[0].resolution.id, "it-kisho");
        assert_eq!(out[1].role, ListRole::Description, "{:?}", out[1]);
        assert_eq!(out[1].of_index, Some(0));
    }

    #[test]
    fn garbled_name_and_text_resolve_by_description() {
        let r = fixture();
        // The name line was lost; only the garbled description was read.
        let res = r
            .resolve_item("", Some("好調効果のスルド強化時、ダンスが700以上の場合、ダンス上昇+20"), &Constraints::default())
            .unwrap();
        assert_eq!(res.id, "it-pumpkin");
    }

    #[test]
    fn unique_list_keeps_upgraded_copy() {
        let r = fixture();
        let rows = vec![ResolveQuery::new("紳士風ハンカチーフ"), ResolveQuery::new("紳士風ハンカチーフ+")];
        let out = r.resolve_list(CatalogKind::Item, &rows, &Constraints::default(), None);
        assert_eq!(out[0].role, ListRole::Entry);
        assert_eq!(out[0].resolution.name, "紳士風ハンカチーフ+");
        assert_eq!(out[1].role, ListRole::Duplicate);
        // decks can hold duplicates
        let rows = vec![ResolveQuery::new("アピールの基本"), ResolveQuery::new("アピールの基本")];
        let out = r.resolve_list(CatalogKind::Card, &rows, &Constraints::default(), None);
        assert!(out.iter().all(|l| l.role == ListRole::Entry));
    }

    #[test]
    fn idol_aliases_and_empty_catalogs() {
        let mut r = fixture();
        r.set_catalog(
            CatalogKind::Idol,
            vec![CatalogEntry {
                id: "i_card-amao-1-000".into(),
                name: "有村麻央【学園生活】".into(),
                plan: "センス".into(),
                rarity: "R".into(),
                desc: String::new(),
                aliases: vec!["学園生活".into()],
            }],
        );
        assert_eq!(r.resolve_idol("学園生活", &Constraints::default()).unwrap().matched_by, MatchedBy::Exact);
        assert!(r.resolve_support("なにか", None, &Constraints::default()).is_none());
    }

    #[test]
    fn kind_parse_round_trips() {
        for k in CatalogKind::ALL {
            assert_eq!(CatalogKind::parse(k.as_str()), Some(k));
        }
    }
}

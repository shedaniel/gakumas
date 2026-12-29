//! Pure, zero-`unsafe` OCR-scene parser for the read-only companion scanner.
//!
//! Reuses `gk-produce-ui` (`SceneItem`, `ScreenInfo`, `clean_text`, `norm_scene_text`)
//! and `gk-produce` (`MasterResolver`, `CatalogKind`, `box_v1`) with zero hardcoded
//! pixel coordinates — all associations are derived from OCR text cues and relative
//! anchor proximity.

use std::collections::BTreeSet;

use gk_produce::box_v1::{
    BoxIdol, BoxMemory, BoxMemoryCard, BoxSupport, MAX_LIMIT_BREAK, MAX_MEMORY_STAT,
    MAX_SUPPORT_LEVEL, MAX_TRAINING_LEVEL, compact_plan_code,
};
use gk_produce::resolve::{CatalogKind, Constraints, MasterResolver, ResolveQuery};
use gk_produce_ui::{SceneItem, ScreenInfo, clean_text, norm_scene_text};

/// Minimum masterdata snap confidence required for passive scanner ingestion.
/// Higher than `LOW_CONFIDENCE` (0.60) so scrolling motion / UI chrome never pollutes a box.
pub const MIN_SCAN_CONFIDENCE: f64 = 0.72;

/// Scanner-level classification combining inventory screens with `gk-produce-ui` `ScreenKind`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ScannerScreenKind {
    SupportList,
    SupportDetail,
    MemoryList,
    MemoryDetail,
    IdolList,
    IdolDetail,
    Produce(String),
}

impl ScannerScreenKind {
    pub fn as_str(&self) -> &str {
        match self {
            ScannerScreenKind::SupportList => "support_list",
            ScannerScreenKind::SupportDetail => "support_detail",
            ScannerScreenKind::MemoryList => "memory_list",
            ScannerScreenKind::MemoryDetail => "memory_detail",
            ScannerScreenKind::IdolList => "idol_list",
            ScannerScreenKind::IdolDetail => "idol_detail",
            ScannerScreenKind::Produce(s) => s.as_str(),
        }
    }
}

/// Items extracted from a single OCR scene before session deduplication.
#[derive(Debug, Clone, Default)]
pub struct ExtractedSceneData {
    pub screen_kind: String,
    pub supports: Vec<BoxSupport>,
    pub memories: Vec<BoxMemory>,
    pub idols: Vec<BoxIdol>,
}

const UI_CHROME_SKIP: &[&str] = &[
    "戻る",
    "閉じる",
    "決定",
    "決定する",
    "キャンセル",
    "フィルタ",
    "フィルター",
    "絞り込み",
    "並び替え",
    "ソート",
    "編成",
    "詳細",
    "一覧",
    "所持",
    "未所持",
    "強化",
    "上限解放",
    "才能開花",
    "特訓",
    "サポートカード",
    "サポート一覧",
    "サポート詳細",
    "サポート編成",
    "サポート選択",
    "サポートイベント",
    "サポートアビリティ",
    "メモリー",
    "メモリー一覧",
    "メモリー詳細",
    "メモリー編成",
    "メモリー選択",
    "獲得スキルカード",
    "スキルカード",
    "アビリティ",
    "パラメータ",
    "Pアイテム",
    "Pアイドル",
    "アイドル一覧",
    "アイドル詳細",
    "アイドル選択",
    "センス",
    "ロジック",
    "アノマリー",
    "フリー",
    "ボーカル",
    "ダンス",
    "ビジュアル",
    "お気に入り",
    "ロック",
    "保護",
    "変換",
];

fn is_ui_chrome(cleaned: &str) -> bool {
    if cleaned.chars().count() < 2 {
        return true;
    }
    if UI_CHROME_SKIP.contains(&cleaned) {
        return true;
    }
    // Pure numbers, levels, or punctuation are not card/idol names.
    cleaned
        .chars()
        .all(|c| c.is_ascii_digit() || matches!(c, '/' | '.' | ':' | '+' | '-' | '%' | '％' | '★' | '☆'))
}

fn joined_scene_text(items: &[SceneItem]) -> String {
    items
        .iter()
        .map(|it| clean_text(&it.text))
        .filter(|t| !t.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Classify a passive-scanner scene, recognizing inventory screens alongside `gk-produce-ui`.
pub fn detect_scanner_screen(
    items: &[SceneItem],
    screen_info: &ScreenInfo,
    screen_hint: Option<&str>,
) -> ScannerScreenKind {
    if let Some(hint) = screen_hint.map(str::trim).filter(|s| !s.is_empty()) {
        match hint {
            "support_list" => return ScannerScreenKind::SupportList,
            "support_detail" => return ScannerScreenKind::SupportDetail,
            "memory_list" => return ScannerScreenKind::MemoryList,
            "memory_detail" => return ScannerScreenKind::MemoryDetail,
            "idol_list" => return ScannerScreenKind::IdolList,
            "idol_detail" => return ScannerScreenKind::IdolDetail,
            _ => {}
        }
    }

    let joined = joined_scene_text(items);
    let has_support_cue = joined.contains("サポート詳細")
        || joined.contains("サポート一覧")
        || joined.contains("サポートカード")
        || joined.contains("サポートアビリティ")
        || joined.contains("サポートイベント")
        || (joined.contains("サポート") && joined.contains("上限解放"));
    if has_support_cue {
        if joined.contains("サポート詳細")
            || joined.contains("サポートアビリティ")
            || joined.contains("サポートイベント")
        {
            return ScannerScreenKind::SupportDetail;
        }
        return ScannerScreenKind::SupportList;
    }

    let has_memory_cue = joined.contains("メモリー詳細")
        || joined.contains("メモリー一覧")
        || joined.contains("メモリー編成")
        || (joined.contains("メモリー")
            && (joined.contains("アビリティ")
                || joined.contains("獲得スキルカード")
                || joined.contains("スキルカード")));
    if has_memory_cue {
        if joined.contains("メモリー詳細")
            || joined.contains("獲得スキルカード")
            || joined.contains("アビリティ")
        {
            return ScannerScreenKind::MemoryDetail;
        }
        return ScannerScreenKind::MemoryList;
    }

    let has_idol_cue = joined.contains("Pアイドル")
        || joined.contains("アイドル一覧")
        || joined.contains("アイドル詳細")
        || joined.contains("才能開花")
        || joined.contains("特訓段階");
    if has_idol_cue {
        if joined.contains("アイドル詳細")
            || joined.contains("才能開花")
            || joined.contains("特訓段階")
        {
            return ScannerScreenKind::IdolDetail;
        }
        return ScannerScreenKind::IdolList;
    }

    ScannerScreenKind::Produce(screen_info.kind.as_str().to_string())
}

/// Parse `Lv.50` / `Lv50` / `Lv.50/60` from a text string, returning `(level, cap_opt)`.
pub fn parse_level_token(text: &str) -> Option<(u32, Option<u32>)> {
    let norm = norm_scene_text(text);
    let upper = norm.to_ascii_uppercase();
    let idx = upper.find("LV")?;
    let rest = &upper[idx + 2..];
    let rest = rest.trim_start_matches(['.', ':', ' ', '　']);
    let lv_digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    let lv: u32 = lv_digits.parse().ok()?;
    if lv == 0 || lv > MAX_SUPPORT_LEVEL {
        return None;
    }
    let after = &rest[lv_digits.len()..];
    let cap = if let Some(cap_part) = after.trim_start().strip_prefix('/') {
        let cap_digits: String = cap_part
            .trim_start()
            .chars()
            .take_while(|c| c.is_ascii_digit())
            .collect();
        cap_digits.parse::<u32>().ok()
    } else {
        None
    };
    Some((lv, cap))
}

/// Infer support limit break (`0..=4`) from level cap and card rarity:
/// - `SSR`: `40..=60` step 5 (`40→0, 45→1, 50→2, 55→3, 60→4`)
/// - `SR`:  `30..=50` step 5 (`30→0, 35→1, 40→2, 45→3, 50→4`)
/// - `R`:   `20..=40` step 5 (`20→0, 25→1, 30→2, 35→3, 40→4`)
pub fn infer_lb_from_cap(cap: u32, rarity: Option<&str>) -> Option<u32> {
    let base = match rarity.map(|r| r.trim().to_ascii_uppercase()).as_deref() {
        Some("SSR") => 40,
        Some("SR") => 30,
        Some("R") => 20,
        _ => return None,
    };
    if cap < base || (cap - base) % 5 != 0 {
        return None;
    }
    let lb = (cap - base) / 5;
    (lb <= MAX_LIMIT_BREAK).then_some(lb)
}

/// Parse explicit limit-break marker (`LB 2`, `上限解放 3`, `才能開花 2`, `★3`, `2凸`).
pub fn parse_limit_break_token(text: &str) -> Option<u32> {
    let norm = norm_scene_text(text);
    let upper = norm.to_ascii_uppercase();
    for prefix in ["上限解放", "才能開花", "LB"] {
        if let Some(idx) = upper.find(prefix) {
            let rest = upper[idx + prefix.len()..]
                .trim_start_matches(['.', ':', ' ', '+', '＋', '　']);
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            if let Ok(lb) = digits.parse::<u32>() {
                if lb <= MAX_LIMIT_BREAK {
                    return Some(lb);
                }
            }
        }
    }
    // Count filled stars `★★★☆` -> 3
    let stars = norm.chars().filter(|&c| c == '★').count();
    if stars > 0 && stars <= MAX_LIMIT_BREAK as usize {
        return Some(stars as u32);
    }
    // `N凸`
    if let Some(pos) = norm.find('凸') {
        let before = norm[..pos].trim_end();
        if let Some(ch) = before.chars().last().filter(|c| c.is_ascii_digit()) {
            let lb = ch.to_digit(10)?;
            if lb <= MAX_LIMIT_BREAK {
                return Some(lb);
            }
        }
    }
    None
}

/// Parse idol training level (`特訓 6`, `特訓段階 4`).
pub fn parse_training_level_token(text: &str) -> Option<u32> {
    let norm = norm_scene_text(text);
    for prefix in ["特訓段階", "特訓"] {
        if let Some(idx) = norm.find(prefix) {
            let rest = norm[idx + prefix.len()..]
                .trim_start_matches(['.', ':', ' ', 'L', 'v', 'V', '　']);
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            if let Ok(tlv) = digits.parse::<u32>() {
                if tlv <= MAX_TRAINING_LEVEL {
                    return Some(tlv);
                }
            }
        }
    }
    None
}

/// Strip leading/trailing level or LB badges so a combined OCR line can still snap cleanly.
fn strip_level_and_lb_suffix(text: &str) -> String {
    let mut s = clean_text(text);
    let upper = s.to_ascii_uppercase();
    if let Some(idx) = upper.find("LV") {
        if idx > 0 {
            s = s[..idx].trim().to_string();
        }
    }
    for marker in ["上限解放", "才能開花", "特訓段階", "特訓", "★", "☆"] {
        if let Some(idx) = s.find(marker) {
            if idx > 0 {
                s = s[..idx].trim().to_string();
            }
        }
    }
    s
}

/// Find the closest level/LB metadata item anchored near `anchor` (or anywhere on a detail screen).
fn find_nearby_level_and_lb(
    anchor: &SceneItem,
    items: &[SceneItem],
    is_detail_screen: bool,
    support_rarity: Option<&str>,
) -> (Option<u32>, Option<u32>) {
    let mut best_lv: Option<(f64, u32, Option<u32>)> = None;
    let mut best_lb: Option<(f64, u32)> = None;

    // First check the anchor's own text.
    if let Some((lv, cap)) = parse_level_token(&anchor.text) {
        best_lv = Some((0.0, lv, cap));
    }
    if let Some(lb) = parse_limit_break_token(&anchor.text) {
        best_lb = Some((0.0, lb));
    }

    let [ax, ay] = anchor.centre();
    for other in items {
        if std::ptr::eq(anchor, other) {
            continue;
        }
        let [bx, by] = other.centre();
        let dist = ((ax - bx).powi(2) + (ay - by).powi(2)).sqrt();
        let in_reach = is_detail_screen || anchor.near(other, 0.25);
        if !in_reach {
            continue;
        }
        if let Some((lv, cap)) = parse_level_token(&other.text) {
            if best_lv.map_or(true, |(d, _, _)| dist < d) {
                best_lv = Some((dist, lv, cap));
            }
        }
        if let Some(lb) = parse_limit_break_token(&other.text) {
            if best_lb.map_or(true, |(d, _)| dist < d) {
                best_lb = Some((dist, lb));
            }
        }
    }

    let level = best_lv.map(|(_, lv, _)| lv);
    let lb = best_lb
        .map(|(_, lb)| lb)
        .or_else(|| {
            best_lv.and_then(|(_, _, cap)| cap.and_then(|c| infer_lb_from_cap(c, support_rarity)))
        });
    (level, lb)
}

/// Extract support cards observed on a support list/detail scene.
pub fn extract_supports(
    items: &[SceneItem],
    resolver: &MasterResolver,
    is_detail_screen: bool,
) -> Vec<BoxSupport> {
    let mut out = Vec::new();
    let constraints = Constraints::default();

    for item in items {
        let candidate = strip_level_and_lb_suffix(&item.text);
        if is_ui_chrome(&candidate) {
            continue;
        }
        let Some(res) = resolver.resolve(
            CatalogKind::Support,
            &ResolveQuery::new(&candidate),
            &constraints,
        ) else {
            continue;
        };
        if res.low_confidence || res.confidence < MIN_SCAN_CONFIDENCE {
            continue;
        }
        if !res.id.starts_with("s_card-") {
            continue;
        }
        let (level, limit_break) =
            find_nearby_level_and_lb(item, items, is_detail_screen, Some(res.rarity.as_str()));
        out.push(BoxSupport {
            id: res.id,
            level,
            limit_break,
        });
    }
    out
}

/// Extract P-Idols observed on an idol list/detail scene.
pub fn extract_idols(
    items: &[SceneItem],
    resolver: &MasterResolver,
    is_detail_screen: bool,
) -> Vec<BoxIdol> {
    let mut out = Vec::new();
    let constraints = Constraints::default();

    for item in items {
        let candidate = strip_level_and_lb_suffix(&item.text);
        if is_ui_chrome(&candidate) {
            continue;
        }
        let Some(res) = resolver.resolve(
            CatalogKind::Idol,
            &ResolveQuery::new(&candidate),
            &constraints,
        ) else {
            continue;
        };
        if res.low_confidence || res.confidence < MIN_SCAN_CONFIDENCE {
            continue;
        }
        if !res.id.starts_with("i_card-") {
            continue;
        }
        let (_, lb_opt) = find_nearby_level_and_lb(item, items, is_detail_screen, None);
        let mut training_level = parse_training_level_token(&item.text);
        if training_level.is_none() {
            let [ax, ay] = item.centre();
            let mut best: Option<(f64, u32)> = None;
            for other in items {
                if !is_detail_screen && !item.near(other, 0.25) {
                    continue;
                }
                if let Some(tlv) = parse_training_level_token(&other.text) {
                    let [bx, by] = other.centre();
                    let dist = ((ax - bx).powi(2) + (ay - by).powi(2)).sqrt();
                    if best.map_or(true, |(d, _)| dist < d) {
                        best = Some((dist, tlv));
                    }
                }
            }
            training_level = best.map(|(_, t)| t);
        }
        out.push(BoxIdol {
            id: res.id,
            limit_break: lb_opt.unwrap_or(0),
            training_level,
        });
    }
    out
}

fn parse_stat_value_after(text: &str, labels: &[&str]) -> Option<i32> {
    let norm = norm_scene_text(text);
    for lbl in labels {
        if let Some(idx) = norm.find(lbl) {
            let rest = norm[idx + lbl.len()..].trim_start_matches(['.', ':', ' ', '　']);
            let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
            if let Ok(val) = digits.parse::<i32>() {
                if (0..=MAX_MEMORY_STAT).contains(&val) {
                    return Some(val);
                }
            }
        }
    }
    None
}

fn extract_memory_stats(items: &[SceneItem]) -> Option<[i32; 3]> {
    let mut vo = None;
    let mut da = None;
    let mut vi = None;

    for (idx, item) in items.iter().enumerate() {
        if vo.is_none() {
            vo = parse_stat_value_after(&item.text, &["Vo", "VO", "ボーカル"]);
        }
        if da.is_none() {
            da = parse_stat_value_after(&item.text, &["Da", "DA", "ダンス"]);
        }
        if vi.is_none() {
            vi = parse_stat_value_after(&item.text, &["Vi", "VI", "ビジュアル"]);
        }
        // Also check bare label followed by an adjacent integer item.
        let ct = clean_text(&item.text);
        let slot: Option<&mut Option<i32>> = match ct.as_str() {
            "Vo" | "VO" | "ボーカル" if vo.is_none() => Some(&mut vo),
            "Da" | "DA" | "ダンス" if da.is_none() => Some(&mut da),
            "Vi" | "VI" | "ビジュアル" if vi.is_none() => Some(&mut vi),
            _ => None,
        };
        if let Some(target) = slot {
            let [ax, ay] = item.centre();
            let mut best: Option<(f64, i32)> = None;
            for (j, other) in items.iter().enumerate() {
                if j == idx || !item.near(other, 0.22) {
                    continue;
                }
                let oct = clean_text(&other.text);
                if let Ok(val) = oct.parse::<i32>() {
                    if (0..=MAX_MEMORY_STAT).contains(&val) {
                        let [bx, by] = other.centre();
                        let dist = ((ax - bx).powi(2) + (ay - by).powi(2)).sqrt();
                        if best.map_or(true, |(d, _)| dist < d) {
                            best = Some((dist, val));
                        }
                    }
                }
            }
            if let Some((_, val)) = best {
                *target = Some(val);
            }
        }
    }

    if vo.is_some() || da.is_some() || vi.is_some() {
        Some([vo.unwrap_or(0), da.unwrap_or(0), vi.unwrap_or(0)])
    } else {
        None
    }
}

fn detect_memory_rank(items: &[SceneItem]) -> Option<String> {
    const RANKS: &[&str] = &["SSS+", "SSS", "SS+", "SS", "S+", "S", "A+", "A", "B+", "B", "C+", "C"];
    for item in items {
        let ct = clean_text(&item.text);
        if let Some(&r) = RANKS.iter().find(|&&r| r == ct) {
            return Some(r.to_string());
        }
    }
    None
}

/// Extract a memory record from a memory detail OCR scene.
pub fn extract_memory(items: &[SceneItem], resolver: &MasterResolver) -> Option<BoxMemory> {
    let joined = joined_scene_text(items);
    let constraints = Constraints::default();

    let mut plan: Option<String> = None;
    for candidate_plan in ["センス", "ロジック", "アノマリー"] {
        if joined.contains(candidate_plan) {
            plan = compact_plan_code(candidate_plan).map(str::to_string);
            break;
        }
    }

    let phase = if joined.contains("中間試験終了後") || joined.contains("EndAuditionMid") {
        Some("mid".to_string())
    } else {
        None
    };

    let stats = extract_memory_stats(items);
    let rank = detect_memory_rank(items);

    let mut idol_card_id: Option<String> = None;
    let mut best_idol_conf = 0.0f64;
    let mut abilities: Vec<String> = Vec::new();
    let mut seen_abilities: BTreeSet<String> = BTreeSet::new();
    let mut cards: Vec<BoxMemoryCard> = Vec::new();
    let mut seen_cards: BTreeSet<(String, bool)> = BTreeSet::new();
    let mut items_out: Vec<String> = Vec::new();
    let mut seen_items: BTreeSet<String> = BTreeSet::new();

    for item in items {
        let ct = clean_text(&item.text);
        if is_ui_chrome(&ct) {
            continue;
        }
        let q = ResolveQuery::new(&ct);

        if let Some(res) = resolver.resolve(CatalogKind::Idol, &q, &constraints) {
            if !res.low_confidence
                && res.confidence >= MIN_SCAN_CONFIDENCE
                && res.id.starts_with("i_card-")
                && res.confidence > best_idol_conf
            {
                best_idol_conf = res.confidence;
                idol_card_id = Some(res.id);
                if plan.is_none() {
                    plan = compact_plan_code(&res.plan).map(str::to_string);
                }
                continue;
            }
        }

        if let Some(res) = resolver.resolve(CatalogKind::MemoryAbility, &q, &constraints) {
            if !res.low_confidence && res.confidence >= MIN_SCAN_CONFIDENCE {
                if seen_abilities.insert(res.id.clone()) {
                    abilities.push(res.id);
                }
                continue;
            }
        }

        if let Some(res) = resolver.resolve(CatalogKind::Card, &q, &constraints) {
            if !res.low_confidence
                && res.confidence >= MIN_SCAN_CONFIDENCE
                && res.id.starts_with("p_card-")
            {
                let upgraded = res.upgraded || ct.ends_with('+') || ct.ends_with('＋');
                if seen_cards.insert((res.id.clone(), upgraded)) {
                    cards.push(BoxMemoryCard {
                        id: res.id,
                        upgraded,
                        custom: None,
                        produce: false,
                    });
                }
                continue;
            }
        }

        if let Some(res) = resolver.resolve(CatalogKind::Item, &q, &constraints) {
            if !res.low_confidence
                && res.confidence >= MIN_SCAN_CONFIDENCE
                && res.id.starts_with("pitem_")
            {
                if seen_items.insert(res.id.clone()) {
                    items_out.push(res.id);
                }
            }
        }
    }

    let has_substance = !abilities.is_empty()
        || !cards.is_empty()
        || (idol_card_id.is_some() && stats.is_some());
    if !has_substance {
        return None;
    }

    Some(BoxMemory {
        idol_card_id,
        plan,
        stats,
        abilities,
        cards,
        items: items_out,
        phase,
        rank,
        idx: None,
    })
}

/// Extract all scanner entities from one OCR scene.
pub fn extract_scene(
    items: &[SceneItem],
    screen_info: &ScreenInfo,
    resolver: &MasterResolver,
    screen_hint: Option<&str>,
) -> ExtractedSceneData {
    let kind = detect_scanner_screen(items, screen_info, screen_hint);
    let mut data = ExtractedSceneData {
        screen_kind: kind.as_str().to_string(),
        ..Default::default()
    };

    match kind {
        ScannerScreenKind::SupportList => {
            data.supports = extract_supports(items, resolver, false);
        }
        ScannerScreenKind::SupportDetail => {
            data.supports = extract_supports(items, resolver, true);
        }
        ScannerScreenKind::MemoryList | ScannerScreenKind::MemoryDetail => {
            if let Some(mem) = extract_memory(items, resolver) {
                data.memories.push(mem);
            }
        }
        ScannerScreenKind::IdolList => {
            data.idols = extract_idols(items, resolver, false);
        }
        ScannerScreenKind::IdolDetail => {
            data.idols = extract_idols(items, resolver, true);
        }
        ScannerScreenKind::Produce(_) => {
            // Non-inventory produce screens (lobby, week_schedule, battle, etc.) do not
            // passively emit inventory items unless explicitly hinted.
        }
    }

    data
}

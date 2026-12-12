//! P-item descriptions outside the ordinary exam effect language. Parse the entire
//! description before projecting any part into the produce simulator.
use serde::Serialize;

#[derive(Debug, Serialize)]
pub struct Description {
    pub domain: &'static str,
    pub event: String,
    pub every: Option<i32>,
    pub condition: Option<Condition>,
    pub hard: bool,
    pub limit: Option<i32>,
    pub limit_scope: Option<&'static str>,
    pub effects: Vec<Output>,
}

#[derive(Debug, Serialize)]
pub struct Condition {
    pub field: String,
    pub cmp: &'static str,
    pub value: i32,
    pub text: String,
}

#[derive(Debug, Serialize)]
pub struct Output {
    pub op: &'static str,
    pub target: String,
    pub amount: i32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub turns: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub timing: Option<&'static str>,
    pub text: String,
}

fn number(s: &str) -> Option<(i32, &str)> {
    let n = s.bytes().take_while(u8::is_ascii_digit).count();
    Some((s[..n].parse().ok()?, &s[n..]))
}

// # is a decimal integer, never arbitrary OCR text. Return the untouched suffix
// since master sometimes concatenates two or three effects without a separator.
fn pattern<'a>(s: &'a str, form: &str) -> Option<(i32, &'a str)> {
    if let Some((start, end)) = form.split_once('#') {
        let (n, tail) = number(s.strip_prefix(start)?)?;
        Some((n, tail.strip_prefix(end)?))
    } else {
        Some((1, s.strip_prefix(form)?))
    }
}

fn condition(s: &str) -> Option<Condition> {
    let (field, cmp, value) = match s {
        "直前にアクティブスキルカードを使用した状態" => {
            ("last_active", "eq", 1)
        }
        _ if s.ends_with("段階目") => (
            "strength_level",
            "eq",
            s.strip_prefix("強気")?
                .strip_suffix("段階目")?
                .parse()
                .ok()?,
        ),
        _ => {
            let (field, n) = s.split_once('が')?;
            let (n, tail) = number(n)?;
            let (field, tail) = match field {
                "ボーカル" | "ダンス" | "ビジュアル" | "Pポイント" | "集中" | "全力値" => {
                    (field, tail)
                }
                "体力" => ("hp_pct", tail.strip_prefix('%')?),
                "全力になった回数" => ("fullpower_count", tail.strip_prefix('回')?),
                "除外にあるでこれーとまじっく"
                | "除外にあるスキルカード"
                | "保留にあるスキルカード"
                | "所持スキルカード" => (field, tail.strip_prefix('枚')?),
                _ => return None,
            };
            (
                field,
                match tail {
                    "以上" => "ge",
                    "以下" => "le",
                    _ => return None,
                },
                n,
            )
        }
    };
    Some(Condition {
        field: field.into(),
        cmp,
        value,
        text: s.into(),
    })
}

const GROUPS: &[&str] = &[
    "やる気",
    "好印象",
    "好調",
    "集中",
    "強気",
    "全力",
    "温存",
    "元気",
    "強気・温存",
    "全力・温存",
    "好調・集中",
];
fn event(s: &str) -> Option<(&'static str, Option<i32>)> {
    let domain = match s {
        "初期"
        | "常時"
        | "活動支給・差し入れ選択時"
        | "授業・営業終了時"
        | "授業終了時"
        | "おでかけ終了時"
        | "相談選択時"
        | "相談終了時"
        | "休む選択時"
        | "特別指導開始時"
        | "スキルカードカスタマイズ時"
        | "試験・オーディション終了時"
        | "オーディション終了時"
        | "Pドリンク獲得時"
        | "Pアイテム獲得時"
        | "活動支給終了時"
        | "差し入れ終了時"
        | "商業施設の営業終了時"
        | "企業イベント会場の営業終了時"
        | "自治体イベント会場の営業終了時"
        | "試験・オーディション開始時" => "map",
        "レッスン開始後"
        | "【SPレッスンのみ】ターン開始時"
        | "ターン開始後"
        | "アイドル固有スキルカード使用後"
        | "ジャストアピール使用後"
        | "全力を解除後"
        | "メンタルスキルカード使用後"
        | "強気効果のスキルカード使用時" => "battle",
        "SPレッスン開始時" | "追い込みレッスン開始時" | "オーディション開始時" => {
            "mixed"
        }
        _ if s.ends_with("レッスン終了時") => {
            let prefix = s.strip_suffix("レッスン終了時")?;
            let prefix = prefix.strip_suffix("SP").unwrap_or(prefix);
            if !matches!(prefix, "" | "ボーカル" | "ダンス" | "ビジュアル") {
                return None;
            }
            "map"
        }
        _ => {
            for (form, domain) in [
                ("スキルカードを#枚獲得するごとに", "map"),
                ("集中効果のスキルカードを#回使用するごとに", "battle"),
                ("強気効果のスキルカード使用後#回ごとに", "battle"),
                ("#ターンごとのターン終了時", "battle"),
                ("#ターン目開始時", "battle"),
            ] {
                if let Some((n, "")) = pattern(s, form) {
                    return Some((domain, Some(n)));
                }
            }
            let (prefix, action) = s.split_once("スキルカード")?;
            if !matches!(action, "獲得時" | "強化時" | "チェンジ時" | "削除時") {
                return None;
            }
            if !matches!(
                prefix,
                "" | "ロジックの" | "アクティブ" | "メンタル" | "SSR"
            ) && !GROUPS.contains(&prefix.strip_suffix("効果の")?)
            {
                return None;
            }
            "map"
        }
    };
    Some((domain, None))
}

// (literal form, operation, target). Distinct operations retain selection,
// rarity, source zone, percentage vs flat units and direction.
const FORMS: &[(&str, &str, &str)] = &[
    ("ボーカル上昇+#", "stat", "ボーカル"),
    ("ダンス上昇+#", "stat", "ダンス"),
    ("ビジュアル上昇+#", "stat", "ビジュアル"),
    ("体力回復#", "heal", "hp"),
    ("体力減少#", "lose", "hp"),
    ("最大体力の#%分回復", "heal_pct", "hp"),
    ("Pポイント+#", "gain", "points"),
    ("Pポイント-#", "lose", "points"),
    ("ほしのきらめき+#", "gain", "sparkle"),
    ("ファン投票数+#", "gain", "votes"),
    ("スター性+#", "gain", "star"),
    ("ライバルのスコアが#%増加", "increase_pct", "rival"),
    ("ライバルのスコアが#%減少", "decrease_pct", "rival"),
    ("授業の消費体力が#%増加", "increase_pct", "school_hp_cost"),
    ("授業の消費体力を#%減少", "decrease_pct", "school_hp_cost"),
    (
        "試験前の体力回復量が#%減少",
        "decrease_pct",
        "pre_exam_heal",
    ),
    (
        "お出かけのPポイント消費量が#%増加",
        "increase_pct",
        "outing_cost",
    ),
    ("相談の全項目が#%割増", "increase_pct", "shop"),
    ("相談の全項目を#%割引", "decrease_pct", "shop"),
    ("相談のスキルカードを#%割引", "decrease_pct", "shop_cards"),
    (
        "次の特別指導のカスタマイズを#%割引",
        "decrease_pct",
        "next_customize",
    ),
    (
        "レッスン報酬のスキルカードの選択肢を追加",
        "gain",
        "lesson_card_options",
    ),
    (
        "ランダムなPドリンク(SR以上)を#つ獲得",
        "random_drink",
        "sr_plus",
    ),
    (
        "ランダムなPドリンク(SR以上)を獲得",
        "random_drink",
        "sr_plus",
    ),
    ("ランダムなPドリンクを#つ獲得", "random_drink", "all"),
    (
        "ランダムな特定のPドリンクを獲得",
        "random_drink",
        "specified_pool",
    ),
    ("ランダムなPドリンクを獲得", "random_drink", "all"),
    (
        "初星ホエイプロテインを獲得",
        "acquire",
        "初星ホエイプロテイン",
    ),
    ("ハッピー♪を獲得", "acquire", "ハッピー♪"),
    (
        "ランダムな名前に「基本」を含むスキルカードを#枚削除",
        "random_delete",
        "starter",
    ),
    (
        "ランダムな名前に「基本」を含むスキルカードを削除",
        "random_delete",
        "starter",
    ),
    ("ランダムなトラブルカードを削除", "random_delete", "trouble"),
    ("ランダムなスキルカードを強化", "random_upgrade", "all"),
    ("ランダムなスキルカード(R)を獲得", "random_card", "R"),
    ("スキルカード(R)を選択して獲得", "choose_card", "R"),
    ("スキルカードを選択してコピー", "choose_copy", "all"),
    ("スキルカードを選択して削除", "choose_delete", "all"),
    ("スキルカードを選択して強化", "choose_upgrade", "all"),
    (
        "スキルカードを#枚まで選択して強化",
        "choose_upgrade_up_to",
        "all",
    ),
    (
        "スキルカードを選択して異なるスキルカードにチェンジ",
        "choose_change",
        "different",
    ),
    ("スキルカードを#枚引く", "draw", "deck"),
    ("スキルカードを引く", "draw", "deck"),
    (
        "山札か捨札にあるアイドル固有スキルカード#枚を手札に移動",
        "retrieve_signature",
        "deck_or_discard",
    ),
    (
        "ランダムな手札#枚をレッスン中強化",
        "random_upgrade_lesson",
        "hand",
    ),
    ("スキルカード使用数追加+#", "gain", "plays"),
    ("ターン数が#ターン減少", "lose", "turns"),
    ("消費体力追加#", "increase", "hp_cost"),
    ("消費体力削減#", "decrease", "hp_cost"),
    ("固定体力消費#", "fixed_cost", "hp"),
    ("元気増加無効#ターン", "disable_turns", "genki"),
    ("消費体力減少#ターン", "gain_turns", "half_cost"),
    (
        "元気の#%分パラメータ上昇させ、元気を0にする",
        "score_pct_and_clear",
        "genki",
    ),
    ("元気+#", "gain", "genki"),
    ("やる気+#", "gain", "motivation"),
    ("集中+#", "gain", "focus"),
    ("好印象+#", "gain", "impression"),
    ("好調#ターン", "gain_turns", "good"),
    ("絶好調#ターン", "gain_turns", "perfect"),
    ("全力値+#", "gain", "fullpower"),
    ("全力値減少#", "lose", "fullpower"),
    ("温存#段階目に変更", "stance", "preserve"),
    ("温存に変更", "stance", "preserve"),
    ("指針解除", "clear", "stance"),
    ("パラメータ上昇量増加#%", "increase_pct", "score"),
    ("パラメータ上昇量減少#%", "decrease_pct", "score"),
    (
        "すべてのスキルカードのパラメータ値増加+#",
        "card_score_up",
        "all",
    ),
    (
        "すべてのスキルカードのパラメータ値減少-#",
        "card_score_down",
        "all",
    ),
    ("全力値増加量増加+#%", "increase_gain_pct", "fullpower"),
    (
        "でこれーとまじっくを保留に移動",
        "hold",
        "でこれーとまじっく",
    ),
    (
        "でこれーとまじっくの全力値増加+#",
        "card_fullpower_up",
        "でこれーとまじっく",
    ),
    ("パラメータ値増加+#", "card_score_up", "でこれーとまじっく"),
    (
        "体力消費コスト値増加+#",
        "card_hp_cost_up",
        "でこれーとまじっく",
    ),
    (
        "保留にあるスキルカードのパラメータ上昇回数増加+#",
        "card_hits_up",
        "held",
    ),
    ("コスト値増加+#", "card_cost_up", "held"),
    ("プライド+を手札に生成", "generate_hand", "プライド+"),
    ("静かな意志+を手札に生成", "generate_hand", "静かな意志+"),
    ("本番前夜+を手札に生成", "generate_hand", "本番前夜+"),
    (
        "次に使用するメンタルスキルカードの効果をもう#回発動(1回・1ターン)",
        "repeat_next_once_this_turn",
        "mental",
    ),
];

fn output(s: &str) -> Option<(&'static str, String, i32, &str)> {
    for &(form, op, target) in FORMS {
        if let Some((n, tail)) = pattern(s, form) {
            return Some((op, target.into(), n, tail));
        }
    }
    for group in GROUPS {
        let Some(rest) = s.strip_prefix(group) else {
            continue;
        };
        for (form, op) in [
            ("関係のスキルカードを選択して獲得", "choose_card"),
            (
                "関係の強化済みスキルカードを選択して獲得",
                "choose_upgraded_card",
            ),
            ("効果のスキルカードのパラメータ値増加+#", "card_score_up"),
            ("増加量増加+#%", "increase_gain_pct"),
            ("強化+#%", "boost_pct"),
            ("消費#", "spend"),
        ] {
            if let Some((n, tail)) = pattern(rest, form) {
                return Some((op, group.to_string(), n, tail));
            }
        }
    }
    for stat in ["ボーカル", "ダンス", "ビジュアル"] {
        if let Some(rest) = s
            .strip_prefix(stat)
            .and_then(|x| x.strip_prefix("パラメータボーナス+"))
        {
            let (whole, rest) = number(rest)?;
            let (tenths, rest) = number(rest.strip_prefix('.')?)?;
            if tenths > 9 {
                return None;
            }
            return Some((
                "bonus_tenths_pct",
                stat.into(),
                whole.checked_mul(10)?.checked_add(tenths)?,
                rest.strip_prefix('%')?,
            ));
        }
    }
    None
}

const TIMING: &[&str] = &[
    "次のターン",
    "次の試験開始時",
    "次のレッスン開始時",
    "次のオーディション開始時",
    "以降の試験開始時のみ",
    "以降のレッスン開始時のみ",
    "以降のオーディション開始時のみ",
    "以降、ターン開始後",
    "除外にあるスキルカード2枚につき",
];

pub fn parse(text: &str) -> Option<Description> {
    let clean: String = text
        .chars()
        .filter(|c| !c.is_whitespace())
        .map(|c| match c {
            '（' => '(',
            '）' => ')',
            '＋' => '+',
            '％' => '%',
            '０'..='９' => char::from(b'0' + (c as u32 - '０' as u32) as u8),
            _ => c,
        })
        .collect();
    // The archived P図鑑 has four pouch entries absent from this master.
    // Preserve the drink pool qualifier and the next-exam scope.
    let clean = clean
        .replace("試験・ステージ", "レッスン")
        .replace("すベて", "すべて")
        .replace("←(プロデース中", "(プロデュース中")
        .replace('·', "・");
    let mut s = clean.trim_start_matches(['？', '?']);
    let hard = s.starts_with("【高難易度】");
    if hard {
        s = s.strip_prefix("【高難易度】")?.trim_start_matches('・')
    }
    let mut limit = None;
    let mut limit_scope = None;
    for (prefix, scope) in [("(プロデュース中", "produce"), ("(レッスン内", "lesson")] {
        if let Some((body, n)) = s.rsplit_once(prefix) {
            let count = n.strip_suffix("回)")?.parse::<i32>().ok()?;
            if count <= 0 || limit.is_some() {
                return None;
            }
            limit = Some(count);
            limit_scope = Some(scope);
            s = body.trim_end_matches('・');
        }
    }
    let mut cond = None;
    let head = if let Some(after) = s.strip_prefix("初期") {
        s = after;
        "初期"
    } else if s.starts_with("ライバルのスコアが")
        || s.starts_with("ボーカルパラメータボーナス")
        || s.starts_with("ダンスパラメータボーナス")
        || s.starts_with("ビジュアルパラメータボーナス")
    {
        "常時"
    } else {
        let (first, after) = s.split_once('、')?;
        s = after;
        if let Some(c) = first.strip_suffix("の場合") {
            cond = Some(condition(c)?);
            let (h, after) = s.split_once('、')?;
            s = after;
            h
        } else {
            first
        }
    };
    let (mut domain, every) = event(head)?;
    if let Some((c, after)) = s.split_once("の場合、") {
        if cond.is_some() {
            return None;
        }
        cond = Some(condition(c)?);
        s = after;
    }
    let mut effects = Vec::<Output>::new();
    let mut timing = None;
    while !s.is_empty() {
        s = s.strip_prefix('・').unwrap_or(s);
        let before = s;
        for &when in TIMING {
            if let Some(rest) = s.strip_prefix(when).and_then(|t| t.strip_prefix('、')) {
                timing = Some(when);
                if domain == "map" {
                    domain = "mixed"
                }
                s = rest;
                break;
            }
        }
        let (op, target, amount, mut rest) = output(s)?;
        // Rival scaling is a separate produce modifier even when printed after a future buff.
        if target == "rival" {
            timing = None
        }
        match op {
            "card_hp_cost_up" | "card_score_up"
                if target == "でこれーとまじっく"
                    && !effects.last().is_some_and(|e| e.target == target) =>
            {
                return None
            }
            "card_cost_up" if !effects.last().is_some_and(|e| e.op == "card_hits_up") => {
                return None
            }
            _ => {}
        }
        if domain == "map"
            && matches!(
                op,
                "card_score_up" | "gain_turns" | "stance" | "draw" | "generate_hand"
            )
        {
            // A battle-only operation requires an explicit schedule on a map event.
            return None;
        }
        let turns = if let Some((n, after)) = pattern(rest, "(#ターン)") {
            rest = after;
            Some(n)
        } else {
            None
        };
        effects.push(Output {
            op,
            target,
            amount,
            turns,
            timing,
            text: before[..before.len() - rest.len()].into(),
        });
        if timing == Some("除外にあるスキルカード2枚につき") {
            timing = None
        }
        s = rest;
    }
    if effects.is_empty() {
        return None;
    }
    Some(Description {
        domain,
        event: head.into(),
        every,
        condition: cond,
        hard,
        limit,
        limit_scope,
        effects,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pouch_ocr_keeps_next_exam_and_produce_limit() {
        let item = parse(
            "レッスン終了時、Pポイント+30次の試験開始時、 集中+2· 好調2ターン←(プロデース中2回)",
        )
        .unwrap();
        assert_eq!(item.domain, "mixed");
        assert_eq!(item.limit, Some(2));
        assert_eq!(item.effects.len(), 3);
        assert_eq!(item.effects[0].timing, None);
        assert!(item.effects[1..]
            .iter()
            .all(|e| e.timing == Some("次の試験開始時")));
        let item = parse("レッスン終了時、ランダムな特定のPドリンクを獲得次の試験開始時、すベてのスキルカードの パラメータ値増加+4(プロデュース中2回)").unwrap();
        assert_eq!(item.effects[0].target, "specified_pool");
        assert_eq!(item.effects[1].op, "card_score_up");
    }

    #[test]
    fn unknown_or_malformed_text_never_projects() {
        for text in [
            "？活動支給・差し入れ選択時、ボーカル上昇+20・不明",
            "相談選択時、体力回復3（プロデュース中二回）",
            "おでかけ終了時、体力回復3（プロデュース中2回）Pポイント+20",
            "未知効果のスキルカード獲得時、ダンス上昇+10",
        ] {
            assert!(parse(text).is_none(), "{text}");
        }
    }
}

/// Check the actual Challenge simulator route, independently of the generic
/// MapTrigger projection. Never count its default flat rival estimate as support.
pub fn challenge_path(name: &str, d: &Description) -> Option<&'static str> {
    use crate::sim::{ChallengeExamBuff as Buff, ChallengeLoadout, ChallengeTriggers as Counts};
    let c = ChallengeLoadout::from_items(vec![name.into()], &Default::default());
    let effect = |i: usize, op: &str, target: &str, amount: i32, timing: Option<&str>| {
        d.effects.get(i).is_some_and(|e| {
            e.op == op
                && e.target == target
                && e.amount == amount
                && e.turns.is_none()
                && e.timing == timing
        })
    };
    let rival = |i, pct: f64| {
        effect(
            i,
            "increase_pct",
            "rival",
            (100. * pct).round() as i32,
            None,
        )
    };
    let exam = Some("以降の試験開始時のみ");
    let buff = |i, b| {
        let (op, target, n) = match b {
            Buff::Focus(n) => ("gain", "focus", n),
            Buff::Impression(n) => ("gain", "impression", n),
            Buff::Motivation(n) => ("gain", "motivation", n),
            Buff::StrengthParam(n) => ("card_score_up", "強気", n),
            Buff::FullpowerParam(n) => ("card_score_up", "全力", n),
        };
        effect(i, op, target, n, exam)
    };
    if !d.hard {
        let subject = name.strip_suffix("の教科書")?;
        return (c.rival_pct_flat == 0.15
            && d.event == "常時"
            && d.condition.is_none()
            && d.limit.is_none()
            && d.effects.len() == 3
            && effect(0, "bonus_tenths_pct", subject, 85, None)
            && rival(1, c.rival_pct_flat)
            && effect(
                2,
                "increase_pct",
                "score",
                10,
                Some("以降のレッスン開始時のみ"),
            ))
        .then_some("textbook");
    }
    if d.limit_scope != Some("produce") {
        return None;
    }
    let limit = d.limit? as u32;
    if let Some(stat) = c.stat_on_17_stat.as_deref() {
        let subject = match stat {
            "vo" => "ボーカル",
            "da" => "ダンス",
            "vi" => "ビジュアル",
            _ => return None,
        };
        let cond = d.condition.as_ref()?;
        return (d.event == "スキルカード獲得時"
            && cond.field == "所持スキルカード"
            && cond.value == 17
            && cond.cmp == "ge"
            && limit == Counts::MAX_ON_17
            && d.effects.len() == 2
            && effect(0, "stat", subject, 15, None)
            && rival(1, c.rival_pct_on_17))
        .then_some("deck");
    }
    if d.condition.is_some() {
        return None;
    }
    if let Some(family) = c.school_end_family.as_deref() {
        let label = match family {
            "parameter_buff" => "好調",
            "lesson_buff" => "集中",
            "review" => "好印象",
            "card_play_aggressive" => "やる気",
            "concentration" => "強気",
            "full_power" => "全力",
            _ => return None,
        };
        return (d.event == "授業終了時"
            && limit == Counts::MAX_SCHOOL_END
            && d.effects.len() == 3
            && effect(0, "choose_card", label, 1, None)
            && buff(1, c.school_end_exam_buff?)
            && rival(2, c.rival_pct_school_end))
        .then_some("school");
    }
    (d.event == "スキルカードを3枚獲得するごとに"
        && limit == Counts::MAX_EVERY_3
        && d.effects.len() == 3
        && buff(0, c.every_3_cards_exam_buff?)
        && effect(
            1,
            "increase_pct",
            "score",
            c.every_3_cards_param_up_pct as i32,
            exam,
        )
        && rival(2, c.rival_pct_every_3))
    .then_some("every3")
}

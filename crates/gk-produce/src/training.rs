//! Counterfactual training visits. Only the caller can establish which copies,
//! levels and repeat controls are available. A plan is never a purchase receipt.
use super::*;
use crate::pick::{normalize_stage_spec, paired_stats, rollout_resolved_decks_coupled};

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Menu {
    pub index: usize,
    pub name: String,
    /// Confirmed levels on this exact copy, in master order.
    pub picks: Vec<usize>,
    /// Allowed forward price prefixes from the current levels. Empty = unavailable.
    pub prices: Vec<Vec<i32>>,
    /// Additional edits permitted on this copy, zero for inventory only.
    pub remaining: usize,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct Request {
    pub budget: i32,
    pub cards_left: usize,
    pub menus: Vec<Menu>,
    /// Restrict two-card plans to those including this copy.
    pub focus: Option<usize>,
    /// Freeze candidates for a held-out comparison. All must still be reachable.
    #[serde(default)]
    pub shortlist: Option<Vec<Vec<Edit>>>,
    /// Optional exact control, e.g. spend one edit on each of two copies.
    #[serde(default)]
    pub reference: Vec<Edit>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct Edit {
    pub index: usize,
    pub name: String,
    pub picks: Vec<usize>,
    pub cost: i32,
    pub steps: usize,
}

#[derive(Debug, Serialize)]
pub struct Estimate {
    pub edits: Vec<Edit>,
    pub remaining: i32,
    pub mean: f64,
    pub gain: f64,
    pub se: f64,
    pub vs_one: f64,
    pub vs_one_se: f64,
    pub vs_reference: f64,
    pub vs_reference_se: f64,
}

#[derive(Debug, Serialize)]
pub struct Comparison {
    pub options: RolloutOptions,
    pub one_or_skip: Vec<Edit>,
    pub reference: Vec<Edit>,
    pub ranked: Vec<Estimate>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub skipped_variants: Vec<Edit>,
}

fn invalid(reason: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("training: {reason}"))
}

// An option level replaces its previous grow value. Traverse nested immediate/conditional
// effect bodies in place so multi-clause cards grow uniformly, but do NOT descend into
// `Effect::Trigger` (`ExamStatusEnchant` persistent triggers such as `以降、ターン終了時、...`):
// value-grow commands only mutate direct play effects, never persistent status enchants.
fn visit_effects(rules: &mut [Effect], apply: &mut impl FnMut(&mut Effect) -> usize) -> usize {
    let mut count = 0;
    for effect in rules {
        count += apply(effect);
        match effect {
            Effect::If { then, .. }
            | Effect::Delayed { then, .. }
            | Effect::StageStart { then } => count += visit_effects(then, apply),
            _ => {}
        }
    }
    count
}

fn grow_gain(rules: &mut [Effect], target: Resource, delta: i32) -> usize {
    visit_effects(rules, &mut |effect| match effect {
        Effect::Gain { res, amount, .. } if *res == target => {
            *amount += f64::from(delta);
            1
        }
        _ => 0,
    })
}

fn grow_score(rules: &mut [Effect], delta: i32) -> usize {
    visit_effects(rules, &mut |effect| match effect {
        Effect::Score { value, .. } => {
            *value += delta;
            1
        }
        _ => 0,
    })
}

fn grow_score_times(rules: &mut [Effect], delta: i32) -> usize {
    visit_effects(rules, &mut |effect| match effect {
        Effect::Score { times, .. } => {
            *times += delta;
            1
        }
        _ => 0,
    })
}

fn grow_score_pct(rules: &mut [Effect], src: ValueSource, delta_tenth: i32) -> usize {
    visit_effects(rules, &mut |effect| match effect {
        Effect::ScorePct { res, pct, .. } if *res == src => {
            *pct += f64::from(delta_tenth) / 10.0;
            1
        }
        _ => 0,
    })
}

fn grow_half_cost(rules: &mut [Effect], delta: i32) -> usize {
    visit_effects(rules, &mut |effect| match effect {
        Effect::Buff {
            kind,
            turns: Some(turns),
            ..
        } if kind == "half_cost" => {
            *turns += delta;
            1
        }
        _ => 0,
    })
}

fn parse_exact_added_line(line: &str) -> Option<Effect> {
    let t = line.trim();
    match t {
        "手札をすべてレッスン中強化" => {
            return Some(Effect::Zone {
                op: "upgrade_hand".into(),
                n: 1,
                src: String::new(),
                where_: String::new(),
                name: String::new(),
            })
        }
        "強気に変更" => {
            return Some(Effect::Stance {
                kind: StanceKind::Strength,
                level: 1,
            })
        }
        "温存に変更" => {
            return Some(Effect::Stance {
                kind: StanceKind::Preserve,
                level: 1,
            })
        }
        "次のターン、温存に変更" => {
            return Some(Effect::Delayed {
                turns: 1,
                then: vec![Effect::Stance {
                    kind: StanceKind::Preserve,
                    level: 1,
                }],
                at_end: false,
            })
        }
        _ => {}
    }
    if let Some(rest) = t.strip_suffix("%分パラメータ上昇") {
        if let Some((src, number)) = rest
            .strip_prefix("好印象の")
            .map(|n| (ValueSource::Impression, n))
            .or_else(|| rest.strip_prefix("元気の").map(|n| (ValueSource::Genki, n)))
            .or_else(|| {
                rest.strip_prefix("やる気の")
                    .map(|n| (ValueSource::Motivation, n))
            })
        {
            if let Ok(pct) = number.parse::<u32>() {
                return Some(Effect::ScorePct {
                    res: src,
                    pct: f64::from(pct),
                    per: String::new(),
                });
            }
        }
        return None;
    }
    let exact_u32 = [
        "パラメータ+",
        "元気+",
        "集中+",
        "好印象+",
        "やる気+",
        "全力値+",
        "スキルカード使用数追加+",
    ]
    .iter()
    .find_map(|prefix| t.strip_prefix(prefix))
    .or_else(|| {
        ["好調", "絶好調", "消費体力減少"]
            .iter()
            .find_map(|prefix| t.strip_prefix(prefix)?.strip_suffix("ターン"))
    })?;
    exact_u32.parse::<u32>().ok()?;
    parse_added_custom_line(t)
}

/// Only support grow commands whose complete effects we can reconstruct.
/// Never replay a partial or unknown option as a zero-value edit.
pub(super) fn compile(
    base: &CardRule,
    entry: &CustomCardEntry,
    variant: &CustomVariantRecord,
) -> Option<CardRule> {
    let mut out = base.clone();
    let mut additions = 0;
    let mut has_initial_add = false;
    for (opt, &level) in entry.options.iter().zip(&variant.picks) {
        if level == 0 {
            continue;
        }
        let commands = opt.grow.get(level - 1)?;
        if commands.is_empty() {
            return None;
        }
        for (command, delta) in commands {
            let count = match command.as_str() {
                "LessonAdd" => grow_score(&mut out.rules, *delta),
                "LessonCountAdd" => grow_score_times(&mut out.rules, *delta),
                "LessonBuffAdd" => grow_gain(&mut out.rules, Resource::Focus, *delta),
                "ParameterBuffTurnAdd" => grow_gain(&mut out.rules, Resource::Good, *delta),
                "ParameterBuffMultiplePerTurnAdd" => {
                    grow_gain(&mut out.rules, Resource::Perfect, *delta)
                }
                "BlockAdd" => grow_gain(&mut out.rules, Resource::Genki, *delta),
                "ReviewAdd" => grow_gain(&mut out.rules, Resource::Impression, *delta),
                "AggressiveAdd" => grow_gain(&mut out.rules, Resource::Motivation, *delta),
                "FullPowerPointAdd" => grow_gain(&mut out.rules, Resource::Fullpower, *delta),
                "StaminaConsumptionDownTurnAdd" => grow_half_cost(&mut out.rules, *delta),
                "LessonDependBlockAdd" => {
                    grow_score_pct(&mut out.rules, ValueSource::Genki, *delta)
                }
                "LessonDependExamReviewAdd" => {
                    grow_score_pct(&mut out.rules, ValueSource::Impression, *delta)
                }
                "LessonDependExamCardPlayAggressiveAdd" => {
                    grow_score_pct(&mut out.rules, ValueSource::Motivation, *delta)
                }
                "InitialAdd" => {
                    has_initial_add = true;
                    continue;
                }
                "EffectAdd" => {
                    additions += 1;
                    continue;
                }
                // Flag and cost changes are taken from the final master variant below.
                "PlayMovePositionTypeChange"
                | "CostReduce"
                | "CostPenetrateReduce"
                | "CostLessonBuffReduce"
                | "CostParameterBuffReduce"
                | "CostParameterBuffMultiplePerTurnReduce"
                | "CostAggressiveReduce"
                | "CostReviewReduce"
                | "CostFullPowerPointReduce" => continue,
                _ => return None,
            };
            if count == 0 {
                return None;
            }
        }
    }
    let base_start = if has_initial_add {
        if variant.lines.first().map(String::as_str) != Some("レッスン開始時手札に入る") {
            return None;
        }
        1
    } else {
        0
    };
    if variant.lines.len() != base_start + entry.lines.len() + additions {
        return None;
    }
    for line in &variant.lines[base_start + entry.lines.len()..] {
        out.rules.push(parse_exact_added_line(line)?);
    }
    out.flags.clear();
    for flag in &variant.flags {
        out.flags.push(match flag.as_str() {
            "once" => CardFlag::Once,
            "unique" => CardFlag::Unique,
            "start_in_hand" => CardFlag::StartInHand,
            _ => return None,
        });
    }
    let direct = variant.force_stamina?;
    out.cost.direct = direct > 0;
    out.cost.stamina = if direct > 0 { direct } else { variant.stamina? };
    if let Some((key, val)) = &variant.cost {
        let res = master_cost_resource(key)?;
        if *val == 0 {
            out.cost.resources.remove(&res);
        } else {
            out.cost.resources.insert(res, *val);
        }
    }
    out.source_text = variant.lines.clone();
    out.rule_text = None;
    Some(out)
}

fn is_monotone_positive_resource(res: Resource) -> bool {
    matches!(
        res,
        Resource::Genki
            | Resource::Impression
            | Resource::Focus
            | Resource::Motivation
            | Resource::Good
            | Resource::Perfect
            | Resource::Enthusiasm
    )
}

fn effect_weakly_dominates(from: &Effect, to: &Effect, improved: &mut bool) -> bool {
    if from == to {
        return true;
    }
    match (from, to) {
        (
            Effect::Score {
                value: v1,
                times: n1,
                focus_mult: fm1,
                good_mult: gm1,
                enth_mult: em1,
                fp_pct: fp1,
                per_used: pu1,
            },
            Effect::Score {
                value: v2,
                times: n2,
                focus_mult: fm2,
                good_mult: gm2,
                enth_mult: em2,
                fp_pct: fp2,
                per_used: pu2,
            },
        ) => {
            if fm1 == fm2
                && gm1 == gm2
                && em1 == em2
                && fp1 == fp2
                && pu1 == pu2
                && v2 >= v1
                && n2 >= n1
            {
                if v2 > v1 || n2 > n1 {
                    *improved = true;
                }
                true
            } else {
                false
            }
        }
        (
            Effect::ScorePct {
                res: r1,
                pct: p1,
                per: per1,
            },
            Effect::ScorePct {
                res: r2,
                pct: p2,
                per: per2,
            },
        ) => {
            if r1 == r2 && per1 == per2 && p2 >= p1 {
                if p2 > p1 {
                    *improved = true;
                }
                true
            } else {
                false
            }
        }
        (
            Effect::Gain {
                res: r1,
                amount: a1,
                mot_mult: m1,
                fixed: fx1,
                per_used: pu1,
                turns: tu1,
            },
            Effect::Gain {
                res: r2,
                amount: a2,
                mot_mult: m2,
                fixed: fx2,
                per_used: pu2,
                turns: tu2,
            },
        ) => {
            if r1 == r2
                && is_monotone_positive_resource(*r1)
                && m1 == m2
                && fx1 == fx2
                && pu1 == pu2
                && tu1 == tu2
                && a2 >= a1
            {
                if a2 > a1 {
                    *improved = true;
                }
                true
            } else {
                false
            }
        }
        (
            Effect::Buff {
                kind: k1,
                value: v1,
                turns: Some(t1),
                per: p1,
            },
            Effect::Buff {
                kind: k2,
                value: v2,
                turns: Some(t2),
                per: p2,
            },
        ) => {
            if k1 == "half_cost" && k2 == "half_cost" && v1 == v2 && p1 == p2 && t2 >= t1 {
                if t2 > t1 {
                    *improved = true;
                }
                true
            } else {
                false
            }
        }
        (Effect::If { cond: c1, then: th1 }, Effect::If { cond: c2, then: th2 }) => {
            c1 == c2
                && th1.len() == th2.len()
                && th1
                    .iter()
                    .zip(th2)
                    .all(|(a, b)| effect_weakly_dominates(a, b, improved))
        }
        (
            Effect::Delayed {
                turns: t1,
                then: th1,
                at_end: e1,
            },
            Effect::Delayed {
                turns: t2,
                then: th2,
                at_end: e2,
            },
        ) => {
            t1 == t2
                && e1 == e2
                && th1.len() == th2.len()
                && th1
                    .iter()
                    .zip(th2)
                    .all(|(a, b)| effect_weakly_dominates(a, b, improved))
        }
        (Effect::StageStart { then: th1 }, Effect::StageStart { then: th2 }) => {
            th1.len() == th2.len()
                && th1
                    .iter()
                    .zip(th2)
                    .all(|(a, b)| effect_weakly_dominates(a, b, improved))
        }
        _ => false,
    }
}

fn effect_strictly_beneficial(effect: &Effect) -> bool {
    match effect {
        Effect::Score { value, times, .. } => *value > 0 && *times > 0,
        Effect::ScorePct { pct, .. } => *pct > 0.0,
        Effect::Gain { res, amount, .. } => *amount > 0.0 && is_monotone_positive_resource(*res),
        Effect::Buff {
            kind,
            turns: Some(t),
            ..
        } => kind == "half_cost" && *t > 0,
        Effect::ExtraPlay { n } | Effect::ExtraTurn { n } | Effect::Draw { n } => *n > 0,
        Effect::Zone { op, .. } => op == "upgrade_hand",
        _ => false,
    }
}

/// True iff compiled `to` strictly dominates `from` on every battle state with zero
/// added cost, flag change (e.g. `once` removal or `start_in_hand`), stance/fullpower
/// timing side-effect, or drawback.
pub fn rule_strictly_dominates(from: &CardRule, to: &CardRule) -> bool {
    if from.card_type != to.card_type
        || from.plan != to.plan
        || from.rarity != to.rarity
        || from.upgraded != to.upgraded
        || from.use_if != to.use_if
        || from.flags.len() != to.flags.len()
        || !from.flags.iter().all(|f| to.flags.contains(f))
    {
        return false;
    }
    if (to.cost.direct && !from.cost.direct) || to.cost.stamina > from.cost.stamina {
        return false;
    }
    let mut improved =
        to.cost.stamina < from.cost.stamina || (from.cost.direct && !to.cost.direct);
    for (res, &to_amt) in &to.cost.resources {
        let from_amt = from.cost.resources.get(res).copied().unwrap_or(0);
        if to_amt > from_amt {
            return false;
        }
    }
    for (res, &from_amt) in &from.cost.resources {
        let to_amt = to.cost.resources.get(res).copied().unwrap_or(0);
        if to_amt < from_amt {
            improved = true;
        }
    }
    if to.rules.len() < from.rules.len() {
        return false;
    }
    for (f_eff, t_eff) in from.rules.iter().zip(&to.rules[..from.rules.len()]) {
        if !effect_weakly_dominates(f_eff, t_eff, &mut improved) {
            return false;
        }
    }
    for extra in &to.rules[from.rules.len()..] {
        if !effect_strictly_beneficial(extra) {
            return false;
        }
        improved = true;
    }
    improved
}

pub(super) fn alternatives(
    menu: &Menu,
    entry: &CustomCardEntry,
    budget: i32,
) -> Result<Vec<Edit>, ProduceError> {
    let n = entry.options.len();
    if n == 0 || entry.upgrade != 1 || menu.picks.len() != n || menu.prices.len() != n {
        return Err(invalid("missing or inconsistent option levels"));
    }
    for ((opt, &start), prices) in entry.options.iter().zip(&menu.picks).zip(&menu.prices) {
        if !opt
            .points
            .get(start..)
            .is_some_and(|p| p.starts_with(prices))
            || prices.iter().any(|p| *p <= 0)
        {
            return Err(invalid("unverified level or price"));
        }
    }
    let used = menu.picks.iter().sum::<usize>();
    if used > entry.max
        || menu.remaining > entry.max - used
        || (used > 0 && !entry.variants.iter().any(|v| v.picks == menu.picks))
    {
        return Err(invalid("inconsistent current variant or total cap"));
    }
    let mut out = Vec::new();
    for v in &entry.variants {
        if v.picks.len() != n {
            return Err(invalid("malformed master variant"));
        }
        let mut cost = 0i32;
        let mut steps = 0;
        let mut reachable = true;
        for ((&start, &end), prices) in menu.picks.iter().zip(&v.picks).zip(&menu.prices) {
            let Some(extra) = end.checked_sub(start).and_then(|k| prices.get(..k)) else {
                reachable = false;
                break;
            };
            steps += extra.len();
            for &price in extra {
                cost = cost
                    .checked_add(price)
                    .ok_or_else(|| invalid("price overflow"))?;
            }
        }
        if reachable && steps > 0 && steps <= menu.remaining && cost <= budget {
            out.push(Edit {
                index: menu.index,
                name: menu.name.clone(),
                picks: v.picks.clone(),
                cost,
                steps,
            });
        }
    }
    Ok(out)
}

fn plans(singles: &[Edit], request: &Request) -> Vec<Vec<Edit>> {
    let mut out = vec![vec![]];
    if request.cards_left == 0 {
        return out;
    }
    for (i, a) in singles.iter().enumerate() {
        out.push(vec![a.clone()]);
        if request.cards_left < 2 {
            continue;
        }
        for b in &singles[..i] {
            if a.index == b.index
                || b.cost > request.budget - a.cost
                || request.focus.is_some_and(|f| f != a.index && f != b.index)
            {
                continue;
            }
            out.push(vec![b.clone(), a.clone()]);
        }
    }
    out
}

pub fn evaluate(
    env: &ProduceSimEnv,
    spec: &ProduceStageSpec,
    request: &Request,
    opts: RolloutOptions,
    model: Option<&DistillModel>,
) -> Result<Comparison, ProduceError> {
    let limit = env
        .master
        .consult
        .customize
        .as_ref()
        .ok_or_else(|| invalid("unknown card limit"))?
        .max_per_visit;
    if request.budget < 0
        || request.cards_left > 2
        || limit < 0
        || request.cards_left > limit as usize
        || opts.deals < 2
        || opts.seed0.checked_add(opts.deals as u64).is_none()
        || !spec.custom.is_empty()
    {
        return Err(invalid(
            "invalid budget, card count, deals or name-keyed customization",
        ));
    }
    let catalog = env
        .customs
        .as_ref()
        .ok_or_else(|| invalid("missing customs"))?;
    let norm = normalize_stage_spec(spec, Some(&env.master))?;
    let mut base = norm
        .deck
        .iter()
        .map(|n| {
            env.cards
                .get(n)
                .cloned()
                .ok_or_else(|| invalid("unknown card"))
        })
        .collect::<Result<Vec<_>, _>>()?;
    let mut slots = HashSet::new();
    let mut singles = Vec::new();
    let mut skipped_variants = Vec::new();
    let mut variants = BTreeMap::new();
    for m in &request.menus {
        if !slots.insert(m.index)
            || norm.deck.get(m.index) != Some(&m.name)
            || !base[m.index].upgraded
        {
            return Err(invalid("duplicate, mismatched or unupgraded copy"));
        }
        let entry = catalog
            .get(&m.name)
            .ok_or_else(|| invalid("unknown menu"))?;
        let rule = env
            .card_rules
            .get(&m.name)
            .ok_or_else(|| invalid("missing base rule"))?;
        let choices = alternatives(m, entry, request.budget)?;
        let find_variant = |picks: &Vec<usize>| {
            entry
                .variants
                .iter()
                .find(|v| v.picks == *picks)
                .ok_or_else(|| invalid("missing variant"))
        };
        if m.picks.iter().any(|p| *p != 0) {
            let v = find_variant(&m.picks)?;
            base[m.index] = compile(rule, entry, v)
                .map(|r| r.to_card(m.name.clone()))
                .ok_or_else(|| {
                    invalid(&format!("unsupported variant {} {:?}", m.name, m.picks))
                })?;
        }
        for edit in choices {
            let v = find_variant(&edit.picks)?;
            match compile(rule, entry, v) {
                Some(compiled) => {
                    variants.insert((m.index, edit.picks.clone()), compiled.to_card(m.name.clone()));
                    singles.push(edit);
                }
                None => {
                    skipped_variants.push(edit);
                }
            }
        }
    }
    if request.focus.is_some_and(|i| !slots.contains(&i)) {
        return Err(invalid("unknown focus copy"));
    }
    let mut plans = plans(&singles, request);
    let one_step =
        |p: &[Edit]| matches!(p, [e] if e.steps == 1 && request.focus.is_none_or(|i| i == e.index));
    if let Some(keep) = &request.shortlist {
        if keep.iter().any(|p| !plans.contains(p)) {
            return Err(invalid("shortlisted purchase no longer reachable"));
        }
        plans.retain(|p| p.is_empty() || one_step(p) || keep.contains(p));
    }
    let reference = plans
        .iter()
        .position(|p| p == &request.reference)
        .ok_or_else(|| invalid("missing reference plan"))?;
    let mut scores = Vec::new();
    for chunk in plans.chunks(64) {
        let decks = chunk
            .iter()
            .map(|plan| {
                let mut deck = base.clone();
                for edit in plan {
                    deck[edit.index] = variants[&(edit.index, edit.picks.clone())].clone();
                }
                deck
            })
            .collect::<Vec<_>>();
        scores.extend(rollout_resolved_decks_coupled(
            &norm,
            &decks,
            &env.cards,
            &env.drinks,
            opts,
            model,
        )?);
    }
    // POLICY[SHOP-06] Keep skip unless a single step improves the mean.
    let mut one = 0;
    for (i, p) in plans.iter().enumerate() {
        if one_step(p) && scores[i].mean > scores[one].mean {
            one = i;
        }
    }
    let one_or_skip = plans[one].clone();
    let mut ranked = Vec::new();
    for (edits, row) in plans.into_iter().zip(&scores) {
        let (mean, gain, _, se) = paired_stats(&row.scores, &scores[0].scores);
        let (_, vs_one, _, vs_one_se) = paired_stats(&row.scores, &scores[one].scores);
        let (_, vs_reference, _, vs_reference_se) =
            paired_stats(&row.scores, &scores[reference].scores);
        let remaining = request.budget - edits.iter().map(|e| e.cost).sum::<i32>();
        ranked.push(Estimate {
            edits,
            remaining,
            mean,
            gain,
            se,
            vs_one,
            vs_one_se,
            vs_reference,
            vs_reference_se,
        });
    }
    // POLICY[SHOP-06] Prefer remaining P at equal forecast score.
    ranked.sort_by(|a, b| {
        b.mean
            .total_cmp(&a.mean)
            .then(b.remaining.cmp(&a.remaining))
    });
    Ok(Comparison {
        options: opts,
        one_or_skip,
        reference: request.reference.clone(),
        ranked,
        skipped_variants,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn menu(index: usize) -> Menu {
        Menu {
            index,
            name: "楽観的+".into(),
            picks: vec![0, 0, 0],
            prices: vec![vec![40, 40, 70], vec![40, 40, 70], vec![70]],
            remaining: 3,
        }
    }

    fn request() -> Request {
        Request {
            budget: 270,
            cards_left: 2,
            menus: vec![menu(0), menu(1)],
            focus: Some(0),
            shortlist: None,
            reference: vec![],
        }
    }

    #[test]
    fn two_copy_budget_and_slot_limit() {
        let edit = |index, cost| Edit {
            index,
            name: "楽観的+".into(),
            picks: vec![],
            cost,
            steps: 1,
        };
        let choices = [edit(0, 150), edit(0, 70), edit(1, 150), edit(1, 120)];
        let mut req = request();
        let rows = plans(&choices, &req);
        assert_eq!(rows.len(), 1 + 4 + 3);
        assert!(rows.contains(&vec![choices[0].clone(), choices[3].clone()]));
        assert!(rows.contains(&vec![choices[1].clone(), choices[2].clone()]));
        assert!(rows
            .iter()
            .filter(|p| p.len() == 2)
            .all(|p| p[0].index != p[1].index && p[0].cost + p[1].cost <= 270));
        req.cards_left = 1;
        assert_eq!(plans(&choices, &req).len(), 5);
        req.cards_left = 0;
        assert_eq!(plans(&choices, &req), vec![Vec::<Edit>::new()]);
    }

    #[test]
    fn next_price_and_available_prefix_only() {
        let entry: CustomCardEntry = serde_json::from_str(
            r#"{"max":3,"upgrade":1,
            "options":[{"points":[40,40,70]},{"points":[40,40,70]},{"points":[70]}],
            "variants":[{"picks":[1,0,0]},{"picks":[2,0,0]},{"picks":[3,0,0]},
                        {"picks":[1,1,0]},{"picks":[1,0,1]},{"picks":[2,1,1]}]}"#,
        )
        .unwrap();
        let mut m = menu(0);
        m.picks[0] = 1;
        m.prices[0] = vec![40, 70];
        m.prices[1].clear();
        m.remaining = 2;
        let choices = alternatives(&m, &entry, 110).unwrap();
        assert_eq!(
            choices.iter().map(|e| e.cost).collect::<Vec<_>>(),
            vec![40, 110, 70]
        );
        assert_eq!(alternatives(&m, &entry, 109).unwrap().len(), 2);
        m.remaining = 1;
        assert_eq!(alternatives(&m, &entry, 270).unwrap().len(), 2);
        m.prices[0][1] = 40;
        assert!(alternatives(&m, &entry, 270).is_err());
        m.picks.clear();
        assert!(alternatives(&m, &entry, 270).is_err());
    }

    #[test]
    fn real_catalog_growth_and_copy_identity() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        if !data.join("master/customs.json").is_file() {
            eprintln!("skipping: no masterdata extract");
            return;
        }
        let env =
            ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap();
        let name = "楽観的+";
        let entry = env.customs.as_ref().unwrap().get(name).unwrap();
        assert_eq!(alternatives(&menu(0), entry, 270).unwrap().len(), 15);
        let variant = |picks: [usize; 3]| {
            compile(
                &env.card_rules[name],
                entry,
                entry.variants.iter().find(|v| v.picks == picks).unwrap(),
            )
            .unwrap()
        };
        let level3 = variant([3, 0, 0]);
        let Effect::If { then, .. } = &level3.rules[1] else {
            panic!("lost condition")
        };
        assert!(matches!(
            then.as_slice(),
            [Effect::Gain {
                res: Resource::Focus,
                amount: 5.0,
                ..
            }]
        ));
        let mixed = variant([1, 1, 1]);
        assert!(matches!(
            mixed.rules.as_slice(),
            [
                Effect::Gain {
                    res: Resource::Good,
                    amount: 5.0,
                    ..
                },
                Effect::If { .. },
                Effect::Score { value: 6, .. }
            ]
        ));

        let mut req = request();
        req.menus[0].picks = vec![0, 0, 1];
        req.menus[0].prices[2].clear();
        req.menus[0].remaining = 0;
        req.cards_left = 1;
        req.focus = Some(1);
        req.budget = 40;
        let spec = ProduceStageSpec {
            deck: vec![name.into(), name.into(), "アピールの基本".into()],
            turn_count: Some(2),
            ..Default::default()
        };
        let opts = RolloutOptions {
            deals: 4,
            workers: 1,
            seed0: 42,
        };
        let run = |req: &Request| evaluate(&env, &spec, req, opts, None);
        let rows = run(&req).unwrap().ranked;
        assert_eq!(rows.len(), 3);
        assert!(rows
            .iter()
            .flat_map(|r| &r.edits)
            .all(|e| e.index == 1 && e.cost == 40));
        let norm = normalize_stage_spec(&spec, Some(&env.master)).unwrap();
        let deck = vec![
            variant([0, 0, 1]).to_card(name),
            env.cards[name].clone(),
            env.cards["アピールの基本"].clone(),
        ];
        let expected =
            rollout_resolved_decks_coupled(&norm, &[deck], &env.cards, &env.drinks, opts, None)
                .unwrap();
        assert_eq!(
            rows.iter().find(|r| r.edits.is_empty()).unwrap().mean,
            expected[0].mean
        );
        req.shortlist = Some(vec![vec![Edit {
            index: 0,
            name: name.into(),
            picks: vec![1, 1, 1],
            cost: 80,
            steps: 2,
        }]]);
        assert!(run(&req).is_err());
        req.shortlist = None;
        req.menus[1].index = 0;
        assert!(run(&req).is_err());
    }

    #[test]
    fn real_catalog_adlib_multi_effect_flags_and_strict_rejects() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        let Some(env) = data
            .join("master/customs.json")
            .is_file()
            .then(|| ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).ok())
            .flatten()
        else {
            panic!("masterdata extract missing: set GK_DATA");
        };
        let catalog = env.customs.as_ref().unwrap();
        let compile_picks = |name: &str, picks: &[usize]| -> CardRule {
            let entry = catalog.get(name).unwrap();
            let v = entry.variants.iter().find(|v| v.picks == picks).unwrap();
            compile(&env.card_rules[name], entry, v).unwrap()
        };

        // アドリブ+: Lv1 (+6), Lv2 (+22), 好調+, 集中+2 added line, paired [1,0,1], and priced_edits.
        assert!(matches!(
            compile_picks("アドリブ+", &[1, 0, 0]).rules.as_slice(),
            [Effect::Score { value: 15, .. }, Effect::Gain { res: Resource::Good, amount: 4.0, .. }]
        ));
        let lv2 = compile_picks("アドリブ+", &[2, 0, 0]);
        assert!(matches!(lv2.rules.as_slice(), [Effect::Score { value: 31, .. }, ..]));
        assert_eq!(catalog.rule_for_picks("アドリブ+", &env.card_rules["アドリブ+"], &[2, 0, 0]), Some(lv2));
        assert!(matches!(
            compile_picks("アドリブ+", &[0, 1, 0]).rules.as_slice(),
            [Effect::Score { value: 9, .. }, Effect::Gain { res: Resource::Good, amount: 5.0, .. }]
        ));
        assert!(matches!(
            compile_picks("アドリブ+", &[0, 0, 1]).rules.as_slice(),
            [
                Effect::Score { value: 9, .. },
                Effect::Gain { res: Resource::Good, amount: 4.0, .. },
                Effect::Gain { res: Resource::Focus, amount: 2.0, .. }
            ]
        ));
        assert!(matches!(
            compile_picks("アドリブ+", &[1, 0, 1]).rules.as_slice(),
            [
                Effect::Score { value: 15, .. },
                Effect::Gain { res: Resource::Good, amount: 4.0, .. },
                Effect::Gain { res: Resource::Focus, amount: 2.0, .. }
            ]
        ));

        let mut st = initial_state(&env, &ProduceSimConfig::default(), None, 0).unwrap();
        st.deck = vec!["アドリブ+".into()];
        st.p_points = 370;
        let edits = st.priced_edits(0);
        for (picks, cost) in [([1, 0, 0], 40), ([0, 1, 0], 40), ([0, 0, 1], 70)] {
            assert!(edits.iter().any(|(e, _)| e.picks == picks && e.cost == cost), "missing ({picks:?}, {cost})");
        }

        // Multi-effect grow: 飛躍+ (2x Score), 衝動+ (2x Focus), while persistent
        // ExamStatusEnchant triggers on ワクワクが止まらない+ and 虹色ドリーマー+ stay unchanged.
        let leap = compile_picks("飛躍+", &[1, 0, 0]);
        assert!(matches!(leap.rules[0], Effect::Score { value: 16, .. }));
        if let Effect::If { then, .. } = &leap.rules[1] {
            assert!(matches!(then.as_slice(), [Effect::Score { value: 18, .. }]));
        } else {
            panic!("expected conditional score on 飛躍+");
        }
        let impulse = compile_picks("衝動+", &[0, 1, 0]);
        assert!(matches!(impulse.rules[1], Effect::Gain { res: Resource::Focus, amount: 5.0, .. }));
        if let Effect::If { then, .. } = &impulse.rules[2] {
            assert!(matches!(then.as_slice(), [Effect::Gain { res: Resource::Focus, amount: 3.0, .. }]));
        } else {
            panic!("expected conditional focus on 衝動+");
        }
        let waku = compile_picks("ワクワクが止まらない+", &[0, 0, 1]);
        assert!(matches!(waku.rules[0], Effect::Gain { res: Resource::Motivation, amount: 6.0, .. }));
        if let Effect::Trigger(data) = &waku.rules[1] {
            assert!(matches!(data.then.as_slice(), [Effect::Gain { res: Resource::Motivation, amount: 1.0, .. }]));
        } else {
            panic!("expected trigger motivation on ワクワクが止まらない+");
        }
        let rainbow = compile_picks("虹色ドリーマー+", &[0, 1]);
        assert!(matches!(rainbow.rules[0], Effect::Gain { res: Resource::Impression, amount: 7.0, .. }));
        if let Effect::Trigger(data) = &rainbow.rules[1] {
            assert!(matches!(data.then.as_slice(), [Effect::Gain { res: Resource::Impression, amount: 3.0, .. }]));
        } else {
            panic!("expected unchanged EoT trigger impression on 虹色ドリーマー+");
        }

        // InitialAdd / PlayMovePositionTypeChange / LessonCountAdd / StaminaConsumptionDownTurnAdd / LessonDependBlockAdd.
        let first_step = compile_picks("ファーストステップ+", &[0, 1, 0]);
        assert!(first_step.flags.contains(&CardFlag::StartInHand));
        assert!(!compile_picks("飛躍+", &[0, 0, 1]).flags.contains(&CardFlag::Once));
        assert!(matches!(
            compile_picks("前途洋々+", &[0, 1, 0]).rules[0],
            Effect::Score { value: 12, times: 2, .. }
        ));
        assert!(matches!(
            compile_picks("アイドル宣言+", &[1, 0]).rules[2],
            Effect::Buff { turns: Some(3), .. }
        ));
        let aisatsu = compile_picks("元気な挨拶+", &[1, 0, 0]);
        if let Effect::ScorePct { res: ValueSource::Genki, pct, .. } = aisatsu.rules[0] {
            assert!((pct - 140.0).abs() < 1e-6);
        } else {
            panic!("expected ScorePct on 元気な挨拶+");
        }

        // Unsupported EffectChange and suffixed added lines remain rejected.
        let seiso = catalog.get("盛装の華形+").unwrap();
        let seiso_change = seiso.variants.iter().find(|v| v.picks == [1, 0]).unwrap();
        assert!(compile(&env.card_rules["盛装の華形+"], seiso, seiso_change).is_none());
        assert!(parse_exact_added_line("元気+3（やる気効果を1.5倍適用）").is_none());
    }

    #[test]
    fn evaluate_skips_unsupported_effect_change_and_keeps_valid_variants() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        if !data.join("master/customs.json").is_file() {
            eprintln!("skipping: no masterdata extract");
            return;
        }
        let env =
            ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap();
        let catalog = env.customs.as_ref().unwrap();
        let onigiri = "おっきなおにぎり+";
        let daydream = "デイドリーミング+";
        let onigiri_entry = catalog.get(onigiri).expect("おっきなおにぎり+ in customs");
        let daydream_entry = catalog.get(daydream).expect("デイドリーミング+ in customs");

        let spec = ProduceStageSpec {
            deck: vec![
                onigiri.into(),
                daydream.into(),
                "笑顔の基本".into(),
                "セリフの基本".into(),
            ],
            turn_count: Some(2),
            ..Default::default()
        };
        let req = Request {
            budget: 150,
            cards_left: 1,
            menus: vec![
                Menu {
                    index: 0,
                    name: onigiri.into(),
                    picks: vec![0, 0],
                    prices: onigiri_entry
                        .options
                        .iter()
                        .map(|o| o.points.clone())
                        .collect(),
                    remaining: onigiri_entry.max,
                },
                Menu {
                    index: 1,
                    name: daydream.into(),
                    picks: vec![0, 0, 0],
                    prices: daydream_entry
                        .options
                        .iter()
                        .map(|o| o.points.clone())
                        .collect(),
                    remaining: daydream_entry.max,
                },
            ],
            focus: None,
            shortlist: None,
            reference: vec![],
        };
        let opts = RolloutOptions {
            deals: 4,
            workers: 1,
            seed0: 42,
        };

        let cmp = evaluate(&env, &spec, &req, opts, None)
            .expect("evaluate must skip unsupported EffectChange/PlayTriggerChange variants");

        // おっきなおにぎり+ [0, 1] (スキルカード使用数+) must be evaluated; [1, 0] (EffectChange) skipped.
        assert!(
            cmp.ranked.iter().any(|row| {
                matches!(row.edits.as_slice(), [e] if e.index == 0 && e.picks == [0, 1])
            }),
            "expected [0, 1] on {onigiri} to be evaluated: {:?}",
            cmp.ranked
        );
        assert!(
            cmp.skipped_variants
                .iter()
                .any(|e| e.index == 0 && e.picks == [1, 0]),
            "expected [1, 0] on {onigiri} in skipped_variants: {:?}",
            cmp.skipped_variants
        );

        // デイドリーミング+ [1, 0, 0] (CostPenetrateReduce) must be evaluated; PlayTriggerChange/EffectChange skipped.
        assert!(
            cmp.ranked.iter().any(|row| {
                matches!(row.edits.as_slice(), [e] if e.index == 1 && e.picks == [1, 0, 0])
            }),
            "expected [1, 0, 0] on {daydream} to be evaluated: {:?}",
            cmp.ranked
        );
        assert!(
            cmp.skipped_variants
                .iter()
                .any(|e| e.index == 1 && e.picks == [0, 1, 0]),
            "expected [0, 1, 0] on {daydream} in skipped_variants: {:?}",
            cmp.skipped_variants
        );

        // Strict fail-closed preserved: explicitly shortlisting or having already-applied unsupported [1, 0] errors.
        let mut req_shortlist = req;
        req_shortlist.shortlist = Some(vec![vec![Edit {
            index: 0,
            name: onigiri.into(),
            picks: vec![1, 0],
            cost: 100,
            steps: 1,
        }]]);
        assert!(evaluate(&env, &spec, &req_shortlist, opts, None).is_err());

        req_shortlist.shortlist = None;
        req_shortlist.menus[0].picks = vec![1, 0];
        req_shortlist.menus[0].prices[0].clear();
        req_shortlist.menus[0].remaining = 0;
        assert!(evaluate(&env, &spec, &req_shortlist, opts, None).is_err());
    }

    #[test]
    fn rule_strictly_dominates_distinguishes_pure_upgrades_from_tradeoffs() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let data = std::env::var_os("GK_DATA")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| root.join("data"));
        if !data.join("master/customs.json").is_file() {
            return;
        }
        let env =
            ProduceSimEnv::load(data.join("master"), root.join("server/gk/exam/rules")).unwrap();
        let catalog = env.customs.as_ref().unwrap();
        let compile_picks = |name: &str, picks: &[usize]| -> CardRule {
            let entry = catalog.get(name).unwrap();
            let v = entry.variants.iter().find(|v| v.picks == picks).unwrap();
            compile(&env.card_rules[name], entry, v).unwrap()
        };

        // Purely additive motivation grow after InitialAdd: strictly dominates.
        let waku_base = &env.card_rules["ワクワクが止まらない+"];
        let waku_init = compile_picks("ワクワクが止まらない+", &[1, 0, 0]);
        let waku_init_mot = compile_picks("ワクワクが止まらない+", &[1, 0, 1]);
        assert!(
            !rule_strictly_dominates(waku_base, &waku_init),
            "InitialAdd changes StartInHand flag and must not be treated as strictly dominating"
        );
        assert!(
            rule_strictly_dominates(&waku_init, &waku_init_mot),
            "Motivation +5 -> +6 with identical flags and cost strictly dominates"
        );
        assert!(
            !rule_strictly_dominates(&waku_init_mot, &waku_init),
            "dominance is asymmetric"
        );
        assert!(
            !rule_strictly_dominates(&waku_init, &waku_init),
            "identical rule does not strictly dominate itself"
        );

        // Cost reduction and purely additive EffectAdd strictly dominate.
        let adlib_base = &env.card_rules["アドリブ+"];
        let adlib_score = compile_picks("アドリブ+", &[1, 0, 0]);
        let adlib_focus = compile_picks("アドリブ+", &[0, 0, 1]);
        assert!(rule_strictly_dominates(adlib_base, &adlib_score));
        assert!(rule_strictly_dominates(adlib_base, &adlib_focus));

        // Synthetic trade-offs must fail closed (return false):
        let mut cost_worse = adlib_score.clone();
        cost_worse.cost.stamina += 1;
        assert!(!rule_strictly_dominates(adlib_base, &cost_worse));

        let mut once_removed = waku_base.clone();
        once_removed.flags.retain(|f| *f != CardFlag::Once);
        assert!(!rule_strictly_dominates(waku_base, &once_removed));

        let mut stance_added = adlib_base.clone();
        stance_added.rules.push(Effect::Stance {
            kind: StanceKind::Strength,
            level: 1,
        });
        assert!(!rule_strictly_dominates(adlib_base, &stance_added));

        let mut fp_added = adlib_base.clone();
        fp_added.rules.push(Effect::Gain {
            res: Resource::Fullpower,
            amount: 2.0,
            mot_mult: 1.0,
            fixed: false,
            per_used: None,
            turns: None,
        });
        assert!(!rule_strictly_dominates(adlib_base, &fp_added));
    }
}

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
}

fn invalid(reason: &str) -> ProduceError {
    ProduceError::InvalidConfig(format!("training: {reason}"))
}

// An option level replaces its previous grow value. Traverse conditional
// effects in place so that e.g. 楽観的+ retains its 好調 condition.
fn grow(rules: &mut [Effect], target: Resource, delta: i32) -> usize {
    let mut count = 0;
    for effect in rules {
        match effect {
            Effect::Gain { res, amount, .. } if *res == target => {
                *amount += f64::from(delta);
                count += 1;
            }
            Effect::If { then, .. } => count += grow(then, target, delta),
            _ => {}
        }
    }
    count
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
    for (opt, &level) in entry.options.iter().zip(&variant.picks) {
        if level == 0 {
            continue;
        }
        let commands = opt.grow.get(level - 1)?;
        if commands.is_empty() {
            return None;
        }
        for (command, delta) in commands {
            let target = match command.as_str() {
                "LessonBuffAdd" => Resource::Focus,
                "ParameterBuffTurnAdd" => Resource::Good,
                "BlockAdd" => Resource::Genki,
                "EffectAdd" => {
                    additions += 1;
                    continue;
                }
                // Take the final master costs once, below.
                "CostReduce" | "CostLessonBuffReduce" | "CostParameterBuffReduce" => continue,
                _ => return None,
            };
            if grow(&mut out.rules, target, *delta) != 1 {
                return None;
            }
        }
    }
    if variant.lines.len() != entry.lines.len() + additions {
        return None;
    }
    for line in &variant.lines[entry.lines.len()..] {
        let effect = if line == "手札をすべてレッスン中強化" {
            Effect::Zone {
                op: "upgrade_hand".into(),
                n: 1,
                src: String::new(),
                where_: String::new(),
                name: String::new(),
            }
        } else {
            let number = line
                .strip_prefix("パラメータ+")
                .or_else(|| line.strip_prefix("元気+"))?;
            number.parse::<u32>().ok()?;
            parse_added_custom_line(line)?
        };
        out.rules.push(effect);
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
        let resolve = |picks: &Vec<usize>| {
            let v = entry
                .variants
                .iter()
                .find(|v| v.picks == *picks)
                .ok_or_else(|| invalid("missing variant"))?;
            compile(rule, entry, v)
                .map(|r| r.to_card(m.name.clone()))
                .ok_or_else(|| invalid(&format!("unsupported variant {} {:?}", m.name, picks)))
        };
        if m.picks.iter().any(|p| *p != 0) {
            base[m.index] = resolve(&m.picks)?;
        }
        for edit in choices {
            variants.insert((m.index, edit.picks.clone()), resolve(&edit.picks)?);
            singles.push(edit);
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
}

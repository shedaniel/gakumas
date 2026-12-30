use crate::ast::{Card, CmpOp, Cond, Effect, TriggerData, TriggerEvent};

fn fmt_num(v: f64) -> String {
    if v.fract() == 0.0 {
        format!("{}", v as i64)
    } else {
        format!("{v}")
    }
}

pub fn render_cond(c: &Cond) -> String {
    match c {
        Cond::Res { res, op, value } => format!("{}{}{}", res.as_str(), op.as_text(), fmt_num(*value)),
        Cond::Active { res } => format!("{}>0", res.as_str()),
        Cond::Inactive { res } => format!("{}=0", res.as_str()),
        Cond::StaminaPct { op, value } => format!("stamina{}{}%", op.as_text(), fmt_num(*value)),
        Cond::Stance { name, value, negate } => {
            let s = if *value != 0 {
                format!("stance={}{}", name.as_str(), value)
            } else {
                format!("stance={}", name.as_str())
            };
            if *negate { format!("not {s}") } else { s }
        }
        Cond::AnyStance { negate } => maybe_not(*negate, "any stance".into()),
        Cond::TurnGe { value, negate } => maybe_not(*negate, format!("turn>={value}")),
        Cond::TurnsLeftLe { value, negate } => maybe_not(*negate, format!("turns left<={value}")),
        Cond::LastTurn { negate } => maybe_not(*negate, "last turn".into()),
        Cond::TurnEq { value, negate } => maybe_not(*negate, format!("turn={value}")),
        Cond::TroubleGe { value, negate } => maybe_not(*negate, format!("troubles>={value}")),
        Cond::PileTroubleGe { value, negate } => {
            maybe_not(*negate, format!("trouble in deck+discard>={value}"))
        }
        Cond::RemovedGe { op, value, negate } => {
            maybe_not(*negate, format!("removed{}{value}", op.as_text()))
        }
        Cond::RemovedRarity {
            name,
            op,
            value,
            negate,
        } => maybe_not(*negate, format!("removed ({name}){}{value}", op.as_text())),
        Cond::DeckRarityGe {
            name,
            op,
            value,
            negate,
        } => maybe_not(*negate, format!("cards ({name}+){}{value}", op.as_text())),
        Cond::DebuffCount { op, value, negate } => {
            maybe_not(*negate, format!("debuffs{}{value}", op.as_text()))
        }
        Cond::PileGe { value, negate } => maybe_not(*negate, format!("deck+discard>={value}")),
        Cond::StanceCount {
            name,
            op,
            value,
            negate,
        } => maybe_not(*negate, format!("times {}{}{value}", name.as_str(), op.as_text())),
        Cond::StanceChanges { op, value, negate } => {
            maybe_not(*negate, format!("stance changes{}{value}", op.as_text()))
        }
        Cond::ClearPctLe { value, negate } => {
            maybe_not(*negate, format!("clear<={}%", fmt_num(*value)))
        }
        Cond::FullpowerTotalGe { op, value, negate } => {
            maybe_not(*negate, format!("fullpower total{}{value}", op.as_text()))
        }
        Cond::HandNamedGe {
            name,
            op,
            value,
            negate,
        } => {
            let body = if *op == CmpOp::Ge {
                format!("hand has {value}x {name}")
            } else {
                format!("hand {name}{}{value}", op.as_text())
            };
            maybe_not(*negate, body)
        }
        Cond::HandTroubleGe { op, value, negate } => {
            maybe_not(*negate, format!("trouble in hand{}{value}", op.as_text()))
        }
        Cond::LastType { name, negate } => {
            maybe_not(*negate, format!("last card {}", name.as_str()))
        }
        Cond::TurnType { name, negate } => maybe_not(*negate, format!("{} turn", name.as_str())),
        Cond::Buff { name, negate } => maybe_not(*negate, format!("{name} on")),
        Cond::Never {} => "never".into(),
    }
}

fn maybe_not(negate: bool, s: String) -> String {
    if negate { format!("not {s}") } else { s }
}

fn event_label(ev: TriggerEvent) -> &'static str {
    match ev {
        TriggerEvent::TurnStart => "turn start",
        TriggerEvent::TurnDrawn => "turn start after the draw",
        TriggerEvent::TurnEnd => "turn end",
        TriggerEvent::Use => "card use",
        TriggerEvent::Used => "after card use",
        TriggerEvent::Skip => "skip",
        TriggerEvent::CostStamina => "stamina paid for a cost",
        TriggerEvent::CostBuff => "buff spent for a cost",
        TriggerEvent::LoseStamina => "stamina lost",
        TriggerEvent::Removed => "card removed",
        TriggerEvent::FullpowerEnd => "fullpower ends",
        TriggerEvent::StanceChange => "stance change",
        other => other.as_str(),
    }
}

pub fn render_event(t: &TriggerData) -> String {
    let f = t.filter.as_str();
    let n = t.n;
    let mut s = match t.event {
        TriggerEvent::Use | TriggerEvent::Used => {
            if f.is_empty() {
                event_label(t.event).to_string()
            } else {
                format!("{} [{f}]", event_label(t.event))
            }
        }
        TriggerEvent::EveryUse => {
            let suffix = if f == "turn" {
                " in a turn".to_string()
            } else if let Some(rest) = f.strip_prefix("turn:") {
                format!(" [{rest}] in a turn")
            } else if !f.is_empty() {
                format!(" [{f}]")
            } else {
                String::new()
            };
            format!("every {n} card uses{suffix}")
        }
        TriggerEvent::Gain => {
            if n != 0 {
                format!("{f} gained (>={n})")
            } else {
                format!("{f} gained")
            }
        }
        TriggerEvent::GainCount => format!("{f} gained {n} times"),
        TriggerEvent::StanceEnter => {
            if n != 0 {
                format!("enter {f}{n}")
            } else {
                format!("enter {f}")
            }
        }
        TriggerEvent::StanceChange if n > 1 => format!("every {n} stance changes"),
        TriggerEvent::Move => format!("moved to {f}"),
        TriggerEvent::EveryTurns => format!("every {n} turns"),
        other => {
            if f.is_empty() {
                event_label(other).to_string()
            } else {
                format!("{} [{f}]", event_label(other))
            }
        }
    };
    if t.direct {
        s = format!("direct {s}");
    }
    if let Some(cond) = &t.cond {
        s.push_str(", if ");
        s.push_str(&render_cond(cond));
    }
    s
}

fn render_body(effects: &[Effect]) -> String {
    let s = render_effects(effects);
    if effects.len() > 1 {
        format!("[{s}]")
    } else {
        s
    }
}

pub fn render_effect(e: &Effect) -> String {
    match e {
        Effect::Score {
            value,
            times,
            focus_mult,
            good_mult,
            enth_mult,
            fp_pct,
            per_used,
        } => {
            let mut s = if *times != 1 {
                format!("score {value}x{times}")
            } else {
                format!("score {value}")
            };
            let mut extra = Vec::new();
            if (*focus_mult - 1.0).abs() > f64::EPSILON {
                extra.push(format!("focus x{}", fmt_num(*focus_mult)));
            }
            if (*good_mult - 1.0).abs() > f64::EPSILON {
                extra.push(format!("good x{}", fmt_num(*good_mult)));
            }
            if (*enth_mult - 1.0).abs() > f64::EPSILON {
                extra.push(format!("enthusiasm x{}", fmt_num(*enth_mult)));
            }
            if *fp_pct != 0 {
                extra.push(format!("+{fp_pct}% of fullpower total"));
            }
            if let Some((n, inc)) = per_used {
                extra.push(format!("+{inc} per {n} cards used"));
            }
            if !extra.is_empty() {
                s.push_str(&format!(" ({})", extra.join(", ")));
            }
            s
        }
        Effect::ScorePct { res, pct, per } => {
            let s = format!("score {}% of {}", fmt_num(*pct), res.as_str());
            if per.is_empty() {
                s
            } else {
                format!("{s} per {per}")
            }
        }
        Effect::Gain {
            res,
            amount,
            mot_mult,
            fixed,
            per_used,
            turns,
        } => {
            let mut s = format!("gain {} +{}", res.as_str(), fmt_num(*amount));
            let mut extra = Vec::new();
            if *fixed {
                extra.push("fixed".to_string());
            }
            if (*mot_mult - 1.0).abs() > f64::EPSILON {
                extra.push(format!("motivation x{}", fmt_num(*mot_mult)));
            }
            if let Some((n, inc)) = per_used {
                if *n > 0 {
                    extra.push(format!("+{inc} per {n} cards used"));
                } else {
                    extra.push(format!("{inc} per {} cards in deck+discard", -n));
                }
            }
            if let Some(t) = turns {
                if *t != 0 {
                    extra.push(format!("{t} turns"));
                }
            }
            if !extra.is_empty() {
                s.push_str(&format!(" ({})", extra.join(", ")));
            }
            s
        }
        Effect::Consume { res, amount } => format!("consume {} {amount}", res.as_str()),
        Effect::SetRes { res, value, half } => {
            if *half {
                format!("halve {}", res.as_str())
            } else {
                format!("set {} {value}", res.as_str())
            }
        }
        Effect::MulRes { res, factor } => {
            format!("multiply {} x{}", res.as_str(), fmt_num(*factor))
        }
        Effect::Convert { src, pct, dst } => {
            format!("gain {} +{}% of {}", dst.as_str(), fmt_num(*pct), src.as_str())
        }
        Effect::Heal { amount, pct_max } => {
            let mut parts = Vec::new();
            if *amount != 0 {
                parts.push(format!("heal {amount}"));
            }
            if *pct_max != 0.0 {
                parts.push(format!("heal {}% of max stamina", fmt_num(*pct_max)));
            }
            if parts.is_empty() {
                "heal 0".to_string()
            } else {
                parts.join(" + ")
            }
        }
        Effect::LoseStamina { pct_max } => format!("lose {}% of max stamina", fmt_num(*pct_max)),
        Effect::Buff {
            kind,
            value,
            turns,
            per,
        } => {
            let mut s = if *value != 0.0 {
                format!("buff {kind} {}", fmt_num(*value))
            } else {
                format!("buff {kind}")
            };
            if !per.is_empty() {
                s.push_str(&format!(" per {per}"));
            }
            if let Some(t) = turns {
                if *t != 0 {
                    s.push_str(&format!(" for {t} turns"));
                }
            }
            s
        }
        Effect::Draw { n } => format!("draw {n}"),
        Effect::ExtraPlay { n } => format!("plays +{n}"),
        Effect::ExtraTurn { n } => format!("turns +{n}"),
        Effect::Stance { kind, level } => {
            if *level != 1 {
                format!("stance {}{level}", kind.as_str())
            } else {
                format!("stance {}", kind.as_str())
            }
        }
        Effect::Zone { op, n, src, where_, name } => {
            let mut parts = vec![format!("zone {op}")];
            if *n != 1 {
                parts.push(format!("x{n}"));
            }
            if !src.is_empty() {
                parts.push(format!("from {src}"));
            }
            if !where_.is_empty() {
                parts.push(format!("to {where_}"));
            }
            if !name.is_empty() {
                parts.push(format!("「{name}」"));
            }
            parts.join(" ")
        }
        Effect::CardMod(m) => {
            let mut s = format!("mod {} {} {:+}", m.scope, m.field, m.delta);
            if let Some(lim) = m.limit {
                if lim != 0 {
                    s.push_str(&format!(" (max {lim})"));
                }
            }
            s
        }
        Effect::RepeatNext {
            n,
            active_only,
            uses,
            turns,
            filter,
        } => {
            let mut extra = Vec::new();
            if *uses != 1 {
                extra.push(format!("{uses} uses"));
            }
            if let Some(t) = turns {
                if *t != 0 {
                    extra.push(format!("{t} turns"));
                }
            }
            let active = if *active_only { "active " } else { "" };
            let who = if filter.is_empty() {
                String::new()
            } else {
                format!(" [{filter}]")
            };
            let mut s = format!("repeat next {active}card{who} +{n}");
            if !extra.is_empty() {
                s.push_str(&format!(" ({})", extra.join(", ")));
            }
            s
        }
        Effect::NextCost {
            value,
            uses,
            filter,
        } => {
            let who = if filter.is_empty() {
                String::new()
            } else {
                format!(" [{filter}]")
            };
            if *uses != 1 {
                format!("next card{who} costs {value} ({uses} uses)")
            } else {
                format!("next card{who} costs {value}")
            }
        }
        Effect::If { cond, then } => format!("if {}: {}", render_cond(cond), render_body(then)),
        Effect::Delayed { turns, then, at_end } => {
            let when = if *turns < 0 {
                "last turn".to_string()
            } else if *turns == 1 {
                "next turn".to_string()
            } else {
                format!("in {turns} turns")
            };
            let suffix = if *at_end { " at turn end" } else { "" };
            format!("{when}{suffix}: {}", render_body(then))
        }
        Effect::Trigger(t) => {
            let mut lim = Vec::new();
            if let Some(l) = t.limit {
                lim.push(format!("max {l}"));
            }
            if let Some(tr) = t.turns {
                if tr != 0 {
                    lim.push(format!("for {tr} turns"));
                }
            }
            if let Some(u) = t.until {
                lim.push(format!("until turn {u}"));
            }
            let lim_str = if lim.is_empty() {
                String::new()
            } else {
                format!(" ({})", lim.join(", "))
            };
            format!("whenever {}{lim_str}: {}", render_event(t), render_body(&t.then))
        }
        Effect::StageStart { then } => format!("at stage start: {}", render_body(then)),
        Effect::Growth { event, mods } => {
            let mod_effects: Vec<Effect> = mods.iter().map(|m| Effect::CardMod(m.data().clone())).collect();
            format!("growth, whenever {}: {}", render_event(event.data()), render_body(&mod_effects))
        }
        Effect::Replay { event, limit, per_turn } => {
            format!(
                "replay self, whenever {} (max {limit}, {per_turn} per turn)",
                render_event(event.data())
            )
        }
        Effect::UseCond { cond } => format!("use if {}", render_cond(cond)),
        Effect::ResCost { res, amount } => format!("cost {} {amount}", res.as_str()),
        Effect::Unknown { text } => format!("?「{text}」"),
        Effect::StaminaCostLine { value } => format!("stamina_cost_line(value={value})"),
        Effect::StartInHand {} => "start_in_hand()".to_string(),
        Effect::OnceLine {} => "once_line()".to_string(),
    }
}

pub fn render_effects(effects: &[Effect]) -> String {
    effects.iter().map(render_effect).collect::<Vec<_>>().join("; ")
}

pub fn render_card(c: &Card) -> String {
    let mut out = Vec::new();
    let mut cost = format!("cost {}{}", c.cost, if c.direct { " direct" } else { "" });
    for (res, amt) in &c.res_costs {
        cost.push_str(&format!(", {} {amt}", res.as_str()));
    }
    out.push(cost);
    if !c.conds.is_empty() {
        let cs: Vec<String> = c.conds.iter().map(render_cond).collect();
        out.push(format!("use if {}", cs.join(" and ")));
    }
    let mut flags = Vec::new();
    if c.once {
        flags.push("once");
    }
    if c.unique {
        flags.push("unique");
    }
    if c.start_in_hand {
        flags.push("starts in hand");
    }
    if !flags.is_empty() {
        out.push(flags.join(", "));
    }
    let mut use_effects = Vec::new();
    let mut grow_effects = Vec::new();
    for e in &c.effects {
        if matches!(e, Effect::Growth { .. } | Effect::Replay { .. }) {
            grow_effects.push(e.clone());
        } else {
            use_effects.push(e.clone());
        }
    }
    if !use_effects.is_empty() {
        out.push(format!("on use: {}", render_effects(&use_effects)));
    }
    for e in &grow_effects {
        out.push(render_effect(e));
    }
    out.join("\n")
}

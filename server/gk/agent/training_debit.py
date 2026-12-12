"""Exact P-point confirmation for a controller-selected training enhancement."""
from __future__ import annotations

from gk.agent import training
from gk.agent.scene import norm
from gk.exam import resolve


HEADER = "カスタマイズ実行確認"
PROMPT = "Pポイントを消費して以下のカスタマイズを実行します"


def present(view):
    return any(norm(e.text) == HEADER for e in view.elements)


def _only(view, text):
    hits = [e for e in view.elements if norm(e.text) == text]
    return hits[0] if len(hits) == 1 else None


def verify(view, state, option, frame):
    from gk.agent import produce as p

    name, cost = state.tokubetsu_target_card, option["cost"]
    if (not state.campaign_origin or not state.final_visit_confirmed or state.week != state.total_weeks-1
            or not name or name not in state.deck or not state.tokubetsu_selected_slot
            or state.tokubetsu_target_option != option["option_label"]
            or state.tokubetsu_pending_variant != option["record"] or state.tokubetsu_pending_cost != cost
            or cost <= 0 or cost > state.p_points or frame is None or view.dialog
            or p.inspect_produce_screen(view).danger.dangerous):
        return None
    header, prompt, effect, title, arrow, execute = (
        _only(view, k) for k in (HEADER, PROMPT, norm(option["option_label"]), "実行後", "→", "実行する"))
    if not all((header, prompt, effect, title, arrow, execute)):
        return None
    if (execute.kind != "button" or execute.state != "primary"
            or effect.kind != "button" or effect.state != "primary"
            or not header.centre[1] < prompt.centre[1] < effect.centre[1] < title.centre[1]
            < arrow.centre[1] < execute.centre[1]):
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if (len(tiles) != 1 or resolve.card_key(tiles[0].text) != name.removesuffix("+")
            or training.tile_evidence(frame, tiles[0]) != (True, False)
            or not title.centre[1] < tiles[0].centre[1] < arrow.centre[1]
            or not training._preview_matches(view, tiles[0], name, option["variant"]["lines"], arrow.box[1])):
        return None
    fees = [norm(e.text) for e in view.elements if e.kind == "text" and e.text.isdigit()
            and prompt.centre[1] < e.centre[1] < title.centre[1] and effect.box[0] <= e.centre[0] <= effect.box[0]+effect.box[2]]
    amounts = sorted((e for e in view.elements if norm(e.text).isdigit()
                      and abs(e.centre[1]-arrow.centre[1]) < arrow.box[3]/2), key=lambda e:e.centre[0])
    if (fees != [str(cost)] or not _only(view, f"-{cost}") or len(amounts) != 2
            or not amounts[0].centre[0] < arrow.centre[0] < amounts[1].centre[0]
            or [norm(e.text) for e in amounts] != [str(state.p_points), str(state.p_points-cost)]):
        return None
    cancel = [e for e in view.all("button") if norm(e.text) in ("メキャンセル", "キャンセル", "Xキャンセル", "×キャンセル")
              and e.state == "secondary" and e.centre[0] < execute.centre[0]
              and abs(e.centre[1] - execute.centre[1]) < execute.box[3]/2]
    return execute if len(cancel) == 1 else None


def quoted_step(state):
    from gk.agent import produce as p

    steps = p._training_steps(state.tokubetsu_target_card, state)
    hits = [s for s in steps if s["option_label"] == state.tokubetsu_target_option
            and s["record"] == state.tokubetsu_pending_variant and s["cost"] == state.tokubetsu_pending_cost]
    if len(hits) != 1:
        raise ValueError("training offer does not match the confirmed master option")
    return hits[0]


def authorize(state, first, later, frame, deals):
    """Bind a newly ranked W17 choice to two independent views of this debit."""
    from gk.agent import produce as p

    state.training_authorization = None
    if later.ts <= first.ts or state.tokubetsu_customize_count >= p.TOKUBETSU_MAX_PER_VISIT:
        raise ValueError("stale or exhausted training confirmation")
    step = quoted_step(state)
    one, two = [verify(v, state, step, frame) for v in (first, later)]
    if not one or not two or any(abs(one.centre[i]-two.centre[i]) > two.box[i+2]/10 for i in (0,1)):
        raise ValueError("unverified training debit or effect")
    quote = p._rank_training(state.to_state_cfg(), state.tokubetsu_target_card,
                             p._training_steps(state.tokubetsu_target_card, state),
                             {"ranked": []}, max(deals, 128))
    if not quote or quote[0]["record"] != step["record"]:
        raise ValueError("training choice no longer leads")
    state.training_authorization = (later.ts, two.centre)


async def continue_review(run, state, first, deals):
    """A pending selection can open a debit review once, never repeat a payment."""
    proof, state.tokubetsu_pending_confirm = state.tokubetsu_pending_confirm, None
    if (not proof or proof[0] != "tap_customize_confirm" or not 0 < first.ts - proof[1] <= 30
            or state.p_points != proof[2]):
        return first
    later = await run.scene(lambda v: v.ts > first.ts, "verify selected training debit")
    try:
        authorize(state, first, later, await run.frame(), deals)
    except (KeyError, ValueError, TypeError):
        return first
    return later


async def plan(run, view, state, report):
    from gk.agent import produce as p

    authorization, state.training_authorization = state.training_authorization, None
    report.update(screen="consult", screen_info={"cues":[HEADER], "summary":HEADER}, planned_tap=None)
    if not authorization or authorization[0] != view.ts or not present(view):
        return p._training_wait(report, "fresh training receipt required")
    step = quoted_step(state)
    execute = verify(view, state, step, await run.frame())
    if not execute or execute.centre != authorization[1]:
        return p._training_wait(report, "training debit changed before submission")
    report["parsed"]["training"] = {"budget": state.p_points, "deck_size": len(state.deck)}
    report["recommendation"] = {"best": dict(kind="confirm_customize", target=state.tokubetsu_target_card,
        option=step["option_label"], variant=step["record"], cost=step["cost"],
        reason="verified training card, price, effect and balance"), "options":[]}
    report["planned_tap"] = {"label": execute.text, "point":list(execute.centre),
                              "reason":f"confirm verified training at {step['cost']}P"}
    return report

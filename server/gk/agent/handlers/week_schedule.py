from __future__ import annotations

from .base import HandlerContext


class WeekScheduleHandler:
    screen = "week_schedule"

    def plan(self, view, info, state, result: dict, ctx: HandlerContext) -> dict:
        from gk.agent import produce as p

        prev_week = state.week
        ws = p.parse_week_status(view, total_weeks=state.total_weeks, midterm_week=state.midterm_week)
        if ws.has_merged_option:
            state._week_hud_incomplete_streak = 0
            state.update_from_week(ws)
            result["parsed"] = ws.to_dict()
            result["recommendation"] = {
                "kind": "wait_activity",
                "action": "wait_schedule_ocr",
                "reason": "merged schedule OCR box; reread",
            }
            return result
        activity = p.activity_schedule.recognize(state, ws)
        if state.activity_selection and not activity:
            state.activity_selection = None
            if ws.week is None or ws.week <= prev_week:
                result["recommendation"] = {"kind": "wait_activity", "reason": "schedule changed, reread"}
                return result
        state.update_from_week(ws)
        if activity:
            result["parsed"] = ws.to_dict()
            p.activity_schedule.plan(state, ws, view, result, deals=ctx.deals)
            return result
        week_inferred = p._infer_missing_week_advance(view, state, ws)
        if week_inferred is not None:
            state.week = int(week_inferred["to_week"])
            state.weeks_remaining = max(0, state.total_weeks - state.week)
            state.weeks_to_exam = max(
                0,
                (state.midterm_week if state.week <= state.midterm_week else state.total_weeks) - state.week,
            )
            state.week_completed = None
            state.last_week_pick = None
            state.clear_week_confirm_pending()
            p.log.warning(
                "week_schedule OCR missed week digit; advancing tracked week %d -> %d "
                "(reason=%s, phase=%s, options=%s)",
                week_inferred["from_week"],
                week_inferred["to_week"],
                week_inferred["reason"],
                week_inferred["phase"] or "none",
                ",".join(week_inferred["visible_kinds"]),
            )
        joined_ws = " ".join(p._all_texts(view))
        if "明日は最終試験" in joined_ws:
            if state.total_weeks - 1 > state.week:
                state.week_completed = None
            state.week = max(prev_week, state.week, state.total_weeks - 1)
            state.weeks_remaining = max(0, state.total_weeks - state.week)
            state.weeks_to_exam = max(0, state.total_weeks - state.week)
        elif "明日は中間試験" in joined_ws:
            if state.midterm_week - 1 > state.week:
                state.week_completed = None
            state.week = max(prev_week, state.week, state.midterm_week - 1)
            state.weeks_remaining = max(0, state.total_weeks - state.week)
            if state.week <= state.midterm_week:
                state.weeks_to_exam = max(0, state.midterm_week - state.week)
        result["parsed"] = ws.to_dict()
        if week_inferred is not None:
            result["parsed"]["week_inferred"] = week_inferred
        if state.growth_reading:
            result["parsed"]["growth_reading"] = p.growth.validated(state.growth_reading, state.idol)
        kinds = {o.kind for o in ws.options}
        if state.difficulty == "legend" and state.total_weeks == 18 and (
            p.final_visit.VENUES.issubset(kinds)
            or (state.final_visit_pick and kinds != {"exam"})
            or (state.total_weeks - 1 in (prev_week, state.week) and (kinds & p.final_visit.VENUES or kinds <= {"rest"}))
            or (ws.week is None and kinds & p.final_visit.VENUES)
        ):
            p.final_visit.plan(view, state, ws, result, ctx.deals)
            return result
        if state.week_confirm_pending is not None:
            pending_week = state.week_confirm_pending.get("week")
            if ws.week is not None and pending_week is not None and ws.week != pending_week:
                state.clear_week_confirm_pending()
            else:
                has_select = p._schedule_badge(view) is not None or any(
                    o.kind != "exam" and o.el.state == "selected" for o in ws.options
                )
                pending_ts = state.week_confirm_pending.get("ts")
                elapsed = (
                    float(view.ts) - float(pending_ts)
                    if isinstance(pending_ts, (int, float)) and float(pending_ts) > 0 and float(view.ts) > 0
                    else None
                )
                rec_week, rec_count = state._week_confirm_recoveries
                week_key = ws.week if ws.week is not None else pending_week
                if rec_week != week_key:
                    rec_count = 0
                if has_select:
                    state._week_confirm_select_frames += 1
                else:
                    state._week_confirm_select_frames = 0
                if (
                    has_select
                    and elapsed is not None
                    and elapsed >= p._WEEK_CONFIRM_SELECT_RECOVERY_S
                    and state._week_confirm_select_frames >= p._WEEK_CONFIRM_SELECT_MIN_FRAMES
                    and rec_count < p._WEEK_CONFIRM_MAX_RECOVERIES
                ):
                    state.clear_week_confirm_pending(reset_recoveries=False)
                    state._week_confirm_recoveries = (week_key, rec_count + 1)
                else:
                    result["recommendation"] = {
                        "kind": "wait_activity",
                        "reason": "waiting for confirmed schedule action to open",
                    }
                    return result
        exam_opt = ws.exam_option()
        if exam_opt is not None:
            state.last_week_pick = None
            result["recommendation"] = {
                "kind": "exam",
                "label": exam_opt.label,
                "reason": f"mandatory exam ({exam_opt.label})",
            }
            result["planned_tap"] = {"label": exam_opt.label, "point": list(exam_opt.point), "reason": "enter exam"}
            return result
        # If a schedule tile is already highlighted (`SELECT`/`SELEC`/`SELECI`/`選択中` badge below
        # it or `state == "selected"`), confirm with 2nd tap without re-ranking against flickered stats.
        selec_el = p._schedule_badge(view)
        if selec_el is not None:
            selected = [o for o in ws.options if o.el.box[0] <= selec_el.centre[0] <= o.el.box[0] + o.el.box[2]
                        and o.el.centre[1] <= selec_el.centre[1]]
            if len(selected) == 1:
                if state.last_week_pick is not None and state.last_week_pick.get("week") == state.week:
                    state.note_rest(state.last_week_pick.get("kind"))
                else:
                    state.note_rest(selected[0].kind)
                state.last_week_pick = None
                result["recommendation"] = {"kind": "confirm_selected", "reason": "confirm already-selected schedule tile"}
                result["planned_tap"] = {"label": selected[0].label, "point": list(selected[0].point),
                                         "reason": "confirm schedule action (2nd tap)"}
            else:
                result["recommendation"] = {"kind": "locate_selected", "reason": "locate tile above SELECT"}
            return result
        selected_opt = next((o for o in ws.options if o.kind != "exam" and o.el.state == "selected"), None)
        if selected_opt is not None:
            state.note_rest(selected_opt.kind)
            state.last_week_pick = None
            result["recommendation"] = {
                "kind": "confirm_selected",
                "stat": selected_opt.stat,
                "label": selected_opt.label,
                "reason": f"confirm already-selected schedule tile ({selected_opt.label})",
                "action": selected_opt.to_pick_dict(),
            }
            result["planned_tap"] = {
                "label": selected_opt.label,
                "point": list(selected_opt.point),
                "reason": f"confirm schedule action ({selected_opt.label}, 2nd tap)",
            }
            return result
        # If tap 1 already picked a schedule tile on this same week, stabilize the 2nd confirmation
        # tap against minor stat OCR flicker or tile-label occlusion between tap 1 and tap 2.
        if (
            ctx.persist
            and state.last_week_pick is not None
            and state.last_week_pick.get("week") == state.week
        ):
            prev_kind = state.last_week_pick.get("kind")
            prev_stat = state.last_week_pick.get("stat")
            prev_label = p._clean(str(state.last_week_pick.get("label") or ""))
            matched_opt = next(
                (
                    o
                    for o in ws.options
                    if o.kind == prev_kind
                    and (
                        (prev_stat is not None and o.stat == prev_stat)
                        or (prev_stat is None and prev_label and p._clean(o.label) == prev_label)
                        or (prev_stat is None and not prev_label)
                    )
                ),
                None,
            )
            if matched_opt is not None:
                state.last_week_pick = None
                state.note_rest(matched_opt.kind)
                result["recommendation"] = {
                    "kind": "confirm_selected",
                    "stat": matched_opt.stat,
                    "label": matched_opt.label,
                    "reason": f"confirm previously selected schedule tile ({matched_opt.label})",
                    "action": matched_opt.to_pick_dict(),
                }
                result["planned_tap"] = {
                    "label": matched_opt.label,
                    "point": list(matched_opt.point),
                    "reason": f"confirm schedule action ({matched_opt.label}, 2nd tap)",
                }
                return result
            confirm_el, partial_badge, has_tooltip = p._week_pick_selection_evidence(view, ws, state.last_week_pick)
            if confirm_el is not None:
                state.last_week_pick = None
                state.note_rest(prev_kind)
                result["recommendation"] = {
                    "kind": "confirm_selected",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "reason": f"confirm occluded selected schedule tile ({prev_label or prev_kind})",
                }
                result["planned_tap"] = {
                    "label": confirm_el.text,
                    "point": list(confirm_el.centre),
                    "reason": f"confirm schedule action ({prev_label or prev_kind}, 2nd tap)",
                }
                return result
            waits = int(state.last_week_pick.get("waits") or 0)
            if partial_badge is not None and waits < 3:
                state.last_week_pick["waits"] = waits + 1
                result["recommendation"] = {
                    "kind": "locate_selected",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "reason": f"locate tile above SELECT ({prev_label or prev_kind})",
                }
                return result
            if waits < 3:
                state.last_week_pick["waits"] = waits + 1
                result["recommendation"] = {
                    "kind": "wait_week_confirm",
                    "stat": prev_stat,
                    "label": prev_label or prev_kind,
                    "waits": waits + 1,
                    "reason": (
                        "selected schedule tile label occluded; waiting for confirmation anchor"
                        if has_tooltip
                        else "waiting for previous week_schedule selection confirmation"
                    ),
                }
                return result
            state.last_week_pick = None
        pick_opts = ws.to_pick_options()
        if pick_opts:
            rec = None
            if state.terminal_version and kinds <= p._TERMINAL_WEEK_KINDS:
                from gk.agent import terminal
                options = self._legal_options(ws, state)
                if p.growth.incomplete_schedule_hud(view, state, ws):
                    state._week_hud_incomplete_streak += 1
                    fallback = p._week_hud_fallback_info(state, ws, options, v=view)
                    if fallback is None:
                        result["recommendation"] = {"kind": "wait_activity", "reason": "incomplete week_schedule HUD"}
                        return result
                    if fallback["mode"] == "tracked_stamina":
                        ws.stamina = state.stamina
                        ws.max_stamina = state.max_stamina
                        result["parsed"]["stamina"] = state.stamina
                        result["parsed"]["max_stamina"] = state.max_stamina
                    p.log.warning(
                        "week_schedule HUD incomplete after %d retries "
                        "(mode=%s, week=%s->%d, stamina=%s/%s, missing_stats=%s); falling back to tracked HUD state (stats=%s)",
                        fallback["retries"],
                        fallback["mode"],
                        ws.week,
                        state.week,
                        ws.stamina,
                        ws.max_stamina,
                        ",".join(fallback["missing_stats"]) or "none",
                        state.stats,
                    )
                    result["parsed"]["hud_fallback"] = fallback
                    state._week_hud_incomplete_streak = 0
                else:
                    state._week_hud_incomplete_streak = 0
                try:
                    if len(options) == 1 and state.run_mode != "farm":
                        sole = options[0]
                        sole_choice = terminal._activity_choice(sole)
                        sole_score = p.produce_pick.WeekActionScore(
                            sole,
                            sole["kind"],
                            sole.get("stat"),
                            bool(sole.get("sp", False)),
                            0.0,
                            "sole legal schedule action (skipped terminal MC)",
                        )
                        rec = p.produce_pick.WeekRecommendation(
                            sole,
                            sole_score.kind,
                            sole_score.stat,
                            sole_score.score,
                            sole_score.reason,
                            (sole_score,),
                        )
                        result["parsed"]["terminal"] = {
                            "skipped": True,
                            "reason": "sole_legal_option",
                            "choices": [sole_choice],
                            "best_index": 0,
                            "ranked": [{"index": 0, "mean_grade": 0.0, "seeds_evaluated": 0}],
                        }
                    else:
                        rec, result["parsed"]["terminal"] = terminal.activity(state, options, ctx.deals)
                except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
                    result["recommendation"] = {"kind": "wait_activity", "reason": str(exc)}
                    return result
            if rec is None:
                rec = p.produce_pick.recommend_week_action(
                    ws.to_status_dict(state),
                    pick_opts,
                )
            self._selection(state, rec, result, ctx.persist)
        return result

    @staticmethod
    def _legal_options(ws, state):
        from gk.agent import produce as p

        options = [o.to_pick_dict() for o in ws.options if o.el.state not in ("dim", "disabled")
                   and (o.kind != "rest" or state.rests_left() > 0)]
        if (
            any(o["kind"] == "rest" for o in options)
            and any(o["kind"] in ("consult", "special_guidance") for o in options)
            and p.final_visit.is_noop_pre_exam_rest(
                state,
                week=ws.week if ws.week is not None else state.week,
                stamina=ws.stamina if ws.stamina is not None else state.stamina,
                max_stamina=ws.max_stamina if ws.max_stamina is not None else state.max_stamina,
            )
        ):
            options = [o for o in options if o["kind"] != "rest"]
        return options

    @staticmethod
    def _selection(state, rec, result, persist):
        from gk.agent import produce as p

        result["recommendation"] = {
            "kind": rec.kind,
            "stat": rec.stat,
            "score": rec.score,
            "reason": rec.reason,
            "action": rec.action,
            "ranked": [
                {"kind": s.kind, "stat": s.stat, "sp": s.sp, "score": s.score, "reason": s.reason}
                for s in rec.ranked
            ],
        }
        if isinstance(rec.action, p.Mapping) and rec.action.get("point"):
            lbl = str(rec.action.get("label") or rec.kind)
            pt = list(rec.action["point"])
            if persist:
                box = rec.action.get("box")
                state.last_week_pick = {
                    "week": state.week,
                    "kind": rec.kind,
                    "stat": rec.stat,
                    "label": lbl,
                    "point": pt,
                    **({"box": list(box)} if isinstance(box, (list, tuple)) and len(box) == 4 else {}),
                    "waits": 0,
                }
            result["planned_tap"] = {
                "label": lbl,
                "point": pt,
                "reason": rec.reason,
            }

    async def reread(self, r, view, state, why):
        from gk.agent import produce as p

        updated = await p._reread_week_banner(r, view, state)
        updated = await p._reread_week_stamina(r, updated)
        return await p._reread_week_p_points(r, updated, state=state)

    def fallback(self, rung, view, info, state, why):
        from gk.agent import produce as p
        from gk.agent.recovery import Rung
        from .base import empty_report

        ws = p.parse_week_status(view, total_weeks=state.total_weeks, midterm_week=state.midterm_week)
        if (ws.has_merged_option or ws.week not in (None, state.week) or ws.exam_option()
                or state.week_confirm_pending or state.final_visit_pick or state.stats_suspect
                or state.week >= state.total_weeks - 1 or not ws.options):
            return None
        options = self._legal_options(ws, state)
        if rung == Rung.TRACKED:
            return bool(p._week_hud_fallback_info(state, ws, options, v=view))
        if rung == Rung.REENTER:
            if state.last_week_pick and not p._schedule_badge(view) and not p._schedule_tooltip(view):
                state.last_week_pick = None
                return True
            return None
        if (rung != Rung.SAFE_DEFAULT or state.last_week_pick or state.activity_selection
                or p._schedule_badge(view) or p._schedule_tooltip(view)
                or any(o.el.state == "selected" for o in ws.options)):
            return None
        spec = p._week_schedule_spec(state.week)
        if not spec or not p._week_options_match_spec(options, spec):
            return None
        missing = [k for k in ("week", "stamina", "max_stamina", "p_points") if getattr(ws, k) is None]
        missing.extend(k for k, value in ws.stats.items() if value is None)
        if missing and not p._week_hud_fallback_info(state, ws, options, v=view):
            return None
        result = empty_report(info)
        result["parsed"] = ws.to_dict()
        choice = p.produce_pick.recommend_week_action(ws.to_status_dict(state), options)
        self._selection(state, choice, result, True)
        result["recommendation"]["estimated"] = missing
        return result

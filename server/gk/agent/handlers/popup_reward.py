from __future__ import annotations

import re

from .base import HandlerContext

_PASSIVE_TRIGGER_COUNT_RE = re.compile(r"^\d+回発動済み$")


def _has_actionable_primary_button(view) -> bool:
    """True when `view` has a primary button other than a passive P-item `N回発動済み` badge."""
    from gk.agent import produce as p

    return any(
        e.state == "primary" and not _PASSIVE_TRIGGER_COUNT_RE.fullmatch(p._clean(e.text))
        for e in view.all("button")
    )


def _is_class_header_label(text: str) -> bool:
    """True for the top-left `授業` header pill, allowing 1-2 trailing OCR icon-glyph tokens."""
    from gk.agent import produce as p

    if p._clean(text) == "授業":
        return True
    parts = (text or "").strip().split()
    if len(parts) < 2 or p._clean(parts[0]) != "授業":
        return False
    tail = p._clean("".join(parts[1:]))
    if not (1 <= len(tail) <= 2) or any("\u3040" <= ch <= "\u30ff" for ch in tail):
        return False
    cjk_count = sum("\u4e00" <= ch <= "\u9fff" for ch in tail)
    return len(tail) == 1 or cjk_count <= 1


def _has_class_header_button(view, tile) -> bool:
    """True when a top-left `授業` HUD pill sits above/left of `tile` and aligns with `審査基準`."""
    from gk.agent import produce as p

    criteria = [
        e for e in view.all("button")
        if "審査基準" in p.ocr_norm.fold_jp_ocr(e.text)
    ]
    for e in view.all("button"):
        if e.state in ("primary", "dim", "disabled") or not _is_class_header_label(e.text):
            continue
        if not (e.box[1] + e.box[3] < tile.box[1] and e.centre[0] < tile.box[0]):
            continue
        if criteria and not any(
            e.box[0] + e.box[2] < c.box[0]
            and abs(e.centre[1] - c.centre[1]) <= max(e.box[3], c.box[3]) / 2
            for c in criteria
        ):
            continue
        return True
    return False


class PopupRewardHandler:
    screen = "popup_reward"

    def plan(self, view, info, state, result: dict, ctx: HandlerContext) -> dict:
        from gk.agent import produce as p

        if "victory_live_start" in info.cues:
            tap_start_el = p._find_tap_to_start_el(view)
            if tap_start_el is not None:
                result["recommendation"] = {
                    "action": "start_victory_live",
                    "cues": list(info.cues),
                }
                result["planned_tap"] = {
                    "label": tap_start_el.text.strip() or "TAP TO START",
                    "point": list(tap_start_el.centre),
                    "reason": "start victory live MV (TAP TO START)",
                }
            else:
                result["recommendation"] = {
                    "action": "wait_reward_transition",
                    "cues": list(info.cues),
                    "reason": "waiting for victory live TAP TO START",
                }
                result["planned_tap"] = None
            return result
        cue = info.cues[0] if info.cues else "popup"
        is_supply_gift = cue in p._SUPPLY_GIFT_CUES
        def _centered_class_card_pair(tile: p.El, *, require_tile_text: bool) -> tuple[str, p.El] | None:
            tile_base = p._clean(tile.text).removesuffix("+")
            if require_tile_text and not tile_base:
                return None
            below = sorted(
                (
                    e for e in view.elements
                    if (e.kind == "text" or (e.kind == "button" and e.state == "secondary"))
                    and e.centre[1] > tile.centre[1]
                    and abs(e.centre[0] - tile.centre[0]) <= tile.box[2] / 2
                ),
                key=lambda e: e.centre[1],
            )
            matches: list[tuple[str, p.El]] = []
            for i, upper in enumerate(below):
                cand = p.resolve.rules_canonical("card", upper.text)
                if cand is None or (tile_base and cand.removesuffix("+") != tile_base):
                    continue
                lowers = [
                    lower for lower in below[i + 1:]
                    if lower.centre[1] > upper.centre[1]
                    and (
                        p._resolve_card_from_banner_text(lower.text) == cand
                        or p._matches_banner_title(lower.text, cand)
                    )
                ]
                if len(lowers) == 1:
                    matches.append((cand, lowers[0]))
            if len(matches) == 1:
                return matches[0]
            return None

        # A passive acquisition trigger may be reported as a gift target even when
        # the card reveal supplies the only cue. It is evidence, never the card title.
        has_card_announcement = p._has_card_action_announcement(view)
        trigger_target = info.supply_gift_target is not None and "獲得時" in p._clean(info.supply_gift_target.text)
        acquisition_trigger = trigger_target or any("獲得時" in p._clean(c) for c in info.cues)

        def _class_card_receipt_match() -> tuple[str | None, list[p.El], bool] | None:
            if has_card_announcement:
                return None
            if "class_card_receipt" in info.cues:
                name = info.acquired_card
                tiles = [e for e in view.all("tile") if e.tile_class == "card"]
                if name is None and len(tiles) == 1 and not view.dialog and not p._is_blocked_reward_view(view):
                    if (pair := _centered_class_card_pair(tiles[0], require_tile_text=False)) is not None:
                        return (pair[0], [pair[1]], True)
                titles = [
                    e for e in view.elements
                    if (e.kind == "text" or (e.kind == "button" and e.state == "secondary"))
                    and p._clean(e.text) == name
                    and (not tiles or (
                        e.centre[1] > tiles[0].centre[1]
                        and abs(e.centre[0] - tiles[0].centre[0]) <= tiles[0].box[2] / 2
                    ))
                ]
                if len(titles) == 2 and titles[0].centre[1] != titles[1].centre[1]:
                    titles = [max(titles, key=lambda e: e.centre[1])]
                return (name, titles, True)
            tiles = [e for e in view.all("tile") if e.tile_class == "card"]
            if (
                len(tiles) == 1
                and ("pitem_popup" in info.cues or acquisition_trigger)
                and info.acquired_item is None
                and not view.dialog
                and not _has_actionable_primary_button(view)
                and (
                    _has_class_header_button(view, tiles[0])
                    or acquisition_trigger
                )
                and (
                    any("授業終" in p._clean(e.text) for e in view.elements)
                    or any("獲得時" in p._clean(e.text) for e in view.elements)
                )
                and not p._is_blocked_reward_view(view)
                and not any(
                    tok in p._clean(e.text)
                    for e in view.elements
                    for tok in (
                        "強化するスキルカード", "削除するスキルカード", "チェンジするスキルカード",
                        "残りター", "残ター", "早送り", "スキップ", "オート",
                        "定期公演", "相談を終了", "閉じる", "残す",
                    )
                )
                and not any(
                    p._clean(e.text) in (
                        "獲得", "獲得する", "強化", "強化する",
                        "削除", "削除する", "チェンジ", "チェンジする", "手札", "山札",
                    )
                    for e in view.elements
                )
            ):
                if (pair := _centered_class_card_pair(tiles[0], require_tile_text=True)) is not None:
                    return (pair[0], [pair[1]], trigger_target)
            return None

        if (class_match := _class_card_receipt_match()) is not None:
            name, titles, explicit_cue = class_match
            prior = p._last_reward_input(state) or {}
            pick = prior.get("recommendation") or {}
            before = prior.get("offer_deck")
            if (name and len(titles) == 1 and pick.get("action") == "confirm_card" and pick.get("pick") == name
                    and before and state.deck.count(name) == before.count(name) + 1
                    and prior.get("ts") and view.ts > prior["ts"]):
                result["recommendation"] = {"action": "dismiss_popup", "receipt_only": True, "acquired_card": name}
                result["planned_tap"] = {"label": titles[0].text, "point": list(titles[0].centre),
                                         "reason": "advance confirmed class card receipt"}
                return result
            if explicit_cue:
                return result
        if trigger_target and "card_popup" in info.cues and not has_card_announcement:
            # Never fall through to the gift banner when title evidence is incomplete.
            return result
        has_change_announcement = any(
            p._CARD_CHANGE_TO_RE.search(p._clean(c)) for c in info.cues
        ) or any(p._is_card_change_announcement(t) for t in p._announcement_texts(view)) or (
            bool(state.pending_change)
            and any(
                p._CARD_CHANGE_TO_RE.search(t)
                and not any(tok in t for tok in ("を選択して", "異なる", "チェンジ時", "チェジ時", "チエンジ時"))
                for t in p._announcement_texts(view)
            )
        )
        if has_change_announcement:
            from gk.agent import card_change
            evidence = card_change.receipt(state, view) if state.pending_change else card_change.passive_receipt(state, view)
            if evidence:
                line, result["recommendation"] = evidence
                if line is not None:
                    result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                             "reason": "advance verified card replacement"}
                return result
            if state.pending_change:
                result["recommendation"] = {"action": "wait_change", "reason": "change receipt incomplete"}
                return result
        elif state.pending_change and "card_popup" in info.cues:
            from gk.agent import card_change
            if card_change.pending_receipt_source(state, view) is not None:
                result["recommendation"] = {"action": "wait_change", "reason": "waiting for card change reveal"}
                return result
        if (
            not has_card_announcement
            and not has_change_announcement
            and p._is_consult_receipt_screen(view, info)
            and (consult_res := p._consult_purchase_receipt_result(view, state, result)) is not None
        ):
            return consult_res
        if "メモリー効果" in info.cues and not view.dialog:
            headers = [e for e in view.elements if p._clean(e.text) == "メモリー効果"]
            if len(headers) == 1:
                header = headers[0]
                header_bottom = header.box[1] + header.box[3]
                cards = [
                    e for e in view.all("tile")
                    if e.tile_class == "card"
                    and e.box[1] >= header_bottom
                    and not p._is_memory_header_thumbnail(e, header)
                ]
            else:
                cards = []
            if len(headers) == len(cards) == 1 and headers[0].centre[1] < cards[0].centre[1]:
                card_tile = cards[0]
                base = p.resolve.card_key(card_tile.text).removesuffix("+")
                card_top = card_tile.box[1]
                card_band_bottom = card_tile.box[1] + card_tile.box[3] + 0.10
                band_titles = [
                    name
                    for e in view.elements
                    if e.kind in ("text", "button")
                    and card_top <= e.centre[1] <= card_band_bottom
                    and (name := p._canonical_memory_card_name(e.text))
                ]
                if base:
                    titles = {
                        name
                        for e in view.elements
                        if e.kind in ("text", "button")
                        and (name := p._canonical_memory_card_name(e.text))
                        and name.removesuffix("+") == base
                    }
                    if not titles:
                        unique_band = set(band_titles)
                        low_tile_conf = (
                            card_tile.score is not None and card_tile.score < p._MEMORY_TILE_LOW_CONF
                        )
                        if len(unique_band) == 1 and (len(band_titles) >= 2 or low_tile_conf):
                            titles = unique_band
                else:
                    titles = set(band_titles)
                if len(titles) == 1 and not any(p._clean(e.text) in ("決定", "選択", "キャンセル")
                                                for e in view.all("button")):
                    name = titles.pop()
                    seen = any(ev.get("week") == state.week and (ev.get("recommendation") or {}).get(
                        "memory_card") == name for ev in [*state.prior_history, *state.history])
                    if ctx.persist and not seen:
                        state.add_card(name)
                    result["parsed"]["acquired_card"] = name
                    result["recommendation"] = {"action": "dismiss_popup", "cues": list(info.cues), "memory_card": name}
                    result["planned_tap"] = {"label": headers[0].text, "point": list(headers[0].centre),
                                             "reason": "advance verified memory effect"}
                    return result
        pitem_name = info.acquired_item if "pitem_popup" in info.cues else None
        if pitem_name:
            if ctx.persist:
                state.add_item(pitem_name)
            result["parsed"]["item"] = pitem_name
        elif "pitem_popup" in info.cues and ctx.persist:
            state.battle_items_verified = False

        def _is_buy_card_receipt(name: str) -> bool:
            key = p.resolve.card_key(name)
            for ev in reversed([*state.prior_history, *state.history]):
                if ev.get("week") != state.week or ev.get("dry_run"):
                    return False
                if ev.get("planned_tap"):
                    best_c = (ev.get("recommendation") or {}).get("best") or {}
                    return (
                        ev.get("screen") == "consult"
                        and best_c.get("kind") == "confirm_exchange"
                        and best_c.get("item_kind") == "buy_card"
                        and p.resolve.card_key(str(best_c.get("target") or "")) == key
                        and state._deck_index(name) is not None
                    )
                if ev.get("screen") == "popup_reward":
                    ev_rec = ev.get("recommendation") or {}
                    if ev_rec.get("action") == "wait_reward_transition":
                        continue
                if ev.get("screen") == "consult":
                    ev_rec = ev.get("recommendation") or {}
                    if ev_rec.get("action") == "wait_shop_transition":
                        continue
                if ev.get("screen") not in ("popup_reward", "event_choice", "unknown"):
                    return False
            return False

        def _is_card_change_receipt(name: str) -> bool:
            key = p.resolve.card_key(name)
            for ev in reversed([*state.prior_history, *state.history]):
                if ev.get("week") != state.week or ev.get("dry_run"):
                    return False
                if ev.get("planned_tap"):
                    ev_rec = ev.get("recommendation") or {}
                    return (
                        ev.get("screen") == "popup_reward"
                        and ev_rec.get("action") == "dismiss_popup"
                        and p.resolve.card_key(str(ev_rec.get("replacement") or "")) == key
                        and state._deck_index(name) is not None
                    )
                if ev.get("screen") == "popup_reward":
                    ev_rec = ev.get("recommendation") or {}
                    if ev_rec.get("action") == "wait_reward_transition":
                        continue
                if ev.get("screen") not in ("popup_reward", "unknown"):
                    return False
            return False

        def _is_prompted_card_receipt(name: str) -> bool:
            if (
                p.legend_reward.is_receipt(state, name)
                or _is_buy_card_receipt(name)
                or _is_card_change_receipt(name)
            ):
                return True
            prior = p._last_reward_input(state) or {}
            rec = prior.get("recommendation") or {}
            if (
                prior.get("screen") == "card_pick"
                and rec.get("action") == "confirm_card"
                and p.resolve.card_key(str(rec.get("pick") or "")) == p.resolve.card_key(name)
                and state._deck_index(name) is not None
            ):
                return True
            return (
                prior.get("screen") == "popup_reward"
                and rec.get("action") == "dismiss_popup"
                and p.resolve.card_key(str((prior.get("planned_tap") or {}).get("label") or ""))
                == p.resolve.card_key(name)
                and not rec.get("acquired_card")
            )

        card_popup_name = info.acquired_card if "card_popup" in info.cues else None
        if (
            card_popup_name is None
            and pitem_name is None
            and "pitem_popup" in info.cues
            and not view.dialog
            and not p._is_blocked_reward_view(view)
            and (shadowed := p._single_card_popup_match(view, result)) is not None
        ):
            shadowed_name = shadowed[1]
            if not (
                _is_prompted_card_receipt(shadowed_name)
                and not p.legend_reward.is_receipt(state, shadowed_name)
                and not _is_buy_card_receipt(shadowed_name)
            ):
                card_popup_name = shadowed_name
        if card_popup_name:
            last = (p._last_reward_input(state) or {}).get("recommendation") or {}
            if last.get("action") == "dismiss_popup" and last.get("acquired_card") == card_popup_name:
                result["recommendation"] = {"action": "wait_reward_transition"}
                return result
            result["parsed"]["acquired_card"] = card_popup_name

        def _apply_card_popup_grant() -> None:
            if (
                not card_popup_name
                or not ctx.persist
                or _is_prompted_card_receipt(card_popup_name)
            ):
                return
            key = p.resolve.card_key(card_popup_name)
            if (
                state._last_passive_acquire is not None
                and state._last_passive_acquire[:2] == (state.week, key)
                and float(view.ts) >= state._last_passive_acquire[2]
            ):
                return
            # The Rust screen catalogue recognizes some trouble titles outside the rule DB.
            # Preserve an explicit one-use receipt rather than guessing a similar named card.
            lines = {p._clean(e.text).lstrip("・") for e in view.elements if e.kind in ("button", "text")}
            if (not p.resolve.rules_canonical("card", card_popup_name) and p._clean(card_popup_name) in lines
                    and "使用時、消去" in lines):
                state.deck.append(card_popup_name)
                state.note_card_acquired(card_popup_name)
            else:
                state.add_card(card_popup_name)
            state._last_passive_acquire = (state.week, key, float(view.ts))

        tap_next_el = None if is_supply_gift else p._find_tap_to_next_el(view)
        is_post_produce_or_judgement = (
            "判定" in info.cues
            or any(c in p._POST_PRODUCE_BANNER_MARKERS for c in info.cues)
            or any(p._is_tap_to_next_text(c) for c in info.cues)
        )
        def _earned_upgrade_name(raw: str) -> str | None:
            raw = (raw or "").strip("「」")
            canon = p.resolve.rules_canonical("card", raw)
            if canon:
                return canon
            if not ctx.persist or not raw:
                return None
            # Single-vowel OCR drops (e.g. パフォマンス vs パフォーマンス, トークタイ vs トークタイム)
            # can miss exact lookup; recover against unambiguous un-upgraded deck cards.
            from difflib import SequenceMatcher

            db = p.rulelang.card_db()
            bases = {c for c in state.deck if not c.endswith("+") and f"{c}+" in db}
            screen_titles = {p._clean(e.text) for e in view.elements if e.kind in ("text", "button")}
            clean_raw = p._clean(raw)

            def _sim(c: str) -> float:
                return SequenceMatcher(None, clean_raw, p._clean(c)).ratio()

            hits = [c for c in bases if _sim(c) >= 0.85 and p._clean(f"{c}+") in screen_titles]
            if len(hits) == 1:
                return hits[0]
            ranked = sorted(((_sim(c), c) for c in bases), reverse=True)
            if len(ranked) == 1 and ranked[0][0] >= 0.85:
                return ranked[0][1]
            if len(ranked) >= 2 and ranked[0][0] >= 0.85 and ranked[0][0] - ranked[1][0] >= 0.15:
                return ranked[0][1]
            return None

        def _upgrade_already_applied(name: str) -> bool:
            key = p.resolve.card_key(name)
            if state._last_passive_upgrade is not None:
                w, k, prev_ts = state._last_passive_upgrade
                if w == state.week and k == key and float(view.ts) >= prev_ts:
                    return True
            for ev in reversed([*state.prior_history, *state.history]):
                if ev.get("week") != state.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    p.resolve.card_key(str(rec.get("earned_upgrade") or "")) == key
                    or p.resolve.card_key(str(rec.get("upgrade_receipt") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    return (
                        rec.get("action") in ("pay_upgrade", "confirm_upgrade")
                        and p.resolve.card_key(str(rec.get("upgrade") or "")) == key
                    )
            return False

        def _delete_already_applied(name: str) -> bool:
            key = p.resolve.card_key(name)
            if state._last_passive_delete is not None:
                w, k, prev_ts = state._last_passive_delete
                if w == state.week and k == key and float(view.ts) >= prev_ts:
                    return True
            for ev in reversed([*state.prior_history, *state.history]):
                if ev.get("week") != state.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    p.resolve.card_key(str(rec.get("earned_delete") or "")) == key
                    or p.resolve.card_key(str(rec.get("delete_receipt") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    if (
                        ev.get("screen") == "setup_modal"
                        and rec.get("modal") == "スキルカード削除確認"
                        and p.resolve.card_key(str(rec.get("delete") or "")) == key
                    ) or (
                        rec.get("action") in ("confirm_delete", "confirm_delete_payment")
                        and p.resolve.card_key(str(rec.get("delete") or "")) == key
                    ):
                        return True
                    return False
            return False

        def _acquire_already_applied(name: str) -> bool:
            key = p.resolve.card_key(name)
            if state._last_passive_acquire is not None:
                w, k, prev_ts = state._last_passive_acquire
                if w == state.week and k == key and float(view.ts) >= prev_ts:
                    return True
            if _is_prompted_card_receipt(name):
                return True
            for ev in reversed([*state.prior_history, *state.history]):
                if ev.get("week") != state.week or ev.get("dry_run"):
                    break
                rec = ev.get("recommendation") or {}
                if ev.get("screen") == "popup_reward" and (
                    p.resolve.card_key(str(rec.get("earned_acquire") or "")) == key
                    or p.resolve.card_key(str(rec.get("acquire_receipt") or "")) == key
                    or p.resolve.card_key(str(rec.get("acquired_card") or "")) == key
                ):
                    return True
                if ev.get("planned_tap"):
                    best_c = rec.get("best") or {}
                    return bool(
                        (rec.get("action") == "receive_legend"
                         and p.resolve.card_key(str(rec.get("pick") or "")) == key)
                        or (best_c.get("kind") == "confirm_exchange"
                            and best_c.get("item_kind") == "buy_card"
                            and p.resolve.card_key(str(best_c.get("target") or "")) == key)
                    )
            return False

        def _extract_announced(pattern: p.re.Pattern[str]) -> list[str]:
            direct = [
                m.group(1).strip("「」")
                for el in view.elements
                if el.kind in ("text", "button")
                and (m := pattern.fullmatch(p._clean(el.text)))
            ]
            if direct:
                return direct
            els = sorted(
                (e for e in view.elements if e.kind in ("text", "button") and p._clean(e.text)),
                key=lambda e: (e.centre[1], e.centre[0]),
            )
            return [
                m.group(1).strip("「」")
                for a, b in zip(els, els[1:])
                if abs(b.centre[1] - a.centre[1]) <= 0.06
                and abs(b.box[0] - a.box[0]) <= 0.12
                and (m := pattern.fullmatch(p._clean(a.text) + p._clean(b.text)))
            ]

        rec_popup: dict[str, Any] = {"action": "dismiss_popup", "cues": list(info.cues)}
        reward_blocked = p._is_blocked_reward_view(view)
        earned = [_earned_upgrade_name(raw) for raw in _extract_announced(p._CARD_UPGRADE_ANNOUNCE_RE)]
        if ctx.persist and len(earned) == 1 and earned[0] and not view.dialog and not reward_blocked:
            name = earned[0]
            rec_popup["upgrade_receipt"] = name
            # A paid/confirmed upgrade or earlier popup frame already changed the deck;
            # guard before applying to a copy (supports 2-copy cards like `ステップの基本`).
            if (
                state.deck.count(name) >= 1
                and not name.endswith("+")
                and not _upgrade_already_applied(name)
                and state.upgrade_card(name)
            ):
                rec_popup["earned_upgrade"] = name
                state._last_passive_upgrade = (state.week, p.resolve.card_key(name), float(view.ts))

        def _resolve_announced_card(raw: str) -> str | None:
            return p.resolve.rules_canonical("card", raw) or (
                p.resolve.rules_canonical("card", raw.replace("一", "ー")) if "一" in raw else None
            )

        deleted = [_resolve_announced_card(raw) for raw in _extract_announced(p._CARD_DELETE_ANNOUNCE_RE)]
        if ctx.persist and len(deleted) == 1 and deleted[0] and not view.dialog and not reward_blocked:
            del_name = deleted[0]
            rec_popup["delete_receipt"] = del_name
            if (
                state._deck_index(del_name) is not None
                and not _delete_already_applied(del_name)
                and state.delete_card(del_name)
            ):
                rec_popup["earned_delete"] = del_name
                state._last_passive_delete = (state.week, p.resolve.card_key(del_name), float(view.ts))

        acquired_raws = _extract_announced(p._CARD_ACQUIRE_ANNOUNCE_RE)
        if ctx.persist and len(acquired_raws) == 1 and not view.dialog and not reward_blocked:
            acq_raw = acquired_raws[0]
            acq_item = p.resolve.rules_canonical("item", acq_raw)
            if acq_item and pitem_name is None:
                state.add_item(acq_item)
                pitem_name = acq_item
                result["parsed"]["item"] = acq_item
            elif not acq_item and card_popup_name is None:
                acq_card = p.resolve.rules_canonical("card", acq_raw)
                if acq_card:
                    rec_popup["acquire_receipt"] = acq_card
                    if not _acquire_already_applied(acq_card):
                        state.add_card(acq_card)
                        rec_popup["earned_acquire"] = acq_card
                        rec_popup["acquired_card"] = acq_card
                        result["parsed"]["acquired_card"] = acq_card
                        state._last_passive_acquire = (state.week, p.resolve.card_key(acq_card), float(view.ts))
        if pitem_name:
            rec_popup["item"] = pitem_name
        if card_popup_name:
            rec_popup["acquired_card"] = card_popup_name
            if _is_prompted_card_receipt(card_popup_name):
                rec_popup["receipt_only"] = True
        result["recommendation"] = rec_popup
        def _is_passive_toast_thumbnail(t: p.El) -> bool:
            if p._clean(t.text):
                return False
            cx, cy = t.centre
            return any(
                e.kind == "button"
                and "時、" in p._clean(e.text)
                and e.box[0] <= cx <= e.box[0] + e.box[2]
                and e.box[1] <= cy <= e.box[1] + e.box[3]
                and t.box[2] < e.box[2]
                and t.box[3] < e.box[3]
                for e in view.elements
            )

        non_toast_tiles = [t for t in p._popup_tiles(view) if not _is_passive_toast_thumbnail(t)]
        is_passive_trigger_gift = (
            trigger_target and pitem_name is None and card_popup_name is None and not non_toast_tiles
        )
        is_passive_trigger_toast = (
            ("pitem_popup" in info.cues or acquisition_trigger)
            and pitem_name is None
            and card_popup_name is None
            and tap_next_el is None
            and not view.dialog
            and not non_toast_tiles
            and not p._is_blocked_reward_view(view)
            and not _has_actionable_primary_button(view)
            and not any(p._has_passive_word(e.text) for e in view.elements if e.kind in ("text", "button"))
            and not any(p._has_passive_word(t) for t in p._announcement_texts(view))
        )
        if is_supply_gift:
            gift_el = info.supply_gift_target
            if gift_el is not None and gift_el.centre[1] >= 0.15 and not is_passive_trigger_gift:
                result["planned_tap"] = {
                    "label": gift_el.text.strip() or cue,
                    "point": list(gift_el.centre),
                    "reason": f"open {cue} gift/reward",
                }
                _apply_card_popup_grant()
                return result
            # The title alone does not locate a gift box.
            if not is_passive_trigger_toast:
                return result
        if (
            info.supply_gift_target is not None
            and info.supply_gift_target.centre[1] >= 0.15
            and not trigger_target  # 獲得時 describes an effect. Use the verified title below.
        ):
            gift_el = info.supply_gift_target
            result["planned_tap"] = {
                "label": gift_el.text.strip() or cue,
                "point": list(gift_el.centre),
                "reason": f"open {cue} reward banner",
            }
            _apply_card_popup_grant()
            return result
        if tap_next_el is not None:
            result["planned_tap"] = {
                "label": tap_next_el.text.strip() or "TAPで次へ",
                "point": list(tap_next_el.centre),
                "reason": f"advance popup ({cue})",
            }
            _apply_card_popup_grant()
            return result
        if "stat_gain" in info.cues:
            p._apply_observed_stat_gain(state, view)
            lines = [e for e in view.elements if e.kind in ("button", "text") and "上昇した" in p._clean(e.text)]
            if lines:
                line = sorted(lines, key=lambda e: e.centre[1])[len(lines) // 2]
                result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                         "reason": "dismiss observed stat gain banner"}
            return result
        if is_post_produce_or_judgement:
            banner_btn_words = ("次へ", "閉じる", "OK", "完了", "終了")
            bottom_btns = [
                e for e in view.elements
                if e.kind == "button" and e.state != "dim" and e.centre[1] >= 0.70
            ]
            banner_btn = next(
                (e for w in banner_btn_words for e in bottom_btns if p._clean(e.text) == p._clean(w)),
                None,
            )
            if banner_btn is None:
                banner_btn = p._find_any(view, banner_btn_words, ("button",))
            if banner_btn is not None:
                result["planned_tap"] = {
                    "label": banner_btn.text,
                    "point": list(banner_btn.centre),
                    "reason": f"advance post-produce banner ({cue})",
                }
                _apply_card_popup_grant()
                return result
        line = p._reward_line(view, result)
        if line is not None:
            result["planned_tap"] = {"label": line.text, "point": list(line.centre),
                                     "reason": f"dismiss reward popup ({cue})"}
            _apply_card_popup_grant()
            return result
        is_lesson_end_stat_toast = (
            pitem_name is None
            and card_popup_name is None
            and tap_next_el is None
            and not view.dialog
            and not p._is_blocked_reward_view(view)
            and any(p._clean(e.text) == "獲得アイテム" for e in view.elements if e.kind in ("text", "button"))
            and any(
                ("レッスン終了時" in p._clean(e.text) or "試験終了時" in p._clean(e.text))
                and ("上昇" in p._clean(e.text) or "回復" in p._clean(e.text))
                for e in view.elements
                if e.kind in ("text", "button")
            )
            and not any(
                e.state == "primary" and e.centre[1] >= 0.70
                for e in view.all("button")
            )
        )
        if is_passive_trigger_toast or is_lesson_end_stat_toast:
            result["recommendation"] = {
                "action": "wait_reward_transition",
                "cues": list(info.cues),
                "reason": (
                    "passive P-item trigger toast"
                    if is_passive_trigger_toast
                    else "end-of-lesson support stat-up banner"
                ),
            }
            result["planned_tap"] = None
        return result

    async def reread(self, r, view, state, why):
        from gk.agent import produce as p

        # Only replace a partial passive prompt with a verified full reading.
        reader = getattr(getattr(r, "service", None), "reader", None)
        hints = [e for e in view.elements if e.kind in ("button", "text")
                 and ("タップ" in e.text or "TAP" in e.text.upper())]
        if reader and len(hints) == 1 and not p._find_tap_to_next_el(view):
            text = await p._reread_crop_text(await r.frame(), hints[0].box, reader, scale=2)
            if text and p._is_tap_to_next_text(text):
                return p.replace(view, elements=[p.replace(e, text=text) if e is hints[0] else e
                                                 for e in view.elements])
        return view

    def fallback(self, rung, view, info, state, why):
        from gk.agent import produce as p
        from gk.agent.recovery import Rung
        from .base import empty_report

        if (rung != Rung.SAFE_DEFAULT or view.dialog or p._is_blocked_reward_view(view)
                or state.pending_change or state.pending_delete or p._has_card_action_announcement(view)
                or info.acquired_card or info.acquired_item):
            return None
        controls = [e for e in view.elements if e.kind in ("button", "tile", "icon")
                    or p._is_tap_to_next_text(e.text)]
        if len(controls) != 1:
            return None
        el = controls[0]
        if not (p._is_tap_to_next_text(el.text)
                or (el.kind == "button" and p._clean(el.text) == "次へ")):
            return None
        result = empty_report(info)
        result.update(recommendation=dict(action="dismiss_popup", cues=list(info.cues)),
                      planned_tap=dict(label=el.text, point=list(el.centre), reason="advance sole reward prompt"))
        return result

"""Instance-specific training effects for simulated decks and verified hands."""
from __future__ import annotations

from . import customs, resolve, rulelang


def _same_card(a: str, b: str) -> bool:
    """True when `a` and `b` are identical or share the same rule-DB canonical card name."""
    if a == b:
        return True
    ca = resolve.rules_canonical("card", a)
    return bool(ca and ca == resolve.rules_canonical("card", b))


def _valid(name, receipt):
    if not isinstance(receipt, dict):
        return False
    slot = receipt.get("slot")
    record = receipt.get("variant")
    if (not isinstance(slot, list) or len(slot) != 2 or any(type(i) != int or i < 0 for i in slot)
            or type(receipt.get("copies")) != int or receipt["copies"] < 1
            or not isinstance(record, dict) or record.get("source") != "master" or record.get("unresolved")):
        return False
    entry = customs.master_customs().get(customs.fold(name))
    if not entry:
        return False
    return any(v["picks"] == record.get("pick_counts") and any(v["picks"])
               and customs.master_variant(entry, v)["effects"] == record.get("effects")
               for v in entry.get("variants", []))


def config(deck, records, receipts, *, slots=None, pile_texts=None):
    """An arbitrary representative of otherwise exchangeable copies in a shuffled deck.
    Its index has no relationship to any physical card, training tile or future hand.
    """
    ordinary, instances, uncertain = {}, {}, []
    for name, record in records.items():
        indices = [i for i, n in enumerate(deck) if _same_card(n, name)]
        receipt = receipts.get(name)
        if (len(indices) == 1 and not receipt and name not in (slots or {})):
            ordinary[deck[indices[0]]] = record  # legacy, single-title deck
            continue
        if (not _valid(name, receipt) or receipt["variant"] != record
                or slots is not None and receipt["slot"] != slots.get(name)):
            uncertain.append(name)
            continue
        if len(indices) < receipt["copies"]:
            uncertain.append(name)
            continue
        if len(indices) > receipt["copies"]:
            # An un-upgraded or newly acquired copy can raise the count after
            # training; newly added copies are uncustomized. When pile OCR is
            # supplied, bind an exact unique match; if pile OCR is inconclusive
            # with zero contradictions, fall back to an exchangeable copy (the
            # deck is shuffled and trained_hand enforces live hand-lift
            # disambiguation for every multi-copy trained card).
            if pile_texts is not None:
                if len(pile_texts) != len(deck):
                    uncertain.append(name)
                    continue
                verdicts = [(i, matches(deck[i], record, pile_texts[i])) for i in indices]
                matched = [i for i, v in verdicts if v is True]
                if len(matched) > 1:
                    uncertain.append(name)
                    continue
                if len(matched) == 1:
                    instances[str(matched[0])] = {"name": deck[matched[0]], "record": record, "slot": receipt["slot"], "basis": "pile_text"}
                    continue
                instances[str(indices[0])] = {"name": deck[indices[0]], "record": record, "slot": receipt["slot"], "basis": "exchangeable"}
                continue
            instances[str(indices[0])] = {"name": deck[indices[0]], "record": record, "slot": receipt["slot"], "basis": "exchangeable"}
            continue
        idx = indices[0]
        basis = "exchangeable"
        if pile_texts and len(pile_texts) == len(deck):
            matched = [i for i in indices if matches(deck[i], record, pile_texts[i]) is True]
            if len(matched) > 1:
                uncertain.append(name)
                continue
            if matched:
                idx, basis = matched[0], "pile_text"
        instances[str(idx)] = {"name": deck[idx], "record": record, "slot": receipt["slot"], "basis": basis}
    return {"custom": ordinary, **({"custom_instances": instances} if instances else {}),
            **({"custom_unresolved": uncertain} if uncertain else {})}


def matches(name, record, text):
    """Exact effect text, including all numbers. Missing and conflicting text carry no proof."""
    key = customs.key(text)
    base = rulelang.card_db()[name]["source_text"]
    edited = customs.card_lines(name, record)
    old, new = customs.key("".join(base)), customs.key("".join(edited))
    if old and new and old != new and key in (old, new):
        return key == new
    return None


def compiled(config):
    """Per-index overrides without changing the catalogue for generated or ordinary copies."""
    result = {}
    for key, edit in (config.get("rules", {}).get("custom_instances") or {}).items():
        index, name = int(key), edit["name"]
        if not 0 <= index < len(config["deck"]) or config["deck"][index] != name:
            raise ValueError("stale custom card index")
        result[index] = rulelang.card_from_rule(name, edit["rule"])
    return result


def align_hand(s, proof, *, strict=False):
    """Rebind a visible hand slot using its complete preview. Keep other piles and mods intact."""
    # Applying one valid row before a conflicting row must not reorder the
    # mirror. Build the proposed binding in private lists, then publish once.
    if not isinstance(proof, dict):
        raise ValueError("invalid customization evidence")
    hand, deck, discard = list(s.hand), list(s.deck), list(s.discard)
    for key in proof:
        if (not isinstance(key, str) or not key.isdecimal() or len(key)>len(str(len(hand)))
                or str(int(key)) != key or not isinstance(proof[key], dict)):
            raise ValueError("invalid customization hand index")
    for key in sorted(proof, key=int):
        row = proof[key]
        pos = int(key)
        if not 0 <= pos < len(hand) or type(row.get("custom")) != bool:
            raise ValueError("invalid customization hand index")
        name = row.get("name")
        inst = hand[pos]
        if s.cards[inst].name != name or name not in s.lib:
            raise ValueError("customization hand title changed")
        def compatible(i):
            return (s.cards[i].name == name and s.mods[i] == s.mods[inst]
                    and (s.cards[i] != s.lib[name]) == row["custom"])
        if compatible(inst):
            continue
        # A same-title pair may have been drawn in the other order.
        piles = [hand, deck] if strict else [hand, deck, discard]
        for pile in piles:
            j = next((j for j, i in enumerate(pile) if compatible(i) and
                      (pile is not hand or str(j) not in proof or j > pos)), None)
            if j is not None:
                hand[pos], pile[j] = pile[j], inst
                break
        else:
            raise ValueError(f"no matching drawn copy for {name}")
    s.hand[:], s.deck[:], s.discard[:] = hand, deck, discard

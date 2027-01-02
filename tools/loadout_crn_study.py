#!/usr/bin/env python3
"""Wave 78K multi-idol 2-stage CRN loadout and rental study.

Screens support, memory, and rental swaps independently at Stage 1 (fast 16-seed
screen), constructs positive-effect `*_COMBO` (unrestricted LB4 rental) and
`*_COMBO_LIVE` (verified live rental + scraped memories.json) arms, and confirms
winners at Stage 2 (64-seed held-out advisor-budget CRN on fresh seeds
78110000..78110063) against the Wave 78K promotion gate.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import time
from typing import Any

DEFAULT_SIM = Path("/home/shedaniel/.t3/projects/gakumas/target/release/produce_sim")
FALLBACK_SIM = Path("target/release/produce_sim")
DEFAULT_DATA = Path(os.environ.get("GK_DATA", "/media/gakumas/data"))
DEFAULT_RULES = Path("server/gk/exam/rules")

STAGE1_BUDGET = ("stage1", 78100000, 16, 2, 24, 8)
STAGE2_BUDGET = ("stage2", 78110000, 64, 4, 64, 16)
DEFAULT_MIN_STAGE1_DELTA = 150.0

LIVE_VERIFIED_RENTALS = {
    "ロジック": ("s_card-3-0079", "s_card-3-0100"),
    "センス": ("s_card-3-0093", "s_card-3-0113"),
}

EXPECTED_INVENTORY_SHA = {
    "memories": "c4501a68ae750118",
    "supports": "19a5f9d4cd1e52b3",
}

SYN_20270101_STAR = "SYN_20270101_STAR"
SYNTHETIC_MEMORIES: dict[str, dict[str, Any]] = {
    SYN_20270101_STAR: {
        "idx": 9901,
        "idol_card_id": "i_card-fktn-3-018",
        "idol_name": "藤田ことね【ガラクタロード】",
        "plan": "ロジック",
        "card": {
            "id": "p_card-02-men-3_002",
            "name": "私がスター",
            "after_midterm": True,
        },
        "abilities": [
            "ability-p_cd-memory-visual-1000-001-p_memory_skill-common-p_trigger-produce_start-no_description-visual_growth_rate_addition-03-001",
            "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-produce_point_addition_disable_trigger-03-001",
            "ability-001-p_memory_skill-common-p_trigger-produce_start-initial-dance_addition-01-001",
            "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_vocal_sp-exam_status_enchant-exam_turn_timer-exam_block-02-001",
            "ability-001-p_memory_skill-common-p_trigger-start_lesson-lesson_dance-exam_status_enchant-exam_turn_timer-exam_block-02-001",
        ],
        "ability_texts": [
            "ビジュアルパラメータボーナス+2.8%",
            "初期Pポイント+40",
            "初期ダンス上昇+10",
            "ボーカルSPレッスン開始時、55%の確率で元気+4",
            "ダンスレッスン開始時、40%の確率で元気+2",
        ],
        "notes": [
            "synthetic post-2026-12-30 memory from 2027-01-01 19:39 Garakuta run (requires scrape-inventory before live deploy)",
        ],
        "phase": "EndAuditionMid",
    },
}


@dataclass(frozen=True)
class ArmSpec:
    name: str
    factor: str  # base | sup | mem | rent | combo
    label: str
    supports: tuple[str, ...] | None = None
    memories: tuple[int | str, ...] | None = None
    rental: str | None = None
    uses_synthetic: bool = False


@dataclass(frozen=True)
class IdolStudy:
    key: str
    prefix: str
    display_name: str
    idol_id: str
    plan: str
    base_loadout_file: str
    base_arm: str
    stage1_arms: tuple[ArmSpec, ...]


def _s(code: str) -> str:
    return code if code.startswith("s_card-") else f"s_card-3-{code}"


IDOL_STUDIES: dict[str, IdolStudy] = {
    "garakuta": IdolStudy(
        key="garakuta",
        prefix="G",
        display_name="藤田ことね【ガラクタロード】",
        idol_id="i_card-fktn-3-018",
        plan="ロジック",
        base_loadout_file="produce/loadout_kotone_garakuta.json",
        base_arm="G0",
        stage1_arms=(
            ArmSpec("G0", "base", "Baseline (0007,0025,0026,0038,0092 | R:0079 | M:64,94,132,147)"),
            ArmSpec("G_SUP1", "sup", "Swap 0092->0017 (LB2 Lv50)", supports=(_s("0007"), _s("0025"), _s("0026"), _s("0038"), _s("0017"))),
            ArmSpec("G_SUP2", "sup", "Swap 0092->0017, 0025->0003", supports=(_s("0007"), _s("0003"), _s("0026"), _s("0038"), _s("0017"))),
            ArmSpec("G_SUP3", "sup", "Swap 0092->0017, 0025->0110 (LB4 Lv45)", supports=(_s("0007"), _s("0110"), _s("0026"), _s("0038"), _s("0017"))),
            ArmSpec("G_MEM1", "mem", "Mems 126,78,132,57 (0 dead NIA)", memories=(126, 78, 132, 57)),
            ArmSpec("G_MEM2", "mem", "Mems 126,78,133,129 (Start 133 + Mid 129)", memories=(126, 78, 133, 129)),
            ArmSpec("G_MEM2_80", "mem", "Mems 126,78,80,129 (Start 80 + Mid 129)", memories=(126, 78, 80, 129)),
            ArmSpec("G_MEM3", "mem", "Mems NEW_STAR,78,133,129 (synthetic 01-01)", memories=(SYN_20270101_STAR, 78, 133, 129), uses_synthetic=True),
            ArmSpec("G_MEM3_80", "mem", "Mems NEW_STAR,78,80,129 (synthetic 01-01)", memories=(SYN_20270101_STAR, 78, 80, 129), uses_synthetic=True),
            ArmSpec("G_RENT_0119", "rent", "Rental 0119:60:4 (いたずらチャンス♪)", rental=_s("0119")),
            ArmSpec("G_RENT_0105", "rent", "Rental 0105:60:4 (私を楽しませろ)", rental=_s("0105")),
            ArmSpec("G_RENT_0112", "rent", "Rental 0112:60:4 (これがあのかぼちゃ……)", rental=_s("0112")),
            ArmSpec("G_RENT_0089", "rent", "Rental 0089:60:4 (かかってらっしゃい！)", rental=_s("0089")),
            ArmSpec("G_RENT_0094", "rent", "Rental 0094:60:4 (上かッ！！)", rental=_s("0094")),
            ArmSpec("G_RENT_0100", "rent", "Rental 0100:60:4 (私たちも成長していくぞ！ [LIVE])", rental=_s("0100")),
        ),
    ),
    "sekaiichi": IdolStudy(
        key="sekaiichi",
        prefix="S",
        display_name="藤田ことね【世界一可愛い私】",
        idol_id="i_card-fktn-3-000",
        plan="ロジック",
        base_loadout_file="produce/loadout_kotone_sekaiichi.json",
        base_arm="S0",
        stage1_arms=(
            ArmSpec("S0", "base", "Baseline (0007,0025,0026,0038,0092 | R:0079 | M:61,64,139,147)"),
            ArmSpec("S_SUP1", "sup", "Swap 0026->0017 (LB2 Lv50)", supports=(_s("0007"), _s("0025"), _s("0017"), _s("0038"), _s("0092"))),
            ArmSpec("S_SUP2", "sup", "Swap 0026->0017, 0025->0110 (LB4 Lv45)", supports=(_s("0007"), _s("0110"), _s("0017"), _s("0038"), _s("0092"))),
            ArmSpec("S_SUP3", "sup", "Swap 0026->0017, 0025->0003", supports=(_s("0007"), _s("0003"), _s("0017"), _s("0038"), _s("0092"))),
            ArmSpec("S_MEM1", "mem", "Mems 61,126,65,15 (7.0% Start 65 + Mid 15)", memories=(61, 126, 65, 15)),
            ArmSpec("S_MEM2", "mem", "Mems 61,64,104,15 (Start 104 + Mid 15)", memories=(61, 64, 104, 15)),
            ArmSpec("S_MEM3", "mem", "Mems 61,NEW_STAR,111,15 (synthetic 01-01)", memories=(61, SYN_20270101_STAR, 111, 15), uses_synthetic=True),
            ArmSpec("S_MEM4", "mem", "Mems 61,126,139,57 (Keep 139, drop 147->57)", memories=(61, 126, 139, 57)),
            ArmSpec("S_MEM4B", "mem", "Mems 61,126,139,164 (Keep 139, drop 147->164)", memories=(61, 126, 139, 164)),
            ArmSpec("S_RENT_0063", "rent", "Rental 0063:60:4 (推し活なひととき、だね！)", rental=_s("0063")),
            ArmSpec("S_RENT_0050", "rent", "Rental 0050:60:4 (あなたたちのことが好き)", rental=_s("0050")),
            ArmSpec("S_RENT_0029", "rent", "Rental 0029:60:4 (夏を満喫するわよ！)", rental=_s("0029")),
            ArmSpec("S_RENT_0036", "rent", "Rental 0036:60:4 (似合うんじゃない？)", rental=_s("0036")),
            ArmSpec("S_RENT_0100", "rent", "Rental 0100:60:4 (私たちも成長していくぞ！ [LIVE])", rental=_s("0100")),
            ArmSpec("S_RENT_0074", "rent", "Rental 0074:60:4 (ちょっと詳しいんです！)", rental=_s("0074")),
        ),
    ),
    "agitato": IdolStudy(
        key="agitato",
        prefix="A",
        display_name="葛城リーリヤ【Agitato】",
        idol_id="i_card-kllj-3-022",
        plan="センス",
        base_loadout_file="produce/loadout_agitato.json",
        base_arm="A0",
        stage1_arms=(
            ArmSpec("A0", "base", "Baseline (0017,0030,0064,0070,0111 | R:0093 | M:35,36,141,47)"),
            ArmSpec("A_MEM1", "mem", "Mems 35,16,5,47 (4-Mid 17.5% growth, P+120)", memories=(35, 16, 5, 47)),
            ArmSpec("A_MEM2", "mem", "Mems 35,16,12,47 (Start 12 + 16.8% growth)", memories=(35, 16, 12, 47)),
            ArmSpec("A_MEM3", "mem", "Mems 35,16,180,47 (Start 180 + 19.6% growth)", memories=(35, 16, 180, 47)),
            ArmSpec("A_MEM4", "mem", "Mems 35,5,141,47 (Keep 141, 36->5)", memories=(35, 5, 141, 47)),
            ArmSpec("A_SUP1", "sup", "Swap 0070->0002 (LB1 Lv45 Sense Vo)", supports=(_s("0017"), _s("0030"), _s("0064"), _s("0002"), _s("0111"))),
            ArmSpec("A_SUP2", "sup", "Swap 0070->0003 (LB0 Lv40 Free Vi)", supports=(_s("0017"), _s("0030"), _s("0064"), _s("0003"), _s("0111"))),
            ArmSpec("A_RENT_0097", "rent", "Rental 0097:60:4 (……騒々しいお祭りね)", rental=_s("0097")),
            ArmSpec("A_RENT_0085", "rent", "Rental 0085:60:4 (自分と向き合う時間だ)", rental=_s("0085")),
            ArmSpec("A_RENT_0113", "rent", "Rental 0113:60:4 (デ、デートのお誘い！？ [LIVE])", rental=_s("0113")),
        ),
    ),
    "metamorphose": IdolStudy(
        key="metamorphose",
        prefix="M",
        display_name="氷渡香名江【メタモルフォーゼ】",
        idol_id="i_card-hkne-3-000",
        plan="センス",
        base_loadout_file="produce/loadout_metamorphose.json",
        base_arm="M0",
        stage1_arms=(
            ArmSpec("M0", "base", "Baseline (0007,0064,0111,0115,0078 | R:0093 | M:16,45,47,148)"),
            ArmSpec("M_SUP1", "sup", "Swap 0111->0002 (LB1 Lv45 Vo+7.0%)", supports=(_s("0007"), _s("0064"), _s("0002"), _s("0115"), _s("0078"))),
            ArmSpec("M_SUP2", "sup", "Swap 0007->0002 (LB1 Lv45, keep 0111)", supports=(_s("0002"), _s("0064"), _s("0111"), _s("0115"), _s("0078"))),
            ArmSpec("M_SUP3", "sup", "Swap 0111->0002, 0007->0003", supports=(_s("0003"), _s("0064"), _s("0002"), _s("0115"), _s("0078"))),
            ArmSpec("M_SUP3B", "sup", "Swap 0111->0002, 0007->0000 (LB1 Lv45)", supports=(_s("0000"), _s("0064"), _s("0002"), _s("0115"), _s("0078"))),
            ArmSpec("M_SUP4", "sup", "Swap 0111->0017 (LB2 Lv50 Da+7.5%, P+40)", supports=(_s("0007"), _s("0064"), _s("0017"), _s("0115"), _s("0078"))),
            ArmSpec("M_MEM1", "mem", "Swap 148->35 (至高のエンタメ+ 5.6%)", memories=(16, 45, 47, 35)),
            ArmSpec("M_MEM2", "mem", "Swap 148->5 (大胆不敵+ 5.6% Vo/Vi, P+40)", memories=(16, 45, 47, 5)),
            ArmSpec("M_MEM3", "mem", "Swap 148->12 (存在感 Start 4.9%)", memories=(16, 45, 47, 12)),
            ArmSpec("M_MEM4", "mem", "Swap 148->180 (ファンサ Start 7.7%)", memories=(16, 45, 47, 180)),
            ArmSpec("M_RENT_0113", "rent", "Rental 0113:60:4 (デ、デートのお誘い！？ [LIVE])", rental=_s("0113")),
            ArmSpec("M_RENT_0107", "rent", "Rental 0107:60:4 (大切な思い出、またひとつ)", rental=_s("0107")),
            ArmSpec("M_RENT_0097", "rent", "Rental 0097:60:4 (……騒々しいお祭りね)", rental=_s("0097")),
            ArmSpec("M_RENT_0031", "rent", "Rental 0031:60:4 (花火、やりませんか……？)", rental=_s("0031")),
            ArmSpec("M_RENT_0117", "rent", "Rental 0117:60:4 (次はボクの番や！)", rental=_s("0117")),
        ),
    ),
}


class InventoryResolver:
    """Resolves owned supports, LB4 rentals, and memories matching loadout.rs."""

    def __init__(self, data_dir: Path, verify_sha: bool = True) -> None:
        self.data_dir = data_dir
        if verify_sha:
            for source, digest in EXPECTED_INVENTORY_SHA.items():
                raw = (data_dir / f"inventory/{source}.json").read_bytes()
                got = hashlib.sha256(raw).hexdigest()[:16]
                if not got.startswith(digest):
                    raise ValueError(
                        f"inventory/{source}.json sha256={got} differs from expected {digest} "
                        "(pass --skip-sha-check if intentional)"
                    )

        master_sup_data = json.loads((data_dir / "master/supports.json").read_text())
        self.master_supports: dict[str, dict[str, Any]] = {
            s["id"]: s for s in master_sup_data["supports"]
        }
        inv_sup_data = json.loads((data_dir / "inventory/supports.json").read_text())
        inv_sups = inv_sup_data.get("supports", inv_sup_data.get("cards", []))
        self.inv_supports: dict[str, dict[str, Any]] = {s["id"]: s for s in inv_sups if s.get("id")}

        master_cards_data = json.loads((data_dir / "master/cards.json").read_text())
        master_cards = master_cards_data["cards"] if isinstance(master_cards_data, dict) else master_cards_data
        self.cards_by_id: dict[str, dict[str, Any]] = {}
        self.card_id_by_name: dict[str, str] = {}
        for row in master_cards:
            self.cards_by_id.setdefault(row["id"], row)
            base = row["name"].rstrip("+＋").strip()
            self.card_id_by_name.setdefault(base, row["id"])

        hajime = json.loads((data_dir / "master/produce_hajime_legend.json").read_text())
        self.idols: dict[str, dict[str, Any]] = hajime["idols"]

        inv_mem_data = json.loads((data_dir / "inventory/memories.json").read_text())
        self.inv_memories: dict[int, dict[str, Any]] = {
            int(m["idx"]): m for m in inv_mem_data["memories"] if m.get("idx") is not None
        }

    def resolve_owned_support(self, sid: str) -> dict[str, Any]:
        if sid not in self.inv_supports:
            raise KeyError(f"owned support {sid} not found in inventory/supports.json")
        if sid not in self.master_supports:
            raise KeyError(f"support {sid} not found in master/supports.json")
        inv = self.inv_supports[sid]
        m = self.master_supports[sid]
        lb = inv.get("limit_break")
        caps = m.get("level_caps") or []
        cap = caps[min(lb, len(caps) - 1)] if (lb is not None and caps) else max(m.get("max_level", 1), 1)
        level = min(int(inv.get("level") or 1), int(cap))
        out: dict[str, Any] = {
            "id": m["id"],
            "name": m["name"],
            "rarity": m["rarity"],
            "type": m["type"],
            "plan": m["plan"],
            "level": level,
            "limit_break": lb,
        }
        if inv.get("confidence") is not None:
            out["confidence"] = inv["confidence"]
        return out

    def resolve_rental_support(self, sid: str, level: int = 60, lb: int = 4) -> dict[str, Any]:
        if sid not in self.master_supports:
            raise KeyError(f"rental support {sid} not found in master/supports.json")
        m = self.master_supports[sid]
        caps = m.get("level_caps") or []
        cap = caps[min(lb, len(caps) - 1)] if caps else max(m.get("max_level", 1), 1)
        return {
            "id": m["id"],
            "name": m["name"],
            "rarity": m["rarity"],
            "type": m["type"],
            "plan": m["plan"],
            "level": min(level, int(cap)),
            "limit_break": lb,
        }

    def _infer_memory_idol_and_plan(self, inv: dict[str, Any]) -> tuple[str | None, str | None, str, list[str]]:
        notes: list[str] = []
        scraped_plan = (inv.get("plan") or "").strip() or None
        cards = inv.get("cards") or []

        # 1. Unique signature card match (matches loadout.rs::infer_memory_idol_and_plan)
        sig_idols: dict[str, dict[str, Any]] = {}
        for c in cards:
            base_name = (c.get("name") or "").rstrip("+＋").strip() or None
            cid = (c.get("id") or "").strip() or (self.card_id_by_name.get(base_name) if base_name else None)
            matched = None
            if cid and len(cid.split("-")) > 2 and cid.split("-")[2] == "ido":
                matched = next((i for i in self.idols.values() if i.get("signature_card_id") == cid), None)
            if matched is None and cid:
                matched = next((i for i in self.idols.values() if i.get("signature_card_id") == cid), None)
            if matched is None:
                name = base_name or (self.cards_by_id.get(cid, {}).get("name") if cid else None)
                if name:
                    matched = next((i for i in self.idols.values() if i.get("signature_card_name") == name), None)
            if matched and (matched.get("plan") or "").strip():
                sig_idols[matched["id"]] = matched

        if len(sig_idols) == 1:
            idol = next(iter(sig_idols.values()))
            plan = idol["plan"].strip()
            old_id = (inv.get("idol_card_id") or "").strip()
            if old_id and old_id != idol["id"]:
                notes.append(
                    f"scraped idol card {old_id} differs from signature card {idol['signature_card_name']}'s "
                    f"{idol['id']} ({plan}); using {idol['id']}"
                )
            if scraped_plan and scraped_plan != plan:
                notes.append(
                    f"scraped plan {scraped_plan} differs from signature card {idol['signature_card_name']}'s "
                    f"{plan}; using {plan}"
                )
            idol_name = idol.get("full_name") or inv.get("idol_name")
            return idol["id"], idol_name, plan, notes

        # 2. Unanimous plan-exclusive cards
        card_plans: set[str] = set()
        for c in cards:
            cid = (c.get("id") or "").strip()
            row = self.cards_by_id.get(cid) if cid else None
            if row is None and c.get("name"):
                base = c["name"].rstrip("+＋").strip()
                mapped = self.card_id_by_name.get(base)
                row = self.cards_by_id.get(mapped) if mapped else None
            if row:
                p = (row.get("plan") or "").strip()
                if p and p != "フリー":
                    card_plans.add(p)

        if len(card_plans) == 1:
            plan = next(iter(card_plans))
            if scraped_plan and scraped_plan != plan:
                notes.append(f"scraped plan {scraped_plan} differs from plan-exclusive cards' {plan}; using {plan}")
            return inv.get("idol_card_id"), inv.get("idol_name"), plan, notes

        # 3. Fallback: scraped idol_card_id master plan, else scraped plan
        old_id = (inv.get("idol_card_id") or "").strip()
        master_plan = (self.idols.get(old_id, {}).get("plan") or "").strip() or None
        plan = master_plan or scraped_plan
        if not plan:
            raise ValueError(f"cannot infer plan for memory idx={inv.get('idx')}")
        return inv.get("idol_card_id"), inv.get("idol_name"), plan, notes

    def resolve_memory(self, ref: int | str) -> dict[str, Any]:
        if isinstance(ref, str):
            if ref not in SYNTHETIC_MEMORIES:
                raise KeyError(f"unknown synthetic memory {ref}")
            return json.loads(json.dumps(SYNTHETIC_MEMORIES[ref]))
        if ref not in self.inv_memories:
            raise KeyError(f"memory idx={ref} not found in inventory/memories.json")
        inv = self.inv_memories[ref]
        idol_card_id, idol_name, plan, notes = self._infer_memory_idol_and_plan(inv)
        cards = inv.get("cards") or []
        produce_card = next((c for c in cards if c.get("produce")), cards[0] if cards else None)
        if produce_card is None:
            raise ValueError(f"memory idx={ref} has no produce card")
        phase = inv.get("phase") or "ProduceStart"
        after_midterm = phase == "EndAuditionMid"
        cname = produce_card["name"]
        if produce_card.get("upgraded") and not cname.endswith("+"):
            cname = f"{cname}+"
        card_obj: dict[str, Any] = {
            "id": produce_card.get("id"),
            "name": cname,
            "after_midterm": after_midterm,
        }
        abilities = [a["id"] for a in inv.get("abilities") or [] if a.get("id")]
        ability_texts = [a.get("text", "") for a in inv.get("abilities") or [] if a.get("id")]
        return {
            "idx": int(inv["idx"]),
            "idol_card_id": idol_card_id,
            "idol_name": idol_name,
            "plan": plan,
            "card": card_obj,
            "abilities": abilities,
            "ability_texts": ability_texts,
            "notes": notes,
            "phase": phase,
        }

    def build_arm_payload(self, study: IdolStudy, arm: ArmSpec) -> dict[str, Any]:
        base = json.loads((self.data_dir / study.base_loadout_file).read_text())
        payload: dict[str, Any] = {
            "idol": base.get("idol", study.display_name),
            "idol_id": base.get("idol_id", study.idol_id),
            "plan": base.get("plan", study.plan),
            "preset_slot": base.get("preset_slot", 20),
            "supports": (
                [self.resolve_owned_support(sid) for sid in arm.supports]
                if arm.supports is not None
                else base["supports"]
            ),
            "rental_support": (
                self.resolve_rental_support(arm.rental)
                if arm.rental is not None
                else base["rental_support"]
            ),
            "memories": (
                [self.resolve_memory(ref) for ref in arm.memories]
                if arm.memories is not None
                else base["memories"]
            ),
        }
        if "rental_support_fallbacks" in base:
            payload["rental_support_fallbacks"] = base["rental_support_fallbacks"]
        if "plan_weights" in base:
            payload["plan_weights"] = base["plan_weights"]
        if "battle_policy" in base:
            payload["battle_policy"] = base["battle_policy"]
        return payload


def quantile_sorted(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def load_trace(path: Path, seed: int, count: int) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    rows.sort(key=lambda r: r["seed"])
    if [r["seed"] for r in rows] != list(range(seed, seed + count)):
        raise ValueError(f"incomplete or mismatched seeds in {path} (got {len(rows)}, expected {count})")
    return rows


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    evals = [float(r["eval_score"]) for r in rows]
    evals_sorted = sorted(evals)
    mean_eval = statistics.mean(evals)
    se_eval = statistics.stdev(evals) / math.sqrt(n) if n > 1 else 0.0
    final_pass = sum(r.get("failed_week") is None and 1 <= int(r.get("final_rank", 0)) <= 3 for r in rows)
    mid_pass = sum(1 <= int(r.get("midterm_rank", 0)) <= 3 for r in rows)
    ge_ssp = sum(v >= 18000 for v in evals)
    ge_sss = sum(v >= 20000 for v in evals)
    ge_sssp = sum(v >= 23000 for v in evals)
    return {
        "n": n,
        "mean": mean_eval,
        "se": se_eval,
        "p10": quantile_sorted(evals_sorted, 0.1),
        "p50": quantile_sorted(evals_sorted, 0.5),
        "p90": quantile_sorted(evals_sorted, 0.9),
        "mid_pass": mid_pass,
        "final_pass": final_pass,
        "final_pass_pct": 100.0 * final_pass / n,
        "ge_ssp": ge_ssp,
        "ge_ssp_pct": 100.0 * ge_ssp / n,
        "ge_sss": ge_sss,
        "ge_sss_pct": 100.0 * ge_sss / n,
        "ge_sssp": ge_sssp,
        "evals": evals,
    }


def paired_compare(cand: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    diffs = [c - b for c, b in zip(cand["evals"], base["evals"], strict=True)]
    n = len(diffs)
    delta = statistics.mean(diffs)
    se = statistics.stdev(diffs) / math.sqrt(n) if n > 1 else 0.0
    t_stat = delta / se if se > 0 else (math.inf if delta > 0 else (-math.inf if delta < 0 else 0.0))
    lcb95 = delta - 1.645 * se
    wins = sum(d > 0 for d in diffs)
    losses = sum(d < 0 for d in diffs)
    ties = sum(d == 0 for d in diffs)
    non_ties = wins + losses
    win_rate = (wins / non_ties) if non_ties > 0 else 0.0
    d_final = cand["final_pass"] - base["final_pass"]
    d_p10 = cand["p10"] - base["p10"]

    gate_checks = {
        "delta_ge_150": delta >= 150.0,
        "lcb95_gt_0": lcb95 > 0.0,
        "win_rate_ge_55": win_rate >= 0.55,
        "final_pass_reg_le_2": d_final >= -2,
        "p10_reg_le_300": d_p10 >= -300.0,
    }
    return {
        "delta": delta,
        "se": se,
        "t": t_stat,
        "lcb95": lcb95,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "win_rate": win_rate,
        "d_final": d_final,
        "d_p10": d_p10,
        "gate_checks": gate_checks,
        "gate_pass": all(gate_checks.values()),
    }


def trace_complete(path: Path, seed: int, count: int) -> bool:
    if not path.is_file():
        return False
    try:
        load_trace(path, seed, count)
        return True
    except (ValueError, json.JSONDecodeError, KeyError):
        return False


def run_arm(
    sim_bin: Path,
    rules_dir: Path,
    data_dir: Path,
    idol_id: str,
    loadout_path: Path,
    trace_path: Path,
    seed: int,
    runs: int,
    deals: int,
    exam_rollouts: int,
    lesson_rollouts: int,
    workers: int,
    nice_level: int,
    force: bool = False,
) -> dict[str, Any]:
    if not force and trace_complete(trace_path, seed, runs):
        rows = load_trace(trace_path, seed, runs)
        return summarize_rows(rows)

    trace_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = trace_path.with_suffix(".jsonl.tmp")
    cmd: list[str] = []
    if nice_level > 0:
        cmd.extend(["nice", "-n", str(nice_level)])
    cmd.extend([
        str(sim_bin),
        "--workers", str(workers),
        "--rules-dir", str(rules_dir),
        "--data-dir", str(data_dir / "master"),
        "--idol", idol_id,
        "--loadout", str(loadout_path),
        "--seed", str(seed),
        "--runs", str(runs),
        "--deals", str(deals),
        "--exam-rollouts", str(exam_rollouts),
        "--lesson-rollouts", str(lesson_rollouts),
        "--dump", str(tmp_path),
    ])
    t0 = time.monotonic()
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    elapsed = time.monotonic() - t0
    tmp_path.replace(trace_path)
    rows = load_trace(trace_path, seed, runs)
    summary = summarize_rows(rows)
    print(
        f"  [run] {trace_path.parent.parent.name}/{trace_path.parent.name}/{trace_path.stem}: "
        f"mean={summary['mean']:.1f} ± {summary['se']:.1f} "
        f"Final={summary['final_pass']}/{summary['n']} "
        f"SS+={summary['ge_ssp']}/{summary['n']} SSS={summary['ge_sss']}/{summary['n']} "
        f"p10={summary['p10']:.0f} ({elapsed:.1f}s)",
        flush=True,
    )
    return summary


def arm_signature(base_payload: dict[str, Any], arm: ArmSpec) -> tuple[Any, ...]:
    sups = arm.supports if arm.supports is not None else tuple(s["id"] for s in base_payload["supports"])
    mems = arm.memories if arm.memories is not None else tuple(int(m["idx"]) for m in base_payload["memories"])
    rent = arm.rental if arm.rental is not None else base_payload["rental_support"]["id"]
    return (sups, mems, rent)


def select_stage2_arms(
    study: IdolStudy,
    base_payload: dict[str, Any],
    stage1_results: dict[str, dict[str, Any]],
    min_delta: float = DEFAULT_MIN_STAGE1_DELTA,
) -> list[ArmSpec]:
    base_sum = stage1_results[study.base_arm]
    scored: list[tuple[ArmSpec, dict[str, Any]]] = []
    for arm in study.stage1_arms:
        if arm.factor == "base":
            continue
        comp = paired_compare(stage1_results[arm.name], base_sum)
        scored.append((arm, comp))

    def best_of(pred) -> tuple[ArmSpec, dict[str, Any]] | None:
        cands = [(a, c) for a, c in scored if pred(a) and c["delta"] >= min_delta]
        if not cands:
            return None
        return max(cands, key=lambda item: item[1]["delta"])

    live_rentals = set(LIVE_VERIFIED_RENTALS[study.plan])
    best_sup = best_of(lambda a: a.factor == "sup")
    best_mem_all = best_of(lambda a: a.factor == "mem")
    best_mem_existing = best_of(lambda a: a.factor == "mem" and not a.uses_synthetic)
    best_rent_all = best_of(lambda a: a.factor == "rent")
    best_rent_live = best_of(lambda a: a.factor == "rent" and a.rental in live_rentals)

    chosen: list[ArmSpec] = [study.stage1_arms[0]]  # Baseline always first
    seen_names = {study.base_arm}
    seen_sigs = {arm_signature(base_payload, study.stage1_arms[0])}

    def add_if_new(arm: ArmSpec, allow_dup_sig: bool = False) -> None:
        sig = arm_signature(base_payload, arm)
        if arm.name in seen_names:
            return
        if not allow_dup_sig and sig in seen_sigs:
            return
        seen_names.add(arm.name)
        seen_sigs.add(sig)
        chosen.append(arm)

    # Top individual factor winners
    for item in (best_sup, best_mem_existing, best_mem_all, best_rent_live, best_rent_all):
        if item is not None:
            add_if_new(item[0])

    p = study.prefix

    # *_COMBO_LIVE: best positive sup + best positive existing memory + best positive live rental
    live_sup = best_sup[0].supports if best_sup else None
    live_mem = best_mem_existing[0].memories if best_mem_existing else None
    live_rent = best_rent_live[0].rental if best_rent_live else None
    if any(x is not None for x in (live_sup, live_mem, live_rent)):
        parts = []
        if best_sup:
            parts.append(best_sup[0].name)
        if best_mem_existing:
            parts.append(best_mem_existing[0].name)
        if best_rent_live:
            parts.append(best_rent_live[0].name)
        else:
            parts.append(f"R:{base_payload['rental_support']['id'][-4:]}")
        combo_live = ArmSpec(
            name=f"{p}_COMBO_LIVE",
            factor="combo",
            label=f"Live-deployable combo ({' + '.join(parts)})",
            supports=live_sup,
            memories=live_mem,
            rental=live_rent,
            uses_synthetic=False,
        )
        add_if_new(combo_live)

    # *_COMBO_LIVE_NEWMEM: if synthetic memory outperformed existing memories.json, isolate it with live rental
    if best_mem_all and best_mem_all[0].uses_synthetic and (
        best_mem_existing is None or best_mem_all[1]["delta"] > best_mem_existing[1]["delta"]
    ):
        parts = []
        if best_sup:
            parts.append(best_sup[0].name)
        parts.append(best_mem_all[0].name)
        if best_rent_live:
            parts.append(best_rent_live[0].name)
        else:
            parts.append(f"R:{base_payload['rental_support']['id'][-4:]}")
        combo_live_syn = ArmSpec(
            name=f"{p}_COMBO_LIVE_SYN",
            factor="combo",
            label=f"Live rental + synthetic 01-01 memory ({' + '.join(parts)})",
            supports=live_sup,
            memories=best_mem_all[0].memories,
            rental=live_rent,
            uses_synthetic=True,
        )
        add_if_new(combo_live_syn)

    # *_COMBO: unrestricted best positive sup + best positive mem + best positive rental
    unr_sup = best_sup[0].supports if best_sup else None
    unr_mem = best_mem_all[0].memories if best_mem_all else None
    unr_rent = best_rent_all[0].rental if best_rent_all else None
    if any(x is not None for x in (unr_sup, unr_mem, unr_rent)):
        parts = []
        if best_sup:
            parts.append(best_sup[0].name)
        if best_mem_all:
            parts.append(best_mem_all[0].name)
        if best_rent_all:
            parts.append(best_rent_all[0].name)
        else:
            parts.append(f"R:{base_payload['rental_support']['id'][-4:]}")
        combo_unr = ArmSpec(
            name=f"{p}_COMBO",
            factor="combo",
            label=f"Unrestricted combo ({' + '.join(parts)})",
            supports=unr_sup,
            memories=unr_mem,
            rental=unr_rent,
            uses_synthetic=bool(best_mem_all and best_mem_all[0].uses_synthetic),
        )
        add_if_new(combo_unr)

    return chosen


def print_stage_table(
    title: str,
    base_arm: str,
    arms: list[ArmSpec],
    results: dict[str, dict[str, Any]],
) -> None:
    base_sum = results[base_arm]
    print(f"\n=== {title} ===")
    header = (
        f"{'Arm':18s} {'Mean':>7s} {'SE':>6s} {'Delta':>8s} {'dSE':>6s} {'t':>6s} "
        f"{'LCB95':>8s} {'W-L-T':>9s} {'WR%':>6s} {'FinPass':>8s} {'SS+%':>6s} {'SSS%':>6s} {'p10':>7s} {'Gate':>5s}"
    )
    print(header)
    print("-" * len(header))
    for arm in arms:
        s = results[arm.name]
        if arm.name == base_arm:
            print(
                f"{arm.name:18s} {s['mean']:7.1f} {s['se']:6.1f} {'BASE':>8s} {'—':>6s} {'—':>6s} "
                f"{'—':>8s} {'—':>9s} {'—':>6s} {s['final_pass']:2d}/{s['n']:<2d}    "
                f"{s['ge_ssp_pct']:5.1f}% {s['ge_sss_pct']:5.1f}% {s['p10']:7.0f} {'BASE':>5s}"
            )
        else:
            c = paired_compare(s, base_sum)
            wlt = f"{c['wins']}-{c['losses']}-{c['ties']}"
            gate = "PASS" if c["gate_pass"] else "FAIL"
            print(
                f"{arm.name:18s} {s['mean']:7.1f} {s['se']:6.1f} {c['delta']:+8.1f} {c['se']:6.1f} {c['t']:+6.2f} "
                f"{c['lcb95']:+8.1f} {wlt:>9s} {100.0*c['win_rate']:5.1f}% {s['final_pass']:2d}/{s['n']:<2d}    "
                f"{s['ge_ssp_pct']:5.1f}% {s['ge_sss_pct']:5.1f}% {s['p10']:7.0f} {gate:>5s}"
            )


def export_summary_json(
    out_dir: Path,
    all_reports: dict[str, Any],
) -> None:
    def strip_evals(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: strip_evals(v) for k, v in obj.items() if k != "evals"}
        if isinstance(obj, list):
            return [strip_evals(x) for x in obj]
        return obj

    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(strip_evals(all_reports), ensure_ascii=False, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output directory for arm configs, traces, and summary.json")
    parser.add_argument(
        "--idols",
        nargs="+",
        choices=list(IDOL_STUDIES.keys()),
        default=list(IDOL_STUDIES.keys()),
        help="Idols to run (default: all 4)",
    )
    parser.add_argument(
        "--stage",
        choices=("1", "2", "all", "report"),
        default="all",
        help="Stage to run: 1 (16-seed screen), 2 (64-seed confirmation), all, or report",
    )
    parser.add_argument("--workers", type=int, default=4, help="Worker threads per produce_sim call")
    parser.add_argument("--nice", type=int, default=10, help="CPU nice level (default: 10)")
    parser.add_argument(
        "--sim",
        type=Path,
        default=DEFAULT_SIM if DEFAULT_SIM.is_file() else FALLBACK_SIM,
        help="Path to produce_sim binary",
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--rules-dir", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--skip-sha-check", action="store_true")
    parser.add_argument("--force", action="store_true", help="Re-run even if complete traces already exist")
    parser.add_argument(
        "--min-stage1-delta",
        type=float,
        default=DEFAULT_MIN_STAGE1_DELTA,
        help="Minimum Stage 1 paired Delta Eval to advance a factor winner to Stage 2 (default: 150.0)",
    )
    args = parser.parse_args()

    if not args.sim.is_file() and args.stage != "report":
        raise FileNotFoundError(f"produce_sim binary not found at {args.sim}")

    resolver = InventoryResolver(args.data_dir, verify_sha=not args.skip_sha_check)
    args.output.mkdir(parents=True, exist_ok=True)
    all_reports: dict[str, Any] = {}

    for idol_key in args.idols:
        study = IDOL_STUDIES[idol_key]
        idol_dir = args.output / idol_key
        arms_dir = idol_dir / "arms"
        arms_dir.mkdir(parents=True, exist_ok=True)
        base_payload = json.loads((args.data_dir / study.base_loadout_file).read_text())

        def write_arm(arm: ArmSpec) -> Path:
            p = arms_dir / f"{arm.name}.json"
            payload = resolver.build_arm_payload(study, arm)
            p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            return p

        # Stage 1
        s1_dir_name, s1_seed, s1_runs, s1_deals, s1_exam, s1_lesson = STAGE1_BUDGET
        s1_results: dict[str, dict[str, Any]] = {}
        print(f"\n>>> [{idol_key}] {study.display_name} — Stage 1 ({s1_runs} seeds {s1_seed}..{s1_seed+s1_runs-1})", flush=True)
        for arm in study.stage1_arms:
            arm_path = write_arm(arm)
            trace_path = idol_dir / s1_dir_name / f"{arm.name}.jsonl"
            if args.stage == "report":
                if not trace_complete(trace_path, s1_seed, s1_runs):
                    raise FileNotFoundError(f"missing Stage 1 trace {trace_path}")
                s1_results[arm.name] = summarize_rows(load_trace(trace_path, s1_seed, s1_runs))
            else:
                s1_results[arm.name] = run_arm(
                    args.sim, args.rules_dir, args.data_dir, study.idol_id, arm_path, trace_path,
                    s1_seed, s1_runs, s1_deals, s1_exam, s1_lesson, args.workers, args.nice, force=args.force,
                )

        print_stage_table(f"{study.display_name} — Stage 1 (16-seed screen)", study.base_arm, list(study.stage1_arms), s1_results)

        s2_arms = select_stage2_arms(study, base_payload, s1_results, min_delta=args.min_stage1_delta)
        for arm in s2_arms:
            write_arm(arm)

        idol_report: dict[str, Any] = {
            "idol": study.display_name,
            "idol_id": study.idol_id,
            "plan": study.plan,
            "base_loadout": study.base_loadout_file,
            "stage1": {
                "seed": s1_seed,
                "runs": s1_runs,
                "arms": {
                    arm.name: {
                        "factor": arm.factor,
                        "label": arm.label,
                        "uses_synthetic": arm.uses_synthetic,
                        "stats": s1_results[arm.name],
                        "paired": None if arm.name == study.base_arm else paired_compare(s1_results[arm.name], s1_results[study.base_arm]),
                    }
                    for arm in study.stage1_arms
                },
            },
            "stage2_selected": [{"name": a.name, "factor": a.factor, "label": a.label, "uses_synthetic": a.uses_synthetic} for a in s2_arms],
        }

        if args.stage in ("2", "all", "report"):
            s2_dir_name, s2_seed, s2_runs, s2_deals, s2_exam, s2_lesson = STAGE2_BUDGET
            s2_results: dict[str, dict[str, Any]] = {}
            s2_available: list[ArmSpec] = []
            print(f"\n>>> [{idol_key}] {study.display_name} — Stage 2 ({s2_runs} seeds {s2_seed}..{s2_seed+s2_runs-1})", flush=True)
            for arm in s2_arms:
                arm_path = arms_dir / f"{arm.name}.json"
                trace_path = idol_dir / s2_dir_name / f"{arm.name}.jsonl"
                if args.stage == "report":
                    if trace_complete(trace_path, s2_seed, s2_runs):
                        s2_results[arm.name] = summarize_rows(load_trace(trace_path, s2_seed, s2_runs))
                        s2_available.append(arm)
                else:
                    s2_results[arm.name] = run_arm(
                        args.sim, args.rules_dir, args.data_dir, study.idol_id, arm_path, trace_path,
                        s2_seed, s2_runs, s2_deals, s2_exam, s2_lesson, args.workers, args.nice, force=args.force,
                    )
                    s2_available.append(arm)

            if s2_available and study.base_arm in s2_results:
                print_stage_table(
                    f"{study.display_name} — Stage 2 (64-seed held-out advisor budget)",
                    study.base_arm,
                    s2_available,
                    s2_results,
                )
                idol_report["stage2"] = {
                    "seed": s2_seed,
                    "runs": s2_runs,
                    "arms": {
                        arm.name: {
                            "factor": arm.factor,
                            "label": arm.label,
                            "uses_synthetic": arm.uses_synthetic,
                            "stats": s2_results[arm.name],
                            "paired": None if arm.name == study.base_arm else paired_compare(s2_results[arm.name], s2_results[study.base_arm]),
                        }
                        for arm in s2_available
                    },
                }

        all_reports[idol_key] = idol_report
        export_summary_json(args.output, all_reports)


if __name__ == "__main__":
    main()

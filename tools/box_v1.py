#!/usr/bin/env python3
"""Canonical `box_v1` JSON & URL-fragment wire codec (`docs/public-release.md` §3).

Wire format:
    #box=v1.<base64url_nopad(deflate_raw_level9(utf8_minified_json))>

Uses only Python's standard library (`zlib`, `base64`, `json`) so it can run anywhere
and produce deterministic round-trip test vectors shared with Rust (`gk-produce::box_v1`)
and the browser WASM optimizer (`gk-wasm`).
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import zlib
from pathlib import Path
from typing import Any

BOX_V1_SCHEMA = "box_v1"
BOX_V1_VERSION = 1
FRAGMENT_PREFIX = "#box=v1."
SHARE_PREFIX = "v1."
MAX_SUPPORT_LEVEL = 60
MAX_LIMIT_BREAK = 4
MAX_TRAINING_LEVEL = 6
MAX_MEMORY_STAT = 9999

_PLAN_TO_COMPACT = {
    "S": "S",
    "センス": "S",
    "L": "L",
    "ロジック": "L",
    "A": "A",
    "アノマリー": "A",
    "F": "F",
    "フリー": "F",
}

_PHASE_TO_COMPACT = {
    "mid": "mid",
    "EndAuditionMid": "mid",
    "start": None,
    "ProduceStart": None,
}


def _is_valid_id(val: Any, prefix: str | None = None) -> bool:
    if not isinstance(val, str) or not val or len(val) > 256:
        return False
    if prefix is not None and (not val.startswith(prefix) or len(val) == len(prefix)):
        return False
    return all(33 <= ord(ch) <= 126 and ch not in ('"', "\\") for ch in val)


def validate_box_v1_dict(data: Any) -> dict[str, Any]:
    """Fail-closed structural validation matching `crates/gk-produce/src/box_v1.rs`."""
    if not isinstance(data, dict):
        raise ValueError("box_v1 payload must be a JSON object")

    schema = data.get("schema")
    version = data.get("v")
    if schema is not None and schema != BOX_V1_SCHEMA:
        raise ValueError(f"unsupported box_v1 schema: {schema!r}")
    if version is not None and (isinstance(version, bool) or version != BOX_V1_VERSION):
        raise ValueError(f"unsupported box_v1 version v={version!r}")
    if schema is None and version is None:
        raise ValueError("missing required schema='box_v1' or v=1")

    for i, idol in enumerate(data.get("idols") or []):
        if not isinstance(idol, list) or len(idol) not in (2, 3):
            raise ValueError(f"idols[{i}] must be a 2- or 3-element tuple")
        if not _is_valid_id(idol[0], "i_card-"):
            raise ValueError(f"idols[{i}].id invalid: {idol[0]!r}")
        lb = idol[1]
        if isinstance(lb, bool) or not isinstance(lb, int) or not (0 <= lb <= MAX_LIMIT_BREAK):
            raise ValueError(f"idols[{i}].lb out of bounds: {lb!r}")
        if len(idol) == 3 and idol[2] is not None:
            tlv = idol[2]
            if isinstance(tlv, bool) or not isinstance(tlv, int) or not (0 <= tlv <= MAX_TRAINING_LEVEL):
                raise ValueError(f"idols[{i}].training_lv out of bounds: {tlv!r}")

    for field in ("supports", "friend_rentals"):
        for i, sup in enumerate(data.get(field) or []):
            if not isinstance(sup, list) or len(sup) not in (2, 3):
                raise ValueError(f"{field}[{i}] must be a 2- or 3-element tuple")
            if not _is_valid_id(sup[0], "s_card-"):
                raise ValueError(f"{field}[{i}].id invalid: {sup[0]!r}")
            lv = sup[1]
            if lv is not None:
                if isinstance(lv, bool) or not isinstance(lv, int) or not (1 <= lv <= MAX_SUPPORT_LEVEL):
                    raise ValueError(f"{field}[{i}].lv out of bounds: {lv!r}")
            if len(sup) == 3 and sup[2] is not None:
                lb = sup[2]
                if isinstance(lb, bool) or not isinstance(lb, int) or not (0 <= lb <= MAX_LIMIT_BREAK):
                    raise ValueError(f"{field}[{i}].lb out of bounds: {lb!r}")

    for i, mem in enumerate(data.get("memories") or []):
        if not isinstance(mem, dict):
            raise ValueError(f"memories[{i}] must be an object")
        if mem.get("i") is not None and not _is_valid_id(mem["i"], "i_card-"):
            raise ValueError(f"memories[{i}].i invalid: {mem['i']!r}")
        if mem.get("p") is not None and str(mem["p"]).strip() not in _PLAN_TO_COMPACT:
            raise ValueError(f"memories[{i}].p invalid: {mem['p']!r}")
        if mem.get("s") is not None:
            stats = mem["s"]
            if not isinstance(stats, list) or len(stats) != 3:
                raise ValueError(f"memories[{i}].s must be [vo, da, vi]")
            for ax, val in enumerate(stats):
                if isinstance(val, bool) or not isinstance(val, int) or not (0 <= val <= MAX_MEMORY_STAT):
                    raise ValueError(f"memories[{i}].s[{ax}] out of bounds: {val!r}")
        for j, ab in enumerate(mem.get("a") or []):
            if not _is_valid_id(ab):
                raise ValueError(f"memories[{i}].a[{j}] invalid: {ab!r}")
        for j, card in enumerate(mem.get("c") or []):
            if not isinstance(card, list) or not (1 <= len(card) <= 4):
                raise ValueError(f"memories[{i}].c[{j}] must be a 1..4-element tuple")
            if not _is_valid_id(card[0], "p_card-"):
                raise ValueError(f"memories[{i}].c[{j}].id invalid: {card[0]!r}")
        for j, item in enumerate(mem.get("t") or []):
            if not _is_valid_id(item, "pitem_"):
                raise ValueError(f"memories[{i}].t[{j}] invalid: {item!r}")
        if mem.get("ph") is not None and str(mem["ph"]).strip() not in _PHASE_TO_COMPACT:
            raise ValueError(f"memories[{i}].ph invalid: {mem['ph']!r}")

    return data


def _normalize_custom(val: Any) -> Any:
    if val is None or val is False or val == 0 or val == []:
        return 0
    return val


def inventory_to_box_v1(
    supports_data: dict[str, Any] | None,
    memories_data: dict[str, Any] | None,
    *,
    master_rev: str | None = None,
) -> dict[str, Any]:
    """Convert desktop `$GK_DATA/inventory/{supports,memories}.json` into canonical `box_v1`."""
    exported_at = (memories_data or {}).get("scraped_at") or (supports_data or {}).get("scraped_at")

    sup_order: list[str] = []
    sup_best: dict[str, list[Any]] = {}
    for entry in (supports_data or {}).get("supports") or []:
        sid = (entry.get("id") or "").strip()
        if not _is_valid_id(sid, "s_card-"):
            continue
        raw_lv = entry.get("level")
        lv = min(MAX_SUPPORT_LEVEL, int(raw_lv)) if isinstance(raw_lv, int) and not isinstance(raw_lv, bool) and raw_lv >= 1 else None
        raw_lb = entry.get("limit_break")
        lb = min(MAX_LIMIT_BREAK, int(raw_lb)) if isinstance(raw_lb, int) and not isinstance(raw_lb, bool) and raw_lb >= 0 else None
        key = (lb or 0, lv or 0)
        if sid not in sup_best:
            sup_order.append(sid)
            sup_best[sid] = [sid, lv, lb]
        else:
            cur = sup_best[sid]
            if key > (cur[2] or 0, cur[1] or 0):
                sup_best[sid] = [sid, lv, lb]

    seen_mem: set[str] = set()
    memories: list[dict[str, Any]] = []
    for entry in (memories_data or {}).get("memories") or []:
        rec: dict[str, Any] = {}
        iid = (entry.get("idol_card_id") or "").strip()
        if _is_valid_id(iid, "i_card-"):
            rec["i"] = iid
        plan_raw = (entry.get("plan") or "").strip()
        if plan_raw in _PLAN_TO_COMPACT:
            rec["p"] = _PLAN_TO_COMPACT[plan_raw]
        st = entry.get("stats")
        if isinstance(st, dict) and any(st.get(k) is not None for k in ("vo", "da", "vi")):
            rec["s"] = [
                max(0, min(MAX_MEMORY_STAT, int(st.get(k) or 0)))
                for k in ("vo", "da", "vi")
            ]
        abilities = [
            ab["id"].strip()
            for ab in (entry.get("abilities") or [])
            if isinstance(ab, dict) and _is_valid_id((ab.get("id") or "").strip())
        ]
        if abilities:
            rec["a"] = abilities
        cards: list[list[Any]] = []
        for c in entry.get("cards") or []:
            if not isinstance(c, dict):
                continue
            cid = (c.get("id") or "").strip()
            if not _is_valid_id(cid, "p_card-"):
                continue
            name = c.get("name") or ""
            upgraded = c.get("upgraded")
            if upgraded is None:
                upgraded = name.endswith("+") or name.endswith("＋")
            tup: list[Any] = [cid, 1 if upgraded else 0, _normalize_custom(c.get("custom"))]
            if c.get("produce") is True:
                tup.append(1)
            cards.append(tup)
        if cards:
            rec["c"] = cards
        items = [
            it["id"].strip()
            for it in (entry.get("items") or [])
            if isinstance(it, dict) and _is_valid_id((it.get("id") or "").strip(), "pitem_")
        ]
        if items:
            rec["t"] = items
        phase_raw = (entry.get("phase") or "").strip()
        if phase_raw in _PHASE_TO_COMPACT and _PHASE_TO_COMPACT[phase_raw] is not None:
            rec["ph"] = _PHASE_TO_COMPACT[phase_raw]
        rank = (entry.get("rank") or "").strip()
        if rank:
            rec["r"] = rank
        if isinstance(entry.get("idx"), int) and not isinstance(entry.get("idx"), bool):
            rec["idx"] = entry["idx"]

        dedupe_key = json.dumps(
            {
                "i": rec.get("i"),
                "s": rec.get("s"),
                "ph": rec.get("ph"),
                "a": sorted(rec.get("a") or []),
                "c": sorted(json.dumps(x, separators=(",", ":")) for x in (rec.get("c") or [])),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        if dedupe_key not in seen_mem:
            seen_mem.add(dedupe_key)
            memories.append(rec)

    out: dict[str, Any] = {"schema": BOX_V1_SCHEMA}
    if exported_at:
        out["exported_at"] = exported_at
    if master_rev:
        out["master_rev"] = master_rev
    out["supports"] = [sup_best[sid] for sid in sup_order]
    out["memories"] = memories
    return validate_box_v1_dict(out)


def encode_box_v1_fragment(payload: dict[str, Any] | str, *, prefix: str = FRAGMENT_PREFIX) -> str:
    """Validate, minify, raw-DEFLATE (level 9), and base64url-encode a `box_v1` payload."""
    data = json.loads(payload) if isinstance(payload, str) else payload
    validate_box_v1_dict(data)
    minified = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    comp = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-zlib.MAX_WBITS)
    deflated = comp.compress(minified) + comp.flush()
    b64 = base64.urlsafe_b64encode(deflated).rstrip(b"=").decode("ascii")
    return f"{prefix}{b64}"


def decode_box_v1_fragment(encoded: str) -> dict[str, Any]:
    """Decode `#box=v1.<b64>`, `v1.<b64>`, or a URL containing `#box=v1.<b64>` fail-closed."""
    s = encoded.strip()
    if "#box=" in s:
        s = s.split("#box=", 1)[1]
    elif s.startswith("box="):
        s = s[len("box="):]
    if not s.startswith(SHARE_PREFIX):
        raise ValueError(f"unsupported box fragment prefix (expected `{SHARE_PREFIX}...`)")
    b64 = s[len(SHARE_PREFIX):]
    if not b64:
        raise ValueError("empty box_v1 payload")
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
    except Exception as exc:
        raise ValueError(f"invalid base64url payload: {exc}") from exc
    try:
        raw = zlib.decompress(compressed, -zlib.MAX_WBITS)
    except Exception as exc:
        raise ValueError(f"invalid deflate-raw payload: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"invalid UTF-8 JSON inside box_v1 payload: {exc}") from exc
    return validate_box_v1_dict(data)


def _load_inventory_dir(inv_dir: Path, master_rev: str | None = None) -> dict[str, Any]:
    sup_path = inv_dir / "supports.json"
    mem_path = inv_dir / "memories.json"
    supports_data = json.loads(sup_path.read_text(encoding="utf-8")) if sup_path.is_file() else None
    memories_data = json.loads(mem_path.read_text(encoding="utf-8")) if mem_path.is_file() else None
    if supports_data is None and memories_data is None:
        raise FileNotFoundError(f"no supports.json or memories.json in {inv_dir}")
    return inventory_to_box_v1(supports_data, memories_data, master_rev=master_rev)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="box_v1 JSON & #box=v1.<payload> wire codec")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_enc = sub.add_parser("encode", help="Encode box_v1 JSON or inventory dir to #box=v1.<payload>")
    p_enc.add_argument("--in", dest="in_path", type=Path, help="Input box_v1 JSON file")
    p_enc.add_argument("--inventory", type=Path, help="Inventory directory (supports.json / memories.json)")
    p_enc.add_argument("--master-rev", default=None, help="Optional master_rev metadata")
    p_enc.add_argument("--share", action="store_true", help="Emit `v1.<payload>` instead of `#box=v1.<payload>`")

    p_dec = sub.add_parser("decode", help="Decode #box=v1.<payload> or v1.<payload> to JSON")
    p_dec.add_argument("payload", help="Fragment, share string, or full URL")
    p_dec.add_argument("--pretty", action="store_true", help="Pretty-print JSON")

    p_exp = sub.add_parser("export-inventory", help="Convert inventory dir to box_v1 JSON")
    p_exp.add_argument("--inventory", type=Path, required=True, help="Inventory directory")
    p_exp.add_argument("--out", type=Path, default=None, help="Output JSON file (default: stdout)")
    p_exp.add_argument("--master-rev", default=None, help="Optional master_rev metadata")
    p_exp.add_argument("--fragment", action="store_true", help="Print fragment length summary to stderr")

    args = parser.parse_args(argv)
    if args.cmd == "encode":
        if args.in_path:
            data = json.loads(args.in_path.read_text(encoding="utf-8"))
        elif args.inventory:
            data = _load_inventory_dir(args.inventory, master_rev=args.master_rev)
        else:
            data = json.loads(sys.stdin.read())
        prefix = SHARE_PREFIX if args.share else FRAGMENT_PREFIX
        print(encode_box_v1_fragment(data, prefix=prefix))
        return 0

    if args.cmd == "decode":
        data = decode_box_v1_fragment(args.payload)
        if args.pretty:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return 0

    if args.cmd == "export-inventory":
        data = _load_inventory_dir(args.inventory, master_rev=args.master_rev)
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        if args.fragment:
            frag = encode_box_v1_fragment(data)
            print(
                f"supports={len(data['supports'])} memories={len(data['memories'])} "
                f"json_bytes={len(text.encode('utf-8'))} fragment_chars={len(frag)}",
                file=sys.stderr,
            )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Guarded passage from the daily reset to the same campaign, final, or result."""
import asyncio
from pathlib import Path
import json
import re
import time
import unicodedata

from gk.agent.scene import norm
from gk.agent import campaign_state,final_retry
from gk.config import runs_dir
from gk.exam.customs import edit_distance


_COMM_ERROR_HEADER_RE = re.compile(r"通信[エ工](?:ラ(?:ー|[-−―ｰ─—])?)?")
_AUTH_ERROR_CODE_RE = re.compile(r"エラーコード:?1003(?!\d)")
_DOWNLOAD_SIZE_RE = re.compile(r"\d+(?:\.\d+)?(?:MB|GB)")
_RETURN_TO_TITLE_BLOCKED = (
    "メンテナンス",
    "購入", "消費", "交換", "ガシャ", "ガチャ", "ジュエル", "課金",
    "決定", "削除", "破棄", "リタイア", "ショップ", "AP回復", "引く",
    "売却", "初期化", "あきらめる", "諦める", "有償", "決済",
    "DMMポイント", "DMMPOINT", "円", "¥", "￥",
)
_DATA_DOWNLOAD_BLOCKED = tuple(w for w in _RETURN_TO_TITLE_BLOCKED if w != "決定")


def _data_download_confirm_button(v, guard=None):
    """Return the unique non-dim `決定` button on a safe `データダウンロード` confirmation modal, or None."""
    ordered = [norm(e.text) for e in v.elements if norm(e.text)]
    if not ordered:
        return None
    compact = "".join(ordered)
    compact_upper = compact.upper()
    if any(w in compact_upper for w in _DATA_DOWNLOAD_BLOCKED):
        return None
    if "データダウンロード" not in compact:
        return None
    if "データダウンロード中" in compact or "ダウンロード中" in compact:
        return None
    has_body_cue = (
        "ゲームデータのダウンロード" in compact
        or "ダウンロードを行います" in compact
        or bool(_DOWNLOAD_SIZE_RE.search(compact_upper))
    )
    if not has_body_cue:
        return None
    confirms = [
        e for e in v.all("button")
        if e.state != "dim" and norm(e.text) == "決定"
    ]
    if len(confirms) != 1:
        return None
    if any(e is not confirms[0] and "決定" in norm(e.text) for e in v.elements):
        return None
    if guard is None:
        from gk.agent import produce_guard
        if produce_guard.classify_danger(v).dangerous:
            return None
    elif guard.classify(v).dangerous:
        return None
    return confirms[0]


def is_data_download_prompt(v, guard=None) -> bool:
    """Return True for a guarded `データダウンロード` confirmation modal with a unique `決定` button."""
    return _data_download_confirm_button(v, guard=guard) is not None


def _is_title_button(e) -> bool:
    return (
        e.state=="secondary"
        and norm(e.text).upper().replace("ヘ","へ") in ("×タイトルへ","タイトルへ","Xタイトルへ","メタイトルへ")
    )


_DATA_UPDATE_REDIRECT_CUES = (
    "データ更新",
    "デタ更新",
    "データが更新",
    "新しいデータ",
    "シーズンが切り替",
    "タイトルへ戻ります",
    "タイトルに戻ります",
    "タイトルへ戻します",
    "タイトルに戻します",
)


def is_data_update_redirect(v) -> bool:
    """Return True for a guarded data-update / season-reset return-to-title modal (`× タイトルへ`)."""
    ordered = [norm(e.text) for e in v.elements if norm(e.text)]
    if not ordered:
        return False
    joined = " ".join(ordered)
    compact = "".join(ordered)
    compact_upper = compact.upper()
    compact_he = compact.replace("ヘ", "へ")
    if any(w in compact_upper for w in _RETURN_TO_TITLE_BLOCKED):
        return False
    if "別の端末" in compact or _COMM_ERROR_HEADER_RE.search(joined):
        return False
    if not any(tok in compact_he for tok in _DATA_UPDATE_REDIRECT_CUES):
        return False
    buttons = v.all("button")
    hits = [e for e in buttons if _is_title_button(e)]
    if len(hits) != 1:
        return False
    if any(e.state == "primary" for e in buttons):
        return False
    if any(norm(e.text) in ("キャンセル", "いいえ") for e in buttons):
        return False
    from gk.agent import produce_guard
    if produce_guard.classify_danger(v).dangerous:
        return False
    return True


def is_session_auth_error(v) -> bool:
    """Return True for a guarded session-expiry 通信エラー (`認証エラー` / `エラーコード: 1003`) modal."""
    ordered = [norm(e.text) for e in v.elements if norm(e.text)]
    if not ordered:
        return False
    joined = " ".join(ordered)
    compact = "".join(ordered)
    compact_upper = compact.upper()
    if any(w in compact_upper for w in _RETURN_TO_TITLE_BLOCKED):
        return False
    has_comm_header = bool(_COMM_ERROR_HEADER_RE.search(joined))
    has_auth_error = "認証エラー" in compact
    has_code_1003 = bool(_AUTH_ERROR_CODE_RE.search(compact))
    if not ((has_comm_header and (has_auth_error or has_code_1003)) or (has_auth_error and has_code_1003)):
        return False
    buttons = v.all("button")
    hits = [e for e in buttons if _is_title_button(e)]
    if len(hits) != 1:
        return False
    if any(e.state == "primary" for e in buttons):
        return False
    if any(norm(e.text) in ("キャンセル", "いいえ") for e in buttons):
        return False
    return True


def interruption(v):
    ordered=[norm(e.text) for e in v.elements if norm(e.text)]
    labels=set(ordered)
    buttons=v.all("button")
    if "日付変更" in labels and any(t.rstrip("。") == "日付が変わりました" for t in labels):
        hits=[e for e in buttons if _is_title_button(e)]
        return hits[0] if len(hits)==1 else None
    if is_session_auth_error(v) or is_data_update_redirect(v):
        hits=[e for e in buttons if _is_title_button(e)]
        return hits[0] if len(hits)==1 else None
    joined=" ".join(ordered)
    compact="".join(ordered)
    compact_upper=compact.upper()
    if not _COMM_ERROR_HEADER_RE.search(joined):
        return None
    if (
        any("時間が経っているのでタイトルに戻します" in t for t in labels)
        and not any(w in compact for w in ("別の端末", "アクセストークン", "有効期限"))
    ):
        hits=[
            e for e in buttons
            if e.state=="secondary" and norm(e.text).upper() in ("閉じる","×閉じる","X閉じる","メ閉じる")
        ]
        return hits[0] if len(hits)==1 else None
    compact_he=compact.replace("ヘ","へ")
    if (
        "アクセストークン" in compact
        and ("有効期限" in compact or "期限が切れた" in compact)
        and "タイトルへ戻ります" in compact_he
        and not any(w in compact_upper for w in _RETURN_TO_TITLE_BLOCKED)
        and not any(e.state == "primary" for e in buttons)
        and not any(norm(e.text) in ("キャンセル", "いいえ") for e in buttons)
    ):
        hits=[e for e in buttons if _is_title_button(e)]
        return hits[0] if len(hits)==1 else None
    return None


def is_return_to_title_dialog(v) -> bool:
    """Return True for any guarded return-to-title interruption modal."""
    return interruption(v) is not None


def is_title_redirect(v) -> bool:
    """Return True for a guarded return-to-title interruption, Title Screen, or data-download prompt."""
    return (
        is_return_to_title_dialog(v)
        or is_data_download_prompt(v)
        or (not v.dialog and is_title(v))
    )


def midrun_evidence(root,st,source):
    if not source or Path(source).name!=source or st.campaign_parent!=source or not st.campaign_origin:
        raise ValueError("no matching mid-run campaign checkpoint")
    row=json.loads((runs_dir(root)/(source+".json")).read_text())
    history=row.get("history") or []
    if (row.get("status")!="stopped" or row.get("dry_run") or row.get("post_produce")
            or row.get("campaign_origin")!=st.campaign_origin or row.get("week")!=st.week
            or not st.week or not st.total_weeks or not 1<=int(st.week)<=int(st.total_weeks)
            or not history or history[-1].get("screen")=="lesson_or_exam"):
        raise ValueError("wrong mid-run checkpoint")
    return {
        "mode":"midrun",
        "source":source,
        "origin":st.campaign_origin,
        "week":st.week,
        "updated_at":row["updated_at"],
    }


def evidence(root,st,source):
    if not source or Path(source).name!=source or st.campaign_parent!=source or st.week!=st.total_weeks:
        raise ValueError("no exact final segment")
    row=json.loads((runs_dir(root)/(source+".json")).read_text())
    cur=json.loads((root/"road"/"current.json").read_text())
    if (row["status"]!="failed" or row["history"][-1]["screen"]!="lesson_or_exam"
            or row["last_battle_spec"]["kind"]!="final" or cur["stage_key"]!="produce-final"
            or cur["idol"]!=st.idol or Path(cur["trace"]).name!=cur["trace"]):
        raise ValueError("wrong final checkpoint")
    trace=root/"road"/"traces"/cur["trace"]
    play=json.loads(trace.read_text().splitlines()[-1])
    claim=final_retry._claim_path(root,st.campaign_origin).with_suffix(".confirmation.json")
    proof=json.loads(claim.read_text())
    if (play.get("turn")!=row["last_battle_spec"]["turns"] or play.get("turns_left")!=1
            or not row["started_at"]<=play["t"]<=row["updated_at"]
            or proof["origin"]!=st.campaign_origin or proof["run_id"] not in st.campaign_sources
            or proof["phase"]!="confirm" or proof["idol"]!=st.idol):
        raise ValueError("unverified final attempt")
    return {"source":source,"trace":cur["trace"],"origin":st.campaign_origin,"last":play["t"]}


def is_title(v):
    labels=[norm(e.text).upper() for e in v.elements]
    return any("VER." in t for t in labels) and any(
        "CRIWARE" in t or "BANDAI" in t or "プロデューサーID" in t for t in labels)


_POPUP_BLOCKED = ("購入", "消費", "交換", "ガシャ", "ジュエル", "課金", "決定", "削除", "破棄", "リタイア")
_POPUP_NOTICE = ("お知らせ", "開催期間", "キャンペーン", "ログインボーナス", "イベント", "受け取りました", "獲得")
_WEDNESDAY_LOGIN_BLOCKED = (
    "購入", "消費", "交換", "引く", "10回引く", "1回引く", "提供割合", "ガシャ詳細",
    "プラチナガシャ", "ピックアップガシャ", "ステップアップガシャ", "スカウトガシャ",
    "ショップ", "実行",
    "AP回復", "課金", "決定", "削除", "破棄", "リタイア", "キャンセル", "確認",
    "有償", "無償ジュエル", "有償ジュエル", "ジュエル購入", "ジュエル消費",
    "ジュエル交換", "ジュエル回復", "ジュエル不足", "ジュエル使用", "ジュエルで",
    "決済", "パス", "パック", "DMMポイント", "DMMPOINT",
    "特定商取引法", "特商法", "資金決済法", "年齢確認", "メモリー",
    "円", "¥", "￥", "短縮",
)
_GACHA_TICKET_RE = re.compile(r"ガ\s*[シチ]\s*ャ\s*チ\s*ケ\s*ッ\s*ト")


_LOGIN_BONUS_BLOCKED = (
    "購入", "消費", "交換", "引く", "10回引く", "1回引く", "提供割合", "ガシャ詳細",
    "プラチナガシャ", "ピックアップガシャ", "ステップアップガシャ", "スカウトガシャ",
    "ショップ", "実行", "AP回復", "課金", "決定", "削除", "破棄", "リタイア",
    "キャンセル", "確認", "ジュエル", "有償", "無償", "決済", "パス", "パック",
    "DMMポイント", "DMMPOINT", "特定商取引法", "特商法", "資金決済法",
    "年齢確認", "メモリー", "円", "¥", "￥", "短縮",
)


def _has_non_ticket_gacha(text: str) -> bool:
    stripped = text.replace("ガシャチケット", "").replace("ガチャチケット", "")
    return "ガシャ" in stripped or "ガチャ" in stripped


def _login_bonus_overlay_anchor(v):
    if v.dialog or v.all("button"):
        return None
    labels = [norm(e.text) for e in v.elements]
    labels_upper = [t.upper() for t in labels]
    if any(w in t for t in labels_upper for w in _LOGIN_BONUS_BLOCKED):
        return None
    if any(t in ("OK", "はい", "いいえ", "閉じる") for t in labels_upper):
        return None
    if any(_has_non_ticket_gacha(t) for t in labels):
        return None
    bonuses = [
        e for e in v.elements
        if norm(e.text) == "ログインボーナス" and e.kind in ("text", "icon")
    ]
    return bonuses[0] if len(bonuses) == 1 else None


def _norm_wednesday(text: str) -> str:
    return norm(text).replace("每", "毎")


_PERIOD_BANNER_RE = re.compile(
    r"^開催期間[:：]?(?:\d{4}/\d{1,2}/\d{1,2}(?:\d{1,2}:\d{2})?[〜~ー\-])?"
    r"\d{4}/\d{1,2}/\d{1,2}\d{1,2}:\d{2}まで$"
)
_REWARD_QTY_RE = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)$")
_KATAKANA_ONLY_RE = re.compile(r"^[\u30A1-\u30FA]+$")
_CAMPAIGN_LOGIN_BLOCKED = tuple(
    dict.fromkeys(
        (
            *_RETURN_TO_TITLE_BLOCKED,
            *_LOGIN_BONUS_BLOCKED,
            "お知らせ", "詳細", "規約", "データ連携", "タイトル",
            "エラー", "不具合", "アンケート", "ミッション", "プレゼント",
            "プロデュース", "コンテスト", "ホーム",
            "閉じる", "戻る", "はい", "いいえ", "キャンセル",
        )
    )
)


def _fold_login_bonus_kana(text: str) -> str:
    s = re.sub(r"[ー\-−―ｰ─—]", "", norm(text))
    nfd = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in nfd if ch not in ("\u3099", "\u309a"))


_LOGIN_BONUS_FOLDED_TARGET = _fold_login_bonus_kana("ログインボーナス")


def _is_fuzzy_login_bonus_header(text: str) -> bool:
    """Match stylized OCR readings of `ログインボーナス` (e.g. `ロブインポケス`) strictly."""
    folded = _fold_login_bonus_kana(text)
    if not (6 <= len(folded) <= 9) or not _KATAKANA_ONLY_RE.match(folded):
        return False
    return edit_distance(folded, _LOGIN_BONUS_FOLDED_TARGET) <= 2


def _campaign_login_bonus_anchor(v, guard=None):
    """Return the unique fuzzy `ログインボーナス` header on a stylized campaign login bonus screen.

    Requires:
    - No open dialog and no interactive buttons (at most one `dim` `開催期間:YYYY/MM/DD...まで` pill).
    - Zero danger classification (`guard.classify(v).dangerous` is False) and zero blocked
      spend/gacha/shop/announcement/modal/navigation tokens anywhere on screen.
    - Exactly one `開催期間:...まで` date-range banner (`text`/`icon` or `dim` `button`).
    - Exactly one fuzzy `ログインボーナス` header (`text`/`icon`) positioned strictly above
      and horizontally overlapping the `開催期間` banner.
    - At least one numeric reward quantity (`text`/`icon`) strictly below the `開催期間` banner.
    """
    if v.dialog:
        return None
    buttons = v.all("button")
    if any(b.state != "dim" or not _PERIOD_BANNER_RE.match(norm(b.text)) for b in buttons):
        return None
    labels = [norm(e.text) for e in v.elements if norm(e.text)]
    if not labels:
        return None
    labels_upper = [t.upper() for t in labels]
    if any(t in ("OK", "はい", "いいえ", "閉じる") for t in labels_upper):
        return None
    if any(w in t for t in labels_upper for w in _CAMPAIGN_LOGIN_BLOCKED):
        return None
    periods = [
        e for e in v.elements
        if (e.kind in ("text", "icon") or (e.kind == "button" and e.state == "dim"))
        and _PERIOD_BANNER_RE.match(norm(e.text))
    ]
    if len(periods) != 1:
        return None
    period = periods[0]
    px0, px1 = period.box[0], period.box[0] + period.box[2]
    headers = [
        e for e in v.elements
        if e.kind in ("text", "icon")
        and _is_fuzzy_login_bonus_header(e.text)
        and e.centre[1] < period.centre[1]
        and min(e.box[0] + e.box[2], px1) > max(e.box[0], px0)
    ]
    if len(headers) != 1:
        return None
    has_reward_qty = any(
        e.kind in ("text", "icon")
        and e.centre[1] > period.centre[1]
        and _REWARD_QTY_RE.match(norm(e.text))
        for e in v.elements
    )
    if not has_reward_qty:
        return None
    if guard is None:
        from gk.agent import produce_guard
        if produce_guard.classify_danger(v).dangerous:
            return None
    elif guard.classify(v).dangerous:
        return None
    return headers[0]


def _wednesday_login_items_valid(items) -> bool:
    """Return True only for a verified buttonless, dialogless `学マ水曜日`
    (`毎週水曜日は学マスの日` + `開催期間`) free login-bonus overlay (including free
    `ガシャチケット`/`ガチャチケット` rewards) with zero spend, pull, purchase, shop,
    billing, destructive, modal-control, or non-ticket gacha cues anywhere on screen."""
    has_period = False
    wednesday_headers = 0
    for text, kind, _state, _box in items:
        if kind in ("dialog", "button"):
            return False
        t = norm(text)
        if not t:
            continue
        tu = t.upper()
        if tu in ("OK", "はい", "いいえ", "閉じる", "開始する"):
            return False
        if any(w in tu for w in _WEDNESDAY_LOGIN_BLOCKED):
            return False
        if _has_non_ticket_gacha(t):
            return False
        if kind in ("text", "icon"):
            if "開催期間" in t:
                has_period = True
            if "毎週水曜日は学マスの日" in _norm_wednesday(t):
                wednesday_headers += 1
    return has_period and wednesday_headers == 1


def sanitize_wednesday_ticket_items(items):
    """Rewrite verified `学マ水曜日` free `ガシャチケット`/`ガチャチケット` reward labels
    to `チケット` before Rust guard evaluation, strictly fail-closed on any disqualifier."""
    if not any(
        kind in ("text", "icon")
        and ("ガシャチケット" in norm(text) or "ガチャチケット" in norm(text))
        for text, kind, _state, _box in items
    ):
        return items
    if not _wednesday_login_items_valid(items):
        return items
    return [
        (
            _GACHA_TICKET_RE.sub("チケット", text) if kind in ("text", "icon") else text,
            kind,
            state,
            box,
        )
        for text, kind, state, box in items
    ]


def _wednesday_login_anchor(v):
    if v.dialog:
        return None
    items = [(e.text or "", e.kind, e.state or "", e.box) for e in v.elements]
    if not _wednesday_login_items_valid(items):
        return None
    headers = [
        e for e in v.elements
        if e.kind in ("text", "icon") and "毎週水曜日は学マスの日" in _norm_wednesday(e.text)
    ]
    return headers[0] if len(headers) == 1 else None


_TITLE_SKIP_TOKENS = (
    "プロデューサーID",
    "タップで表示",
    "データ連携",
    "データ引き継ぎ",
    "メニュー",
    "メニュ",
    "キャッシュ",
    "VER.",
    "UID",
    "BANDAI",
    "NAMCO",
    "CRIWARE",
    "QUALIARTS",
    "ENTERTAINMENT",
    "©",
)
_TITLE_WAIT_TOKENS = (
    "LOADING",
    "CONNECTING",
    "ダウンロード",
    "セットアップ",
    "通信中",
    "エラー",
    "メンテナンス",
    "不具合",
)


def _title_start_target(v):
    """Return the safe tap target on the Title Screen (`TAP TO START` or centered title logo), or None."""
    if v.dialog or not is_title(v):
        return None
    choices = [
        e for e in v.elements
        if norm(e.text).upper().strip("+◇✦◆・⋆*/") in ("タップしてスタート", "TAPTOSTART", "タップでスタート")
    ]
    if len(choices) == 1:
        return choices[0]
    if v.all("button"):
        return None
    compact_upper = "".join(norm(e.text).upper() for e in v.elements if norm(e.text))
    if any(w in compact_upper for w in _RETURN_TO_TITLE_BLOCKED):
        return None
    if any(w in compact_upper for w in _TITLE_WAIT_TOKENS):
        return None
    from gk.agent import produce_guard
    if produce_guard.classify_danger(v).dangerous:
        return None
    candidates = [
        e for e in v.elements
        if e.kind == "text"
        and norm(e.text)
        and 0.20 < e.centre[1] < 0.85
        and 0.15 < e.centre[0] < 0.85
        and not any(tok in norm(e.text).upper() for tok in _TITLE_SKIP_TOKENS)
    ]
    if not candidates:
        return None
    idolmaster = [e for e in candidates if "IDOLM@STER" in norm(e.text).upper()]
    if len(idolmaster) == 1:
        return idolmaster[0]
    return max(candidates, key=lambda e: e.box[2] * e.box[3])


def step(v):
    if (target:=interruption(v)):
        return "reset", target
    if (dl_confirm := _data_download_confirm_button(v)) is not None:
        return "data_download", dl_confirm
    labels=[norm(e.text) for e in v.elements]
    labels_upper=[t.upper() for t in labels]
    bonuses=[e for e in v.elements if norm(e.text)=="ログインボーナス" and e.kind in ("text","icon")]
    has_login_cue=(
        any("LOGINBONUS" in t for t in labels_upper)
        or (any("LOGIN" in t for t in labels_upper) and any("BONUS" in t for t in labels_upper))
        or any("日ログインまで" in t for t in labels)
    )
    if (len(bonuses)==1 and has_login_cue
            and not v.dialog and not any("購入" in t or "消費" in t or "交換" in t or "引く" in t for t in labels)
            and not any(_has_non_ticket_gacha(t) for t in labels)):
        return "login",bonuses[0]
    if (bonus_anchor := _login_bonus_overlay_anchor(v)) is not None:
        return "login", bonus_anchor
    if (campaign_anchor := _campaign_login_bonus_anchor(v)) is not None:
        return "login", campaign_anchor
    if (wed_anchor := _wednesday_login_anchor(v)) is not None:
        return "login", wed_anchor
    if (title_target := _title_start_target(v)) is not None:
        return "title", title_target
    if not any(w in t for t in labels for w in _POPUP_BLOCKED):
        if not v.dialog:
            nexts=[
                e for e in v.elements
                if e.state!="dim"
                and norm(e.text).upper().strip("+◇✦◆・⋆*/") in ("タップで次へ","TAPで次へ","TAPTONEXT")
            ]
            if len(nexts)==1:
                return "tap_next",nexts[0]
        closes=[
            e for e in v.all("button")
            if e.state!="dim" and norm(e.text).upper() in ("閉じる","×閉じる","X閉じる","メ閉じる")
        ]
        if len(closes)==1 and (v.dialog or any(w in t for t in labels for w in _POPUP_NOTICE)):
            return "notice_close",closes[0]
    return None


_POLL_SLEEP_S = 0.5
_DOWNLOAD_POLL_SLEEP_S = 2.0
_DEFAULT_DEADLINE_S = 180.0
_DOWNLOAD_MAX_CAP_S = 1200.0
_DANGER_CONFIRM_READS = 3
_DANGER_RECHECK_SLEEP_S = 1.0


def _prior_rollover_matches(root, st, *, is_final=False):
    from gk.agent import produce as p

    root = Path(root)
    sources = list(getattr(st, "campaign_sources", None) or ())
    if not sources or not getattr(st, "campaign_origin", None):
        return False
    for idx in range(len(sources) - 1, -1, -1):
        seg = sources[idx]
        if not seg or Path(seg).name != seg:
            continue
        rev_path = root / "produce" / "reviews" / f"{seg}.rollover.json"
        if not rev_path.is_file():
            continue
        try:
            marker = json.loads(rev_path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(marker, dict) or marker.get("origin") != st.campaign_origin:
            continue
        if is_final:
            if marker.get("mode") == "midrun" or not marker.get("trace"):
                continue
        elif marker.get("mode") != "midrun" or marker.get("week") != st.week:
            continue
        after_ok = True
        for after_seg in sources[idx + 1:]:
            if not after_seg or Path(after_seg).name != after_seg:
                after_ok = False
                break
            after_path = runs_dir(root) / f"{after_seg}.json"
            if not after_path.is_file():
                after_ok = False
                break
            try:
                after_doc = json.loads(after_path.read_text())
            except (OSError, ValueError):
                after_ok = False
                break
            if any(
                ev.get("planned_tap") and not p._is_reopen_label((ev["planned_tap"] or {}).get("label") or "")
                for ev in (after_doc.get("history") or [])
            ):
                after_ok = False
                break
        if after_ok:
            return True
    return False


def can_resume_entry(root, source, view):
    from gk.agent import produce as p

    if not source or Path(source).name != source:
        return False
    root = Path(root)
    if interruption(view) or is_title(view) or is_data_download_prompt(view):
        return True
    ev = step(view)
    if ev is not None and ev[0] == "login":
        return True
    if (root / "produce" / "reviews" / f"{source}.rollover.json").exists():
        return True
    if not (
        ev is not None
        or p._has_loading_text(view)
        or p._is_loading_or_transition_scene(view)
    ):
        return False
    run_path = runs_dir(root) / f"{source}.json"
    if not run_path.is_file():
        return False
    try:
        row = json.loads(run_path.read_text())
    except (OSError, ValueError):
        return False
    is_final = (
        row.get("status") == "failed"
        and row.get("week") == row.get("total_weeks")
        and (row.get("history") or [{}])[-1].get("screen") == "lesson_or_exam"
    )
    tmp_st = p.ProduceState(
        run_id="probe",
        scenario=str(row.get("scenario") or "初"),
        difficulty=str(row.get("difficulty") or "legend"),
        idol=str(row.get("idol") or ""),
        plan=str(row.get("plan") or ""),
        dry_run=bool(row.get("dry_run", False)),
    )
    try:
        campaign_state.restore(root, tmp_st, expected_id=source, interrupted_battle=is_final)
    except (OSError, ValueError, KeyError, TypeError):
        if not row.get("campaign_origin") or not row.get("week"):
            return False
        tmp_st.campaign_origin = row.get("campaign_origin")
        tmp_st.week = row.get("week")
        sources = list(row.get("campaign_sources") or [])
        if not sources or sources[-1] != source:
            sources.append(source)
        tmp_st.campaign_sources = sources
    return _prior_rollover_matches(root, tmp_st, is_final=is_final)


async def recover(r,root,st,guard,source,view):
    from gk.agent import produce as p
    home_only = source is None
    is_final = False
    info = None
    mark = None
    if home_only:
        if not (
            interruption(view)
            or (not view.dialog and is_title(view))
            or ((ev0 := step(view)) is not None and ev0[0] in ("login", "data_download", "title"))
        ):
            raise ValueError("expected exact return-to-title interruption")
    else:
        if not source or Path(source).name!=source:
            raise ValueError("invalid campaign source")
        row=json.loads((runs_dir(root)/(source+".json")).read_text())
        is_final=(
            row.get("status")=="failed"
            and row.get("week")==row.get("total_weeks")
            and (row.get("history") or [{}])[-1].get("screen")=="lesson_or_exam"
        )
        if is_final:
            campaign_state.restore(root,st,expected_id=source,interrupted_battle=True)
            info=evidence(root,st,source)
        else:
            campaign_state.restore(root,st,expected_id=source,interrupted_battle=False)
            info=midrun_evidence(root,st,source)
        mark=root/"produce"/"reviews"/(source+".rollover.json")
        if mark.exists():
            if json.loads(mark.read_text())!=info:
                raise ValueError("day-change checkpoint differs")
        elif not (
            interruption(view)
            or is_data_download_prompt(view, guard=guard)
            or (not is_final and is_title(view))
            or (not is_final and (ev0 := step(view)) is not None and ev0[0] == "login")
            or (
                _prior_rollover_matches(root, st, is_final=is_final)
                and (step(view) is not None or p._has_loading_text(view) or p._is_loading_or_transition_scene(view))
            )
        ):
            raise ValueError("expected exact day-change screen")
        st._reopened_from_title = True
    login_taps=0
    notice_taps=0
    reset_taps=0
    title_taps=0
    download_taps=0
    last_reset_ts=None
    last_reset_mono=None
    last_title_ts=None
    last_title_mono=None
    last_download_ts=None
    last_download_mono=None
    blank=0
    danger_streak=0
    started_mono=time.monotonic()
    deadline=started_mono+_DEFAULT_DEADLINE_S
    max_deadline=started_mono+_DOWNLOAD_MAX_CAP_S
    non_download_iters=0

    def _cooldown_ready(view_ts,last_view_ts,last_mono,cooldown=4.0):
        if last_view_ts is None or last_mono is None:
            return True
        return (view_ts-last_view_ts>=cooldown) or (time.monotonic()-last_mono>=cooldown)

    def _after_sleep_min_ts(base_ts,slept):
        if slept<0.05:
            return base_ts
        if hasattr(getattr(r,"service",None),"request_read") and abs(time.time()-base_ts)<60.0:
            return max(base_ts,time.time())
        return base_ts

    while non_download_iters<300:
        if time.monotonic()>=deadline:
            break
        if guard.classify(view).dangerous:
            non_download_iters+=1
            danger_streak+=1
            if danger_streak>=_DANGER_CONFIRM_READS:
                raise ValueError("unsafe transition")
            t_sleep0=time.monotonic()
            await asyncio.sleep(_DANGER_RECHECK_SLEEP_S)
            min_ts=_after_sleep_min_ts(view.ts,time.monotonic()-t_sleep0)
            if time.monotonic()>=deadline:
                break
            view=await r.scene(lambda v,_min=min_ts:v.ts>_min,"recheck dangerous transition",timeout=18)
            continue
        danger_streak=0
        event=step(view)
        can_tap=bool(event) and (
            login_taps<8 if event[0]=="login"
            else notice_taps<8 if event[0] in ("tap_next","notice_close")
            else (reset_taps<2 and _cooldown_ready(view.ts,last_reset_ts,last_reset_mono)) if event[0]=="reset"
            else (title_taps<3 and _cooldown_ready(view.ts,last_title_ts,last_title_mono)) if event[0]=="title"
            else (download_taps<2 and _cooldown_ready(view.ts,last_download_ts,last_download_mono)) if event[0]=="data_download"
            else False
        )
        tapped=False
        is_active_download=False
        min_ts=view.ts
        if can_tap:
            label,target=event
            fresh=await r.scene(lambda v:v.ts>view.ts and (label!="title" or bool(step(v)) or not is_title(v)),"verify daily reset control",timeout=35)
            again=step(fresh)
            same_text=(
                again is not None
                and norm(again[1].text).upper().replace("ヘ","へ").lstrip("×Xメ")
                == norm(target.text).upper().replace("ヘ","へ").lstrip("×Xメ")
                if label=="reset"
                else (
                    again is not None
                    and (
                        _norm_wednesday(again[1].text) == _norm_wednesday(target.text)
                        or (
                            _is_fuzzy_login_bonus_header(again[1].text)
                            and _is_fuzzy_login_bonus_header(target.text)
                        )
                    )
                ) if label=="login"
                else (again is not None and norm(again[1].text)==norm(target.text))
            )
            if (not again or again[0]!=label or (label!="title" and not same_text)
                    or guard.classify(fresh).dangerous):
                view=fresh
                continue
            if st.dry_run:
                return fresh
            if mark is not None and not mark.exists():
                mark.parent.mkdir(exist_ok=True,parents=True)
                with mark.open("x") as out:
                    json.dump(info,out)
            tap_reason=(
                "confirm guarded data download" if label=="data_download"
                else "return from interruption to Home" if home_only
                else "return from daily reset to the existing final" if is_final
                else "return from daily reset to Produce"
            )
            await p.guarded_tap(
                r,
                guard,
                fresh,
                again[1],
                tap_reason,
                capability={"kind": "retry_network" if label == "data_download" else "recover_title"},
                allow_unknown_dialog=(label=="data_download"),
                state=st,
                data_dir=root,
            )
            if label=="login":
                login_taps+=1
                sleep_s=1.5
            elif label in ("tap_next","notice_close"):
                notice_taps+=1
                sleep_s=1.0
            elif label=="reset":
                reset_taps+=1
                last_reset_ts=fresh.ts
                last_reset_mono=time.monotonic()
                sleep_s=1.5
            elif label=="data_download":
                download_taps+=1
                last_download_ts=fresh.ts
                last_download_mono=time.monotonic()
                sleep_s=1.5
            else:
                title_taps+=1
                last_title_ts=fresh.ts
                last_title_mono=time.monotonic()
                sleep_s=1.5
            t_sleep0=time.monotonic()
            await asyncio.sleep(sleep_s)
            min_ts=_after_sleep_min_ts(fresh.ts,time.monotonic()-t_sleep0)
            tapped=True
            blank=0
            view=fresh
        elif not event:
            is_active_download = any(
                t in norm(e.text) for e in view.elements for t in ("ダウンロード", "セットアップ")
            )
            downloading = (
                p._has_loading_text(view)
                or p._is_loading_or_transition_scene(view)
                or is_active_download
            )
            if is_active_download:
                deadline = min(max_deadline, max(deadline, time.monotonic() + _DEFAULT_DEADLINE_S))
            kind=p.inspect_produce_screen(view,guard=guard).kind
            if (
                not downloading
                and not p._has_system_interrupt_text(view)
                and (
                    (
                        home_only
                        and (
                            (not view.dialog and view.is_home and kind == "lobby")
                            or p._campaign_reopen(view)
                        )
                    )
                    or (
                        not home_only
                        and (
                            p._campaign_reopen(view)
                            or kind in ("result","exam_ranking")
                            or (
                                not is_final
                                and kind in ("week_schedule","card_pick","drink_pick","event_choice",
                                             "popup_reward","upgrade_pick","change_pick","consult")
                            )
                        )
                    )
                )
            ):
                return view
            if (
                view.elements
                and not downloading
                and not is_title(view)
            ):
                blank+=1
                if blank>=10:
                    raise ValueError("unrecognized daily transition")
        if not is_active_download:
            non_download_iters+=1
        if not tapped:
            poll_sleep = (
                max(_POLL_SLEEP_S, _DOWNLOAD_POLL_SLEEP_S)
                if is_active_download and _POLL_SLEEP_S > 0
                else _POLL_SLEEP_S
            )
            if poll_sleep>0:
                t_sleep0=time.monotonic()
                await asyncio.sleep(poll_sleep)
                min_ts=_after_sleep_min_ts(min_ts,time.monotonic()-t_sleep0)
        if time.monotonic()>=deadline:
            break
        wait_s = 30 if p._has_loading_text(view) or is_active_download or any(
            t in norm(e.text) for e in view.elements for t in ("ダウンロード", "セットアップ")
        ) else 18
        view=await r.scene(lambda v,_min=min_ts:v.ts>_min,"wait for same final after daily change",timeout=wait_s)
    raise ValueError("daily transition unresolved")


async def recover_to_home(r, view, *, guard=None):
    """Recover from a guarded return-to-title interruption, Title Screen, or data-download prompt to Home.

    Raises `actions.Failed` if the screen is dangerous or `recover()` cannot reach Home.
    """
    from types import SimpleNamespace
    from gk.agent import produce_guard
    from gk.agent.actions import Failed

    guard = guard or produce_guard.ProduceGuard()
    if guard.classify(view).dangerous:
        raise Failed(f"refusing to recover dangerous interruption on {view.name}")
    try:
        return await recover(
            r,
            None,
            SimpleNamespace(dry_run=False),
            guard,
            None,
            view,
        )
    except ValueError as err:
        raise Failed(f"return-to-title recovery failed on {view.name}: {err}") from err


def completed(v):
    labels="".join(norm(e.text) for e in v.elements if e.kind in ("text","button"))
    return (not v.dialog and "プロデュース完了" in labels and "PLV" in labels.upper()
            and ("履歴" in labels or "アチーブメント" in labels))


def completion_next(v,frame):
    """Accept a clipped 次 label only on the completed Produce summary."""
    import cv2
    if not completed(v):
        return None
    choices=[e for e in v.all("button") if norm(e.text) in ("次","次へ") and e.state=="primary"]
    if len(choices)!=1:
        return None
    target=choices[0]
    history=[e for e in v.elements if "履歴" in norm(e.text) and e.centre[0]>target.centre[0]
             and abs(e.centre[1]-target.centre[1])<target.box[3]]
    if len(history)!=1:
        return None
    height,width=frame.shape[:2]
    x,y,w,h=(round(a*b) for a,b in zip(target.box,(width,height,width,height)))
    if not (0<=x<x+w<=width and 0<=y<y+h<=height and 2.3<w/h<4.5):
        return None
    orange=cv2.inRange(cv2.cvtColor(frame[y:y+h,x:x+w],cv2.COLOR_BGR2HSV),(4,160,215),(24,255,255))
    if (orange>0).mean()<.60:
        return None
    return target


def restore_completed(root,state,source):
    records=campaign_state.segments(root,state)
    if not records or records[-1]["run_id"]!=source:
        raise ValueError("not the latest result")
    last=records[-1]
    if (not campaign_state._identity(last,state) or last["status"]!="stopped"
            or not last["post_produce"] or not last["memory_generated"] or last["dry_run"]
            or last["week"]!=last["total_weeks"] or not last["final_score"]
            or len(last["history"])<2 or not last.get("campaign_origin")
            or any(e["screen"]!="result" or e.get("planned_tap") is not None for e in last["history"][-2:])):
        raise ValueError("not a verified pending completion")
    from gk.agent.produce import ProduceState
    if state.campaign_origin and state.campaign_origin != last["campaign_origin"]:
        raise ValueError("different campaign already attached")
    lineage = campaign_state._lineage(records, state)
    restored=ProduceState.from_dict(last)
    campaign_state.restore_inventory(state, restored, last)
    state.prior_history = [event for row in lineage for event in row.get("history", [])]
    state.resume_evidence = dict(restored.resume_evidence or {}, segment=source, drinks="persisted")
    state.final_rank,state.final_score=last.get("final_rank"),last["final_score"]
    state.post_produce=state.memory_generated=True
    state.campaign_origin=last["campaign_origin"]
    state.campaign_parent=source
    state.campaign_sources=[row["run_id"] for row in lineage]
    state.weekly_forecasts=restored.weekly_forecasts


def completed_trace(root, trace):
    """A day change can bypass the normal end marker. Ignore only an attested completed trace."""
    if not trace or Path(trace).name!=trace:
        return False
    root=Path(root)
    for marker in (root/"produce"/"reviews").glob("*.rollover.json"):
        try:
            info=json.loads(marker.read_text())
            if info.get("trace")!=trace or marker.name!=info["source"]+".rollover.json":
                continue
            for path in runs_dir(root).glob("*.json"):
                if path.stat().st_mtime<marker.stat().st_mtime:
                    continue
                result=json.loads(path.read_text())
                if (result.get("campaign_origin")==info["origin"] and
                        info["source"] in result.get("campaign_sources",[]) and result.get("status")=="done"
                        and not result.get("dry_run") and result.get("final_score") and result.get("memory_generated")):
                    return True
        except (KeyError,ValueError,TypeError,OSError):
            continue
    return False


async def observe_exit(run, summary_ts):
    """A bounded, read-only receipt, independent of completion and any future launch."""
    from gk.agent.actions import Failed
    from gk.agent.produce import classify_produce_screen

    def returned(view):
        return (view.ts > summary_ts and view.is_home and not completed(view)
                and classify_produce_screen(view) == "lobby")

    try:
        home = await run.scene(returned, what="Home after Produce")
    except (Failed, TimeoutError):
        return {"observed": False, "summary_ts": summary_ts}
    if not returned(home):
        return {"observed": False, "summary_ts": summary_ts}
    return {"observed": True, "summary_ts": summary_ts, "home_ts": home.ts,
            "controls": [home.find("プロデュース").text, (home.find("ミッション") or home.find("プレゼント")).text]}

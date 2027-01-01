"""Reading a `scene` message: finding elements by OCR-tolerant text, and what the home screen shows."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

# Simplified/traditional Chinese forms PP-OCR (trained mostly on Chinese) returns for Japanese kanji.
# Keep in sync with `crates/gk-produce-ui/src/ocr_norm.rs::fix_ocr_char` (+ `减`→`減` Python OCR fix).
OCR_FIXES = str.maketrans({"费": "費", "爱": "愛", "联": "取", "值": "値", "增": "増", "减": "減", "强": "強", "气": "気",
                           "择": "択", "续": "続", "选": "選", "动": "動", "复": "複", "别": "別", "絕": "絶",
                           "黑": "黒", "换": "換"})
KATA_TA = re.compile(r"(?<=[\u30A0-\u30FF])夕|夕(?=[\u30A0-\u30FF])")


def fix_ocr(text: str) -> str:
    """Undo PP-OCR's usual confusions in Japanese text, keeping spacing (unlike `norm`)."""
    return KATA_TA.sub("タ", text.translate(OCR_FIXES))
TIMER = re.compile(r"\d{1,2}:\d{2}(:\d{2})?")
PERCENT = re.compile(r"(\d{1,3})\s*%")


def norm(text: str | None) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", fix_ocr(text or "")))


def like(text: str, word: str) -> bool:
    """OCR-tolerant match: `word` appears in `text`, or the two are close."""
    t, w = norm(text), norm(word)
    return bool(t) and (w in t or SequenceMatcher(None, t, w).ratio() >= 0.7)


def _parse_fill(raw: object) -> tuple[int, int, int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        try:
            r, g, b = (int(v) for v in raw)
        except (TypeError, ValueError):
            return None
        if 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255:
            return (r, g, b)
    return None


@dataclass
class El:
    kind: str
    box: tuple[float, float, float, float]  # normalised x, y, w, h
    text: str = ""
    state: str = ""
    badge: bool = False
    tile_class: str = ""
    score: float | None = None
    ref: dict | None = None
    fill: tuple[int, int, int] | None = None

    @classmethod
    def from_xyxy(cls, kind: str, x0: float, y0: float, x1: float, y1: float, text: str = "", state: str = "") -> El:
        return cls(kind, (x0, y0, x1 - x0, y1 - y0), text, state)

    @property
    def x0(self) -> float: return self.box[0]
    @property
    def y0(self) -> float: return self.box[1]
    @property
    def w(self) -> float: return self.box[2]
    @property
    def h(self) -> float: return self.box[3]
    @property
    def x1(self) -> float: return self.box[0] + self.box[2]
    @property
    def y1(self) -> float: return self.box[1] + self.box[3]
    @property
    def cx(self) -> float: return self.box[0] + self.box[2] / 2
    @property
    def cy(self) -> float: return self.box[1] + self.box[3] / 2

    @property
    def centre(self) -> tuple[float, float]:
        return self.cx, self.cy

    def near(self, other: El, reach: float) -> bool:
        (ax, ay), (bx, by) = self.centre, other.centre
        return abs(ax - bx) <= reach and abs(ay - by) <= reach * 1.6


@dataclass
class View:
    """One scene, with the questions procedures ask of it."""

    elements: list[El]
    ts: float
    size: tuple[int, int] | None = None

    @classmethod
    def parse(cls, scene: dict) -> View:
        els = [
            El(
                e["kind"],
                tuple(e["box"]),
                e.get("text") or "",
                e.get("state") or "",
                bool(e.get("badge", False)),
                str(e.get("class") or (e.get("ref") or {}).get("kind") or ""),
                float(e["score"]) if e.get("score") is not None else None,
                dict(e["ref"]) if isinstance(e.get("ref"), dict) else None,
                _parse_fill(e.get("fill")),
            )
            for e in scene.get("elements", [])
        ]
        raw_size = scene.get("size")
        size = (
            (int(raw_size[0]), int(raw_size[1]))
            if isinstance(raw_size, (list, tuple)) and len(raw_size) == 2
            else None
        )
        return cls(els, scene.get("ts", 0.0), size=size)

    def find(self, word: str, kinds: tuple[str, ...] = ("icon", "button", "text")) -> El | None:
        """The element reading `word`: an exact reading first, else the first OCR-tolerant match."""
        found = [e for e in self.elements if e.kind in kinds and like(e.text, word)]
        return next((e for e in found if norm(e.text) == norm(word)), found[0] if found else None)

    def all(self, kind: str) -> list[El]:
        return [e for e in self.elements if e.kind == kind]

    @property
    def dialog(self) -> El | None:
        return next((e for e in self.elements if e.kind == "dialog"), None)

    @property
    def title(self) -> str:
        """The screen-name pill at the top left of every sub-screen."""
        return "".join(e.text for e in self.elements if e.kind in ("button", "text") and e.box[1] < 0.07
                       and e.box[0] < 0.45)

    @property
    def is_home(self) -> bool:
        return not self.dialog and bool(self.find("プロデュース")) and bool(self.find("ミッション") or self.find("プレゼント"))

    @property
    def name(self) -> str:
        if self.dialog:
            return f"dialog 「{self.dialog.text}」"
        return "home" if self.is_home else f"「{self.title or '?'}」"

    def badged(self, label: El) -> bool:
        return label.badge or any(e.badge and e.near(label, 0.08) for e in self.elements)

    def dialog_buttons(self) -> list[El]:
        d = self.dialog
        return [e for e in self.elements if d and e.kind in ("button", "icon") and e.box[1] >= d.box[1]]


@dataclass
class Home:
    """What the home screen's side buttons say: badges, the 活動費 fill and the お仕事 timer."""

    labels: dict[str, El] = field(default_factory=dict)
    presents: bool = False
    missions: bool = False
    work_timer: str | None = None
    work_badge: bool = False
    fee: int | None = None

    @classmethod
    def read(cls, v: View) -> Home:
        h = cls()
        for word, key in (("プレゼント", "presents"), ("ミッション", "missions"), ("お仕事", "work"), ("活動費", "fee")):
            if label := v.find(word):
                h.labels[key] = label
        if p := h.labels.get("presents"):
            h.presents = v.badged(p)
        if m := h.labels.get("missions"):
            h.missions = v.badged(m)
        if w := h.labels.get("work"):
            h.work_badge = v.badged(w)
            timer = next((e for e in v.elements if e.near(w, 0.1) and TIMER.search(e.text)), None)
            h.work_timer = TIMER.search(timer.text).group(0) if timer else None
        if f := h.labels.get("fee"):
            for e in v.elements:
                if e.near(f, 0.1) and (m := PERCENT.search(norm(e.text))):
                    h.fee = int(m.group(1))
        return h

    def hints(self) -> dict[str, str]:
        """One short status per procedure, for the Actions tab."""
        out = {"presents": "waiting" if self.presents else "none",
               "missions": "rewards" if self.missions else "none",
               "work": "done" if self.work_badge or ("work" in self.labels and not self.work_timer)
               else (self.work_timer or "—")}
        if self.fee is not None:
            out["fee"] = f"{self.fee}%"
        return out


def nav_home_from_menu(menu: El) -> El:
    """Derive the bottom-left nav pill's home icon from the detected bottom-right menu icon anchor."""
    mx, my, mw, mh = menu.box
    hx = max(0.0, 1.0 - mx - mw) + mw * 0.3
    return El("icon", (hx, my, mw, mh), "home")

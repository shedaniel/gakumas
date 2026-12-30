"""Skill-card effect text → a typed effect model.

The P図鑑 catalogue (`data/zukan/zukan.json`) holds each card's effect lines as OCR'd Japanese. This
module cleans the OCR noise (`normalise`), then reads every line with a left-to-right cursor: a line is a
sequence of items (`パラメータ+6` `好調2ターン` …), and a prefix such as `…の場合、`, `次のターン、` or
`以降、ターン開始時、` takes the rest of the line as its body. Whatever no rule reads stays as
`Unknown(text)` so coverage can be measured (tools/exam/coverage.py).

Resource names used throughout (State has a field of each):

    genki 元気   impression 好印象   focus 集中   motivation やる気   good 好調 (turns)
    perfect 絶好調 (turns)   fullpower 全力値   stamina 体力   enthusiasm 熱意
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

RES = {
    "元気": "genki", "好印象": "impression", "集中": "focus", "やる気": "motivation",
    "絶好調": "perfect", "好調": "good", "全力値": "fullpower", "体力": "stamina", "熱意": "enthusiasm",
}
RES_RE = "絶好調|好調|好印象|集中|やる気|全力値|元気|体力|熱意"
BUFF_STATUS = {"消費体力減少": "half_cost", "消費体力増加": "double_cost", "元気増加無効": "no_genki", "不調": "bad",
               "不安": "anxiety", "スランプ": "slump"}
STANCES = {"強気": "strength", "温存": "preserve", "全力": "fullpower", "のんびり": "leisure"}
STANCE_RE = "強気|温存|全力|のんびり"
_START = {"時": "turn_start", "後": "turn_drawn"}
TURN_TYPES = {"ボーカル": "vo", "ダンス": "da", "ビジュアル": "vi"}
N = r"(\d+(?:\.\d+)?)"


def _num(s: str) -> float | int:
    f = float(s)
    return int(f) if f.is_integer() else f


# ───────────────────────────── effect model ─────────────────────────────

class Effect:
    __slots__ = ()


@dataclass(frozen=True, slots=True)
class Unknown(Effect):
    text: str


@dataclass(frozen=True, slots=True)
class Score(Effect):
    """パラメータ+value, `times` hits. Each hit adds 集中×focus_mult (and 熱意×enth_mult); 好調's bonus is
    applied good_mult times. `fp_pct`: plus 累積全力値×fp_pct%. `per_used`: plus inc per n cards used."""
    value: int
    times: int = 1
    focus_mult: float = 1.0
    good_mult: float = 1.0
    enth_mult: float = 1.0
    fp_pct: int = 0
    per_used: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class ScorePct(Effect):
    """XのN%分パラメータ上昇. `res` may also be 'consumed_genki' or 'fullpower_total'. `per`: optional 'removed:<name>'."""
    res: str
    pct: float
    per: str = ""


@dataclass(frozen=True, slots=True)
class Gain(Effect):
    """res += amount. 元気 gains add やる気×mot_mult unless fixed (固定元気). `per_used`: +inc per n
    cards used this lesson."""
    res: str
    amount: float
    mot_mult: float = 1.0
    fixed: bool = False
    per_used: tuple[int, int] | None = None
    turns: int | None = None  # 熱意追加+N(Nターン)


@dataclass(frozen=True, slots=True)
class Consume(Effect):
    """XX消費N as an effect (inside triggers); as a card's own line it becomes a ResCost."""
    res: str
    amount: int


@dataclass(frozen=True, slots=True)
class SetRes(Effect):
    """元気を0にする (value) / 元気を半分にする (half=True)."""
    res: str
    value: int = 0
    half: bool = False


@dataclass(frozen=True, slots=True)
class MulRes(Effect):
    """好印象N倍."""
    res: str
    factor: float


@dataclass(frozen=True, slots=True)
class Convert(Effect):
    """dst += src×pct% (好調のN%分集中増加). src 'consumed_X' = X consumed this lesson."""
    src: str
    pct: float
    dst: str


@dataclass(frozen=True, slots=True)
class Heal(Effect):
    amount: int = 0
    pct_max: float = 0  # 最大体力のN%分体力回復


@dataclass(frozen=True, slots=True)
class LoseStamina(Effect):
    """最大体力のN%分固定体力消費 (no 元気 absorption)."""
    pct_max: float


@dataclass(frozen=True, slots=True)
class Buff(Effect):
    """A status. kind: half_cost / double_cost (turns), cost_cut (flat 消費体力削減, permanent),
    boost_<x> (X強化 %, multiplies X's score effect), gain_<x> (X増加量増加 %), add_<x> (X増加量追加 flat),
    score_boost (パラメータ上昇量増加 %), debuff_immune (回), debuff_cure, no_genki (turns),
    stance_lock (turns), pride (turns), enthusiasm_extend (turns), impression_extra (turns), whim (気まぐれ,
    turns), slump (スランプ, turns: no score), timid (弱気 stacks: 元気 gains −1 each), hand_down (手札減少 N cards,
    turns), metamorphosis (value 1 = メタモルフォーゼ(支度), 2 = (披露))."""
    kind: str
    value: float = 0
    turns: int | None = None
    per: str = ""  # optional scaling: e.g. "removed:SSR" (per matching card in 除外)


@dataclass(frozen=True, slots=True)
class Draw(Effect):
    n: int = 1


@dataclass(frozen=True, slots=True)
class ExtraPlay(Effect):
    n: int = 1


@dataclass(frozen=True, slots=True)
class ExtraTurn(Effect):
    n: int = 1


@dataclass(frozen=True, slots=True)
class Stance(Effect):
    """Change 指針. kind strength/preserve/fullpower/leisure; level 1 or 2."""
    kind: str
    level: int = 1


@dataclass(frozen=True, slots=True)
class Zone(Effect):
    """Deck manipulation. op:
    upgrade_hand, replace_hand, hold_pick (src, n), hold_hand, hold_self, unhold_to_hand, play_held,
    gen_sleepy (where, n), remove_sleepy, gen_upgraded_to_hand, gen_named (name, where),
    move_named (name, src→where, n), move_random (filter, n, where), play_random_hand (filter, n)."""
    op: str
    n: int = 1
    src: str = ""
    where: str = ""
    name: str = ""


@dataclass(frozen=True, slots=True)
class CardMod(Effect):
    """Change cards' values. scope: all/active/mental/hand/held/self/<effect tag>/<card name>; field:
    param/times/cost/genki/impression/fullpower_cost/cost_value; delta signed. `limit`: (N回まで)."""
    scope: str
    field: str
    delta: int
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class RepeatNext(Effect):
    """次に使用する(アクティブ|メンタル)スキルカード / <name>の効果をもうN回発動.
    Optional `filter`: '', 'active', 'mental', or 'name:<card>' (same as NextCost)."""
    n: int
    active_only: bool = False
    uses: int = 1
    turns: int | None = None
    filter: str = ""


@dataclass(frozen=True, slots=True)
class NextCost(Effect):
    """次に使用したスキルカードの消費体力をNにする(N回). Optional `filter`: '', 'active', 'mental', or 'name:<card>'."""
    value: int
    uses: int = 1
    filter: str = ""


@dataclass(frozen=True, slots=True)
class Cond:
    """A test on the state. kind is one of:
    res (res op value; for good/perfect `value` is turns), active (res > 0), inactive,
    stamina_pct (op value), stance (name, level or 0 any, negate), any_stance, turn_ge, turns_left_le,
    last_turn, turn_eq, trouble_ge, removed_ge, pile_ge, stance_count (name, op value), stance_changes,
    buff (name: a turn status in tbuff is on, negate), clear_pct_le, fullpower_total_ge, hand_named_ge (name, op, value), hand_trouble_ge (op, value), last_type (name active/mental: the card
    played before this one), turn_type (name vo/da/vi). res also takes 'score'; op is >= <= == < >."""
    kind: str
    res: str = ""
    op: str = ">="
    value: float = 0
    name: str = ""
    negate: bool = False


@dataclass(frozen=True, slots=True)
class If(Effect):
    cond: Cond
    then: tuple[Effect, ...]


@dataclass(frozen=True, slots=True)
class Delayed(Effect):
    """Fires `turns` turns later (1 = next turn) at turn start, or at that turn's end (at_end).
    turns=-1 means the final turn."""
    turns: int
    then: tuple[Effect, ...]
    at_end: bool = False


@dataclass(frozen=True, slots=True)
class Trigger(Effect):
    """以降、<event>、<then>. event: turn_start, turn_end, use (filter), used (filter), every_use (n,
    filter), gain (res, min), skip, cost_stamina, removed, stance_enter (name), fullpower_end,
    stance_change, move (where). limit: 以降N回まで. turns: 以降のNターンの間. cond: checked when it fires.
    until: the last turn it is active, counted from the stage start (P items' 開始Nターンの間有効)."""
    event: str
    then: tuple[Effect, ...]
    filter: str = ""
    n: int = 0
    limit: int | None = None
    turns: int | None = None
    cond: Cond | None = None
    until: int | None = None
    direct: bool = False  # 直接効果で: fires only from a played card's direct effects


@dataclass(frozen=True, slots=True)
class StageStart(Effect):
    """試験・ステージ開始時、<then> (P items): runs at the start of turn 1."""
    then: tuple[Effect, ...]


@dataclass(frozen=True, slots=True)
class Growth(Effect):
    """成長：<event>、自身の<mods>."""
    event: Trigger
    mods: tuple[CardMod, ...]


@dataclass(frozen=True, slots=True)
class Replay(Effect):
    """再演：<event>、自身を再使用(N回まで・ターン内N回まで)."""
    event: Trigger
    limit: int
    per_turn: int


# card-level items, lifted out of the effect list by `parse_card`
@dataclass(frozen=True, slots=True)
class UseCond(Effect):
    cond: Cond


@dataclass(frozen=True, slots=True)
class ResCost(Effect):
    res: str
    amount: int


@dataclass(frozen=True, slots=True)
class StaminaCostLine(Effect):
    value: int


@dataclass(frozen=True, slots=True)
class StartInHand(Effect):
    pass


@dataclass(frozen=True, slots=True)
class OnceLine(Effect):
    pass


# ───────────────────────────── normalisation ─────────────────────────────

_FIXES = [
    ("すベ", "すべ"), ("削减", "削減"), ("变更", "変更"), ("絕", "絶"), ("场合", "場合"), ("全カ", "全力"),
    ("增", "増"), ("费", "費"), ("值", "値"), ("强", "強"), ("气", "気"),
    ("择", "択"), ("续", "続"), ("选", "選"), ("动", "動"), ("复", "複"),
    ("体カ", "体力"), ("熟意", "熱意"), ("ランダな", "ランダムな"), ("を択し", "を選択し"),
    ("自身保留", "自身を保留"), ("レッス中", "レッスン中"), ("Ｔトラブル", "トラブル"), ("Tトラブル", "トラブル"),
    ("スキカード", "スキルカード"), ("スキルカド", "スキルカード"), ("スルカード", "スキルカード"),
    ("スルード", "スキルカード"), ("スカード", "スキルカード"), ("スカド", "スキルカード"), ("スルカ", "スキルカード"),
    ("スド", "スキルカード"), ("スキル力ード", "スキルカード"), ("アクティブスキルカドの", "アクティブスキルカードの"),
    ("カドの", "カードの"), ("ァクティブ", "アクティブ"), ("Aアクティブ", "アクティブ"), ("Mメンタル", "メンタル"),
    ("引<", "引く"), ("ロスキル", "スキル"), ("レッス内", "レッスン内"),
]


def normalise(line: str) -> str:
    s = line.translate(str.maketrans("（）％：＋－・，、", "()%:+-・,、"))
    s = re.sub(r"[\u2190-\u21ff\u2b00-\u2bff\U0001f000-\U0001faff\u2600-\u2669\u266b-\u27bf\u0370-\u04ff]", "", s)  # arrows, emoji: icons (not ♪, which card names use)
    s = s.replace("·", "・").replace("•", "・")
    s = re.sub(r"^\s*(国|回|口|の|に|以|C|M\)|M\]|M|N)\s+", "", s)
    s = re.sub(r"^口(?=好印象)", "", s)
    s = re.sub(r"\s+[A-Z]$", "", s)
    s = re.sub(r"\s+", "", s)
    for a, b in _FIXES:
        s = s.replace(a, b)
    s = re.sub(r"パラメー夕|パラメタ|パメータ|パメタ|パータ|パラメータ", "パラメータ", s)
    # the battle screen says スコア where P図鑑 says パラメータ (but スコアがN以上 is a test on the score)
    s = s.replace("スコア上昇量", "パラメータ上昇量").replace("分スコア上昇", "分パラメータ上昇").replace("スコア+", "パラメータ+")
    s = s.replace("ァクティブ", "アクティブ")
    s = re.sub(r"[夕タ][一\-ー]ン|夕[一\-ー]|夕-|(?<=\d)ター(?!ン)|ター(?=[目後開終追)）])|夕(?=[)）])", "ターン", s)
    s = s.replace("ターンン", "ターン").replace("分分", "分").replace("、口", "、")
    s = re.sub(r"^[-\d](?=好印象強化|元気\+)", "", s)
    s = re.sub(r"(?<!や)る気効果", "やる気効果", s)
    s = re.sub(r"\(\(", "(", s)
    # stray icon glyphs OCR'd as symbols
    s = re.sub(r"[🌸😊🌳®@?*?şû〜~`■□◆◇]", "", s)
    # an inline resource icon read as letters/katakana right before the resource name
    s = re.sub(r"(^|[、,)])(?:M|G|C|ビジュ?ア?ル|(?:ボーカル)+|(?:ダンス)+)(?=集中|好調|好印象|やる気|元気|消費体力|固定|ターン追加|スキルカード|パラメータ|スコア|以降)", r"\1", s)
    s = re.sub(r"(^|[、,)])(?:日|回|口|国|心|鸿)(?=集中|好調|好印象|やる気|元気|体力|気まぐれ|以降|消費体力|スキルカード|パラメータ|スコア|アクティブ|メンタル)", r"\1", s)
    # stray leading OCR icon glyphs before a condition / trigger start (never strip 非)
    s = re.sub(
        r"^[0-9A-Za-zに口の回日国心←→・`'\"+\s]+(?=好印象が|集中が|好調が|絶好調|やる気が|元気が|体力が|スコアが|直前に|以降の?|好調状態でない)",
        "", s,
    )
    s = re.sub(r"[×X]閉じる$", "", s)
    s = re.sub(r"使用[A-Z](?=時|後)", "使用", s)
    s = re.sub(r"(?<=[上下満]の場合)(?=[^、,（(])", "、", s)
    s = re.sub(r"(^|[、,])以降(?=[^、,の\d])", r"\1以降、", s)
    s = s.replace("体カ", "体力")
    s = s.replace("减", "減").replace("调", "調").replace("状能", "状態").replace("スキカー用数", "スキルカード使用数")
    s = re.sub(r"(?<=\d)[夕タ]ン|(?<=\d)タ-?(?=\))|(?<=[、,])[夕タ]ン(?=開始|終了)", "ターン", s)
    s = re.sub(r"(?<=[ぁ-んァ-ヶー一-龯])`(?=[ぁ-んァ-ヶー一-龯])", "", s)
    s = re.sub(r"^((?:集中|好調|好印象|やる気|元気|絶好調)がない)場合、", r"\1の場合、", s)  # the condition parser wants 「…の場合、」  # an icon read as ` inside a word (使`用数)
    s = re.sub(r"(?<=\+\d)×[一-龯]$|(?<=\d)×[一-龯]$", "", s)
    s = re.sub(r"(?<=\+\d)[三二一]?[A-Za-z]?$", "", s)
    s = re.sub(r"(?<=上昇|増加|回復|生成|移動)[三二一]$", "", s)  # …and after a closing verb (スコア上昇三)
    s = re.sub(r"(?<=[、,])の(?=好印象|集中|好調|やる気|元気|体力|スコア)", "", s)  # a stray の after a comma
    s = re.sub(r"(ターン(?:開始|終了)[時後])(?=[^、,）)])", r"\1、", s)  # a lost 、 after ターン終了時
    s = re.sub(r"(?<=\+\d)[^\d%)）回枚倍]$|(?<=\+\d\d)[^\d%)）回枚倍]$", "", s)  # one icon glyph after +N (+1国)
    s = re.sub(r"(?<=\d%)[^)）(（\d]$", "", s)  # …and after N% (増加80%国)
    s = re.sub(r"\([AM]\)?(?=[ァ-ヶ一-龯])|(?<![A-Z])[AM]\)(?=アクティブ|メンタル)|@|＠", "", s)  # icons read as (A), (A, (M), M), @ (not a rarity like (R))
    if not re.match(r"^\d+ターン目(?:の)?(?:ターン)?開始[時後]、", s):
        s = re.sub(r"(?<=[^+\d])\d+[タ夕][一\-ー]?ン?目(?!以降).*$|(?<=[+\d])\d[タ夕][一\-ー]?ン?目(?!以降).*$", "", s)  # the next row's 「Nターン目」 header glued on (やる気+105タ-目…, …引く11タ-目)
    s = re.sub(r"[\u00c0-\u024f]", "", s)  # Latin letters with marks (ş): icon noise  # a trailing ×国 (an icon)
    s = re.sub(r"^試験・ステ(?=メタモルフォーゼ)", "試験・ステージ開始後、", s)
    s = re.sub(r"^(国|回|M\)|M\]|M)(?=[぀-ヿ一-鿿])", "", s)
    s = re.sub(r"(?<=\S)[A-Z]$", "", s)
    s = re.sub(r"(\+\d+|ターン|\)|倍)[三二一EX=]+$", r"\1", s)
    s = s.replace("、回スキル", "、スキル").replace("再演:夕開始", "再演:ターン開始")
    # a P item's 「…の場合、」 can land on the line of the item above (stage 20): put it back
    s = re.sub(r"(?<=\d)場合、$", "", s)
    s = re.sub(r"^場合、(?=アクティブ|メンタル|スキルカード|ターン)", "", s)  # …or at the start of the item below
    s = re.sub(r"(^|[、,])[A-Za-z一-龯](?=ターン追加)", r"\1", s)  # an icon read as one letter/kanji (Gターン追加, 心ターン追加)
    s = re.sub(r"(?<=[)）\d])[A-Za-z]+$", "", s)  # icon junk read as letters after the closing (…回) (WAIAIN)
    s = s.replace("∞ターン", "99ターン")  # for the rest of the stage
    s = re.sub(r"(発動|移動|生成|強化)[一-龯]{1,2}[三二一]?$", r"\1", s)  # icon junk after a closing verb (発動司三)
    s = re.sub(r"(?<=[^、,の])[A-Za-z]?(?:ボーカル|ダンス|ビジュ?ア?ル)+$", "", s)  # …with an icon letter (上昇Cビジュアル)
    s = re.sub(r"(^|[、,])日[MGC]?(?=スコア|パラメータ|集中|好調|好印象|やる気|元気)", r"\1", s)  # an icon read as 日
    s = re.sub(r"(?<=上昇量)[MGC日](?=増加|減少)", "", s)  # …and inside the status name (スコア上昇量M増加)
    # the condition read into the middle of the effect (「スコア上昇量集中が25以上の場合、増加300%」)
    s = re.sub(r"^(?:ボーカル|ダンス|ビジュ?ア?ル)?((?:スコア|パラメータ)上昇量)((?:集中|好調|好印象|やる気|元気|体力)が\d+以上の場合、)((?:増加|減少)\d+%)",
               r"\2\1\3", s)
    # a condition read into the middle of an effect/word (「スキルカー好印象が24以上の場合、ド使用数追加+1」,
    # 「スランプ好調状態でない場合、1ターン」, 「気まぐれスコアが10000未満の場合、1ターン」)
    if m := re.fullmatch(
        r"([^、,]{2,}?)((?:(?:集中|好調|絶好調|好印象|やる気|元気|体力|スコア)が\d+%?(?:ターン)?(?:以上|以下|未満)の場合、"
        r"|(?:非)?(?:好調|絶好調|不調|不安|スランプ|強気|温存|全力|のんびり)(?:状態)?(?:でない)?の?場合、))([^、,]+)",
        s,
    ):
        if len(m.group(3)) >= 3 and m.group(3) != "使用可" and not re.search(r"(?:時|後|なら|場合|消費\d+)$", m.group(1)):
            s = m.group(2) + m.group(1) + m.group(3)
            for a, b in _FIXES:  # the word joined back up (スキルカ + ド) gets the same glyph fixes
                s = s.replace(a, b)
            s = s.replace("スコア上昇量", "パラメータ上昇量")
    # 「パラメータ+34(集中効果を1.5倍適用)」 read with its two numbers swapped: the factor is the decimal one
    s = re.sub(r"パラメータ\+?(\d+\.\d+)\((集中|好調)効果を(\d+)倍適用\)", r"パラメータ+\3(\2効果を\1倍適用)", s)  # the next row's type word (不調19ターンボーカル)
    # a dropped decimal point before 倍 on a resource multiplier (「元気15倍」 → 「元気1.5倍」; none is >= 10x)
    s = re.sub(r"((?:元気|好印象|やる気|集中|好調|熱意))([1-5])([1-9])(?=倍)", r"\1\2.\3", s)
    s = re.sub(r"使用した状態の(?=ターン追加|スキルカード使用数|スコア|パラメータ|集中|好調|好印象|やる気|元気)", "使用した状態の場合、", s)
    # a schedule event whose two lines came out swapped: 「集中2倍集中が27以上の場合、」 (plus a junk glyph)
    if m := re.fullmatch(r"([^、]+?(?:\d+倍|\+\d+|\d+ターン|\d+回))((?:集中|好調|絶好調|好印象|やる気|元気|体力|スコア)"
                         r"[^、]*の場合、)[三二一]?", s):
        s = m.group(2) + m.group(1)
    # Saved schedule rows sometimes read the ban duration before the condition, or
    # interleave the two lines. Require the whole condition and numeric effect.
    s = re.sub(r"^(不可\(\d+ターン\))(直前に(?:メンタル|アクティブ)スキルカードを使用していた場合、"
               r"(?:メンタル|アクティブ)スキルカード使用)$", r"\2\1", s)
    s = re.sub(r"^(ターン追加)((?:やる気|好印象|集中|元気)が\d+以上の場合、)(\+\d+)$", r"\2\1\3", s)
    s = s.replace("山札のー番下", "山札の一番下").replace("、タン追加+", "、ターン追加+")
    s = re.sub(r"(^|、|すべての)日(?=(?:すべての)?低下状態回復)", r"\1", s)
    s = s.replace("、ぐ元気増加無効", "、元気増加無効").replace("、の絶好調", "、絶好調")
    s = re.sub(r"^(低下状態回復\d+)((?:集中|やる気|好印象|元気)が\d+以上の場合、)$", r"\2\1", s)
    s = re.sub(r"(低下状態回復\d+|消費体力追加\d+|スキルカード使用数追加\+\d+)[自X]?三$", r"\1", s)
    s = re.sub(r"スキルカー(\+\d+)ド使用数追加\1$", r"スキルカード使用数追加\1", s)
    s = s.strip("・, ")
    s = re.sub(r"(?<=[上下満])の場合$", "の場合、", s)
    return s


def _junk(s: str) -> bool:
    return not re.search(r"[぀-ヿ一-鿿]", s)


# ───────────────────────────── parser ─────────────────────────────

class _P:
    """Cursor over one normalised string."""

    def __init__(self, s: str):
        self.s = s
        self.i = 0

    def rest(self) -> str:
        return self.s[self.i:]

    def m(self, pat: str | re.Pattern):
        r = re.compile(pat) if isinstance(pat, str) else pat
        mm = r.match(self.s, self.i)
        if mm:
            self.i = mm.end()
        return mm

    def skip(self):
        while self.i < len(self.s) and self.s[self.i] in "・,、 +)\n":
            self.i += 1




def _cond(text: str) -> Cond | None:
    t = text
    m = re.fullmatch(rf"({RES_RE}|スコア)が{N}(ターン)?(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: "=="}[m.group(4)]
        return Cond("res", RES.get(m.group(1), "score"), op, _num(m.group(2)))
    m = re.fullmatch(r"(非)?(消費体力減少|消費体力増加|元気増加無効|不調|不安|スランプ)状態(でない)?", t)
    if m:
        return Cond("buff", name=BUFF_STATUS[m.group(2)], negate=bool(m.group(1)) != bool(m.group(3)))
    m = re.fullmatch(r"直前に(アクティブ|メンタル)スキルカードを使用(?:した状態|していた)", t)
    if m:
        return Cond("last_type", name={"アクティブ": "active", "メンタル": "mental"}[m.group(1)])
    m = re.fullmatch(r"(ボーカル|ダンス|ビジュアル)ターン", t)
    if m:
        return Cond("turn_type", name=TURN_TYPES[m.group(1)])
    m = re.fullmatch(r"体力が(\d+)%(以上|以下)?", t)
    if m:
        return Cond("stamina_pct", op={"以上": ">=", "以下": "<=", None: "=="}[m.group(2)], value=int(m.group(1)))
    m = re.fullmatch(r"(非)?(絶好調|好調|強気|温存|全力)状態(でない)?", t)
    if m:
        if m.group(2) in ("絶好調", "好調"):
            return Cond("inactive" if bool(m.group(1)) != bool(m.group(3)) else "active", RES[m.group(2)])
        return Cond("stance", name=STANCES[m.group(2)], negate=bool(m.group(1)))
    m = re.fullmatch(r"(非)?(強気|温存|全力|のんびり)(\d)?(段階目)?(でない)?", t)
    if m:
        return Cond("stance", name=STANCES[m.group(2)], value=int(m.group(3) or 0),
                    negate=bool(m.group(1)) != bool(m.group(5)))
    if t == "いずれかの指針":
        return Cond("any_stance")
    m = re.fullmatch(r"低下状態が(\d+)個(以上|以下|未満)?", t)
    if m:
        return Cond("debuff_count", op={"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(2)], value=int(m.group(1)))
    m = re.fullmatch(r"(\d+)ターン目以降", t)
    if m:
        return Cond("turn_ge", value=int(m.group(1)))
    m = re.fullmatch(r"残り(\d+)ターン以内", t)
    if m:
        return Cond("turns_left_le", value=int(m.group(1)))
    if t == "最終ターン":
        return Cond("last_turn")
    m = re.fullmatch(r"山札か捨札にあるトラブルカードが(\d+)枚以上", t)
    if m:
        return Cond("pile_trouble_ge", value=int(m.group(1)))
    m = re.fullmatch(rf"({RES_RE})がない", t)  # 集中がない場合
    if m:
        return Cond("inactive", RES[m.group(1)])
    m = re.fullmatch(r"除外以外にあるトラブルカードが(\d+)枚以上", t)
    if m:
        return Cond("trouble_ge", value=int(m.group(1)))
    m = re.fullmatch(r"除外にあるスキルカード\(([A-Z,、]+)\)が(\d+)枚(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(3)]
        return Cond("removed_rarity", name=m.group(1).replace("、", ","), op=op, value=int(m.group(2)))
    m = re.fullmatch(r"除外にあるスキルカードが(\d+)枚(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(2)]
        return Cond("removed_ge", op=op, value=int(m.group(1)))
    m = re.fullmatch(r"スキルカード\(([A-Z]+)以上\)が(\d+)枚(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(3)]
        return Cond("deck_rarity_ge", name=m.group(1), op=op, value=int(m.group(2)))
    m = re.fullmatch(r"山札か捨札にあるスキルカードが(\d+)枚以上", t)
    if m:
        return Cond("pile_ge", value=int(m.group(1)))
    m = re.fullmatch(r"(強気|温存|全力)になった回数が(\d+)回(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(3)]
        return Cond("stance_count", name=STANCES[m.group(1)], op=op, value=int(m.group(2)))
    m = re.fullmatch(r"指針を変更した回数が(\d+)回(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(2)]
        return Cond("stance_changes", op=op, value=int(m.group(1)))
    m = re.fullmatch(r"レッスンCLEARの(\d+)%以下", t)
    if m:
        return Cond("clear_pct_le", value=int(m.group(1)))
    m = re.fullmatch(r"このレッスン中の累計全力値が(\d+)(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(2)]
        return Cond("fullpower_total_ge", op=op, value=int(m.group(1)))
    m = re.fullmatch(r"手札(?:にある|の)トラブルカードが(\d+)枚(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(2)]
        return Cond("hand_trouble_ge", op=op, value=int(m.group(1)))
    m = re.fullmatch(r"手札(?:にある|の)(.+?)が(\d+)枚(以上|以下|未満)?", t)
    if m:
        op = {"以上": ">=", "以下": "<=", "未満": "<", None: ">="}[m.group(3)]
        return Cond("hand_named_ge", name=m.group(1), op=op, value=int(m.group(2)))
    return None


_PAREN_MODS = re.compile(
    r"\(?((?:(?:\d+回|(?:集中|好調|熱意|やる気)効果を[\d.]+倍適用|累積全力値の\d+%分、パラメータ上昇量増加|"
    r"レッスン中に使用したスキルカード\d+枚につき、(?:パラメータ上昇量|元気増加量)\+\d+|\d+ターン)[・,、]?)+)\)?")


def _mods(s: str) -> dict:
    d: dict = {}
    for m in re.finditer(r"(\d+)回(?!まで)|(集中|好調|熱意|やる気)効果を([\d.]+)倍適用|累積全力値の(\d+)%分|"
                         r"スキルカード(\d+)枚につき、(?:パラメータ上昇量|元気増加量)\+(\d+)|(\d+)ターン", s):
        if m.group(1):
            d["times"] = int(m.group(1))
        elif m.group(2):
            d[{"集中": "focus_mult", "好調": "good_mult", "熱意": "enth_mult", "やる気": "mot_mult"}[m.group(2)]] = _num(m.group(3))
        elif m.group(4):
            d["fp_pct"] = int(m.group(4))
        elif m.group(5):
            d["per_used"] = (int(m.group(5)), int(m.group(6)))
        elif m.group(7):
            d["turns"] = int(m.group(7))
    return d


def _paren(p: _P) -> dict:
    d: dict = {}
    if mm := p.m(_PAREN_MODS):
        d.update(_mods(mm.group(1)))
        while p.s[p.i:p.i + 1] == "(" and (mm := p.m(_PAREN_MODS)):
            d.update(_mods(mm.group(1)))
    return d


_SCOPE = {"アクティブ": "active", "メンタル": "mental", "すべての": "all", "手札の": "hand", "保留にある": "held",
          "自身の": "self"}
_FIELD = {"パラメータ値": "param", "パラメータ上昇回数": "times", "コスト値": "cost", "元気値": "genki",
          "好印象値": "impression", "体力消費コスト値": "stamina_cost", "全力値コスト値": "fullpower_cost"}
_FIELD_RE = "体力消費コスト値|全力値コスト値|パラメータ上昇回数|パラメータ値|コスト値|元気値|好印象値|メータ値"


def _cardmods(p: _P, scope: str) -> list[Effect] | None:
    out = []
    while True:
        mm = p.m(rf"({_FIELD_RE})(増加|減少)([+-]?)(\d+)")
        if not mm:
            break
        f = _FIELD.get(mm.group(1), "param")
        d = int(mm.group(4)) * (-1 if mm.group(2) == "減少" else 1)
        out.append([scope, f, d])
        p.m(r"[・,、]")
    if not out:
        return None
    lim = p.m(r"\((\d+)回まで\)")
    return [CardMod(sc, f, d, int(lim.group(1)) if lim else None) for sc, f, d in out]


_EVENT_FILTER = r"(?:(アクティブ|メンタル)|(強気|温存|全力|好印象|元気|好調|集中|やる気|体力回復)効果の(?:アクティブ|メンタル)?)?"


def _event(p: _P) -> dict | None:
    """Read a trigger event ending in 、. Returns kwargs for Trigger."""
    pats = [
        (r"ターン開始([時後])、", lambda m: {"event": _START[m.group(1)]}),
        (r"最終ターンのターン開始([時後])、", lambda m: {"event": _START[m.group(1)], "cond": Cond("last_turn")}),
        (r"残り(\d+)ターン以内のターン開始([時後])、", lambda m: {"event": _START[m.group(2)], "cond": Cond("turns_left_le", value=int(m.group(1)))}),
        (r"残り(\d+)ターン以内のターン終了時、", lambda m: {"event": "turn_end", "cond": Cond("turns_left_le", value=int(m.group(1)))}),
        (r"ターン終了時、", lambda m: {"event": "turn_end"}),
        (rf"{_EVENT_FILTER}スキルカード(?:\(([A-Z,、]+)\))?使用時、", lambda m: {"event": "use", "filter": _filt(m)}),
        (rf"{_EVENT_FILTER}スキルカード(?:\(([A-Z,、]+)\))?使用後、", lambda m: {"event": "used", "filter": _filt(m)}),
        (rf"{_EVENT_FILTER}スキルカード(?:\(([A-Z,、]+)\))?(?:を)?(\d+)回使用(?:する)?ごとに、", lambda m: {"event": "every_use", "filter": _filt(m), "n": int(m.group(4))}),
        (rf"{_EVENT_FILTER}スキルカード(?:\(([A-Z,、]+)\))?使用後(\d+)回[ご]?とに、", lambda m: {"event": "every_use", "filter": _filt(m), "n": int(m.group(4))}),
        (r"ターン内に(アクティブ|メンタル)?スキルカードを(\d+)回使用(?:するごとに|(?:した)?時)、", lambda m: {"event": "every_use", "filter": "turn:" + {"アクティブ": "active", "メンタル": "mental"}[m.group(1)] if m.group(1) else "turn", "n": int(m.group(2))}),
        (rf"直接効果で({RES_RE})が(\d+)以上増加後、", lambda m: {"event": "gain", "filter": RES[m.group(1)], "n": int(m.group(2)), "direct": True}),
        (rf"直接効果で({RES_RE})が(\d+)回増加時、", lambda m: {"event": "gain_count", "filter": RES[m.group(1)], "n": int(m.group(2)), "direct": True}),
        (rf"直接効果で({RES_RE})(?:\+\d+({RES_RE}))?が増加後、", lambda m: {"event": "gain", "filter": RES[m.group(1)], "direct": True}),
        (rf"直接効果で({RES_RE})(?:\+\d+)?が増加後、", lambda m: {"event": "gain", "filter": RES[m.group(1)], "direct": True}),
        (r"(直接効果で)?体力が減少した時、", lambda m: {"event": "lose_stamina", "direct": bool(m.group(1))}),
        (r"直接効果で指針を(\d+)回変更するたび、", lambda m: {"event": "stance_change", "n": int(m.group(1)), "direct": True}),
        (r"直接効果で指針を変更するたび、", lambda m: {"event": "stance_change", "n": 1, "direct": True}),
        (r"(直接効果で)?(強気|温存|全力)(\d)?(?:段階目)?になった時、", lambda m: {"event": "stance_enter", "filter": STANCES[m.group(2)], "n": int(m.group(3) or 0), "direct": bool(m.group(1))}),
        (r"全力を解除後、", lambda m: {"event": "fullpower_end"}),
        (r"スキルカードが除外に移動した時、", lambda m: {"event": "removed"}),
        (r"ターンスキップ時、", lambda m: {"event": "skip"}),
        (r"スキルカードコストで体力減少時、", lambda m: {"event": "cost_stamina"}),
        (r"スキルカードコストで強化状態を消費した時、", lambda m: {"event": "cost_buff"}),
        (r"自身使用後、", lambda m: {"event": "used", "filter": "self"}),
        (r"(\d+)ターンごとに、", lambda m: {"event": "every_turns", "n": int(m.group(1))}),
        (r"燃え盛る青い炎使用後、", lambda m: {"event": "used", "filter": "name:燃え盛る青い炎"}),
        (r"スキルカード使用後、", lambda m: {"event": "used"}),
        (r"(\d+)ターン目(?:の)?(?:ターン)?開始([時後])、", lambda m: {"event": _START[m.group(2)], "cond": Cond("turn_eq", value=int(m.group(1)))}),
        (r"([^、・()]+?)使用時、", lambda m: {"event": "use", "filter": "name:" + m.group(1)}),
        (r"([^、・()]+?)使用後、", lambda m: {"event": "used", "filter": "name:" + m.group(1)}),
    ]
    for pat, f in pats:
        mm = p.m(pat)
        if mm:
            return f(mm)
    return None


def _filt(m) -> str:
    parts = []
    if m.group(1):
        parts.append({"アクティブ": "active", "メンタル": "mental"}[m.group(1)])
    elif m.group(2):
        tag = "heal" if m.group(2) == "体力回復" else (STANCES.get(m.group(2)) or RES[m.group(2)])
        parts.append("tag:" + tag)
    if len(m.groups()) >= 3 and m.group(3):
        parts.append("rarity:" + m.group(3).replace("、", ","))
    return "+".join(parts)


def _trigger(p: _P, **kw) -> Effect | None:
    """After the 以降… head: optional cond, event, optional cond, body."""
    conds = []
    save = p.i
    for _ in range(3):
        ev = _event(p)
        if ev:
            break
        mm = p.m(r"(.+?)(?:の場合|なら)、")
        if not mm or not (c := _cond(mm.group(1))):
            p.i = save
            return None
        conds.append(c)
    else:
        p.i = save
        return None
    mm = p.m(r"(.+?)の場合、")
    if mm:
        c = _cond(mm.group(1))
        if c:
            conds.append(c)
        else:
            p.i -= len(mm.group(0))
    if ev.get("cond"):
        conds.append(ev.pop("cond"))
    body = _seq(p)
    for c in reversed(conds[1:]):  # more tests: nest them as Ifs
        body = [If(c, tuple(body))]
    return Trigger(then=tuple(body), cond=conds[0] if conds else None, **ev, **kw)


def _item(p: _P) -> list[Effect] | None:
    """Read one item (or a prefix construct eating the rest). None when nothing matches."""
    p.rest()
    # prefix constructs
    if mm := p.m(r"以降(?:(\d+)回まで|のN?(\d+)ターンの間)?、"):
        t = _trigger(p, limit=int(mm.group(1)) if mm.group(1) else None, turns=int(mm.group(2)) if mm.group(2) else None)
        return [t] if t else None
    if mm := p.m(r"(?:このターン|次のターン)(のターン終了時)?、?"):
        return [Delayed(1, tuple(_seq_line(p)), bool(mm.group(1)))]
    if mm := p.m(r"(\d+)ターン後(のターン終了時)?、"):
        return [Delayed(int(mm.group(1)), tuple(_seq_line(p)), bool(mm.group(2)))]
    if p.m(r"最終ターンのターン終了時、"):
        return [Delayed(-1, tuple(_seq_line(p)), True)]
    if p.m(r"成長:"):
        ev = _event(p)
        if not ev:
            return None
        if mm := p.m(r"(.+?)の場合、"):
            if not (c := _cond(mm.group(1))):
                return None
            ev["cond"] = c
        if not p.m(r"自身の"):
            return None
        mods = _cardmods(p, "self")
        if not mods:
            return None
        return [Growth(Trigger(then=(), **ev), tuple(mods))]
    if p.m(r"再演:"):
        conds = []
        ev = None
        for _ in range(3):
            ev = _event(p)
            if ev:
                break
            mm = p.m(r"(.+?)の場合、")
            if not mm or not (c := _cond(mm.group(1))):
                return None
            conds.append(c)
        if not ev:
            return None
        if mm := p.m(r"(.+?)の場合、"):
            if c := _cond(mm.group(1)):
                conds.append(c)
        mm = p.m(r"自身を再使用\((\d+)回まで・?ターン内(\d+)回まで\)")
        if not mm:
            return None
        if ev.get("cond"):
            conds.append(ev.pop("cond"))
        return [Replay(Trigger(then=(), cond=conds[0] if conds else None, **ev), int(mm.group(1)), int(mm.group(2)))]
    if mm := p.m(r"移動時効果:(手札|保留)に移動した時、?"):
        return [Trigger("move", tuple(_seq(p)), filter={"手札": "hand", "保留": "held"}[mm.group(1)])]
    if mm := p.m(r"(.+?(?:でない|していた))場合、") or p.m(r"(.+?)(?:の場合|なら)、"):
        c = _cond(mm.group(1))
        if c is None:
            p.i -= len(mm.group(0))
        else:
            if p.m(r"使用可"):
                return [UseCond(c)]
            body = _seq(p)
            return [If(c, tuple(body))]

    # card-level lines
    if p.m(r"(?:試験・ステージ|レッスン)開始時手札に入る"):
        return [StartInHand()]
    if p.m(r"(?:試験・ステージ|レッスン)中\d+回"):
        return [OnceLine()]
    if p.m(r"重複不可"):
        return []
    if p.m(r"アイドル固有Pアイテムの発動回数\+\d+"):
        return []  # ASSUMPTION: a no-op for the engine (the idol's own item fires at stage start only)
    if mm := p.m(r"(?:固定体力消費|体力減少)(\d+)"):
        return [Consume("stamina", int(mm.group(1)))]
    if mm := p.m(r"最大体力の(\d+)%分固定体力消費"):
        return [LoseStamina(int(mm.group(1)))]
    if mm := p.m(r"体力消費(\d+)"):
        return [StaminaCostLine(int(mm.group(1)))]
    if mm := p.m(r"全力値低下(\d+)"):
        return [Consume("fullpower", int(mm.group(1)))]
    if mm := p.m(rf"({RES_RE})消費(\d+?)(?=\dターン目)") or p.m(rf"({RES_RE})消費(\d+)(?:ターン(?!目))?"):
        return [ResCost(RES[mm.group(1)], int(mm.group(2)))]

    # score
    if mm := p.m(r"パラメータ\+?(\d+)"):
        d = _paren(p)
        d.pop("turns", None)
        d.pop("mot_mult", None)
        return [Score(int(mm.group(1)), **d)]
    if mm := p.m(rf"除外にある(.+?)1枚につき、({RES_RE})の(\d+)%分パラメータ上昇"):
        return [ScorePct(RES[mm.group(2)], int(mm.group(3)), per="removed:" + mm.group(1))]
    if mm := p.m(rf"(累積全力値|(?:レッスン|試験・ステージ)中に消費した(?:元気|体力)|{RES_RE})の(\d+)%分パラメータ上昇"):
        w = mm.group(1)
        src = ("fullpower_total" if w == "累積全力値" else "consumed_genki" if w.endswith("消費した元気")
               else "consumed_stamina" if w.endswith("消費した体力") else RES[w])
        out: list[Effect] = [ScorePct(src, int(mm.group(2)))]
        if m2 := p.m(rf"させ、({RES_RE})を(\d+|半分)にする"):
            out.append(SetRes(RES[m2.group(1)], 0 if m2.group(2) == "半分" else int(m2.group(2)), m2.group(2) == "半分"))
        return out

    # resources
    if mm := p.m(r"固定元気\+(\d+)"):
        return [Gain("genki", int(mm.group(1)), fixed=True)]
    if mm := p.m(r"(絶好調|好調)(\d+)ターン"):
        return [Gain(RES[mm.group(1)], int(mm.group(2)))]
    if mm := p.m(r"(好印象|集中|全力|熱意|好調)強化\+?(\d+)%(?:\((\d+)ターン\))?"):
        return [Buff("boost_" + (RES.get(mm.group(1)) or "fullpower"), int(mm.group(2)), int(mm.group(3)) if mm.group(3) else None)]
    if mm := p.m(rf"({RES_RE})増加量(増加|追加)\+?(\d+)(%)?(?:\((\d+)ターン\))?"):
        kind = ("gain_" if mm.group(4) or mm.group(2) == "増加" else "add_") + RES[mm.group(1)]
        return [Buff(kind, int(mm.group(3)), int(mm.group(5)) if mm.group(5) else None)]
    if mm := p.m(r"熱意増加\+(\d+)%(?:\((\d+)ターン\))?"):
        return [Buff("gain_enthusiasm", int(mm.group(1)), int(mm.group(2)) if mm.group(2) else None)]
    if mm := p.m(r"熱意延長\((\d+)ターン\)"):
        return [Buff("enthusiasm_extend", 0, int(mm.group(1)))]
    if mm := p.m(r"好印象追加発動\+(\d+)\((\d+)ターン\)"):
        return [Buff("impression_extra", int(mm.group(1)), int(mm.group(2)))]
    if mm := p.m(rf"({RES_RE})のN?(\d+)%分({RES_RE})増加"):
        out_c: list[Effect] = [Convert(RES[mm.group(1)], int(mm.group(2)), RES[mm.group(3)])]
        if m2 := p.m(rf"させ、({RES_RE})を(\d+|半分)にする"):
            out_c.append(SetRes(RES[m2.group(1)], 0 if m2.group(2) == "半分" else int(m2.group(2)), m2.group(2) == "半分"))
        return out_c
    if mm := p.m(rf"レッスン中に消費した({RES_RE})のN?(\d+)%分({RES_RE})増加"):
        return [Convert("consumed_" + RES[mm.group(1)], int(mm.group(2)), RES[mm.group(3)])]
    if mm := p.m(r"最大体力の(\d+)%分体力回復"):
        return [Heal(pct_max=int(mm.group(1)))]
    if mm := p.m(r"体力回復(\d+)"):
        return [Heal(int(mm.group(1)))]
    if mm := p.m(rf"({RES_RE})(\d+(?:\.\d+)?)倍"):
        return [MulRes(RES[mm.group(1)], _num(mm.group(2)))]
    if mm := p.m(rf"({RES_RE})(?:追加)?\+?(\d+)(?!%|ターン|段階|枚|回)"):
        d = _paren(p)
        g = Gain(RES[mm.group(1)], int(mm.group(2)), d.get("mot_mult", 1.0), per_used=d.get("per_used"), turns=d.get("turns"))
        return [g]

    # buffs
    if mm := p.m(r"消費体力(減少|増加)(\d+)ターン"):
        return [Buff("half_cost" if mm.group(1) == "減少" else "double_cost", 0, int(mm.group(2)))]
    if mm := p.m(r"強化状態コスト増加(\d+)ターン"):
        return [Buff("res_cost_up", 0, int(mm.group(1)))]
    if mm := p.m(r"消費体力追加(\d+)"):
        return [Buff("cost_add", int(mm.group(1)))]
    if mm := p.m(r"消費体力削減(\d+)"):
        return [Buff("cost_cut", int(mm.group(1)))]
    if mm := p.m(r"除外にあるスキルカード\(([A-Z,、]+)\)1枚につき、パラメータ上昇量(増加|減少)(\d+)%(?:\((\d+)ターン\))?"):
        kind = "score_boost" if mm.group(2) == "増加" else "score_down"
        return [Buff(kind, int(mm.group(3)), int(mm.group(4)) if mm.group(4) else None,
                     per="removed:" + mm.group(1).replace("、", ","))]
    if mm := p.m(r"パラメータ上昇量(増加|減少)(\d+)%(?:\((\d+)ターン\))?"):
        kind = "score_boost" if mm.group(1) == "増加" else "score_down"
        return [Buff(kind, int(mm.group(2)), int(mm.group(3)) if mm.group(3) else None)]
    if mm := p.m(r"(不調|不安|気まぐれ|スランプ)\+?(\d+)ターン") or p.m(r"(不調|不安|気まぐれ|スランプ)\((\d+)ターン\)"):
        kind = {"不調": "bad", "不安": "anxiety", "気まぐれ": "whim", "スランプ": "slump"}[mm.group(1)]
        return [Buff(kind, 0, int(mm.group(2)))]
    if mm := p.m(r"(不調|不安|気まぐれ|スランプ)(?!状態)"):
        kind = {"不調": "bad", "不安": "anxiety", "気まぐれ": "whim", "スランプ": "slump"}[mm.group(1)]
        return [Buff(kind, 0, 99)]
    if mm := p.m(r"弱気(\d+)"):
        return [Buff("timid", int(mm.group(1)))]
    if mm := p.m(r"緊張(\d+)"):
        return [Buff("nervous", int(mm.group(1)))]
    if mm := p.m(r"体力回復無効(?:(\d+)ターン|\((\d+)ターン\))?"):
        return [Buff("no_heal", 0, int(mm.group(1) or mm.group(2) or 99))]
    if mm := p.m(r"手札減少(\d+)\((\d+)ターン\)"):
        return [Buff("hand_down", int(mm.group(1)), int(mm.group(2)))]
    if p.m(r"除外にあるスキルカードを山札の一番下に移動"):
        return [Zone("unremove", where="bottom")]
    if mm := p.m(r"除外にある消費体力が(\d+)以上のスキルカードを山札のランダムな位置に移動"):
        return [Zone("unremove", n=int(mm.group(1)), src="cost", where="random")]
    if mm := p.m(r"メタモルフォーゼ\((支度|披露)\)"):
        return [Buff("metamorphosis", 1 if mm.group(1) == "支度" else 2)]
    if mm := p.m(r"低下状態無効(\d+)回"):
        return [Buff("debuff_immune", int(mm.group(1)))]
    if p.m(r"すべての低下状態回復"):
        return [Buff("debuff_cure", 99)]
    if mm := p.m(r"低下状態回復(\d+)"):
        return [Buff("debuff_cure", int(mm.group(1)))]
    if mm := p.m(r"元気増加無効(\d+)ターン"):
        return [Buff("no_genki", 0, int(mm.group(1)))]
    if mm := p.m(r"指針固定(\d+)ターン"):
        return [Buff("stance_lock", 0, int(mm.group(1)))]
    if mm := p.m(r"プライド\((\d+)ターン\)"):
        return [Buff("pride", 0, int(mm.group(1)))]
    if mm := p.m(rf"({RES_RE}|{STANCE_RE})効果のスキルカード使用不可(?:\((\d+)ターン\))?"):
        tag = STANCES.get(mm.group(1)) or RES[mm.group(1)]
        return [Buff("no_tag:" + tag, 0, int(mm.group(2) or 99))]
    if mm := p.m(r"(アクティブ|メンタル)?スキルカード使用不可(?:\((\d+)ターン\))?"):
        return [Buff("no_" + ({"アクティブ": "active", "メンタル": "mental"}.get(mm.group(1) or "", "card")), 0, int(mm.group(2) or 99))]

    # flow
    if mm := p.m(r"スキルカードを(?:(\d+)枚)?引く"):
        return [Draw(int(mm.group(1) or 1))]
    if mm := p.m(r"スキルカード使用数追加\+?(\d+)"):
        return [ExtraPlay(int(mm.group(1)))]
    if mm := p.m(r"ターン追加\+(\d+)"):
        return [ExtraTurn(int(mm.group(1)))]
    if mm := p.m(r"(強気|温存|全力|のんびり)(?:(\d)段階目)?に変更"):
        return [Stance(STANCES[mm.group(1)], int(mm.group(2) or 1))]

    # zones
    if p.m(r"(?:次のターン、)?手札をすべてレッスン中強化"):
        return [Zone("upgrade_hand")]
    if p.m(r"手札をすべて入れ替える"):
        return [Zone("replace_hand")]
    if mm := p.m(r"(山札か捨札|山札)にあるスキルカード(?:を)?(?:(\d+)枚(?:まで)?)?を?選択し、(\d+)?保留に移動"):
        return [Zone("hold_pick", int(mm.group(2) or 1), src="pile" if "捨札" in mm.group(1) else "deck")]
    if mm := p.m(r"(山札か捨札|山札)にあるスキルカード(?:を)?(?:(\d+)枚(?:まで)?)?を?選択し、手札に移動"):
        return [Zone("hand_pick", int(mm.group(2) or 1), src="pile" if "捨札" in mm.group(1) else "deck")]
    if mm := p.m(r"(山札か捨札|山札)にあるスキルカード(?:を)?(?:(\d+)枚(?:まで)?)?を?選択し、山札の一番上に移動"):
        return [Zone("top_pick", int(mm.group(2) or 1), src="pile" if "捨札" in mm.group(1) else "deck")]
    if p.m(r"手札を選択し、保留に移動"):
        return [Zone("hold_hand")]
    if p.m(r"自身を保留に移動"):
        return [Zone("hold_self")]
    if p.m(r"保留にあるスキルカードを手札に移動"):
        return [Zone("unhold_to_hand")]
    if p.m(r"保留にあるスキルカードをコストを消費せず使用"):
        return [Zone("play_held")]
    if mm := p.m(r"眠気を山札の(ランダムな位置|一番上)に(?:(\d+)枚?)?生成"):
        return [Zone("gen_sleepy", int(mm.group(2) or 1) or 1, where="random" if "ランダム" in mm.group(1) else "top")]
    if mm := p.m(r"眠気を捨札に(?:(\d+)枚?)?生成"):
        return [Zone("gen_sleepy", int(mm.group(1) or 1) or 1, where="discard")]
    if mm := p.m(r"([^・\n]+?)を山札のランダムな位置に(?:(\d+)枚?)?生成"):
        return [Zone("gen_named", int(mm.group(2) or 1) or 1, where="random", name=mm.group(1))]
    if mm := p.m(r"手札を(\d+)枚まで選択し、山札の一番下に複製"):
        return [Zone("copy_hand_bottom", int(mm.group(1)))]
    if mm := p.m(r"(?:(山札か捨札|山札)の)?トラブルカード(?:(\d+)枚)?を除外に移動"):
        src = "deck" if mm.group(1) == "山札" else ""
        return [Zone("remove_trouble", n=int(mm.group(2)) if mm.group(2) else 0, src=src)]
    if mm := p.m(r"除外にあるスキルカード\(([A-Z,、]+)\)を山札の一番下に移動"):
        return [Zone("unremove", src="rarity", name=mm.group(1).replace("、", ","), where="bottom")]
    if p.m(r"ランダムな山札か捨札の眠気を除外に移動"):
        return [Zone("remove_sleepy")]
    if mm := p.m(r"山札にあるスキルカードが(\d+)枚になるように、ランダムな名前に「基本」を含むスキルカードを、山札のランダムな位置に生成"):
        return [Zone("pad_deck_basic", n=int(mm.group(1)), where="random")]
    if p.m(r"名前に「基本」を含むスキルカードを除外に移動"):
        return [Zone("remove_basic")]
    if mm := p.m(r"ランダムな生成した強化済み(固有)?スキルカード(?:\(([A-Z]+)\))?を、コストを消費せず使用"):
        return [Zone("play_gen_upgraded", src="unique" if mm.group(1) else "", name=mm.group(2) or "")]
    if mm := p.m(r"ランダムな強化済みスキルカード(?:\(([A-Z]+)\))?を、手札に生成"):
        return [Zone("gen_upgraded_to_hand", name=mm.group(1) or "")]
    if mm := p.m(r"ランダムな(?:山札か捨札(?:にある|の)?)(アクティブ|メンタル|(?:強気|温存|全力|好印象|元気|集中|好調|やる気)効果の)?スキルカード(?:\((\w+)\))?(?:(\d+)枚)?を(山札の一番上|手札)に移動"):
        flt_raw = mm.group(1) or ""
        if flt_raw == "アクティブ":
            flt = "active"
        elif flt_raw == "メンタル":
            flt = "mental"
        elif flt_raw.endswith("効果の"):
            base = flt_raw[:-3]
            flt = "tag:" + (STANCES.get(base) or RES[base])
        else:
            flt = mm.group(2) or ""
        where = "hand" if mm.group(4) == "手札" else "top"
        return [Zone("move_random", int(mm.group(3) or 1), src="pile", where=where, name=flt)]
    if mm := p.m(r"ランダムな手札にある(アクティブ|メンタル)?スキルカード\((\w+)\)(\d+)枚をコストを消費せず使用"):
        flt = ({"アクティブ": "active", "メンタル": "mental"}[mm.group(1)] + "+" if mm.group(1) else "") + mm.group(2)
        return [Zone("play_random_hand", int(mm.group(3)), name=flt)]
    if mm := p.m(r"除外にある([^・\n]+?)(?:\+)?(?:(\d+)枚)?を手札に移動"):
        return [Zone("move_named", int(mm.group(2) or 1), src="removed", where="hand", name=mm.group(1))]
    if mm := p.m(r"除外以外にある([^・\n]+?)(?:\+)?(?:(\d+)枚)?を手札に移動"):
        return [Zone("move_named", int(mm.group(2) or 1), src="non_removed", where="hand", name=mm.group(1))]
    if mm := p.m(r"山札か捨札にある([^・\n]+?)(?:\+)?(?:(\d+)枚)?を手札に移動"):
        return [Zone("move_named", int(mm.group(2) or 1), src="pile", where="hand", name=mm.group(1))]
    if mm := p.m(r"([^・\n]+?)を山札の一番上に(生成|移動)"):
        return [Zone("gen_named" if mm.group(2) == "生成" else "move_named", where="top", name=mm.group(1))]
    if mm := p.m(r"([^、・\n]+?)を保留に移動"):
        return [Zone("move_named", where="held", name=mm.group(1))]
    if mm := p.m(r"([^、・\n]+?)を手札に移動"):
        return [Zone("move_named", where="hand", name=mm.group(1))]
    if mm := p.m(r"次に使用する(アクティブ|メンタル)?スキルカードの効果をもう(\d+)回発動(?:\((\d+)回(?:・(\d+)ターン)?\))?"):
        # the (N回) can be cut off by the schedule read: then one use, the least the text promises
        kind = mm.group(1) or ""
        return [RepeatNext(
            int(mm.group(2)),
            kind == "アクティブ",
            int(mm.group(3) or 1),
            int(mm.group(4)) if mm.group(4) else None,
            filter="mental" if kind == "メンタル" else "",
        )]
    if mm := p.m(r"次に使用する([^・\n]+?)の効果をもう(\d+)回発動(?:\((\d+)回(?:・(\d+)ターン)?\))?"):
        return [RepeatNext(
            int(mm.group(2)),
            False,
            int(mm.group(3) or 1),
            int(mm.group(4)) if mm.group(4) else None,
            filter="name:" + mm.group(1),
        )]
    if mm := p.m(r"次に使用した(アクティブ|メンタル)?スキルカードの消費体力を(\d+)にする\((\d+)回\)"):
        flt = {"アクティブ": "active", "メンタル": "mental"}.get(mm.group(1) or "", "")
        return [NextCost(int(mm.group(2)), int(mm.group(3)), filter=flt)]
    if mm := p.m(r"次に使用した(.+?)の消費体力を(\d+)にする\((\d+)回\)"):
        return [NextCost(int(mm.group(2)), int(mm.group(3)), filter="name:" + mm.group(1))]
    if mm := p.m(rf"山札か捨札にあるスキルカード(\d+)枚につき、({RES_RE})\+(\d+)"):
        return [Gain(RES[mm.group(2)], int(mm.group(3)), per_used=(-int(mm.group(1)), int(mm.group(3))))]

    # card mods: <scope>スキルカードの<field>増加+N…
    if mm := p.m(rf"(アクティブ|メンタル|すべての|手札の|保留にある|(?:強気|温存|全力|好印象|元気)効果の(?:アクティブ)?)?(?:スキルカードの)?(?=(?:{_FIELD_RE}))"):
        g = mm.group(1) or "all"
        scope = _SCOPE.get(g) or ("tag:" + (STANCES.get(g[:2]) or RES.get(g[:3]) or RES.get(g[:2], g)))
        if scope.startswith("tag:") and g.endswith("アクティブ"):
            scope += "+active"
        r = _cardmods(p, scope)
        if r:
            return r
        p.i -= len(mm.group(0))
    if mm := p.m(r"(.+?)の(?=元気値|パラメータ値|パラメータ上昇回数)"):
        r = _cardmods(p, "name:" + mm.group(1))
        if r:
            return r
        p.i -= len(mm.group(0))
    return None


_DELAYED_START = re.compile(r"(?:このターン|次のターン|\d+ターン後|最終ターン)(?:のターン終了時)?、")


def _seq_line(p: _P) -> list[Effect]:
    """Parse effects up to the next newline or sibling delayed timing prefix (`次のターン、`, `Nターン後、`,
    `最終ターンのターン終了時、`), keeping single-line `・`-joined delayed clauses together while preventing
    either a following bullet line (such as `固定体力消費2`) or a sibling delayed clause (such as
    `王者の風格`'s `次のターン、…2ターン後、…`) from being nested inside the earlier `Delayed`."""
    nl = p.s.find("\n", p.i)
    end = nl if nl != -1 else len(p.s)
    if mm := _DELAYED_START.search(p.s, p.i, end):
        sub = _P(p.s[p.i:mm.start()].rstrip("・、"))
        p.i = mm.start()
        return _seq(sub)
    if nl == -1:
        return _seq(p)
    sub = _P(p.s[p.i:nl])
    p.i = nl + 1
    return _seq(sub)


def _seq(p: _P) -> list[Effect]:
    out: list[Effect] = []
    while True:
        p.skip()
        if p.i >= len(p.s):
            return out
        save = p.i
        r = _item(p)
        if r is None:
            p.i = save
            out.append(Unknown(p.rest().replace("\n", "・")))
            p.i = len(p.s)
            return out
        out.extend(r)
        # parenthetical tail like (N回) after a whole item
        p.m(r"\(\d+回\)")


_LIMIT = re.compile(r"\((?:試験・ステージ|レッスン|プロデュース中?)内?(\d+)回\)|\(開始(\d+)ターンの間有効\)")


def parse_stage_text(text: str | list[str] | tuple[str, ...]) -> list[Effect]:
    """A P item's whole description, or a stage event, as effects. Forms:
    `試験・ステージ開始時、<body>` → StageStart (its `Nターン後、…` parts become Delayed inside it);
    `[<cond>(の場合|なら)、]<event>、[<cond>の場合、]<body>` (no 以降 needed) → a permanent Trigger;
    anything else (`以降、…`, `<cond>の場合、…`, plain effects) → as card text. `(試験・ステージ内N回)` /
    `(レッスン内N回)` limit the trigger; `(開始Nターンの間有効)` sets its `until`. A list is one line each."""
    lines = [text] if isinstance(text, str) else list(text)
    # a space before 'Nターン後' (or OCR gluing '+1' to '6ターン後') separates two parts
    lines = [re.sub(r"\s+(?=\d+ターン後)", "、", x) for x in lines]
    s = "\n".join(n for x in lines if (n := normalise(x)))
    s = re.sub(r"(使用数追加\+\d)(?=\d+ターン後)", r"\1、", s)
    s = s.replace("、\n", "、")
    s = re.sub(r"【[^】]*?(ボーカル|ダンス|ビジュアル)ターンのみ】", r"\1ターンなら、", s)
    limit = until = None
    for m in _LIMIT.finditer(s):
        if m.group(1):
            limit = int(m.group(1))
        else:
            until = int(m.group(2))
    s = _LIMIT.sub("", s).strip("・,、\n")
    if not s or _junk(s):
        return []
    p = _P(s)
    if p.m(r"(?:試験・ステージ|試験・オーディション|試験|レッスン)開始[時後]、"):
        # each 'Nターン後、' counts from the stage start, so read the parts one by one (not nested)
        body: list[Effect] = []
        for part in re.split(r"[・、\n](?=\d+ターン後、)", p.rest()):
            body.extend(_seq(_P(part)))
        return [StageStart(tuple(body))]
    if not s.startswith("以降"):
        t = _trigger(p, limit=limit, until=until)
        if t is not None:
            return [t]
    p.i = 0
    out = _seq(p)
    if limit is not None or until is not None:   # 以降、… with a stage limit
        out = [replace(e, limit=limit if limit is not None else e.limit, until=until)
               if isinstance(e, Trigger) else e for e in out]
    return out


def parse_line(line: str) -> list[Effect]:
    s = normalise(line)
    if not s or _junk(s):
        return []
    return _seq(_P(s))


# ───────────────────────────── cards ─────────────────────────────

@dataclass(slots=True)
class Card:
    name: str
    plan: str            # センス / ロジック / アノマリー / フリー / ""
    card_type: str       # active / mental / trouble
    rarity: str
    upgraded: bool
    cost: int            # 体力 cost (0 when a resource cost)
    direct: bool         # cost taken from 体力 only
    res_costs: tuple[tuple[str, int], ...]
    conds: tuple[Cond, ...]
    effects: tuple[Effect, ...]
    once: bool
    unique: bool
    start_in_hand: bool
    lines: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()
    tags: frozenset[str] = field(default_factory=frozenset)  # effect tags: genki/impression/strength/…

    @property
    def parsed(self) -> bool:
        return not self.unknown


@dataclass(frozen=True, slots=True)
class Drink:
    """A P drink: single-use during a battle turn without spending `plays_left`."""
    name: str
    plan: str
    rarity: str
    effects: tuple[Effect, ...]
    lines: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()

    @property
    def parsed(self) -> bool:
        return not self.unknown


def _join_fragments(lines: list[str]) -> list[str]:
    """OCR sometimes splits one sentence across lines, and even reorders the halves."""
    raw = [(normalise(x), str(x).rstrip().endswith(("・", "·", "•"))) for x in lines]
    raw = [(x, dot) for x, dot in raw if x and not _junk(x)]
    ls = [x for x, _ in raw]
    out: list[str] = []
    i = 0
    used = set()
    for i, x in enumerate(ls):
        if i in used:
            continue
        if raw[i][1] and i + 1 < len(ls) and i + 1 not in used:
            used.add(i + 1)
            x = x + "・" + ls[i + 1]
        elif x.endswith(("が", "、", "の", "に", "時", "パラ", "温", "非", "やる気", "次のターン")) or x.endswith("自身の"):
            # find the continuation: the next line, or a later one that starts with a bare count
            j = next((k for k in range(len(ls)) if k not in used and k != i and re.match(r"\d+枚以上の場合", ls[k])), None)
            if j is None and i + 1 < len(ls):
                j = i + 1
            if j is not None:
                used.add(j)
                x = x + ls[j]
        out.append(x)
    return out


def _effect_tags(effects) -> set[str]:
    """Which effect family a card belongs to (好印象効果のスキルカード etc.)."""
    tags = set()
    for e in _walk(effects):
        if isinstance(e, Gain):
            tags.add(e.res)
        elif isinstance(e, Stance):
            tags.add(e.kind)
    return tags


def _walk(effects):
    for e in effects:
        yield e
        if isinstance(e, (If, Delayed, Trigger, StageStart)):
            yield from _walk(e.then)


def parse_card(entry: dict) -> Card:
    c = entry.get("card") or {}
    cost = c.get("cost") or {"kind": "stamina", "value": 0}
    eff: list[Effect] = []
    for s in _join_fragments(entry.get("effects", [])):
        eff.extend(_seq(_P(s)))
    conds, res_costs, rest = [], [], []
    start = once = False
    for e in eff:
        if isinstance(e, UseCond):
            conds.append(e.cond)
        elif isinstance(e, ResCost):
            res_costs.append((e.res, e.amount))
        elif isinstance(e, StaminaCostLine):
            pass  # the icon's red cost (card.cost) is the source of truth
        elif isinstance(e, StartInHand):
            start = True
        elif isinstance(e, OnceLine):
            once = True
        else:
            rest.append(e)
    tags = entry.get("tags", [])
    unknown = tuple(e.text for e in _walk(rest) if isinstance(e, Unknown))
    stamina = (cost.get("value") or 0) if cost["kind"] in ("stamina", "stamina_direct") else 0
    if cost["kind"] == "resource" and not res_costs and cost.get("resource") in RES:
        res_costs.append((RES[cost["resource"]], cost["value"]))
    plan = entry.get("type") or (c.get("plan") or "")
    return Card(
        name=entry["name"], plan=plan, card_type=c.get("card_type") or "active", rarity=c.get("rarity") or "",
        upgraded=bool(entry.get("upgraded")), cost=stamina, direct=cost["kind"] == "stamina_direct",
        res_costs=tuple(res_costs), conds=tuple(conds), effects=tuple(rest),
        once=once or "レッスン中1回" in tags or bool(c.get("once_per_lesson")),
        unique="重複不可" in tags or bool(c.get("unique")), start_in_hand=start,
        lines=tuple(entry.get("effects", [])), unknown=unknown, tags=frozenset(_effect_tags(rest)),
    )


DEFAULT_ZUKAN = Path(__file__).resolve().parents[3] / "data" / "zukan" / "zukan.json"


def zukan_path() -> Path:
    import os
    if p := os.environ.get("GK_ZUKAN"):
        return Path(p)
    if os.environ.get("GK_DATA"):
        return Path(os.environ["GK_DATA"]) / "zukan" / "zukan.json"
    return DEFAULT_ZUKAN


def load_cards(rules: str | Path | None = None) -> dict[str, Card]:
    """name → Card from the compiled rule DB (gk.exam.rulelang.load_cards: rules/cards.json + overrides.json).
    No text is parsed; gk.exam.compiler.parse_catalogue is the parse straight from zukan.json."""
    from .rulelang import load_cards as _load
    return _load(rules)


def load_entries(path: str | Path | None = None) -> list[dict]:
    return json.loads(Path(path or zukan_path()).read_text())["kinds"]["card"]

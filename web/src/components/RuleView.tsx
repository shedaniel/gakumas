import {
  ArrowRightLeft,
  Clock,
  Layers,
  type LucideIcon,
  Play,
  Repeat2,
  Sprout,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import {
  CARD_FIELD,
  CARD_TYPE,
  type CardRule,
  type Cond,
  type ItemSpec,
  FLAG,
  type Rule,
  STANCE,
  STATUS,
  type StatusKey,
  TURN_STATUS,
  TURN_TYPE,
  PLACE,
  ZONE_WHERE,
  buffInfo,
  cardsLabel,
  filterLabel,
  isStatus,
  n,
} from "@/lib/rules";
import { type StatusVals, statusName, useStatusCatalogue } from "@/lib/statuses";
import { cn } from "@/lib/utils";
import { StatusHover, StatusIcon } from "@/components/StatusInfo";

/**
 * Draws compiled exam rules (lib/rules.ts) the way the game words them: a status chip per resource,
 * numbers in bold, a badge for each trigger, condition chips, and nested bodies indented under them.
 * `RuleCard` adds a card's cost, flags and use conditions; `RuleBody` is the effects alone. Every
 * view keeps the game's own text one click away (原文).
 */

/** Finder-tag dot per status; literal class names so Tailwind keeps them. */
const ST_DOT: Record<StatusKey | "stance" | "debuff" | "bad", string> = {
  score: "bg-st-score",
  stamina: "bg-st-stamina",
  genki: "bg-st-genki",
  impression: "bg-st-impression",
  motivation: "bg-st-motivation",
  focus: "bg-st-focus",
  good: "bg-st-good",
  perfect: "bg-st-perfect",
  fullpower: "bg-st-fullpower",
  enthusiasm: "bg-st-enthusiasm",
  stance: "bg-st-stance",
  debuff: "bg-st-debuff",
  bad: "bg-destructive",
};

/** The dot colour of a status, stance, or "bad" / "debuff". */
export function statusDot(k: string): string {
  if (k in ST_DOT) return ST_DOT[k as keyof typeof ST_DOT];
  return STANCE[k] ? ST_DOT.stance : ST_DOT.debuff;
}

const chip = "inline-flex shrink-0 items-center gap-1 whitespace-nowrap";

/** A coloured dot, like a Finder tag. */
export function Dot({ tone, className }: { tone: string; className?: string }) {
  return <span aria-hidden className={cn("size-[7px] shrink-0 rounded-full", statusDot(tone), className)} />;
}

/**
 * A status the way Finder shows a tag: its official icon (a coloured dot when the game has none we know),
 * then the word; `children` follow (a number, usually). Hovering or tapping it explains the status
 * (StatusHover); `vals` fill the explanation's numbers.
 */
export function StatusChip({
  res,
  label,
  tone,
  vals,
  children,
  className,
}: {
  res: string;
  label?: string;
  tone?: string;
  vals?: StatusVals;
  children?: ReactNode;
  className?: string;
}) {
  const word = label ?? (isStatus(res) ? STATUS[res] : STANCE[res] ?? filterLabel(res) ?? res);
  const c = useStatusCatalogue();
  const name = statusName(c, res, word);
  const entry = name ? c.byName.get(name) : undefined;
  return (
    <StatusHover name={name} vals={vals} detail={children}>
      <span className={cn(chip, className)}>
        <StatusIcon entry={entry} fallback={<Dot tone={tone ?? res} />} />
        <span>{word}</span>
        {children}
      </span>
    </StatusHover>
  );
}

/** A number the eye should land on. */
function Num({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("font-semibold text-foreground tabular-nums", className)}>{children}</span>;
}

function Plain({ children }: { children: ReactNode }) {
  return <span className="text-muted-foreground">{children}</span>;
}

/** Things that are not statuses (draws, plays, flags): plain text, an optional muted icon. */
function Tag({ icon: Icon, children, className }: { icon?: LucideIcon; children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1 wrap-anywhere", className)}>
      {Icon && <Icon className="size-3 shrink-0 text-muted-foreground" />}
      <span>{children}</span>
    </span>
  );
}

const OP: Record<string, string> = { ">=": "≥", "<=": "≤", "==": "=", "<": "<", ">": ">" };

/** A condition as one chip (or a short phrase). */
export function CondView({ c }: { c: Cond }) {
  const v = n(c.value);
  const op = OP[c.op ?? ">="] ?? c.op;
  const not = c.negate ? "≠" : "";
  switch (c.test) {
    case "res":
      if (c.res === "score")
        return (
          <Tag>
            スコア {op} <Num>{v}</Num>
          </Tag>
        );
      return (
        <StatusChip res={c.res ?? ""}>
          <span className="opacity-70">{op}</span>
          <Num>{v}</Num>
        </StatusChip>
      );
    case "active":
      return <StatusChip res={c.res ?? ""}>状態</StatusChip>;
    case "inactive":
      return <StatusChip res={c.res ?? ""} className="line-through decoration-1">状態</StatusChip>;
    case "stamina_pct":
      return (
        <StatusChip res="stamina">
          <span className="opacity-70">{op}</span>
          <Num>{v}%</Num>
        </StatusChip>
      );
    case "stance":
      return (
        <StatusChip res={c.name ?? ""} label={`${not}${STANCE[c.name ?? ""] ?? c.name}${c.value ? `${v}段階目` : ""}`} />
      );
    case "any_stance":
      return <StatusChip res="strength" label="指針あり" />;
    case "turn_type":
      return (
        <span className={chip}>
          <span aria-hidden className={cn("size-[7px] rounded-full", c.name === "vo" ? "bg-vo" : c.name === "da" ? "bg-da" : "bg-vi")} />
          {c.negate ? "非" : ""}
          {TURN_TYPE[c.name ?? ""] ?? c.name}ターン
        </span>
      );
    case "buff":
      return <StatusChip res={c.name ?? ""} label={`${buffInfo(c.name ?? "").ja}状態`} />;
    case "hand_named_ge":
      return (
        <Tag>
          手札に「{c.name}」<Num>{v}</Num>枚
        </Tag>
      );
    case "last_type":
      return <Tag>直前に{filterLabel(c.name)}</Tag>;
    case "stance_count":
      return (
        <StatusChip res={c.name ?? ""} label={`${STANCE[c.name ?? ""] ?? c.name}に変更`}>
          <Num>{v}</Num>回以上
        </StatusChip>
      );
  }
  const simple: Record<string, ReactNode> = {
    turn_ge: (
      <>
        <Num>{v}</Num>ターン目以降
      </>
    ),
    turn_eq: (
      <>
        <Num>{v}</Num>ターン目
      </>
    ),
    turns_left_le: (
      <>
        残り<Num>{v}</Num>ターン以内
      </>
    ),
    last_turn: "最終ターン",
    trouble_ge: (
      <>
        トラブル<Num>{v}</Num>枚以上
      </>
    ),
    removed_ge: (
      <>
        除外<Num>{v}</Num>枚以上
      </>
    ),
    pile_ge: (
      <>
        山札+捨札<Num>{v}</Num>枚以上
      </>
    ),
    stance_changes: (
      <>
        指針変更<Num>{v}</Num>回以上
      </>
    ),
    clear_pct_le: (
      <>
        クリア率<Num>{v}%</Num>以下
      </>
    ),
    fullpower_total_ge: (
      <>
        累積全力値<Num>{v}</Num>以上
      </>
    ),
    never: "使用不可",
  };
  const body = simple[c.test];
  return (
    <Tag icon={c.test.startsWith("turn") || c.test === "last_turn" ? Clock : undefined}>
      {c.negate ? "非 " : ""}
      {body ?? c.test}
    </Tag>
  );
}

function Conds({ conds, label = "条件" }: { conds: Cond[]; label?: string }) {
  if (!conds.length) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span className="text-[10px] font-semibold tracking-wide text-muted-foreground">{label}</span>
      {conds.map((c, i) => (
        <CondView key={i} c={c} />
      ))}
    </span>
  );
}

const EVENT: Record<string, string> = {
  turn_start: "ターン開始時",
  turn_drawn: "ターン開始後",
  turn_end: "ターン終了時",
  skip: "スキップ時",
  cost_stamina: "体力消費時",
  removed: "除外時",
  fullpower_end: "全力終了時",
  stance_change: "指針変更時",
};

/** A trigger's event as a badge: ターン開始時, アクティブスキルカード使用後, 集中が増加した時… */
function eventText(t: Rule): ReactNode {
  const ev = typeof t.event === "string" ? t.event : "";
  const f = filterLabel(t.filter);
  const card = cardsLabel(t.filter);
  const of = t.filter === "self" ? "の" : "";
  switch (ev) {
    case "use":
      return `${card}${of}使用時`;
    case "used":
      return `${card}${of}使用後`;
    case "every_use":
      return (
        <>
          {t.filter === "turn" ? "ターン内に" : ""}
          {card}を<Num>{t.n}</Num>回使用するごと
        </>
      );
    case "gain":
      return (
        <>
          {f}が増加した時{t.n ? <>（{t.n}以上）</> : null}
        </>
      );
    case "gain_count":
      return (
        <>
          {f}を<Num>{t.n}</Num>回獲得するごと
        </>
      );
    case "stance_enter":
      return `${STANCE[t.filter ?? ""] ?? f}${t.n && t.n > 1 ? `${t.n}段階目` : ""}に変更した時`;
    case "stance_change":
      return t.n && t.n > 1 ? (
        <>
          指針を<Num>{t.n}</Num>回変更するごと
        </>
      ) : (
        "指針変更時"
      );
    case "move":
      return `${PLACE[t.filter ?? ""] ?? f}に移動した時`;
    case "every_turns":
      return (
        <>
          <Num>{t.n}</Num>ターンごと
        </>
      );
  }
  return (EVENT[ev] ?? ev) + (f ? `（${f}）` : "");
}

function Badge({ children }: { children: ReactNode; tone?: "trigger" | "time" | "grow"; icon?: LucideIcon }) {
  return (
    <span className="inline-flex h-[18px] shrink-0 items-center rounded-[4px] bg-secondary px-1.5 text-[11px] font-medium whitespace-nowrap text-secondary-foreground ring-1 ring-border ring-inset">
      {children}
    </span>
  );
}

/** A use limit as a pill; `left` (from the emulator) turns it into 残り left/limit. */
export function LimitPill({ limit, left, children }: { limit?: number | null; left?: number | null; children?: ReactNode }) {
  if (limit == null && !children) return null;
  return (
    <span className={cn("shrink-0 text-[11px] whitespace-nowrap text-muted-foreground tabular-nums", left === 0 && "line-through")}>
      {children ?? (left != null ? `残り ${left}/${limit}` : `${limit}回まで`)}
    </span>
  );
}

/** One effect, inline. Wrappers (trigger, if, delayed…) are handled by `RuleLine`. */
function Atom({ r }: { r: Rule }) {
  switch (r.do) {
    case "score": {
      const extra: ReactNode[] = [];
      if (r.focus_mult != null && r.focus_mult !== 1) extra.push(<Plain key="f">集中効果{n(r.focus_mult)}倍</Plain>);
      if (r.good_mult != null && r.good_mult !== 1) extra.push(<Plain key="g">好調効果{n(r.good_mult)}倍</Plain>);
      if (r.enth_mult != null && r.enth_mult !== 1) extra.push(<Plain key="e">熱意効果{n(r.enth_mult)}倍</Plain>);
      if (r.fp_pct) extra.push(<Plain key="p">+累積全力値の{r.fp_pct}%</Plain>);
      if (r.per_used) extra.push(<Plain key="u">+{r.per_used[1]}/使用{r.per_used[0]}枚</Plain>);
      return (
        <>
          <StatusChip res="score" />
          <Num>+{n(r.value)}</Num>
          {r.times != null && r.times !== 1 && <Num>×{r.times}</Num>}
          {extra}
        </>
      );
    }
    case "score_pct": {
      const src =
        r.res === "consumed_genki" ? "消費した元気" : r.res === "fullpower_total" ? "累積全力値" : isStatus(r.res) ? null : r.res;
      return (
        <>
          {src ? <Tag>{src}</Tag> : <StatusChip res={r.res ?? ""} />}
          <Plain>の</Plain>
          <Num>{n(r.pct)}%</Num>
          <Plain>分</Plain>
          <StatusChip res="score" />
        </>
      );
    }
    case "gain": {
      const turns = TURN_STATUS.has(r.res ?? "");
      return (
        <>
          <StatusChip res={r.res ?? ""} label={r.fixed ? `固定${STATUS[r.res as StatusKey] ?? r.res}` : undefined} />
          <Num>
            +{n(r.amount)}
            {turns ? <span className="text-[11px] font-medium">ターン</span> : null}
          </Num>
          {r.mot_mult != null && r.mot_mult !== 1 && <Plain>やる気効果{n(r.mot_mult)}倍</Plain>}
          {r.per_used && (
            <Plain>{r.per_used[0] > 0 ? `+${r.per_used[1]}/使用${r.per_used[0]}枚` : `${r.per_used[1]}/山札+捨札${-r.per_used[0]}枚`}</Plain>
          )}
          {r.turns ? <Plain>({r.turns}ターン)</Plain> : null}
        </>
      );
    }
    case "consume":
      return (
        <>
          <StatusChip res={r.res ?? ""} label={r.res === "stamina" ? "固定体力" : undefined} />
          <Num className="text-destructive">−{n(r.amount)}</Num>
        </>
      );
    case "res_cost":
      return (
        <>
          <StatusChip res={r.res ?? ""} />
          <Num>−{n(r.amount)}</Num>
        </>
      );
    case "set_res":
      return (
        <>
          <StatusChip res={r.res ?? ""} />
          {r.half ? <Plain>を半分にする</Plain> : <><Plain>を</Plain><Num>{n(r.value)}</Num><Plain>にする</Plain></>}
        </>
      );
    case "mul_res":
      return (
        <>
          <StatusChip res={r.res ?? ""} />
          <Num>×{n(r.factor)}</Num>
        </>
      );
    case "convert": {
      const consumed = r.src?.startsWith("consumed_");
      const src = consumed ? (r.src ?? "").slice(9) : (r.src ?? "");
      return (
        <>
          {consumed && <Plain>消費した</Plain>}
          <StatusChip res={src} />
          <Plain>の</Plain>
          <Num>{n(r.pct)}%</Num>
          <Plain>分</Plain>
          <StatusChip res={r.dst ?? ""} />
          <Plain>増加</Plain>
        </>
      );
    }
    case "heal":
      return (
        <>
          <StatusChip res="stamina" label="体力回復" />
          {r.amount ? <Num>+{n(r.amount)}</Num> : null}
          {r.pct_max ? (
            <>
              <Plain>最大体力の</Plain>
              <Num>{n(r.pct_max)}%</Num>
            </>
          ) : null}
        </>
      );
    case "lose_stamina":
      return (
        <>
          <StatusChip res="stamina" label="固定体力" />
          <Plain>最大体力の</Plain>
          <Num className="text-destructive">−{n(r.pct_max)}%</Num>
        </>
      );
    case "buff": {
      const b = buffInfo(r.kind ?? "");
      const tone = b.res ?? (b.bad ? "debuff" : r.kind === "metamorphosis" ? "stance" : "score");
      const meta = r.kind === "metamorphosis" ? (r.value === 2 ? "（披露）" : "（支度）") : "";
      return (
        <>
          <StatusChip res={r.kind ?? ""} tone={b.bad ? "bad" : tone} label={`${b.ja}${meta}`} />
          {r.value && r.kind !== "metamorphosis" ? (
            <Num className={cn(b.bad && "text-destructive")}>
              {b.pct ? (b.bad ? "" : "+") : "+"}
              {n(r.value)}
              {b.pct ? "%" : b.count ? "回" : ""}
            </Num>
          ) : null}
          {r.turns ? (
            <Plain>
              <Num>{r.turns}</Num>ターン
            </Plain>
          ) : null}
        </>
      );
    }
    case "draw":
      return (
        <Tag icon={Layers}>
          スキルカードを<Num>{r.n ?? 1}</Num>枚引く
        </Tag>
      );
    case "extra_play":
      return (
        <Tag icon={Play}>
          スキルカード使用数<Num>+{r.n ?? 1}</Num>
        </Tag>
      );
    case "extra_turn":
      return (
        <Tag icon={Clock}>
          ターン追加<Num>+{r.n ?? 1}</Num>
        </Tag>
      );
    case "stance":
      return (
        <>
          <StatusChip res={r.kind ?? ""} label={`${STANCE[r.kind ?? ""] ?? r.kind}${r.level && r.level !== 1 ? `${r.level}段階目` : ""}`} />
          <Plain>に変更</Plain>
        </>
      );
    case "zone":
      return <Tag icon={ArrowRightLeft}>{zoneText(r)}</Tag>;
    case "card_mod":
      return (
        <>
          <Tag>{cardsLabel(r.scope)}</Tag>
          <Plain>の{CARD_FIELD[r.field ?? ""] ?? r.field}</Plain>
          <Num className={(r.delta ?? 0) < 0 ? "text-destructive" : ""}>
            {(r.delta ?? 0) > 0 ? "+" : ""}
            {r.delta}
          </Num>
          {r.limit ? <Plain>({r.limit}回まで)</Plain> : null}
        </>
      );
    case "repeat_next":
      return (
        <Tag icon={Repeat2}>
          次の{r.active_only ? "アクティブ" : ""}スキルカードの効果をもう<Num>{r.n}</Num>回
          {r.uses && r.uses !== 1 ? `（${r.uses}回）` : ""}
          {r.turns ? `（${r.turns}ターン）` : ""}
        </Tag>
      );
    case "next_cost":
      return (
        <Tag>
          次のスキルカードの消費体力<Num>{n(r.value)}</Num>
          {r.uses && r.uses !== 1 ? `（${r.uses}回）` : ""}
        </Tag>
      );
    case "use_cond":
      return r.cond ? <Conds conds={[r.cond]} label="使用条件" /> : null;
    case "unknown":
      return (
        <span className="rounded border border-dashed border-warning/60 px-1 text-[11px] text-warning" title="エンジンが読めない文">
          ？{r.text}
        </span>
      );
  }
  return <Tag>{r.do}</Tag>;
}

function zoneText(r: Rule): ReactNode {
  const where = ZONE_WHERE[r.where ?? ""] ?? r.where ?? "";
  const src = r.src === "pile" ? "山札か捨札の" : r.src === "deck" ? "山札の" : "";
  switch (r.op) {
    case "hold_self":
      return "自身を保留に移動";
    case "hold_hand":
      return "手札を選択し保留に移動";
    case "hold_pick":
      return `${src}スキルカードを選択し保留に移動`;
    case "unhold_to_hand":
      return "保留のスキルカードを手札に移動";
    case "gen_sleepy":
      return `眠気を${where}に生成`;
    case "remove_sleepy":
      return "眠気を除外";
    case "upgrade_hand":
      return "手札をすべてレッスン中強化";
    case "replace_hand":
      return "手札をすべて入れ替える";
    case "move_random":
      return `ランダムな${src}スキルカード${r.name ? `(${CARD_TYPE[r.name] ?? r.name})` : ""}${r.n ?? 1}枚を${where}に移動`;
    case "move_named":
      return `${src}「${r.name}」を${where}に移動`;
    case "unremove":
      return `除外にあるスキルカード${r.n && r.n > 1 ? `${r.n}枚` : ""}を${where}に移動`;
    case "gen_named":
      return `「${r.name}」を${where}に生成`;
    case "gen_upgraded_to_hand":
      return "ランダムな強化済みスキルカードを手札に生成";
    case "play_random_hand":
      return `ランダムな手札${r.name ? `(${CARD_TYPE[r.name] ?? r.name})` : ""}${r.n ?? 1}枚をコストなしで使用`;
    case "play_held":
      return "保留のスキルカードをコストなしで使用";
  }
  return [r.op, r.name, where].filter(Boolean).join(" ");
}

const WRAPPERS = new Set(["trigger", "if", "delayed", "stage_start", "growth", "replay"]);

/** Runs of plain effects on one wrapping row; wrappers each get their own block. */
function groups(rules: Rule[]): Rule[][] {
  const out: Rule[][] = [];
  for (const r of rules) {
    const last = out.at(-1);
    if (!WRAPPERS.has(r.do) && last && !WRAPPERS.has(last[0].do)) last.push(r);
    else out.push([r]);
  }
  return out;
}

function Row({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs leading-5", className)}>{children}</div>;
}

/** A wrapped block: header (badges, conditions) over an indented body. */
function Block({ head, body }: { head: ReactNode; body: Rule[] }) {
  return (
    <div className="flex flex-col gap-1">
      <Row>{head}</Row>
      <div className="ml-1.5 border-l-2 border-border pl-2.5">
        <RuleBody rules={body} />
      </div>
    </div>
  );
}

function RuleLine({ r, left }: { r: Rule; left?: number | null }) {
  switch (r.do) {
    case "trigger": {
      return (
        <Block
          head={
            <>
              <Badge>{eventText(r)}</Badge>
              {r.cond && <CondView c={r.cond} />}
              {r.turns ? <Badge tone="time" icon={Clock}>{r.turns}ターンの間</Badge> : null}
              {r.until != null ? <Badge tone="time" icon={Clock}>{r.until}ターン目まで</Badge> : null}
              <LimitPill limit={r.limit} left={left} />
            </>
          }
          body={r.then ?? []}
        />
      );
    }
    case "if":
      return <Block head={r.cond ? <Conds conds={[r.cond]} label="もし" /> : null} body={r.then ?? []} />;
    case "delayed": {
      const t = r.turns ?? 1;
      const when = t < 0 ? "最終ターン" : t === 1 ? "次のターン" : `${t}ターン後`;
      return <Block head={<Badge tone="time" icon={Clock}>{when}{r.at_end ? "終了時" : ""}</Badge>} body={r.then ?? []} />;
    }
    case "stage_start":
      return <Block head={<Badge>試験・ステージ開始時</Badge>} body={r.then ?? []} />;
    case "growth": {
      const ev = typeof r.event === "object" ? r.event : undefined;
      return (
        <Block
          head={
            <>
              <Badge tone="grow" icon={Sprout}>成長</Badge>
              {ev && <Badge>{eventText(ev)}</Badge>}
              {ev?.cond && <CondView c={ev.cond} />}
            </>
          }
          body={r.mods ?? []}
        />
      );
    }
    case "replay": {
      const ev = typeof r.event === "object" ? r.event : undefined;
      return (
        <Row>
          <Badge tone="grow" icon={Repeat2}>再演</Badge>
          {ev && <Badge>{eventText(ev)}</Badge>}
          <Plain>自身を再使用</Plain>
          <LimitPill limit={r.limit} />
          {r.per_turn ? <LimitPill>ターン内{r.per_turn}回</LimitPill> : null}
        </Row>
      );
    }
  }
  return null;
}

/** Map limits are per produce run. Never infer remaining uses from battle triggers. */
export function ItemBody({ spec, stage = false }: { spec: ItemSpec; stage?: boolean }) {
  const route = spec.challenge_path;
  const warning = route
    ? (stage && (route === "school" || route === "every3") ? "試験ボーナスの発動履歴なし" : null)
    : spec.map_trigger ? null
    : spec.domain === "battle" ? "バトル効果の一部未反映"
    : spec.domain === "mixed" ? "連動効果の一部未反映"
    : "育成効果の一部未反映";
  return (
    <div className="flex flex-col gap-1.5 text-xs">
      <Row>
        {spec.hard && <Badge>高難易度</Badge>}
        <span className="font-medium">{spec.event}</span>
        {spec.condition && <Tag>{spec.condition.text}</Tag>}
        {spec.limit != null && <LimitPill>{spec.limit_scope === "produce" ? "プロデュース中" : "レッスン内"}{spec.limit}回</LimitPill>}
      </Row>
      <Row className="border-l-2 pl-2">
        {spec.effects.map((e, i) => (
          <span key={i}>
            {e.op === "stat" ? <Tag>{e.target}上昇 <Num>+{e.amount}</Num></Tag>
              : e.op === "heal" ? <Tag>体力回復 <Num>{e.amount}</Num></Tag>
              : e.text}
          </span>
        ))}
      </Row>
      {warning && <span className="text-[11px] text-warning">{warning}</span>}
    </div>
  );
}

/** Effects as rows. `left[i]` is the uses left of the i-th top-level limited trigger. */
export function RuleBody({ rules, left }: { rules: Rule[]; left?: (number | null)[] }) {
  let k = 0;
  return (
    <div className="flex flex-col gap-1.5">
      {groups(rules).map((g, i) =>
        WRAPPERS.has(g[0].do) ? (
          <RuleLine key={i} r={g[0]} left={g[0].do === "trigger" && g[0].limit != null ? left?.[k++] : undefined} />
        ) : (
          <Row key={i}>
            {g.map((r, j) => (
              <span key={j} className="inline-flex max-w-full flex-wrap items-center gap-1">
                <Atom r={r} />
              </span>
            ))}
          </Row>
        ),
      )}
    </div>
  );
}

/** 原文 toggle: compiled view by default, the game's own lines on demand. */
export function WithSource({ source, ruleText, children }: { source: string[]; ruleText?: string; children: ReactNode }) {
  const [mode, setMode] = useState<"rule" | "src" | "raw">("rule");
  return (
    <div className="flex flex-col gap-1.5">
      {mode === "rule" ? (
        children
      ) : mode === "src" ? (
        <ul className="flex flex-col gap-0.5 text-xs leading-5">
          {source.map((l, i) => (
            <li key={i}>{l}</li>
          ))}
        </ul>
      ) : (
        <pre className="font-mono text-[11px] leading-4 whitespace-pre-wrap text-muted-foreground">{ruleText}</pre>
      )}
      <div className="flex justify-end gap-0.5">
        {(
          [
            ["rule", "効果"],
            ["src", "原文"],
            ...(ruleText ? [["raw", "rule"] as const] : []),
          ] as const
        ).map(([m, l]) => (
          <button
            key={m}
            aria-pressed={mode === m}
            onClick={(e) => {
              e.stopPropagation();
              setMode(m);
            }}
            className={cn(
              "rounded px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
              mode === m && "bg-secondary font-semibold text-foreground",
            )}
          >
            {l}
          </button>
        ))}
      </div>
    </div>
  );
}

/** The cost of a card as deductions: 体力 −n (体力(直接), red, for a direct cost), or the resource it consumes (集中 −2). */
export function CostPill({ cost, current }: { cost: CardRule["cost"]; current?: number | null }) {
  const res = Object.entries(cost.resources ?? {});
  const stamina = current ?? cost.stamina;
  return (
    <span className="inline-flex items-center gap-2 tabular-nums">
      {(stamina > 0 || !res.length) && (
        <StatusChip res="stamina" tone={cost.direct ? "bad" : "stamina"} label={cost.direct ? "体力(直接)" : "体力"} className={cn(cost.direct && "text-destructive")}>
          <Num className={cn(cost.direct && "text-destructive")}>{stamina > 0 ? `−${stamina}` : "0"}</Num>
          {current != null && current !== cost.stamina && <s className="text-muted-foreground">−{cost.stamina}</s>}
        </StatusChip>
      )}
      {res.map(([k, v]) => (
        <StatusChip key={k} res={k}>
          <Num>−{n(v)}</Num>
        </StatusChip>
      ))}
    </span>
  );
}

/** A skill card's whole rule: type, cost, flags, use conditions, then its effects. */
export function RuleCard({ card, current, source = true }: { card: CardRule; current?: number | null; source?: boolean }) {
  const meta = [card.type ? CARD_TYPE[card.type] ?? card.type : "", ...card.flags.map((f) => FLAG[f] ?? f)].filter(Boolean);
  const head = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <CostPill cost={card.cost} current={current} />
      <span className="text-muted-foreground">{meta.join(" · ")}</span>
      {card.status === "partial" && <span className="text-warning">一部未対応</span>}
    </div>
  );
  const body = (
    <div className="flex flex-col gap-1.5">
      {card.use_if.length > 0 && (
        <Row>
          <Conds conds={card.use_if} label="使用条件" />
        </Row>
      )}
      <RuleBody rules={card.rules} />
    </div>
  );
  return (
    <div className="flex flex-col gap-2">
      {head}
      {source ? (
        <WithSource source={card.source_text} ruleText={card.rule_text}>
          {body}
        </WithSource>
      ) : (
        body
      )}
    </div>
  );
}

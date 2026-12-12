// Turn 1, second decision from the 1797087333 midterm trace. The screenshot supplies
// unrounded means and sample counts for the four visible moves. Instance IDs are local
// to this replay. The hidden Skip has only the rounded trace mean and spread. Use the wire parser’s default of zero for the missing count.
export const midterm = {
  active: true, source: "produce", stage: "midterm",
  view: {
    turn: 1, max_turns: 10, stamina: 33, max_stamina: 36, plays_left: 1,
    hand: [{ inst: 1, name: "ステップの基本+", icon: "/zukan/icons/card/0467.png" }, { inst: 2, name: "発勝負", icon: "/zukan/icons/card/0165.png" }],
  },
  played: { action: 2, name: "発勝負" },
  history: [{ move: 2, turn: 1, action: 2, name: "発勝負", pending: true }],
  recommend: { objective: "mean", ranked: [
    { action: 2, name: "発勝負", mean: 2668.5, rollouts: 587, p10: 2076, p90: 3011 },
    { action: "drink:0", name: "初星水", mean: 2659.7, rollouts: 36, p10: 2104, p90: 2970 },
    { action: "drink:1", name: "初星ホエイプロテイン", mean: 2621.1, rollouts: 555, p10: 1985, p90: 3001 },
    { action: 1, name: "ステップの基本+", mean: 2610, rollouts: 587, p10: 1952, p90: 3007 },
    { action: "skip", name: "スキップ", mean: 2450, rollouts: 0, p10: 1874, p90: 2998 },
  ] },
};

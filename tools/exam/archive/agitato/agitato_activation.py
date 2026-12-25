"""Build a standalone final-only probe against installed release libraries."""
import argparse
from collections import Counter, defaultdict
import contextlib
import io
import json
from math import sqrt
from pathlib import Path
from statistics import mean, stdev
import subprocess
import tempfile

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT, reconstruct
from gk.exam.stage import observed_turn_type


def capture():
    trace, = (DATA / 'road/traces').glob('*Agitato*1797067443.jsonl')
    stage = json.loads((DATA / 'produce/reviews/20261212-175135.stage.json').read_text())
    with contextlib.redirect_stdout(io.StringIO()):
        deck = reconstruct(trace, stage)
    for r in map(json.loads, trace.read_text().splitlines()):
        if r['t'] > stage['saved'] and r.get('play'):
            i = r['turn'] - 1
            stage['turns'][i] = observed_turn_type(stage['turns'][i], r['type'], r['mult'], stage['mults'])
    assert stage['turns'] == 'vi vi vi vo da vo da vi da vo da vi'.split()
    assert stage['mults'] == dict(vo=11.30, da=9.24, vi=19.85)
    assert stage['rivals_seen'][-1]['rivals'] == [387596, 256693, 143025, 121901]
    assert stage['rivals_seen'][-2]['ours'] == 74393
    assert len(deck) == 25 and stage['stamina'] == 45
    assert stage['drinks'] == ['初星スペシャル青汁', 'スタミナ爆発ドリンク', 'アイスコーヒ一']
    stage['drinks'][2] = 'アイスコーヒー'
    rules = stage['rules']
    assert len(rules['items']) == 5 and all(x[0]['do'] == 'unknown' for x in rules['items'][-2:])
    rules['items'][-2:] = [[dict(do='stage_start', then=[
        dict(do='gain', res='focus', amount=8), dict(do='buff', kind='score_boost', value=15)])]]
    return dict(deck=deck, items=rules['items'], events=rules['events'],
                **{k: stage[k] for k in ('stamina', 'turns', 'mults', 'drinks')})


ARMS = ['control', 'defer', 'rush', 'bank', 'vinegar', 'fetch', 'whey']


def metrics(row):
    expected = 365 if row['arm'] in ('vinegar', 'whey', 'fetch') else 445
    assert row['cash'] == expected and row['pick'] != '眠気'
    assert row['installs'] >= row['by9'] and row['by9'] <= row['master'] - row['missed']
    assert (row['by9'] > 0) == (0 < row['first'] <= 9)
    score, plays = row['points'], row['plays']
    late = (7, 11)  # T8 and T12, the last two Visual turns
    assert len(score) == len(plays) == 12 and sum(score) == row['score']
    return dict(grade=row['grade'], score=row['score'], early=int(0 < row['first'] <= 6),
                by9=row['by9'], installs=row['installs'], before=sum(score[:6]),
                t8=score[7], t12=score[11],
                plays=sum(plays), visual=mean(score[t] for t in late),
                visual_plays=mean(plays[t] for t in late),
                good=row['opening'][11][0], focus=row['opening'][11][1],
                fail=int(row['rank'] > 3), first=int(row['rank'] == 1),
                ss_plus=int(row['grade'] >= 18000), sss=int(row['grade'] >= 20000),
                sss_plus=int(row['grade'] >= 23000))


def interval(values):
    m = mean(values)
    half = 1.96 * stdev(values) / sqrt(len(values))
    return tuple(round(v, 2) for v in (m, m - half, m + half))


def summarize(paths):
    groups = defaultdict(dict)
    for path in paths:
        for row in map(json.loads, path.read_text().splitlines()):
            arm, seed = row['arm'], row['seed']
            assert arm in ARMS and seed not in groups[arm]
            groups[arm][seed] = row
    seeds = sorted(next(iter(groups.values())))
    assert len(seeds) > 1 and all(sorted(group) == seeds for group in groups.values())
    print(len(seeds), 'paired deals', seeds[0], 'to', seeds[-1])
    stats = {}
    for arm, group in groups.items():
        rows = [group[k] for k in seeds]
        sample = [metrics(row) for row in rows]
        stats[arm] = {k: [item[k] for item in sample] for k in sample[0]}
        cols = stats[arm]
        print(arm, {k: round(mean(v), 2) for k, v in cols.items()})
        print('  counts', {k: sum(cols[k]) for k in ('early', 'fail', 'first', 'ss_plus', 'sss', 'sss_plus')},
              {k: sum(row[k] for row in rows) for k in ('seen', 'low', 'lost', 'master', 'missed', 'recall')},
              'points per play on late Visual', round(sum(cols['visual']) / sum(cols['visual_plays'])),
              'pick', Counter(row['pick'] for row in rows))
        print('  changed deals', sum(bool(row['overrides']) for row in rows),
              'late Visual points per game', round(2 * mean(cols['visual'])))
        print('  first activation (0 if none)', sorted(Counter(r['first'] for r in rows).items()),
              '黒酢 → 最高傑作 on turn', sorted(Counter(
                  r['pick_turn'] for r in rows if r['pick'] == '最高傑作').items()))
    comparisons = [(arm, 'control') for arm in ARMS[1:]] + [
        ('bank', 'rush'), ('fetch', 'vinegar'), ('fetch', 'whey'),
    ]
    for arm, base in comparisons:
        if arm not in stats or base not in stats:
            continue
        diff = {k: [x - y for x, y in zip(v, stats[base][k], strict=True)]
                for k, v in stats[arm].items()}
        print(arm, 'minus', base, 'paired means with approximate 95% intervals',
              {k: interval(v) for k, v in diff.items() if k not in ('fail', 'first', 'ss_plus', 'sss', 'sss_plus')})
        print('  paired transitions (up, down)',
              {k: (sum(x > 0 for x in v), sum(x < 0 for x in v))
               for k, v in diff.items() if k in ('grade', 'fail', 'first', 'ss_plus', 'sss', 'sss_plus')})
        if arm == 'rush':
            print('  first turn changed', sum(groups[arm][k]['first'] != groups[base][k]['first'] for k in seeds))
        if arm == 'defer':
            assert not any(stats[arm]['early'])
            # The arms first diverge precisely when ordinary search selects an early play.
            for i in range(len(seeds)):
                if not stats[base]['early'][i]:
                    control = groups[base][seeds[i]]
                    assert groups[arm][seeds[i]] == dict(control, arm=arm)
            selected = [i for i, early in enumerate(stats[base]['early']) if early]
            if len(selected) > 1:
                print('  search minus deferral on', len(selected), 'affected pairs',
                      {k: interval([-v[i] for i in selected]) for k, v in diff.items()
                       if k in ('grade', 'score', 'by9', 'plays', 'visual', 'before', 't8', 't12')})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seed', type=int, default=12340000)
    p.add_argument('--pairs', type=int, default=96)
    p.add_argument('--rollouts', type=int, default=128)
    p.add_argument('--arms', nargs='+', choices=ARMS, default=ARMS)
    p.add_argument('--summary', nargs='+', type=Path)
    args = p.parse_args()
    if args.summary:
        return summarize(args.summary)
    if min(args.rollouts, args.pairs) < 1 or args.seed < 0:
        p.error('Provide positive counts and a nonnegative seed')
    deps = ROOT / 'target/release/deps'
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'probe'
        cmd = ['rustc', '--edition=2021', '-C', 'opt-level=0', '-C', 'debug-assertions=no', '-L', f'dependency={deps}']
        for lib in ('gk_produce', 'gk_exam', 'serde_json'):
            path, = deps.glob(f'lib{lib}-*.rlib')
            cmd.extend(['--extern', f'{lib}={path}'])
        subprocess.run([*cmd, Path(__file__).with_suffix('.rs'), '-o', exe], check=True)
        subprocess.run([exe, str(args.seed), str(args.pairs), str(args.rollouts), ','.join(args.arms)],
                       input=json.dumps(capture()), text=True, cwd=ROOT, check=True)


if __name__ == '__main__':
    main()

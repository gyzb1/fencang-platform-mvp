"""
仓库生命周期：按批次交货日判断各仓是否参与分仓，把不参与的仓的份额转出。

  succession  停止分货 / 关闭 / 筹备 的仓：份额整体转给继任仓（沿继任链找第一个参与分仓的仓）；
              没有继任仓时丢弃，由其余仓按比例分摊。
              模型重新训练、历史并入继任仓之前，模型仍会给旧仓出比例，靠这一步转走。
  pause       应急暂停的仓：份额按当前比例转给替补仓（未配置时用同组其他仓，再没有就用其余全部仓）。

施用位置：succession 在仓合并规则之前（规则里引用的旧仓按继任仓解析，见 Allocator.ratio），
pause 在全部比例层规则之后。两者都不改动的批次原样返回原数组。
"""
import numpy as np


def _spread(r, targets, amount, weights_from):
    """amount 按 weights_from 在 targets 上的比例分给 targets；比例都为 0 则均分。"""
    w = np.array([weights_from[t] for t in targets], dtype=float)
    w = w / w.sum() if w.sum() > 0 else np.full(len(targets), 1.0 / len(targets))
    for t, x in zip(targets, w):
        r[t] += amount * x


def _normalize(r):
    total = r.sum()
    if total <= 0:
        raise ValueError("没有参与分仓的仓：请检查仓状态与继任仓配置")
    return r / total


def succession(ratio, names, cfg, on):
    """返回 (新比例, [(原仓, 转入仓或 None, 份额)])。"""
    moves = []
    r = None
    for i, n in enumerate(names):
        if cfg.participating(n, on):
            continue
        if r is None:
            r = np.array(ratio, dtype=float)
        target = cfg.resolve(n, on)
        moves.append((n, target, float(r[i])))
        if target is not None:
            r[names.index(target)] += r[i]
        r[i] = 0.0
    if r is None:
        return ratio, moves
    if any(t is None for _, t, s in moves if s > 0):
        r = _normalize(r)
    return r, moves


def backups_of(cfg, name, names, on):
    """应急暂停 name 时的替补仓（只取参与分仓且未暂停的）。"""
    ok = [n for n in names if n != name and cfg.participating(n, on) and n not in cfg.paused]
    wh = cfg.warehouse(name)
    for cand in (list(wh.backup), [n for n in ok if wh.group and cfg.warehouse(n).group == wh.group]):
        picked = [n for n in cand if n in ok]
        if picked:
            return picked
    return ok


def pause(ratio, names, cfg, on):
    """返回 (新比例, [(暂停仓, [替补仓], 份额)])。"""
    hit = [n for n in names if n in cfg.paused]
    if not hit:
        return ratio, []
    r0 = np.array(ratio, dtype=float)
    r = r0.copy()
    moves = []
    for n in hit:
        i = names.index(n)
        targets = backups_of(cfg, n, names, on)
        if not targets:
            raise ValueError(f"{n} 已暂停，且没有可用的替补仓")
        moves.append((n, targets, float(r0[i])))
        _spread(r, [names.index(t) for t in targets], r0[i], r0)
        r[i] = 0.0
    return r, moves

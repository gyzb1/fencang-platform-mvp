"""
整数化：所有「比例 → 件数」都走这里，保证总量严格守恒（业务按件对账，差 1 件即判错）。
"""
import numpy as np


def largest_remainder(ratio, total):
    """比例 × 总量 → 整数，余数按小数部分从大到小补，合计 == total。"""
    raw = ratio * total
    base = np.floor(raw).astype(int)
    rem = int(round(total - base.sum()))
    if rem > 0:
        for i in np.argsort(-(raw - base))[:rem]:
            base[i] += 1
    return base


def fit_totals(values, target):
    """把一组非负整数按最大余数法调整到合计 == target（保持相对比例）。"""
    s = sum(values)
    if s == target or s <= 0:
        return list(values)
    raw = [v * target / s for v in values]
    base = [int(v) for v in raw]
    rem = target - sum(base)
    order = sorted(range(len(values)), key=lambda i: -(raw[i] - base[i]))
    i = 0
    while rem > 0 and order:
        base[order[i % len(order)]] += 1
        rem -= 1
        i += 1
    while rem < 0:
        cand = [i for i in order if base[i] > 0]
        if not cand:
            break
        base[cand[0]] -= 1
        rem += 1
    return base


def biproportional_round(row_totals, col_totals):
    """行列双边守恒的整数分配矩阵。

    返回 m[i][j]，满足 sum_j m[i][j] == row_totals[i] 且 sum_i m[i][j] == col_totals[j]。
    用于把「上传的各尺码数量」(行) 铺到「模型算出的各仓数量」(列)：尺码合计必须等于
    业务上传的原始数量，仓合计必须等于分仓结果。前提 sum(row) == sum(col)，由调用方保证。

    做法：先按 row*col/T 取整下界，再把余数按小数部分从大到小补给仍有行/列缺口的格子；
    每补一格同时消掉一个行缺口和一个列缺口，行缺口总数 == 列缺口总数，必定能补完。
    """
    n, m = len(row_totals), len(col_totals)
    T = sum(row_totals)
    if T <= 0:
        return [[0] * m for _ in range(n)]

    grid = [[0] * m for _ in range(n)]
    fracs = []
    for i in range(n):
        for j in range(m):
            exact = row_totals[i] * col_totals[j] / T
            grid[i][j] = int(exact)
            fracs.append((exact - grid[i][j], i, j))

    row_need = [row_totals[i] - sum(grid[i]) for i in range(n)]
    col_need = [col_totals[j] - sum(grid[i][j] for i in range(n)) for j in range(m)]

    fracs.sort(key=lambda t: -t[0])
    for _, i, j in fracs:
        if row_need[i] > 0 and col_need[j] > 0:
            grid[i][j] += 1
            row_need[i] -= 1
            col_need[j] -= 1
    # 兜底：小数并列/退化时上面可能没补满，再按缺口直接配对（任意格都可 +1，必定收敛）
    for i in range(n):
        while row_need[i] > 0:
            j = next((j for j in range(m) if col_need[j] > 0), None)
            if j is None:
                break
            grid[i][j] += 1
            row_need[i] -= 1
            col_need[j] -= 1
    return grid

"""Exact Stochastic Shortest Path (SSP) Policy Iteration with Tarjan SCC decomposition."""
from __future__ import annotations

MdpState = tuple[int, int, int, int, int]
Transitions = list[tuple[MdpState, float]]
Action = tuple[str, float, Transitions]
INF = 1e15
_MAX_DENSE_SCC = 120

_IndexedAction = tuple[float, list[tuple[int, float]], Action]


def _solve_linear(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; returns `None` when singular."""
    m = len(rhs)
    for col in range(m):
        piv = max(range(col, m), key=lambda r: abs(matrix[r][col]))
        if abs(matrix[piv][col]) < 1e-13:
            return None
        if piv != col:
            matrix[col], matrix[piv] = matrix[piv], matrix[col]
            rhs[col], rhs[piv] = rhs[piv], rhs[col]
        inv = 1.0 / matrix[col][col]
        row_c = matrix[col]
        for r in range(col + 1, m):
            factor = matrix[r][col] * inv
            if factor != 0.0:
                row_r = matrix[r]
                for k in range(col + 1, m):
                    row_r[k] -= factor * row_c[k]
                rhs[r] -= factor * rhs[col]
    sol = [0.0] * m
    for r in range(m - 1, -1, -1):
        total = rhs[r] - sum(matrix[r][k] * sol[k] for k in range(r + 1, m))
        sol[r] = total / matrix[r][r]
    return sol


def _tarjan_sccs(n: int, goal: set[int], acts: list[list[_IndexedAction]], pol_idx: list[int]) -> list[list[int]]:
    """Return Strongly Connected Components of the policy graph in reverse topological order."""
    disc = [-1] * n
    low = [0] * n
    on_stack = [False] * n
    stack: list[int] = []
    sccs: list[list[int]] = []
    counter = 0

    for root in range(n):
        if disc[root] != -1:
            continue
        call: list[tuple[int, int]] = [(root, 0)]
        disc[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack[root] = True
        while call:
            u, ei = call[-1]
            rows = () if (u in goal or pol_idx[u] < 0) else acts[u][pol_idx[u]][1]
            if ei < len(rows):
                call[-1] = (u, ei + 1)
                w = rows[ei][0]
                if disc[w] == -1:
                    disc[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack[w] = True
                    call.append((w, 0))
                elif on_stack[w] and disc[w] < low[u]:
                    low[u] = disc[w]
            else:
                call.pop()
                if low[u] == disc[u]:
                    comp: list[int] = []
                    while True:
                        w = stack.pop()
                        on_stack[w] = False
                        comp.append(w)
                        if w == u:
                            break
                    sccs.append(comp)
                if call and low[u] < low[call[-1][0]]:
                    low[call[-1][0]] = low[u]
    return sccs


def _eval_scc(
    comp: list[int],
    goal: set[int],
    acts: list[list[_IndexedAction]],
    pol_idx: list[int],
    values: list[float],
) -> bool:
    """Evaluate one SCC in-place; returns `False` if the SCC is improper (singular / unreachable)."""
    if len(comp) == 1:
        u = comp[0]
        if u in goal or pol_idx[u] < 0:
            return True
        cost, rows, _ = acts[u][pol_idx[u]]
        p_self = 0.0
        rhs = cost
        for j, p in rows:
            if j == u:
                p_self += p
            elif values[j] >= INF * 0.5:
                values[u] = INF
                return False
            else:
                rhs += p * values[j]
        if 1.0 - p_self <= 1e-13:
            values[u] = INF
            return False
        values[u] = rhs / (1.0 - p_self)
        return True

    if len(comp) > _MAX_DENSE_SCC:
        for u in comp:
            values[u] = 0.0
        for _ in range(4000):
            delta = 0.0
            for u in comp:
                cost, rows, _ = acts[u][pol_idx[u]]
                if any(values[j] >= INF * 0.5 for j, _ in rows):
                    values[u] = INF
                    return False
                nv = cost + sum(p * values[j] for j, p in rows)
                delta = max(delta, abs(nv - values[u]))
                values[u] = nv
            if delta < 1e-9:
                return True
        return False

    local = {u: k for k, u in enumerate(comp)}
    m = len(comp)
    matrix = [[0.0] * m for _ in range(m)]
    rhs_vec = [0.0] * m
    for k, u in enumerate(comp):
        matrix[k][k] = 1.0
        cost, rows, _ = acts[u][pol_idx[u]]
        rhs = cost
        for j, p in rows:
            if j in local:
                matrix[k][local[j]] -= p
            elif values[j] >= INF * 0.5:
                for node in comp:
                    values[node] = INF
                return False
            else:
                rhs += p * values[j]
        rhs_vec[k] = rhs

    sol = _solve_linear(matrix, rhs_vec)
    if sol is None:
        for node in comp:
            values[node] = INF
        return False
    for k, u in enumerate(comp):
        values[u] = sol[k]
    return True


def _initial_proper_policy(n: int, goal: set[int], acts: list[list[_IndexedAction]]) -> tuple[list[int], list[int]]:
    """Reverse BFS from `goal` returning `(distance, proper_policy_indices)`."""
    rev: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        if i in goal:
            continue
        for _, rows, _ in acts[i]:
            for j, _ in rows:
                rev[j].append(i)

    dist = [-1] * n
    queue = list(goal)
    for g in goal:
        dist[g] = 0
    head = 0
    while head < len(queue):
        u = queue[head]
        head += 1
        for v in rev[u]:
            if dist[v] == -1:
                dist[v] = dist[u] + 1
                queue.append(v)

    pol_idx = [-1] * n
    for i in range(n):
        if i in goal or dist[i] < 0 or not acts[i]:
            continue
        for ai, (_, rows, _) in enumerate(acts[i]):
            if rows and all(dist[j] >= 0 for j, _ in rows) and any(dist[j] < dist[i] for j, _ in rows):
                pol_idx[i] = ai
                break
    return dist, pol_idx


def solve_ssp_checked(
    states: list[MdpState],
    transitions: dict[MdpState, list[Action]],
    goal_mask: int,
) -> tuple[dict[MdpState, float], dict[MdpState, Action], bool]:
    """Solve finite-state SSP via exact SCC-decomposed Howard Policy Iteration."""
    n = len(states)
    index = {st: i for i, st in enumerate(states)}
    goal = {i for i, st in enumerate(states) if st[1] == goal_mask}
    acts: list[list[_IndexedAction]] = [[] for _ in range(n)]
    for i, st in enumerate(states):
        if i in goal:
            continue
        for act in transitions[st]:
            _name, cost, trans = act
            rows = [(index[nxt], p) for nxt, p in trans if nxt in index and p > 0.0]
            if len(rows) == len([1 for _nxt, p in trans if p > 0.0]):
                acts[i].append((cost, rows, act))

    dist, pol_idx = _initial_proper_policy(n, goal, acts)
    values = [0.0 if i in goal else INF for i in range(n)]
    converged = False

    for _ in range(60):
        values = [0.0 if i in goal else INF for i in range(n)]
        ok = True
        for comp in _tarjan_sccs(n, goal, acts, pol_idx):
            if not _eval_scc(comp, goal, acts, pol_idx, values):
                ok = False
        if not ok or min(values, default=0.0) < -1e6:
            break

        changed = False
        for i in range(n):
            if i in goal or dist[i] < 0 or pol_idx[i] < 0:
                continue
            best_v = values[i]
            best_ai = pol_idx[i]
            for ai, (cost, rows, _raw) in enumerate(acts[i]):
                if any(values[j] >= INF * 0.5 for j, _ in rows):
                    continue
                val = cost + sum(p * values[j] for j, p in rows)
                if val < best_v - 1e-9:
                    best_v = val
                    best_ai = ai
            if best_ai != pol_idx[i]:
                pol_idx[i] = best_ai
                changed = True
        if not changed:
            converged = True
            break

    policy: dict[MdpState, Action] = {
        states[i]: acts[i][pol_idx[i]][2]
        for i in range(n)
        if i not in goal and pol_idx[i] >= 0 and values[i] < INF * 0.5
    }
    return dict(zip(states, values, strict=False)), policy, converged

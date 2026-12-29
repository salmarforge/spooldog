"""Ear clipping for faces with hundreds of corners, such as a plate with lines of text cut into it."""
import heapq

import numpy as np


def ear_clip(poly):
    """nameplate's _ear_clip for large polygons: [(id, x, y)] counter-clockwise in, id triangles out.

    Only the two neighbours of a clipped corner are looked at again, so the time grows with the square
    of the corners rather than their cube."""
    n = len(poly)
    ids = np.array([p[0] for p in poly])
    x = np.array([p[1] for p in poly])
    y = np.array([p[2] for p in poly])
    prev = [(i - 1) % n for i in range(n)]
    nxt = [(i + 1) % n for i in range(n)]
    alive = np.ones(n, dtype=bool)
    version = [0] * n
    heap, tris, left = [], [], n

    def look(i, least=1e-12):
        version[i] += 1
        a, c = prev[i], nxt[i]
        if ids[a] == ids[i] or ids[i] == ids[c] or ids[a] == ids[c]:
            return
        ax, ay, bx, by, cx, cy = x[a], y[a], x[i], y[i], x[c], y[c]
        area = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if area <= least:
            return
        near = np.flatnonzero(alive & (x >= min(ax, bx, cx)) & (x <= max(ax, bx, cx))
                              & (y >= min(ay, by, cy)) & (y <= max(ay, by, cy))
                              & (ids != ids[a]) & (ids != ids[i]) & (ids != ids[c]))
        if near.size:
            px, py = x[near], y[near]
            if np.any(((bx - ax) * (py - ay) - (by - ay) * (px - ax) >= -1e-11)
                      & ((cx - bx) * (py - by) - (cy - by) * (px - bx) >= -1e-11)
                      & ((ax - cx) * (py - cy) - (ay - cy) * (px - cx) >= -1e-11)):
                return
        around = np.hypot(bx - ax, by - ay) + np.hypot(cx - bx, cy - by) + np.hypot(ax - cx, ay - cy)
        heapq.heappush(heap, (-area / (around * around + 1e-18), i, version[i]))

    def drop(i):
        nonlocal left
        a, c = prev[i], nxt[i]
        nxt[a], prev[c] = c, a
        alive[i] = False
        version[i] += 1
        left -= 1
        return a, c

    for i in range(n):
        look(i)
    stuck = 0
    while left > 3:
        if not heap:
            here = np.flatnonzero(alive).tolist()
            stuck += 1
            for i in here:
                look(i, 1e-12 if stuck == 1 else -1e-10)
            if not heap:      # nothing is a clean ear: take the most convex corner and go on
                best = max(here, key=lambda i: (x[i] - x[prev[i]]) * (y[nxt[i]] - y[i])
                           - (y[i] - y[prev[i]]) * (x[nxt[i]] - x[i]))
                heapq.heappush(heap, (0.0, best, version[best]))
            continue
        _, i, seen = heapq.heappop(heap)
        if not alive[i] or seen != version[i]:
            continue
        stuck = 0
        a, c = prev[i], nxt[i]
        if ids[a] != ids[i] and ids[i] != ids[c] and ids[a] != ids[c]:
            tris.append((int(ids[a]), int(ids[i]), int(ids[c])))
        drop(i)
        # a bridge to a hole leaves a spike of no width behind: both its corners go
        while left > 3 and ids[prev[a]] == ids[c]:
            a = drop(a)[0]
            drop(c)
            c = nxt[a]
        look(a)
        look(c)
    last = np.flatnonzero(alive).tolist()
    if len(last) == 3 and len({int(ids[i]) for i in last}) == 3:
        tris.append(tuple(int(ids[i]) for i in last))
    return tris

"""Estimate the mapping between two sorted dialogue tracks, in milliseconds."""

from __future__ import annotations

import bisect
import re
from statistics import median
from typing import Any, NamedTuple


class _Track(NamedTuple):
    starts: list[int]
    durations: list[int]
    numbers: list[str]


def _track(cues: list[dict[str, Any]], lang: str) -> _Track:
    starts = [int(c["start_ms"]) for c in cues]
    durations = [int(c["end_ms"]) - s for c, s in zip(cues, starts)]
    # Shared numbers help disambiguate equally spaced lines. Never require them.
    numbers = [" ".join(re.findall(r"[0-9]+", c.get(lang) or "")) for c in cues]
    return _Track(starts, durations, numbers)


def _match(cn: _Track, en: _Track, i: int, scale: float, offset: float) -> tuple[int, int]:
    """Return the best nearby English index and its timing evidence, or (-1, 0)."""
    target = round(cn.starts[i] * scale + offset)
    lo = bisect.bisect_left(en.starts, target - 300)
    hi = bisect.bisect_right(en.starts, target + 300)
    best_j, best = -1, 0
    for j in range(lo, hi):
        duration_error = abs(cn.durations[i] * scale - en.durations[j])
        if duration_error > 900:
            continue
        score = 1000 - abs(en.starts[j] - target) * 2 - int(duration_error / 3)
        if cn.numbers[i] and cn.numbers[i] == en.numbers[j]:
            score += 500
        if score > best:
            best_j, best = j, score
    return best_j, best


def _local_anchors(
    cn: _Track, en: _Track, indices: range, scale: float, radius: int
) -> list[tuple[int, int]]:
    """Find a local consensus before accumulating drift can blur the offset peak."""
    votes: dict[int, int] = {}
    for i in indices:
        start = round(cn.starts[i] * scale)
        dur = round(cn.durations[i] * scale)
        lo = bisect.bisect_left(en.starts, start - radius)
        hi = bisect.bisect_right(en.starts, start + radius)
        # Bound work even for pathological files with many simultaneous events,
        # while staying wide enough for fast-paced dialogue inside a ±90s window.
        if hi - lo > 640:
            continue
        for j in range(lo, hi):
            diff = abs(en.durations[j] - dur)
            if diff > 900:
                continue
            weight = 3 if diff <= 250 else 2 if diff <= 550 else 1
            if cn.numbers[i] and cn.numbers[i] == en.numbers[j]:
                weight += 4
            b = (en.starts[j] - start + 60) // 120
            votes[b] = votes.get(b, 0) + weight
    if not votes:
        return []
    peak = max(votes, key=lambda b: (
        votes[b] * 2 + votes.get(b - 1, 0) + votes.get(b + 1, 0), -abs(b)
    ))
    pairs = []
    last = -1
    for i in indices:
        j, _ = _match(cn, en, i, scale, peak * 120)
        if j > last:
            pairs.append((i, j))
            last = j
    return pairs if len(pairs) >= max(6, len(indices) * 0.4) else []


def _fit_scale(points: list[tuple[int, int]], initial: float) -> float:
    # Short baselines amplify timestamp jitter. Very long ones cross editorial cuts.
    stride = max(1, len(points) // 7)
    slopes = [
        (y2 - y1) / (x2 - x1)
        for (x1, y1), (x2, y2) in zip(points, points[stride:])
        if x2 - x1 >= 15_000
    ]
    if len(slopes) < 6:
        return initial
    scale = median(slopes)
    if abs(scale - initial) > 0.008:
        return initial
    span = points[-1][0] - points[0][0]
    # Avoid fitting a slope to ordinary subtitle rounding.
    if abs(scale - 1) * span < 350:
        return 1.0
    return scale


def _cut_index(cn: _Track, en: _Track, scale: float, left: int, right: int,
               before: int, after: int) -> int:
    """Maximize the evidence for the old offset before the cut and the new one after."""
    best_cut = left
    gain = best = 0
    for i in range(left, right):
        gain += _match(cn, en, i, scale, before)[1] - _match(cn, en, i, scale, after)[1]
        if gain > best:
            best, best_cut = gain, i + 1
    return best_cut


def fit_dialogue_clock(
    cn_cues: list[dict[str, Any]], en_cues: list[dict[str, Any]], radius: int
) -> tuple[float, list[tuple[int, int]]] | None:
    """Return a shared speed and (Chinese start time, intercept) per edit."""
    cn, en = _track(cn_cues, "zh"), _track(en_cues, "en")
    n = len(cn.starts)
    if n < 6 or len(en.starts) < 6:
        return None
    # Uniformly spaced dialogue has many equally good local peaks. Prefer
    # a common delay only when it explains *both ends* of every cue AND does
    # not break existing digit/number matches at 0ms (e.g. 1 intro + 1 outro cue).
    if n == len(en.starts):
        offsets = [y - x for x, y in zip(cn.starts, en.starts)]
        delay = round(median(offsets))
        if abs(delay) <= radius and all(
            abs(d - delay) <= 220 and abs(d + de - dc - delay) <= 450
            for d, dc, de in zip(offsets, cn.durations, en.durations)
        ):
            if abs(delay) >= 350:
                zero_num_hits = 0
                for i in range(n):
                    if not cn.numbers[i]:
                        continue
                    j0, _ = _match(cn, en, i, 1.0, 0)
                    if j0 >= 0 and en.numbers[j0] == cn.numbers[i]:
                        zero_num_hits += 1
                delay_num_hits = sum(
                    1 for i in range(n) if cn.numbers[i] and cn.numbers[i] == en.numbers[i]
                )
                if zero_num_hits > delay_num_hits:
                    delay = 0
            return 1.0, [(0, delay)]

    # The three coarse rates cover 23.976/24/25 fps. Refine the winning rate
    # from the data, independently of any initial delay or intermediate cuts.
    count = min(96, max(2 if n >= 18 else 1, round(n / 24)))
    blocks = []
    for k in range(count):
        lo, hi = k * n // count, (k + 1) * n // count
        blocks.append(range(lo, hi, max(1, (hi - lo) // 24)))
    sampled = sum(map(len, blocks))
    best_count = 0
    best_rate = 1.0
    best_blocks = []
    for rate in (1.0, 25 / 24, 24 / 25):
        matches = [_local_anchors(cn, en, block, rate, radius) for block in blocks]
        support = sum(map(len, matches))
        if support > best_count:
            best_rate, best_count, best_blocks = rate, support, matches
        if support >= 0.8 * sampled:
            break

    if best_count < max(6, sampled * 0.32):
        return None
    points = [(cn.starts[i], en.starts[j]) for block in best_blocks for i, j in block]
    scale = _fit_scale(points, best_rate)
    # Adjacent blocks with the same residual belong to one edit. Use a median
    # per block so a handful of missing or split lines cannot trigger a cut.
    groups: list[list[tuple[int, int]]] = []
    last_offset = None
    for block in best_blocks:
        if not block:
            continue
        offset = median(en.starts[j] - scale * cn.starts[i] for i, j in block)
        if last_offset is None or abs(offset - last_offset) >= 500:
            groups.append([])
        groups[-1].extend(block)
        last_offset = offset
    if len(groups) > 12:
        return None
    # Now that cuts are known, refine the slope using only within-edit pairs.
    slopes = []
    for group in groups:
        mid = len(group) // 2
        for (a, b), (c, d) in zip(group, group[mid:]):
            dt = cn.starts[c] - cn.starts[a]
            if dt >= 60_000:
                slopes.append((en.starts[d] - en.starts[b]) / dt)
    if len(slopes) >= 8:
        refined = median(slopes)
        if abs(refined - scale) < 0.002:
            scale = refined if abs(refined - 1) * (cn.starts[-1] - cn.starts[0]) >= 350 else 1.0
    offsets = [round(median(en.starts[j] - scale * cn.starts[i] for i, j in g)) for g in groups]

    def _compute_boundaries(grps: list[list[tuple[int, int]]], offs: list[int]) -> list[int]:
        bnds = [0]
        for k in range(1, len(grps)):
            left = max(bnds[-1], grps[k - 1][max(0, len(grps[k - 1]) - 12)][0])
            right = grps[k][min(11, len(grps[k]) - 1)][0]
            if right <= left:
                bnds.append(left)
            else:
                bnds.append(_cut_index(cn, en, scale, left, right, offs[k - 1], offs[k]))
        bnds.append(n)
        return bnds

    def _score_span(lo: int, hi: int, offset: int) -> tuple[int, int]:
        hits_s = score_s = 0
        last = -1
        for idx in range(lo, hi):
            j, sc = _match(cn, en, idx, scale, offset)
            if j > last:
                last = j
                hits_s += 1
                score_s += sc
        return hits_s, score_s

    # Prune spurious transient spikes (e.g. A -> B -> A from one noisy 24-cue block)
    # and weak cuts that do not decisively outperform merging into their neighbor.
    boundaries = _compute_boundaries(groups, offsets)
    changed = True
    while changed and len(groups) > 1:
        changed = False
        # 1) Check transient A -> B -> A islands first
        for k in range(1, len(groups) - 1):
            if abs(offsets[k - 1] - offsets[k + 1]) <= 500:
                lo, hi = boundaries[k], boundaries[k + 1]
                surrounding = round(median([offsets[k - 1], offsets[k + 1]]))
                cut_hits, cut_sc = _score_span(lo, hi, offsets[k])
                flat_hits, flat_sc = _score_span(lo, hi, surrounding)
                en_cut_l = round(cn.starts[lo] * scale + offsets[k])
                en_cut_r = round(cn.starts[hi] * scale + offsets[k + 1]) if hi < n else en_cut_l + 1
                if (
                    hi - lo < 12
                    or en_cut_r <= en_cut_l
                    or cut_sc < flat_sc + 8000
                    or cut_hits < flat_hits + 8
                ):
                    merged_grp = groups[k - 1] + groups[k + 1]
                    groups[k - 1 : k + 2] = [merged_grp]
                    offsets[k - 1 : k + 2] = [
                        round(median(en.starts[j] - scale * cn.starts[i] for i, j in merged_grp))
                    ]
                    boundaries = _compute_boundaries(groups, offsets)
                    changed = True
                    break
        if changed:
            continue
        # 2) Check any weak single cut A -> B (or tiny segment < 6 cues)
        for k in range(1, len(groups)):
            lo_l, mid_b, hi_r = boundaries[k - 1], boundaries[k], boundaries[k + 1]
            small_k = k if (hi_r - mid_b) <= (mid_b - lo_l) else (k - 1)
            other_k = (k - 1) if small_k == k else k
            s_lo, s_hi = boundaries[small_k], boundaries[small_k + 1]
            cut_hits, cut_sc = _score_span(s_lo, s_hi, offsets[small_k])
            flat_hits, flat_sc = _score_span(s_lo, s_hi, offsets[other_k])
            if (
                s_hi - s_lo < 6
                or cut_sc < flat_sc + 4000
                or cut_hits < flat_hits + 4
            ):
                merged_grp = groups[k - 1] + groups[k]
                groups[k - 1 : k + 1] = [merged_grp]
                offsets[k - 1 : k + 1] = [
                    round(median(en.starts[j] - scale * cn.starts[i] for i, j in merged_grp))
                ]
                boundaries = _compute_boundaries(groups, offsets)
                changed = True
                break

    # Verify against the original clocks, counting each English cue only once.
    # Short clips need much stronger consensus than movie-length tracks.
    steps = []
    hits = old_score = new_score = 0
    last_j = -1
    for lo, hi, offset in zip(boundaries, boundaries[1:], offsets):
        if hi - lo < 6:
            return None
        segment_hits = 0
        steps.append((cn.starts[lo] if lo else 0, offset))
        for i in range(lo, hi):
            old_score += _match(cn, en, i, 1.0, 0)[1]
            j, score = _match(cn, en, i, scale, offset)
            if j > last_j:
                last_j = j
                hits += 1
                segment_hits += 1
                new_score += score
        if segment_hits < max(5, (hi - lo) * 0.25):
            return None
    required = 0.8 if n < 25 else 0.65 if n < 50 else 0.4
    if hits < max(6, n * required) or new_score < old_score + 3000:
        return None
    return scale, steps

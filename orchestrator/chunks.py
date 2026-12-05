# Split a render into contiguous frame ranges, one per GitHub worker (free plans run 20 jobs at once).
from __future__ import annotations

import math

MAX_WORKERS = 20
MIN_FRAMES_PER_CHUNK = 45  # below this, browser start-up costs more than it saves


def plan(total_frames: int, max_workers: int = MAX_WORKERS, min_frames: int = MIN_FRAMES_PER_CHUNK) -> list[tuple[int, int]]:
    """Inclusive (first, last) frame ranges that cover 0..total_frames-1 exactly once."""
    if total_frames <= 0:
        raise ValueError("video has no frames")
    n = max(1, min(max_workers, total_frames // min_frames))
    size = math.ceil(total_frames / n)
    ranges = []
    for a in range(0, total_frames, size):
        ranges.append((a, min(a + size, total_frames) - 1))
    return ranges

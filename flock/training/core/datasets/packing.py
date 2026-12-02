import numpy as np


class _OpenSpaces:
    """Count open rows by remaining space, and find the smallest space that fits.

    A Fenwick tree over spaces `1..capacity` finds it in `O(log capacity)`.
    """

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.tree = [0] * (capacity + 1)
        self.top = 1 << capacity.bit_length()

    def add(self, space: int, delta: int) -> None:
        while space <= self.capacity:
            self.tree[space] += delta
            space += space & -space

    def _prefix(self, space: int) -> int:
        total = 0
        while space > 0:
            total += self.tree[space]
            space -= space & -space
        return total

    def smallest_at_least(self, size: int) -> int | None:
        """Return the smallest open space of at least `size`, or `None`."""
        # Find the first space whose prefix count exceeds the count below `size`.
        rank = self._prefix(size - 1) + 1
        position, step = 0, self.top
        while step:
            nxt = position + step
            if nxt <= self.capacity and self.tree[nxt] < rank:
                position = nxt
                rank -= self.tree[nxt]
            step >>= 1
        return position + 1 if position < self.capacity else None


def _best_fit_decreasing(sizes: np.ndarray, *, capacity: int) -> tuple[np.ndarray, np.ndarray]:
    """Pack items into rows of `capacity` with best-fit decreasing, deterministically.

    Items go in decreasing size, ties by index, each into the open row with the
    least space that still fits it, or into a new row. This follows OLMo-core's
    OBFD and TRL's `bfd`: no item is split across rows, and rows have little padding.

    Returns:
        `tuple[numpy.ndarray, numpy.ndarray]`: Row offsets, starting at 0, into the
        item indices of every row, concatenated in row order.
    """
    rows: list[list[int]] = []
    spaces = _OpenSpaces(capacity)
    # Rows that are still open, by their remaining space.
    open_rows: list[list[int]] = [[] for _ in range(capacity + 1)]
    for item in np.argsort(-sizes, kind="stable").tolist():
        size = int(sizes[item])
        space = spaces.smallest_at_least(size) if size < capacity else None
        if space is None:
            row, remaining = len(rows), capacity - size
            rows.append([item])
        else:
            row, remaining = open_rows[space].pop(), space - size
            spaces.add(space, -1)
            rows[row].append(item)
        if remaining:
            open_rows[remaining].append(row)
            spaces.add(remaining, 1)
    offsets = np.zeros(len(rows) + 1, dtype=np.int64)
    np.cumsum([len(row) for row in rows], out=offsets[1:])
    items = np.fromiter((item for row in rows for item in row), dtype=np.int64, count=len(sizes))
    return offsets, items

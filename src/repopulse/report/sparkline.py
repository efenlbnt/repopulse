"""Unicode block sparklines for compact in-terminal trends."""

from collections.abc import Sequence

BLOCKS = "▁▂▃▄▅▆▇█"


def sparkline(values: Sequence[int | float]) -> str:
    """Render ``values`` as one block character each, scaled between their min and max.

    Formula:
        ``index_i = round((v_i - min) / (max - min) * 7)`` into ``"▁▂▃▄▅▆▇█"``.
        An empty input gives ``""``; when every value is equal (``max == min``) each value
        is drawn as the middle block ``"▄"``. Negative values are scaled like any other.
    """
    if not values:
        return ""
    low, high = min(values), max(values)
    if high == low:
        return BLOCKS[len(BLOCKS) // 2 - 1] * len(values)
    top = len(BLOCKS) - 1
    return "".join(BLOCKS[round((v - low) / (high - low) * top)] for v in values)

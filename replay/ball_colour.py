"""White surface and pigment evidence shared by virtual-table labels and cue tracking."""

import numpy as np

WHITE_VALUE = 150
CUE_CORE = 0.18  # radius as a fraction of the detected ball diameter


def white_surface(pixels: np.ndarray, core: np.ndarray) -> tuple[np.ndarray, float]:
    """Return white surface pixels and confidence in a white centre without a coloured band."""
    blue, green, red = pixels.astype(np.float32).T
    value = pixels.max(axis=1)
    low = pixels.min(axis=1)
    neutral = low >= (1 - 70 / 255) * value
    # In warm light white loses blue while retaining similar red and green.
    # Yellow pigment absorbs much more blue, even where it is brightly lit.
    rg_difference = np.abs(red - green)
    warm = (value >= 190) & (rg_difference <= 0.14 * value) & (blue >= 0.23 * value) & (blue <= green)
    white = (value >= WHITE_VALUE) & (neutral | warm)
    # A stripe can have a white centre as well. A substantial area of vivid
    # pigment elsewhere on the ball discounts that cue evidence.
    vivid = (value >= WHITE_VALUE) & ~white & ((low < 0.12 * value) | (rg_difference > 0.24 * value))
    centre = float(white[core].mean()) if core.any() else 0.0
    return white, centre * max(0.0, 1 - 3 * vivid.mean())

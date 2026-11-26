"""Fixed-pattern and temporal noise of a stack of raw frames (EMVA 1288 4.0).

The numbers are those of ``stats.agg_results`` in the characterization package of core2
(``cis.characterization.stats_engine``), under the same names, so that a figure measured here
can be put next to one from the characterization bench. That package is not a dependency: it
needs pandas and takes seconds to import, and the arithmetic is a page of numpy.

What is measured, for a stack of L frames of M rows by N columns:

* **Temporal noise** from the frame-to-frame variance of each pixel, of each column average
  and of each row average, split into pixel, column and row parts.
* **Fixed-pattern noise** from the average image, with what is left of the temporal noise in
  it (its variance over L) taken out, split the same way.

The split is EMVA 4.0's exact one: with s2 the variance of the image, s2_c that of its
column averages and s2_r that of its row averages,

    col = ((MN - M) s2_c - N (s2 - s2_r)) / (MN - M - N)
    row = ((MN - N) s2_r - M (s2 - s2_c)) / (MN - M - N)
    pix = MN (s2 - s2_c - s2_r) / (MN - M - N)

A component with no measurable pattern can come out as a small negative variance; its
standard deviation is then NaN, which is a result ("nothing there"), not a failure.

One deliberate difference from core2: the temporal noise left in the row averages of the mean
image is taken out as s2_temp / (L N), N the number of columns a row average is taken over.
core2 divides by the number of rows, which is the same thing on a square frame and not on
any other: its row variance is low by s2_temp / L x (1/M - 1/N), and the pixel part takes up
the difference. On 640 x 480 that is 5e-4 of s2_temp / L, out of sight; on a narrow window of
a few columns it would not be (tests/test_noise.py shows which of the two is right).

With a single frame only the spatial numbers exist (``agg_results_spatial``): the temporal
noise in them cannot be taken out, so they are an upper bound, and everything temporal is NaN
(core2 leaves those keys out; here they are NaN, so every result has the same keys).
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence

import numpy as np

from . import color

# core2's names, in core2's order (default-renames.yaml).
TOTAL_FPN = "Total FPN [DN]"
PIX_FPN = "Pix FPN [DN]"
COL_FPN = "Col FPN [DN]"
ROW_FPN = "Row FPN [DN]"
TOTAL_TN = "Total Temp Noise [DN]"
PIX_TN = "Pix Temp Noise [DN]"
COL_TN = "Col Temp Noise [DN]"
ROW_TN = "Row Temp Noise [DN]"
MEAN = "Mean Signal [DN]"

NAMES = (
    TOTAL_FPN, PIX_FPN, COL_FPN, ROW_FPN,
    TOTAL_TN, PIX_TN, COL_TN, ROW_TN,
    "CFPN Ratio", "RFPN Ratio", "STN Ratio", "CTN Ratio", "RTN Ratio",
    "Total FPN [%]", "Pix FPN [%]", "Col FPN [%]", "Row FPN [%]",
    "Tot Temp Var [DN^2]", "Col Temp Var [DN^2]", "Row Temp Var [DN^2]", "Pix Temp Var [DN^2]",
    "Tot Var [DN^2]", "Col Var [DN^2]", "Row Var [DN^2]", "Pix Var [DN^2]",
    MEAN,
)

# Where each metric goes in a table, by what its name contains; the first match wins.
SECTIONS = (
    ("Ratio", "Ratios"),
    ("Var", "Variances"),
    ("Temp Noise", "Temporal noise"),
    ("FPN", "Fixed-pattern noise"),
    ("Mean", "Signal"),
)


def section_of(name: str) -> str:
    for needle, section in SECTIONS:
        if needle in name:
            return section
    return "Other"


def _split(tot: float, cav: float, rav: float, rows: int, cols: int) -> tuple[float, float, float]:
    """EMVA 4.0's exact (column, row, pixel) parts of a total variance."""
    m, n = rows, cols
    d = m * n - m - n
    col = ((m * n - m) * cav - n * (tot - rav)) / d
    row = ((m * n - n) * rav - m * (tot - cav)) / d
    pix = m * n * (tot - cav - rav) / d
    return col, row, pix


def _temporal(stack: np.ndarray, ddof: int) -> dict[str, float]:
    _, m, n = stack.shape
    tot = float(np.mean(np.var(stack, axis=0, ddof=ddof)))
    cav = float(np.mean(np.var(stack.mean(axis=1), axis=0, ddof=ddof)))
    rav = float(np.mean(np.var(stack.mean(axis=2), axis=0, ddof=ddof)))
    col, row, pix = _split(tot, cav, rav, m, n)
    return {"tot": tot, "col": col, "row": row, "pix": pix}


def _spatial(img: np.ndarray, frames: int, ttn: float, ddof: int) -> dict[str, float]:
    m, n = img.shape
    tot = float(np.var(img, ddof=ddof)) - ttn / frames
    cav = float(np.var(img.mean(axis=0), ddof=ddof)) - ttn / (frames * m)
    rav = float(np.var(img.mean(axis=1), ddof=ddof)) - ttn / (frames * n)
    col, row, pix = _split(tot, cav, rav, m, n)
    return {"tot": tot, "col": col, "row": row, "pix": pix}


def _stack(frames: Sequence[np.ndarray]) -> np.ndarray:
    if len(frames) == 0:
        raise ValueError("no frames to compute noise statistics from")
    if len({np.shape(f) for f in frames}) != 1:
        raise ValueError("noise statistics need frames of the same size")
    stack = np.stack([np.asarray(f, dtype=np.float64) for f in frames])
    if stack.ndim != 3:
        raise ValueError("noise statistics need 2D frames")
    if stack.shape[1] < 2 or stack.shape[2] < 2:
        raise ValueError("noise statistics need at least 2 x 2 pixels")
    if not np.isfinite(stack).all():
        raise ValueError("noise statistics do not support NaN or infinite pixels")
    return stack


def _sqrt(v: float) -> float:
    return float(np.sqrt(v)) if v >= 0 else float("nan")


def _ratio(num: float, den: float) -> float:
    with np.errstate(all="ignore"):
        return float(np.sqrt(np.float64(num) / np.float64(den)))


def agg_results(frames: Sequence[np.ndarray], ddof: int = 0, ddof_temp: int = 1) -> dict[str, float]:
    """Every metric of ``NAMES`` for these frames, as core2's ``agg_results`` gives it.

    Args:
        frames: 2D raw frames of one size, all taken with the same settings. One frame gives
            the spatial numbers only (core2's ``agg_results_spatial``).
        ddof: degrees of freedom of the spatial variances (core2: 0).
        ddof_temp: degrees of freedom of the temporal variances (core2: 1).

    Raises:
        ValueError: no frames, frames of different sizes, or NaN pixels.
    """
    stack = _stack(frames)
    frames_n = len(stack)
    mean_img = stack.mean(axis=0)
    nan = float("nan")
    if frames_n > 1:
        t = _temporal(stack, ddof_temp)
        s = _spatial(mean_img, frames_n, t["tot"], ddof)
    else:
        t = {"tot": nan, "col": nan, "row": nan, "pix": nan}
        s = _spatial(mean_img, 1, 0.0, ddof)
    mean = float(mean_img.mean())
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        pct = {k: _sqrt(s[k]) / mean * 100 if mean else nan for k in s}
        out = [
            _sqrt(s["tot"]), _sqrt(s["pix"]), _sqrt(s["col"]), _sqrt(s["row"]),
            _sqrt(t["tot"]), _sqrt(t["pix"]), _sqrt(t["col"]), _sqrt(t["row"]),
            _ratio(t["tot"], s["col"]), _ratio(t["tot"], s["row"]), _ratio(s["tot"], t["tot"]),
            _ratio(t["tot"], t["col"]), _ratio(t["tot"], t["row"]),
            pct["tot"], pct["pix"], pct["col"], pct["row"],
            t["tot"], t["col"], t["row"], t["pix"],
            s["tot"], s["col"], s["row"], s["pix"],
            mean,
        ]
    return dict(zip(NAMES, (float(v) for v in out)))


def planes(img: np.ndarray, pattern: str) -> dict[str, np.ndarray]:
    """The four colour planes of a Bayer mosaic, by name: R, Gr (the green in R's row), Gb, B."""
    if pattern not in color.PATTERNS:
        raise ValueError(f"not a Bayer pattern: {pattern!r}")
    out = {}
    for i, letter in enumerate(pattern):
        dy, dx = divmod(i, 2)
        if letter == "G":
            other = pattern[2 * dy + (1 - dx)]           # the other site in this row
            name = "Gr" if other == "R" else "Gb"
        else:
            name = letter
        out[name] = img[dy::2, dx::2]
    return {k: out[k] for k in ("R", "Gr", "Gb", "B")}


def by_plane(frames: Sequence[np.ndarray], pattern: str | None) -> dict[str, dict[str, float]]:
    """``agg_results`` of the whole frames ("All") and, for a Bayer pattern, of each plane.

    On a colour sensor the whole-frame numbers mix four channels of different sensitivity:
    the difference between them shows up as pixel FPN, so read the planes there.
    """
    results = {"All": agg_results(frames)}
    if pattern and pattern != color.MONO:
        split = [planes(np.asarray(f), pattern) for f in frames]
        for name in split[0]:
            results[name] = agg_results([p[name] for p in split])
    return results

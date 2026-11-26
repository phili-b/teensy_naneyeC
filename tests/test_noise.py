"""Noise statistics (naneye.noise): EMVA 4.0's split, with core2's names."""

import numpy as np
import pytest

from naneye import noise


def _stack(frames=12, rows=40, cols=60, temporal=3.0, col_fpn=2.0, row_fpn=0.0, pix_fpn=0.0,
           seed=0):
    rng = np.random.default_rng(seed)
    s = 500 + rng.normal(0, temporal, (frames, rows, cols))
    s += rng.normal(0, col_fpn, (1, 1, cols)) if col_fpn else 0
    s += rng.normal(0, row_fpn, (1, rows, 1)) if row_fpn else 0
    s += rng.normal(0, pix_fpn, (1, rows, cols)) if pix_fpn else 0
    return s


def test_every_metric_has_core2s_name_in_core2s_order():
    r = noise.agg_results(list(_stack()))
    assert tuple(r) == noise.NAMES
    assert len(r) == 26


def test_the_components_come_out_where_they_were_put():
    r = noise.agg_results(list(_stack(frames=30, rows=200, cols=300, temporal=3.0,
                                      col_fpn=2.0, row_fpn=1.0, pix_fpn=1.5)))
    assert r[noise.PIX_TN] == pytest.approx(3.0, rel=0.02)
    assert r[noise.TOTAL_TN] == pytest.approx(3.0, rel=0.02)
    assert r[noise.COL_FPN] == pytest.approx(2.0, rel=0.15)
    assert r[noise.ROW_FPN] == pytest.approx(1.0, rel=0.15)
    assert r[noise.PIX_FPN] == pytest.approx(1.5, rel=0.02)
    assert r[noise.MEAN] == pytest.approx(500, abs=0.5)
    assert r["Col FPN [%]"] == pytest.approx(r[noise.COL_FPN] / r[noise.MEAN] * 100)
    assert r["STN Ratio"] == pytest.approx(
        np.sqrt(r["Tot Var [DN^2]"] / r["Tot Temp Var [DN^2]"]))


def test_temporal_noise_left_in_the_mean_image_is_taken_out():
    # Pure temporal noise and few frames: the mean image still has variance 9/4 in it, which
    # must not be reported as fixed pattern.
    r = noise.agg_results(list(_stack(frames=4, rows=200, cols=300, temporal=3.0, col_fpn=0)))
    assert abs(r["Tot Var [DN^2]"]) < 0.05
    assert abs(r["Pix Var [DN^2]"]) < 0.05


def test_row_residual_is_divided_by_the_columns_a_row_average_spans():
    # No row pattern, a frame far wider than tall: core2's divisor (the rows) would take out
    # ten times too much and give a row variance near -0.56; the right one gives ~0.
    r = noise.agg_results(list(_stack(frames=4, rows=40, cols=400, temporal=10.0, col_fpn=0)))
    assert abs(r["Row Var [DN^2]"]) < 0.06


def test_no_pattern_can_estimate_negative_and_its_noise_is_nan():
    for seed in range(20):   # the first stack where an estimate goes below zero
        r = noise.agg_results(list(_stack(frames=4, rows=20, cols=20, col_fpn=0, seed=seed)))
        negatives = [k for k in ("Col Var [DN^2]", "Row Var [DN^2]", "Pix Var [DN^2]")
                     if r[k] < 0]
        if negatives:
            break
    assert negatives
    fpn = {"Col Var [DN^2]": noise.COL_FPN, "Row Var [DN^2]": noise.ROW_FPN,
           "Pix Var [DN^2]": noise.PIX_FPN}
    for k in negatives:
        assert np.isnan(r[fpn[k]])


def test_one_frame_gives_the_spatial_numbers_and_nan_for_temporal_ones():
    frame = _stack(frames=1)[0]
    r = noise.agg_results([frame])
    assert tuple(r) == noise.NAMES
    assert r["Tot Var [DN^2]"] == pytest.approx(np.var(frame))
    for k in (noise.TOTAL_TN, noise.PIX_TN, noise.COL_TN, noise.ROW_TN, "CTN Ratio"):
        assert np.isnan(r[k])
    assert np.isfinite(r[noise.COL_FPN])


def test_integer_frames_do_not_overflow():
    s = _stack().clip(0, 1023).astype(np.uint16)
    assert noise.agg_results(list(s))[noise.MEAN] == pytest.approx(s.mean())


@pytest.mark.parametrize(
    "frames",
    [[], [np.zeros((4, 4)), np.zeros((4, 5))], [np.full((4, 4), np.nan)] * 2,
     [np.zeros(16)] * 2, [np.zeros((1, 8))] * 2],
    ids=["none", "different-sizes", "nan", "1d", "one-row"],
)
def test_unusable_frames_are_refused_with_a_reason(frames):
    with pytest.raises(ValueError):
        noise.agg_results(frames)


def test_planes_are_named_by_the_colour_on_them():
    img = np.array([[1, 2], [3, 4]])
    assert {k: int(v[0, 0]) for k, v in noise.planes(img, "BGGR").items()} == \
        {"R": 4, "Gr": 3, "Gb": 2, "B": 1}
    assert {k: int(v[0, 0]) for k, v in noise.planes(img, "RGGB").items()} == \
        {"R": 1, "Gr": 2, "Gb": 3, "B": 4}
    assert {k: int(v[0, 0]) for k, v in noise.planes(img, "GRBG").items()} == \
        {"R": 2, "Gr": 1, "Gb": 4, "B": 3}
    with pytest.raises(ValueError):
        noise.planes(img, "MONO")


def test_a_colour_mosaic_mixes_its_channels_into_pixel_fpn_and_the_planes_do_not():
    s = _stack(frames=8, rows=100, cols=120, col_fpn=0)
    s[:, 1::2, 1::2] += 200          # BGGR: the R sites are much brighter
    r = noise.by_plane(list(s), "BGGR")
    assert list(r) == ["All", "R", "Gr", "Gb", "B"]
    assert r["All"][noise.PIX_FPN] > 50
    for name in ("R", "Gr", "Gb", "B"):
        assert not r[name][noise.PIX_FPN] > 1           # small or NaN, not the mosaic
        assert r[name][noise.PIX_TN] == pytest.approx(3.0, rel=0.1)
    assert r["R"][noise.MEAN] == pytest.approx(700, abs=1)
    assert list(noise.by_plane(list(s), "MONO")) == ["All"]
    assert list(noise.by_plane(list(s), None)) == ["All"]


def test_sections_group_the_metrics():
    assert noise.section_of("CFPN Ratio") == "Ratios"
    assert noise.section_of("Tot Var [DN^2]") == "Variances"
    assert noise.section_of(noise.PIX_TN) == "Temporal noise"
    assert noise.section_of("Col FPN [%]") == "Fixed-pattern noise"
    assert noise.section_of(noise.MEAN) == "Signal"

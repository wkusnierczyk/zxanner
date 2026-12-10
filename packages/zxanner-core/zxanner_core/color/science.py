"""Colour spaces under D50, as ICC profiles and printed references use it, and CIEDE2000."""

from __future__ import annotations

from typing import Final

import numpy as np

from zxanner_core.raster import Pixels
from zxanner_core.stages.tone import from_linear, to_linear

D50: Final = np.array([0.9642, 1.0, 0.8249])
#: sRGB's primaries, adapted to D50.
SRGB_TO_XYZ: Final = np.array(
    [
        [0.4360747, 0.3850649, 0.1430804],
        [0.2225045, 0.7168786, 0.0606169],
        [0.0139322, 0.0971045, 0.7141733],
    ]
)
P3_TO_XYZ: Final = np.array(
    [
        [0.5151187, 0.2919778, 0.1571035],
        [0.2411892, 0.6922441, 0.0665668],
        [-0.0010505, 0.0418791, 0.7840713],
    ]
)
_EPSILON: Final = 216 / 24389
_KAPPA: Final = 24389 / 27


def curve(ratio: Pixels) -> Pixels:
    """The cube root that L*a*b* is built on, straight near black."""
    ratio = np.asarray(ratio, dtype=float)
    return np.where(ratio > _EPSILON, np.cbrt(np.maximum(ratio, 0)), (_KAPPA * ratio + 16) / 116)


def uncurve(value: Pixels) -> Pixels:
    value = np.asarray(value, dtype=float)
    return np.where(value**3 > _EPSILON, value**3, (116 * value - 16) / _KAPPA)


def xyz_to_lab(xyz: Pixels) -> Pixels:
    ratio: Pixels = np.asarray(xyz) / D50
    return curved_to_lab(curve(ratio))


def curved_to_lab(f: Pixels) -> Pixels:
    return np.stack(
        [116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])],
        axis=-1,
    )


def lab_to_curved(lab: Pixels) -> Pixels:
    lab = np.asarray(lab, dtype=float)
    y = (lab[..., 0] + 16) / 116
    return np.stack([y + lab[..., 1] / 500, y, y - lab[..., 2] / 200], axis=-1)


def lab_to_xyz(lab: Pixels) -> Pixels:
    xyz: Pixels = uncurve(lab_to_curved(lab)) * D50
    return xyz


def srgb_to_lab(rgb: Pixels) -> Pixels:
    """`rgb` from 0 to 1."""
    return xyz_to_lab(to_linear(np.asarray(rgb, dtype=float)) @ SRGB_TO_XYZ.T)


def lab_to_srgb(lab: Pixels) -> Pixels:
    """Cut to what sRGB can show."""
    linear = lab_to_xyz(lab) @ np.linalg.inv(SRGB_TO_XYZ).T
    return from_linear(np.clip(linear, 0, 1))


def delta_e(one: Pixels, two: Pixels) -> Pixels:
    """CIEDE2000 between L*a*b* colours: 1 is about the least a trained eye can tell.

    After Sharma, Wu and Dalal (2005), whose test data the tests use.
    """
    l1, a1, b1 = np.moveaxis(np.asarray(one, dtype=float), -1, 0)
    l2, a2, b2 = np.moveaxis(np.asarray(two, dtype=float), -1, 0)
    mean_c = (np.hypot(a1, b1) + np.hypot(a2, b2)) / 2
    g = 0.5 * (1 - np.sqrt(mean_c**7 / (mean_c**7 + 25.0**7)))
    a1, a2 = (1 + g) * a1, (1 + g) * a2
    c1, c2 = np.hypot(a1, b1), np.hypot(a2, b2)
    h1 = np.degrees(np.arctan2(b1, a1)) % 360
    h2 = np.degrees(np.arctan2(b2, a2)) % 360
    grey = c1 * c2 == 0

    dh = h2 - h1
    dh = np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh))
    dh = np.where(grey, 0, dh)
    d_l, d_c = l2 - l1, c2 - c1
    d_h = 2 * np.sqrt(c1 * c2) * np.sin(np.radians(dh / 2))

    mean_l, mean_c = (l1 + l2) / 2, (c1 + c2) / 2
    total = h1 + h2
    far = np.abs(h1 - h2) > 180
    mean_h = np.where(far, np.where(total < 360, (total + 360) / 2, (total - 360) / 2), total / 2)
    mean_h = np.where(grey, total, mean_h)
    t = (
        1
        - 0.17 * np.cos(np.radians(mean_h - 30))
        + 0.24 * np.cos(np.radians(2 * mean_h))
        + 0.32 * np.cos(np.radians(3 * mean_h + 6))
        - 0.20 * np.cos(np.radians(4 * mean_h - 63))
    )
    s_l = 1 + 0.015 * (mean_l - 50) ** 2 / np.sqrt(20 + (mean_l - 50) ** 2)
    s_c = 1 + 0.045 * mean_c
    s_h = 1 + 0.015 * mean_c * t
    turn = 30 * np.exp(-(((mean_h - 275) / 25) ** 2))
    r_t = -2 * np.sqrt(mean_c**7 / (mean_c**7 + 25.0**7)) * np.sin(np.radians(2 * turn))
    result: Pixels = np.sqrt(
        (d_l / s_l) ** 2 + (d_c / s_c) ** 2 + (d_h / s_h) ** 2 + r_t * (d_c / s_c) * (d_h / s_h)
    )
    return result

"""One look for every chart: quiet axes, colorblind-safe hues in a fixed order."""

from __future__ import annotations

import matplotlib as mpl

# Validated as a set in this order; use at most the first three together in small multiples.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
BLUE, ORANGE = SERIES[:2]
INK, MUTED, GRAY = "#191919", "#666666", "#c9c9c9"


def use_style() -> None:
    mpl.rcParams.update(
        {
            "figure.facecolor": "white",
            "figure.dpi": 110,
            "figure.constrained_layout.use": True,
            "axes.facecolor": "white",
            "axes.edgecolor": GRAY,
            "axes.labelcolor": MUTED,
            "axes.titlecolor": INK,
            "axes.titlesize": 11,
            "axes.titlelocation": "left",
            "axes.labelsize": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.axisbelow": True,
            "axes.prop_cycle": mpl.cycler(color=SERIES),
            "grid.color": "#ececec",
            "grid.linewidth": 0.8,
            "lines.linewidth": 1.6,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "xtick.labelsize": 8,
            "ytick.labelsize": 8,
            "legend.frameon": False,
            "legend.fontsize": 8,
            "font.size": 9,
        }
    )

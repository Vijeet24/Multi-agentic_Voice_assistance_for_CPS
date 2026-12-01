"""Draw historical metrics as standalone SVG line charts (no plotting library needed)."""

from __future__ import annotations

import hashlib
import html
from collections import defaultdict
from datetime import datetime

from multi_agent.paths import charts_dir

PALETTE = ("#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2")
WIDTH, HEIGHT = 720, 360
LEFT, RIGHT, TOP, BOTTOM = 64, 170, 36, 56


def _epoch(stamp: str) -> float | None:
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return None


def numeric_series(rows: list[dict[str, str]]) -> dict[str, list[tuple[str, float]]]:
    series: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        try:
            value = float(row.get("value", ""))
        except (TypeError, ValueError):
            continue
        series[row.get("metric") or "value"].append((row.get("timestamp", ""), value))
    return dict(series)


def render_chart(rows: list[dict[str, str]], title: str) -> str | None:
    """Write an SVG chart of the numeric rows. Returns the file name, or None if nothing to plot."""
    series = numeric_series(rows)
    if not series:
        return None
    series = dict(list(series.items())[: len(PALETTE)])

    values = [value for points in series.values() for _, value in points]
    low, high = min(values), max(values)
    if low == high:
        low, high = low - 1, high + 1
    pad = (high - low) * 0.08
    low, high = low - pad, high + pad
    plot_w = WIDTH - LEFT - RIGHT
    plot_h = HEIGHT - TOP - BOTTOM

    # Time axis when every timestamp parses, otherwise evenly spaced samples.
    times = {stamp: _epoch(stamp) for points in series.values() for stamp, _ in points}
    if all(value is not None for value in times.values()) and len(set(times.values())) > 1:
        t0, t1 = min(times.values()), max(times.values())

        def position(stamp: str, index: int) -> float:
            return LEFT + plot_w * (times[stamp] - t0) / (t1 - t0)
    else:
        longest = max(len(points) for points in series.values())

        def position(stamp: str, index: int) -> float:
            return LEFT + (plot_w * index / (longest - 1) if longest > 1 else plot_w / 2)

    def y(value: float) -> float:
        return TOP + plot_h * (1 - (value - low) / (high - low))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" font-family="Segoe UI, Arial, sans-serif" font-size="12">',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        f'<text x="{LEFT}" y="22" font-size="15" font-weight="600" fill="#111827">{html.escape(title)}</text>',
    ]
    for step in range(5):
        value = low + (high - low) * step / 4
        gy = y(value)
        parts.append(f'<line x1="{LEFT}" x2="{LEFT + plot_w}" y1="{gy:.1f}" y2="{gy:.1f}" stroke="#e5e7eb"/>')
        parts.append(
            f'<text x="{LEFT - 8}" y="{gy + 4:.1f}" text-anchor="end" fill="#4b5563">{value:.4g}</text>'
        )
    parts.append(
        f'<line x1="{LEFT}" x2="{LEFT}" y1="{TOP}" y2="{TOP + plot_h}" stroke="#9ca3af"/>'
        f'<line x1="{LEFT}" x2="{LEFT + plot_w}" y1="{TOP + plot_h}" y2="{TOP + plot_h}" stroke="#9ca3af"/>'
    )

    all_stamps = sorted(times, key=lambda s: times[s] if times[s] is not None else 0)
    for stamp, anchor, gx in ((all_stamps[0], "start", LEFT), (all_stamps[-1], "end", LEFT + plot_w)):
        parts.append(
            f'<text x="{gx}" y="{TOP + plot_h + 20}" text-anchor="{anchor}" '
            f'fill="#4b5563">{html.escape(stamp[:19].replace("T", " "))}</text>'
        )

    def x(points: list[tuple[str, float]], index: int) -> float:
        return position(points[index][0], index)

    radius = 3.5 if max(len(points) for points in series.values()) <= 60 else 1.5
    for color, (metric, points) in zip(PALETTE, series.items()):
        coords = " ".join(f"{x(points, i):.1f},{y(v):.1f}" for i, (_, v) in enumerate(points))
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
        for i, (stamp, value) in enumerate(points):
            parts.append(
                f'<circle cx="{x(points, i):.1f}" cy="{y(value):.1f}" r="{radius}" fill="{color}">'
                f"<title>{html.escape(metric)} = {value:g} at {html.escape(stamp)}</title></circle>"
            )
    for row_index, (color, metric) in enumerate(zip(PALETTE, series)):
        ly = TOP + 10 + row_index * 20
        lx = LEFT + plot_w + 16
        parts.append(f'<rect x="{lx}" y="{ly - 9}" width="12" height="12" fill="{color}"/>')
        parts.append(f'<text x="{lx + 18}" y="{ly + 1}" fill="#111827">{html.escape(metric[:20])}</text>')
    parts.append("</svg>")
    svg = "\n".join(parts)

    name = "chart-" + hashlib.sha1(svg.encode("utf-8")).hexdigest()[:12] + ".svg"
    (charts_dir() / name).write_text(svg, encoding="utf-8")
    return name


def chart_url(name: str) -> str:
    return f"/api/charts/{name}"

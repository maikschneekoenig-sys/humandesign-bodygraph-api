# SPDX-License-Identifier: AGPL-3.0-or-later
"""Token-protected Human Design calculation and SVG bodygraph API.

This is a separate Python service. It does not accept place names or customer
identifiers, and it does not call a geocoder.
"""

import io
import os
from datetime import date, datetime, time
from hmac import compare_digest
from threading import Lock
from typing import Literal

import matplotlib
matplotlib.use("Agg")
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import Response
from humandesign import hd_constants
from humandesign.features.core import calc_single_hd_features
from humandesign.services.chart_renderer import draw_chart, load_json_layout
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import to_hex
from matplotlib.patches import FancyBboxPatch, PathPatch, Rectangle
from matplotlib.path import Path
from matplotlib.textpath import TextPath
from matplotlib.transforms import Affine2D
from pydantic import BaseModel, ConfigDict, Field
from pytz import (
    AmbiguousTimeError,
    NonExistentTimeError,
    UnknownTimeZoneError,
    timezone,
)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
render_lock = Lock()

CENTER_NAMES = {
    "HD": "Head", "AA": "Ajna", "TT": "Throat", "GC": "G_Center",
    "HT": "Heart", "SN": "Spleen", "SP": "Solar_Plexus",
    "SL": "Sacral", "RT": "Root",
}
AUTHORITY_NAMES = {
    "SP": "Emotional", "SL": "Sacral", "SN": "Splenic",
    "HT": "Ego", "GC": "Self-Projected", "outher auth": "Outer",
    "no auth": "Mental",
}


class ChartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    birth_date: date
    birth_time: time
    timezone: str


class RenderActivation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    gate: int = Field(ge=1, le=64)


class BodygraphRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    defined_centers: list[Literal["Head", "Ajna", "Throat", "G_Center", "Heart",
                                  "Spleen", "Solar_Plexus", "Sacral", "Root"]] = Field(max_length=9)
    personality: list[RenderActivation] = Field(min_length=13, max_length=13)
    design: list[RenderActivation] = Field(min_length=13, max_length=13)


def require_token(authorization: str | None = Header(default=None)) -> None:
    token = os.environ.get("HD_API_TOKEN")
    if not token:
        raise HTTPException(status_code=503, detail="Chart service is not configured")
    supplied = authorization.removeprefix("Bearer ") if authorization else ""
    if not authorization or not authorization.startswith("Bearer ") or not compare_digest(supplied, token):
        raise HTTPException(status_code=401, detail="Unauthorized")


def calculate_chart(data: ChartRequest) -> dict:
    if data.birth_time.tzinfo is not None:
        raise HTTPException(status_code=422, detail="Enter a local birth time without an offset")
    try:
        birth_zone = timezone(data.timezone)
    except UnknownTimeZoneError as exc:
        raise HTTPException(status_code=422, detail="Unknown IANA timezone") from exc

    local_time = datetime.combine(data.birth_date, data.birth_time)
    try:
        aware_time = birth_zone.localize(local_time, is_dst=None)
    except AmbiguousTimeError as exc:
        raise HTTPException(status_code=422, detail="Birth time occurs twice due to a clock change") from exc
    except NonExistentTimeError as exc:
        raise HTTPException(status_code=422, detail="Birth time does not exist due to a clock change") from exc

    offset = aware_time.utcoffset()
    if offset is None:
        raise HTTPException(status_code=422, detail="Could not resolve birth timezone")
    offset_hours = offset.total_seconds() / 3600
    result = calc_single_hd_features((
        local_time.year, local_time.month, local_time.day,
        local_time.hour, local_time.minute, local_time.second, offset_hours,
    ))

    raw_gates = result[6]
    planets = raw_gates["planets"]
    half = len(planets) // 2

    def activations(start: int, end: int) -> list[dict]:
        return [
            {
                "planet": str(planets[index]),
                "gate": int(raw_gates["gate"][index]),
                "line": int(raw_gates["line"][index]),
                "color": int(raw_gates["color"][index]),
                "tone": int(raw_gates["tone"][index]),
                "base": int(raw_gates["base"][index]),
            }
            for index in range(start, end)
        ]

    defined = set(result[7])
    channels = result[8]
    energy_type = str(result[0])
    type_details = hd_constants.TYPE_DETAILS_MAP.get(energy_type, {})
    return {
        "birth": {
            "date": data.birth_date.isoformat(),
            "time": data.birth_time.isoformat(timespec="seconds"),
            "timezone": data.timezone,
            "utc_offset_minutes": int(offset.total_seconds() // 60),
        },
        "type": energy_type,
        "strategy": type_details.get("strategy"),
        "authority": AUTHORITY_NAMES.get(result[1], str(result[1])),
        "authority_code": str(result[1]),
        "profile": f"{result[4][0]}/{result[4][1]}",
        "definition": hd_constants.DEFINITION_DB.get(str(result[5]), str(result[5])),
        "incarnation_cross": str(result[2]),
        "centers": {
            "defined": [name for code, name in CENTER_NAMES.items() if code in defined],
            "undefined": [name for code, name in CENTER_NAMES.items() if code not in defined],
        },
        "channels": sorted({
            f"{min(int(gate), int(other))}-{max(int(gate), int(other))}"
            for gate, other in zip(channels["gate"], channels["ch_gate"])
        }),
        "activations": {
            "personality": activations(0, half),
            "design": activations(half, len(planets)),
        },
        "variables": result[11],
    }


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/chart", dependencies=[Depends(require_token)])
def chart(data: ChartRequest) -> dict:
    return calculate_chart(data)


def clip_channel_half(patch, axes) -> None:
    """Clip one solid stroke to one side of its centerline, including curves.

    Work in display coordinates for a constant physical width, then return to
    data coordinates so SVG export and tight bounding boxes keep the clip aligned.
    A gate can have several disconnected branches in the upstream layout.
    """
    subpaths = []
    points = []
    for curve, code in patch.get_path().iter_bezier():
        if code == Path.MOVETO:
            if len(points) > 1:
                subpaths.append(points)
            points = [curve(0)]
        else:
            points.extend(curve(np.linspace(0, 1, 49))[1:])
    if len(points) > 1:
        subpaths.append(points)

    clips = []
    for subpath in subpaths:
        pixels = axes.transData.transform(subpath)
        pixels = pixels[np.r_[True, np.linalg.norm(np.diff(pixels, axis=0), axis=1) > 1e-8]]
        if len(pixels) < 2:
            continue
        tangent = np.gradient(pixels, axis=0)
        tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-8)
        # Extend past both endpoints to split round caps as well.
        extent = patch.get_linewidth() * axes.figure.dpi / 72
        center = np.vstack((pixels[0] - tangent[0] * extent,
                            pixels, pixels[-1] + tangent[-1] * extent))
        normals = np.column_stack((-tangent[:, 1], tangent[:, 0]))
        normals = np.vstack((normals[0], normals, normals[-1]))
        outer = center + normals * extent * 2
        polygon = np.vstack((center, outer[::-1], center[:1]))
        vertices = axes.transData.inverted().transform(polygon)
        codes = [Path.MOVETO] + [Path.LINETO] * (len(vertices) - 2) + [Path.CLOSEPOLY]
        clips.append(Path(vertices, codes))
    if clips:
        patch.set_clip_path(Path.make_compound_path(*clips), axes.transData)


@app.post("/bodygraph", dependencies=[Depends(require_token)])
def bodygraph(data: BodygraphRequest) -> Response:
    # Render the saved activations, without recalculating or accepting birth data.
    payload = {
        "general": {"defined_centers": [name.replace("Solar_Plexus", "SolarPlexus")
                                         for name in data.defined_centers]},
        "gates": {
            "prs": {"Planets": [{"Gate": value.gate} for value in data.personality]},
            "des": {"Planets": [{"Gate": value.gate} for value in data.design]},
        },
    }
    # Matplotlib's pyplot state is shared by FastAPI's worker threads.
    with render_lock, matplotlib.rc_context({"svg.fonttype": "none", "svg.hashsalt": "humandesign-bodygraph-api"}):
        layout = load_json_layout()
        figure = draw_chart(payload, layout)
        try:
            # Only presentation changes: reuse upstream geometry and saved gates.
            active = {value.gate for value in data.personality + data.design}
            palette = {"#dc143c": "#b85c3f", "#000000": "#1e4d46", "#d3d3d3": "#d8ddd4"}
            for axes in figure.axes:
                for patch in tuple(axes.patches):
                    if patch.get_zorder() == 0:
                        patch.set_facecolor("#eeeee8")
                        patch.set_edgecolor("none")
                    elif patch.get_zorder() == 10:
                        if isinstance(patch, Rectangle):
                            rounded = FancyBboxPatch(
                                patch.get_xy(), patch.get_width(), patch.get_height(),
                                boxstyle="round,pad=0,rounding_size=3.2",
                                facecolor=patch.get_facecolor(),
                                edgecolor=patch.get_edgecolor(), zorder=10,
                            )
                            patch.remove()
                            axes.add_patch(rounded)
                            patch = rounded
                        defined = to_hex(patch.get_facecolor()) == "#d4af37"
                        patch.set_facecolor("#d9e6de" if defined else "#ffffff")
                        patch.set_edgecolor("#789a89" if defined else "#b5c3b7")
                        patch.set_linewidth(0.8)
                    elif patch.get_zorder() == 20:
                        patch.set_facecolor("#1e4d46")
                        patch.set_edgecolor("#ffffff")
                        patch.set_alpha(1)
                    else:
                        patch.set_linewidth(patch.get_linewidth() * 2)
                        if isinstance(patch.get_linestyle(), tuple):
                            patch.set_linestyle("solid")
                            clip_channel_half(patch, axes)
                        color = to_hex(patch.get_edgecolor())
                        if color in palette:
                            patch.set_edgecolor(palette[color])
                for text in tuple(axes.texts):
                    label = text.get_text()
                    point = layout["gates_coords"][label]
                    font = text.get_fontproperties().copy()
                    font.set_size(6.3)
                    outline = TextPath((0, 0), label, prop=font)
                    ink = outline.get_extents()
                    center = axes.transData.transform((point["x"] + 3, point["y"] + 3))
                    # Center visible ink, excluding side bearings and font descent.
                    # Export outlines so browser font substitution cannot shift it.
                    transform = (Affine2D()
                                 .translate(-ink.x0 - ink.width / 2, -ink.y0 - ink.height / 2)
                                 .scale(figure.dpi / 72)
                                 .translate(*center) + axes.transData.inverted())
                    axes.add_patch(PathPatch(
                        outline.transformed(transform),
                        facecolor="#ffffff" if int(label) in active else "#53665f",
                        edgecolor="none", zorder=text.get_zorder(), gid=f"gate-label-{label}",
                    ))
                    text.remove()
            output = io.BytesIO()
            figure.savefig(output, format="svg", bbox_inches="tight", pad_inches=0.1,
                           transparent=True, metadata={"Date": None})
            svg = output.getvalue()
        finally:
            plt.close(figure)
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

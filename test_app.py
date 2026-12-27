# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise local calculations and authenticated HTTP endpoints."""

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

import app as chart_service
from humandesign.features.core import calc_single_hd_features
from humandesign.features.mechanics import get_typ

from app import app

client = TestClient(app)
birth = {"birth_date": "1983-01-01", "birth_time": "12:30", "timezone": "Europe/Berlin"}


def test_chart_requires_token(monkeypatch):
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    response = client.post("/chart", json=birth)
    assert response.status_code == 401


def test_chart_returns_planets_and_all_four_arrows(monkeypatch):
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    response = client.post("/chart", json=birth, headers={"Authorization": "Bearer local-test-token"})
    assert response.status_code == 200
    chart = response.json()
    assert chart["birth"]["utc_offset_minutes"] == 60
    assert chart["type"] == "Generator"
    assert chart["profile"] == "2/4"
    assert len(chart["activations"]["personality"]) == 13
    assert len(chart["activations"]["design"]) == 13
    for position in ("top_left", "bottom_left", "top_right", "bottom_right"):
        assert chart["variables"][position]["value"] in ("left", "right")


def test_ambiguous_local_birth_time_is_rejected(monkeypatch):
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    response = client.post(
        "/chart",
        json={"birth_date": "2024-10-27", "birth_time": "02:30", "timezone": "Europe/Berlin"},
        headers={"Authorization": "Bearer local-test-token"},
    )
    assert response.status_code == 422
    assert "twice" in response.json()["detail"]


def render_payload():
    return {"defined_centers": ["Sacral", "Solar_Plexus"],
            "personality": [{"gate": 27}] * 13,
            "design": [{"gate": 50}] * 13}


def test_bodygraph_requires_token(monkeypatch):
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    assert client.post("/bodygraph", json=render_payload()).status_code == 401


def test_bodygraph_renders_svg_without_birth_data(monkeypatch):
    from xml.etree import ElementTree
    import matplotlib.pyplot as plt
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    response = client.post("/bodygraph", json=render_payload(),
                           headers={"Authorization": "Bearer local-test-token"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"] == "no-store"
    root = ElementTree.fromstring(response.content)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert len(root.findall(".//{http://www.w3.org/2000/svg}path")) > 64
    assert plt.get_fignums() == []


def test_bodygraph_rejects_invalid_gates_and_birth_fields(monkeypatch):
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    headers = {"Authorization": "Bearer local-test-token"}
    for payload in [
        {**render_payload(), "name": "Not accepted"},
        {**render_payload(), "defined_centers": ["Unknown"]},
        {**render_payload(), "personality": [{"gate": 65}] * 13},
        {**render_payload(), "personality": [{"gate": "27"}] * 13},
        {**render_payload(), "design": []},
    ]:
        assert client.post("/bodygraph", json=payload, headers=headers).status_code == 422


def test_shared_gate_has_two_continuous_channel_halves(monkeypatch):
    from xml.etree import ElementTree
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    shared = [{"gate": 27}] * 13
    response = client.post(
        "/bodygraph",
        json={"defined_centers": ["Sacral"], "personality": shared, "design": shared},
        headers={"Authorization": "Bearer local-test-token"},
    )
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    paths = list(root.iter("{http://www.w3.org/2000/svg}path"))
    design = next(path for path in paths if "stroke: #b85c3f" in path.get("style", ""))
    personality = next(path for path in paths if "stroke: #1e4d46" in path.get("style", ""))
    assert design.get("d") == personality.get("d")
    assert design.get("clip-path") != personality.get("clip-path")
    for path in (design, personality):
        assert "stroke-width: 8" in path.get("style", "")
        assert "stroke-dasharray" not in path.get("style", "")


def test_gate_digit_ink_is_centered_inside_activation_circles(monkeypatch):
    """Measure the visible glyph outline, rather than its font line box."""
    from xml.etree import ElementTree
    import numpy as np
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath, TextToPath
    from svgpath2mpl import parse_path

    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    gates = [{"gate": gate} for gate in (7, 27, 38, 50)] + [{"gate": 7}] * 9
    response = client.post(
        "/bodygraph",
        json={"defined_centers": [], "personality": gates, "design": gates},
        headers={"Authorization": "Bearer local-test-token"},
    )
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    ns = "{http://www.w3.org/2000/svg}"
    circles = []
    for path in root.iter(ns + "path"):
        if "fill: #1e4d46" in path.get("style", ""):
            bounds = parse_path(path.get("d")).get_extents()
            circles.append(np.array([bounds.x0 + bounds.width / 2,
                                     bounds.y0 + bounds.height / 2]))
    assert len(circles) == 4
    for gate in (7, 27, 38, 50):
        group = next((g for g in root.iter(ns + "g")
                      if g.get("id") == f"gate-label-{gate}"), None)
        if group is not None:
            # Outlined labels: measure the actual exported SVG geometry.
            path = group.find(ns + "path")
            bounds = parse_path(path.get("d")).get_extents()
            ink_center = np.array([bounds.x0 + bounds.width / 2,
                                   bounds.y0 + bounds.height / 2])
        else:
            # Native text: include glyph side bearings and baseline metrics.
            text = next(t for t in root.iter(ns + "text") if t.text == str(gate))
            font = FontProperties(family="DejaVu Sans", size=6.3)
            ink = TextPath((0, 0), str(gate), prop=font).get_extents()
            advance = TextToPath().get_text_width_height_descent(str(gate), font, False)[0]
            ink_center = np.array([float(text.get("x")) + ink.x0 + ink.width / 2 - advance / 2,
                                   float(text.get("y")) - ink.y0 - ink.height / 2])
        circle = min(circles, key=lambda center: np.linalg.norm(center - ink_center))
        assert np.max(np.abs(ink_center - circle)) < .02, (gate, ink_center - circle)


@pytest.fixture(scope="module")
def calculated_features():
    # Public synthetic fixture; keep real activations/variables while exercising
    # upstream type classification through the authenticated HTTP API.
    return calc_single_hd_features((1983, 1, 1, 12, 30, 0, 1))


@pytest.mark.parametrize(
    "connections, expected_type, expected_strategy",
    [
        ([(20, 57, "TT", "SN"), (27, 50, "SL", "SN")], "Manifesting Generator", "Wait to Respond"),
        ([(7, 31, "GC", "TT"), (10, 57, "GC", "SN"), (27, 50, "SL", "SN")], "Manifesting Generator", "Wait to Respond"),
        ([(20, 57, "TT", "SN"), (10, 57, "GC", "SN"), (2, 14, "GC", "SL")], "Manifesting Generator", "Wait to Respond"),
        ([(10, 20, "GC", "TT"), (2, 14, "GC", "SL")], "Manifesting Generator", "Wait to Respond"),
        ([(20, 57, "TT", "SN"), (32, 54, "SN", "RT")], "Manifestor", "To Inform"),
        ([(20, 34, "TT", "SL")], "Manifesting Generator", "Wait to Respond"),
        ([(1, 8, "GC", "TT"), (2, 14, "GC", "SL")], "Manifesting Generator", "Wait to Respond"),
        ([(21, 45, "HT", "TT"), (3, 60, "SL", "RT")], "Manifesting Generator", "Wait to Respond"),
        ([(7, 31, "GC", "TT"), (10, 57, "GC", "SN"), (26, 44, "HT", "SN")], "Manifestor", "To Inform"),
        ([(20, 57, "TT", "SN"), (10, 57, "GC", "SN"), (25, 51, "GC", "HT")], "Manifestor", "To Inform"),
        ([(35, 36, "TT", "SP")], "Manifestor", "To Inform"),
        ([(27, 50, "SL", "SN"), (7, 31, "GC", "TT")], "Generator", "Wait to Respond"),
        ([(3, 60, "SL", "RT")], "Generator", "Wait to Respond"),
        ([(20, 57, "TT", "SN")], "Projector", "Wait for the Invitation"),
        ([], "Reflector", "Wait a Lunar Cycle"),
    ],
)
def test_type_follows_all_defined_channel_paths(
    monkeypatch, calculated_features, connections, expected_type, expected_strategy
):
    result = list(deepcopy(calculated_features))
    result[7] = {center for _, _, first, second in connections for center in (first, second)}
    result[8] = {
        "gate": [gate for gate, _, _, _ in connections],
        "ch_gate": [other for _, other, _, _ in connections],
        "gate_chakra": [first for _, _, first, _ in connections],
        "ch_gate_chakra": [second for _, _, _, second in connections],
    }
    result[0] = get_typ(result[8], result[7])
    original_gates = deepcopy(result[6])
    monkeypatch.setattr(chart_service, "calc_single_hd_features", lambda _timestamp: result)
    monkeypatch.setenv("HD_API_TOKEN", "local-test-token")
    response = client.post("/chart", json=birth, headers={"Authorization": "Bearer local-test-token"})
    assert response.status_code == 200
    chart = response.json()
    assert chart["type"] == expected_type
    assert chart["strategy"] == expected_strategy
    expected_channels = sorted({f"{min(gate, other)}-{max(gate, other)}" for gate, other, _, _ in connections})
    assert chart["channels"] == expected_channels
    actual_gates = chart["activations"]["personality"] + chart["activations"]["design"]
    assert [(entry["gate"], entry["line"]) for entry in actual_gates] == list(zip(original_gates["gate"], original_gates["line"]))


def test_channel_cycles_terminate_and_do_not_join_separate_definitions(monkeypatch, calculated_features):
    result = list(deepcopy(calculated_features))
    result[7] = {"TT", "GC", "SN", "SL", "RT"}
    result[8] = {
        "gate": [7, 10, 20, 3], "ch_gate": [31, 57, 57, 60],
        "gate_chakra": ["GC", "GC", "TT", "SL"],
        "ch_gate_chakra": ["TT", "SN", "SN", "RT"],
    }
    result[0] = get_typ(result[8], result[7])
    monkeypatch.setattr(chart_service, "calc_single_hd_features", lambda _timestamp: result)
    chart = chart_service.calculate_chart(chart_service.ChartRequest(**birth))
    assert chart["type"] == "Generator"

"""Unit tests for the Data-2 validation layer (no database required)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.backend import db


def _visit_meta(**overrides):
    meta = {
        "table_id": "T1",
        "staff_track_id": 7,
        "started_at": "2026-12-01T12:00:00Z",
        "ended_at": "2026-12-01T12:02:30Z",
        "dwell_s": 150.0,
        "confidence": 0.9,
        "staff_source": "staff_classifier",
    }
    meta.update(overrides)
    return meta


def test_staff_visit_validation_accepts_frozen_payload():
    visit = db._validate_staff_visit(
        _visit_meta(),
        track_id=7,
        timestamp="2026-12-01T12:02:30Z",
    )

    assert visit["table_id"] == "T1"
    assert visit["staff_track_id"] == 7
    assert visit["dwell_s"] == 150.0
    assert visit["started_at"] == datetime(
        2026, 12, 1, 12, 0, tzinfo=timezone.utc
    )
    assert visit["ended_at"] == datetime(
        2026, 12, 1, 12, 2, 30, tzinfo=timezone.utc
    )


def test_staff_visit_requires_table_and_started_at():
    with pytest.raises(ValueError, match="meta.table_id"):
        db._validate_staff_visit(
            _visit_meta(table_id=""),
            track_id=7,
            timestamp="2026-12-01T12:02:30Z",
        )

    with pytest.raises(ValueError, match="meta.started_at"):
        db._validate_staff_visit(
            _visit_meta(started_at=None),
            track_id=7,
            timestamp="2026-12-01T12:02:30Z",
        )


def test_staff_visit_rejects_bad_confidence_and_reversed_range():
    with pytest.raises(ValueError, match="confidence"):
        db._validate_staff_visit(
            _visit_meta(confidence=1.5),
            track_id=7,
            timestamp="2026-12-01T12:02:30Z",
        )

    with pytest.raises(ValueError, match="before started_at"):
        db._validate_staff_visit(
            _visit_meta(ended_at="2026-12-01T11:59:00Z"),
            track_id=7,
            timestamp="2026-12-01T11:59:00Z",
        )


def test_staff_visit_derives_dwell_when_omitted():
    meta = _visit_meta()
    meta.pop("dwell_s")

    visit = db._validate_staff_visit(
        meta,
        track_id=7,
        timestamp="2026-12-01T12:02:30Z",
    )

    assert visit["dwell_s"] == 150.0


def test_staff_visit_defaults_staff_track_id_to_track():
    meta = _visit_meta()
    meta.pop("staff_track_id")

    visit = db._validate_staff_visit(
        meta,
        track_id=11,
        timestamp="2026-12-01T12:02:30Z",
    )

    assert visit["staff_track_id"] == 11


def test_plan_slug_validation():
    assert db._validate_plan_slug("demo_restaurant_1") == "demo_restaurant_1"

    for bad in ("", " ", "_leading", "has space", "a" * 65, None):
        with pytest.raises(ValueError):
            db._validate_plan_slug(bad)


def test_heatmap_metadata_image_space_has_no_plan_fields():
    meta = db._get_heatmap_metadata({"space": "image"})

    assert meta == {
        "space": "image",
        "plan_slug": None,
        "grid_cell_m": None,
        "calibration_version": None,
    }


def test_heatmap_metadata_plan_space_requires_metadata():
    with pytest.raises(ValueError, match="plan slug"):
        db._get_heatmap_metadata({"space": "plan"})

    with pytest.raises(ValueError, match="grid_cell_m"):
        db._get_heatmap_metadata({
            "space": "plan",
            "plan_id": "demo",
            "calibration_version": "v1",
        })

    with pytest.raises(ValueError, match="calibration_version"):
        db._get_heatmap_metadata({
            "space": "plan",
            "plan_id": "demo",
            "grid_cell_m": 0.5,
        })


def test_heatmap_metadata_maps_plan_id_to_slug():
    meta = db._get_heatmap_metadata({
        "space": "plan",
        "plan_id": "demo_restaurant_1",
        "grid_cell_m": 0.5,
        "calibration_version": "cam-v1",
    })

    assert meta == {
        "space": "plan",
        "plan_slug": "demo_restaurant_1",
        "grid_cell_m": 0.5,
        "calibration_version": "cam-v1",
    }


def test_heatmap_metadata_prefers_plan_slug_over_plan_id():
    meta = db._get_heatmap_metadata({
        "space": "plan",
        "plan_id": "legacy",
        "plan_slug": "canonical",
        "grid_cell_m": 1.0,
        "calibration_version": "v2",
    })

    assert meta["plan_slug"] == "canonical"


def test_heatmap_grid_is_width_height():
    grid_w, grid_h, cells = db._validate_heatmap({
        "grid": [24, 16],
        "cells": [[20, 15, 3]],
    })

    assert (grid_w, grid_h) == (24, 16)
    assert cells == [[20, 15, 3]]

    with pytest.raises(ValueError):
        db._validate_heatmap({"grid": [24, 16], "cells": [[24, 0, 1]]})


def test_demo_floor_plan_seed_validates_before_writing(monkeypatch):
    from src.backend import seed_demo_floor_plan as seed

    def must_not_run():
        raise AssertionError("database must not be touched")

    monkeypatch.setattr(seed, "_test_url", must_not_run)

    with pytest.raises(ValueError, match="slug"):
        seed.seed("bad slug", "Demo", 24, 16, 0.5)

    with pytest.raises(ValueError, match="must be > 0"):
        seed.seed("demo", "Demo", 0, 16, 0.5)

    with pytest.raises(ValueError, match="must be > 0"):
        seed.seed("demo", "Demo", 24, 16, 0)


import pytest
from unittest.mock import MagicMock

from src.backend import db


def test_non_negative_integer_accepts_zero():
    assert db._validate_non_negative_int(0, "count") == 0


def test_non_negative_integer_rejects_negative():
    with pytest.raises(ValueError):
        db._validate_non_negative_int(-1, "count")


def test_non_negative_integer_rejects_boolean():
    with pytest.raises(ValueError):
        db._validate_non_negative_int(True, "count")


def test_heatmap_validation_accepts_valid_data():
    grid_w, grid_h, cells = db._validate_heatmap({
        "grid": [32, 18],
        "cells": [[1, 2, 5], [3, 4, 7]],
    })

    assert grid_w == 32
    assert grid_h == 18
    assert cells == [[1, 2, 5], [3, 4, 7]]


def test_heatmap_validation_rejects_invalid_grid():
    with pytest.raises(ValueError):
        db._validate_heatmap({
            "grid": [0, 18],
            "cells": [],
        })


def test_heatmap_aggregation_sums_cells(monkeypatch):
    snapshots = [
        {
            "camera_id": "wide",
            "grid_w": 32,
            "grid_h": 18,
            "cells": [[1, 2, 5], [3, 4, 2]],
        },
        {
            "camera_id": "wide",
            "grid_w": 32,
            "grid_h": 18,
            "cells": [[1, 2, 3], [3, 4, 4]],
        },
    ]

    monkeypatch.setattr(
        db, "get_heatmap_snapshots", lambda **kwargs: snapshots
    )

    result = db.get_heatmap_aggregation(
        "2026-12-01T00:00:00+00:00",
        "2026-12-02T00:00:00+00:00",
        "wide",
    )

    assert result["snapshots_count"] == 2
    assert result["cells"] == [[1, 2, 8], [3, 4, 6]]


def test_heatmap_aggregation_returns_empty_result(monkeypatch):
    monkeypatch.setattr(
        db, "get_heatmap_snapshots", lambda **kwargs: []
    )

    result = db.get_heatmap_aggregation(None, None)

    assert result["snapshots_count"] == 0
    assert result["cells"] == []


def test_kafka_message_without_identity_is_allowed():
    assert db._register_kafka_message(
        MagicMock(), None
    ) is True


def test_kafka_message_identity_is_inserted():
    cursor = MagicMock()
    cursor.fetchone.return_value = ("events",)

    result = db._register_kafka_message(
        cursor,
        {"topic": "events", "partition": 0, "offset": 10},
    )

    assert result is True
    cursor.execute.assert_called_once()
    cursor.fetchone.assert_called_once()


def test_duplicate_kafka_message_is_rejected():
    cursor = MagicMock()
    cursor.fetchone.return_value = None

    result = db._register_kafka_message(
        cursor,
        {"topic": "events", "partition": 0, "offset": 10},
    )

    assert result is False


@pytest.mark.parametrize("identity", [
    {"topic": "", "partition": 0, "offset": 1},
    {"topic": "events", "partition": -1, "offset": 1},
    {"topic": "events", "partition": 0, "offset": -1},
    {"topic": "events", "partition": True, "offset": 1},
    {"topic": "events", "partition": 0, "offset": True},
])
def test_invalid_kafka_identity_is_rejected(identity):
    with pytest.raises(ValueError):
        db._register_kafka_message(MagicMock(), identity)

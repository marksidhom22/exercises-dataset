from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from server import create_app


TIMESTAMP = "2026-08-15T12:00:00.000Z"


def workout_list(
    *,
    list_id: str = "list-1",
    name: str = "Push Day",
    exercise_ids: list[str] | None = None,
) -> dict[str, object]:
    return {
        "id": list_id,
        "name": name,
        "exerciseIds": exercise_ids or [],
        "createdAt": TIMESTAMP,
        "updatedAt": TIMESTAMP,
    }


def payload(*, revision: int = 0, lists: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "version": 1,
        "revision": revision,
        "lists": lists or [],
    }


def client_for(path: Path) -> TestClient:
    return TestClient(create_app(path))


def test_empty_store_returns_versioned_payload_without_creating_file(tmp_path: Path) -> None:
    workouts_file = tmp_path / "workouts.json"

    response = client_for(workouts_file).get("/api/workouts")

    assert response.status_code == 200
    assert response.json() == payload()
    assert response.headers["cache-control"] == "no-store"
    assert not workouts_file.exists()


def test_put_writes_json_and_survives_new_app_instance(tmp_path: Path) -> None:
    workouts_file = tmp_path / "workouts.json"
    incoming = payload(lists=[workout_list(exercise_ids=["0001", "0025"])])

    response = client_for(workouts_file).put("/api/workouts", json=incoming)

    assert response.status_code == 200
    assert response.json()["revision"] == 1
    assert json.loads(workouts_file.read_text(encoding="utf-8")) == response.json()

    restarted_response = client_for(workouts_file).get("/api/workouts")
    assert restarted_response.status_code == 200
    assert restarted_response.json() == response.json()


def test_stale_revision_is_rejected_without_overwriting_newer_data(tmp_path: Path) -> None:
    workouts_file = tmp_path / "workouts.json"
    client = client_for(workouts_file)

    first = client.put("/api/workouts", json=payload(lists=[workout_list(name="First")]))
    stale = client.put("/api/workouts", json=payload(lists=[workout_list(name="Stale")]))

    assert first.status_code == 200
    assert stale.status_code == 409
    assert stale.json()["detail"]["currentRevision"] == 1
    assert client.get("/api/workouts").json()["lists"][0]["name"] == "First"


def test_duplicate_list_names_and_memberships_are_rejected(tmp_path: Path) -> None:
    client = client_for(tmp_path / "workouts.json")

    duplicate_names = payload(
        lists=[
            workout_list(list_id="list-1", name="Leg Day"),
            workout_list(list_id="list-2", name="leg day"),
        ]
    )
    duplicate_memberships = payload(
        lists=[workout_list(exercise_ids=["0001", "0001"])]
    )

    assert client.put("/api/workouts", json=duplicate_names).status_code == 422
    assert client.put("/api/workouts", json=duplicate_memberships).status_code == 422


def test_legacy_json_without_revision_remains_readable(tmp_path: Path) -> None:
    workouts_file = tmp_path / "workouts.json"
    workouts_file.write_text(
        json.dumps({"version": 1, "lists": [workout_list()]}),
        encoding="utf-8",
    )

    response = client_for(workouts_file).get("/api/workouts")

    assert response.status_code == 200
    assert response.json()["revision"] == 0
    assert response.json()["lists"][0]["name"] == "Push Day"


def test_frontend_and_dataset_are_served_by_same_application(tmp_path: Path) -> None:
    client = client_for(tmp_path / "workouts.json")

    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/").status_code == 200
    assert "Exercise Library" in client.get("/index.html").text
    dataset_response = client.get("/data/exercises.json")
    assert dataset_response.status_code == 200
    assert dataset_response.json()[0]["id"] == "0001"

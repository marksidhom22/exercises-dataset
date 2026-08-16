from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_frontend_uses_server_as_source_of_truth() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")

    assert "const WORKOUT_API = '/api/workouts';" in html
    assert "async function loadWorkoutLists()" in html
    assert "async function commitWorkoutLists(nextLists)" in html
    assert "await saveWorkoutListsToServer(nextLists, state.workoutRevision)" in html
    assert "state.workoutLists = await loadWorkoutLists();" in html


def test_local_storage_is_retained_only_as_cache_and_migration_source() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")

    assert "function loadCachedWorkoutPayload()" in html
    assert "function cacheWorkoutPayload(payload)" in html
    assert "serverPayload.revision === 0" in html
    assert "Cached lists are read-only until the server reconnects." in html


def test_open_pages_refresh_shared_lists_automatically() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")

    assert "const WORKOUT_REFRESH_INTERVAL_MS = 15000;" in html
    assert "visibilitychange" in html
    assert "refreshWorkoutListsFromServer" in html

def test_workout_lists_can_move_between_browser_origins() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")

    assert 'id="export-lists-btn"' in html
    assert 'id="import-lists-btn"' in html
    assert "function exportWorkoutLists()" in html
    assert "async function importWorkoutLists(file)" in html
    assert "await commitWorkoutLists(importedLists)" in html

"""Serve the exercise browser and persist shared workout lists.

The exercise catalogue remains static. Workout-list data is stored in one JSON
file owned by this server so every browser using the same server sees the same
lists.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from threading import RLock
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


ROOT = Path(__file__).resolve().parent
DEFAULT_WORKOUTS_FILE = ROOT / "storage" / "workouts.json"
WORKOUTS_FILE_ENV = "EXERCISE_WORKOUTS_FILE"


class WorkoutList(BaseModel):
    """A named collection containing exercise identifiers."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=60)
    exerciseIds: list[str] = Field(default_factory=list, max_length=5000)
    createdAt: str
    updatedAt: str

    @field_validator("id", "name")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("exerciseIds", mode="before")
    @classmethod
    def validate_exercise_ids(cls, value: object) -> object:
        if not isinstance(value, list):
            return value

        normalized: list[str] = []
        seen: set[str] = set()
        for raw_id in value:
            if not isinstance(raw_id, str):
                raise ValueError("exercise identifiers must be strings")
            exercise_id = raw_id.strip()
            if not exercise_id:
                raise ValueError("exercise identifiers must not be blank")
            if len(exercise_id) > 120:
                raise ValueError("exercise identifiers must be 120 characters or fewer")
            if exercise_id in seen:
                raise ValueError(f'duplicate exercise identifier "{exercise_id}"')
            seen.add(exercise_id)
            normalized.append(exercise_id)
        return normalized

    @field_validator("createdAt", "updatedAt")
    @classmethod
    def validate_timestamp(cls, value: str) -> str:
        value = value.strip()
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("must be an ISO 8601 timestamp") from exc
        return value


class WorkoutPayload(BaseModel):
    """Versioned JSON document exchanged by the browser and server."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    revision: int = Field(default=0, ge=0)
    lists: list[WorkoutList] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def validate_unique_lists(self) -> "WorkoutPayload":
        ids: set[str] = set()
        names: set[str] = set()
        for workout_list in self.lists:
            normalized_name = workout_list.name.casefold()
            if workout_list.id in ids:
                raise ValueError(f'duplicate workout-list identifier "{workout_list.id}"')
            if normalized_name in names:
                raise ValueError(f'duplicate workout-list name "{workout_list.name}"')
            ids.add(workout_list.id)
            names.add(normalized_name)
        return self


class WorkoutStorageError(RuntimeError):
    """Raised when the runtime JSON file cannot be read or written safely."""


class WorkoutConflictError(RuntimeError):
    """Raised when a browser attempts to overwrite a newer revision."""

    def __init__(self, current: WorkoutPayload) -> None:
        super().__init__("workout data changed after it was loaded")
        self.current = current


class WorkoutStore:
    """Thread-safe, atomic storage for the shared workout JSON document."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = RLock()

    @staticmethod
    def empty_payload() -> WorkoutPayload:
        return WorkoutPayload(version=1, revision=0, lists=[])

    def read(self) -> WorkoutPayload:
        with self._lock:
            return self._read_unlocked()

    def save(self, incoming: WorkoutPayload) -> WorkoutPayload:
        with self._lock:
            current = self._read_unlocked()
            if incoming.revision != current.revision:
                raise WorkoutConflictError(current)

            updated = incoming.model_copy(update={"revision": current.revision + 1})
            self._write_unlocked(updated)
            return updated

    def _read_unlocked(self) -> WorkoutPayload:
        if not self.path.exists():
            return self.empty_payload()

        try:
            raw_payload = json.loads(self.path.read_text(encoding="utf-8"))
            return WorkoutPayload.model_validate(raw_payload)
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            raise WorkoutStorageError(f"Could not read the workout data file: {exc}") from exc

    def _write_unlocked(self, payload: WorkoutPayload) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WorkoutStorageError(f"Could not create the workout storage directory: {exc}") from exc

        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.path.parent,
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(
                    payload.model_dump(mode="json"),
                    temporary_file,
                    ensure_ascii=False,
                    indent=2,
                )
                temporary_file.write("\n")
                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            os.replace(temporary_path, self.path)
        except OSError as exc:
            raise WorkoutStorageError(f"Could not save the workout data file: {exc}") from exc
        finally:
            if temporary_path is not None and temporary_path.exists():
                try:
                    temporary_path.unlink()
                except OSError:
                    pass


def configured_workouts_file() -> Path:
    configured_path = os.environ.get(WORKOUTS_FILE_ENV)
    if not configured_path:
        return DEFAULT_WORKOUTS_FILE
    return Path(configured_path).expanduser().resolve()


def create_app(workouts_file: Path | None = None) -> FastAPI:
    """Create an application, optionally with an isolated data file for tests."""

    store = WorkoutStore(workouts_file or configured_workouts_file())
    application = FastAPI(title="Exercises Dataset", version="1.0.0")
    application.state.workout_store = store

    @application.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/api/workouts", response_model=WorkoutPayload)
    def get_workouts() -> JSONResponse:
        try:
            payload = store.read()
        except WorkoutStorageError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return JSONResponse(
            content=payload.model_dump(mode="json"),
            headers={"Cache-Control": "no-store"},
        )

    @application.put("/api/workouts", response_model=WorkoutPayload)
    def save_workouts(payload: WorkoutPayload) -> JSONResponse:
        try:
            saved_payload = store.save(payload)
        except WorkoutConflictError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Workout lists changed in another browser. Reload before saving again.",
                    "currentRevision": exc.current.revision,
                },
            ) from exc
        except WorkoutStorageError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        return JSONResponse(
            content=saved_payload.model_dump(mode="json"),
            headers={"Cache-Control": "no-store"},
        )

    application.mount("/images", StaticFiles(directory=ROOT / "images"), name="images")
    application.mount("/videos", StaticFiles(directory=ROOT / "videos"), name="videos")
    application.mount("/data", StaticFiles(directory=ROOT / "data"), name="data")

    @application.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(ROOT / "index.html")

    @application.get("/index.html", include_in_schema=False)
    def index_html() -> FileResponse:
        return FileResponse(ROOT / "index.html")

    @application.get("/setup.html", include_in_schema=False)
    def setup_html() -> FileResponse:
        return FileResponse(ROOT / "setup.html")

    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("EXERCISE_SERVER_HOST", "0.0.0.0")
    port = int(os.environ.get("EXERCISE_SERVER_PORT", "8000"))
    uvicorn.run(app, host=host, port=port)

#!/usr/bin/env python3
"""Serve the exercise browser and persist workout lists to a local JSON file."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_FILE = PROJECT_ROOT / "data" / "workout-lists.json"
API_PATH = "/api/workout-lists"
STORAGE_VERSION = 1
MAX_REQUEST_BYTES = 2 * 1024 * 1024
_FILE_LOCK = threading.Lock()


class PayloadError(ValueError):
    """Raised when a workout-list payload is invalid."""


def _text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PayloadError(f"{field} must be a non-empty string.")
    value = value.strip()
    if len(value) > limit:
        raise PayloadError(f"{field} cannot exceed {limit} characters.")
    return value


def normalize_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("version") != STORAGE_VERSION:
        raise PayloadError(f"Payload version must be {STORAGE_VERSION}.")
    if not isinstance(payload.get("lists"), list):
        raise PayloadError("lists must be an array.")

    lists: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for index, candidate in enumerate(payload["lists"]):
        prefix = f"lists[{index}]"
        if not isinstance(candidate, dict):
            raise PayloadError(f"{prefix} must be an object.")

        list_id = _text(candidate.get("id"), f"{prefix}.id", 128)
        name = _text(candidate.get("name"), f"{prefix}.name", 60)
        if list_id in seen_ids or name.casefold() in seen_names:
            raise PayloadError(f"{prefix} duplicates another list.")
        seen_ids.add(list_id)
        seen_names.add(name.casefold())

        raw_ids = candidate.get("exerciseIds")
        if not isinstance(raw_ids, list):
            raise PayloadError(f"{prefix}.exerciseIds must be an array.")
        exercise_ids: list[str] = []
        for exercise_index, value in enumerate(raw_ids):
            exercise_id = _text(
                value, f"{prefix}.exerciseIds[{exercise_index}]", 128
            )
            if exercise_id not in exercise_ids:
                exercise_ids.append(exercise_id)

        lists.append(
            {
                "id": list_id,
                "name": name,
                "exerciseIds": exercise_ids,
                "createdAt": _text(
                    candidate.get("createdAt"), f"{prefix}.createdAt", 64
                ),
                "updatedAt": _text(
                    candidate.get("updatedAt"), f"{prefix}.updatedAt", 64
                ),
            }
        )

    return {
        "version": STORAGE_VERSION,
        "savedAt": datetime.now(timezone.utc).isoformat(),
        "lists": lists,
    }


def read_payload(data_file: Path) -> dict[str, Any] | None:
    with _FILE_LOCK:
        if not data_file.exists():
            return None
        try:
            return normalize_payload(
                json.loads(data_file.read_text(encoding="utf-8"))
            )
        except (OSError, json.JSONDecodeError) as error:
            raise PayloadError(f"Saved JSON is unreadable: {error}") from error


def write_payload(data_file: Path, payload: Any) -> dict[str, Any]:
    normalized = normalize_payload(payload)
    data_file.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    with _FILE_LOCK:
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                newline="\n",
                dir=data_file.parent,
                prefix=data_file.name + ".",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(normalized, temporary, ensure_ascii=False, indent=2)
                temporary.write("\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, data_file)
        finally:
            if temporary_path and temporary_path.exists():
                temporary_path.unlink(missing_ok=True)
    return normalized


class WorkoutRequestHandler(SimpleHTTPRequestHandler):
    data_file = DEFAULT_DATA_FILE

    def _is_api(self) -> bool:
        return urlsplit(self.path).path == API_PATH

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self._is_api():
            super().do_GET()
            return
        try:
            payload = read_payload(self.data_file)
        except PayloadError as error:
            self._json(500, {"error": str(error)})
            return
        if payload is None:
            self._json(404, {"error": "No workout-list JSON file exists yet."})
            return
        self._json(200, payload)

    def do_PUT(self) -> None:
        if not self._is_api():
            self._json(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "Invalid Content-Length."})
            return
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._json(413 if length > MAX_REQUEST_BYTES else 400, {
                "error": "A JSON body under 2 MB is required."
            })
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            saved = write_payload(self.data_file, payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "The body must be valid UTF-8 JSON."})
            return
        except PayloadError as error:
            self._json(400, {"error": str(error)})
            return
        except OSError as error:
            self._json(500, {"error": f"Could not write JSON: {error}"})
            return
        self._json(200, saved)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Serve the exercise browser with JSON list persistence."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--data-file", type=Path, default=DEFAULT_DATA_FILE)
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    class ConfiguredHandler(WorkoutRequestHandler):
        data_file = args.data_file.expanduser().resolve()

    server = ThreadingHTTPServer(
        (args.host, args.port),
        lambda *handler_args, **handler_kwargs: ConfiguredHandler(
            *handler_args, directory=str(PROJECT_ROOT), **handler_kwargs
        ),
    )
    print(f"Exercise browser: http://{args.host}:{args.port}/", flush=True)
    print(f"Workout-list JSON: {ConfiguredHandler.data_file}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

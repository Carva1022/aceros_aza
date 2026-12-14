import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime

from flask import Flask

from src.capture_sync import process_capture
from src.database.connection import get_db, transaction

_MAX_REQUESTS = 10_000
_MAX_WORKERS = 64
_RECENT_LIMIT = 20


def _simulation_references(run_id: str) -> tuple[str, str, str]:
    cursor = get_db().cursor()
    try:
        cursor.execute(
            "SELECT r.name, l.code, b.code "
            "FROM recipes r CROSS JOIN lots l "
            "JOIN batches b ON b.lot_id=l.id "
            "WHERE r.active=1 ORDER BY r.id, l.id, b.id LIMIT 1"
        )
        row = cursor.fetchone()
    finally:
        cursor.close()
    if row:
        return tuple(str(value) for value in row)

    recipe_name = f"SIM-{run_id}"
    lot_code = f"SIM-{run_id}"
    batch_code = f"SIM-{run_id}"
    with transaction() as connection:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT name FROM recipes WHERE active=1 ORDER BY id LIMIT 1"
        )
        recipe = cursor.fetchone()
        if recipe:
            recipe_name = str(recipe[0])
        else:
            cursor.execute(
                "INSERT INTO recipes (name, min_angle, max_angle) "
                "VALUES (%s, %s, %s)",
                (recipe_name, 20, 30),
            )
        cursor.execute("INSERT INTO lots (code) VALUES (%s)", (lot_code,))
        lot_id = cursor.lastrowid
        cursor.execute(
            "INSERT INTO batches (code, lot_id) VALUES (%s, %s)",
            (batch_code, lot_id),
        )
        cursor.close()
    return recipe_name, lot_code, batch_code


class SimulationManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._state = None
        self._stop_event = None
        self._thread = None
        self._started_monotonic = None

    def _snapshot_locked(self) -> dict:
        if self._state is None:
            return {
                "status": "idle",
                "requested": 0,
                "completed": 0,
                "saved": 0,
                "errors": 0,
                "run_id": None,
                "workers": 0,
                "started_at": None,
                "finished_at": None,
                "elapsed_seconds": 0,
                "requests_per_second": 0,
                "recent": [],
                "references": None,
                "error": None,
            }
        snapshot = dict(self._state)
        snapshot["recent"] = [dict(item) for item in self._state["recent"]]
        if self._state["references"] is not None:
            snapshot["references"] = dict(self._state["references"])
        if (
            self._state["status"] in {"running", "stopping"}
            and self._started_monotonic is not None
        ):
            elapsed = time.monotonic() - self._started_monotonic
            snapshot["elapsed_seconds"] = round(elapsed, 2)
            snapshot["requests_per_second"] = round(
                self._state["completed"] / elapsed if elapsed else 0,
                2,
            )
        return snapshot

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_locked()

    def start(self, app: Flask, request_count: int, workers: int) -> dict:
        if not 1 <= request_count <= _MAX_REQUESTS:
            raise ValueError(f"La cantidad debe estar entre 1 y {_MAX_REQUESTS}.")
        if not 1 <= workers <= _MAX_WORKERS:
            raise ValueError(f"Los trabajadores deben estar entre 1 y {_MAX_WORKERS}.")

        with self._lock:
            if self._state and self._state["status"] in {"running", "stopping"}:
                raise RuntimeError("Ya hay una simulación en curso.")
            run_id = uuid.uuid4().hex[:12]
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._started_monotonic = time.monotonic()
            self._state = {
                "run_id": run_id,
                "status": "running",
                "requested": request_count,
                "completed": 0,
                "saved": 0,
                "errors": 0,
                "workers": workers,
                "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "finished_at": None,
                "elapsed_seconds": 0,
                "requests_per_second": 0,
                "references": None,
                "recent": [],
                "error": None,
            }
            self._thread = threading.Thread(
                target=self._run,
                args=(
                    app,
                    run_id,
                    request_count,
                    workers,
                    stop_event,
                    self._started_monotonic,
                ),
                name=f"aza-simulation-{run_id}",
                daemon=True,
            )
            self._thread.start()
            return self._snapshot_locked()

    def stop(self) -> dict:
        with self._lock:
            if (
                self._state
                and self._state["status"] == "running"
                and self._stop_event is not None
            ):
                self._state["status"] = "stopping"
                self._stop_event.set()
            return self._snapshot_locked()

    def _set_references(self, run_id: str, references: tuple[str, str, str]) -> None:
        with self._lock:
            if self._state and self._state["run_id"] == run_id:
                self._state["references"] = {
                    "recipe": references[0],
                    "lot": references[1],
                    "batch": references[2],
                }

    def _record_result(
        self,
        run_id: str,
        index: int,
        result: dict | None,
        error: str | None,
        elapsed_seconds: float,
    ) -> None:
        external_id = f"sim-{run_id}-{index:08d}"
        with self._lock:
            if not self._state or self._state["run_id"] != run_id:
                return
            self._state["completed"] += 1
            self._state["elapsed_seconds"] = round(elapsed_seconds, 2)
            self._state["requests_per_second"] = round(
                self._state["completed"] / elapsed_seconds
                if elapsed_seconds
                else 0,
                2,
            )
            item = {"external_id": external_id, "error": error}
            if error is None and result is not None:
                self._state["saved"] += 1
                item["status"] = result["status"]
                item["inspection_id"] = result["id"]
                for field in ("inspected_at", "measured_angle", "recipe", "lot", "batch"):
                    item[field] = result.get(field)
            else:
                self._state["errors"] += 1
            self._state["recent"].insert(0, item)
            del self._state["recent"][_RECENT_LIMIT:]

    @staticmethod
    def _create_capture(
        app: Flask,
        references: tuple[str, str, str],
        external_id: str,
    ) -> dict:
        recipe, lot, batch = references
        payload = {
            "external_id": external_id,
            "recipe": recipe,
            "lot": lot,
            "batch": batch,
            "measured_angle": 24.5,
            "shift": "SIMULACION",
            "inspected_at": datetime.now().isoformat(sep=" "),
        }
        with app.app_context():
            result = process_capture(payload, None)
        return {
            **result,
            "inspected_at": payload["inspected_at"],
            "measured_angle": payload["measured_angle"],
            "recipe": recipe,
            "lot": lot,
            "batch": batch,
        }

    def _run(
        self,
        app: Flask,
        run_id: str,
        request_count: int,
        workers: int,
        stop_event: threading.Event,
        started_monotonic: float,
    ) -> None:
        try:
            with app.app_context():
                references = _simulation_references(run_id)
            self._set_references(run_id, references)

            next_index = 0
            pending: dict[Future, int] = {}
            with ThreadPoolExecutor(max_workers=workers) as executor:
                while pending or (next_index < request_count and not stop_event.is_set()):
                    while (
                        not stop_event.is_set()
                        and next_index < request_count
                        and len(pending) < workers
                    ):
                        external_id = f"sim-{run_id}-{next_index:08d}"
                        future = executor.submit(
                            self._create_capture,
                            app,
                            references,
                            external_id,
                        )
                        pending[future] = next_index
                        next_index += 1

                    for future in tuple(pending):
                        if stop_event.is_set() and future.cancel():
                            pending.pop(future)

                    if not pending:
                        break
                    finished, _ = wait(
                        pending,
                        timeout=0.2,
                        return_when=FIRST_COMPLETED,
                    )
                    for future in finished:
                        index = pending.pop(future)
                        try:
                            result = future.result()
                        except Exception as error:
                            self._record_result(
                                run_id,
                                index,
                                None,
                                str(error)[:300],
                                time.monotonic() - started_monotonic,
                            )
                        else:
                            self._record_result(
                                run_id,
                                index,
                                result,
                                None,
                                time.monotonic() - started_monotonic,
                            )

            with self._lock:
                if self._state and self._state["run_id"] == run_id:
                    self._state["status"] = (
                        "stopped" if stop_event.is_set() else "completed"
                    )
                    self._state["finished_at"] = (
                        datetime.now().astimezone().isoformat(timespec="seconds")
                    )
                    self._state["elapsed_seconds"] = round(
                        time.monotonic() - started_monotonic,
                        2,
                    )
                    self._state["requests_per_second"] = round(
                        self._state["completed"] / self._state["elapsed_seconds"]
                        if self._state["elapsed_seconds"]
                        else 0,
                        2,
                    )
        except Exception as error:
            with self._lock:
                if self._state and self._state["run_id"] == run_id:
                    self._state["status"] = "failed"
                    self._state["error"] = str(error)[:500]
                    self._state["finished_at"] = (
                        datetime.now().astimezone().isoformat(timespec="seconds")
                    )
                    self._state["elapsed_seconds"] = round(
                        time.monotonic() - started_monotonic,
                        2,
                    )


simulation_manager = SimulationManager()

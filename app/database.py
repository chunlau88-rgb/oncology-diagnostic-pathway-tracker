from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Optional

from app.models import AuditEntry, HITLReviewItem, HITLStatus, SyntheticPatient


class DuplicateImportError(ValueError):
    """An import would replace an existing synthetic record."""


class TrackerDatabase:
    """Simple local SQLite persistence for synthetic pathway cases, HITL reviews, and audit logs."""

    def __init__(self, db_path: str | Path = "data/tracker.db") -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._transaction_depth = 0
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Keep one request's reads and writes together on the shared SQLite connection."""
        with self._lock:
            outer = self._transaction_depth == 0
            savepoint = f"nested_{self._transaction_depth}"
            self._conn.execute("BEGIN IMMEDIATE" if outer else f"SAVEPOINT {savepoint}")
            self._transaction_depth += 1
            try:
                yield
                self._conn.execute("COMMIT" if outer else f"RELEASE {savepoint}")
            except BaseException:
                if outer:
                    self._conn.rollback()
                else:
                    self._conn.execute(f"ROLLBACK TO {savepoint}")
                    self._conn.execute(f"RELEASE {savepoint}")
                raise
            finally:
                self._transaction_depth -= 1

    def _init_schema(self) -> None:
        with self.transaction():
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS patients (
                    patient_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hitl_reviews (
                    review_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    entry_id TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )

    # --- Patients ---
    def import_patients(self, patients: list[SyntheticPatient]) -> None:
        """Create every case or roll back the import on the first conflicting ID."""
        try:
            with self.transaction():
                self._conn.executemany(
                    "INSERT INTO patients (patient_id, payload, updated_at) VALUES (?, ?, ?)",
                    [(p.patient_id, p.model_dump_json(), p.updated_at) for p in patients],
                )
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            raise DuplicateImportError(
                "A case ID already exists. Give each new synthetic case a unique ID."
            ) from exc

    def save_patient(self, patient: SyntheticPatient) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO patients (patient_id, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(patient_id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (patient.patient_id, patient.model_dump_json(), patient.updated_at),
            )

    def get_patient(self, patient_id: str) -> Optional[SyntheticPatient]:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM patients WHERE patient_id = ?", (patient_id,)
            ).fetchone()
        if not row:
            return None
        return SyntheticPatient.model_validate_json(row["payload"])

    def list_patients(self) -> list[SyntheticPatient]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM patients ORDER BY patient_id ASC"
            ).fetchall()
        return [SyntheticPatient.model_validate_json(r["payload"]) for r in rows]

    def clear_all(self) -> None:
        with self.transaction():
            self._conn.execute("DELETE FROM patients")
            self._conn.execute("DELETE FROM hitl_reviews")
            self._conn.execute("DELETE FROM audit_log")

    # --- HITL Reviews ---
    def save_review(self, review: HITLReviewItem) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO hitl_reviews (review_id, patient_id, status, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(review_id) DO UPDATE SET
                    status = excluded.status,
                    payload = excluded.payload
                """,
                (
                    review.review_id,
                    review.patient_id,
                    review.status.value,
                    review.model_dump_json(),
                    review.created_at,
                ),
            )

    def get_review(self, review_id: str) -> Optional[HITLReviewItem]:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM hitl_reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
        if not row:
            return None
        return HITLReviewItem.model_validate_json(row["payload"])

    def get_pending_review_for_patient(self, patient_id: str) -> Optional[HITLReviewItem]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT payload FROM hitl_reviews
                WHERE patient_id = ? AND status = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (patient_id, HITLStatus.PENDING.value),
            ).fetchone()
        if not row:
            return None
        return HITLReviewItem.model_validate_json(row["payload"])

    def list_reviews(self, status: Optional[HITLStatus] = None) -> list[HITLReviewItem]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT payload FROM hitl_reviews WHERE status = ? ORDER BY created_at DESC",
                    (status.value,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload FROM hitl_reviews ORDER BY created_at DESC"
                ).fetchall()
        return [HITLReviewItem.model_validate_json(r["payload"]) for r in rows]

    # --- Audit Log ---
    def add_audit(self, entry: AuditEntry) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO audit_log (entry_id, patient_id, timestamp, payload)
                VALUES (?, ?, ?, ?)
                """,
                (entry.entry_id, entry.patient_id, entry.timestamp, entry.model_dump_json()),
            )

    def list_audit(self, patient_id: Optional[str] = None, limit: int = 100) -> list[AuditEntry]:
        with self._lock:
            if patient_id:
                rows = self._conn.execute(
                    """
                    SELECT payload FROM audit_log
                    WHERE patient_id = ?
                    ORDER BY timestamp DESC LIMIT ?
                    """,
                    (patient_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload FROM audit_log ORDER BY timestamp DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [AuditEntry.model_validate_json(r["payload"]) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

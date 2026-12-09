"""Job advertisement and sub-positions repository."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
from typing import Sequence

from kamudan.database import get_db_connection
from kamudan.models import (
    FieldStatus,
    Job,
    JobPosition,
    SourceEvidence,
)

logger = logging.getLogger(__name__)
_PG_ACTIVE_JOBS_CACHE: dict[tuple[str, str], tuple[float, list[Job]]] = {}


def compute_semantic_hash(
    title: str,
    institution: str,
    application_end: str | None,
    positions: Sequence[JobPosition],
) -> str:
    """
    Compute a stable hash based purely on semantic job fields, ignoring
    volatile metadata like timestamps, crawl counters, or closest dates.
    """
    payload: dict[str, object] = {
        "title": title.strip(),
        "institution": institution.strip(),
        "application_end": (application_end or "").strip(),
        "positions": [
            {
                "title": p.title.strip(),
                "education_level": p.education_level,
                "kpss_type": p.kpss_type,
                "kpss_min_score": p.kpss_min_score,
                "kpss_year": p.kpss_year,
                "quota": p.quota,
                "city": p.city,
                "codes": sorted(p.qualification_codes),
                "general_conditions": (p.general_conditions or "").strip(),
            }
            for p in positions
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


JOB_META_FIELDS = (
    "title",
    "institution",
    "application_start",
    "application_end",
    "link",
    "ilan_no",
    "ilan_turu",
    "birim_adi",
    "edevlet_url",
    "apply_url",
)


@dataclass
class UpsertResult:
    """Outcome of a field-level job upsert."""

    job: Job
    status: str  # "created" | "updated" | "unchanged" | "quarantined"
    changed_fields: list[str] = field(default_factory=list)
    positions_added: int = 0
    positions_updated: int = 0
    positions_unchanged: int = 0
    positions_missing: int = 0


def _position_keys(items: Sequence[tuple[str | None, str]]) -> list[tuple[str, int]]:
    """Stable matching keys: source_position_id (or title fallback) plus occurrence index."""
    seen: dict[str, int] = {}
    keys: list[tuple[str, int]] = []
    for spid, title in items:
        base = spid if spid else "~" + (title or "")
        n = seen.get(base, 0)
        seen[base] = n + 1
        keys.append((base, n))
    return keys


def _position_payload(pos: JobPosition) -> dict[str, object]:
    """Comparable column payload of a position (as persisted)."""
    return {
        "title": pos.title,
        "education_level": pos.education_level,
        "education_condition_tree": json.dumps(pos.education_condition_tree, ensure_ascii=False)
        if pos.education_condition_tree
        else None,
        "kpss_type": pos.kpss_type,
        "kpss_min_score": pos.kpss_min_score,
        "kpss_year": pos.kpss_year,
        "quota": pos.quota,
        "city": pos.city,
        "general_conditions": pos.general_conditions,
        "field_statuses": json.dumps(pos.field_statuses, ensure_ascii=False),
        "source_evidences": json.dumps([e.to_dict() for e in pos.source_evidences], ensure_ascii=False),
        "advertisement_title": pos.advertisement_title,
        "codes": sorted(c.strip() for c in pos.qualification_codes),
    }


class JobRepository:
    """Repository handling job advertisements, sub-positions, and semantic deduplication."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

    def upsert_job(self, job: Job, positions: Sequence[JobPosition]) -> tuple[Job, bool]:
        """Backward-compatible wrapper. Returns (job, was_written_or_updated)."""
        result = self.upsert_job_detailed(job, positions)
        return result.job, result.status != "unchanged"

    def upsert_job_detailed(self, job: Job, positions: Sequence[JobPosition]) -> UpsertResult:
        """
        Field-level upsert for a job posting and its positions.
        - Job row is matched by source_job_id; never creates a second row for the same ad.
        - Changed/new metadata fields (title, institution, dates, link, ilan_no, ilan_turu,
          birim_adi, edevlet_url, apply_url) update the row even if positions are identical.
        - Blank incoming values never overwrite existing non-blank values.
        - Positions are matched by source_position_id: changed ones are updated in place,
          new ones are inserted, identical ones are left untouched.
        - Positions no longer present in the source are NOT deleted (only counted).
        - updated_at changes only when something actually changed.
        - Quarantines records if conflicting data with same id but contradictory title/institution arrives.
        """
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source_job_id, title, institution, application_start, application_end,
                       link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                       ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                FROM jobs
                WHERE source_job_id = ?
                """,
                (job.source_job_id,),
            )
            existing = cursor.fetchone()

            if existing is None:
                new_hash = compute_semantic_hash(
                    job.title, job.institution, job.application_end, positions
                )
                cursor.execute(
                    """
                    INSERT INTO jobs (
                        source_job_id, title, institution, application_start, application_end,
                        link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                        ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job.source_job_id,
                        job.title,
                        job.institution,
                        job.application_start,
                        job.application_end,
                        job.link,
                        new_hash,
                        job.raw_data,
                        1 if job.is_quarantined else 0,
                        job.quarantine_reason,
                        now,
                        now,
                        job.ilan_no,
                        job.ilan_turu,
                        job.birim_adi,
                        job.edevlet_url,
                        job.apply_url,
                    ),
                )
                job_db_id = cursor.lastrowid
                job.id = job_db_id
                job.created_at = now
                job.updated_at = now
                keys = _position_keys([(p.source_position_id, p.title) for p in positions])
                for pos in positions:
                    self._insert_position(cursor, job_db_id, pos)
                job.positions = list(positions)
                return UpsertResult(
                    job=job,
                    status="created",
                    changed_fields=[],
                    positions_added=len(keys),
                )

            existing_id = existing["id"]

            # Detect conflicting duplicate with radically different institution/title
            if (
                existing["institution"].strip().lower() != job.institution.strip().lower()
                and existing["title"].strip().lower() != job.title.strip().lower()
            ):
                reason = (
                    f"ID collision conflict for {job.source_job_id}: "
                    f"Existing '{existing['institution']} - {existing['title']}' vs "
                    f"Incoming '{job.institution} - {job.title}'"
                )
                logger.warning("Quarantining job: %s", reason)
                cursor.execute(
                    """
                    UPDATE jobs
                    SET is_quarantined = 1, quarantine_reason = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, existing_id),
                )
                job.is_quarantined = True
                job.quarantine_reason = reason
                job.id = existing_id
                return UpsertResult(job=job, status="quarantined", changed_fields=["is_quarantined"])

            # Preserve existing values if incoming ones are blank/None
            for fname in JOB_META_FIELDS:
                if not getattr(job, fname) and existing[fname]:
                    setattr(job, fname, existing[fname])

            changed_fields = [
                fname
                for fname in JOB_META_FIELDS
                if (getattr(job, fname) or None) != (existing[fname] or None)
            ]
            # Persist active/academic status transitions stored in raw_data JSON (e.g. SBB expiration or ALES filter)
            if job.raw_data and existing["raw_data"] and job.raw_data != existing["raw_data"]:
                try:
                    ex_raw = json.loads(existing["raw_data"])
                    in_raw = json.loads(job.raw_data)
                    if (
                        isinstance(ex_raw, dict)
                        and isinstance(in_raw, dict)
                        and (
                            ex_raw.get("is_active") != in_raw.get("is_active")
                            or ex_raw.get("is_academic") != in_raw.get("is_academic")
                        )
                    ):
                        changed_fields.append("is_active")
                except Exception:
                    pass
            was_quarantined = bool(existing["is_quarantined"])
            if was_quarantined:
                changed_fields.append("is_quarantined")

            # Position-level diff (matched by source_position_id)
            cursor.execute(
                """
                SELECT id, source_position_id, title, education_level, education_condition_tree,
                       kpss_type, kpss_min_score, kpss_year, quota, city, general_conditions,
                       field_statuses, source_evidences, advertisement_title
                FROM job_positions
                WHERE job_id = ?
                ORDER BY id ASC
                """,
                (existing_id,),
            )
            ex_rows = cursor.fetchall()
            ex_keys = _position_keys([(r["source_position_id"], r["title"]) for r in ex_rows])
            ex_map = dict(zip(ex_keys, ex_rows))
            in_keys = _position_keys([(p.source_position_id, p.title) for p in positions])

            added = updated = unchanged = 0
            for key, pos in zip(in_keys, positions):
                row = ex_map.get(key)
                if row is None:
                    self._insert_position(cursor, existing_id, pos)
                    added += 1
                    continue

                pos.id = row["id"]
                pos.job_id = existing_id
                new_payload = _position_payload(pos)
                cursor.execute(
                    "SELECT code FROM job_position_qualifications WHERE position_id = ?",
                    (row["id"],),
                )
                old_codes = sorted(c["code"] for c in cursor.fetchall())
                old_payload = {k: row[k] for k in new_payload if k != "codes"}
                old_payload["codes"] = old_codes
                if new_payload == old_payload:
                    unchanged += 1
                    continue

                cursor.execute(
                    """
                    UPDATE job_positions
                    SET title = ?, education_level = ?, education_condition_tree = ?, kpss_type = ?,
                        kpss_min_score = ?, kpss_year = ?, quota = ?, city = ?, general_conditions = ?,
                        field_statuses = ?, source_evidences = ?, advertisement_title = ?
                    WHERE id = ?
                    """,
                    (
                        new_payload["title"],
                        new_payload["education_level"],
                        new_payload["education_condition_tree"],
                        new_payload["kpss_type"],
                        new_payload["kpss_min_score"],
                        new_payload["kpss_year"],
                        new_payload["quota"],
                        new_payload["city"],
                        new_payload["general_conditions"],
                        new_payload["field_statuses"],
                        new_payload["source_evidences"],
                        new_payload["advertisement_title"],
                        row["id"],
                    ),
                )
                cursor.execute(
                    "DELETE FROM job_position_qualifications WHERE position_id = ?",
                    (row["id"],),
                )
                for code in new_payload["codes"]:
                    cursor.execute(
                        "INSERT INTO job_position_qualifications (position_id, code) VALUES (?, ?)",
                        (row["id"], code),
                    )
                updated += 1

            missing = len(set(ex_keys) - set(in_keys))
            positions_changed = added > 0 or updated > 0
            if positions_changed:
                changed_fields.append("pozisyonlar")

            job.id = existing_id
            job.created_at = existing["created_at"]
            job.positions = list(positions)

            if not changed_fields:
                job.updated_at = existing["updated_at"]
                return UpsertResult(
                    job=job,
                    status="unchanged",
                    changed_fields=[],
                    positions_unchanged=unchanged,
                    positions_missing=missing,
                )

            new_hash = compute_semantic_hash(
                job.title, job.institution, job.application_end, positions
            )
            cursor.execute(
                """
                UPDATE jobs
                SET title = ?, institution = ?, application_start = ?, application_end = ?,
                    link = ?, source_hash = ?, raw_data = ?, is_quarantined = ?,
                    quarantine_reason = ?, updated_at = ?,
                    ilan_no = ?, ilan_turu = ?, birim_adi = ?, edevlet_url = ?, apply_url = ?
                WHERE id = ?
                """,
                (
                    job.title,
                    job.institution,
                    job.application_start,
                    job.application_end,
                    job.link,
                    new_hash,
                    job.raw_data,
                    1 if job.is_quarantined else 0,
                    job.quarantine_reason,
                    now,
                    job.ilan_no,
                    job.ilan_turu,
                    job.birim_adi,
                    job.edevlet_url,
                    job.apply_url,
                    existing_id,
                ),
            )
            # Record significant job change events (deadline extension / quota change) for notifications
            try:
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='job_change_events'"
                )
                if cursor.fetchone():
                    old_end = (existing["application_end"] or "").strip()
                    new_end = (job.application_end or "").strip()
                    if old_end and new_end and old_end != new_end:
                        cursor.execute(
                            """
                            INSERT INTO job_change_events (source_job_id, change_type, old_value, new_value, detected_at)
                            VALUES (?, 'deadline_changed', ?, ?, ?)
                            """,
                            (job.source_job_id, old_end, new_end, now),
                        )
                    old_total_quota = sum(int(r["quota"]) for r in ex_rows if r["quota"] is not None)
                    new_total_quota = sum(int(p.quota) for p in positions if p.quota is not None)
                    if old_total_quota > 0 and new_total_quota > 0 and old_total_quota != new_total_quota:
                        cursor.execute(
                            """
                            INSERT INTO job_change_events (source_job_id, change_type, old_value, new_value, detected_at)
                            VALUES (?, 'quota_changed', ?, ?, ?)
                            """,
                            (job.source_job_id, str(old_total_quota), str(new_total_quota), now),
                        )
            except Exception as exc:
                logger.debug("İş değişiklik olayı kaydedilemedi: %s", type(exc).__name__)

            job.updated_at = now
            return UpsertResult(
                job=job,
                status="updated",
                changed_fields=changed_fields,
                positions_added=added,
                positions_updated=updated,
                positions_unchanged=unchanged,
                positions_missing=missing,
            )

    @staticmethod
    def _insert_position(cursor: sqlite3.Cursor, job_db_id: int, pos: JobPosition) -> None:
        payload = _position_payload(pos)
        cursor.execute(
            """
            INSERT INTO job_positions (
                job_id, source_position_id, title, education_level,
                education_condition_tree, kpss_type, kpss_min_score,
                kpss_year, quota, city, general_conditions, field_statuses, source_evidences,
                advertisement_title
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_db_id,
                pos.source_position_id,
                payload["title"],
                payload["education_level"],
                payload["education_condition_tree"],
                payload["kpss_type"],
                payload["kpss_min_score"],
                payload["kpss_year"],
                payload["quota"],
                payload["city"],
                payload["general_conditions"],
                payload["field_statuses"],
                payload["source_evidences"],
                payload["advertisement_title"],
            ),
        )
        pos_id = cursor.lastrowid
        pos.id = pos_id
        pos.job_id = job_db_id
        for code in payload["codes"]:
            cursor.execute(
                "INSERT INTO job_position_qualifications (position_id, code) VALUES (?, ?)",
                (pos_id, code),
            )

    def get_job_by_source_id(self, source_job_id: str) -> Job | None:
        """Fetch complete job and sub-positions by source ID."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source_job_id, title, institution, application_start, application_end,
                       link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                       ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                FROM jobs
                WHERE source_job_id = ?
                """,
                (source_job_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._fetch_job_with_positions(cursor, row)

    def get_job_by_id(self, job_id: int) -> Job | None:
        """Fetch complete job and sub-positions by internal database ID."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source_job_id, title, institution, application_start, application_end,
                       link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                       ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                FROM jobs
                WHERE id = ?
                """,
                (job_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return self._fetch_job_with_positions(cursor, row)

    @staticmethod
    def _is_raw_data_inactive(raw_data: str | None) -> bool:
        if not raw_data:
            return False
        try:
            payload = json.loads(raw_data)
            if isinstance(payload, dict) and (
                payload.get("is_active") is False or payload.get("is_archive") is True
            ):
                return True
        except (json.JSONDecodeError, TypeError):
            return False
        return False

    def list_active_jobs(self, limit: int | None = 50, offset: int = 0) -> list[Job]:
        """
        List active jobs sorted by closest application_end ascending.
        Excludes quarantined, expired (exact TRT UTC+3 deadline), archived, and explicitly deactivated jobs.
        """
        import os
        import time
        from kamudan.config import KAMUDAN_DB
        from kamudan.time_utils import is_deadline_expired, now_tr

        today_iso = now_tr().date().isoformat()
        db_url = os.getenv("DATABASE_URL", "").strip()
        use_pg_cache = bool(
            db_url and (self.db_path is None or self.db_path == KAMUDAN_DB) and limit is None and offset == 0
        )
        if use_pg_cache:
            cached = _PG_ACTIVE_JOBS_CACHE.get((db_url, today_iso))
            if cached and (time.monotonic() - cached[0]) < 60.0:
                return cached[1]

        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source_job_id, title, institution, application_start, application_end,
                       link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                       ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                FROM jobs
                WHERE is_quarantined = 0
                  AND (application_end IS NULL OR application_end >= ?)
                ORDER BY (application_end IS NULL) ASC, application_end ASC
                """,
                (today_iso,),
            )
            active_rows = [
                r
                for r in cursor.fetchall()
                if not self._is_raw_data_inactive(r["raw_data"])
                and not is_deadline_expired(r["application_end"])
            ]
            sliced = active_rows[offset : offset + limit] if limit is not None else active_rows[offset:]
            if not sliced:
                result: list[Job] = []
            else:
                prefetch = self._prefetch_positions(cursor, [r["id"] for r in sliced])
                result = [self._fetch_job_with_positions(cursor, r, prefetch) for r in sliced]
            if use_pg_cache:
                _PG_ACTIVE_JOBS_CACHE[(db_url, today_iso)] = (time.monotonic(), result)
            return result

    def list_all_jobs(self, include_quarantined: bool = False) -> list[Job]:
        """List all jobs in database."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            if include_quarantined:
                cursor.execute(
                    """
                    SELECT id, source_job_id, title, institution, application_start, application_end,
                           link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                           ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                    FROM jobs
                    ORDER BY id DESC
                    """
                )
            else:
                cursor.execute(
                    """
                    SELECT id, source_job_id, title, institution, application_start, application_end,
                           link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at,
                           ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url
                    FROM jobs
                    WHERE is_quarantined = 0
                    ORDER BY id DESC
                    """
                )
            job_rows = cursor.fetchall()
            prefetch = self._prefetch_positions(cursor)
            return [self._fetch_job_with_positions(cursor, r, prefetch) for r in job_rows]

    def count_jobs(self, active_only: bool = True) -> int:
        """Count jobs in database."""
        from kamudan.time_utils import is_deadline_expired

        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            if active_only:
                cursor.execute(
                    """
                    SELECT application_end, raw_data FROM jobs
                    WHERE is_quarantined = 0
                    """
                )
                return sum(
                    1
                    for r in cursor.fetchall()
                    if not self._is_raw_data_inactive(r["raw_data"])
                    and not is_deadline_expired(r["application_end"])
                )
            else:
                cursor.execute("SELECT COUNT(*) FROM jobs")
                return cursor.fetchone()[0]

    def count_positions(self) -> int:
        """Count total job positions in database."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM job_positions")
            return cursor.fetchone()[0]


    @staticmethod
    def _prefetch_positions(
        cursor: sqlite3.Cursor, job_ids: list[int] | None = None
    ) -> tuple[dict, dict]:
        """Bulk-load positions and qualification codes (avoids N+1 round trips on remote DBs)."""
        if job_ids is not None and not job_ids:
            return {}, {}

        if job_ids is not None:
            placeholders = ", ".join(["?"] * len(job_ids))
            cursor.execute(
                f"""
                SELECT id, job_id, source_position_id, title, education_level,
                       education_condition_tree, kpss_type, kpss_min_score,
                       kpss_year, quota, city, general_conditions, field_statuses, source_evidences,
                       advertisement_title
                FROM job_positions
                WHERE job_id IN ({placeholders})
                ORDER BY id ASC
                """,
                tuple(job_ids),
            )
        else:
            cursor.execute(
                """
                SELECT id, job_id, source_position_id, title, education_level,
                       education_condition_tree, kpss_type, kpss_min_score,
                       kpss_year, quota, city, general_conditions, field_statuses, source_evidences,
                       advertisement_title
                FROM job_positions
                ORDER BY id ASC
                """
            )
        pos_map: dict = {}
        pos_ids: list[int] = []
        for r in cursor.fetchall():
            pos_map.setdefault(r["job_id"], []).append(r)
            pos_ids.append(r["id"])

        code_map: dict = {}
        if job_ids is not None:
            if not pos_ids:
                return pos_map, code_map
            p_placeholders = ", ".join(["?"] * len(pos_ids))
            cursor.execute(
                f"SELECT position_id, code FROM job_position_qualifications WHERE position_id IN ({p_placeholders})",
                tuple(pos_ids),
            )
        else:
            cursor.execute("SELECT position_id, code FROM job_position_qualifications")
        for r in cursor.fetchall():
            code_map.setdefault(r["position_id"], []).append(r["code"])
        return pos_map, code_map

    def _fetch_job_with_positions(
        self, cursor: sqlite3.Cursor, job_row: sqlite3.Row, prefetch: tuple[dict, dict] | None = None
    ) -> Job:
        job_id = job_row["id"]
        if prefetch is not None:
            pos_rows = prefetch[0].get(job_id, [])
        else:
            cursor.execute(
                """
                SELECT id, job_id, source_position_id, title, education_level,
                       education_condition_tree, kpss_type, kpss_min_score,
                       kpss_year, quota, city, general_conditions, field_statuses, source_evidences,
                       advertisement_title
                FROM job_positions
                WHERE job_id = ?
                ORDER BY id ASC
                """,
                (job_id,),
            )
            pos_rows = cursor.fetchall()
        positions: list[JobPosition] = []

        # Extract optional preview text from jobs.raw_data for backward-compatible
        # text-only clause evaluation on legacy DB rows without hardcoded job IDs.
        from kamudan.scrapers.text_parser import (
            clean_bbcode,
            has_c_clause_2x_limit_check,
            has_c_clause_education,
            is_ranking_only_kpss,
        )

        job_preview_text = ""
        raw_data_str = job_row["raw_data"]
        if raw_data_str:
            try:
                raw_meta = json.loads(raw_data_str)
                if isinstance(raw_meta, dict):
                    preview_obj = raw_meta.get("preview")
                    if isinstance(preview_obj, dict) and preview_obj.get("ilanMetni"):
                        job_preview_text = clean_bbcode(str(preview_obj["ilanMetni"]))
            except (json.JSONDecodeError, TypeError):
                job_preview_text = ""

        for p_row in pos_rows:
            p_id = p_row["id"]
            if prefetch is not None:
                codes = list(prefetch[1].get(p_id, []))
            else:
                cursor.execute(
                    "SELECT code FROM job_position_qualifications WHERE position_id = ?",
                    (p_id,),
                )
                codes = [c["code"] for c in cursor.fetchall()]

            raw_evidences = json.loads(p_row["source_evidences"] or "[]")
            evidences = [SourceEvidence.from_dict(e) for e in raw_evidences]

            fs = json.loads(p_row["field_statuses"] or "{}")
            gc_raw = p_row["general_conditions"]
            gc_effective = gc_raw
            prohibit_higher = False
            kpss_req = True
            is_ext_ref = False
            uncontrolled = []
            if gc_raw:
                try:
                    gc_dict = json.loads(gc_raw)
                    if isinstance(gc_dict, dict):
                        prohibit_higher = bool(gc_dict.get("no_higher_education", False))
                        if "kpss_required" in gc_dict:
                            kpss_req = bool(gc_dict["kpss_required"])
                        if "is_external_reference" in gc_dict:
                            is_ext_ref = bool(gc_dict["is_external_reference"])
                        if "uncontrolled_conditions" in gc_dict:
                            uncontrolled = list(gc_dict["uncontrolled_conditions"])

                        combined_text = f"{job_preview_text} {gc_dict.get('raw_cleaned_text') or ''}".strip()
                        gc_enriched = False
                        if "kpss_is_ranking_only" not in gc_dict and combined_text:
                            gc_dict["kpss_is_ranking_only"] = is_ranking_only_kpss(combined_text)
                            gc_enriched = True
                        if "has_c_clause" not in gc_dict and combined_text:
                            gc_dict["has_c_clause"] = has_c_clause_education(combined_text)
                            gc_enriched = True
                        if "has_c_clause_2x_limit" not in gc_dict and combined_text:
                            gc_dict["has_c_clause_2x_limit"] = has_c_clause_2x_limit_check(combined_text)
                            gc_enriched = True

                        if gc_enriched:
                            gc_effective = json.dumps(gc_dict, ensure_ascii=False)

                        is_ranking_only = bool(gc_dict.get("kpss_is_ranking_only", False))
                        if is_ranking_only:
                            ranking_desc = "Sıralama puanı: KPSS P3 %70 + YDS %30 (KPSS yoksa 70 sayılır)"
                            if ranking_desc not in uncontrolled:
                                uncontrolled.insert(0, ranking_desc)
                except (json.JSONDecodeError, TypeError, KeyError) as exc:
                    logger.warning("general_conditions JSON ayrıştırılamadı: %s", type(exc).__name__)

            is_unresolved = (fs.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value)

            pos = JobPosition(
                id=p_id,
                job_id=job_id,
                source_position_id=p_row["source_position_id"],
                title=p_row["title"],
                education_level=p_row["education_level"],
                education_condition_tree=json.loads(p_row["education_condition_tree"])
                if p_row["education_condition_tree"]
                else None,
                kpss_type=p_row["kpss_type"],
                kpss_min_score=p_row["kpss_min_score"],
                kpss_year=p_row["kpss_year"],
                quota=p_row["quota"],
                city=p_row["city"],
                general_conditions=gc_effective,
                field_statuses=fs,
                source_evidences=evidences,
                qualification_codes=codes,
                prohibit_higher_education=prohibit_higher,
                is_education_unresolved=is_unresolved,
                kpss_required=kpss_req,
                uncontrolled_conditions=uncontrolled,
                advertisement_title=p_row["advertisement_title"] if "advertisement_title" in p_row.keys() else None,
                is_external_reference=is_ext_ref,
            )
            positions.append(pos)

        ilan_no = job_row["ilan_no"] if "ilan_no" in job_row.keys() else None
        ilan_turu = job_row["ilan_turu"] if "ilan_turu" in job_row.keys() else None
        birim_adi = job_row["birim_adi"] if "birim_adi" in job_row.keys() else None
        edevlet_url = job_row["edevlet_url"] if "edevlet_url" in job_row.keys() else None
        apply_url = job_row["apply_url"] if "apply_url" in job_row.keys() else None

        return Job(
            id=job_row["id"],
            source_job_id=job_row["source_job_id"],
            title=job_row["title"],
            institution=job_row["institution"],
            application_start=job_row["application_start"],
            application_end=job_row["application_end"],
            link=job_row["link"],
            source_hash=job_row["source_hash"],
            raw_data=job_row["raw_data"],
            is_quarantined=bool(job_row["is_quarantined"]),
            quarantine_reason=job_row["quarantine_reason"],
            created_at=job_row["created_at"],
            updated_at=job_row["updated_at"],
            positions=positions,
            ilan_no=ilan_no,
            ilan_turu=ilan_turu,
            birim_adi=birim_adi,
            edevlet_url=edevlet_url,
            apply_url=apply_url,
        )

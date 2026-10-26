"""Job advertisement and sub-positions repository."""

from __future__ import annotations

import datetime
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


class JobRepository:
    """Repository handling job advertisements, sub-positions, and semantic deduplication."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

    def upsert_job(self, job: Job, positions: Sequence[JobPosition]) -> tuple[Job, bool]:
        """
        Idempotent and semantic upsert for job posting and its positions.
        - Detects semantic modifications via semantic hash.
        - Avoids unnecessary writes if unchanged.
        - Quarantines records if conflicting data with same id but contradictory title/institution arrives.
        - Does not overwrite existing verified values with empty values.
        Returns (job, was_written_or_updated: bool).
        """
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        new_semantic_hash = compute_semantic_hash(
            job.title, job.institution, job.application_end, positions
        )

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

            if existing:
                existing_id = existing["id"]
                existing_hash = existing["source_hash"]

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
                    return job, True

                # Preserve existing verified fields if incoming ones are blank/None
                if not job.application_start and existing["application_start"]:
                    job.application_start = existing["application_start"]
                if not job.application_end and existing["application_end"]:
                    job.application_end = existing["application_end"]
                if not job.link and existing["link"]:
                    job.link = existing["link"]
                if not job.ilan_no and ("ilan_no" in existing.keys() and existing["ilan_no"]):
                    job.ilan_no = existing["ilan_no"]
                if not job.ilan_turu and ("ilan_turu" in existing.keys() and existing["ilan_turu"]):
                    job.ilan_turu = existing["ilan_turu"]
                if not job.birim_adi and ("birim_adi" in existing.keys() and existing["birim_adi"]):
                    job.birim_adi = existing["birim_adi"]
                if not job.edevlet_url and ("edevlet_url" in existing.keys() and existing["edevlet_url"]):
                    job.edevlet_url = existing["edevlet_url"]
                if not job.apply_url and ("apply_url" in existing.keys() and existing["apply_url"]):
                    job.apply_url = existing["apply_url"]

                # Recompute semantic hash after preserving existing verified values
                new_semantic_hash = compute_semantic_hash(
                    job.title, job.institution, job.application_end, positions
                )

                # If semantically identical, skip unnecessary write
                if existing_hash == new_semantic_hash and not existing["is_quarantined"]:
                    logger.debug("Job %s unchanged semantically; skipping write.", job.source_job_id)
                    job.id = existing_id
                    job.created_at = existing["created_at"]
                    job.updated_at = existing["updated_at"]
                    job.positions = list(positions)
                    return job, False

                eff_app_start = job.application_start
                eff_app_end = job.application_end
                eff_link = job.link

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
                        eff_app_start,
                        eff_app_end,
                        eff_link,
                        new_semantic_hash,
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
                job_db_id = existing_id
                job.id = job_db_id
                job.updated_at = now
            else:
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
                        new_semantic_hash,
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

            # Replace positions atomically
            cursor.execute("DELETE FROM job_positions WHERE job_id = ?", (job_db_id,))
            for pos in positions:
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
                        pos.title,
                        pos.education_level,
                        json.dumps(pos.education_condition_tree, ensure_ascii=False)
                        if pos.education_condition_tree
                        else None,
                        pos.kpss_type,
                        pos.kpss_min_score,
                        pos.kpss_year,
                        pos.quota,
                        pos.city,
                        pos.general_conditions,
                        json.dumps(pos.field_statuses, ensure_ascii=False),
                        json.dumps([e.to_dict() for e in pos.source_evidences], ensure_ascii=False),
                        pos.advertisement_title,
                    ),
                )
                pos_id = cursor.lastrowid
                pos.id = pos_id
                pos.job_id = job_db_id

                for code in pos.qualification_codes:
                    cursor.execute(
                        """
                        INSERT INTO job_position_qualifications (position_id, code)
                        VALUES (?, ?)
                        """,
                        (pos_id, code.strip()),
                    )

            job.positions = list(positions)
            return job, True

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

    def list_active_jobs(self, limit: int = 50, offset: int = 0) -> list[Job]:
        """
        List active jobs sorted by closest application_end ascending.
        Excludes quarantined and expired jobs.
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
                WHERE is_quarantined = 0
                  AND (application_end IS NULL OR application_end >= ?)
                ORDER BY (application_end IS NULL) ASC, application_end ASC
                LIMIT ? OFFSET ?
                """,
                (now, limit, offset),
            )
            rows = cursor.fetchall()
            return [self._fetch_job_with_positions(cursor, r) for r in rows]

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
            return [self._fetch_job_with_positions(cursor, r) for r in cursor.fetchall()]

    def count_jobs(self, active_only: bool = True) -> int:
        """Count jobs in database."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            if active_only:
                cursor.execute(
                    """
                    SELECT COUNT(*) FROM jobs
                    WHERE is_quarantined = 0 AND (application_end IS NULL OR application_end >= ?)
                    """,
                    (now,),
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


    def _fetch_job_with_positions(self, cursor: sqlite3.Cursor, job_row: sqlite3.Row) -> Job:
        job_id = job_row["id"]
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

        for p_row in pos_rows:
            p_id = p_row["id"]
            cursor.execute(
                "SELECT code FROM job_position_qualifications WHERE position_id = ?",
                (p_id,),
            )
            codes = [c["code"] for c in cursor.fetchall()]

            raw_evidences = json.loads(p_row["source_evidences"] or "[]")
            evidences = [SourceEvidence.from_dict(e) for e in raw_evidences]

            fs = json.loads(p_row["field_statuses"] or "{}")
            gc_raw = p_row["general_conditions"]
            prohibit_higher = False
            kpss_req = True
            uncontrolled = []
            if gc_raw:
                try:
                    gc_dict = json.loads(gc_raw)
                    if isinstance(gc_dict, dict):
                        prohibit_higher = bool(gc_dict.get("no_higher_education", False))
                        if "kpss_required" in gc_dict:
                            kpss_req = bool(gc_dict["kpss_required"])
                        if "uncontrolled_conditions" in gc_dict:
                            uncontrolled = gc_dict["uncontrolled_conditions"]
                except Exception:
                    pass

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
                general_conditions=p_row["general_conditions"],
                field_statuses=fs,
                source_evidences=evidences,
                qualification_codes=codes,
                prohibit_higher_education=prohibit_higher,
                is_education_unresolved=is_unresolved,
                kpss_required=kpss_req,
                uncontrolled_conditions=uncontrolled,
                advertisement_title=p_row["advertisement_title"] if "advertisement_title" in p_row.keys() else None,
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

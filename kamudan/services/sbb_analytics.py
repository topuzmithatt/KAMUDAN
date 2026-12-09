"""Read-only historical analytics engine for SBB Kamu İlan advertisements (`sbb-analiz`)."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sqlite3
import statistics
from typing import Any

from kamudan.config import KAMUDAN_DB
from kamudan.models import FieldStatus
from kamudan.repositories.job_repository import JobRepository


def analyze_sbb_database(db_path: str | Path | None = None) -> dict[str, Any]:
    """Compute read-only historical & active analytics across all SBB jobs in db_path."""
    target = Path(db_path).resolve() if db_path else Path(KAMUDAN_DB).resolve()
    if not target.exists():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {target}")

    # Verify schema exists without creating or mutating DB
    repo = JobRepository(str(target))
    all_jobs = repo.list_all_jobs(include_quarantined=False)
    sbb_jobs = [j for j in all_jobs if j.source == "sbb_kamuilan" or (j.source_job_id or "").startswith("sbb:")]

    by_month: Counter[str] = Counter()
    by_institution: Counter[str] = Counter()
    by_ilan_turu: Counter[str] = Counter()
    by_edu_level: Counter[str] = Counter()
    by_kpss_type: Counter[str] = Counter()
    kpss_scores: list[float] = []

    active_jobs = 0
    passive_jobs = 0
    total_positions = 0
    unresolved_positions = 0
    external_ref_positions = 0
    scanned_jobs = 0
    metadata_only_jobs = 0

    for j in sbb_jobs:
        if j.is_active:
            active_jobs += 1
        else:
            passive_jobs += 1

        raw_meta = {}
        if j.raw_data:
            try:
                raw_meta = json.loads(j.raw_data)
            except (json.JSONDecodeError, TypeError):
                raw_meta = {}
        if raw_meta.get("metadata_only"):
            metadata_only_jobs += 1
        elif raw_meta.get("is_scanned_or_empty"):
            scanned_jobs += 1

        # Period key YYYY-MM from application_start, application_end, or archive_year
        period_src = j.application_start or j.application_end
        if period_src and len(str(period_src)) >= 7:
            by_month[str(period_src)[:7]] += 1
        elif raw_meta.get("archive_year"):
            by_month[f"{raw_meta['archive_year']}-??"] += 1
        else:
            by_month["tarihsiz"] += 1

        by_institution[(j.institution or "Belirtilmemiş").strip()] += 1
        by_ilan_turu[(j.ilan_turu or "SBB Kamu İlanı").strip()] += 1

        for p in j.positions:
            total_positions += 1
            by_edu_level[p.education_level or "belirsiz"] += 1

            if p.is_education_unresolved or p.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value:
                unresolved_positions += 1
            if p.is_external_reference:
                external_ref_positions += 1

            gc = {}
            if p.general_conditions:
                try:
                    gc = json.loads(p.general_conditions)
                except (json.JSONDecodeError, TypeError):
                    gc = {}
            k_types = gc.get("kpss_types") or ([p.kpss_type] if p.kpss_type else [])
            for kt in k_types:
                if kt:
                    by_kpss_type[str(kt).upper()] += 1
            if p.kpss_min_score is not None:
                kpss_scores.append(float(p.kpss_min_score))

    kpss_stats = {
        "count": len(kpss_scores),
        "min": round(min(kpss_scores), 2) if kpss_scores else None,
        "avg": round(statistics.mean(kpss_scores), 2) if kpss_scores else None,
        "max": round(max(kpss_scores), 2) if kpss_scores else None,
    }

    return {
        "db_path": str(target),
        "total_sbb_jobs": len(sbb_jobs),
        "active_jobs": active_jobs,
        "passive_jobs": passive_jobs,
        "total_positions": total_positions,
        "scanned_jobs": scanned_jobs,
        "metadata_only_jobs": metadata_only_jobs,
        "unresolved_positions": unresolved_positions,
        "external_ref_positions": external_ref_positions,
        "unresolved_ratio": round((unresolved_positions / total_positions) * 100, 1) if total_positions else 0.0,
        "external_ref_ratio": round((external_ref_positions / total_positions) * 100, 1) if total_positions else 0.0,
        "by_month": dict(sorted(by_month.items())),
        "top_institutions": by_institution.most_common(10),
        "by_ilan_turu": dict(by_ilan_turu.most_common()),
        "by_edu_level": dict(by_edu_level.most_common()),
        "by_kpss_type": dict(by_kpss_type.most_common(12)),
        "kpss_score_stats": kpss_stats,
    }


def format_sbb_analysis_report(summary: dict[str, Any]) -> str:
    """Format SBB analysis dictionary as a concise, human-readable CLI report."""
    lines = [
        "=== SBB KAMU İLAN ANALİZ RAPORU ===",
        f"Veritabanı: {summary['db_path']}",
        f"Toplam SBB İlan: {summary['total_sbb_jobs']} (Aktif: {summary['active_jobs']}, Pasif/Arşiv: {summary['passive_jobs']})",
        f"Toplam Pozisyon: {summary['total_positions']} | Taranmış/Boş PDF: {summary['scanned_jobs']} | "
        f"Yalnızca Metadata: {summary['metadata_only_jobs']}",
        f"UNRESOLVED Oranı: {summary['unresolved_positions']}/{summary['total_positions']} (%{summary['unresolved_ratio']}) | "
        f"Dış Atıf Oranı: {summary['external_ref_positions']}/{summary['total_positions']} (%{summary['external_ref_ratio']})",
    ]

    if summary["by_month"]:
        lines.append("\n-- Yıl / Ay Yoğunluğu --")
        for ym, cnt in summary["by_month"].items():
            lines.append(f"  {ym}: {cnt}")

    if summary["top_institutions"]:
        lines.append("\n-- En Çok İlan Açan Kurumlar (İlk 10) --")
        for inst, cnt in summary["top_institutions"]:
            lines.append(f"  {cnt:3d} | {inst}")

    if summary["by_ilan_turu"]:
        lines.append("\n-- İlan Türü Dağılımı --")
        for t, cnt in summary["by_ilan_turu"].items():
            lines.append(f"  {t}: {cnt}")

    if summary["by_edu_level"]:
        lines.append("\n-- Eğitim Düzeyi Dağılımı --")
        for lvl, cnt in summary["by_edu_level"].items():
            lines.append(f"  {lvl}: {cnt}")

    ks = summary["kpss_score_stats"]
    lines.append("\n-- KPSS İstatistikleri --")
    if ks["count"]:
        lines.append(f"  Taban Puan (n={ks['count']}): min={ks['min']} | ort={ks['avg']} | maks={ks['max']}")
    else:
        lines.append("  Taban Puan: kayıt yok")
    if summary["by_kpss_type"]:
        types_str = ", ".join(f"{k}:{v}" for k, v in summary["by_kpss_type"].items())
        lines.append(f"  Puan Türleri: {types_str}")

    return "\n".join(lines)

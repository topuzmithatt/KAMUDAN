"""Read-only historical & seasonal analytics engine for SBB Kamu İlan & institution history."""

from __future__ import annotations

from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import statistics
import time
from typing import Any

from kamudan.config import KAMUDAN_DB
from kamudan.models import FieldStatus, Job
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import normalize_tr

_PG_ALL_JOBS_CACHE: dict[str, tuple[float, list[Job]]] = {}


def _uses_remote_pg(target: Path) -> bool:
    return bool(os.getenv("DATABASE_URL", "").strip() and target == Path(KAMUDAN_DB).resolve())


def _load_all_jobs_for_analytics(target: Path) -> list[Job]:
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url and target == Path(KAMUDAN_DB).resolve():
        cached = _PG_ALL_JOBS_CACHE.get(db_url)
        if cached and (time.monotonic() - cached[0]) < 300.0:
            return cached[1]
        jobs = JobRepository(str(target)).list_all_jobs(include_quarantined=False)
        _PG_ALL_JOBS_CACHE[db_url] = (time.monotonic(), jobs)
        return jobs
    return JobRepository(str(target)).list_all_jobs(include_quarantined=False)

TR_MONTH_NAMES: dict[int, str] = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

INSTITUTION_ALIASES: dict[str, tuple[str, ...]] = {
    "tcdd": ("devlet demiryolları", "tcdd"),
    "sgk": ("sosyal güvenlik kurumu", "sgk"),
    "gib": ("gelir idaresi başkanlığı", "gib"),
    "meb": ("milli eğitim bakanlığı", "millî eğitim bakanlığı"),
    "dsi": ("devlet su işleri", "dsi"),
    "ogm": ("orman genel müdürlüğü",),
    "kgm": ("karayolları genel müdürlüğü",),
    "egm": ("emniyet genel müdürlüğü",),
    "iski": ("istanbul su ve kanalizasyon", "iski"),
    "tubitak": ("bilimsel ve teknolojik araştırma kurumu", "tübitak"),
    "yokak": ("yükseköğretim kalite kurulu", "yökak"),
    "tpao": ("türkiye petrolleri", "tpao"),
    "dhmi": ("devlet hava meydanları", "dhmi"),
    "mke": ("makine ve kimya endüstrisi", "mke"),
    "hsk": ("hakimler ve savcılar kurulu", "hâkimler ve savcılar kurulu"),
    "afad": ("afet ve acil durum", "afad"),
    "tuik": ("türkiye istatistik kurumu", "tüik"),
    "btk": ("bilgi teknolojileri ve iletişim", "btk"),
    "rtuk": ("radyo ve televizyon üst kurulu", "rtük"),
    "epdk": ("enerji piyasası düzenleme", "epdk"),
    "spk": ("sermaye piyasası kurulu", "spk"),
    "bddk": ("bankacılık düzenleme ve denetleme", "bddk"),
    "msb": ("milli savunma bakanlığı", "millî savunma bakanlığı"),
    "ttk": ("türkiye taşkömürü", "ttk"),
    "tki": ("türkiye kömür işletmeleri", "tki"),
    "eti maden": ("eti maden",),
}

_ASCII_TR_MAP = str.maketrans(
    "çğıöşüâîû",
    "cgiosuaiu",
)


def _fold_ascii_tr(text: str) -> str:
    return normalize_tr(text).translate(_ASCII_TR_MAP)


def _matches_institution_query(institution_name: str, query: str) -> bool:
    """Match institution name against Turkish query or known public agency abbreviation."""
    norm_q = normalize_tr(query)
    if not norm_q:
        return False
    inst_n = normalize_tr(institution_name or "")
    inst_ascii = _fold_ascii_tr(institution_name or "")
    q_ascii = _fold_ascii_tr(query)

    candidates = [norm_q]
    if q_ascii in INSTITUTION_ALIASES:
        candidates.extend(normalize_tr(alias) for alias in INSTITUTION_ALIASES[q_ascii])

    for cand in candidates:
        if cand in inst_n:
            return True
        cand_ascii = _fold_ascii_tr(cand)
        if cand_ascii and cand_ascii in inst_ascii:
            return True
        tokens = [tok for tok in cand.split() if len(tok) >= 2]
        if len(tokens) >= 2 and all(tok in inst_n for tok in tokens):
            return True
    return False


def _parse_raw_meta(job: Job) -> dict[str, Any]:
    if not job.raw_data:
        return {}
    try:
        data = json.loads(job.raw_data)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _extract_year_month(job: Job, raw_meta: dict[str, Any]) -> tuple[int | None, int | None]:
    """Return (year, month) from application_start, application_end, or archive_year."""
    period_src = job.application_start or job.application_end
    if period_src and len(str(period_src)) >= 7:
        s = str(period_src)
        try:
            y = int(s[:4])
            m = int(s[5:7])
            if 2010 <= y <= 2035 and 1 <= m <= 12:
                return y, m
        except ValueError:
            pass
    ay = raw_meta.get("archive_year")
    if ay:
        try:
            return int(ay), None
        except (TypeError, ValueError):
            pass
    return None, None


def _score_summary(scores: list[float]) -> dict[str, Any]:
    if not scores:
        return {"count": 0, "min": None, "median": None, "avg": None, "max": None}
    return {
        "count": len(scores),
        "min": round(min(scores), 2),
        "median": round(statistics.median(scores), 2),
        "avg": round(statistics.mean(scores), 2),
        "max": round(max(scores), 2),
    }


def _infer_category_label(job: Job, raw_meta: dict[str, Any]) -> str:
    cat = raw_meta.get("archive_category")
    if cat:
        return str(cat)
    t_norm = normalize_tr(job.title or "")
    if any(k in t_norm for k in ("müfettiş", "uzman yardımc", "denetçi", "kontrolör", "kaymakam")):
        return "A Grubu Memur"
    if "sözleşmeli" in t_norm:
        return "4/B Sözleşmeli"
    if "işçi" in t_norm:
        return "Sürekli İşçi"
    if any(k in t_norm for k in ("memur", "zabıta", "itfaiye")):
        return "B Grubu Memur"
    return (job.ilan_turu or "Kamu İlanı").strip()


def analyze_sbb_database(
    db_path: str | Path | None = None,
    year: int | None = None,
    institution_query: str | None = None,
) -> dict[str, Any]:
    """Compute read-only historical, seasonal, and KPSS trend analytics across SBB jobs in db_path."""
    target = Path(db_path).resolve() if db_path else Path(KAMUDAN_DB).resolve()
    if not _uses_remote_pg(target) and not target.exists():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {target}")

    all_jobs = _load_all_jobs_for_analytics(target)
    sbb_jobs = [j for j in all_jobs if j.source == "sbb_kamuilan" or (j.source_job_id or "").startswith("sbb:")]
    kk_jobs_count = len(all_jobs) - len(sbb_jobs)

    norm_inst_q = normalize_tr(institution_query) if institution_query else ""

    by_year: Counter[str] = Counter()
    by_month: Counter[str] = Counter()
    seasonality_month: Counter[int] = Counter()
    by_institution: Counter[str] = Counter()
    by_ilan_turu: Counter[str] = Counter()
    by_category: Counter[str] = Counter()
    by_edu_level: Counter[str] = Counter()
    by_kpss_type: Counter[str] = Counter()
    kpss_scores_all: list[float] = []
    kpss_scores_by_type: dict[str, list[float]] = defaultdict(list)

    active_jobs = 0
    passive_jobs = 0
    total_positions = 0
    unresolved_positions = 0
    external_ref_positions = 0
    scanned_jobs = 0
    metadata_only_jobs = 0
    filtered_jobs = 0

    for j in sbb_jobs:
        raw_meta = _parse_raw_meta(j)
        yr, mo = _extract_year_month(j, raw_meta)

        if year is not None and yr != year:
            continue
        if norm_inst_q and not _matches_institution_query(j.institution or "", institution_query or ""):
            continue

        filtered_jobs += 1
        if j.is_active:
            active_jobs += 1
        else:
            passive_jobs += 1

        if raw_meta.get("metadata_only"):
            metadata_only_jobs += 1
        elif raw_meta.get("is_scanned_or_empty"):
            scanned_jobs += 1

        if yr is not None:
            by_year[str(yr)] += 1
        if yr is not None and mo is not None:
            by_month[f"{yr:04d}-{mo:02d}"] += 1
            seasonality_month[mo] += 1
        elif yr is not None:
            by_month[f"{yr:04d}-??"] += 1
        else:
            by_month["tarihsiz"] += 1

        by_institution[(j.institution or "Belirtilmemiş").strip()] += 1
        by_ilan_turu[(j.ilan_turu or "SBB Kamu İlanı").strip()] += 1
        by_category[_infer_category_label(j, raw_meta)] += 1

        for p in j.positions:
            total_positions += 1
            by_edu_level[p.education_level or "belirsiz"] += 1

            if p.is_education_unresolved or p.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value:
                unresolved_positions += 1
            if p.is_external_reference:
                external_ref_positions += 1

            gc: dict[str, Any] = {}
            if p.general_conditions:
                try:
                    gc = json.loads(p.general_conditions)
                except (json.JSONDecodeError, TypeError):
                    gc = {}
            k_types = gc.get("kpss_types") or ([p.kpss_type] if p.kpss_type else [])
            for kt in k_types:
                if kt:
                    kt_u = str(kt).upper()
                    by_kpss_type[kt_u] += 1
                    if p.kpss_min_score is not None:
                        kpss_scores_by_type[kt_u].append(float(p.kpss_min_score))
            if p.kpss_min_score is not None:
                kpss_scores_all.append(float(p.kpss_min_score))

    seasonality_named = {
        TR_MONTH_NAMES[m]: seasonality_month[m]
        for m in range(1, 13)
        if seasonality_month[m] > 0
    }
    peak_months = [
        (TR_MONTH_NAMES[m], cnt)
        for m, cnt in seasonality_month.most_common(3)
    ]

    kpss_by_type_stats = {
        kt: _score_summary(vals)
        for kt, vals in sorted(kpss_scores_by_type.items(), key=lambda kv: len(kv[1]), reverse=True)[:8]
    }

    return {
        "db_path": str(target),
        "filter_year": year,
        "filter_institution": institution_query,
        "kk_total_jobs": kk_jobs_count,
        "total_sbb_jobs": filtered_jobs,
        "active_jobs": active_jobs,
        "passive_jobs": passive_jobs,
        "total_positions": total_positions,
        "scanned_jobs": scanned_jobs,
        "metadata_only_jobs": metadata_only_jobs,
        "unresolved_positions": unresolved_positions,
        "external_ref_positions": external_ref_positions,
        "unresolved_ratio": round((unresolved_positions / total_positions) * 100, 1) if total_positions else 0.0,
        "external_ref_ratio": round((external_ref_positions / total_positions) * 100, 1) if total_positions else 0.0,
        "by_year": dict(sorted(by_year.items())),
        "by_month": dict(sorted(by_month.items())),
        "seasonality_by_month": seasonality_named,
        "peak_months": peak_months,
        "top_institutions": by_institution.most_common(10),
        "by_ilan_turu": dict(by_ilan_turu.most_common()),
        "by_category": dict(by_category.most_common()),
        "by_edu_level": dict(by_edu_level.most_common()),
        "by_kpss_type": dict(by_kpss_type.most_common(12)),
        "kpss_score_stats": _score_summary(kpss_scores_all),
        "kpss_by_type_stats": kpss_by_type_stats,
    }


def get_institution_history(
    kurum_adi: str,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Build a read-only historical & active profile for a given institution across BOTH
    Kariyer Kapısı and SBB (active + archive) records.
    """
    target = Path(db_path).resolve() if db_path else Path(KAMUDAN_DB).resolve()
    if not _uses_remote_pg(target) and not target.exists():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {target}")

    query = (kurum_adi or "").strip()
    norm_q = normalize_tr(query)
    if not norm_q:
        return {"query": query, "found": False, "total_jobs": 0}

    all_jobs = _load_all_jobs_for_analytics(target)

    matched: list[Job] = []
    for j in all_jobs:
        if _matches_institution_query(j.institution or "", query):
            matched.append(j)

    if not matched:
        return {"query": query, "found": False, "total_jobs": 0}

    canonical_names: Counter[str] = Counter()
    active_list: list[dict[str, Any]] = []
    archive_items: list[dict[str, Any]] = []
    by_year: Counter[str] = Counter()
    by_month_cal: Counter[int] = Counter()
    by_category: Counter[str] = Counter()
    kpss_scores: list[float] = []
    kpss_types: Counter[str] = Counter()

    for j in matched:
        inst_clean = (j.institution or "").strip()
        canonical_names[inst_clean] += 1
        raw_meta = _parse_raw_meta(j)
        yr, mo = _extract_year_month(j, raw_meta)
        cat = _infer_category_label(j, raw_meta)

        if yr is not None:
            by_year[str(yr)] += 1
        if mo is not None:
            by_month_cal[mo] += 1
        by_category[cat] += 1

        for p in j.positions:
            if p.kpss_min_score is not None:
                kpss_scores.append(float(p.kpss_min_score))
            if p.kpss_type:
                kpss_types[p.kpss_type.upper()] += 1

        if j.is_active:
            from kamudan.handlers.ilanlar_handler import get_upcoming_start_info

            upcoming = get_upcoming_start_info(j.application_start)
            active_list.append(
                {
                    "job_id": j.id,
                    "title": j.title,
                    "institution": inst_clean,
                    "deadline": str(j.application_end or "")[:10] or "Belirtilmemiş",
                    "positions_count": len(j.positions),
                    "source": j.source,
                    "url": j.source_url or j.link or "",
                    "is_upcoming": upcoming is not None,
                    "start_badge_text": upcoming["badge_text"] if upcoming else "",
                    "start_detail_text": upcoming["detail_text"] if upcoming else "",
                }
            )
        else:
            archive_items.append(
                {
                    "title": j.title,
                    "date": str(j.application_start or j.application_end or "")[:10] or str(yr or ""),
                    "category": cat,
                }
            )

    archive_items.sort(key=lambda x: x["date"], reverse=True)
    peak_months = [(TR_MONTH_NAMES[m], cnt) for m, cnt in by_month_cal.most_common(4)]

    return {
        "query": query,
        "found": True,
        "canonical_names": [name for name, _ in canonical_names.most_common(5)],
        "total_jobs": len(matched),
        "active_count": len(active_list),
        "archive_count": len(archive_items),
        "active_jobs": active_list[:8],
        "recent_archive": archive_items[:6],
        "by_year": dict(sorted(by_year.items())),
        "peak_months": peak_months,
        "by_category": dict(by_category.most_common(6)),
        "kpss_score_stats": _score_summary(kpss_scores),
        "kpss_types": dict(kpss_types.most_common(6)),
    }


def format_sbb_analysis_report(summary: dict[str, Any]) -> str:
    """Format SBB analysis dictionary as a concise, human-readable CLI report."""
    header = "=== SBB KAMU İLAN ANALİZ RAPORU ==="
    if summary.get("filter_year"):
        header += f" (Yıl: {summary['filter_year']})"
    if summary.get("filter_institution"):
        header += f" (Kurum: {summary['filter_institution']})"

    lines = [
        header,
        f"Veritabanı: {summary['db_path']}",
        f"Toplam SBB İlan: {summary['total_sbb_jobs']} (Aktif: {summary['active_jobs']}, Pasif/Arşiv: {summary['passive_jobs']})",
        f"Toplam Pozisyon: {summary['total_positions']} | Taranmış/Boş PDF: {summary['scanned_jobs']} | "
        f"Yalnızca Metadata: {summary['metadata_only_jobs']}",
        f"UNRESOLVED Oranı: {summary['unresolved_positions']}/{summary['total_positions']} (%{summary['unresolved_ratio']}) | "
        f"Dış Atıf Oranı: {summary['external_ref_positions']}/{summary['total_positions']} (%{summary['external_ref_ratio']})",
    ]

    if summary.get("by_year"):
        lines.append("\n-- Yıllık Dağılım --")
        lines.append("  " + " | ".join(f"{y}: {c}" for y, c in summary["by_year"].items()))

    if summary.get("seasonality_by_month"):
        lines.append("\n-- Aylık Mevsimsellik --")
        lines.append("  " + ", ".join(f"{m}: {c}" for m, c in summary["seasonality_by_month"].items()))
        if summary.get("peak_months"):
            peaks = ", ".join(f"{m} ({c})" for m, c in summary["peak_months"])
            lines.append(f"  En Yoğun Aylar: {peaks}")

    if summary.get("by_month") and len(summary["by_month"]) <= 18:
        lines.append("\n-- Yıl / Ay Yoğunluğu --")
        for ym, cnt in summary["by_month"].items():
            lines.append(f"  {ym}: {cnt}")

    if summary.get("top_institutions"):
        lines.append("\n-- En Çok İlan Açan Kurumlar (İlk 10) --")
        for inst, cnt in summary["top_institutions"]:
            lines.append(f"  {cnt:3d} | {inst}")

    if summary.get("by_category"):
        lines.append("\n-- Kategori / Tür Dağılımı --")
        for cat, cnt in summary["by_category"].items():
            lines.append(f"  {cat}: {cnt}")

    if summary.get("by_edu_level"):
        lines.append("\n-- Eğitim Düzeyi Dağılımı --")
        for lvl, cnt in summary["by_edu_level"].items():
            lines.append(f"  {lvl}: {cnt}")

    ks = summary["kpss_score_stats"]
    lines.append("\n-- KPSS İstatistikleri --")
    if ks["count"]:
        lines.append(
            f"  Taban Puan (n={ks['count']}): min={ks['min']} | medyan={ks['median']} | ort={ks['avg']} | maks={ks['max']}"
        )
    else:
        lines.append("  Taban Puan: kayıt yok")
    if summary.get("kpss_by_type_stats"):
        for kt, st in summary["kpss_by_type_stats"].items():
            lines.append(
                f"  {kt} (n={st['count']}): min={st['min']} | medyan={st['median']} | ort={st['avg']} | maks={st['max']}"
            )
    elif summary.get("by_kpss_type"):
        types_str = ", ".join(f"{k}:{v}" for k, v in summary["by_kpss_type"].items())
        lines.append(f"  Puan Türleri: {types_str}")

    return "\n".join(lines)


def format_telegram_analysis_message(summary: dict[str, Any]) -> str:
    """Format compact, readable Telegram message for `/analiz`."""
    yr_tag = f" ({summary['filter_year']})" if summary.get("filter_year") else ""
    lines = [
        f"📊 KAMU İLAN ANALİZİ{yr_tag}",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"• SBB Aktif İlan: {summary['active_jobs']} | Arşiv (Pasif): {summary['passive_jobs']}",
        f"• Kariyer Kapısı Kayıt: {summary.get('kk_total_jobs', 0)} | Toplam SBB Pozisyon: {summary['total_positions']}",
    ]

    if summary.get("by_year"):
        yr_line = " · ".join(f"{y}: {c}" for y, c in summary["by_year"].items())
        lines.append(f"\n📅 Yıllık Arşiv & Aktif Dağılım:\n{yr_line}")

    if summary.get("peak_months"):
        peaks = ", ".join(f"{m} ({c})" for m, c in summary["peak_months"])
        lines.append(f"\n🔥 En Yoğun Alım Ayları:\n{peaks}")

    if summary.get("by_category"):
        cats = " · ".join(f"{k}: {v}" for k, v in list(summary["by_category"].items())[:5])
        lines.append(f"\n📂 İlan Türleri:\n{cats}")

    if summary.get("top_institutions"):
        lines.append("\n🏛 En Çok İlan Açan Kurumlar:")
        for idx, (inst, cnt) in enumerate(summary["top_institutions"][:6], 1):
            lines.append(f"  {idx}. {inst[:42]} ({cnt})")

    ks = summary["kpss_score_stats"]
    if ks["count"]:
        lines.append(
            f"\n🎯 KPSS Taban Puan Özeti (n={ks['count']}):\n"
            f"  Min: {ks['min']} | Medyan: {ks['median']} | Ort: {ks['avg']} | Maks: {ks['max']}"
        )
        for kt in ("P3", "P93", "P94", "P48"):
            st = (summary.get("kpss_by_type_stats") or {}).get(kt)
            if st and st["count"]:
                lines.append(f"  • {kt}: min {st['min']} / medyan {st['median']} / maks {st['max']} (n={st['count']})")

    lines.append("\n💡 Bir kurumun geçmiş alım takvimi için: /kurum <kurum adı>")
    return "\n".join(lines)[:3900]


def format_institution_history_report(history: dict[str, Any], telegram: bool = False) -> str:
    """Format institution history profile for CLI or Telegram `/kurum <ad>`."""
    if not history.get("found"):
        return (
            f"🔍 '{history.get('query', '')}' ile eşleşen kurum kaydı bulunamadı.\n"
            "Daha kısa bir anahtar kelime deneyebilirsiniz (ör. /kurum hazine, /kurum sağlık, /kurum tarım)."
        )

    title_name = history["canonical_names"][0] if history.get("canonical_names") else history["query"]
    lines = [
        f"🏛 KURUM GEÇMİŞİ VE AKTİF İLANLAR: {title_name}",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"• Toplam Kayıt: {history['total_jobs']} (🟢 Aktif: {history['active_count']} | 📚 Geçmiş Arşiv: {history['archive_count']})",
    ]

    if history.get("peak_months"):
        peaks = ", ".join(f"{m} ({c})" for m, c in history["peak_months"])
        lines.append(f"• Genellikle İlan Açtığı Aylar: {peaks}")

    if history.get("by_year"):
        yr_str = " · ".join(f"{y}: {c}" for y, c in history["by_year"].items())
        lines.append(f"• Yıllara Göre İlan Sayısı: {yr_str}")

    if history.get("by_category"):
        cat_str = " · ".join(f"{k}: {v}" for k, v in history["by_category"].items())
        lines.append(f"• Alım Türleri: {cat_str}")

    ks = history.get("kpss_score_stats") or {}
    if ks.get("count"):
        kt_str = ", ".join(f"{k}:{v}" for k, v in (history.get("kpss_types") or {}).items())
        lines.append(
            f"• KPSS Taban Puanı (n={ks['count']}): min {ks['min']} | medyan {ks['median']} | maks {ks['max']}"
            + (f" ({kt_str})" if kt_str else "")
        )

    if history.get("active_jobs"):
        lines.append("\n🟢 Şu An Aktif İlanlar:")
        for aj in history["active_jobs"][:5]:
            url_part = f" — {aj['url']}" if aj.get("url") and not telegram else ""
            start_part = (
                f"⏳ {aj['start_badge_text']}, "
                if aj.get("is_upcoming") and aj.get("start_badge_text")
                else ""
            )
            lines.append(
                f"  • {aj['title'][:58]} ({start_part}Son: {aj['deadline']}, {aj['positions_count']} pozisyon){url_part}"
            )

    if history.get("recent_archive"):
        lines.append("\n📚 Son Arşiv İlanları:")
        for ar in history["recent_archive"][:5]:
            lines.append(f"  • [{ar['date']}] {ar['title'][:58]} ({ar['category']})")

    return "\n".join(lines)[:3900]

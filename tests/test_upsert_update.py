"""Asama 8.4: existing job upsert (field-level update) tests, verified by reading back from SQLite."""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path

import pytest

from kamudan.cli import run_import_real
from kamudan.handlers.ilanlar_handler import format_position_card
from kamudan.matching import MatchingEngine
from kamudan.models import (
    MatchingStatus,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository

DUZCE_GUID = "9a12db48-03c8-46f2-8276-adfec8e26efa"
EDEVLET = "https://www.turkiye.gov.tr/duzce-universitesi-kariyer-kapisi-kamu-ise-alim"


@pytest.fixture
def fx() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "gercek"


def _load(path: Path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def _import(db: Path, alt: Path, liste: Path, onizleme: Path | None) -> int:
    return run_import_real(
        altilanlar_path=str(alt),
        db_path=str(db),
        liste_path=str(liste),
        onizleme_path=str(onizleme) if onizleme else None,
        ilan_guid=DUZCE_GUID,
        write=True,
    )


def _job_row(db: Path) -> sqlite3.Row:
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM jobs").fetchall()
        assert len(rows) == 1
        return rows[0]
    finally:
        conn.close()


def _counts(db: Path) -> tuple[int, int]:
    conn = sqlite3.connect(str(db))
    try:
        return (
            conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM job_positions").fetchone()[0],
        )
    finally:
        conn.close()


def test_existing_job_without_preview_gets_metadata_on_reimport(fx: Path, tmp_path: Path, capsys):
    """(a) Job stored without preview, re-imported with preview -> metadata fields filled."""
    db = tmp_path / "a.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"

    assert _import(db, alt, liste, None) == 0
    assert "[oluşturuldu]" in capsys.readouterr().out
    before = _job_row(db)
    assert before["ilan_no"] is None
    assert before["edevlet_url"] is None

    assert _import(db, alt, liste, oniz) == 0
    out = capsys.readouterr().out
    assert "[güncellendi (değişen alanlar:" in out
    assert "ilan_no" in out and "edevlet_url" in out

    after = _job_row(db)
    assert after["ilan_no"] == "ILN00002935"
    assert after["edevlet_url"] == EDEVLET
    assert after["apply_url"] is None
    assert after["ilan_turu"] == "Sözleşmeli Personel İlanları"
    assert after["birim_adi"] == "PERSONEL DAİRE BAŞKANLIĞI"
    assert after["updated_at"] != before["updated_at"]
    assert _counts(db) == (1, 18)


def test_identical_reimport_changes_nothing(fx: Path, tmp_path: Path, capsys):
    """(b) Same input twice -> 1 job, 18 positions, updated_at unchanged."""
    db = tmp_path / "b.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"

    assert _import(db, alt, liste, oniz) == 0
    first = _job_row(db)
    capsys.readouterr()

    assert _import(db, alt, liste, oniz) == 0
    out = capsys.readouterr().out
    assert "[değişiklik yok]" in out
    assert "kaynakta yok: 0" in out

    second = _job_row(db)
    assert second["updated_at"] == first["updated_at"]
    assert _counts(db) == (1, 18)

    # Position row ids must stay stable (no delete/reinsert churn)
    conn = sqlite3.connect(str(db))
    ids = [r[0] for r in conn.execute("SELECT id FROM job_positions ORDER BY id")]
    conn.close()
    assert ids == list(range(1, 19))


def test_list_end_date_change_updates_application_end(fx: Path, tmp_path: Path, capsys):
    """(c) bitTarih change in list data -> application_end updated, no duplicates."""
    db = tmp_path / "c.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"
    assert _import(db, alt, liste, oniz) == 0
    first = _job_row(db)
    assert first["application_end"] == "2026-10-28T16:00:00"
    capsys.readouterr()

    liste_data = _load(liste)
    for item in liste_data["searchIlan"]:
        if item["guid"] == DUZCE_GUID:
            item["bitTarih"] = "2026-11-05T16:00:00"
    changed_liste = tmp_path / "liste_changed.json"
    changed_liste.write_text(json.dumps(liste_data, ensure_ascii=False), encoding="utf-8")

    assert _import(db, alt, changed_liste, oniz) == 0
    out = capsys.readouterr().out
    assert "[güncellendi (değişen alanlar: application_end)" in out

    second = _job_row(db)
    assert second["application_end"] == "2026-11-05T16:00:00"
    assert second["updated_at"] != first["updated_at"]
    assert second["ilan_no"] == "ILN00002935"
    assert _counts(db) == (1, 18)


def test_position_text_change_updates_that_position_only(fx: Path, tmp_path: Path, capsys):
    """(d) One position's ilanMetni changes -> that position updated, count unchanged."""
    db = tmp_path / "d.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"
    assert _import(db, alt, liste, oniz) == 0
    capsys.readouterr()

    conn = sqlite3.connect(str(db))
    before = {r[0]: r[1] for r in conn.execute("SELECT source_position_id, general_conditions FROM job_positions")}
    first_updated = conn.execute("SELECT updated_at FROM jobs").fetchone()[0]
    conn.close()

    positions = copy.deepcopy(_load(alt))
    positions[3]["ilanMetni"] = positions[3]["ilanMetni"].replace(
        "[/size][/justify]", "\nAdayların tam zamanlı çalışmaya uygun olması gerekmektedir.\n[/size][/justify]"
    )
    assert positions[3]["ilanMetni"] != _load(alt)[3]["ilanMetni"]
    changed_alt = tmp_path / "alt_changed.json"
    changed_alt.write_text(json.dumps(positions, ensure_ascii=False), encoding="utf-8")

    assert _import(db, changed_alt, liste, oniz) == 0
    out = capsys.readouterr().out
    assert "[güncellendi (değişen alanlar: pozisyonlar)" in out
    assert "güncellendi 1" in out
    assert "değişmedi 17" in out

    assert _counts(db) == (1, 18)
    conn = sqlite3.connect(str(db))
    after = {r[0]: r[1] for r in conn.execute("SELECT source_position_id, general_conditions FROM job_positions")}
    second_updated = conn.execute("SELECT updated_at FROM jobs").fetchone()[0]
    conn.close()

    diff = [k for k in before if before[k] != after.get(k)]
    assert len(diff) == 1
    assert set(before) == set(after)
    assert second_updated != first_updated


def test_removed_positions_are_not_deleted_but_reported(fx: Path, tmp_path: Path, capsys):
    """Positions missing from source stay in DB; they are only reported as 'kaynakta yok'."""
    db = tmp_path / "e1.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"
    assert _import(db, alt, liste, oniz) == 0
    capsys.readouterr()

    fewer = _load(alt)[:16]
    reduced = tmp_path / "alt_reduced.json"
    reduced.write_text(json.dumps(fewer, ensure_ascii=False), encoding="utf-8")

    assert _import(db, reduced, liste, oniz) == 0
    out = capsys.readouterr().out
    assert "kaynakta yok: 2" in out
    assert _counts(db) == (1, 18)


def test_card_from_updated_record_shows_ilan_no_and_edevlet(fx: Path, tmp_path: Path):
    """(e) Card generated from the updated DB record shows ILN number and e-Devlet address."""
    db = tmp_path / "e.sqlite3"
    alt, liste, oniz = fx / "altilanlar_duzce.json", fx / "liste_yaniti.json", fx / "onizleme_duzce.json"
    assert _import(db, alt, liste, None) == 0
    assert _import(db, alt, liste, oniz) == 0

    job = JobRepository(str(db)).get_job_by_source_id(DUZCE_GUID)
    assert job is not None
    pos = next(p for p in job.positions if "HEMŞİRE" in p.title)

    profile = Profile(
        user_id=10,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=10, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=10, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=10, kpss_year=2026, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=10, city_name="DÜZCE")],
    )
    res = MatchingEngine().match(profile, pos)
    assert res.status == MatchingStatus.ESLESIYOR

    card = format_position_card(job, pos, res, 1)
    assert "İlan No:</b> ILN00002935" in card
    assert EDEVLET in card
    assert "Başvuru Bağlantısı" not in card

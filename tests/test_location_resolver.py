"""Tests for unified Turkey LocationResolver (81 provinces, 973 districts, 26 dev agencies, universities, public bodies)."""

from __future__ import annotations

from kamudan.matching import MatchingEngine
from kamudan.models import (
    JobPosition,
    MatchingStatus,
    Profile,
    UserCity,
    UserQualificationCode,
)
from kamudan.services.location_resolver import LocationResolver, get_location_resolver


def test_tr_locations_dataset_has_all_81_provinces_and_973_districts() -> None:
    resolver = get_location_resolver()
    assert resolver.province_count == 81
    assert resolver.district_count == 973


def test_all_regions_districts_universities_agencies_and_public_bodies() -> None:
    r = LocationResolver()

    # Diverse district municipalities across all 7 geographic regions of Turkey
    assert r.resolve_city_string("EYYÜBİYE BELEDİYE BAŞKANLIĞI") == "ŞANLIURFA"
    assert r.resolve_city_string("BERGAMA BELEDİYE BAŞKANLIĞI") == "İZMİR"
    assert r.resolve_city_string("ÇORLU BELEDİYE BAŞKANLIĞI") == "TEKİRDAĞ"
    assert r.resolve_city_string("FETHİYE BELEDİYE BAŞKANLIĞI") == "MUĞLA"
    assert r.resolve_city_string("İNEGÖL BELEDİYE BAŞKANLIĞI") == "BURSA"
    assert r.resolve_city_string("GEBZE BELEDİYE BAŞKANLIĞI") == "KOCAELİ"
    assert r.resolve_city_string("İSKENDERUN BELEDİYE BAŞKANLIĞI") == "HATAY"
    assert r.resolve_city_string("POLATLI BELEDİYE BAŞKANLIĞI") == "ANKARA"
    assert r.resolve_city_string("BAFRA BELEDİYE BAŞKANLIĞI") == "SAMSUN"
    assert r.resolve_city_string("TARSUS BELEDİYE BAŞKANLIĞI") == "MERSİN"
    assert r.resolve_city_string("LÜLEBURGAZ BELEDİYE BAŞKANLIĞI") == "KIRKLARELİ"
    assert r.resolve_city_string("KUŞADASI BELEDİYE BAŞKANLIĞI") == "AYDIN"
    assert r.resolve_city_string("ÜRGÜP BELEDİYE BAŞKANLIĞI") == "NEVŞEHİR"
    assert r.resolve_city_string("TATVAN BELEDİYE BAŞKANLIĞI") == "BİTLİS"
    assert r.resolve_city_string("MİDYAT BELEDİYE BAŞKANLIĞI") == "MARDİN"

    # Development Agencies (NUTS-2 full coverage provinces)
    assert r.resolve_provinces("KUZEY ANADOLU KALKINMA AJANSI") == ["KASTAMONU", "ÇANKIRI", "SİNOP"]
    assert r.resolve_provinces("DİCLE KALKINMA AJANSI") == ["MARDİN", "BATMAN", "ŞIRNAK", "SİİRT"]
    assert r.resolve_provinces("ZAFER KALKINMA AJANSI") == ["KÜTAHYA", "AFYONKARAHİSAR", "MANİSA", "UŞAK"]
    assert r.resolve_provinces("BEBKA") == ["BURSA", "ESKİŞEHİR", "BİLECİK"]
    assert r.resolve_provinces("DOĞU KARADENİZ KALKINMA AJANSI") == ["TRABZON", "ORDU", "GİRESUN", "RİZE", "ARTVİN", "GÜMÜŞHANE"]

    # State Universities (including non-obvious names)
    assert r.resolve_city_string("SÜLEYMAN DEMİREL ÜNİVERSİTESİ") == "ISPARTA"
    assert r.resolve_city_string("PAMUKKALE ÜNİVERSİTESİ") == "DENİZLİ"
    assert r.resolve_city_string("FIRAT ÜNİVERSİTESİ") == "ELAZIĞ"
    assert r.resolve_city_string("HİTİT ÜNİVERSİTESİ") == "ÇORUM"
    assert r.resolve_city_string("ZONGULDAK BÜLENT ECEVİT ÜNİVERSİTESİ") == "ZONGULDAK"
    assert r.resolve_city_string("AFYON KOCATEPE ÜNİVERSİTESİ") == "AFYONKARAHİSAR"
    assert r.resolve_city_string("ALANYA ALAADDİN KEYKUBAT ÜNİVERSİTESİ") == "ANTALYA"
    assert r.resolve_city_string("KARADENİZ TEKNİK ÜNİVERSİTESİ") == "TRABZON"
    assert r.resolve_city_string("ORTA DOĞU TEKNİK ÜNİVERSİTESİ") == "ANKARA"

    # Metropolitan utilities, regional bodies & central ministries/agencies
    assert r.resolve_city_string("İSTANBUL SU VE KANALİZASYON İDARESİ") == "İSTANBUL"
    assert r.resolve_city_string("ÇAY İŞLETMELERİ GENEL MÜDÜRLÜĞÜ") == "RİZE"
    assert r.resolve_city_string("TÜRKİYE TAŞKÖMÜRÜ KURUMU") == "ZONGULDAK"
    assert r.resolve_city_string("KIYI EMNİYETİ GENEL MÜDÜRLÜĞÜ") == "İSTANBUL"
    assert r.resolve_city_string("BANKACILIK DÜZENLEME VE DENETLEME KURUMU") == "İSTANBUL"
    assert r.resolve_city_string("T.C.DEVLET DEMİRYOLLARI İŞLETMESİ GENEL MÜDÜRLÜĞÜ") == "ANKARA"
    assert r.resolve_city_string("HAKİMLER VE SAVCILAR KURULU BAŞKANLIĞI") == "ANKARA"


def test_ambiguous_districts_common_words_and_nationwide_guards() -> None:
    r = LocationResolver()

    # Common-word protection: never confuse "Eti Maden" with Maden/Elazığ or "Gençlik ve Spor" with Genç/Bingöl
    assert r.resolve_city_string("ETİ MADEN İŞLETMELERİ GENEL MÜDÜRLÜĞÜ") == "ANKARA"
    assert r.resolve_city_string("GENÇLİK VE SPOR BAKANLIĞI") == "ANKARA"
    # When explicit municipal context is present, district resolves accurately!
    assert r.resolve_city_string("MADEN BELEDİYE BAŞKANLIĞI") == "ELAZIĞ"
    assert r.resolve_city_string("GENÇ BELEDİYE BAŞKANLIĞI") == "BİNGÖL"

    # Multi-province duplicate district ("Gölbaşı" exists in Ankara & Adıyaman): disambiguate via text, never guess blindly
    assert r.resolve_city_string("GÖLBAŞI BELEDİYE BAŞKANLIĞI") is None
    assert r.resolve_city_string("GÖLBAŞI BELEDİYE BAŞKANLIĞI", text="Adıyaman İli Gölbaşı İlçesi") == "ADIYAMAN"
    assert r.resolve_city_string("GÖLBAŞI BELEDİYE BAŞKANLIĞI", text="Gölbaşı / Ankara") == "ANKARA"

    # Belde municipality resolved via PDF address header
    assert r.resolve_city_string("X BELDE BELEDİYE BAŞKANLIĞI", text="Adres: Çarşı Mah. Erbaa / TOKAT") == "TOKAT"

    # Nationwide 'taşra teşkilatı' central ministry ad must NOT be restricted to ANKARA
    assert (
        r.resolve_city_string(
            "İÇİŞLERİ BAKANLIĞI",
            text="Bakanlığımız merkez ve taşra teşkilatı il müdürlükleri emrinde 81 ilde istihdam edilmek üzere",
        )
        is None
    )


def test_matching_engine_city_matches_district_and_merkez_teskilati() -> None:
    eng = MatchingEngine()

    prof_ankara = Profile(
        user_id=1,
        education_level="lisans",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=1, code="4001", source_type="general")],
        cities=[UserCity(user_id=1, city_name="ANKARA", is_all=False)],
    )
    pos_merkez = JobPosition(
        source_position_id="kk:m1",
        title="Uzman",
        city="BAKANLIK MERKEZ TEŞKİLATI",
        education_level="lisans",
        qualification_codes=["4001"],
        kpss_required=False,
    )
    assert eng.match(prof_ankara, pos_merkez).status == MatchingStatus.ESLESIYOR

    prof_urfa = Profile(
        user_id=2,
        education_level="lisans",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=2, code="4001", source_type="general")],
        cities=[UserCity(user_id=2, city_name="ŞANLIURFA", is_all=False)],
    )
    pos_eyyubiye = JobPosition(
        source_position_id="sbb:e1",
        title="Zabıta Memuru",
        city="EYYÜBİYE",
        education_level="lisans",
        qualification_codes=["4001"],
        kpss_required=False,
    )
    assert eng.match(prof_urfa, pos_eyyubiye).status == MatchingStatus.ESLESIYOR


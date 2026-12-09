"""Unified Turkey geographic location resolver (81 provinces, 973 districts, 26 dev agencies, universities, public bodies)."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

from kamudan.config import DATA_DIR
from kamudan.repositories.qualification_repository import normalize_tr

LOCATIONS_FILE = DATA_DIR / "tr_locations.json"

# District names that are also common Turkish words in institution names (require explicit local/municipal context)
_AMBIGUOUS_COMMON_WORD_DISTRICTS = frozenset(
    {
        "merkez",
        "of",
        "han",
        "çay",
        "çan",
        "tut",
        "kaş",
        "bor",
        "sur",
        "van",
        "muş",
        "genç",
        "orta",
        "maden",
        "araç",
        "pazar",
        "kale",
        "saray",
        "küre",
        "kavak",
        "aksu",
        "kemer",
        "dicle",
        "fırat",
        "toroslar",
        "akdeniz",
        "marmara",
        "karadeniz",
        "anadolu",
        "fatih",
        "yıldırım",
        "selçuk",
        "sultan",
        "gazi",
        "atatürk",
        "inönü",
        "harran",
        "pamukkale",
        "dumlupınar",
        "osmangazi",
        "altınordu",
        "efeler",
        "ipekyolu",
        "kocasinan",
        "melikgazi",
        "battalgazi",
        "şehitkamil",
        "şahinbey",
        "yakutiye",
        "palandöken",
        "aziziye",
        "tepebaşı",
        "odunpazarı",
        "ilkadıM".lower(),
        "atakum",
        "canik",
        "nilüfer",
        "yüreğir",
        "seyhan",
        "çukurova",
        "sarıçam",
        "kepez",
        "muratpaşa",
        "konyaaltı",
        "döşemealtı",
        "bağlar",
        "kayapınar",
        "yenişehir",
        "haliliye",
        "karaköprü",
        "artuklu",
        "menteşe",
        "ortahisar",
        "süleymanpaşa",
        "onikişubat",
        "dulkadiroğlu",
        "yunusemre",
        "şehzadeler",
        "merkezefendi",
        "altıeylül",
        "karesi",
        "tuşba",
        "antakya",
        "defne",
        "mezitli",
        "adapazarı",
        "serdivan",
        "erenler",
        "arifiye",
        "izmit",
        "konak",
        "bornova",
        "buca",
        "karşıyaka",
        "çankaya",
        "keçiören",
        "yenimahalle",
        "mamak",
        "etimesgut",
        "sincan",
        "altındağ",
        "kadıköy",
        "beşiktaş",
        "üsküdar",
        "şişli",
        "bakırköy",
        "beyoğlu",
    }
)

# Strictly common non-geographic Turkish words that MUST require municipal/kaymakamlık context even in institution names
_STRICT_LOCAL_CONTEXT_DISTRICTS = frozenset(
    {
        "of",
        "han",
        "çay",
        "çan",
        "tut",
        "kaş",
        "bor",
        "sur",
        "genç",
        "orta",
        "maden",
        "araç",
        "pazar",
        "kale",
        "saray",
        "küre",
        "kavak",
        "dicle",
        "akdeniz",
        "marmara",
        "çukurova",
        "selçuk",
        "harran",
        "pamukkale",
        "dumlupınar",
        "inönü",
        "osmangazi",
        "ipekyolu",
        "yıldırım",
        "fatih",
        "kemer",
        "aksu",
    }
)

_LOCAL_BODY_RE = re.compile(
    r"\b(?:belediye|belediyesi|kaymakamlığ|ilçe\s+|özel\s+idare|köylere\s+hizmet|sulama\s+birliğ|ticaret\s+odası|organize\s+sanayi)\b",
    re.IGNORECASE,
)

_NATIONWIDE_TASRA_RE = re.compile(
    r"\b(?:taşra\s+teşkilat|il\s+müdürlükler|81\s+il(?:de|imiz)?|tüm\s+iller(?:de)?|bölge\s+müdürlükler)\b",
    re.IGNORECASE,
)


def _word_boundary_match(needle_norm: str, haystack_norm: str) -> bool:
    if not needle_norm or needle_norm not in haystack_norm:
        return False
    return bool(re.search(rf"(?<![a-zçğıöşü0-9]){re.escape(needle_norm)}(?![a-zçğıöşü0-9])", haystack_norm))


class LocationResolver:
    """Resolve Turkish provinces from institution names, district names, agency names, and ad text."""

    def __init__(self, locations_file: Path | None = None) -> None:
        self.locations_file = locations_file or LOCATIONS_FILE
        data = json.loads(self.locations_file.read_text(encoding="utf-8"))

        self.province_districts: dict[str, list[str]] = data["provinces"]
        self.provinces: list[str] = sorted(self.province_districts.keys())
        # Longest-first so e.g. "afyonkarahisar" / "kahramanmaraş" match before shorter substrings
        self._provinces_by_len: list[tuple[str, str]] = sorted(
            [(normalize_tr(p), p) for p in self.provinces],
            key=lambda kv: len(kv[0]),
            reverse=True,
        )

        # district_norm -> list of canonical provinces (some district names exist in 2-3 provinces)
        dist_map: dict[str, list[str]] = {}
        for prov, dists in self.province_districts.items():
            for d in dists:
                dn = normalize_tr(d)
                if not dn or dn == "merkez":
                    continue
                if prov not in dist_map.setdefault(dn, []):
                    dist_map[dn].append(prov)
        self.district_to_provinces: dict[str, list[str]] = dist_map
        self._districts_by_len: list[tuple[str, list[str]]] = sorted(
            dist_map.items(),
            key=lambda kv: len(kv[0]),
            reverse=True,
        )

        self._dev_agencies: list[tuple[str, list[str]]] = sorted(
            [(normalize_tr(k), v) for k, v in data.get("development_agencies", {}).items()],
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
        self._universities: list[tuple[str, str]] = sorted(
            [(normalize_tr(k), v) for k, v in data.get("universities", {}).items()],
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
        self._utilities: list[tuple[str, str]] = sorted(
            [(normalize_tr(k), v) for k, v in data.get("utilities_and_local_bodies", {}).items()],
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
        self._central: list[tuple[str, str]] = sorted(
            [(normalize_tr(k), v) for k, v in data.get("central_institutions", {}).items()],
            key=lambda kv: len(kv[0]),
            reverse=True,
        )

    @property
    def province_count(self) -> int:
        return len(self.provinces)

    @property
    def district_count(self) -> int:
        return sum(len(v) for v in self.province_districts.values())

    def extract_provinces_from_city_text(self, city_text: str | None) -> list[str]:
        """
        Extract canonical Turkish province names from a position's `city` string
        (e.g. 'ANKARA, İSTANBUL', 'EYYÜBİYE', 'BAKANLIK MERKEZ TEŞKİLATI', 'ALANYA / ANTALYA').
        """
        if not city_text or not city_text.strip():
            return []
        norm = normalize_tr(city_text)
        found: list[str] = []

        # 1. Direct province mentions
        for p_norm, prov in self._provinces_by_len:
            if _word_boundary_match(p_norm, norm) and prov not in found:
                found.append(prov)

        # 2. Central HQ markers inside Kariyer Kapısı city field (e.g. "BAKANLIK MERKEZ TEŞKİLATI", "GİB (MERKEZ)")
        if re.search(r"\b(?:bakanlık\s+merkez|merkez\s+teşkilat|genel\s+müdürlük\s*\(merkez\)|başkanlığı\s*\(merkez\))\b", norm):
            if "ANKARA" not in found:
                found.append("ANKARA")

        # 3. Single-province district names if city_text contains comma/slash-separated locations
        tokens = [t.strip() for t in re.split(r"[,;/\n]+", norm) if t.strip()]
        for tok in tokens:
            # Strip trailing "ilçesi" / "belediyesi"
            tok_clean = re.sub(r"\s+(?:ilçesi|belediyesi|belediye\s+başkanlığı)$", "", tok).strip()
            if tok_clean in self.district_to_provinces:
                provs = self.district_to_provinces[tok_clean]
                if len(provs) == 1 and provs[0] not in found:
                    found.append(provs[0])

        return found

    def resolve_provinces(
        self,
        institution: str | None,
        text: str = "",
        explicit_city: str | None = None,
        allow_central_fallback: bool = True,
    ) -> list[str]:
        """
        Resolve canonical Turkish province(s) for a job/position using strict priority:
        1. Explicit city string (if resolvable)
        2. 26 Development Agencies (NUTS-2)
        3. Universities (all state/named universities)
        4. Metropolitan utilities & regional/local bodies
        5. Direct 81 province name in institution
        6. All 973 Turkish districts in institution (with multi-province disambiguation)
        7. Explicit PDF header/address patterns ('<İl> İli', '<İlçe>/<İl>', '<İl> Valiliği')
        8. Central institutions / ministries / KİTs (skipped if text indicates nationwide taşra teşkilatı)
        """
        if explicit_city:
            from_exp = self.extract_provinces_from_city_text(explicit_city)
            if from_exp:
                return from_exp

        inst_norm = normalize_tr(institution or "")
        text_head = normalize_tr((text or "")[:4000])

        if inst_norm:
            # 2. Development Agencies (check BEFORE provinces/districts so e.g. Zafer / Dicle / Kuzey Anadolu get full region)
            if "kalkınma ajans" in inst_norm or any(
                _word_boundary_match(k, inst_norm) for k, _ in self._dev_agencies if len(k) <= 6
            ):
                for key, provs in self._dev_agencies:
                    if _word_boundary_match(key, inst_norm):
                        return list(provs)

            # 3. Universities
            if "üniversite" in inst_norm or "akademi" in inst_norm or any(
                _word_boundary_match(k, inst_norm) for k in ("odtü", "itü", "ytü", "ktü", "iyte")
            ):
                for key, prov in self._universities:
                    if _word_boundary_match(key, inst_norm):
                        return [prov]

            # 4. Utilities & regional/local public bodies
            for key, prov in self._utilities:
                if _word_boundary_match(key, inst_norm):
                    return [prov]

            # 5. Direct 81 province name in institution
            for p_norm, prov in self._provinces_by_len:
                if _word_boundary_match(p_norm, inst_norm):
                    return [prov]

            # 6. All 973 districts in institution
            is_local_body = bool(_LOCAL_BODY_RE.search(inst_norm))
            for d_norm, cand_provs in self._districts_by_len:
                if d_norm in _STRICT_LOCAL_CONTEXT_DISTRICTS and not is_local_body:
                    continue
                if not _word_boundary_match(d_norm, inst_norm):
                    continue
                if len(cand_provs) == 1:
                    return [cand_provs[0]]
                # Disambiguate multi-province district (e.g. Gölbaşı -> Ankara vs Adıyaman, Edremit -> Balıkesir vs Van)
                for cp in cand_provs:
                    if _word_boundary_match(normalize_tr(cp), text_head):
                        return [cp]
                # Ambiguous without text disambiguation -> continue to PDF header check instead of guessing
                break

        # 7. Explicit PDF header/address patterns (catches belde municipalities & ambiguous districts)
        if text_head:
            for p_norm, prov in self._provinces_by_len:
                if re.search(
                    rf"(?:/\s*{re.escape(p_norm)}(?![a-zçğıöşü])|"
                    rf"(?<![a-zçğıöşü]){re.escape(p_norm)}\s+(?:ili|ilinde|valiliği|büyükşehir)\b)",
                    text_head,
                ):
                    return [prov]

        # 8. Central institutions / ministries / regulatory boards / KİTs
        if allow_central_fallback and inst_norm:
            # Do NOT restrict a nationwide 'taşra teşkilatı' ad to ANKARA when no specific cities were extracted
            is_nationwide = bool(
                text_head
                and _NATIONWIDE_TASRA_RE.search(text_head)
                and not re.search(r"\byalnızca\s+merkez\s+teşkilat", text_head)
            )
            if not is_nationwide:
                for key, prov in self._central:
                    if _word_boundary_match(key, inst_norm):
                        return [prov]
                if text_head and re.search(r"\bmerkez\s+teşkilat\w*\b", text_head):
                    return ["ANKARA"]

        return []

    def resolve_city_string(
        self,
        institution: str | None,
        text: str = "",
        explicit_city: str | None = None,
        allow_central_fallback: bool = True,
    ) -> str | None:
        """Convenience helper returning comma-separated canonical province string or None."""
        provs = self.resolve_provinces(
            institution=institution,
            text=text,
            explicit_city=explicit_city,
            allow_central_fallback=allow_central_fallback,
        )
        return ", ".join(provs) if provs else None


@lru_cache(maxsize=1)
def get_location_resolver() -> LocationResolver:
    """Return cached singleton LocationResolver loaded from data/tr_locations.json."""
    return LocationResolver()


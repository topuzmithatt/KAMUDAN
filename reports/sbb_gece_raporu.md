# SBB Kamu İlan (`kamuilan.sbb.gov.tr`) Gece Operasyonu Raporu

**Dal:** `feat/sbb-kamuilan`  
**Başlangıç Zamanı:** 2026-12-09 03:25 (+03:00)  
**Üretim DB Parmak İzi (ÖNCE):**
- Yol: `C:\Users\topuz\Desktop\kamudan\data\kamudan.sqlite3`
- Boyut (`Length`): `2785280` bayt
- Son Değiştirme (`LastWriteTime`): `9.12.2026 03:10:56`

---

## İlerleme Durumu

- [x] **Milestone 1:** Çevrimdışı önbellek (`data/raw_cache/sbb_20261209-032658/`) + `kamudan/scrapers/pdf_extractor.py`
- [ ] **Milestone 2:** `sbb_fetcher.py`, `sbb_adapter.py`, KK çakışma koruması, CLI/bot entegrasyonu, staging 7 profil doğrulaması
- [ ] **Milestone 3:** Gerçek SBB fixture'ları, `tests/test_sbb_integration.py`, tam `pytest` %100 yeşil
- [ ] **Milestone 4:** Arşiv keşfi, pasif aktarım kilidi, `sbb-analiz`, temizlik ve nihai doğrulama

---

## Milestone 1 Özeti (Çevrimdışı Önbellek + PDF Metin Çıkarıcı)

- **Seçilen PDF Kütüphanesi:** `pypdf` + HTML ayrıştırma için `beautifulsoup4` (hafif, saf Python; `pyproject.toml` ve `requirements.txt` dosyalarına eklendi).
- **Önbellek Klasörü:** `data/raw_cache/sbb_20261209-032658/` (`.gitignore` kapsamında, git'e eklenmedi).
- **Ana Sayfa Taraması (1 istek):** Toplam **146 benzersiz ilan** (`104` kapsam içi, `42` akademik kapsam dışı elendi).
- **İndirilen Çeşitli Aktif PDF Örneklemi (8/8 başarılı, 0 taranmış/boş):**

| # | Dosya | Kurum | Sayfa | Karakter | Boyut |
|---|---|---|---:|---:|---:|
| 1 | `ilan_01.pdf` | Alanya Alaaddin Keykubat Üniversitesi | 4 | 14.324 | 154 KB |
| 2 | `ilan_02.pdf` | Tarım ve Orman Bakanlığı | 3 | 10.521 | 234 KB |
| 3 | `ilan_03.pdf` | TCDD İşletmesi Genel Müdürlüğü | 4 | 9.160 | 253 KB |
| 4 | `ilan_04.pdf` | Sivas Bilim ve Teknoloji Üniversitesi | 3 | 9.544 | 119 KB |
| 5 | `ilan_05.pdf` | Kültür ve Turizm Bakanlığı | 5 | 13.191 | 358 KB |
| 6 | `ilan_06.pdf` | Karayolları Genel Müdürlüğü | 4 | 9.965 | 154 KB |
| 7 | `ilan_07.pdf` | İstanbul Üniversitesi-Cerrahpaşa | 3 | 12.407 | 145 KB |
| 8 | `ilan_08.pdf` | Ankara Kalkınma Ajansı | 8 | 17.114 | 404 KB |

- **Modül:** `kamudan/scrapers/pdf_extractor.py` (`extract_pdf_text`, `clean_extracted_pdf_text`, `< 80` karakter için `is_scanned_or_empty=True` koruması).

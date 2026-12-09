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
- [x] **Milestone 2:** `sbb_fetcher.py`, `sbb_adapter.py`, KK çakışma koruması, CLI/bot entegrasyonu, staging 7 profil doğrulaması
- [x] **Milestone 3:** Gerçek SBB fixture'ları, `tests/test_sbb_integration.py`, tam `pytest` %100 yeşil (`264/264`)
- [ ] **Milestone 4:** Arşiv keşfi, pasif aktarım kilidi, `sbb-analiz`, temizlik ve nihai doğrulama

---

## 1. SBB Aktif Portal Teknik Yapısı ve Mimari Kararlar

- **Kaynak Erişimi:** `https://kamuilan.sbb.gov.tr/` doğrudan `HTTP 200` sunucu taraflı HTML dönüyor (CAPTCHA/Cloudflare yok). `Referer: https://kamuilan.sbb.gov.tr/` başlığıyla `ilanDetay.aspx?kod=...` bağlantıları doğrudan seçilebilir metinli resmî PDF (`%PDF-1.5`) veriyor.
- **PDF & HTML Kütüphaneleri:** Hafif saf Python `pypdf` + `beautifulsoup4` (`pyproject.toml` ve `requirements.txt` güncellendi).
- **Şema Koruması:** Veritabanı şema sürümü (`v9`) **değiştirilmedi**; `Job.source`, `Job.external_id`, `Job.source_url`, `Job.is_active` ve `JobPosition.is_external_reference` alanları mevcut sütunlar + `raw_data` / `general_conditions` JSON alanları üzerinden geriye uyumlu yönetildi.
- **Kariyer Kapısı Çapraz Kaynak Çakışma Koruması:** `find_duplicate_kariyer_kapisi_job()` aynı normalize edilmiş kurum + yakın son başvuru tarihi (±2 gün) + yüksek başlık örtüşmesinde (veya aynı ilan numarasında) mevcut `kariyer_kapisi` kaydına dokunmadan SBB kaydını `skipped_duplicate_kk` olarak atlar.
- **Bot & Handler Entegrasyonu:** `extract_job_links_and_meta()` SBB ilanları için doğrudan `https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=...` linkini üretir; `evaluate_all_jobs()` `raw_data.is_active == False` olan arşiv/pasif ilanları kesin olarak aktif `/ilanlar` ve `/bildirim` dışına alır.

---

## 2. Aktif Örneklem Ayrıştırma Tablosu (`data/raw_cache/sbb_20261209-032658/`)

Ana sayfa taramasında **146 benzersiz ilan** bulundu (`104` kapsam içi, `42` akademik elendi). İndirilen 8 çeşitli aktif PDF'in staging DB (`$env:TEMP\kamudan_sbb_staging.sqlite3`) ayrıştırma sonuçları (2. çalıştırmada `yeni=0, güncellenen=0, değişmeyen=8` ile idempotency doğrulandı):

| # | Kurum | Pozisyon | Düzey | Kodlar | UNRESOLVED / Dış Atıf | KPSS Yıl / Tür / Taban | Yaş | Son Başvuru |
|---|---|---:|---|---|---|---|---|---|
| 1 | Ankara Kalkınma Ajansı | 1 | lisans | `[]` | Evet / Evet | `-` / `P3` / `80.0` | - | `2027-01-11` |
| 2 | İstanbul Ünv.-Cerrahpaşa (59 kişi) | 1 | Belirsiz (çoklu) | `[]` | Evet / Evet | `2026` / `P94, P3, P93` / `50.0` | 35 | `2026-12-22` |
| 3 | Karayolları Genel Müd. (2 Müfettiş Yrd.) | 1 | lisans | `4421, 4431, 4443` | Evet / Evet | `2025, 2026` / `P2, P48` / `80.0` | 35 | `2026-12-18` |
| 4 | Kültür ve Turizm Bak. (6 Restoratör) | 1 | onlisans | `3354, 3355` | Evet / Evet | KPSS aranmıyor | - | `2026-12-30` |
| 5 | Sivas Bilim ve Tek. Ünv. (2 Sözleşmeli) | 1 | ortaogretim | `2061` | Hayır / Hayır | `2026` / `P94` / `60.0` | 35 | `2026-12-22` |
| 6 | TCDD Genel Müd. (3 Müfettiş Yrd.) | 1 | lisans | `4419, 4421, 4431` | Evet / Evet | `2025, 2026` / `P48` / `70.0` | 35 | `2027-01-08` |
| 7 | Tarım ve Orman Bak. (24 Uzman Yrd.) | 1 | lisans | `[]` (çok branşlı) | Evet / Evet | `2025, 2026` / `P1,P3,P12,P14,P19,P24,P29,P39` / `70.0` | 35 | `2026-12-31` |
| 8 | Alanya Alaaddin Keykubat Ünv. (23 kişi) | 1 | Belirsiz (çoklu) | `[]` | Evet / Evet | tablo içi | - | `2026-12-22` |

---

## 3. 7 Profil `cli explain` Özeti (Staging DB — 8 SBB İlanı)

| Profil | Toplam | EŞLEŞİYOR | BELİRSİZ | UYUMSUZ | Eşleşenler |
|---|---:|---:|---:|---:|---|
| 1. Lise (`2026:P94:78`) | 8 | 0 | 2 | 6 | - |
| 2. Önlisans Bilgisayar Prog. (`2026:P93:78`) | 8 | 0 | 2 | 6 | - |
| 3. Lisans Bilgisayar Müh. (`2026:P3/P1:82`) | 8 | 0 | 5 | 3 | - |
| 4. Lisans Hukuk (`2026:P3/P4/P48:82`) | 8 | 1 | 6 | 1 | TCDD 3 Müfettiş Yrd. |
| 5. Lisans İktisat (`2026:P3/P14/P48:82`) | 8 | 2 | 5 | 1 | Karayolları + TCDD Müfettiş Yrd. |
| 6. Lisans İşletme (`2026:P3:80, P24/P48:82`) | 8 | 2 | 5 | 1 | Karayolları + TCDD Müfettiş Yrd. |
| 7. Lisans Tarih (KPSS'siz) | 8 | 0 | 6 | 2 | - |

- **Notlar:** Sıfır yalancı pozitif. Çok kadrolu 4/B üniversite ve 8 branşlı Uzman Yardımcısı tabloları kod uydurulmadan dürüst biçimde `BELİRSİZ` (`is_external_reference=True`) bırakılmıştır.

---

## 4. Milestone 3 — Fixture'lar ve Tam Regresyon (`Bölüm A Kapanışı`)

- **Fixture Klasörü:** `tests/fixtures/gercek_sbb/` (toplam 324 KB: `index_sample.html`, `manifest.json`, `ilan_04.pdf` 119 KB, `ilan_06.pdf` 154 KB).
- **Test Paketi:** `tests/test_sbb_integration.py` (10 entegrasyon testi: gerçek PDF çıkarma, bozuk/taranmış PDF dürüst fallback, Türkçe akademik eleme, yıl devirli tarih aralığı, idempotency, Kariyer Kapısı çapraz kaynak çakışma koruması, pozitif/negatif `MatchingEngine`, CLI dry-run + üretim DB güvenlik duvarı + cooldown + HTTP 403/429 anında durma, bildirim servisinde aktif/pasif SBB kilidi).
- **Tam `pytest` Sonucu (M3 Kapısı):** **264 / 264 geçti** (`Command exited with code 0`, süre: `3m51s`, `0` hata).

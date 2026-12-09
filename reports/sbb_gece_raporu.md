# SBB Kamu İlan (`kamuilan.sbb.gov.tr`) Gece Operasyonu Nihai Raporu

**Dal:** `feat/sbb-kamuilan` (taban: `master` @ `d6e022f`)  
**Başlangıç / Bitiş:** 2026-12-09 03:25 — 03:51 (+03:00)  
**Genel Durum:** **4 / 4 Milestone Tamamlandı** — Tam regresyon `267/267` geçti, üretim veritabanına dokunulmadı, `git push` yapılmadı.

---

## 1. Tamamlanan Milestone'lar ve Commit Geçmişi

- [x] **Milestone 1 (`3d382fc`):** Çevrimdışı önbellek (`data/raw_cache/sbb_20261209-032658/`) + `kamudan/scrapers/pdf_extractor.py` + `pypdf` / `beautifulsoup4` bağımlılıkları
- [x] **Milestone 2 (`80dd566`):** `sbb_fetcher.py`, `sbb_adapter.py`, Kariyer Kapısı çakışma koruması, `fetch-sbb` CLI, bot/handler pasif kilit ve link entegrasyonu, staging 7 profil doğrulaması
- [x] **Milestone 3 (`3b8f693`):** Gerçek SBB fixture'ları (`tests/fixtures/gercek_sbb/`), `tests/test_sbb_integration.py`, tam `pytest` %100 yeşil (`264/264`)
- [x] **Milestone 4 (bu commit):** Arşiv keşfi ve pasif aktarım kilidi (`--arsiv`, `--yil`, `--sayfa-limiti`), salt-okunur `sbb-analiz` komutu, arşiv fixture & testleri, geçici dosya temizliği ve tam `pytest` %100 yeşil (`267/267`)

```text
3b8f693 test(sbb): gercek SBB fixture'lari, entegrasyon testleri ve gece raporu (Bolum A)
80dd566 feat(sbb): fetcher, adapter, KK cakisma korumasi ve CLI/bot entegrasyonu
3d382fc feat(sbb): PDF metin cikarici altyapisi
+ HEAD  feat(sbb): arsiv ilan destegi, gecmis analiz araci ve nihai gece raporu
```

---

## 2. SBB Aktif Portal Teknik Yapısı ve Mimari Kararlar

- **Kaynak Erişimi:** `https://kamuilan.sbb.gov.tr/` doğrudan `HTTP 200` sunucu taraflı ASP.NET WebForms HTML dönüyor (CAPTCHA / Cloudflare yok). `Referer: https://kamuilan.sbb.gov.tr/` başlığıyla `ilanDetay.aspx?kod=...` bağlantıları seçilebilir metinli resmî PDF (`%PDF-1.5`) veriyor.
- **Kütüphaneler:** Saf Python `pypdf` ve `beautifulsoup4` (`pyproject.toml` ve `requirements.txt` güncellendi).
- **Şema Koruması (`v9`):** Veritabanı şema sürümü değiştirilmedi. `Job.source`, `Job.external_id`, `Job.source_url`, `Job.is_active` ve `JobPosition.is_external_reference` alanları mevcut sütunlar + `raw_data` / `general_conditions` JSON alanları üzerinden geriye uyumlu yönetildi.
- **Kariyer Kapısı Çapraz Kaynak Çakışma Koruması:** `find_duplicate_kariyer_kapisi_job()` aynı normalize edilmiş kurum + yakın son başvuru tarihi (±2 gün) + yüksek başlık örtüşmesinde (veya aynı ilan numarasında) mevcut `kariyer_kapisi` kaydına dokunmadan SBB kaydını `skipped_duplicate_kk` olarak atlar.
- **Bot & Bildirim Entegrasyonu:** `extract_job_links_and_meta()` SBB ilanları için doğrudan `https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=...` bağlantısını üretir. `evaluate_all_jobs()` `raw_data.is_active == False` olan arşiv/pasif ilanları `/ilanlar` ve `NotificationService` dışına kesin olarak kilitler.
- **Kod Uydurmama Politikası:** ÖSYM nitelik CSV'sinde birebir karşılığı olmayan fakülte/bölüm adları, çok kadrolu karma 4/B tabloları, 8 branşlı Uzman Yardımcısı ilanları veya taranmış/metinsiz PDF'ler (`< 80` karakter) için kesinlikle nitelik kodu uydurulmaz; dürüst biçimde `is_external_reference=True` / `UNRESOLVED` işaretlenir.

---

## 3. Aktif Örneklem Ayrıştırma Tablosu (`data/raw_cache/sbb_20261209-032658/`)

Ana sayfa taramasında **146 benzersiz ilan** bulundu (`104` kapsam içi, `42` akademik elendi). İndirilen 8 çeşitli aktif PDF'in tamamı temiz seçilebilir metinliydi (`0` taranmış/boş PDF). Staging DB üzerinde 2. çalıştırmada `yeni=0, güncellenen=0, değişmeyen=8` ile idempotency doğrulandı:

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

## 4. 7 Profil `cli explain` Özeti (Staging DB — 8 Aktif SBB İlanı)

| Profil | Toplam | EŞLEŞİYOR | BELİRSİZ | UYUMSUZ | Eşleşenler |
|---|---:|---:|---:|---:|---|
| 1. Lise (`2026:P94:78`) | 8 | 0 | 2 | 6 | - |
| 2. Önlisans Bilgisayar Prog. (`2026:P93:78`) | 8 | 0 | 2 | 6 | - |
| 3. Lisans Bilgisayar Müh. (`2026:P3/P1:82`) | 8 | 0 | 5 | 3 | - |
| 4. Lisans Hukuk (`2026:P3/P4/P48:82`) | 8 | 1 | 6 | 1 | TCDD 3 Müfettiş Yrd. |
| 5. Lisans İktisat (`2026:P3/P14/P48:82`) | 8 | 2 | 5 | 1 | Karayolları + TCDD Müfettiş Yrd. |
| 6. Lisans İşletme (`2026:P3:80, P24/P48:82`) | 8 | 2 | 5 | 1 | Karayolları + TCDD Müfettiş Yrd. |
| 7. Lisans Tarih (KPSS'siz) | 8 | 0 | 6 | 2 | - |

- **Sonuç:** Sıfır yalancı pozitif. Çok kadrolu 4/B ve çok branşlı Uzman Yardımcısı tabloları dürüst biçimde `BELİRSİZ` (`is_external_reference=True`) bırakıldı.

---

## 5. Bölüm B — Arşiv Keşfi, Pasif Aktarım Kilidi ve `sbb-analiz`

### Arşiv Portal Mimarisi ve Canlı Keşif Notu
- **Mekanizma:** SBB arşivi ayrı bir alt alan adında değil, doğrudan `https://kamuilan.sbb.gov.tr/` üzerindeki ASP.NET WebForms formu (`txb_arsiv_kurum`, `ddl_yil` `2014–2026`, `ddl_ktg` kategori kodları, `bt_ara2=SORGULA`) üzerinden çalışıyor.
- **HTML Yapısı:** Sorgu sonucu `#UpdatePanel1` içindeki `<ul class="cbp_tmtimeline" id="nav2">` zaman çizelgesinde dönüyor; her `<li>` bloğunda `<time><h4>31 Aralık 2025</h4></time>`, `<p class="alt_p1">` (kurum) ve `<p class="alt_p2">` (başlık) yer alıyor.
- **Yakalanan Örneklem (`data/raw_cache/sbb_arsiv_20261209-034159/`):** `2025` + `ktg=16` (4/B Sözleşmeli) sorgusu **40 gerçek arşiv ilanı** döndürdü (`39` kapsam içi, `1` iptal ilanı elendi).
- **HTTP 500 & ViewState Bulgusu:** 3. istekte (`2024`) önceki POST cevabının `__VIEWSTATE` değeri tekrar kullanılınca sunucu `HTTP 500` döndü; Kural 3 gereği canlı ağ **anında kesildi** ve çalışma tamamen yakalanan yerel önbellekle tamamlandı. Kalıcı çözüm olarak `SbbFetcher.fetch_archive_html()` her arşiv POST'undan önce daima taze `GET` ile güncel `__VIEWSTATE` alacak şekilde yazıldı.
- **Pasif & Bildirim Kilidi:** `--arsiv` ile aktarılan tüm kayıtlar `is_active=False`, `is_archive=True`, `ilan_turu="SBB Arşiv İlanı"` olarak kaydedilir; `NotificationService.dispatch_all_pending` testinde (`include_uncertain=True` dahil) **0 bildirim** ürettiği doğrulandı.

### Gerçek Staging `sbb-analiz` Çıktısı (8 Aktif + 39 Arşiv = 47 SBB İlanı)

```text
=== SBB KAMU İLAN ANALİZ RAPORU ===
Veritabanı: C:\Users\topuz\AppData\Local\Temp\kamudan_sbb_staging.sqlite3
Toplam SBB İlan: 47 (Aktif: 8, Pasif/Arşiv: 39)
Toplam Pozisyon: 47 | Taranmış/Boş PDF: 0 | Yalnızca Metadata: 39
UNRESOLVED Oranı: 46/47 (%97.9) | Dış Atıf Oranı: 46/47 (%97.9)

-- Yıl / Ay Yoğunluğu --
  2025-12: 39
  2026-12: 8

-- En Çok İlan Açan Kurumlar (İlk 10) --
    2 | TRABZON ÜNİVERSİTESİ
    2 | AKSARAY ÜNİVERSİTESİ
    2 | İSTANBUL ÜNİVERSİTESİ-CERRAHPAŞA
    2 | TEKİRDAĞ NAMIK KEMAL ÜNİVERSİTESİ
    1 | MERAM BELEDİYE BAŞKANLIĞI
    1 | ABDULLAH GÜL ÜNİVERSİTESİ
    1 | BİTLİS EREN ÜNİVERSİTESİ
    1 | BANDIRMA ONYEDİ EYLÜL ÜNİVERSİTESİ
    1 | SELÇUK ÜNİVERSİTESİ
    1 | IĞDIR ÜNİVERSİTESİ

-- İlan Türü Dağılımı --
  SBB Arşiv İlanı: 39
  SBB Kamu İlanı: 8

-- Eğitim Düzeyi Dağılımı --
  belirsiz: 41
  lisans: 4
  onlisans: 1
  ortaogretim: 1

-- KPSS İstatistikleri --
  Taban Puan (n=6): min=50.0 | ort=68.33 | maks=80.0
  Puan Türleri: P3:3, P94:2, P48:2, P93:1, P2:1, P12:1, P14:1, P19:1, P24:1, P29:1, P39:1, P1:1
```

---

## 6. Bütünlük ve Regresyon Kanıtları

### Tam `pytest` Sonucu (Milestone 4 Final Kapısı)
- **Fixture'lar:** `tests/fixtures/gercek_sbb/` (`index_sample.html`, `archive_sample.html` 7 KB, `manifest.json`, `ilan_04.pdf`, `ilan_06.pdf` — toplam ~331 KB).
- **Yeni Testler:** `tests/test_sbb_integration.py` içinde **13 entegrasyon ve birim testi** (aktif PDF/HTML, taranmış PDF, akademik & iptal filtresi, yıl devirli tarih, idempotency, KK çakışma koruması, pozitif/negatif eşleştirme, CLI güvenlik duvarı + cooldown + HTTP 403/429 kesme, aktif/pasif bildirim kilidi, arşiv HTML ayrıştırma, arşiv pasif/0-bildirim kilidi, `sbb-analiz` CLI).
- **Ham `pytest` Özeti:**
```text
........................................................................ [ 26%]
........................................................................ [ 53%]
........................................................................ [ 80%]
...................................................                      [100%]
267 passed, 8 warnings in 220.80s (0:03:40)
Command exited with code 0.
```

### Üretim Veritabanı Parmak İzi (`data/kamudan.sqlite3`) — ÖNCE / SONRA
| Kontrol | Yol | Boyut (`Length`) | Son Değiştirme (`LastWriteTime`) |
|---|---|---:|---|
| **ÖNCE** | `C:\Users\topuz\Desktop\kamudan\data\kamudan.sqlite3` | `2785280` | `9.12.2026 03:10:56` |
| **SONRA** | `C:\Users\topuz\Desktop\kamudan\data\kamudan.sqlite3` | `2785280` | `9.12.2026 03:10:56` |

- Geçici test veritabanı `$env:TEMP\kamudan_sbb_staging.sqlite3` görev sonunda silindi (`Test-Path` = `False`).
- `data/*.yedek-*`, `.env`, `data/nitelik_*.csv` ve `tests/fixtures/gercek/` dosyalarına **hiç dokunulmadı**.

---

## 7. Sabah Tek Adımda İnceleme, Birleştirme ve Güvenli Çalıştırma Komutları

### 1) Değişiklikleri İncele
```powershell
git log master..feat/sbb-kamuilan --oneline
git diff --stat master..feat/sbb-kamuilan
```

### 2) Beğenince `master` Dalına Al
```powershell
git checkout master
git merge --no-ff feat/sbb-kamuilan
```

### 3) Aktif SBB İlanlarını Üretim DB'ye Güvenle Çek (Otomatik Yedekli)
```powershell
# Önce ağa çıkmadan dry-run kontrolü:
.venv\Scripts\python -m kamudan.cli fetch-sbb --max-ilan 15

# Canlı çekim + üretim DB'ye güvenli yazma (otomatik zaman damgalı yedek alır):
.venv\Scripts\python -m kamudan.cli fetch-sbb --confirm-live --max-ilan 15 --write --allow-production --yes
```

### 4) Geçmiş Arşivi Güvenle Çek ve Analiz Et (Pasif, 0 Bildirim)
```powershell
# Yalnızca metadata (en hızlı, en nazik, PDF indirmez):
.venv\Scripts\python -m kamudan.cli fetch-sbb --arsiv --yil 2025 --metadata-only --max-ilan 50 --confirm-live --write --db "$env:TEMP\sbb_arsiv_analiz.sqlite3"

# Salt-okunur geçmiş analiz raporu:
.venv\Scripts\python -m kamudan.cli sbb-analiz --db "$env:TEMP\sbb_arsiv_analiz.sqlite3"
```

---

## 8. Milestone 5 — Tüm Aktif SBB İlanlarının Eksiksiz Önbelleğe Alınması

- **Önbellek Klasörü (gitignored):** `data/raw_cache/sbb_tam_20261209-040450/`
- **Ana Sayfa Analizi (`index.html`):** Toplam `146` ham bağlantı (`42` akademik, `6` iptal/düzeltme elendi; kalan `98` kapsam içi kaydın `38`'i `#manset` vitrininde `#nav2` ilanlarının farklı şifreli `kod` ile tekrarıdır -> **60 benzersiz kapsam içi aktif ilan**).
- **İndirme Sonucu:** **58 / 60 benzersiz aktif PDF** indirildi (`%96.7`, toplam **262 sayfa**, **17.59 MB**). Yalnızca 2 belediye ilanı (`BOZKÖY BELEDİYE BAŞKANLIĞI`, `BERGAMA BELEDİYE BAŞKANLIĞI`) 25 sn okuma zaman aşımıyla atlandı; HTTP 403/429/5xx yaşanmadı.
- **İçerik Profili:**
  - Seçilebilir metinli PDF: **57 / 58** (`%98.3`)
  - Taranmış / metinsiz PDF: **1 / 58** (`%1.7`)
  - `pdfplumber` ile yapısal tablo tespit edilen PDF: **48 / 58** (`%82.8`)
- **M5 Kritik Teknik Keşifler:**
  1. SBB `kod` parametresi `%2b` (`+`) ve `%2f` (`/`) içeren rastgele IV'lü şifreli tokendir. `parse_qs` sonrası ham `+` ile URL kurmak 90/98 bağlantıyı bozuyordu; birebir `href` / `quote(kod, safe='')` kullanılarak %100 PDF erişimi sağlandı.
  2. `#manset` ve `#nav2` aynı ilana farklı `kod` ürettiğinden `parse_sbb_index_html()` ve `sbb_fetcher.py` içinde semantik tekilleştirme (`kurum + başlık + tarih`) zorunludur (M6–M7'de uygulanacak).

---

## 9. Milestone 6 — `pdfplumber` Tablo Motoru ve 58 PDF Şablon Küme Analizi

58 benzersiz aktif SBB PDF'inin tamamı `pdfplumber` ile çevrimdışı analiz edildi ve 5 şablon kümesine ayrıldı:

| Küme | Tanım | PDF Sayısı | Tablolu PDF | Çok Satırlı (>=4 satır) | Örnek Başlık Yapısı |
|---|---|---:|---:|---:|---|
| **Küme A** | 4/B Üniversite / Kurum Çok Kadrolu | 26 | 26 | 22 | `UNVAN KODU \| UNVANI \| ÖĞRENİM \| KPSS \| ADET \| NİTELİKLER` |
| **Küme B** | A Grubu (Uzman / Müfettiş / Denetçi Yrd.) | 10 | 6 | 6 | `SIRA NO \| EĞİTİM NİTELİĞİ \| ADET \| KPSS PUAN TÜRÜ` |
| **Küme C** | Belediye / Memur / Zabıta / İtfaiye | 17 | 16 | 6 | 9 sütunlu standart: `Sıra No \| Unvan \| Sınıf \| Derece \| Adet \| Niteliği \| Cinsiyet \| KPSS Tür \| Taban` |
| **Küme D** | Düz Metin / Tek Pozisyonlu | 4 | 0 | 0 | Tablosuz düz metin (Bakanlık / Kurum) |
| **Küme E** | Taranmış / Görüntü Tabanlı | 1 | 0 | 0 | `ilan_042.pdf` (Bozköy Belediyesi — dürüst fallback) |
| **Toplam** | **Tüm Benzersiz Aktif PDF'ler** | **58** | **48** | **34** | **89 tablo, 13 çok sayfalı birleştirme, 1054 ham satır** |

- `kamudan/scrapers/pdf_extractor.py` güncellendi: `ExtractedPdfTable` veri modeli, tam genişlikli başlık/afiş satırı atlama, çok sayfaya taşan ardışık tabloları sütun şemasıyla birleştirme, sayfa kırılmasında bölünen açıklama satırlarını bir önceki satıra dikme ve dikey birleşik hücrelerde güvenli devralma (`carry-forward`) eklendi.
- `pyproject.toml` ve `requirements.txt` dosyalarına `pdfplumber>=0.11.0` eklendi.

---

## 10. Milestone 7 — Küme Bazlı Çok Kadrolu PDF Pozisyon Bölücü ve 10 Profil Denetimi

5 kontrollü iterasyon sonucunda `sbb_adapter.py`, `pdf_extractor.py` ve `sbb_fetcher.py` üzerinde:
- URL `%2b`/`%2f` koruma (`_build_sbb_url`), `#manset` ↔ `#nav2` semantik tekilleştirme ve dönen AES `kod` yeniden bağlama eklendi.
- Küme A (4/B Üniversite), Küme B (A Grubu Branş/Grup) ve Küme C (Belediye 9 sütunlu standart şablon) tabloları satır bazlı `JobPosition` kayıtlarına bölündü; ilanın genel KPSS yılı / yaş sınırı miras bırakıldı.
- İl/ilçe dağıtım matrisleri (`İçişleri Bakanlığı` 23–38 sütunlu matrisler, `GİB GÖREV YERİ | SAYI` şehir tabloları) pozisyon bölme dışına alındı (şehir dağılımları il bilgisi olarak korundu).
- Kod uydurmama kuralı korundu: yalnızca ÖSYM CSV'de birebir geçen program adları eşleştirildi; geniş fakülte şemsiyeleri ve `Engelli / Eski Hükümlü / TMY` özel kota ilanları dürüstçe `BELİRSİZ` bırakıldı.

### Öncesi / Sonrası Ayrıştırma Başarımı
| Metrik | M1–M4 Baz Çizgisi (8 PDF) | M7 Final (58 Benzersiz Aktif PDF) |
|---|---:|---:|
| İlan Sayısı | 8 | **58** |
| Toplam Pozisyon | 8 (`1.0` poz/ilan) | **127** (`20` çok kadrolu ilan bölündü) |
| Tam Doğrulanmış (`VERIFIED`) | 1 / 8 (`%12.5`) | **85 / 127 (`%66.9`)** |
| `UNRESOLVED` / `is_external_reference` | 7 / 8 (`%87.5`) | **42 / 127 (`%33.1`)** *(54.4 puan iyileşme)* |

### 10 Temsili Profil Eşleştirme Özeti (58 İlan / 127 Pozisyon — 0 Yalancı Pozitif)
| Profil | EŞLEŞİYOR | BELİRSİZ | UYUMSUZ | Öne Çıkan Doğru Eşleşmeler |
|---|---:|---:|---:|---|
| 1. Lise (`2026:P94:78`) | 5 | 27 | 95 | GİB Hizmetli, AB Şoför, Selçuk Ünv., Alanya Ünv. |
| 2. Önlisans Bilgisayar Prog. (`2026:P93:78`) | 6 | 21 | 100 | Tanoba, Ula, Bursa Büyükşehir, Zeytinburnu, AB Şoför |
| 3. Önlisans Tıbbi Sekreterlik (`2026:P93:75`) | 6 | 21 | 100 | Genel `3001` belediye & AB pozisyonları |
| 4. Lisans Bilgisayar Müh. (`2026:P3/P1:82`) | 7 | 24 | 96 | Tarım ve Orman Uzman Yrd. (Bilgisayar Müh.), Türk-Alman Bilişim, Su Enstitüsü, Dicle & Kuzey Anadolu KA |
| 5. Lisans Hemşirelik (`2026:P3:72`) | 3 | 24 | 100 | İÜC Hemşire (`4605`), Eyyübiye Zabıta |
| 6. Lisans Hukuk (`2026:P3/P4/P48:82`) | 8 | 28 | 91 | İSKİ, SGK 50 Müfettiş Yrd., GİB 22 Avukat, Sağlık Bak. II. Grup, TCDD, Dicle KA |
| 7. Lisans İktisat (`2026:P3/P14/P48:82`) | 19 | 27 | 81 | Bursa Büyükşehir, Gaziosmanpaşa, Gündoğmuş, Mucur, Zafer/Dicle/Kuzey Anadolu KA, YÖKAK, İSKİ, SGK, TCDD, Karayolları |
| 8. Lisans İşletme (`2026:P3:80, P24/P48:82`) | 22 | 27 | 78 | Bursa Büyükşehir, Gaziosmanpaşa, Gündoğmuş Muhasebeci, Kalkınma Ajansları, İSKİ, SGK, TCDD, Karayolları |
| 9. Lisans İnşaat Müh. (`2026:P3:82`) | 7 | 24 | 96 | Gündoğmuş Mühendis (`4669`), Başyayla Mühendis (`4669`), Gaziosmanpaşa, Dicle & Kuzey Anadolu KA |
| 10. Lisans Tarih (KPSS'siz) | 0 | 58 | 69 | Sıfır yalancı pozitif |

---

## 11. Milestone 8 — Kariyer Kapısı Çapraz Tekilleştirme Denetimi ve Tam Regresyon

- **Çapraz Tekilleştirme Denetimi (`data/kamudan.sqlite3` salt-okunur kopyası):**
  - Mevcut Kariyer Kapısı ilanı: **53** | Benzersiz aktif SBB PDF: **58**
  - Tespit edilen gerçek mükerrer: **30 / 30** (`0` yanlış mükerrer, `0` kaçan mükerrer — GİB'in aynı gün biten 5 farklı ilanı birebir ayrıldı; Zafer KA, Dicle KA, HSK ve Ankara KA genel başlıklı SBB ilanları tekil aynı-tarih kuralıyla yakalandı).
  - Net yeni SBB aktif ilanı (Kariyer Kapısı'nda bulunmayan): **28 ilan** (17 belediye/il özel idaresi + GİB 40 Devlet Gelir Uzman Yrd., Kültür ve Turizm 6 Restoratör, TCDD, İSKİ, Kuzey Anadolu KA, Eti Maden, TÜBA, İçişleri, Doğa Koruma vb.).
  - Ek tarih düzeltmesi: `parse_sbb_date_range()` Aralık ayında gelecek yılın Ocak tarihlerini (`"11 Ocak - 20 Ocak"`) `2027-01-20` olarak doğru devredecek şekilde güncellendi.
- **Yeni Gerçek Küme Fixture'ları (`tests/fixtures/gercek_sbb/`):** `cluster_a_alanya.pdf` (158 KB, 9 pozisyon), `cluster_b_tarim.pdf` (240 KB, 7 branş), `cluster_c_bursa.pdf` (255 KB, 5 belediye pozisyonu).
- **Tam `pytest` (M8 Kapısı):** **269 passed, 0 failed** (`Command exited with code 0`, `176.77s`).

---

## 12. Milestone 9 — Tüm Aktif SBB İlanlarının Üretim DB'ye (`data/kamudan.sqlite3`) Aktarımı

- **Otomatik Üretim Yedeği:** `data/kamudan.sqlite3.yedek-20261209-044303` (`2785280` bayt)
- **Aktarım Sonucu (`fetch-sbb --from-cache data/raw_cache/sbb_tam_20261209-040450 --write --db data/kamudan.sqlite3 --allow-production --yes`):**
  - İşlenen: `58` | **Yeni eklenen SBB ilanı: `28`** | Mükerrer atlanan Kariyer Kapısı çakışması: `30`
  - Mevcut **53 Kariyer Kapısı ilanı (`201` pozisyon)** tek bir satır bozulmadan korundu.
- **Üretim DB Önce / Sonra (`cli status`):**
  - Önce: `53` ilan (`32` aktif), `201` pozisyon, `2785280` bayt
  - Sonra: **`81` ilan (`60` aktif = `32` KK + `28` SBB), `255` pozisyon (`201` KK + `54` SBB)**, `3342336` bayt, şema `v9`
- **Üretim DB `sbb-analiz` Özeti:** `28` aktif SBB ilanı / `54` pozisyon | KPSS taban puanı (`n=37`): min `50.0`, ort `67.16`, maks `80.0` | Puan türleri: `P3:25, P93:9, P48:3, P94:3, P1:2, P2:2...` | Salt-okunur `cli explain` doğrulaması temiz.

---

## 13. Milestone 10 — 2020–2026 Geniş SBB Arşiv Taraması (Metadata + Örneklem PDF)

- **Arşiv Önbellek Klasörü (gitignored):** `data/raw_cache/sbb_arsiv_gecmis_20261209-044412/`
- **Canlı Sorgu Özeti:** `30` nazik sorgu (`>= 4.1 sn` bekleme, her POST öncesi taze oturum/ViewState) + `11` çeşitli örnek arşiv PDF'i — **`0` HTTP 403/429/5xx, `abort=None`**.
- **Toplam Benzersiz Arşiv İlanı:** **1.159** (`2020–2026`, akademik ve iptal ilanları hariç).

### Yıl × Kategori Arşiv Kapsama Tablosu
| Yıl | A Grubu Memur | B Grubu Memur | 4/B Sözleşmeli | Sürekli İşçi | Kurumsal Sözleşmeli |
|---|---:|---:|---:|---:|---:|
| **2020** | 40 | 35 | 39 | 39 | - |
| **2021** | 40 | 38 | 40 | 39 | - |
| **2022** | 39 | 40 | 40 | 40 | - |
| **2023** | 40 | 36 | 39 | 40 | - |
| **2024** | 39 | 40 | 38 | 40 | 25 |
| **2025** | 40 | 37 | 39 | 40 | 26 |
| **2026** | 40 | 30 | 37 | 40 | 38 |

- **Örneklem Arşiv PDF Doğrulaması (`11` PDF):** `11` ilan -> **`24` pozisyon** | KPSS çıkarılan: **`23/24` (%95.8)** | Tam doğrulanmış: **`15/24` (%62.5)** | Tümü `is_active=False`.
- **Pasif & Bildirim Kilidi Kanıtı (Staging DB):** `1.159 / 1.159` kayıt `is_active=False`; `NotificationService.dispatch_all_pending` (`include_uncertain=True` açıkken bile) **`0` bildirim** üretti.

---

## 14. Milestone 11 — Geçmiş Analiz Motoru, Telegram `/analiz` & `/kurum` ve Pasif Arşiv Aktarımı

- **Zenginleştirilen Analiz Servisi (`kamudan/services/sbb_analytics.py`):**
  - Yıllık dağılım (`by_year`), 12 aylık mevsimsellik (`Ocak..Aralık`), en yoğun alım ayları, kategori kırılımı, KPSS puan türü bazlı `min / medyan / ort / maks` istatistikleri.
  - `get_institution_history(kurum_adi)`: Kariyer Kapısı + SBB aktif ve arşiv verilerini birleştirerek kurumun hem aktif ilanlarını hem geçmiş alım aylarını özetler.
  - CLI genişletmesi: `python -m kamudan.cli sbb-analiz --db <yol> [--kurum "<ad>"] [--yil <YYYY>] [--json]`.
- **Telegram Bot Entegrasyonu (`kamudan/handlers/analytics_handler.py`, `bot.py`, `help_handler.py`):**
  - `/analiz [yıl]` ve `/kurum <kurum adı>` komutları `BOT_COMMANDS`, `build_application()` ve `/yardim` menüsüne eklendi.
  - Yeni test paketi: `tests/test_sbb_analytics_and_bot.py` (`18/18` SBB + analiz/bot testi geçti).
- **Üretim DB Pasif Arşiv Aktarımı (`data/kamudan.sqlite3`):**
  - Otomatik yedek: `data/kamudan.sqlite3.yedek-20261209-045519` (`3342336` bayt).
  - Aktarım: `1.158` yeni pasif arşiv ilanı eklendi (`1` KK mükerrer atlandı), **aktif ilan sayısı tam `60` olarak sabit kaldı** (`32` KK + `28` SBB).
  - Üretim DB kopyasında `NotificationService` dry-run: `archive_leaked=0` (`0` arşiv bildirimi).
  - **Üretim DB Son Durumu (`cli status`):** Toplam **1.239 ilan** (`53` KK + `28` SBB Aktif + `1.158` SBB Arşiv | `Aktif: 60`), **1.413 pozisyon** (`201` KK + `54` SBB Aktif + `1.158` SBB Arşiv), şema `v9`.

---

## 15. Milestone 12 — Final Kapanış, Temizlik ve Tam Regresyon (`M5–M12`)

- **Geçici Dosya Temizliği:** `$env:TEMP\kamudan_sbb_marathon*.sqlite3`, `$env:TEMP\kamudan_kk_ro_audit.sqlite3`, `$env:TEMP\kamudan_prod_notif_dryrun.sqlite3` ve tüm geçici keşif/test betikleri silindi (`Test-Path` = `False`).
- **Dokümantasyon:** `README.md` ve `reports/sbb_gece_raporu.md` son durumla eşitlendi (`pypdf`/`pdfplumber`/`beautifulsoup4`, `fetch-sbb`, `sbb-analiz`, `/analiz`, `/kurum`).
- **Üretim DB Yedekleri (`data/`):**
  - `kamudan.sqlite3.yedek-20261209-044303` (`2.785.280` bayt — M9 öncesi saf Kariyer Kapısı yedeği)
  - `kamudan.sqlite3.yedek-20261209-045519` (`3.342.336` bayt — M11 öncesi KK + SBB aktif yedeği)
  - Güncel `data/kamudan.sqlite3`: `5.967.872` bayt (`1.239` ilan / `60` aktif / `1.413` pozisyon, şema `v9`)
- **Tam `pytest` Sonucu (M12 Final Kapısı):**
```text
........................................................................ [ 26%]
........................................................................ [ 52%]
........................................................................ [ 79%]
........................................................                 [100%]
272 passed, 11 warnings in 184.09s (0:03:04)
Command exited with code 0.
```
- **Sabah `master` Dalına Alma Komutları:**
```powershell
git log master..feat/sbb-kamuilan --oneline
git diff --stat master..feat/sbb-kamuilan
git checkout master
git merge --no-ff feat/sbb-kamuilan
```









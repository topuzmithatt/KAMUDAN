# KAMUDAN Telegram Bot (@KamudanIlan_Bot)

KAMUDAN, Türkiye'deki kamu personeli alım ilanlarını (Kariyer Kapısı vb.) takip eden, kullanıcı profili ile ilan koşullarını karşılaştıran ve adaylara ilgili ilanları Türkçe olarak sunan Telegram botudur.

---

## 📌 İçindekiler
1. [Amaç ve Kapsam](#-amaç-ve-kapsam)
2. [Mimari ve Tasarım İlkeleri](#-mimari-ve-tasarım-ilkeleri)
3. [Klasör ve Proje Yapısı](#-klasör-ve-proje-yapısı)
4. [Gereksinimler ve Kurulum (Windows/PowerShell)](#-gereksinimler-ve-kurulum-windowspowershell)
5. [Sabitlenmiş Bağımlılıklar](#-sabitlenmiş-bağımlılıklar)
6. [Ortam Değişkenleri (.env)](#-ortam-değişkenleri-env)
7. [Veritabanı ve Şema Migrasyonları](#-veritabanı-ve-şema-migrasyonları)
8. [Nitelik Kodları Sözlüğü ve İçe Aktarma](#-nitelik-kodları-sözlüğü-ve-i̇çe-aktarma)
9. [Botu Başlatma ve Durdurma](#-botu-başlatma-ve-durdurma)
10. [Kullanıcı Komutları ve Etkileşim](#-kullanıcı-komutları-ve-etkileşim)
11. [Profil Oluşturma ve /durum ile Yönetim](#-profil-oluşturma-ve-durum-ile-yönetim)
12. [Hafif Yönetim CLI (kamudan-cli)](#-hafif-yönetim-cli-kamudan-cli)
13. [Test Paketi ve Kalite Kontrol](#-test-paketi-ve-kalite-kontrol)
14. [Loglama ve Gizlilik Koruması](#-loglama-ve-gizlilik-koruması)
15. [Veritabanı Yedekleme ve Geri Yükleme](#-veritabanı-yedekleme-ve-geri-yükleme)
16. [Demo ve Test Veritabanı Kullanımı](#-demo-ve-test-veritabanı-kullanımı)
17. [Güvenlik Notları](#-güvenlik-notları)
18. [Bilinen Sınırlamalar](#-bilinen-sınırlamalar)
19. [Tamamlanmamış İşler ve Yol Haritası](#-tamamlanmamış-i̇şler-ve-yol-haritası)

---

## 🎯 Amaç ve Kapsam
Kamu personeli alım ilanları genellikle uzun, karmaşık BBCode/HTML içeren metinlerle yayımlanmakta ve adayların kendi mezuniyet alanları, KPSS puan türleri ve sertifika gereksinimleriyle uyuşup uyuşmadığını tespit etmesi güç olmaktadır.

**KAMUDAN Bot:**
- Adayın öğrenim düzeyi, mezun olduğu programlar, resmi ÖSYM nitelik kodları, KPSS sınav yılı, puan türü ve puanı ile şehir tercihlerini kayıt altına alır.
- İlan metinlerindeki alt pozisyonları (kadroları), öğrenim şartlarını, KPSS koşullarını, kontenjan ve şehirleri ayrıştırır.
- Kullanıcı profiliyle pozisyon koşullarını deterministik bir kural motoruyla kıyaslar ve ilanları **"Eşleşenler"**, **"Doğrulanamayanlar"** ve **"Uyumsuzlar"** olarak kategorize ederek sunar.
- Asla yanıltıcı vaatte bulunmaz; "Kesinlikle uygun" ifadesini katiyen kullanmaz ve otomatik denetlenemeyen özel koşulları (yaş, cinsiyet, ehliyet vb.) adaya açıkça listeler.

---

## 🏗️ Mimari ve Tasarım İlkeleri
Proje katmanlı ve birbirinden bağımsız (decoupled) modüllerden oluşur:

```
[ Telegram İstemcisi ]
         │ (asenkron polling, Update/CallbackQuery)
         ▼
[ Handlers Katmanı ] (start, profile, durum, ilanlar, help)
         │
         ├───▶ [ Matching Engine ] (matching.py, education_conditions.py)
         │             │
         │             ├── Mantıksal Koşul Ağacı (ALL_OF, ANY_OF, UNRESOLVED)
         │             └── Seviye Hiyerarşisi (ortaöğretim < önlisans < lisans ...)
         │
         ├───▶ [ Scrapers / Adapters ] (kariyer_kapisi_adapter, text_parser)
         │
         └───▶ [ Repositories Katmanı ] (UserRepository, JobRepository, QualificationRepository)
                       │ (PRAGMA foreign_keys = ON, parametrik sorgular)
                       ▼
                 [ SQLite3 DB ] (Idempotent Migrations v1-v5)
```

- **Asenkron Yapı:** Python `asyncio` ve `python-telegram-bot` kütüphanesinin asenkron mimarisi.
- **Deterministik Eşleştirme:** Koşullar net ise `EŞLEŞİYOR` veya `UYUMSUZ`; eksik/belirsiz veri varsa temkinli kalarak `BELİRSİZ` ya da `İNCELEME GEREKLİ`.
- **Idempotent Veritabanı:** Şema geçişleri `schema_migrations` tablosuyla takip edilir; her migration tekrar tekrar güvenle çalıştırılabilir.

---

## 📁 Klasör ve Proje Yapısı

```
kamudan/
│
├── kamudan/                      # Ana uygulama paketi
│   ├── __init__.py
│   ├── bot.py                   # Telegram bot başlatıcı, Application ve Conflict yönetimi
│   ├── cli.py                   # kamudan-cli yönetim aracı (status, fixture, qualifications)
│   ├── config.py                # Ortam değişkenleri, yol çözümlemeleri ve dinamik KPSS kuralı
│   ├── database.py              # SQLite bağlantı yöneticisi ve v1-v5 şema migrasyonları
│   ├── education_conditions.py  # ALL_OF / ANY_OF / UNRESOLVED koşul ağacı motoru
│   ├── logging_config.py        # Token maskeleme filtresi ve log formatlayıcı
│   ├── matching.py              # Profil - Pozisyon eşleştirme motoru (MatchingEngine)
│   ├── models.py                # Dataclass veri modelleri (Profile, Job, JobPosition, vb.)
│   ├── handlers/                # Telegram bot komut ve etkileşim yöneticileri
│   │   ├── durum_handler.py     # /durum modüler profil görüntüleme ve güncelleme
│   │   ├── help_handler.py      # /yardim ve /iptal komutları
│   │   ├── ilanlar_handler.py   # /ilanlar kartları, filtreler, sayfalama ve detay görünümü
│   │   ├── profile_handler.py   # /profil adım adım sihirbaz (ConversationHandler)
│   │   └── start_handler.py     # /start karşılama ve ana menü
│   ├── keyboards/               # Inline ve Reply klavye buton şablonları
│   ├── repositories/            # SQLite veri erişim katmanı (User, Job, Qualification)
│   ├── scrapers/                # İlan verisi temizleme, ayrıştırma ve adaptörler
│   │   ├── kariyer_kapisi_adapter.py # Kariyer Kapısı ham JSON adaptörü
│   │   └── text_parser.py       # BBCode temizleme, koşul satırı ve regex ayrıştırıcı
│   └── services/                # İş mantığı servisleri (QualificationService, CityService)
│
├── data/                        # Veritabanı ve nitelik CSV dosyaları
│   ├── nitelik_ortaogretim.csv  # 158 satır
│   ├── nitelik_onlisans.csv     # 316 satır
│   ├── nitelik_lisans.csv       # 524 satır
│   └── kamudan.sqlite3          # SQLite DB (git'e eklenmez)
│
├── reports/                     # Aşama durum ve güvenlik raporları
│   └── durum.md                 # Nihai durum ve risk analizi raporu
│
├── tests/                       # Kapsamlı pytest test paketi (230 test, 34 test dosyası)
│   ├── conftest.py              # Paylaşılan fixture'lar
│   ├── fixtures/                # Gerçek (39 kurum çifti / 80 JSON) ve sentetik ilan fixture'ları
│   ├── test_bot_conflict.py     # Conflict hatası ve kapanma testleri
│   ├── test_cli_and_status.py   # CLI ve salt okunur status testleri
│   ├── test_security_and_logging.py # Token maskeleme ve gitignore testleri
│   ├── test_ilanlar_flow.py     # /ilanlar Telegram akış testleri
│   ├── test_real_positions_matching.py # 18 pozisyon testleri
│   └── ...
│
├── .env.example                 # Ortam değişkenleri şablonu
├── pyproject.toml               # Proje metadata ve pytest ayarları
├── requirements.txt             # Sabitlenmiş paket sürümleri
└── README.md                    # Bu dokümantasyon
```

---

## 💻 Gereksinimler ve Kurulum (Windows/PowerShell)

### 1. Ön Koşullar
- **Python 3.12+** (Python 3.14 ile tam uyumludur).

### 2. Sanal Ortam Oluşturma ve Etkinleştirme
```powershell
# Proje kök dizininde sanal ortam oluşturun
python -m venv .venv

# PowerShell betik çalıştırma politikasını gerekirse ayarlayın
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process

# Sanal ortamı etkinleştirin
.\.venv\Scripts\Activate.ps1
```

### 3. Bağımlılıkları Yükleme
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## 📦 Sabitlenmiş Bağımlılıklar
`requirements.txt` dosyasındaki tüm bağımlılıklar sürüm kilitlidir (`==`):

| Paket | Sürüm | Amaç |
|---|---|---|
| `python-telegram-bot` | `22.8` | Asenkron Telegram Bot API ve ConversationHandler |
| `python-dotenv` | `1.2.4` | `.env` dosyasından ortam değişkenlerini yükleme |
| `pypdf` | `>=4.0.0` | SBB resmî ilan PDF metin çıkarımı |
| `pdfplumber` | `>=0.11.0` | Çok kadrolu & çok sayfalı PDF tablo çıkarımı |
| `beautifulsoup4` | `>=4.12.0` | SBB Kamu İlan HTML liste ve arşiv ayrıştırma |
| `pytest` | `9.1.1` | Birim ve entegrasyon test çatısı |
| `pytest-asyncio` | `1.4.0` | Asenkron coroutine test desteği |

---

## ⚙️ Ortam Değişkenleri (.env)
Proje kökündeki `.env.example` dosyasını `.env` adıyla kopyalayın:

```powershell
Copy-Item .env.example .env
```

`.env` dosyasını düzenleyin:
```ini
# Telegram Botfather'dan aldığınız bot token'ı
TELEGRAM_BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567

# SQLite veritabanı dosya yolu (bağıl yol mutlak yola dönüştürülür)
KAMUDAN_DB=data/kamudan.sqlite3

# KPSS yılı alt sınır sabiti (üst sınır çalışma zamanında o anki yıldır)
MIN_KPSS_YEAR=2024

# Loglama seviyesi (DEBUG, INFO, WARNING, ERROR)
LOG_LEVEL=INFO

# İlan detay sayfası bağlantı şablonu (varsayılan: Kariyer Kapısı IlanDetay)
ILAN_URL_TEMPLATE=https://kariyerkapisi.gov.tr/IlanDetay?i={guid}
```

---

## 🗄️ Veritabanı ve Şema Migrasyonları
Veritabanı şeması idempotent (tekrarlanabilir) ve sürüm kontrollü `schema_migrations` mekanizması ile yönetilir:

- **v1 (Initial Schema):** `users`, `user_profiles`, `user_programs`, `user_cities`, `user_qualification_codes`, `qualification_sources`, `qualifications`, `jobs`, `job_positions`, `job_position_qualifications` tabloları ve indeksleri.
- **v2 (Program Link):** `user_programs.qualification_code` sütunu kaldırıldı; nitelik kodları `user_qualification_codes.program_id` (FK) ile doğrudan ilgili programa bağlandı.
- **v3 (Multi-record KPSS):** Çoklu KPSS sınav kaydı için `user_kpss` tablosu eklendi; eski profiller türü `NULL` olarak aktarıldı.
- **v4 (Advertisement Title):** İlan numarası ve alt-pozisyon başlığını içeren `advertisement_title` sütunu `job_positions` tablosuna eklendi.
- **v5 (Job Metadata and Links):** `jobs` tablosuna `ilan_no`, `ilan_turu`, `birim_adi`, `edevlet_url` ve `apply_url` (başvuru linki) sütunları eklendi. Veritabanından okunan ilanların Telegram kartlarında İlan No, e-Devlet Başvurusu ve Başvuru Bağlantısı alanlarının doğru görüntülenmesi sağlandı.

### İlan Güncelleme (Upsert) Davranışı
`JobRepository.upsert_job_detailed` (ve `import-real` / `import-fixture`) mevcut ilanı `source_job_id` ile eşleyip alan düzeyinde karşılaştırır:
- Aynı ilan için ikinci satır oluşturulmaz; metadata (`ilan_no`, `ilan_turu`, `birim_adi`, `edevlet_url`, `apply_url`), başlık, kurum, başvuru tarihleri ve link değiştiyse (ya da yeni dolduysa) satır güncellenir. Pozisyonlar aynı olsa bile bu alanlar güncellenir.
- Gelen boş değer, mevcut dolu değerin üzerine yazılmaz.
- Pozisyonlar `source_position_id` ile eşleşir: değişen pozisyon yerinde güncellenir, yeni pozisyon eklenir, aynı olan pozisyona dokunulmaz (satır kimlikleri sabit kalır).
- Kaynakta artık görünmeyen pozisyonlar **silinmez**; yalnızca çıktıda `kaynakta yok: N` olarak raporlanır.
- `updated_at` yalnızca gerçekten bir şey değiştiyse güncellenir.
- `import-real` çıktısı sonucu açıkça belirtir: `[oluşturuldu]`, `[güncellendi (değişen alanlar: ...)]` veya `[değişiklik yok]`.

Şemayı manuel oluşturmak için:
```powershell
python -c "from kamudan.database import init_db; init_db()"
```

---

## 📚 Nitelik Kodları Sözlüğü ve İçe Aktarma
Bot, `data/` klasöründeki resmi CSV dosyalarını kullanır:
- `nitelik_ortaogretim.csv` (158 satır)
- `nitelik_onlisans.csv` (316 satır)
- `nitelik_lisans.csv` (524 satır)
- Toplam: **998** nitelik kaydı.

Nitelik kodlarını veritabanına aktarmak için:
```powershell
python -m kamudan.cli import-qualifications
```

---

## 🤖 Botu Başlatma ve Durdurma

### Başlatma:
```powershell
python -m kamudan.bot
```

### Durdurma:
- Konsolda `Ctrl+C` tuşlarına basarak düzgünce (graceful shutdown) kapatabilirsiniz.
- **Çakışma Güvenliği (telegram.error.Conflict):** Başka bir bot kopyası aynı token ile çalışmaya başlarsa, bot traceback basmaz; tek satır `"Başka bir bot kopyası çalışıyor, bu kopya kapatılıyor"` uyarısı verir ve art arda 3 Conflict hatasından sonra sonsuz döngüye girmeden kendini otomatik olarak kapatır.

---

## 💬 Kullanıcı Komutları ve Etkileşim

| Komut | Açıklama |
|---|---|
| `/start` | Botu başlatır, tanıtım mesajı ve ana menü butonlarını gösterir. |
| `/profil` | Adım adım profil oluşturma sihirbazını başlatır. |
| `/durum` | Mevcut profil özetini gösterir ve alan bazlı modüler düzenleme butonları sunar. |
| `/ilanlar` | Kullanıcının profiline göre eşleşen, doğrulanamayan ve uyumsuz ilanları listeler (Kariyer Kapısı + SBB aktif ilanlar). |
| `/ozet` | Eşleşen, son 7 günde açılan, yaklaşan ve "… olsaydı başvurabilirdin" özet bültenini gösterir. |
| `/analiz` | SBB aktif ve 2020–2026 arşiv ilanlarının mevsimsel yoğunluk, kurum ve KPSS taban puan analizini gösterir (`/analiz 2025`). |
| `/kurum` | Belirli bir kurumun aktif ilanlarını ve geçmiş yıllarda hangi aylarda ilan açtığını listeler (`/kurum sağlık bakanlığı`). |
| `/takvim` | Son başvuru tarihlerini Google, Apple ve Samsung Takvim uyumlu `.ics` olarak dışa aktarır. |
| `/not` | İlanlara eklenen kişisel başvuru takip notlarını listeler. |
| `/bildirim` | Otomatik yeni ilan, 48 saat hatırlatıcısı, ilan değişiklik bildirimi ve bülten ayarlarını yönetir. |
| `/yardim` | Kullanım kılavuzunu, eşleştirme ilkelerini ve komut listesini açıklar. |
| `/iptal` | Devam eden profil veya düzenleme akışını sonlandırır. |

---

## 👤 Profil Oluşturma ve /durum ile Yönetim

### 1. `/profil` Sihirbazı
1. **Eğitim Düzeyi:** Ortaöğretim, Ön Lisans veya Lisans seçimi.
2. **Bölüm Adı:** Metin olarak yazılır. Sistem nitelik tablosunda arar:
   - Kod bulunursa adaya onaylatır.
   - Bulunamazsa benzer bölümleri önerir veya boş geçme imkanı tanır.
   - İkiden fazla bölüm eklenebilir ("Başka bölüm ekle" / "Devam").
3. **KPSS Kayıtları:** Çoklu kayıt eklenebilir (`Yıl Tür Puan`, örn: `2024 P93 82.5` veya `2026 P3`). Puan isteğe bağlıdır.
4. **Genel İlanlar İzni:** 2001 / 3001 / 4001 kodlu herhangi bir bölüm mezuniyetini kabul eden kadrolara izin verilip verilmeyeceği sorulur.
5. **Şehir Tercihleri:** "TÜM ŞEHİRLER" veya belirli iller (örn: `Ankara, İstanbul, Düzce`).

### 2. `/durum` Yönetim Menüsü
Mevcut profil bilgileri özet kart halinde gösterilir. Her alanın yanında bağımsız bir **"Değiştir"** butonu bulunur:
- Yalnızca tıklanan alanın akışı açılır, diğer profil bilgileri korunur.
- Yeni değer onaylanana kadar eski değer silinmez (atomik güncelleme).
- Eğitim düzeyi değiştirildiğinde mevcut bölümlerin geçersiz kalacağı açıkça bildirilir ve onay istenir.
- KPSS kayıtları için "Ekle", "Düzenle", "Sil" veya "Hepsini Kaldır" seçenekleri mevcuttur.

---

## 🛠️ Hafif Yönetim CLI (kamudan-cli)

KAMUDAN, veritabanı denetimi ve veri aktarımı için dahili bir CLI sunar:

### 1. `status` (Salt Okunur Durum İncelemesi)
Veritabanına hiçbir şey yazmadan durumunu, şema sürümünü, nitelik kod sayılarını ve ilan/pozisyon durumunu gösterir:
```powershell
# Varsayılan KAMUDAN_DB için:
python -m kamudan.cli status

# Özel bir DB dosyası için:
python -m kamudan.cli status --db data/demo.sqlite3
```

### 2. `import-qualifications` (Nitelik Kodlarını Yükleme)
```powershell
python -m kamudan.cli import-qualifications
```

### 3. `show-fixture` (Yan Yana Karşılaştırma Tablosu)
Ham JSON fixture verisini ayrıştırıcı çıktıları ve örnek profillerle konsolda Markdown tablosu olarak karşılaştırır.
- Parametreler: `file` (İlan fixture JSON dosya yolu).
```powershell
python -m kamudan.cli show-fixture tests/fixtures/ornek_ilan_pozisyonlari.json
```

### 4. `import-fixture` (Demo Fixture İçe Aktarma)
Demo veya test için ilan fixture dosyasını ayrıştırıp belirtilen test/demo veritabanına kaydeder. Hedef veritabanı üretim DB (`KAMUDAN_DB`) ise işlem güvenlik korumasıyla engellenir.
- Parametreler:
  - `file`: İçe aktarılacak JSON fixture dosyası (zorunlu konumsal).
  - `--db`: Hedef SQLite veritabanı yolu (zorunlu; üretim DB kabul edilmez).
  - `--write`: Veritabanına gerçekten yazar (varsayılan: kuru çalışma / dry-run).
```powershell
# Kuru çalışma (dry-run):
python -m kamudan.cli import-fixture tests/fixtures/ornek_ilan_pozisyonlari.json --db data/demo.sqlite3

# Gerçekten demo veritabanına yazma:
python -m kamudan.cli import-fixture tests/fixtures/ornek_ilan_pozisyonlari.json --db data/demo.sqlite3 --write
```

### 5. `parse-real` (Gerçek Kaynak JSON Ayrıştırma ve Tablo Çıktısı)
Kariyer Kapısı herkese açık API'sinin ham JSON çıktılarını (liste, altilanlar, onizleme) çevrimdışı ayrıştırır ve yapılandırılmış konsol tablosu olarak döker:
```powershell
# Alt ilanlar tablosu (18 pozisyon detayı):
python -m kamudan.cli parse-real altilanlar tests/fixtures/gercek/altilanlar_duzce.json

# Liste yanıtı:
python -m kamudan.cli parse-real liste tests/fixtures/gercek/liste_yaniti.json
```

### 6. `import-real` (Gerçek Kaynak İlanlarını İçe Aktarma)
Kariyer Kapısı liste, altilanlar ve (varsa) onizleme JSON dosyalarını ayrıştırarak test/demo veritabanına aktarır. `--ilan-guid <guid>` parametresi ile belirli bir ilan doğrudan hedeflenebilir. Verilmezse liste içindeki tek kurum eşleşmesi otomatik kullanılır; birden fazla veya hiç aday yoksa adaylar listelenerek hata verilir. **Üretim koruması** nedeniyle hedef `--db`, ayarlı `KAMUDAN_DB` ile aynıysa kesinlikle engellenir. Kuru çalıştırma (dry-run) varsayılandır; yazmak için `--write` gerekir:
```powershell
# Otomatik eşleşme ile içe aktarma:
python -m kamudan.cli import-real --liste tests/fixtures/gercek/liste_yaniti.json --altilanlar tests/fixtures/gercek/altilanlar_duzce.json --db data/demo.sqlite3 --write

# Belirli bir ilan GUID'i belirterek:
python -m kamudan.cli import-real --liste tests/fixtures/gercek/liste_yaniti.json --altilanlar tests/fixtures/gercek/altilanlar_duzce.json --ilan-guid 9a12db48-03c8-46f2-8276-adfec8e26efa --onizleme tests/fixtures/gercek/onizleme_duzce.json --db data/demo.sqlite3 --write
```

### 7. `fetch-live` (Canlı Çekme Komutu - Elle, Salt Okunur, Yavaş)
Kariyer Kapısı'nın herkese açık API uç noktalarını (`GetIseAlimPage`, `GetIlanPreviewPublic`, `GetAltIlanInfoByIlanIdPublic`) **ELLE**, kontrollü ve nazik şekilde çağırarak ham yanıtları önbelleğe kaydeden ve ayrıştırıcı + upsert hattından geçiren yönetim aracıdır.

> [!IMPORTANT]
> **Kullanım Koşulları ve Sorumluluk:**
> Kariyer Kapısı platformunda `robots.txt` bulunmamakta (HTTP 404) ve görünür bir kullanım koşulları bağlantısı yer almamaktadır. Bu komut **yalnızca kişisel, düşük hacimli ve elle çalıştırma** için tasarlanmıştır. Kullanıcı, ilgili kamu portalının güncel kullanım koşullarını bizzat kontrol etmekle yükümlüdür.
> 
> Sistemde **otomatik periyodik tarama (daemon/cron), zamanlayıcı ve kullanıcılara bildirim gönderme mekanizmaları KAPALIDIR / YOKTUR**.

**Güvenli Varsayılanlar:**
- `--confirm-live` bayrağı verilmedikçe hiçbir ağ çağrısı yapılmaz (kuru çalışma, yapılacakları açıklar).
- İstekler kesinlikle ardışıktır; her istek arasında **en az 3 saniye** beklenir; zaman aşımı 20 saniyedir; otomatik yeniden deneme yoktur.
- HTTP 403, 429 veya 5xx durumlarında işlem **hemen durur**, o ana kadar alınanlar önbelleğe kaydedilir. HTTP 404 durumunda yalnızca o ilan atlanır.
- Dürüst `User-Agent`: `"KAMUDAN-personal/0.1 (kisisel kullanim, manuel calistirma)"`.
- Son başarılı çekimden sonra **30 dakika** bekleme süresi uygulanır (aşmak için `--force`).
- Varsayılan filtreler: Yalnızca "Sözleşmeli Personel İlanları", "A Grubu Memur (Kariyer Meslek)", "B Grubu Memur" ve son başvuru tarihi geçmemiş ilanlar seçilir.
- `--max-ilan N` varsayılan 3, en fazla 10'dur.
- **Kayıtlı İlanları Atlama:** Hedef veritabanı (`--db`) belirtilmişse, liste yanıtı alındıktan sonra ve detay isteklerinden önce veritabanındaki `jobs` tablosu salt okunur modda (`mode=ro`) taranır ve kayıtlı olan ilanlar atlanır. `--max-ilan` sınırı yalnızca yeni ve uygun ilanlar için uygulanır; kayıtlı ilanlar sınırı tüketmez. Okuma işlemi için `--allow-production` gerekmez; dosya içeriği ve değiştirilme zamanı değişmez; dosya veya tablo yoksa uyarı verilerek kayıtlı ilan yok sayılır.
- **Yenileme Modu (`--yenile`):** Belirtildiğinde kayıtlı ilanlar atlanmaz ve detayları tekrar çekilerek işlenir; özette "Yenileme modu: açık" uyarısı verilir.
- **Özet Tablosu ve Atlama Gerekçeleri:** Çekim özetine `Listedeki ilan: N`, `Zaten kayıtlı: N`, `Yeni ve uygun: N`, `Çekilecek: N` sayaçları eklenir. Ardından atlanan her ilan için tek satır gerekçe listelenir (`Tür uyuşmuyor`, `Süresi geçmiş`, `Zaten kayıtlı` veya `Azami ilan sınırı`). Toplam atlanan + çekilecek = listedeki ilan sayısıdır.
- Ham yanıtlar `data/raw_cache/<YYYYMMDD-HHMMSS>/` altına kaydedilir (`liste.json`, `<guid>_onizleme.json`, `<guid>_altilanlar.json`).
- Yanıt gövdeleri asla loglanmaz; yalnızca durum kodu, süre ve bayt sayısı loglanır.
- Varsayılan olarak DB'ye yazmaz; `--write --db <test_db>` ile test DB'ye yazar. Hedef veritabanı üretim DB ise (`KAMUDAN_DB` veya `kamudan.sqlite3`), yazma işlemi varsayılan olarak kesinlikle reddedilir.
- **Üretim DB'ye Kontrollü Aktarım (`--allow-production`):** Üretim veritabanına aktarım için `--allow-production` bayrağı zorunludur. Bu bayrakla çalıştırıldığında hedef veritabanının şema sürümünün v5 olduğu doğrulanır (v5 değilse işlem durdurulur); yazmadan hemen önce aynı dizine zaman damgalı otomatik bir yedek kopya (`kamudan.sqlite3.yedek-YYYYMMDD-HHMMSS`) alınarak boyutu teyit edilir; eklenecek yeni ilan ve pozisyon sayıları özetlenerek onay istenir (`--yes` ile atlanabilir) ve aktarım sonrası güncel durum sayaçları dökülür.
- `--from-cache <klasör>` ile önbellekteki dosyalar ağ çağrısı olmaksızın çevrimdışı işlenebilir. Önbellek modunda atlama yapılmaz ve `--max-ilan` açıkça belirtilmedikçe klasördeki tüm ilanlar işlenir; açıkça verilirse sınır uygulanır ve sayaçlar dürüst raporlanır ("Önbellekte N ilan, M işlendi").

```powershell
# Kuru çalışma (ağ yok):
python -m kamudan.cli fetch-live

# Canlı çekme (salt okunur analiz, en çok 3 yeni ilan):
python -m kamudan.cli fetch-live --confirm-live

# Canlı çekme ve test veritabanına yazma (kayıtlı olanları atlar):
python -m kamudan.cli fetch-live --confirm-live --max-ilan 2 --write --db data/test_live.sqlite3

# Kayıtlı ilanları da atlamadan yenilemek için (--yenile):
python -m kamudan.cli fetch-live --confirm-live --yenile --max-ilan 2 --write --db data/test_live.sqlite3

# 30 dakikalık bekleme süresini aşma:
python -m kamudan.cli fetch-live --confirm-live --force

# Çevrimdışı önbellekten test veritabanına aktarma (klasördeki tüm ilanlar):
python -m kamudan.cli fetch-live --from-cache data/raw_cache/20261027-103934 --write --db data/test_live.sqlite3
```

### 9. `fetch-sbb` ve `sbb-analiz` (SBB Kamu İlan Aktif + 2020–2026 Arşiv & Geçmiş Analiz)
`https://kamuilan.sbb.gov.tr/` portalındaki aktif ilanları ve 2020–2026 arşiv ilanlarını nazik, güvenli ve Kariyer Kapısı ile çapraz tekilleştirmeli olarak çeker; çok kadrolu PDF tablolarını `pdfplumber` ile pozisyon bazında böler:
- **Güvenlik:** Varsayılan mod dry-run'dır (`--confirm-live` olmadan ağa çıkmaz), 30 dk cooldown (`sbb_status.json`), HTTP 403/429/5xx'te anında durma ve üretim DB için `--allow-production --yes` + otomatik zaman damgalı yedek zorunludur.
- **Kariyer Kapısı Çakışma Koruması:** Mevcut `kariyer_kapisi` kayıtlarının üzerine asla yazmaz; mükerrer SBB ilanlarını `skipped_duplicate_kk` olarak atlar.
- **Pasif Arşiv Kilidi:** `--arsiv` ile aktarılan tüm kayıtlar kesin olarak `is_active=False` kaydedilir ve otomatik bildirim servisini asla tetiklemez.

```powershell
# Kuru çalışma (ağ yok):
python -m kamudan.cli fetch-sbb --max-ilan 15

# Aktif SBB ilanlarını önbellekten üretim DB'ye güvenli aktar (otomatik yedekli):
python -m kamudan.cli fetch-sbb --from-cache data/raw_cache/sbb_tam_<ZAMAN> --write --db data/kamudan.sqlite3 --allow-production --yes

# 2025 arşiv ilanlarını yalnızca metadata olarak pasif aktar:
python -m kamudan.cli fetch-sbb --arsiv --yil 2025 --metadata-only --confirm-live --write --db data/test_arsiv.sqlite3

# Salt-okunur genel analiz, yıl filtresi, kurum geçmişi veya JSON çıktı:
python -m kamudan.cli sbb-analiz --db data/kamudan.sqlite3
python -m kamudan.cli sbb-analiz --db data/kamudan.sqlite3 --yil 2025
python -m kamudan.cli sbb-analiz --db data/kamudan.sqlite3 --kurum "sağlık bakanlığı"
python -m kamudan.cli sbb-analiz --db data/kamudan.sqlite3 --json
```

### 8. `explain` (Salt Okunur Pozisyon Eşleştirme Açıklayıcısı)
Veritabanındaki tüm pozisyonları, kayıtlı veya geçici bir kullanıcı profiline göre değerlendirerek konsolda UTF-8 düz metin tablosu halinde listeler.
- **Kayıtlı Profil Yükleme:** Botun `/ilanlar` işleyicisinin kullandığı repository yöntemi (`UserRepository.get_profile`) ile birebir aynı yoldan profili eksiksiz yükler (öğrenim seviyesi, programlar, nitelik kodları, KPSS kayıtları, şehir ve genel ilan tercihleri). Veritabanında tek kullanıcı varsa `--telegram-id` belirtilmeden bayraksız çalıştırıldığında o profil otomatik seçilir; birden fazla kullanıcı varsa kullanıcılar listelenerek `--telegram-id` istenir; kullanıcı yoksa açık bir hata verilir.
- **Profil Başlığı ve Özet Sayaç:** Tablo çıktısından önce kullanılan profilin tüm parametrelerini ve kaynağını (`kayıtlı: telegram-id X` veya `bayraklardan`) özetleyen net bir başlık bloğu, tablonun sonunda ise toplam ve durum bazında özet sayaç satırı dökülür (`Toplam: N | EŞLEŞİYOR a | BELİRSİZ b | UYUMSUZ c`).
- **Durum Süzgeci (`--durum`):** Sonuçları belirli durumlara göre filtrelemek için virgülle ayrılmış büyük/küçük harf duyarsız `--durum EŞLEŞİYOR,BELİRSİZ` bayrağı desteklenir (varsayılan tümü).
- **Sessiz Hata Politikası:** Kod tabanında programlama hatalarını yutan `except Exception: pass` blokları kaldırılmıştır; beklenmeyen hatalar yutulmaz, `logger.warning` ile PII/token içermeksizin hata tipi kaydedilir ve açık Türkçe hata mesajıyla sonlandırılır.
- **Parametreler:** `--db <yol>` (zorunlu), `--telegram-id / --id <id>` (DB'den profil seçimi), `--durum` (durum süzgeci) veya geçici profil geçersiz kılma bayrakları: `--seviye` (ortaogretim/onlisans/lisans), `--program "Bölüm Adı"`, `--kpss YIL:TUR:PUAN` (tekrarlanabilir), `--genel evet|hayir`.
- **Bot Tutarlılığı:** Geçici profili botun kayıt akışıyla birebir aynı mantık ve fonksiyonlarla (`build_profile_from_specs`) kurar; program adından nitelik kodlarını çözer, genel nitelik kodunu (2001/3001/4001) otomatik atar ve şehir tercihini tümü yapar.
- **Salt Okunur ve Güvenli:** Veritabanını kesinlikle salt okunur (`mode=ro`) açar; şema migrasyonu çalıştırmaz; şema v5 değilse açık bir Türkçe mesajla işlemi reddeder; DB'ye profil yazmaz.
- **Çıktı Sütunları:** `İlan Kısa Adı | Pozisyon Başlığı | Durum | Gerekçe`. Pozisyon başlığı sütunu terminal okunabilirliği için en fazla 70 karakterle sınırlandırılır (`...` ile kesilir). Genel ilan tercihi yüzünden gizlenen pozisyonlarda durum sütununda gerçek durum (`EŞLEŞİYOR`/`BELİRSİZ`/`UYUMSUZ`) gösterilirken gerekçenin başına `[gizli: genel ilan tercihi]` öneki eklenir.
```powershell
# Tek kayıtlı profil bulunan veritabanında doğrudan (bayraksız):
python -m kamudan.cli explain --db data/test_live.sqlite3

# Eşleşen veya belirsiz pozisyonları süzerek:
python -m kamudan.cli explain --db data/test_live.sqlite3 --durum EŞLEŞİYOR,BELİRSİZ

# Kayıtlı Telegram profili belirterek:
python -m kamudan.cli explain --db data/test.sqlite3 --telegram-id 12345678

# Geçici profil bayrakları ile değerlendirme:
python -m kamudan.cli explain --db data/test.sqlite3 --seviye onlisans --program "Anestezi" --kpss 2024:P93:85.63 --genel hayir
```

---

## 🧪 Test Paketi ve Kalite Kontrol

Tüm modüller kapsamlı birim ve entegrasyon testleriyle doğrulanmıştır:
```powershell
# Tam test paketini çalıştırın:
python -m pytest

# Detaylı çıktı ile:
python -m pytest -v
```

Mevcut testler; profil akışlarını, `/durum` konuşmalarını, `tests/fixtures/gercek/` altındaki **39 gerçek Kariyer Kapısı kurum çifti (80 JSON dosyası)** ve sentetik pozisyonların eşleşme kurallarını, Türkçe tarih ve link biçimlerini, gerçek önizleme entegrasyonunu, HTML kaçırma güvenliklerini, token maskelemeyi, CLI işlemlerini (`status`, `fetch-live`, `explain`, `import-fixture`, `import-real`), bot-explain tutarlılığını, kart başlığı numara temizliğini, tek satır kontrol edilmeyen şartlar özetini, inline "Şartların tamamı" detay dökümünü, KPSS min puan / YDS sızıntı korumalarını, çok düzeyli öğrenim desteğini ve başlık tabanlı kapsam daraltmasını denetler (**230 / 230 test**, 34 test dosyası; şema `v5`, 998 ÖSYM nitelik kodu, güncel üretim DB: `53` ilan / `32` aktif / `201` pozisyon).

---

## 🔒 Loglama ve Gizlilik Koruması
- `SensitiveDataFilter` log filtresi, konsola veya dosyaya yazılan loglardaki Telegram Bot Token (`\d{8,12}:[A-Za-z0-9_-]{30,45}`) ve gizli anahtarları otomatik olarak yakalar ve `[REDACTED_BOT_TOKEN]` ile maskeler.
- Hassas kullanıcı verileri veya token'lar loglarda açık metin olarak asla yer almaz.

---

## 💾 Veritabanı Yedekleme ve Geri Yükleme

### Sıcak Yedek Alma (Hot Backup):
SQLite çalışırken güvenli ve tutarlı bir kopya almak için SQLite `.backup` API'si veya komut satırı kullanılır:
```powershell
# PowerShell ile güvenli kopya:
sqlite3 data/kamudan.sqlite3 ".backup 'data/kamudan_backup.sqlite3'"
```

### Geri Yükleme:
```powershell
# Bot çalışmıyorken yedeği geri yükleyin:
Copy-Item data/kamudan_backup.sqlite3 data/kamudan.sqlite3 -Force
```
Yedekten dönülen veritabanı, bot başlatıldığında `schema_migrations` sayesinde mevcut şema sürümünü otomatik tanır.

---

## 🧪 Demo ve Test Veritabanı Kullanımı
Geliştirme veya deneme yaparken üretim veritabanına zarar vermemek için geçici demo veritabanı kullanılabilir:

```powershell
# 1. Demo DB'ye gerçek kaynak verilerini yazın
python -m kamudan.cli import-real --liste tests/fixtures/gercek/liste_yaniti.json --altilanlar tests/fixtures/gercek/altilanlar_duzce.json --db data/demo.sqlite3 --write

# 2. Ortam değişkenini demo veritabanına yönlendirin
$env:KAMUDAN_DB = "data/demo.sqlite3"

# 3. Durumu kontrol edin
python -m kamudan.cli status

# 4. Botu demo veritabanıyla çalıştırın
python -m kamudan.bot
```

---

## 🛡️ Güvenlik Notları
1. **Gizli Bilgiler:** `.env` ve `*.sqlite3` dosyaları `.gitignore` kapsamında olup sürüm kontrolüne (git) dahil edilmez.
2. **Kendiliğinden Mesaj Göndermeme:** Botta kullanıcı talebi haricinde kendiliğinden mesaj atan bildirim servisi, arka plan yayıncısı veya cron görevi bulunmamaktadır. Bot yalnızca kullanıcı komutlarına ve inline buton tıklamalarına yanıt verir.
3. **SQL Injection Koruması:** Veritabanı katmanında hiçbir SQL sorgusu string birleştirme ile oluşturulmaz; daima `?` yer tutucuları ve parametrik tuple'lar kullanılır.
4. **HTML Kaçırma (XSS Koruması):** Telegram HTML formatlamasında kullanıcı ve kaynak metinleri `html.escape()` fonksiyonundan geçirilir.
5. **Üretim Veritabanı Koruması:** Test veya fixture verisi aktaran komutlar (`import-fixture`, `import-real`), yapılandırılmış `KAMUDAN_DB` yoluna yazmayı kesinlikle engeller.

---

## ⚠️ Bilinen Sınırlamalar
1. **Kurum Alımlarında Nitelik Kodu Bulunmaması ve Metin Tabanlı Çözümleme:**
   Kurumların kendi açıktan alımlarında ÖSYM nitelik kodları yer almaz (bu kodlar yalnızca ÖSYM merkezi yerleştirmelerinde bulunur). Eşleştirme ilan metnine ve program adlarına dayanır. Kod yalnızca metinden kesin ve güvenli biçimde türetilebiliyorsa (örn. genel lise için 2001, önlisans için 3001, lisans için 4001) üretilir; aksi halde ilgili koşul `UNRESOLVED` kalır. Asla kod uydurulmaz.
2. **Çözülemeyen Çoklu Program Listesi Kararı:**
   İlan metninde birden fazla bölüm adı eksiksiz ayrıştırılmış ancak resmi bir nitelik koduna çözülememişse (örn. Büro Personeli): adayın onaylanmış programı listede tam eşleşiyorsa `EŞLEŞİYOR` ("program adı eşleşti: X"); program adı listedeki bir programla kısmen örtüşüyorsa veya liste ayrıştırması güvenilir değilse temkinli kalınarak `BELİRSİZ`; adayın hiçbir bölümü listedeki program adlarıyla örtüşmüyorsa (normalize tam eşleşme veya ortak anlamlı kök yoksa) pozisyon doğrudan `UYUMSUZ` olarak değerlendirilir ("Bölümünüz ilandaki program listesinde yok"). Bu kural "Doğrulanamayanlar" listesinin gereksiz şişmesini önler.
3. **Kesin Pozisyon Kimliği Politikası:**
   Kariyer Kapısı alımlarında üst düzey ilan kimliği olarak `source_job_id = ilan guid`, her pozisyon için ise `source_position_id = "{ilan guid}:{degerlemeAsamalariGuid}"` kesin politikası uygulanır. Her iki GUID de Kariyer Kapısı API yanıtlarında deterministiktir.
4. **Yükseköğretim Kurumlarından Mezun Olmama Şartı:**
   Ortaöğretim düzeyindeki bazı destek personeli kadrolarında yer alan *"İlan tarihi itibariyle Yükseköğretim kurumlarının herhangi bir programından mezun olmamak"* şartı, adayın önlisans, lisans veya yüksek lisans eğitimi bulunması durumunda pozisyonu doğrudan **`UYUMSUZ`** yapar; gerekçe kartlarda ve detay görünümünde açıkça belirtilir.
5. **Kontrol Edilmeyen Şartlar (Cinsiyet, Yaş, Özel Güvenlik, vb.):**
   Kullanıcı profilinde şu an için yaş ve cinsiyet alanları tutulmadığından; cinsiyet, yaş, boy-kilo, askerlik, dövme, özel kanun şartları (örn. 5188 sayılı Özel Güvenlik Kanunu), sağlık/vardiya ve örgün öğrenci olmama gibi koşullar bot tarafından otomatik denetlenemez (eşleşme durumunu değiştirmez). Kartlarda bu kategoriler `📋 Kontrol edilmeyen:` satırında özetlenir, kritik şartlar varsa `⚠️ Başvurmadan önce kendiniz kontrol edin:` satırı basılır ve adayın incelemesi için inline `📋 Şartların tamamı` düğmesiyle tam döküm sunulur.
6. **KPSS Yıl Kuralı:**
   Lisans KPSS her yıl yapılmakla birlikte B grubu alımlarda çift yıllar (2024, 2026), önlisans ve ortaöğretim ise yalnızca çift yıllarda geçerlidir. İlanın aradığı yıl ile kullanıcının sınav yılı bu kurallara göre kıyaslanır. İlanda sınavsız aşama (`sinavsizAsama=1`, örn: Eczacı kadroları) varsa KPSS zorunluluğu aranmaz (`kpss_required = False`).
7. **KPSS En Düşük Puan Eşiği:**
   İlan metninde taban puan koşulu varsa (örn: "2024 KPSS P94 puan türünden 55 ve üzeri puan almış olmak"), kullanıcının ilgili yıl/tür kaydındaki puanı bu eşiğin altındaysa pozisyon `UYUMSUZ` ("KPSS puanınız ilanın aradığı en az puanın altında"), adayın profilinde puan girilmemişse `BELİRSİZ` olarak sonuçlandırılır.
8. **Öğrenim Düzeyi Hiyerarşisi:**
   İlandaki program listesi resmi nitelik tablosuyla eşleştirilemese dahi, ilanın aradığı asgari öğrenim düzeyi (ortaöğretim < önlisans < lisans < yüksek lisans) ayrıştırılır. Adayın öğrenim düzeyi ilanın asgari düzeyinin altındaysa pozisyon doğrudan `UYUMSUZ` yapılır ("İlan lisans düzeyi istiyor, profiliniz ön lisans").
9. **Yeni Kontrol Edilmeyen Şart Kategorileri (Deneyim, Yabancı Dil, ALES, Sertifika):**
   İlan metnindeki tecrübe/deneyim ("en az N yıl mesleki tecrübe"), yabancı dil (YDS/e-YDS puanı), ALES gereksinimleri ve güvenlik soruşturması şartları ayrıştırılır. Bu şartlar adayın profilinde henüz bulunmadığından eşleşme durumunu değiştirmez; ancak özet kartta (`📋 Kontrol edilmeyen`, `⚠️ Başvurmadan önce kendiniz kontrol edin`) ve "Şartların tamamı" detay görünümünde adayın dikkatine açıkça sunulur.
10. **Sıralama Formüllü İlanlar ve BDDK (c) Bendi (Aşama 11.5):**
    Sözleşmeli bilişim personeli alımlarında (BDDK, TAK Bilişim, Galatasaray) KPSS puanı olmayanların puanı 70 kabul edildiğinden KPSS elenme şartı değil sıralama ölçütüdür; bu pozisyonlarda KPSS uyumsuzluk üretmez, sıralama kuralı kontrol edilmeyen listesine eklenir. BDDK ve Galatasaray ilanlarındaki geniş kapsamlı (c) bendi uyarınca (b) listesinde olmayan lisans adayları UYUMSUZ değil, `BELİRSİZ` ("İlanın (c) bendi kapsamında olabilir; ilan metnini okuyun") değerlendirilir. Ön lisans adayları için lisans şartı nedeniyle UYUMSUZ kararı değişmez.
11. **BDDK Ücret Tavanı Ayrımı, Kart Gösterimi ve Üretim DB Koruması (Aşama 12):**
    BDDK sözleşmeli bilişim alımlarında 3 kat ücret tavanlı pozisyonlar (b) bendi dışındaki lisans mezunları için `UYUMSUZ`, 2 kat tavanlı pozisyonlar ise açık uçlu (c) bendi kapsamında değerlendirilerek `BELİRSİZ` sonuçlandırılır; (b) mezunları için pozisyonlar `EŞLEŞİYOR` kalır. Sıralama formüllü ilanlarda Telegram kartındaki "Eşleşen Alanlar" satırında KPSS puanı yerine `"Sıralama puanı (eleme ölçütü değil)"` gösterilir. Canlı çekilen verilerin üretim veritabanına aktarımı için `--allow-production` bayrağı zorunludur; şema v5 kontrolü, otomatik zaman damgalı yedekleme ve onay istemi işletilir.
12. **/ilanlar Süresi Dolmuş İlanların Sunumu (Aşama 13.1):**
    Başvuru süresi dolmuş ilanlar arka planda listeleme dışı bırakılmaya devam eder (`is_job_expired`); ancak kullanıcı arayüzünü sadeleştirmek amacıyla sayfa başındaki `ℹ️ N süresi dolmuş ilan gizlendi.` bilgi satırı kaldırılmıştır. Kullanıcının profiline uygun ilan bulunamadığında gösterilen boş sonuç mesajında süresi dolmuş ilanlardan bahsedilmez ("Profilinize uygun ilan bulunamadı.").
13. **Canlı Çekimde Kayıtlı İlanları Atlama ve `--yenile` Kısıtı (Aşama 14):**
    `fetch-live` komutu hedef veritabanında (`--db`) zaten kayıtlı olan ilanları salt okunur modda (`mode=ro`) tespit eder ve detay isteklerini yapmadan atlar; `--max-ilan` kotası yalnızca yeni ve uygun ilanlar için tüketilir. **Kayıtlı İlanlar `--yenile` Olmadan Güncellenmez:** Veritabanında kayıtlı bir ilanın son başvuru tarihi, metni veya pozisyonları kaynakta değişmiş olsa dahi, komut açıkça `--yenile` bayrağı ile çalıştırılmadığı sürece bu ilan atlanır ve yerel veritabanı güncellenmez.
14. **Ek PDF / Kılavuz Tablosundaki Mezuniyet Şartlarının Çözülememesi:**
    Kariyer Kapısı ilan metninde bölüm listesi yazılmayıp "öğrenim şartları ekteki tabloda / kılavuzda yer almaktadır" şeklinde ek PDF tablosuna veya harici bir bağlantıya atıf yapılan ilanların mezuniyet alanları otomatik ayrıştırıcı tarafından çözülemez; ilgili pozisyonun eğitim koşulu temkinli olarak `UNRESOLVED` (`BELİRSİZ`) işaretlenir.
15. **Otomatik Denetlenmeyen Kişisel ve Özel Koşullar:**
    Kullanıcı profil modelinde yer almadığı için; cinsiyet, boy/kilo endeksi, 5188 sayılı Özel Güvenlik Kanunu şartları (özel güvenlik kimlik kartı, silahlı/silahsız), yaş sınırları, vardiyalı çalışma / sağlık kurulu raporu ve örgün öğrenci olmama şartları bot tarafından otomatik denetlenmez ve eşleşme durumunu etkilemez. Adayın bu şartları kartlardaki `📋 Kontrol edilmeyen:` satırından ve `📋 Şartların tamamı` detay butonundan kendisinin incelemesi gerekir.
16. **Tarih ve Bitiş Süresi Değerlendirmesinde Farklı Davranışlar (Saat Dilimi ve Hassasiyet Ayrımı):**
    Sistemde ilan başvuru bitiş süreleri iki farklı modülde farklı kurallarla değerlendirilmektedir:
    - Bot tarafında ([`kamudan/handlers/ilanlar_handler.py`](file:///c:/Users/topuz/Desktop/kamudan/kamudan/handlers/ilanlar_handler.py#L577-L604) `is_job_expired`): Yalnızca tarihe (`YYYY-MM-DD`) ve UTC gününe bakar; saat bilgisini dikkate almaz. Bu nedenle bitiş saati 16:00 olan bir ilan o günün sonuna kadar (UTC gün bitimine dek) bot arayüzünde görünmeye devam eder.
    - Canlı çekme tarafında ([`kamudan/scrapers/live_fetcher.py`](file:///c:/Users/topuz/Desktop/kamudan/kamudan/scrapers/live_fetcher.py#L230-L248) `is_deadline_active`): Tam tarih ve saate (`YYYY-MM-DDTHH:MM:SS`), bilgisayarın yerel sistem saatine göre bakar. Bu nedenle saat 16:00'da biten bir ilan saat 16:00 geçtikten sonra `fetch-live` listesinde "Süresi geçmiş" olarak elenir ve atlanır.
    İki modül arasında saat dilimi dönüşümü (timezone-aware) ve ortak bir saat standardı bulunmamaktadır.
17. **Tek Kaynak Varsayımı (Kariyer Kapısı):**
    Sistem mimarisi ve veri adaptörleri şu aşamada tek kaynak olarak Kariyer Kapısı (CBİKO Kamu İşe Alım) API yapısını ve alan tanımlarını varsayar. Resmî Gazete veya kurumların kendi bağımsız başvuru portalları doğrudan taranmaz.
18. **Etkileşimli Üretim Onayında Büyük Harf Şartı (`EVET`):**
    `fetch-live --allow-production` ile üretim veritabanına veri aktarımı sırasında istenen güvenlik teyidi kesinlikle büyük harfle `EVET` olarak yazılmalıdır; küçük harfle "evet" veya başka bir girdi işlemi derhal iptal eder.
19. **Aşama 15 Gerçek İlan Sertleştirmesi ve Dürüst Sınırlar (15.0–15.9):**
    - Aşama 15 boyunca Kariyer Kapısı listesindeki **35 aktif ilanın tamamı** 4 parti halinde taranmış; alt ilanı bulunan **32 aktif ilan (116 yeni pozisyon)** otomatik yedek alınarak `data/kamudan.sqlite3` üretim veritabanına aktarılmıştır (güncel toplam: **53 ilan / 32 aktif / 201 pozisyon**, şema `v5`, `998` nitelik kodu). API'nin boş alt ilan listesi (`[]`) döndürdüğü **2 ilan** (İçişleri Bakanlığı, TCDD) ve tür dışı **1 ilan** (SPK Yurt Dışı) güvenle atlanmıştır.
    - Hardcoded `job_id`/kurum fallback'leri kaldırılıp saf metin/alan tabanlı deterministik mantığa geçilmiş; döngüsel import temizliği, HTML entity çözümü (`clean_bbcode`), dış yönetmelik/tablo atfı (`is_external_reference`) ve geniş disiplin şemsiyesi (`has_broad_umbrella`) temkinli `BELİRSİZ` mekanizması, çok düzeyli öğrenim (`accepted_education_levels`, örn. `2001/3001` ve `2001/3001/4001`), madde içi satır birleştirme (`_merge_wrapped_lines`), seviye bazlı önizleme KPSS filtreleme, YDS/YÖKDİL/ALES→KPSS taban puanı sızıntı koruması, parantezli/yazılı KPSS puanları ve tireli yıl aralıkları, paylaşımlı gövde metinlerinde başlık tabanlı akademik kapsam daraltması, rakamsız Türkçe yaş sınırı ayrıştırması ve `cli.py` kurum kısa adı kelime sınırı düzeltmesi eklenmiştir.
    - **Dürüst Sınırlar:** Kod uydurma yasağı gereği ÖSYM CSV sözlüğünde tek karşılığı olmayan fakülte adları (örn. İİBF, Siyasal Bilgiler), CSV dışı program veya tekil meslek dalı adları, yalnızca harici PDF tablolarına yönlendiren pozisyonlar (`is_external_reference`) ve API'nin boş alt ilan listesi döndürdüğü ilanlar dürüstçe `UNRESOLVED` / atlanan olarak bırakılır.

---

## 🌐 Web Uygulaması ve Docker ile Çalıştırma

KAMUDAN Web Uygulaması (`kamudan/web/`), mevcut Python/SQLite (şema `v9`) çekirdeğini, `MatchingEngine` eşleştirme motorunu, `SbbAnalyticsService` geçmiş analiz servisini ve gömülü SBB PDF görüntüleyiciyi (`/view/{job_id}`, `/pdf/{job_id}.pdf`) doğrudan yeniden kullanarak Telegram botuyla tam özellik paritesi sunar.

### Yerelde Çalıştırma (Geliştirme)
```powershell
# Sanal ortamı etkinleştirip bağımlılıkları kurun
pip install -r requirements.txt

# Web uygulamasını başlatın (varsayılan: http://127.0.0.1:8000)
uvicorn kamudan.web.app:app --reload
```

### Docker Compose ile Bot + Web Birlikte Çalıştırma
Ortak `./data:/app/data` dizini ve SQLite WAL (`PRAGMA journal_mode=WAL`, `busy_timeout=5000`) moduyla hem Web (`:8000`) hem Telegram Botu (`:8765`) tek komutla ayağa kalkar:
```powershell
docker compose up -d --build
```

### Web ↔ Telegram Hesap Eşleme (`/web`) ve Misafir Modu
1. **Misafir Modu (15 saniye):** Kayıt olmadan `/profil` üzerinden eğitim düzeyi, ÖSYM bölümü, KPSS ve şehir tercihlerinizi seçin; profil tarayıcınızda (`localStorage`) saklanır ve `/` İlan Gezgini `POST /api/jobs/evaluate` üzerinden anında değerlendirilir.
2. **Telegram Eşleme:** Telegram botunda `/web` yazarak 10 dakika geçerli 6 haneli tek seferlik kod alın ve Web'de **Telegram Bağla** ekranına girin (isterseniz mevcut misafir profilinizi de Telegram hesabınıza aktarabilirsiniz).
3. **Çift Yönlü Senkronizasyon:** Eşleme sonrası profil, favoriler (`Kaydet`/`Başvurdum`/`Gizle`), kişisel notlar ve Telegram bildirim ayarları aynı SQLite veritabanında iki yönlü senkronize edilir.

---

## 🚧 Tamamlanmamış İşler ve Yol Haritası
- **Otomatik Tarayıcı / Scraper (Crawler):** Kariyer Kapısı herkese açık API uç noktalarını (`GetIseAlimPage`, `GetAltIlanInfoByIlanIdPublic`, `GetIlanPreviewPublic`) periyodik olarak otomatik tarayıp yeni ilanları sisteme çeken arka plan servisi henüz yazılmamıştır (şu an elle çalıştırılan `fetch-live` ve çevrimdışı `import-real` CLI komutlarıyla çalışmaktadır).
- **Yeni İlan Bildirim Altyapısı (Push Notifications):** Kullanıcının isteğine bağlı olarak profiline uygun yeni bir ilan yayımlandığında bildirim gönderen asenkron kuyruk yapısı.
- **Doğal Dil İşleme (NLP/LLM Destekli Ayrıştırma):** Karmaşık ve standart dışı ilan metinlerindeki özel şartları daha yüksek doğrulukla ayrıştıran semantik analiz katmanı.

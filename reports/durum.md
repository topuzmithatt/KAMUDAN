# KAMUDAN Telegram Botu - Nihai Durum Raporu

**Tarih:** 26 Ekim 2026  
**Sürüm:** Aşama 8 Tamamlandı (Gerçek Kaynak Adaptörü - Çevrimdışı)  
**Git Sürümü:** Aşama 8 entegrasyonu  
**Genel Üretim Durumu (Production Status):** 🛑 **BLOCKED**

---

## 🛑 Üretim Durumu: BLOCKED

### Gerekçe:
KAMUDAN botunun mimarisi, veritabanı, kullanıcı profili yönetimi, deterministik eşleştirme motoru, arayüz kartları, güvenlik filtreleri, çevrimdışı Kariyer Kapısı API adaptörü ve CLI yönetim araçları %100 oranında tamamlanmış ve test edilmiştir (113 test). Ancak:
> **Sistemde henüz canlı ağ çağrısı yapan otomatik periyodik tarama/kazıma (crawler/scraper) servisi ve arka plan iş kuyruğu bulunmamaktadır.**

Aşama 8 ile Kariyer Kapısı'nın herkese açık üç API uç noktasına ait veri şeması (`GetIseAlimPage`, `GetAltIlanInfoByIlanIdPublic`, `GetIlanPreviewPublic`) için saf çevrimdışı adaptörler (`parse_list`, `parse_preview`, `parse_positions`, `adapt_real_job`) ve CLI araçları (`parse-real`, `import-real`) tamamlanmıştır. Ancak test/CI ortamında ağ çağrısı yasaktır ve canlı veri akışı için arka plan kazıma daemon'u henüz yazılmamıştır. Bu nedenle üretim durumu zorunlu olarak **BLOCKED** olarak kalmaya devam etmektedir.

---

## 📊 Özellik Durum Matrisi

### 1. Tamamlanan ve Test Edilen Özellikler (Done & Tested)
- **Çevrimdışı Gerçek Kaynak Adaptörü (Aşama 8):**
  - Kariyer Kapısı API liste (`parse_list`), önizleme (`parse_preview`) ve alt ilanlar (`parse_positions`) saf ayrıştırıcıları.
  - Kesin kimlik politikası: `source_job_id = ilan guid`, `source_position_id = "{ilan guid}:{degerlemeAsamalariGuid}"`.
  - BBCode (`[justify]`, `[size=..]`, vb.), `\u00A0` ve mükerrer boşluk temizliği; `ilanTuru` sonundaki virgülün temizlenmesi; ISO tarih standardizasyonu.
  - `sinavsizAsama=1` veya "KPSS şartı aranmamaktadır" ifadelerinde `kpss_required = False` tespiti (örn: Eczacı pozisyonu).
  - Yeni kontrol edilen şart: *"İlan tarihi itibariyle Yükseköğretim kurumlarının herhangi bir programından mezun olmamak"*. Ortaöğretim pozisyonunda bu şart varsa ve adayın önlisans/lisans/yüksek lisans eğitimi varsa pozisyon doğrudan `UYUMSUZ` olarak işaretlenir ve gerekçe kartta ve detayda gösterilir.
  - CLI `parse-real <liste|altilanlar|onizleme> <dosya>`: Ham JSON'u ayrıştırıp kod çıktısı olarak Markdown tablosu basma.
  - CLI `import-real`: Liste, alt ilanlar ve önizleme dosyalarını test DB'sine aktarma (üretim `KAMUDAN_DB` koruması ve `--write` zorunluluğu).
- **Veritabanı ve Şema Yönetimi:** SQLite3, transactional bağlantı yöneticisi, yabancı anahtar kısıtları (`PRAGMA foreign_keys = ON`), idempotent şema migrasyonları (v1 ilk şema, v2 program_id bağlantısı, v3 çoklu KPSS tablosu, v4 advertisement_title alanı).
- **Nitelik Kodları Sözlüğü:** Resmi ÖSYM CSV kaynakları (ortaöğretim: 158, önlisans: 316, lisans: 524; toplam 998 satır) ve sürüm kontrollü içe aktarma mekanizması (`import-qualifications`).
- **Kullanıcı Profil Sihirbazı (`/profil`):** Eğitim düzeyi, metin tabanlı bölüm girişi, çift doğrulamalı nitelik kodu ataması, benzer bölüm öneri motoru, genel kadro (2001/3001/4001) izni ve dinamik il seçimi.
- **Çoklu KPSS Yönetimi:** Birden fazla sınav yılı, puan türü (`P + rakam`, örn: `P3`, `P93`, `P94`) ve isteğe bağlı puan desteği. Dinamik yıl aralığı kontrolü (mevcut yıla göre B grubu geçerliliği).
- **Profil Yönetim Paneli (`/durum`):** Profil özet kartı, her alan için bağımsız inline "Değiştir" butonları, atomik güncelleme (onaylanana kadar eski veriyi koruma), KPSS kayıtlarını tek tek ekleme/düzenleme/silme.
- **Eşleştirme Motoru (`MatchingEngine`):**
  - Mantıksal koşul ağacı (`ALL_OF`, `ANY_OF`, `UNRESOLVED`).
  - Boş ağaç veya UNRESOLVED dalların kesinlikle pozitif sonuç üretmemesi.
  - Eğitim düzeyi hiyerarşisi (Aday < İlan $\rightarrow$ `UYUMSUZ`, Aday > İlan $\rightarrow$ `BELİRSİZ`).
  - UNRESOLVED durumlarda program adı tam eşleşme köprüsü (`program adı eşleşti: X`).
  - "Kesinlikle uygun" ifadesinin sistem genelinde tamamen yasaklanması.
- **İlan ve Arayüz Sunumu (`/ilanlar`):**
  - HTML formatlama ve tam XSS/kaçırma güvenliği (`html.escape`).
  - Başlıkta ilan numarası ve pozisyon adını koruyan `advertisement_title` gösterimi.
  - Kontrol edilmeyen şartların hem kartlarda hem detayda her satırda madde imiyle (`• `) listelenmesi.
  - KPSS durum mesajlarının açıkça ayrıştırılması (kayıt yok / puan türü boş / puan türü uyuşmuyor: istenen vs adayın).
  - Profilinde türü boş KPSS kaydı olan kullanıcılar için liste tepesinde tek satırlık uyarı başlığı.
  - Sayfalama (5 kart / sayfa) ve sayfa değiştiğinde dinamik detay butonları.
  - Uyumsuz ilanları varsayılan gizleme ve "Uyumsuzları da göster" butonuyla açma.
- **Hafif Yönetim CLI (`kamudan-cli`):**
  - `status`: Salt okunur veritabanı yolu, şema sürümü, nitelik kodu sayıları, kayıtlı/aktif ilan ve pozisyon sayaçları.
  - `parse-real`: Gerçek kaynak JSON ayrıştırma ve kod çıktısı tablosu basma.
  - `import-real`: Gerçek kaynak JSON dosyalarını test veritabanına aktarma (üretim DB korumalı).
  - `import-fixture`: Fixture verilerini test/demo DB'ye aktarma (üretim DB korumalı).
  - `show-fixture`: Fixture JSON verisi ile ayrıştırıcı çıktılarını yan yana konsol tablosunda gösterme.
- **Güvenlik ve Çakışma Yönetimi:**
  - `telegram.error.Conflict` (başka kopya çalışıyor) hatasında traceback basmadan tek satır Türkçe uyarı basma ve art arda 3 hatadan sonra temiz kapanma (`stop_running`).
  - `SensitiveDataFilter` ile loglarda Bot Token maskeleme (`[REDACTED_BOT_TOKEN]`).
  - `.env` ve `*.sqlite3` dosyalarının `.gitignore` altında güvene alınması.
  - Botun kendiliğinden mesaj atmaması, zamanlanmış arka plan görevi bulunmaması.

### 2. Kısmen Tamamlanan Özellikler (Partially Completed)
- **İlan Ayrıştırıcı (Text Parser):** Kariyer Kapısı BBCode metinlerini, ilk koşul satırlarını, KPSS tür/yıl şartlarını, cinsiyet, sağlık/vardiya, boy-kilo, 5188 güvenlik şartı, örgün öğrenci olmama ve yükseköğretim mezunu olmama şartlarını ayrıştırmakta; bilgi niteliğindeki satırları (görev yeri, intibak) şart saymamaktadır. Ancak standart dışı serbest metinli istisnai şartlar "Diğer şartlar (ayrıştırılamadı)" altında toplanmaktadır.
- **İlan İçe Aktarımı:** Yerel JSON ve Kariyer Kapısı ham API JSON dosyaları üzerinden çevrimdışı çalışmaktadır.

### 3. Tamamlanmayan Özellikler (Not Implemented / Pending)
- **Canlı Web Scraper / Crawler:** Kariyer Kapısı ve Resmî Gazete'den canlı ağ çağrılarıyla otomatik periyodik ilan çekme mekanizması.
- **Kullanıcıya Push Bildirim Altyapısı:** Yeni ilan düştüğünde eşleşen adaylara otomatik bildirim gönderme.
- **NLP Destekli Anlamsal Ayrıştırma:** Serbest metinli karmaşık koşullar için yapay zeka destekli ayrıştırma.

---

## ⚠️ Bilinen Hatalar, Sınırlamalar ve Riskler

1. **Kurum Alımlarında Nitelik Kodu Bulunmaması ve Metin Tabanlı Çözümleme:**
   Kurumların kendi açıktan alımlarında ÖSYM nitelik kodları yer almaz (bu kodlar yalnızca ÖSYM merkezi yerleştirmelerinde bulunur). Eşleştirme ilan metnine ve program adlarına dayanır. Kod yalnızca metinden kesin ve güvenli biçimde türetilebiliyorsa (örn. genel lise için 2001, önlisans için 3001, lisans için 4001) üretilir; aksi halde ilgili koşul `UNRESOLVED` kalır. Asla kod uydurulmaz.
2. **Çözülemeyen Program Listeleri (Doğrulanamayanlar Listesi Şişmesi):**
   İlan metninde birden fazla bölüm adı metin içinde açıkça sayılmış ancak resmi nitelik koduna çözülememişse (`UNRESOLVED`), adayın bölüm adı bu listede birebir yer almıyorsa bot adayı haksız yere elememek için `UYUMSUZ` değil `BELİRSİZ` kararı vermektedir. Bu durum çok sayıda pozisyonun "Doğrulanamayanlar" listesinde birikmesine ve listenin şişmesine neden olabilir.
3. **Kesin Pozisyon Kimliği:**
   Kariyer Kapısı alımlarında `source_job_id = ilan guid`, pozisyon kimliği ise `{ilan guid}:{degerlemeAsamalariGuid}` olarak belirlenmiştir. Her iki GUID de API yanıtlarında kalıcıdır.
4. **KPSS Yıl Kuralı:**
   Lisans KPSS her yıl, önlisans ve ortaöğretim KPSS ise yalnızca çift yıllarda (2024, 2026 vb.) düzenlenmektedir. Dinamik yıl kuralı sistem saatine dayanır; ÖSYM'nin olağanüstü sınav takvimi değişikliklerinde kural tablosu elle revizyon gerektirebilir. Sınavsız aşamalarda (`sinavsizAsama=1`) KPSS şartı aranmaz.
5. **Kontrol Edilmeyen Şartlar:**
   Yaş sınırı, askerlik, sağlık kurulu raporu, boy/kilo endeksi, özel güvenlik kimlik kartı (5188 sayılı Kanun), örgün öğrenci olmama gibi şartlar bot tarafından otomatik denetlenemez; kartlarda ve detay ekranında adaya kontrol listesi olarak sunulur.

---

## 🎯 Kullanıcıdan (Sizden) Beklenen Kararlar

1. **Canlı İlan Verisi Çekme Yöntemi:**
   - Kariyer Kapısı herkese açık API uç noktalarına doğrudan HTTP POST istekleri ile periyodik bir tarayıcı (crawler) servisi yazılması uygun mudur?
2. **Otomatik Tarama Modeli ve Zamanlama:**
   - Canlı tarayıcı ayrı bir bağımsız arka plan servisi (daemon / systemd timer / cron) olarak mı çalışmalı? Günlük tarama saati ve sıklığı ne olmalıdır?
3. **Program Adı Eşleşmeyen İlanların Statüsü:**
   - İlanda sayılan programlar arasında adayın bölümü açıkça yer almıyorsa, sonucun `BELİRSİZ` yerine doğrudan `UYUMSUZ` olarak değerlendirilmesi istenir mi? (Şu anki temkinli davranış: Hatalı elemeyi önlemek amacıyla `BELİRSİZ` bırakılmaktadır).

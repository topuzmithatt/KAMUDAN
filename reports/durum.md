# KAMUDAN Telegram Botu - Nihai Durum Raporu

**Tarih:** 25 Ekim 2026  
**Sürüm:** Aşama 5 + 6 + 7 Tamamlandı  
**Git Sürümü:** 501b284 sonrası nihai entegrasyon  
**Genel Üretim Durumu (Production Status):** 🛑 **BLOCKED**

---

## 🛑 Üretim Durumu: BLOCKED

### Gerekçe:
KAMUDAN botunun mimarisi, veritabanı, kullanıcı profili yönetimi, deterministik eşleştirme motoru, arayüz kartları, güvenlik filtreleri ve CLI yönetim araçları %100 oranında tamamlanmış ve test edilmiştir. Ancak:
> **Sistemde henüz canlı/gerçek ilan kaynağı API entegrasyonu veya otomatik periyodik tarama/kazıma (crawler/scraper) mekanizması bulunmamaktadır.**

Sistem şu an için yalnızca manuel JSON fixture dosyalarının içe aktarılmasıyla (`kamudan-cli import-fixture`) çalışabilmektedir. Adaylara güncel ve gerçek zamanlı kamu ilanlarını sunacak otomatik bir veri besleme hattı devreye alınana kadar üretim durumu zorunlu olarak **BLOCKED** olarak işaretlenmiştir.

---

## 📊 Özellik Durum Matrisi

### 1. Tamamlanan ve Test Edilen Özellikler (Done & Tested)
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
  - `import-fixture`: Fixture verilerini test/demo DB'ye aktarma. Ayarlı `KAMUDAN_DB` ile hedef dosya aynıysa engellenen yolu açıkça göstererek üretimi koruma.
  - `show-fixture`: Fixture JSON verisi ile ayrıştırıcı çıktılarını yan yana konsol tablosunda gösterme.
- **Güvenlik ve Çakışma Yönetimi:**
  - `telegram.error.Conflict` (başka kopya çalışıyor) hatasında traceback basmadan tek satır Türkçe uyarı basma ve art arda 3 hatadan sonra temiz kapanma (`stop_running`).
  - `SensitiveDataFilter` ile loglarda Bot Token maskeleme (`[REDACTED_BOT_TOKEN]`).
  - `.env` ve `*.sqlite3` dosyalarının `.gitignore` altında güvene alınması.
  - Botun kendiliğinden mesaj atmaması, zamanlanmış arka plan görevi bulunmaması.

### 2. Kısmen Tamamlanan Özellikler (Partially Completed)
- **İlan Ayrıştırıcı (Text Parser):** Kariyer Kapısı BBCode metinlerini, ilk koşul satırlarını, KPSS tür/yıl şartlarını, cinsiyet ve yaş gibi kontrol edilmeyen koşulları ayrıştırmakta; bilgi niteliğindeki satırları (görev yeri, intibak) şart saymamaktadır. Ancak standart dışı ilan metinlerindeki istisnai şartlar "Diğer şartlar (ayrıştırılamadı)" altında toplanmaktadır.
- **İlan İçe Aktarımı:** Sadece yerel JSON fixture dosyaları üzerinden çalışmaktadır.

### 3. Tamamlanmayan Özellikler (Not Implemented / Pending)
- **Canlı Web Scraper / Crawler:** Kariyer Kapısı ve Resmî Gazete'den otomatik periyodik ilan çekme mekanizması.
- **Kullanıcıya Push Bildirim Altyapısı:** Yeni ilan düştüğünde eşleşen adaylara otomatik bildirim gönderme.
- **NLP Destekli Anlamsal Ayrıştırma:** Serbest metinli karmaşık koşullar için yapay zeka destekli ayrıştırma.

---

## ⚠️ Bilinen Hatalar, Sınırlamalar ve Riskler

1. **Geçici Pozisyon Kimliği Politikası:**
   Kariyer Kapısı ham alt-kadro verilerinde üst düzey tekil birincil anahtar (Primary Key) bulunmamaktadır. Sistem geçici olarak `degerlemeAsamalariGuid` alanını kullanmakta, GUID olmayan durumlarda ise metin parmak izinden SHA-256 hash'i (`p{index}_{hash}`) üretmektedir. İlan metninde yapılacak bir harf değişikliği pozisyon kimliğini değiştirebilir ve ilanın yeniden eklenmesine yol açabilir.
2. **KPSS Yıl Kuralı:**
   Lisans KPSS her yıl, önlisans ve ortaöğretim KPSS ise yalnızca çift yıllarda (2024, 2026 vb.) düzenlenmektedir. Dinamik yıl kuralı sistem saatine dayanır; ÖSYM'nin olağanüstü sınav takvimi değişikliklerinde kural tablosu elle revizyon gerektirebilir.
3. **Ham İlanda Kurum / Bitiş Tarihi / Link Bulunmaması:**
   Mevcut gerçek fixture örneğinde (`ornek_ilan_pozisyonlari.json`) kurum adı, başvuru bitiş tarihi ve başvuru linki bulunmamaktadır. Bu veriler olmadığı için sistem arayüzde zorunlu olarak `belirtilmemiş` göstermektedir.
4. **Kod Düzeyi Eşleşmenin İlan Metninden Geniş Olabilmesi:**
   ÖSYM nitelik kodları doğası gereği birden çok eşdeğer bölümü aynı kod altında toplar (örn. 3249). Ancak bir kurum ilan metninde "3249 koduna sahip bölümlerden yalnızca Bilgisayar Programcılığı mezunları" gibi daraltıcı bir özel şart koyabilir. Kod seviyesinde eşleşme sağlansa dahi adayın ilan metnini okuması şarttır. Bu durum kartlardaki uyarılarla adaya bildirilmektedir.
5. **Kontrol Edilmeyen Şartlar:**
   Yaş sınırı, askerlik, sağlık kurulu raporu, boy/kilo endeksi, özel güvenlik kimlik kartı (5188 sayılı Kanun) gibi şartlar bot tarafından otomatik denetlenemez; kartlarda ve detay ekranında adaya kontrol listesi olarak sunulur.
6. **Çözülemeyen Program Listeleri (Doğrulanamayanlar Listesi Şişmesi):**
   İlan metninde birden fazla bölüm adı metin içinde açıkça sayılmış ancak resmi nitelik koduna çözülememişse (`UNRESOLVED`), adayın bölüm adı bu listede birebir yer almıyorsa bot adayı haksız yere elememek için `UYUMSUZ` değil `BELİRSİZ` kararı vermektedir. Bu durum çok sayıda pozisyonun "Doğrulanamayanlar" listesinde birikmesine ve listenin şişmesine neden olabilir.

---

## 🎯 Kullanıcıdan (Sizden) Beklenen Kararlar

1. **Canlı İlan Verisi Kaynağı ve Entegrasyon Yöntemi:**
   - Kariyer Kapısı için kurum tarafından sunulan bir API / servis var mıdır?
   - Yoksa Selenium / Playwright / BeautifulSoup tabanlı periyodik bir web kazıyıcı (crawler) mı geliştirilmelidir?
2. **Otomatik Tarama Modeli ve Zamanlama:**
   - İlan taraması ayrı bir bağımsız arka plan servisi (daemon / systemd timer / cron) olarak mı çalışmalı, yoksa bot sürecine entegre `job_queue` ile mi tetiklenmeli?
   - Günlük tarama saati ve sıklığı ne olmalıdır?
3. **Pozisyon Kimliği Kalıcılaştırma:**
   - Kariyer Kapısı veya veri kaynağından resmi ve değişmez bir kadro/pozisyon ID'si elde edilmesi mümkün müdür?
4. **Program Adı Eşleşmeyen İlanların Statüsü:**
   - İlanda sayılan programlar arasında adayın bölümü açıkça yer almıyorsa, sonucun `BELİRSİZ` yerine doğrudan `UYUMSUZ` olarak değerlendirilmesi istenir mi? (Şu anki davranış: Hatalı elemeyi önlemek amacıyla `BELİRSİZ` bırakılmaktadır).

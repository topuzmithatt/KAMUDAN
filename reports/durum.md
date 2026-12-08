# KAMUDAN Telegram Botu - Nihai Durum Raporu

**Tarih:** 9 Aralık 2026  
**Sürüm:** Aşama 15.9 (Gerçek İlan Sertleştirmesi, 4 Parti Üretim Aktarımı ve Aşama 15 Kapanışı)  
**Git Sürümü:** Aşama 15.9 entegrasyonu (`a5e527b` + kapanış dokümantasyonu)  
**Genel Üretim Durumu (Production Status):** 🛑 **BLOCKED**

---

## 🛑 Üretim Durumu: BLOCKED

### Gerekçe:
KAMUDAN botunun mimarisi, veritabanı (`v5`, `998` ÖSYM nitelik kodu; üretim DB: `53` ilan / `32` aktif / `201` pozisyon), kullanıcı profili yönetimi, deterministik eşleştirme motoru, arayüz kartları, güvenlik filtreleri, çevrimdışı Kariyer Kapısı API adaptörü, elle çalıştırılan güvenli canlı çekme komutu (`fetch-live`), salt okunur `explain` komutu, kompakt kart arayüzü ve CLI yönetim araçları %100 oranında tamamlanmış ve test edilmiştir (**230 / 230** test, 34 test dosyası, `tests/fixtures/gercek/` altında **39 gerçek kurum fixture çifti / 80 JSON dosyası**). Ancak:
> **Sistemde otomatik periyodik tarama (daemon/cron) ve kullanıcılara kendiliğinden bildirim gönderme (push notification) mekanizmaları kasıtlı olarak kapalıdır / yoktur.** Canlı çekme yalnızca kullanıcının elle çalıştıracağı, nezaket beklemesine sahip kişisel bir CLI komutu (`fetch-live`) olarak sunulmuştur. Otomatik tarayıcı ve üretim dağıtımı onaylanana kadar üretim durumu **BLOCKED** olarak kalmaya devam etmektedir.

---

## 📊 Özellik Durum Matrisi

- **Aralık 2026 / Ocak 2027 Gerçek İlan Sertleştirmesi, 4 Parti Aktarımı ve Aşama 15 Kapanışı (Aşama 15.0–15.9):**
  - **Kapsamlı Canlı Tarama ve Kontrollü Aktarım (35/35 İlan):** Kariyer Kapısı arama listesindeki 35 güncel aktif ilanın tamamı 4 parti halinde (`20261208-205545`, `20261208-215649`, `20261208-222033`, `20261208-224633`) izole analiz veritabanlarında stres testinden geçirildi. Alt ilanı bulunan **32 aktif ilan (116 yeni pozisyon)** her aktarım öncesi otomatik zaman damgalı yedek alınarak `data/kamudan.sqlite3` üretim veritabanına aktarıldı (nihai durum: **53 kayıtlı ilan / 32 aktif / 201 pozisyon**, şema `v5`, `998` nitelik kodu). API'nin boş alt ilan listesi (`[]`) döndürdüğü **2 ilan** (İçişleri Bakanlığı, TCDD) ve tür uyuşmayan **1 ilan** (SPK Yurt Dışı) güvenle atlandı.
  - **Motor Temizliği ve Salt Okunur Güvence (15.0):** `matching.py`, `job_repository.py` ve `ilanlar_handler.py` içindeki tüm hardcoded `job_id` (`5, 9, 10`), kurum adı (`bddk`, `galatasaray`, `akreditasyon`) ve tekil `"70"` kontrolleri kaldırılarak saf metin/alan tabanlı deterministik mantığa geçildi; `database.py` (`read_only=True` → URI `mode=ro`), `qualification_repository.py`, `live_fetcher.py` ve `text_parser.py` salt okunur erişim güvencesine alındı.
  - **Ayrıştırıcı & Eşleştirme İyileştirmeleri (15.2, 15.4, 15.6, 15.8):**
    - Döngüsel import temizliği ve HTML entity çözümü (`clean_bbcode`).
    - Dış yönetmelik/tablo atfı (`is_external_reference`) ve geniş disiplin şemsiyesi (`has_broad_umbrella`) temkinli `BELİRSİZ` mekanizması; düzensiz dış tablo atıflarında `advertisement_title` içindeki somut akademik programların çözülmesi (Tarım Uzman Yrd. 7/7, Ankara Kalkınma P12).
    - Çok düzeyli öğrenim desteği (`accepted_education_levels`, örn. AB Bşk. Şoför `2001/3001`, HSK VHKİ `2001/3001/4001`), genel lisans (`4001`, YTB) ve `"üst öğrenim mezunu olmamak"` (`no_higher_education`, Alanya DP01) tespiti.
    - Madde içi kırılmış satırların güvenli birleştirilmesi (`_merge_wrapped_lines`), seviye bazlı önizleme KPSS puan türü filtreleme (P3/P93/P94 sızıntısının önlenmesi), YDS/YÖKDİL/ALES satırlarından KPSS taban puanı sızıntı koruması, parantezli puan türleri (`KPSSP(3)/(93)/(94)`), yazılı/ek kalıplı KPSS taban puanları (`"seksen (80)"`, `"X puandan az olmamak üzere"`), tireli KPSS yıl aralıkları (`2025 - 2026`) ve `matching.py` üzerinde `kpss_min_score` denetiminin `kpss_type`/`kpss_year` boşken dahi çalışması.
    - Paylaşımlı gövde metinlerinde başlık tabanlı akademik kapsam daraltması (Sağlık Bakanlığı Müfettiş Yrd. Hukuk ↔ İİBF çapraz kontaminasyonunun giderilmesi), şapkalı harf (`â/î/û`) ve tire/boşluk normalizasyonu (`Yapay Zekâ→4635`, `Elektrik Elektronik→4611/4619`), rakamsız Türkçe yaş sınırı ayrıştırması (`"otuz beş yaşını doldurmamış olmak"` → `en fazla 35 yaş`) ve `cli.py` `get_job_short_name` kelime sınırı düzeltmesi (SUEN'in yanlışlıkla `İTÜ` olmaması).
  - **Sağlık & Test Kanıtı:** Aktif 116 pozisyonda yalnızca `1` düzeysiz pozisyon (EGM Pilot — özel pilotaj ilanı) ve `21` dürüst `UNRESOLVED` (`9` dış atıf, `2` geniş disiplin, `10` CSV-dışı fakülte/program/tekil dal) bulunmaktadır. Gerçek fixture arşivi **39 kurum çiftine (80 JSON dosyası)**, otomatik test paketi **230 / 230 geçen teste** (`a5e527b`, 34 test dosyası) ulaştı.
- **Zamandan Bağımsız Testler ve Tarih/Saat Sınırlaması Düzeltmesi (Aşama 14.2):**
  - **run_live_fetch ref_time Desteği:** `kamudan/scrapers/live_fetcher.py` içindeki `run_live_fetch` fonksiyonuna opsiyonel `ref_time: datetime.datetime | None = None` parametresi eklendi ve `filter_listings` çağrısına iletildi. CLI arayüzü ve güvenlik kuralları değiştirilmedi (geriye dönük tam uyumlu).
  - **Aşama 14 Testlerinin Zamandan Bağımsızlaştırılması:** `tests/test_stage14.py` içindeki tüm `run_live_fetch` çağrıları `ref_time = datetime.datetime(2026, 10, 27, 12, 0, 0)` sabit saatiyle hizalandı; Aşama 14.1'deki iki başarısız test (`test_2`, `test_4`) ve sınır testi (`test_3`) kalıcı olarak düzeltildi.
  - **Karar Sırası Doğrulama Testi (Test 12):** Düzce ilanının bitiş saati (16:00) sonrasına (`ref_time = 2026-10-28 17:00`) ayarlandığında, ilanın veritabanında kayıtlı olmasına rağmen karar sırası (`Tür -> Süre -> Kayıtlı -> Sınır`) gereği "Süresi geçmiş" olarak elendiğini doğrulayan `test_12` eklendi. Toplam test sayısı 197'ye yükseldi ve tümü geçti.
  - **Tarih/Saat Sınırlaması Metni Düzeltmesi:** Bilinen Hatalar madde 10 metni düzeltilerek `is_job_expired` (yalnızca UTC gününe ve YYYY-MM-DD tarihine bakması) ile `is_deadline_active` (yerel saat ve tam saat/dakikaya bakması) arasındaki davranış ayrımı netleştirildi.
- **README ve Durum Raporu Düzeltmeleri (Aşama 14.1):**
  - **Test Sayısı Senkronizasyonu:** README.md'deki eski test sayıları (103 ve 161), güncel `pytest --collect-only -q` çıktısı olan **196 test** ile güncellendi.
  - **CLI Numaralandırma ve Dokümantasyon:** `show-fixture` (3) ile `parse-real` (5) arasındaki atlama düzeltilerek `import-fixture` komutu 4. sıraya eklendi; CLI komutları 1'den 8'e kadar sıralı hale getirildi. Komut bayrakları `kamudan/cli.py` argparse tanımları esas alınarak belgelendi.
  - **Bilinen Sınırlamalar Güncellemesi:** Aşama 12, 13.1, 14 maddeleri ve bilinen kısıtlar (kayıtlı ilanların `--yenile` olmadan güncellenmemesi, ek PDF tablosunda verilen mezuniyet alanlarının çözülememesi, cinsiyet/boy/5188/yaş/sağlık/örgün öğrenci koşullarının otomatik denetlenmemesi, UTC ve yerel saat karışıklığı, tek kaynak varsayımı, `EVET` büyük harf onay zorunluluğu) belgelendi.
  - **Kapsam:** Yalnızca `README.md` ve `reports/durum.md` güncellendi; kod ve testler değiştirilmedi, DB ve canlı ağ çağrılarına dokunulmadı.
- **fetch-live Kayıtlı İlanları Atlama ve Yenileme Modu (Aşama 14):**
  - **Kayıtlı İlanları Atlama:** Hedef veritabanı (`--db`) belirtildiğinde, liste yanıtı alındıktan sonra ve detay isteklerinden önce hedef DB'deki `jobs` tablosu `mode=ro` (salt okunur) ile taranır. Zaten kayıtlı olan ilanlar atlanır; böylece her çalıştırmada yalnızca yeni ilanlar çekilir ve `--max-ilan` sınırını kayıtlı ilanlar tüketmez.
  - **Salt Okunur Güvenlik Garantileri:** DB yoksa dosya oluşturulmaz, hata verilmez ve tüm ilanlar yeni sayılır; tablo yoksa veya eski şemaysa uyarı satırı yazılarak kayıtlı ilan yok sayılır; okuma sırasında dosya bayt bayt ve `st_mtime` olarak kesinlikle değişmez; okuma için `--allow-production` gerekmez.
  - **Yenileme Modu (`--yenile`):** Verilirse kayıtlı ilanlar atlanmaz, detayları tekrar çekilir; özette "Yenileme modu: açık" ve kayıtlı ilanların tekrar çekileceği uyarısı görüntülenir.
  - **Atlama Nedenleri ve Karar Sırası:** Her ilan için tek bir atlama gerekçesi belirlenir: `(a) Tür uyuşmuyor -> (b) Süresi geçmiş -> (c) Zaten kayıtlı -> (d) Azami ilan sınırı`.
  - **Özet Çıktısı:** Özet tablosuna `Listedeki ilan: N`, `Zaten kayıtlı: N`, `Yeni ve uygun: N`, `Çekilecek: N` sayaçları ve atlanan her ilan için tek satır gerekçe (`kurum / başlık: gerekçe`) eklendi. Toplam atlanan + çekilecek = listedeki ilan sayısı kuralı garanti altına alındı.
  - `--from-cache` modunda atlama yapılmaz; test paketi 196 teste ulaştı.
- **/ilanlar Süresi Dolmuş İlan Bilgi Satırının Kaldırılması (Aşama 13.1):**
  - /ilanlar sayfasındaki `ℹ️ N süresi dolmuş ilan gizlendi.` bilgi satırı kaldırıldı.
  - Süresi dolmuş ilanlar eskisi gibi değerlendirme ve listeleme dışı bırakılmaya (`is_job_expired`) devam etti.
  - Sayfa başlığında ve boş sonuç mesajında süresi dolmuş ilanlardan bahsedilmemesi sağlandı ("Profilinize uygun ilan bulunamadı.").
  - Testlerde ve çağrılarda deterministik zaman yönetimi için `is_job_expired`, `evaluate_all_jobs`, `render_ilanlar_page` ve `ilanlar_command` fonksiyonlarına opsiyonel `now` parametresi desteği eklendi.
  - Gerçek Düzce ve İTÜ ilan fixture'ları üzerinde test edildi; test sayısı 185'e ulaştı.
- **BDDK 2 Kat / 3 Kat Ayrımı, Kart İfadesi ve Üretim DB'ye Kontrollü Aktarım (Aşama 12):**
  - **BDDK Ücret Tavanı Ayrımı (12.1):** 3 kat tavanlı pozisyonlar (b) bendi dışındaki lisans mezunları için UYUMSUZ, 2 kat tavanlılar BELİRSİZ değerlendirildi; (b) mezunları için 6'sı da EŞLEŞİYOR korundu.
  - **Kart İfadesi (12.2):** Sıralama formüllü ilanların kartındaki "Eşleşen Alanlar" satırında KPSS bilgisi yerine "Sıralama puanı (eleme ölçütü değil)" gösterildi.
  - **Üretim DB'ye Kontrollü Aktarım ve Yedek Politikası (12.3):** Üretim veritabanına aktarım için `--allow-production` bayrağı zorunlu kılındı. v5 şema sürümü kontrolü, yazma öncesi otomatik zaman damgalı yedekleme (`kamudan.sqlite3.yedek-YYYYMMDD-HHMMSS`) ve boyut doğrulaması, yeni ilan/pozisyon özetiyle onay istemi (`--yes` ile atlanabilir) ve işlem sonrası durum sayaçları eklendi. Test sayısı 183'e ulaştı.
- **Sıralama Formüllü İlanlar ve BDDK (c) Bendi (Aşama 11.5):**
  - **Sıralama Formüllü İlanlarda KPSS (Sorun A):** BDDK, TAK Bilişim ve Galatasaray ilanlarında KPSS elenme şartı olmayıp sıralama kriteri (KPSS yoksa 70 sayılır) olduğundan KPSS kontrollerinin uyumsuzluk/belirsizlik üretmesi engellendi; kontrol edilmeyen şartlara "Sıralama puanı: KPSS P3 %70 + YDS %30 (KPSS yoksa 70 sayılır)" eklendi.
  - **BDDK ve Galatasaray (c) Bendi (Sorun B):** Dört yıllık fakültelerin diğer mühendislik ve bilişim/istatistik/matematik/fizik bölümlerini kapsayan açık uçlu (c) bendi uyarınca (b) listesinde olmayan lisans adayları UYUMSUZ yerine BELİRSİZ yapıldı ("İlanın (c) bendi kapsamında olabilir; ilan metnini okuyun"). Ön lisans adayları için lisans düzeyi uyumsuzluğu aynen korundu. Test sayısı 176'ya yükseldi.
- **10 Gerçek İlan: Önbellek Modu, Yeni Fixture'lar ve Ayrıştırıcı İyileştirmesi (Aşama 11):**
  - **Önbellek Modu (`--from-cache`):** `--max-ilan` varsayılan sınırı (3) önbellek modunda kaldırıldı; açıkça verilmedikçe klasördeki tüm ilanlar işlenir ve dürüst sayaçlar basılır ("Önbellekte N ilan, M işlendi").
  - **Explain İyileştirmeleri:** Çıktı sonuna özet sayaç satırı eklendi (`Toplam: N | EŞLEŞİYOR a | BELİRSİZ b | UYUMSUZ c`); büyük/küçük harf duyarsız `--durum EŞLEŞİYOR,BELİRSİZ` filtresi getirildi.
  - **Öğrenim Düzeyi Algılama ve Hiyerarşi:** Program listesi çözülemese dahi ilanın aradığı asgari düzey tespit edilir; adayın öğrenim düzeyi ilanın düzeyinden düşükse doğrudan `UYUMSUZ` yapılır ("İlan lisans düzeyi istiyor, profiliniz ön lisans").
  - **Yeni Şart Kategorileri:** Deneyim, Yabancı Dil, ALES, Sertifika ve Güvenlik Soruşturması şartları ayrıştırıldı; kartlarda `📋 Kontrol edilmeyen` ve `⚠️ Başvurmadan önce kendiniz kontrol edin` satırlarına, "Şartların tamamı" detayında ilgili başlıklarına eklendi.
  - **Gerçek İlan Kapsamı:** 7 yeni kurum fixture'ı (TSF, TAK Bilişim, Batı Akdeniz, KGK, TAK Uzman Yrd, BDDK, Galatasaray) eklendi; çözülemeyen öğrenim şartı sayısı 17'den 0'a indirildi; test sayısı 173'e ulaştı.
- **Gerçek İlan Sonrası Düzeltmeler ve Kompakt Arayüz (Aşama 10):**
  - **Ayrıştırıcı Düzeltmeleri (A1-A7):**
    - A1: İTÜ DP-1 "Lise veya dengi okul mezunu olmak" gibi genel ortaöğretim metinleri tanınarak 2001 nitelik kodu atandı; Düz Lise profili ile `EŞLEŞİYOR`.
    - A2: TKN-1 gibi meslek lisesi alan şartı arayan pozisyonlar Düz Lise için kesinlikle `UYUMSUZ` yapıldı.
    - A3: Harfli şart maddeleri (a, b, c...) ayrıştırılarak Yaş Şartı, Askerlik Şartı, Dövme Şartı, Özel Güvenlik (5188) Şartları, Örgün Öğrenci ve Vardiya/Sağlık kategorilerine ayrıldı; kontrol edilmeyen şartlar eşleşme durumunu değiştirmemeye devam etti.
    - A4: İlan metnindeki taban puan şartı (örn: 55 ve üzeri puan) yakalandı; puan eşiğin altındaysa `UYUMSUZ`, puan girilmemişse `BELİRSİZ` kararı üretildi.
    - A5: "GÖREV TANIMI" / "GÖREVLER" başlığından itibaren metin şart ayrıştırması dışı bırakıldı.
    - A6: Başlıktaki "- Erkek", "- Kadın" gibi cinsiyet ekleri kontrol edilmeyen "Cinsiyet: ERKEK/KADIN" şartı olarak ayrıştırıldı.
    - A7: Kart başlıklarındaki baştaki ilan sıra numarası (`20260308 - `) yalnızca görüntüde temizlendi, veritabanı orijinal başlığı korundu.
  - **Profil Matrisi Testi:** 3 gerçek ilan (Düzce, İTÜ, MARKA = 25 pozisyon) üzerinde 4 profil (P-C, P-B, P-D, P-E) ile bellek içi test edildi ve tam beklenen sayılar doğrulandı.
  - **`explain` CLI Komutu:**
    - `python -m kamudan.cli explain --db <yol>`: Tüm pozisyonları kullanıcı profiline göre analiz eder. `--telegram-id` veya geçici profil bayrakları (`--seviye`, `--program`, `--kpss`, `--genel`) desteklenir.
    - Salt okunur (`mode=ro`), şema v5 denetimi yapar; DB'ye profil yazmaz.
    - Konsolda UTF-8 düz metin tablosu halinde tek satır gerekçeleriyle döker.
  - **Kompakt Kart Görünümü ve "Şartların tamamı" Düğmesi (Aşama 10.3):**
    - Karttaki uzun kontrol edilmeyen şartlar listesi kaldırıldı; yerine tek satır kategori özeti konuldu (`MAX_CARD_NOTE_CHARS = 220`, taşarsa `+N şart daha`).
    - Kritik kategoriler (Cinsiyet, Yaş, Boy-Kilo, Belge/Sertifika, 5188, Askerlik, Dövme) varsa `⚠️ Başvurmadan önce kendiniz kontrol edin:` satırı eklendi.
    - Kart boyutu ~750 karaktere indirildi (hedef: < 900 karakter).
    - Kontrol edilmeyen şartı olan her kart için inline `📋 Şartların tamamı` (sayfada çok kart varsa `📋 N. kartın şartları`) butonu (`callback_data="sart:<pos_id>"` <= 64 bayt).
    - Tıklandığında mevcut mesajı bozmadan YENİ bir mesajda tüm şartları kategorize, HTML kaçışlı ve 300 karaktere kadar ham metinleriyle sunar.
- **Canlı Çekme Komutu - Elle, Salt Okunur, Yavaş (Aşama 9):**
  - **Komut:** `python -m kamudan.cli fetch-live`.
  - **Ağ Çağrısı Güvenliği:** Ağ çağrısı yapılabilmesi için `--confirm-live` bayrağı zorunludur. Bayrak verilmezse ağ çağrısı yapılmaz, kuru çalışma (dry-run) açıklaması basılır.
  - **Bağımlılık:** `httpx` kullanıldı (mevcut `python-telegram-bot` bağımlılığı; yeni paket eklenmedi, requirements değişmedi).
  - **Ardışık ve Nezaketli İstekler:** İstekler ardışıktır (concurrency yok), istekler arası en az 3 saniye beklenir, zaman aşımı 20 saniyedir, otomatik retry yoktur.
  - **Hata Yönetimi:** HTTP 403, 429 veya 5xx'te hemen durur, o ana kadarki yanıtları kaydeder, Türkçe açık hata basar. HTTP 404 veya boş JSON durumunda yalnızca o ilanı atlar ve özete ekler.
  - **Dürüst User-Agent:** `"KAMUDAN-personal/0.1 (kisisel kullanim, manuel calistirma)"`.
  - **Sık Çağrı Koruması:** Son başarılı canlı çekimden bu yana 30 dakikadan az geçtiyse `--force` olmadan çalışmayı reddeder (`data/raw_cache/status.json`).
  - **Filtreler ve Sınırlar:** Varsayılan olarak "Sözleşmeli Personel İlanları", "A Grubu Memur (Kariyer Meslek)", "B Grubu Memur" ve bitiş tarihi geçmemiş ilanlar seçilir (`--ilan-turleri` ile değiştirilebilir). `--max-ilan N` varsayılan 3, üst sınır 10'dur.
  - **Ham Yanıt Önbelleği:** `data/raw_cache/<YYYYMMDD-HHMMSS>/` altına `liste.json`, `<guid>_onizleme.json`, `<guid>_altilanlar.json` kaydedilir (`.gitignore`'a eklendi).
  - **Gizlilik:** Yanıt gövdeleri loglanmaz; yalnızca durum kodu, süre ve bayt sayısı loglanır.
  - **Özet Tablosu:** Listelenen, seçilen, atlanan (nedenleriyle), ayrıştırılan pozisyonlar, UNRESOLVED pozisyonlar ve hatalar konsol tablosu olarak yazdırılır.
  - **Veritabanı Güvenliği:** Varsayılan olarak DB'ye yazmaz. `--write --db <yol>` ile yalnızca test DB'ye yazar; üretim DB'sine (`KAMUDAN_DB`) yazmayı kesinlikle reddeder.
  - **`--from-cache <klasör>` Desteği:** Ham dosyaları ağ çağrısı olmadan aynı hattan geçirir (parse + opsiyonel `--write --db` upsert).
  - **Test Kapsamı:** `httpx.MockTransport` ile sıfır ağ çağrısı yapılarak tüm senaryolar (kuru çalışma, nezaket beklemesi, 403/429/5xx, 404, 30 dk cooldown ve force, filtreler, max ilan, üretim DB engeli, from-cache upsert) test edildi. Test paketi 140 teste ulaştı.
- **Mevcut İlanın Güncellenmesi / Upsert (Aşama 8.4):**
  - **Kök neden:** Eski `upsert_job`, değişikliği yalnızca başlık/kurum/bitiş tarihi/pozisyon özetinden üretilen anlamsal özet (hash) ile saptıyordu; yeni metadata alanları (`ilan_no`, `edevlet_url`, `apply_url`, `ilan_turu`, `birim_adi`) bu özette olmadığından, kayıtlı ilan önizlemeyle yeniden içe aktarılınca "değişiklik yok" sayılıp yazılmıyordu.
  - **Çözüm:** Alan düzeyinde karşılaştırma. Metadata, başlık, kurum, başvuru tarihleri ve link değiştiyse (veya yeni dolduysa) aynı satır güncellenir; ikinci satır oluşturulmaz. Gelen boş değer mevcut dolu değeri ezmez.
  - **Pozisyonlar:** `source_position_id` ile eşleşir; değişen pozisyon yerinde güncellenir, yeni eklenir, aynı olana dokunulmaz (satır kimlikleri sabit). Kaynakta artık görünmeyen pozisyonlar silinmez, yalnızca `kaynakta yok: N` olarak raporlanır (silme mantığı yoktur).
  - `updated_at` yalnızca gerçekten bir şey değiştiyse güncellenir.
  - `import-real` / `import-fixture` çıktısı `oluşturuldu`, `güncellendi (değişen alanlar: ...)` veya `değişiklik yok` der ve pozisyon sayımlarını yazar.
  - Testler (`tests/test_upsert_update.py`, veritabanından okuyarak): önizlemesiz kayıt + önizlemeli tekrar → alanlar dolar; aynı girdi → 1 ilan/18 pozisyon/`updated_at` sabit; `bitTarih` değişimi; tek pozisyon metni değişimi (sayı artmaz); kaynaktan kalkan pozisyonlar silinmez; güncellenmiş kayıttan üretilen kartta `İlan No:</b> ILN00002935` ve e-Devlet adresi.
- **Önizleme ve Link Alanlarının Veritabanına Kaydedilmesi (Aşama 8.3):**
  - **Şema v5 Migrasyonu:** `jobs` tablosuna `ilan_no`, `ilan_turu`, `birim_adi`, `edevlet_url` ve `apply_url` sütunları eklendi. Migrasyon idempotenttir; `kamudan-cli status` şema sürümünü `v5` olarak raporlamaktadır.
  - **Veritabanı Okuma/Yazma ve Model Eşlemesi:** `Job` veri modeline `ilan_no`, `ilan_turu`, `birim_adi`, `edevlet_url`, `apply_url` alanları eklendi. `JobRepository.upsert_job`, `get_job_by_source_id`, `get_job_by_id`, `list_active_jobs` ve `list_all_jobs` bu sütunları eksiksiz okur ve yazar. `adapt_real_job` ve `adapt_job` yolları bu alanları doldurur (fixture'da yoksa NULL).
  - **Veritabanından Çekilen Job İle Kart Üretimi:** Kart (`format_position_card`) ve detay (`format_position_detail`) görünümü bellekteki nesneden değil, doğrudan SQLite'tan çekilen `Job` üzerinden `İlan No`, `e-Devlet Başvurusu` ve `Başvuru Bağlantısı` satırlarını gösterir. Boş alanlar gizlenir.
  - **Doğrulama ve Geriye Dönük Uyumluluk:** Düzce gerçek fixture'ları ile geçici DB'ye `import-real` üzerinden yazılan ve `JobRepository` ile DB'den okunan Hemşire kartında `🆔 <b>İlan No:</b> ILN00002935`, e-Devlet linki, `28 Ekim 2026, 16:00` tarihi doğrulandı; boş olan `basvuruLinki` nedeniyle "Başvuru Bağlantısı" satırının gizlendiği teyit edildi. v4 şemalı bir veritabanının v5'e sıfır veri kaybıyla yükseltildiği birim testle kanıtlandı. Test paketi 122 teste ulaştı.
- **Gerçek Önizleme ve Doğrulama (Aşama 8.2):**
  - Gerçek Kariyer Kapısı önizleme fixture'ı (`tests/fixtures/gercek/onizleme_duzce.json`) hiçbir alanı değiştirilmeden doğrudan entegre edildi.
  - Kartlarda gerçek ilan no: `🆔 <b>İlan No:</b> ILN00002935`, gerçek e-Devlet linki: `https://www.turkiye.gov.tr/duzce-universitesi-kariyer-kapisi-kamu-ise-alim` görüntülendi.
  - Gerçek veride `basvuruLinki` boş olduğu için kartlarda "Başvuru Bağlantısı" satırı gizlendi; sentetik testte ise satırın başarıyla görüntülendiği doğrulandı.
  - Tire ile birleşik liste program adları ("İşletme-Maliye") sözcüklere ayrılarak "Maliye" bölümü olan kullanıcı için `BELİRSİZ` (UYUMSUZ değil) üretildi; "Hemşirelik" kullanıcısı için ise `UYUMSUZ` kararı korundu.
- **Kart ve Mesaj İyileştirmeleri (Aşama 8.1):**
  - **Türkçe Tarih Biçimi:** Kartlarda ve pozisyon detay ekranında ham ISO (`2026-10-28T16:00:00`) yerine yerel Türkçe tarih formatı (`28 Ekim 2026, 16:00`). Saat 00:00 ise saat bilgisi gizlenir (`28 Ekim 2026`). Sıralama arka planda ISO string üzerinden bozulmadan devam eder.
  - **Kaynak Bağlantıları ve İlan No:**
    - `ILAN_URL_TEMPLATE` varsayılan değeri `https://kariyerkapisi.gov.tr/IlanDetay?i={guid}` olarak ayarlandı (.env'de yoksa bu varsayılan kullanılır).
    - Kartta ve detayda "İlan Sayfası" bağlantısı HTML `<a>` ve `html.escape` ile HER ZAMAN gösterilir; asla "belirtilmemiş" yazılmaz (Düzce örneği için tam URL: `https://kariyerkapisi.gov.tr/IlanDetay?i=9a12db48-03c8-46f2-8276-adfec8e26efa`).
    - API listesinde `basvuruLinki` doluysa ayrı satırda "Başvuru Bağlantısı" bağlantısı gösterilir.
    - Önizleme verisinde `eDevletServisURL` varsa ayrı satırda "e-Devlet Başvurusu" bağlantısı gösterilir.
    - Önizleme verisinde `ilN_NO` varsa `🆔 <b>İlan No:</b> ILNxxxxxxx` gösterilir; önizleme yoksa bu satır gizlenir.
  - **İç Terim Gösteriminin Temizlenmesi:** Kartlardan ve detay ekranından kullanıcıyı yanıltabilecek "UNRESOLVED", "Belirsiz / UNRESOLVED" gibi iç teknik terimler tamamen kaldırıldı:
    - Kodu çözülmüş ve profille uyuşmayan pozisyonda: `"Uyumsuz: Öğrenim Şartı (nitelik/program uyuşmuyor)"`.
    - Belirsiz pozisyonda: `"Belirsiz: Öğrenim şartı ilandaki program listesiyle doğrulanamadı"`.
  - **Çoklu Program Listesi Kararı:** Kodu çözülemeyen çoklu program listeli pozisyonlarda (örn: Büro Personeli):
    - İlan program listesi eksiksiz ayrıştırılmış ve adayın bölümüyle hiçbir örtüşme yoksa (normalize edilmiş tam eşleşme veya ortak anlamlı kelime kökü yoksa) durum doğrudan `UYUMSUZ`, gerekçe: `"Bölümünüz ilandaki program listesinde yok"`.
    - Kısmi örtüşme (örn: adayın bölümü "İşletme Yönetimi") veya güvenilir olmayan liste ayrıştırmasında `BELİRSİZ`.
    - Listede birebir geçen bölümü olan aday için (örn: "Muhasebe" veya "İşletme") `EŞLEŞİYOR` ("program adı eşleşti: X").
  - **CLI `import-real --ilan-guid`:** `--ilan-guid <guid>` opsiyonel parametresi eklendi. Belirtilmezse liste içindeki tek kurum eşleşmesi otomatik kullanılır; birden fazla veya hiç yoksa adaylar kılavuz formatında listelenerek hata verilir.
- **Çevrimdışı Gerçek Kaynak Adaptörü (Aşama 8):**
  - Kariyer Kapısı API liste (`parse_list`), önizleme (`parse_preview`) ve alt ilanlar (`parse_positions`) saf ayrıştırıcıları.
  - Kesin kimlik politikası: `source_job_id = ilan guid`, `source_position_id = "{ilan guid}:{degerlemeAsamalariGuid}"`.
  - BBCode (`[justify]`, `[size=..]`, vb.), `\u00A0` ve mükerrer boşluk temizliği; `ilanTuru` sonundaki virgülün temizlenmesi.
  - `sinavsizAsama=1` veya "KPSS şartı aranmamaktadır" ifadelerinde `kpss_required = False` tespiti (örn: Eczacı pozisyonu).
  - Yükseköğretim mezunu olmama şartı tespiti ve ortaöğretim pozisyonunda yükseköğretim mezunu adayı `UYUMSUZ` yapma kuralı.
  - CLI `parse-real <liste|altilanlar|onizleme> <dosya>` ve `import-real` araçları.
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
  - Sayfalama (5 kart / sayfa) ve sayfa değiştiğinde dinamik detay butonları.
  - Uyumsuz ilanları varsayılan gizleme ve "Uyumsuzları da göster" butonuyla açma.
- **Hafif Yönetim CLI (`kamudan-cli`):**
  - `status`, `parse-real`, `import-real`, `import-fixture`, `show-fixture`, `import-qualifications`, `fetch-live`.
  - `explain`: Salt okunur pozisyon eşleştirme tablosu. Kayıtlı profili botun `/ilanlar` işleyicisiyle birebir aynı `UserRepository.get_profile` yoluyla eksiksiz yükler (tek kayıtlı profilde bayraksız otomatik seçim). Çıktı, kullanılan profili ve kaynağını özetleyen profil başlığıyla başlar. Kod tabanında programlama hatalarını yutan `except Exception: pass` blokları kaldırılmış, sessiz hata engelleme kuralı getirilmiştir. 70 karakter başlık kuralı ve `[gizli: genel ilan tercihi]` öneki korunur.
- **Güvenlik ve Çakışma Yönetimi:**
  - `telegram.error.Conflict` hatasında temiz Türkçe uyarı ve 3 tekrarda kapanma.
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
2. **Çözülemeyen Çoklu Program Listesi Kararı:**
   İlan metninde birden fazla bölüm adı eksiksiz ayrıştırılmış ancak resmi bir nitelik koduna çözülememişse (örn. Büro Personeli): adayın bölümü listede tam eşleşiyorsa `EŞLEŞİYOR` ("program adı eşleşti: X"); kısmi örtüşme varsa veya liste ayrıştırması güvenilir değilse `BELİRSİZ`; adayın hiçbir bölümü listedeki program adlarıyla örtüşmüyorsa (normalize tam eşleşme veya ortak anlamlı kök yoksa) pozisyon doğrudan `UYUMSUZ` olarak değerlendirilir ("Bölümünüz ilandaki program listesinde yok"). Bu kural "Doğrulanamayanlar" listesinin gereksiz şişmesini önler.
3. **Kesin Pozisyon Kimliği:**
   Kariyer Kapısı alımlarında `source_job_id = ilan guid`, pozisyon kimliği ise `{ilan guid}:{degerlemeAsamalariGuid}` olarak belirlenmiştir. Her iki GUID de API yanıtlarında kalıcıdır.
4. **KPSS Yıl Kuralı:**
   Lisans KPSS her yıl, önlisans ve ortaöğretim KPSS ise yalnızca çift yıllarda (2024, 2026 vb.) düzenlenmektedir. Dinamik yıl kuralı sistem saatine dayanır; ÖSYM'nin olağanüstü sınav takvimi değişikliklerinde kural tablosu elle revizyon gerektirebilir. Sınavsız aşamalarda (`sinavsizAsama=1`) KPSS şartı aranmaz.
5. **Kontrol Edilmeyen Şartlar:**
   Kullanıcı profilinde yaş ve cinsiyet alanları bulunmadığından; yaş sınırı, cinsiyet, askerlik, sağlık kurulu raporu, boy/kilo endeksi, özel güvenlik kimlik kartı (5188 sayılı Kanun), örgün öğrenci olmama gibi şartlar bot tarafından otomatik denetlenemez (eşleşme durumunu değiştirmez); kartlarda tek satır özet, kritik uyarı satırı ve adaya kontrol listesi sunan `📋 Şartların tamamı` detay butonuyla sunulur.
6. **KPSS En Düşük Puan Eşiği:**
   İlan metninde taban puan koşulu varsa (örn: 55 ve üzeri puan), adayın ilgili KPSS puanı eşiğin altındaysa `UYUMSUZ`, puan girilmemişse `BELİRSİZ` olarak sonuçlandırılır.
7. **Kayıtlı İlanların `--yenile` Olmadan Güncellenmemesi (Aşama 14):**
   `fetch-live` hedef veritabanında zaten kayıtlı olan ilanları salt okunur modda tespit edip detay isteklerini yapmadan atlar; `--yenile` bayrağı verilmedikçe kayıtlı ilanların değişen alanları veya yeni pozisyonları tekrar çekilip güncellenmez.
8. **Ek PDF Tablosu / Kılavuz Mezuniyet Alanlarının Çözülememesi:**
   Kariyer Kapısı metninde bölüm listesi yer almayıp ek PDF tablosuna veya harici kılavuza yönlendirme yapılan pozisyonların eğitim koşulları otomatik çözülemez ve temkinli olarak `UNRESOLVED` (`BELİRSİZ`) kalır.
9. **Otomatik Denetlenmeyen Şartlar (Cinsiyet, Boy/Kilo, 5188, Yaş, Sağlık, Örgün Öğrenci):**
   Kullanıcı profilinde bu alanlar bulunmadığından; cinsiyet, boy/kilo endeksi, 5188 Özel Güvenlik Kanunu şartları, yaş, sağlık/vardiya ve örgün öğrenci olmama şartları otomatik kontrol edilmez, adaya incelemesi için sunulur.
10. **Tarih ve Bitiş Süresi Değerlendirmesinde Farklı Davranışlar (Saat Dilimi ve Hassasiyet Ayrımı):**
    Sistemde ilan başvuru bitiş süreleri iki farklı modülde farklı kurallarla değerlendirilmektedir:
    - Bot tarafında (`kamudan/handlers/ilanlar_handler.py:577-604` `is_job_expired`): Yalnızca tarihe (`YYYY-MM-DD`) ve UTC gününe bakar; saat bilgisini dikkate almaz. Bu nedenle bitiş saati 16:00 olan bir ilan o günün sonuna kadar (UTC gün bitimine dek) bot arayüzünde görünmeye devam eder.
    - Canlı çekme tarafında (`kamudan/scrapers/live_fetcher.py:230-248` `is_deadline_active`): Tam tarih ve saate (`YYYY-MM-DDTHH:MM:SS`), bilgisayarın yerel sistem saatine göre bakar. Bu nedenle saat 16:00'da biten bir ilan saat 16:00 geçtikten sonra `fetch-live` listesinde "Süresi geçmiş" olarak elenir ve atlanır.
    İki modül arasında saat dilimi dönüşümü (timezone-aware) ve ortak bir saat standardı bulunmamaktadır.
11. **Tek Kaynak Varsayımı:**
    Sistem tek kaynak olarak Kariyer Kapısı API yapısını ve veri şablonlarını varsayar; diğer resmi portallar doğrudan taranmaz.
12. **Etkileşimli Onayda `EVET` Zorunluluğu:**
    `fetch-live --allow-production` ile üretim veritabanına aktarım sırasında güvenlik onayı küçük harf "evet" değil kesinlikle büyük harfle `EVET` olarak girilmelidir.
13. **Kod Uydurmama Politikası ve Boş Alt İlanlı Kayıtlar (Aşama 15):**
    ÖSYM nitelik CSV sözlüğünde birebir karşılığı bulunmayan genel fakülte adları (örn. İktisadi ve İdari Bilimler, Siyasal Bilgiler), CSV dışı program/tekil meslek dalı adları ve yalnızca harici PDF tablolarına yönlendiren pozisyonlar (`is_external_reference`) için kod uydurulmaz; dürüstçe `UNRESOLVED` / temkinli `BELİRSİZ` bırakılır. Kariyer Kapısı API'sinin `GetAltIlanInfoByIlanIdPublic` yanıtında boş liste (`[]`) döndürdüğü ilanlar (örn. İçişleri Bakanlığı, TCDD) ayrıştırılamaz ve çekim özetinde atlanan/hatalı kayıt olarak raporlanır.

---

## 🎯 Kullanıcıdan (Sizden) Beklenen Kararlar

1. **Canlı İlan Verisi Çekme Yöntemi:**
   - Kariyer Kapısı herkese açık API uç noktalarına doğrudan HTTP POST istekleri ile periyodik bir tarayıcı (crawler) servisi yazılması uygun mudur?
2. **Otomatik Tarama Modeli ve Zamanlama:**
   - Canlı tarayıcı ayrı bir bağımsız arka plan servisi (daemon / systemd timer / cron) olarak mı çalışmalı? Günlük tarama saati ve sıklığı ne olmalıdır?

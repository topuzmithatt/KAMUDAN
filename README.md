# KAMUDAN Telegram Bot (@KamudanIlan_Bot)

KAMUDAN, Türkiye'deki kamu personeli alım ilanlarını (Kariyer Kapısı vb.) takip eden, kullanıcı profili ile ilan koşullarını karşılaştıran ve adaylara ilgili ilanları Türkçe olarak sunan Telegram botudur.

## 📌 Pozisyon Kimlik Politikası (Position Identity Policy)
> **DİKKAT:** GEÇİCİ, `degerlemeAsamalariGuid`'in pozisyon kimliği olduğu doğrulanmadı.
> Kariyer Kapısı alt-kadro verilerinde üst düzey bir birincil anahtar (PK) açıkça verilmediğinden, şimdiki adaptör `degerlemeAsamalariGuid` mevcutsa geçici olarak `{source_job_id}:{guid}` biçiminde pozisyon kimliği üretmektedir. GUID bulunmadığı durumlarda ise unvan, hizmet sınıfı, kadro derecesi ve ilk metin parçasından türetilen deterministik SHA-256 parmak izi (`{source_job_id}:p{index}_{hash}`) kullanılmaktadır. İlan başlığı (`ilanBaslik`) dinamik ve değişken olabildiğinden kimlik üretiminde tek başına kullanılmaz.

---

## 🛠️ Mimari ve Teknik Yığın
- **Dil:** Python 3.12+ (Python 3.14 ile tam uyumlu)
- **Kütüphane:** `python-telegram-bot` (asenkron Application + ConversationHandler, polling)
- **Veritabanı:** SQLite3 (`KAMUDAN_DB` ortam değişkeninden mutlak yola çözümlenir, idempotent migrasyonlar)
- **Test Çatısı:** `pytest` (asyncio ve anyio eklentileri)

---

## 🧩 Eşleştirme Motoru (Matching Engine)
`kamudan/matching.py` ve `kamudan/education_conditions.py` modülleri kullanıcı profili ile `JobPosition` varlıklarını karşılaştırır.
- **Çıktı:** `MatchResult` (status, matched_fields, conflicted_fields, unverified_fields, uncontrolled_conditions, explanation, is_general_quota_disallowed, evidence_notes).
- **Durumlar:** `EŞLEŞİYOR` / `BELİRSİZ` / `UYUMSUZ` / `İNCELEME GEREKLİ`.
- **Koşul Ağacı:** `ALL_OF`, `ANY_OF`, `UNRESOLVED` düğümleri.
  - Boş `ALL_OF`/`ANY_OF` olumlu sonuç üretmez (`UNCERTAIN`).
  - `UNRESOLVED` asla olumluya dönüşmez; çözülmüş bir alternatif UNRESOLVED kardeşinin kanıtını silmez ama sonucu `EŞLEŞİYOR` yapmaz.
  - Yinelenen düğüm kimlikleri `ValueError` ile kesinlikle reddedilir.
- **Açıklama İlkesi:** "Kesinlikle uygun" ifadesi hiçbir koşulda kullanılmaz. Açıklamalar daima "profil bilgilerinize göre eşleşiyor, kontrol edilmeyen şartlar var" şeklinde temkinli kurulur.

---

## 📅 Çoklu KPSS Modeli ve Migrasyon (v3)
- `user_kpss` tablosu (`user_id` FK, `kpss_year`, `kpss_type`, `kpss_score` nullable) ile adaylar birden fazla yıl ve puan türünde sınav sonucu kaydedebilir.
- Sınav puan türleri `P + rakam` (örn. `P3`, `P93`, `P94`) biçimindedir.
- Eski `user_profiles.kpss_year` ve `user_profiles.kpss_score` alanları geriye dönük uyumluluk ve güvenli rollback amacıyla veritabanında bırakılmış, ancak veri modeli ve kod seviyesinde `user_kpss` tablosuna bağlanarak deprecated edilmiştir. İdempotent migrasyon (v3) ile mevcut veriler `kpss_type = NULL` olarak taşınmıştır.

---

## 🧪 Testleri Çalıştırma
```bash
# Sanal ortamı etkinleştirin (Windows PowerShell)
.\.venv\Scripts\Activate.ps1

# Tüm testleri çalıştırın
pytest -v
```

---

## 🚀 Demo ve Fixture İçe Aktarma (CLI)

Geliştirme ve deneme amaçlı gerçek ya da sentetik ilan fixture dosyalarını içe aktarmak için `import-fixture` komutu kullanılır:

```bash
# 1. Kuru Çalıştırma (Dry-run - Varsayılan, DB'ye yazmaz):
python -m kamudan.cli import-fixture tests/fixtures/ornek_ilan_pozisyonlari.json --db data/demo.sqlite3

# 2. Gerçek Yazma (--write bayrağı ile):
python -m kamudan.cli import-fixture tests/fixtures/ornek_ilan_pozisyonlari.json --db data/demo.sqlite3 --write
```

### 🛡️ Güvenlik ve Üretim DB Koruması
- **Üretim Koruması:** `import-fixture` komutu, üretim veritabanı olan `data/kamudan.sqlite3` dosyasına yazmayı **KESİNLİKLE REDDEDER**. Yalnızca farklı bir dosya yolu (örn. `data/demo.sqlite3`) belirtildiğinde yazma işlemine izin verir.
- **Eksik Alanlar:** Üst düzey kurum, son başvuru tarihi ve kaynak linki bulunmayan ham fixture'larda bu alanlar otomatik olarak `belirtilmemiş` olarak işaretlenir.
- **Demo Veritabanıyla Botu Çalıştırma:**
  ```powershell
  $env:KAMUDAN_DB = "data/demo.sqlite3"
  python -m kamudan.bot
  ```


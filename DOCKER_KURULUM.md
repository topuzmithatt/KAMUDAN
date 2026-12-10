# KAMUDAN — Docker Kurulum ve 7/24 Yayına Alma Rehberi

Bu rehber, **KAMUDAN Telegram Botu** ve gömülü **SBB PDF WebView sunucusunu** (`port 8765`) tek komutla Docker üzerinde (hem yerel bilgisayarda hem de 7/24 Linux VPS sunucuda) çalıştırman için gereken tüm adımları içerir.

---

## 1. Gereksinimler

- **Windows / macOS (Yerel):** [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- **Linux VPS (7/24 Canlı):** Ubuntu 22.04+ / Debian 12+ üzerinde Docker Engine + Docker Compose v2:
  ```bash
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker $USER
  # Yeni oturum açtıktan sonra doğrula:
  docker --version && docker compose version
  ```

---

## 2. `.env` Dosyasını Hazırlama

Proje kök klasöründe `.env.example` dosyasını kopyalayıp `.env` oluştur:

```bash
cp .env.example .env
```

`.env` içindeki kritik satırları düzenle:

```env
# Zorunlu: BotFather'dan alınan Telegram token
TELEGRAM_BOT_TOKEN=123456:ABC-DEF...

# SQLite veritabanı yolu (./data volume'u içinde kalıcı tutulur)
KAMUDAN_DB=data/kamudan.sqlite3
MIN_KPSS_YEAR=2024
LOG_LEVEL=INFO

# Kariyer Kapısı doğrudan ilan linki
ILAN_URL_TEMPLATE=https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i={guid}

# Gömülü SBB PDF WebView sunucusu
PDF_SERVER_ENABLED=true
PDF_SERVER_HOST=0.0.0.0
PDF_SERVER_PORT=8765

# Kullanıcıların telefon/tarayıcıdan açacağı dış adres:
# - Yerel Wi-Fi testi için:   http://192.168.0.104:8765
# - Canlı sunucuda (HTTPS):   https://pdf.seninalanadin.com
SBB_PDF_BASE_URL=https://pdf.seninalanadin.com

# Otonom bildirim ve ilan tarama ayarları
AUTO_NOTIFY_ENABLED=true
AUTO_NOTIFY_INTERVAL_MINUTES=30
AUTO_FETCH_LIVE=true
AUTO_FETCH_SBB=true
AUTO_FETCH_SBB_INTERVAL_HOURS=6
AUTO_FETCH_SBB_MAX_ILAN=15

# Üretim DB yedek rotasyonu (en yeni 5 yedek tutulur)
DB_BACKUP_KEEP_COUNT=5
```

> **Önemli:** Aynı Telegram token'ı ile **aynı anda iki bot kopyası çalışmamalıdır**. Docker konteynerini başlatmadan önce bilgisayarındaki yerel `python -m kamudan.bot` sürecini durdur (aksi hâlde Telegram `Conflict` hatası verir).

---

## 3. Veri Klasörünü (`./data`) Hazırlama

`docker-compose.yml` içindeki `./data:/app/data` bağlantısı sayesinde SQLite veritabanın ve PDF önbelleğin konteyner güncellense bile **asla silinmez**.

Yeni bir VPS'e taşırken mevcut veritabanını ve statik sözlükleri sunucudaki `./data/` klasörüne kopyaladığından emin ol:
- `data/nitelik_ortaogretim.csv`, `data/nitelik_onlisans.csv`, `data/nitelik_lisans.csv` (zorunlu — repoda mevcut)
- `data/tr_locations.json` (zorunlu — repoda mevcut)
- `data/kamudan.sqlite3` (mevcut profiller, aktif ilanlar ve 2020–2026 arşivi taşımak için isteğe bağlı; yoksa ilk açılışta boş şema + ÖSYM kodları kurulur)

---

## 4. Konteyneri Derleme ve Başlatma

Proje ana klasöründe tek komut yeterli:

```bash
docker compose up -d --build
```

### Durum ve Log Kontrolü

```bash
# Konteyner sağlık durumu (healthy görünmeli)
docker compose ps

# Canlı logları izle (sıfır PTBUserWarning ile temiz başlamalı)
docker compose logs -f

# PDF sunucusu sağlık testi
curl http://127.0.0.1:8765/health
# Beklenen çıktı: {"status":"ok"}
```

---

## 5. Telefondan Her Yerden Erişim İçin HTTPS (`SBB_PDF_BASE_URL`)

Botu bir Linux VPS'e aldığında SBB PDF'lerinin mobil veride de güvenli `https://` üzerinden açılması için **2 kolay seçenekten** birini kullanabilirsin:

### Seçenek A — Kendi Alan Adın Varsa: Caddy (Otomatik Ücretsiz SSL)
Sunucuda Caddy kuruluysa `/etc/caddy/Caddyfile` içine yalnızca 3 satır ekle:

```caddyfile
pdf.seninalanadin.com {
    reverse_proxy 127.0.0.1:8765
}
```
Caddy, Let's Encrypt HTTPS sertifikasını otomatik alır. `.env` içine `SBB_PDF_BASE_URL=https://pdf.seninalanadin.com` yazıp `docker compose restart` yapman yeterli.

### Seçenek B — Alan Adın Yoksa: Cloudflare Tunnel (Ücretsiz HTTPS, Port Açmaya Gerek Yok)
Sunucuda (veya yerel PC'de) `cloudflared` çalıştır:

```bash
cloudflared tunnel --url http://127.0.0.1:8765
```
Çıkan `https://xxxx.trycloudflare.com` adresini (veya Cloudflare hesabında sabitlediğin tünel domainini) `.env` içindeki `SBB_PDF_BASE_URL` satırına yaz ve konteyneri yeniden başlat:

```bash
docker compose up -d --force-recreate
```

---

## 6. Günlük İşletim ve Güncelleme Komutları

| İşlem | Komut |
|---|---|
| Kod güncellendikten sonra yeniden derle & başlat | `git pull && docker compose up -d --build` |
| Konteyneri yeniden başlat (`.env` değişince) | `docker compose up -d --force-recreate` |
| Konteyneri durdur | `docker compose down` |
| Konteyner içinde DB durumunu gör | `docker compose exec kamudan-bot python -m kamudan.cli status` |
| Konteyner içinde SBB analiz raporu al | `docker compose exec kamudan-bot python -m kamudan.cli sbb-analiz --db data/kamudan.sqlite3` |
| Manuel tek seferlik SBB çekimi çalıştır | `docker compose exec kamudan-bot python -m kamudan.cli fetch-sbb --confirm-live --write --allow-production --yes` |

---

## 7. Yedekleme ve Sorun Giderme

- **Otomatik Yedek Rotasyonu:** Her üretim yazımında `data/kamudan.sqlite3.yedek-<tarih>` oluşturulur ve yalnızca son `DB_BACKUP_KEEP_COUNT` (varsayılan `5`) yedek tutulur.
- **Telegram `Conflict` uyarısı alırsan:** Başka bir yerde (ör. bilgisayarında veya eski bir sunucuda) aynı token ile çalışan ikinci bir bot kopyası açıktır; onu kapatıp `docker compose restart` yap. Kısa çakışmalarda bot kendini kapatmaz; diğer kopya düşünce polling yeniden bağlanır. Sürekli Conflict görürsen yine de ikinci süreci kapat.
- **PDF açılmıyor / zaman aşımı veriyorsa:**
  1. `docker compose ps` ile `healthy` olduğunu doğrula.
  2. `curl http://127.0.0.1:8765/health` yanıtını kontrol et.
  3. `.env` içindeki `SBB_PDF_BASE_URL` adresinin telefon tarayıcısından erişilebilir olduğundan emin ol (değiştirdikten sonra Telegram'da yeniden `/ilanlar` çalıştır).


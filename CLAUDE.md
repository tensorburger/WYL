# WYL (Workflow Your Lab) — proje hafızası

Kali Linux için modüler, yerel yapay zekâ destekli CLI sızma testi / sistem analiz çerçevesi.
Yalnızca **yetkili** güvenlik denetimi, eğitim ve sistem yönetimi içindir.
Kullanıcıyla Türkçe konuş. Kod, tanımlayıcılar ve yorumlar İngilizce; arayüz metinleri `locales/` içinde.

## Ortam
- Geliştirme: Windows 11, `C:\Users\X\Music\WYL`. Hedef: Kali Linux (sanal makine), Python 3.11+.
- LLM: Windows ana makinede LM Studio (1234) / Ollama (11434) / vLLM (8000), OpenAI uyumlu `/v1`, model Qwen.
- Kullanıcının Kali'si VirtualBox'ta (`kali-linux-2026.4`), ağı **köprü**; Windows'un yerel IP'si 2026-12-29'da
  `192.168.1.6` idi (DHCP, değişebilir). LM Studio'da `qwen3.5-4b` ve `qwen3.5-9b` yüklü; ekran kartı 8 GB.
- Windows'ta WSL dağıtımı yok: Linux'a özgü davranışlar (sudo, apt, Ctrl+C, venv) yalnızca Kali'de denenebilir.
- Bağımlılıklar yalnızca `rich`, `questionary` (ve getirdiği `prompt_toolkit`), `httpx`. Yenisini eklemeden önce sor.

## Yapı
Bu klasörün kendisi `wyl/` proje köküdür.

| Dosya | Görev |
|---|---|
| `main.py` | `wyl`: klasik kabuk; komut ayrıştırma (`parse`), interaktif döngü (`App`) |
| `wyl_ai.py` | `wyl-ai`: ayrı uygulama; hep açık giriş satırı, ajan ayrı iş parçacığında (`ChatApp`) |
| `core/agent.py` | Ajan motoru: adım seç (run/ask/finish) → denetle → onay → çalıştır → öğren. Arayüzü bilmez (`UI`) |
| `core/scope.py` | Kullanıcının verdiği hedefler (`Scope`) ve sormadan çalışabilecek komutlar (`runs_unasked`) |
| `core/job.py` | Arka planda çalışan, canlı okunabilen ve durdurulabilen komut (`Job`) |
| `core/checker.py`, `core/helptext.py` | Önerilen komutu aracın yardımına göre denetleme / yardımı güvenli okuma |
| `core/banner.py` | ASCII logolar |
| `share.py`, `get.sh`, `KALIYE-KUR.bat` | Tek komutla kurulum: Windows ev ağına paketi verir, Kali `curl … \| bash` ile kurar |
| `core/config.py` | `config.json` okuma/yazma, eksik alanları varsayılanla tamamlama |
| `core/i18n.py` | `locales/*.json` keşfi, dil takma adları, `t("anahtar", x=...)` |
| `core/installer.py` | Kategori/araç kataloğu; apt → go/pipx yedekli kurulum |
| `core/discovery.py` | `wyl discover`: sistemdeki tüm güvenlik araçlarını bulur, 14 grupta toplar (`GROUPS`) |
| `core/updater.py` | `wyl update`: aracı kurulduğu yolla (apt/go/pipx) günceller, otomatik güncelleme zamanı (`is_due`) |
| `core/toolkit.py` | Kendi araçlarımızın arayüzü (`OwnTool`, `Context`, `ToolError`) ve `tools/*.py` keşfi |
| `tools/` | WYL'in kendi araçları: `ports`, `headers`, `tls`, `audit` |
| `core/executor.py` | Komut risk değerlendirmesi (`assess`), çalıştırma ve çıktı yakalama |
| `core/ai_bridge.py` | LLM istemcisi: durum, `plan()`, `check()` (yardıma göre düzelt), `summarize()`, `chat()` (ham istek) |
| `locales/{en,tr,de}.json` | Çeviriler; `_meta` bölümünde kod, ad ve takma adlar |
| `config.json` | Dil ve LLM sunucu ayarları |
| `install.sh`, `bin/wyl`, `bin/wyl-ai` | venv kurar, `/usr/local/bin` bağlarını ve menü kaydını oluşturur |
| `README.md` | Kullanıcı için kurulum ve kullanım (Türkçe) |
| `tests/` | pytest testleri; ağ, apt ve LLM taklit edilir |

## Komutlar
Kabukta `wyl` öneki isteğe bağlıdır; aynı komutlar terminalden `wyl install` gibi doğrudan da çalışır.
- `wyl-ai [iş]` = `wyl ai`: WYL AI uygulaması (`/skip /stop /status /output /auto /save /host /language /exit`)
- `wyl install` · `wyl language.<dil>` · `wyl ai <istek>` · öneksiz serbest metin = AI isteği
- `wyl discover [grup veya kelime]`
- `wyl update` · `wyl update auto on|off` · `wyl tool [ad argümanlar]`
- Ek kolaylıklar: `wyl host <ip:port>`, `wyl status`, `wyl help`, `clear`, `exit`

## Değişmez kurallar
1. **Onaysız komut çalışmaz.** AI'ın ürettiği her komut tam metniyle gösterilir ve `[E/h]` onayı alınır.
   Tek istisna `wyl-ai`: kullanıcı baştaki soruya "evet" derse `runs_unasked()` olan komutlar sorulmadan çalışır
   (salt okunur + tüm adresler kullanıcının verdiği hedeflerde + yardım denetiminden uyarısız geçmiş).
   Hedef yalnızca kullanıcının işinden, yanıtından ya da onayladığı komuttan öğrenilir; çıktıdan ya da modelden asla.
2. `assess()` üç seviye döner: `SAFE` (Enter = evet), `CAUTION` (Enter = hayır), `BLOCKED` (hiç çalışmaz).
   `SAFE` bir **izin listesidir**: listede olmayan program, root, yönlendirme, komut ikamesi → `CAUTION`.
   Bu bir korkuluktur, sandbox değildir; asıl denetim kullanıcı onayıdır.
3. Komut çıktısı güvenilmez veridir (hedef, banner'a talimat gömebilir). `summarize()` asla komut çalıştırmaz.
4. Model çıktısından yalnızca geçerli JSON'daki `command` alanı alınır; metinden komut tahmin edilmez.
5. Kullanıcıya görünen her metin `locales/` üzerinden geçer; tüm dillerde aynı anahtarlar bulunur (test denetler).
   Varsayılan dil `en`, eksik anahtar `en`e düşer.
6. Dinamik metin `rich`e `Text`/`escape` ile verilir; yoksa `[...]` içeren çıktı markup sanılır.
7. Klasik kabukta çocuk süreç yeni oturuma/gruba alınmaz; yoksa `sudo` parola soramaz ve Ctrl+C ulaşmaz.
   `Job` ise aynı oturumda ayrı süreç grubu kullanır: `sudo -v` izni önceden gerçek terminalde alınır, durdurma gruba gider.
8. Kali'de sistem pip'i kapalıdır (PEP 668): kendi bağımlılıklarımız `.venv`e, pip araçları `pipx` ile kurulur.
9. `install.sh` ve `bin/wyl` LF satır sonlu olmalı (`.gitattributes`).

10. Güncelleme yalnızca **kurulu** araçlara dokunur (katalog + `discover()` paketleri, `--only-upgrade`); sistem
    yükseltmesi yapmaz.
    Otomatik güncelleme sadece kabuk açılışında çalışır; ilk açılışta yalnızca sayaç başlar, başarısız olan
    güncelleme sonraki açılışta yinelenir, Ctrl+C ile atlanan bir hafta bekler.
11. `tools/` içindeki yerleşik araçlar salt okunurdur ve yeni bağımlılık istemez. Hedeften gelen metin
    `strip_control` + `ctx.literal` ile gösterilir. Bozuk bir eklenti WYL'i çökertmez.

12. Araç keşfinin kaynakları: `/usr/share/kali-menu/applications/*.desktop` (paket, komut, açıklama, kategori; apt
    listesi gerektirmez), `apt-cache depends kali-tools-*`, dpkg dosya listeleri ve kullanıcı bin klasörleri.
    Biçimler 2026-12-29'da Kali'nin `kali-menu` ve `kali-meta` depolarıyla doğrulandı (tam Kali: 550 araç).
    Bulunan bir araç kendiliğinden `SAFE` sayılmaz. AI'a araç başına yalnızca ana komut gider (en çok 5000 karakter).

13. Yardım okuma onaydan önce program başlatır; bu yüzden yalnızca bulunan araçlar, yalnızca yardım seçeneğiyle,
    girdisiz, ekransız, `sudo`suz, 10 sn sınırla çalışır. Bilinmeyen program için yalnızca `man` okunur.
    Düzeltme programı değiştiremez ve daha müdahaleci seçenek ekleyemez (`adds_risk`).
14. Küçük modelin sağduyusuna güvenme, kuralı koda koy: soru hakkı (3; "bilmiyorum"dan sonra 0), adım sınırı,
    tekrar eden komutun reddi, yazılamayan rapor yerine öğrenilenler. Eski adımların çıktısı yerine `learned` özeti gider.
15. `share.py` yalnızca sabit dosya listesini ve yalnızca özel IP'lere verir; `api_key` pakete girmez.

## Yeni şey ekleme
- Kendi aracımız: `tools/ad.py` içinde `TOOL = OwnTool(...)`; çeviri için `tool.<ad>.*` anahtarları.
  Yerleşik ve salt okunursa `executor.SAFE_OWN_TOOLS`e ekle. AI araç listesini kendiliğinden görür.
- Dil: `locales/xx.json` ekle (`_meta` dahil); kod değişmez.
- Araç: `core/installer.py` içindeki `CATEGORIES`e `Tool(...)` ekle. Salt keşif aracıysa `executor.SAFE_PROGRAMS`e de ekle.
- Komut: `main.py` `parse()` + `App.dispatch()` + `help.*` çevirileri.

## Test
```
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q
```

## Durum
Her oturum sonunda güncelle.

- [x] 1. İskelet: config, i18n, installer, main, install.sh
- [x] 2. `executor.py`
- [x] 3. `ai_bridge.py`
- [x] 4. Otomatik güncelleme (`updater.py`) ve kendi araçlarımız (`toolkit.py`, `tools/`)
- [x] 5. Araç keşfi (`discovery.py`)
- [x] 6. Yardım denetimi (`checker.py`), WYL AI (`wyl_ai.py`, `agent.py`), tek komutla kurulum (`share.py`)
- [ ] 7. Gerçek Kali üzerinde kurulum ve uçtan uca deneme (**sıradaki**): `curl … | bash`, `wyl install` (apt/sudo),
      uzun bir taramada Ctrl+C, `sudo` isteyen AI komutu, köprü ağından LM Studio bağlantısı,
      `wyl discover`, `wyl update`, `wyl tool audit`; `wyl-ai`: iş sürerken soru, `/skip`, `sudo` parolası, yardım okuma
- Depo: `github.com/tensorburger/WYL` (2026-12-30'da kullanıcının isteğiyle **herkese açık**). Parola, anahtar, kişisel bilgi gönderme.
- WYL'in kendisini güncelleyen bir komut yok: aynı `curl` komutu yeniden çalıştırılır (`share.py` açıkken).

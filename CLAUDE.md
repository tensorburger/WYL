# WYL (Workflow Your Lab) — proje hafızası

Kali Linux için modüler, yerel yapay zekâ destekli sızma testi / sistem analiz programı.
Tek program, tek isim: **WYL** (2026-12-30'da kullanıcı "WYL AI" adını istemedi). Terminalde `/WYL` ile açılır.
Hedef: yeni başlayan biri hiçbir aracın seçeneğini bilmeden her aracı kullanabilsin; ekran sade ve sevilen bir şey olsun.
Yalnızca **yetkili** güvenlik denetimi, eğitim ve sistem yönetimi içindir.
Kullanıcıyla Türkçe konuş. Kod, tanımlayıcılar ve yorumlar İngilizce; arayüz metinleri `locales/` içinde.

## Ortam
- Geliştirme: Windows 11, `C:\Users\X\Music\WYL`. Hedef: Kali Linux (sanal makine), Python 3.11+.
- LLM: Windows ana makinede LM Studio (1234) / Ollama (11434) / vLLM (8000), OpenAI uyumlu `/v1`, model Qwen.
- Kullanıcının Kali'si VirtualBox'ta (`kali-linux-2026.4`), ağı **köprü**; Windows'un yerel IP'si 2026-12-29'da
  `192.168.1.6` idi (DHCP, değişebilir). LM Studio'da `qwen3.5-4b`, `qwen3.5-9b` ve
  2026-12-30'dan beri kullanılan `huihui-qwen3.5-9b-abliterated` (kullanıcının isteği) var; ekran kartı 8 GB.
- Windows'ta WSL dağıtımı yok: Linux'a özgü davranışlar (sudo, apt, Ctrl+C, venv) yalnızca Kali'de denenebilir.
- Bağımlılıklar yalnızca `rich`, `questionary` (ve getirdiği `prompt_toolkit`), `httpx`. Yenisini eklemeden önce sor.

## Yapı
Bu klasörün kendisi `wyl/` proje köküdür.

| Dosya | Görev |
|---|---|
| `main.py` | Giriş noktası: tek başına `wyl` ekranı açar (`open_screen`), `wyl <komut>` tek komut çalıştırır (`App`) |
| `wyl_app.py` | Tam ekran arayüz (`WylApp`): solda sayfa yığını, sağda günlük, altta tek giriş satırı; iş ayrı iş parçacığında |
| `core/screen.py` | Ekran parçaları: `Page`/`Item`, `ListControl`, `Log`; araçları ve AI'ı bilmez |
| `core/setup.py` | Araçları kendiliğinden ayarlama: hazır işler (`RECIPES`), AI'ın yazdığı işler (`ToolSetup`), boşluk doldurma |
| `core/agent.py` | Ajan motoru: adım seç (run/ask/finish) → denetle → onay → çalıştır → öğren; `run_action` listeden seçilen iş. Arayüzü bilmez (`UI`) |
| `core/scope.py` | Kullanıcının verdiği hedefler (`Scope`) ve sormadan çalışabilecek komutlar (`runs_unasked`) |
| `core/job.py` | Arka planda çalışan, canlı okunabilen ve durdurulabilen komut (`Job`) |
| `core/checker.py`, `core/helptext.py` | Önerilen komutu aracın yardımına göre denetleme / yardımı güvenli okuma |
| `core/banner.py` | ASCII logo |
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
| `install.sh`, `bin/wyl` | venv kurar; `/WYL`, `/wyl`, `/usr/local/bin/{wyl,WYL}` bağlarını ve menü kaydını oluşturur |
| `README.md` | Kullanıcı için kurulum ve kullanım (Türkçe) |
| `tests/` | pytest testleri; ağ, apt ve LLM taklit edilir |

## Komutlar
- `/WYL`, `wyl`, `WYL`: ekranı açar. Ekranda `/target /skip /stop /status /output /auto /save /install /update /host
  /language /help /exit`; `wyl ...` diye yazılan satır terminalde çalışıp geri döner.
- `wyl install` · `wyl language.<dil>` · `wyl ai <istek>` (tek komutluk istek)
- `wyl discover [grup veya kelime]`
- `wyl update` · `wyl update auto on|off` · `wyl tool [ad argümanlar]`
- Ek kolaylıklar: `wyl host <ip:port>`, `wyl status`, `wyl help`

## Değişmez kurallar
1. **Onaysız komut çalışmaz.** AI'ın ürettiği her komut tam metniyle gösterilir ve `[E/h]` onayı alınır.
   İki istisna, ikisi de yalnızca `runs_unasked()` olan komutlar için: (a) kullanıcı "sormadan çalışsın mı?" sorusuna
   evet dedi; (b) listeden **hazır** (`trusted`) bir iş seçti, komut listenin altında görünüyordu. AI'ın yazdığı iş hep sorulur.
   (`runs_unasked`: salt okunur + tüm adresler kullanıcının verdiği hedeflerde + yardım denetiminden uyarısız geçmiş).
   Hedef yalnızca kullanıcının işinden, yanıtından ya da onayladığı komuttan öğrenilir; çıktıdan ya da modelden asla.
2. `assess()` üç seviye döner: `SAFE` (Enter = evet), `CAUTION` (Enter = hayır), `BLOCKED` (hiç çalışmaz).
   `SAFE` bir **izin listesidir**: listede olmayan program, root, yönlendirme, komut ikamesi → `CAUTION`.
   Bu bir korkuluktur, sandbox değildir; asıl denetim kullanıcı onayıdır.
3. Komut çıktısı güvenilmez veridir (hedef, banner'a talimat gömebilir). `summarize()` asla komut çalıştırmaz.
4. Model çıktısından yalnızca geçerli JSON'daki `command` alanı alınır; metinden komut tahmin edilmez.
5. Kullanıcıya görünen her metin `locales/` üzerinden geçer; tüm dillerde aynı anahtarlar bulunur (test denetler).
   Varsayılan dil `en`, eksik anahtar `en`e düşer.
6. Dinamik metin `rich`e `Text`/`escape` ile verilir; yoksa `[...]` içeren çıktı markup sanılır.
7. `wyl <komut>` ile çalışan çocuk süreç yeni oturuma/gruba alınmaz; yoksa `sudo` parola soramaz ve Ctrl+C ulaşmaz.
   `Job` ise aynı oturumda ayrı süreç grubu kullanır: `sudo -v` izni önceden gerçek terminalde alınır, durdurma gruba gider.
8. Kali'de sistem pip'i kapalıdır (PEP 668): kendi bağımlılıklarımız `.venv`e, pip araçları `pipx` ile kurulur.
9. `install.sh` ve `bin/wyl` LF satır sonlu olmalı (`.gitattributes`).

10. Güncelleme yalnızca **kurulu** araçlara dokunur (katalog + `discover()` paketleri, `--only-upgrade`); sistem
    yükseltmesi yapmaz.
    Otomatik güncelleme sadece ekran açılmadan önce çalışır; ilk açılışta yalnızca sayaç başlar, başarısız olan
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
    tekrar eden komutun reddi, kendi araçlarımızın yanlış kullanımı (`scope.misuse`), yazılamayan rapor yerine öğrenilenler. Eski adımların çıktısı yerine `learned` özeti gider.
    İş başlayıp bir komut çalıştıktan sonra model soru soramaz.
    **Laf değil iş:** model asla "sonraki adımda yaparım" dememeli (kullanıcı 2026-12-30'da çok kızdı). "yap/tamam/devam et"
    onayda evet, rapordan sonra son öneriyi uygulama emridir (ilk adımda `finish` yasak). İş sürerken gelen emir öncekini
    bırakıp hemen başlar (`WylApp.obey`), soru işi durdurmaz; ayrımı `Agent.chat(question=False)` yapar.
    Kelimeler `locales` `confirm.*` / `question.words` listelerinde.
15. AI'ın yazdığı işler gösterilmeden `usable()`dan geçer: tek düz komut, aracın kendi programı, yardımda olan
    seçenekler, bilinen boşluklar. Önbellek (`~/.cache/wyl/actions.json`) okunurken de aynı denetim yapılır.
    Boşluklara giren değerler `fill()` içinde tırnaklanır; `-` ile başlayan değer kabul edilmez.
16. Gerçek terminal isteyen her şey (sudo parolası, kurulum, etkileşimli program) `on_terminal()` ile ana iş
    parçacığında, ekran kapalıyken çalışır. Yeni çıkan soruya ilk 0,6 sn'de basılan Enter sayılmaz (`GUARD_SECONDS`).
17. Depodaki `config.json`'u değiştirme: Kali'de `git pull`, yerelde değişmiş dosya yüzünden durur. Yeni ayar =
    yalnızca `core/config.py` `DEFAULTS`.
18. `share.py` yalnızca sabit dosya listesini ve yalnızca özel IP'lere verir; `api_key` pakete girmez.

## Yeni şey ekleme
- Kendi aracımız: `tools/ad.py` içinde `TOOL = OwnTool(...)`; çeviri için `tool.<ad>.*` anahtarları.
  Yerleşik ve salt okunursa `executor.SAFE_OWN_TOOLS`e ekle. AI araç listesini kendiliğinden görür.
- Dil: `locales/xx.json` ekle (`_meta` dahil); kod değişmez.
- Hazır iş: `core/setup.py` `RECIPES` (anahtar: paket adı) + `action.<ad>` çevirileri.
- Araç: `core/installer.py` içindeki `CATEGORIES`e `Tool(...)` ekle. Salt keşif aracıysa `executor.SAFE_PROGRAMS`e de ekle.
- Komut: `main.py` `parse()` + `App.dispatch()` + `help.*`; ekranda `COMMANDS` + `_command()` + `agent.help_*`.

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
- [x] 6. Yardım denetimi (`checker.py`), ajan (`agent.py`), tek komutla kurulum (`share.py`)
- [x] 7. Tek isim, tam ekran arayüz (`wyl_app.py`), kendi kendini ayarlayan araçlar (`setup.py`)
- [ ] 8. Gerçek Kali'de deneme (**sıradaki**). Kullanıcı 2026-12-30'da eski sürümü kurup çalıştırdı (AI bağlantısı ve
      `audit` çalıştı). Yeni ekranda bakılacaklar: `/WYL`, gerçek araç listesi, AI ile araç ayarlama, `sudo` parolası,
      `/install`, `/update`, uzun taramada Ctrl+C, terminalde program açıp geri dönme, `RECIPES` komutlarının doğruluğu
- Depo: `github.com/tensorburger/WYL` (2026-12-30'da kullanıcının isteğiyle **herkese açık**). Parola, anahtar, kişisel bilgi gönderme.
- `wyl update wyl` / ekranda **WYL'i güncelle**: `git pull --ff-only` + `install.sh` + yeniden açma. Kendiliğinden çalışmaz,
  yalnızca kullanıcı isteyince. `curl` ile kurulan kopya için aynı `curl` komutu yeniden çalıştırılır.

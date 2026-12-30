# WYL — Workflow Your Lab

Kali'deki bütün güvenlik araçları tek ekranda. Listeden seçersin ya da ne istediğini yazarsın; WYL aracı kendisi
ayarlar, çalıştırır ve sonucu senin dilinde açıklar. Hiçbir aracın seçeneklerini bilmen gerekmez.

```
 WYL │ Hedef: 192.168.1.0/24 (F2) │ ● qwen3.5-9b │ 550 araç
 Ne yapmak istersiniz?                  │ › Ağımdaki cihazları bul
▸ Ağımdaki cihazları bul                │ ╭─ Çalıştırılıyor ───────────────╮
  Bir cihazı incele                     │ │ nmap -sn 192.168.1.0/24        │
  Bir web sitesini denetle              │ ╰────────────────────────────────╯
  Bu bilgisayarı denetle                │ ╭─ Sonuç ────────────────────────╮
  Tüm araçlar  550                      │ │ Ağınızda 3 cihaz var: ...      │
 wyl ›
```

> Yalnızca sahibi olduğun ya da yazılı test iznin olan sistemlerde kullan.

## 1. Windows: AI sunucusunu aç

LM Studio ile (model örneği: `qwen3.5-9b`; ekran kartı belleği yetmezse `qwen3.5-4b`):

```powershell
lms load qwen3.5-9b -c 16384
```

```powershell
lms server start --port 1234 --bind 0.0.0.0
```

`0.0.0.0`, sunucuyu yerel ağındaki herkese açar ve parola sormaz; işin bitince `lms server stop` ile kapat.
Windows güvenlik duvarı sorarsa yalnızca **özel ağ** için izin ver.

Kali'nin kullanacağı IP, sanal makinenin ağ türüne bağlıdır:

| VirtualBox ağ türü | Windows'un adresi |
|---|---|
| Köprü (bridged) | Windows'un yerel IP'si (`ipconfig`, örn. `192.168.1.6`) |
| NAT | `10.0.2.2` |
| Yalnızca ana makine (host-only) | `192.168.56.1` |

## 2. Kali: tek komutla kur

1. Windows'ta `KALIYE-KUR.bat` dosyasına çift tıkla (ya da `python share.py`). Ekranda sana özel komut çıkar.
2. O komutu Kali terminaline yaz. Örnek:

```bash
curl -fsSL http://192.168.1.6:8765/kur | bash
```

Bu komut WYL'i (kendi araçlarımız dahil) `~/.local/share/wyl` içine kurar, AI adresini ayarlar ve Kali menüsüne
**WYL** ekler. `sudo` parolanı bir kez sorabilir. Yeni sürüm için aynı komutu yeniden çalıştır; ayarların
ve `tools/` içine eklediğin araçlar korunur. Kurulum bitince Windows'taki pencereyi kapat.

Paket yalnızca ev ağına, şifresiz (http) verilir; güvenmediğin bir ağda kullanma.

### Windows açık değilken: GitHub'dan kur

Depo herkese açık, giriş gerekmez:

```bash
git clone https://github.com/tensorburger/WYL.git ~/WYL && bash ~/WYL/install.sh
```

Yeni sürüm için WYL'in içinde **WYL'i güncelle**'yi seç (ya da `wyl update wyl`); indirir, kurar, yeniden açar. AI adresi yanlışsa WYL içinde `/host <ip:port>` yaz.

## 3. Aç ve kullan

```bash
/WYL
```

`wyl` ve `WYL` de aynı şeyi açar. İlk açılışta dilini seçersin.

- **Listeden seç:** ↑ ↓ ile gez, Enter ile seç, Esc ile geri dön. Fare de çalışır.
- **Araç bul:** Adını yazmaya başla (`sql`, `dns`); liste hemen süzülür.
- **Cümle yaz:** `Ağımda güvensiz bir cihaz var mı bak, ben anlamam`. WYL adım adım kendisi ilerler ve rapor verir.
- Alttaki satır, Enter'a basınca ne olacağını her an söyler.

### Araçları kim ayarlıyor?

WYL. Bir aracı açınca "Açık portları bul", "Gizli sayfaları bul" gibi hazır işler görürsün:

- Yaygın araçların işleri hazır gelir. Diğerlerinde yapay zekâ, aracın kendi yardımını okuyup işleri yazar. WYL bunları
  yardımla karşılaştırır, uymayanı atar ve sonucu hatırlar; bir sonraki açılış beklemez.
- Hedefi bir kez seçersin (F2), bütün araçlar onu kullanır. Bulunan cihazlar hedef listesine kendiliğinden eklenir.
- Ağ kartını, kelime ve parola listesini sistemden bulur. Yalnızca bilemeyeceği şeyi sorar (örneğin hangi dosya).
- Kendi penceresi olan programlar için **Terminalde kendim açayım** var; kapatınca WYL geri gelir.

### Onay

- Listeden seçtiğin hazır iş yalnızca bakıyorsa ve hedefi sen verdiysen hemen çalışır. Komutu, seçmeden önce listenin
  altında görürsün.
- Root isteyen, saldırı ya da parola denemesi yapan, yapay zekânın yazdığı ya da tanınmayan her komut önce sorulur.
- `rm -rf /` gibi komutlar hiç çalıştırılmaz. Bu denetim bir yardımcıdır, tam koruma değildir: onaylamadan önce oku.
- Cümleyle verdiğin işte WYL bir kez sorar: senin hedeflerinde yalnızca bakan komutlar sormadan çalışsın mı?

### İş sürerken

Yazmaya devam edebilirsin. Soru sorarsan iş durmadan yanıtlar; yeni bir şey yapmasını istersen eldekini bırakıp
hemen onu yapar. Rapordan sonra `yap` dersen önerdiğini uygular. WYL sana bir şey sorarsa ve bilmiyorsan Enter'a bas,
kendisi bulmaya çalışır.

| Tuş / komut | Ne yapar |
|---|---|
| F1 | Yardım |
| F2 veya `/target 192.168.1.10` | Hedefi seçer |
| PgUp, PgDn | Sonuçlarda gezer |
| Ctrl+C veya `/skip` | Çalışan komutu bitirir, iş sürer |
| `/stop` | Tüm işi bitirir |
| `/status`, `/output` | Yapılanları / son komutun tam çıktısını gösterir |
| `/auto` | Yalnızca bakan komutları sormadan çalıştırmayı açar, kapatır |
| `/save` | Oturumu `~/wyl-reports` içine kaydeder |
| `/install`, `/update` | Araç kurar, araçları günceller |
| `/language`, `/host 192.168.1.6:1234` | Dil, AI sunucusunun adresi |
| `? soru` | İş başlatmadan soru sorar |
| Ctrl+D veya `/exit` | Çıkar |

Metin kopyalamak için Shift'i basılı tutup fareyle seç.

Yapay zekâ yanılabilir: raporu bir başlangıç say, önemli bulguları doğrula. Yazdığın parola ve bilgiler AI sunucuna
ağ üzerinden şifresiz gider; gerçek parolaları yazma.

## 4. Ekranı açmadan: tek komutlar

| Komut | Ne yapar |
|---|---|
| `wyl install` | Kategori seçtirir, eksik araçları kurar |
| `wyl discover` | Kali'deki tüm güvenlik araçlarını bulur ve gruplar |
| `wyl discover web` / `wyl discover sql` | Bir grubu ya da kelimeyle eşleşen araçları gösterir |
| `wyl update` | Kurulu araçları hemen günceller |
| `wyl update wyl` | WYL'in kendisini günceller |
| `wyl update auto off` | Otomatik güncellemeyi kapatır (`on` açar) |
| `wyl tool` | WYL'in kendi araçlarını listeler |
| `wyl language.turkish` | Dili değiştirir (`english`, `german`) |
| `wyl host 192.168.1.6:1234` | AI sunucusunun adresini ayarlar |
| `wyl status` | AI bağlantısını denetler |
| `wyl ai 192.168.1.10 açık portları bul` | Komut önerir, onayla çalıştırır, özetler |
| `wyl help` | Komutları listeler |

## Otomatik güncelleme

WYL açılırken son güncellemenin üzerinden 7 gün geçmişse kurulu araçları kendisi günceller. `sudo` parolanı
isteyebilir; o an istemiyorsan Ctrl+C ile atla. `wyl discover`ın bulduğu, apt ile kurulmuş bütün araçlar güncellenir
(ayrıca `go`/`pipx` ile gelen bilinen araçlar). Dolu bir Kali'de indirme büyük olabilir; istemezsen
`wyl update auto off` ile kapat.

## Araçları bulma

WYL açılışta sistemi tarar ve bulduğu araç sayısını gösterir. Kali menüsüne, `kali-tools-*` paketlerine ve senin
`go`, `pipx` ya da `/usr/local/bin` ile eklediğin programlara bakar. AI de bu listeyi bilir ve kurulu olanları tercih
eder. `/opt` gibi klasörlere elle indirilen araçlar bulunmaz; `/usr/local/bin` içine bağ koyarsan görünürler.

## WYL'in kendi araçları

Ek kurulum gerektirmezler ve hedefte hiçbir şeyi değiştirmezler.

| Komut | Ne yapar |
|---|---|
| `wyl tool ports 192.168.1.10 1-1024` | Açık TCP portlarını ve karşılama iletilerini bulur |
| `wyl tool headers https://site.lab` | Web sitesinin güvenlik başlıklarını ve çerezlerini denetler |
| `wyl tool tls site.lab` | Sertifikayı ve desteklenen TLS sürümlerini denetler |
| `wyl tool audit` | Kali makinenin kendisini denetler (tam sonuç için `sudo wyl tool audit`) |

Kendi aracını eklemek için `tools/` klasörüne bir dosya koyman yeterli, örneğin `tools/selam.py`:

```python
from core.toolkit import OwnTool


def run(ctx, args):
    ctx.console.print("Merhaba", *args)


TOOL = OwnTool("selam", "<isim>", "Says hello", run)
```

Sonra: `wyl tool selam Ayşe`. AI da bu aracı önerebilir; senin eklediğin araçlarda onay varsayılanı "hayır" olur.

## Ayarlar (`config.json`)

- `llm.model`: `auto` bellekteki Qwen modelini seçer; belirli bir model için adını yaz.
- `llm.thinking`: `true` yaparsan model cevaptan önce düşünür; daha isabetli olabilir ama çok yavaşlar.
- `agent.max_steps`: WYL'in bir işte en çok kaç adım atacağı.
- `agent.command_minutes`: tek bir komutun en uzun süresi (dakika).
- `update.interval_days`: otomatik güncelleme aralığı (gün).
- `llm.timeout`: yanıt için beklenecek saniye.
- `llm.max_output_chars`: modele gönderilen çıktının üst sınırı. Modelin bağlamı küçükse düşür.

## Kaldırma

```bash
sudo rm /WYL /wyl /usr/local/bin/wyl /usr/local/bin/WYL
rm -r ~/.local/share/wyl ~/.cache/wyl ~/.local/share/applications/wyl.desktop
```

GitHub'dan kurduysan `~/.local/share/wyl` yerine `~/WYL` klasörünü sil.

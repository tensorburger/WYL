# WYL — Workflow Your Lab

Kali Linux için yerel yapay zekâ destekli komut satırı asistanı. Ne yapmak istediğini yazarsın; WYL komutu
önerir, onayını alır, çalıştırır ve çıktıyı senin dilinde açıklar.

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

Bu komut `wyl` ve `wyl-ai`'ı (kendi araçlarımız dahil) `~/.local/share/wyl` içine kurar, AI adresini ayarlar ve Kali
menüsüne **WYL AI** ekler. `sudo` parolanı bir kez sorabilir. Yeni sürüm için aynı komutu yeniden çalıştır; ayarların
ve `tools/` içine eklediğin araçlar korunur. Kurulum bitince Windows'taki pencereyi kapat.

Paket yalnızca ev ağına, şifresiz (http) verilir; güvenmediğin bir ağda kullanma.

### Windows açık değilken: GitHub'dan kur

Depo gizli olduğu için Kali'de bir kez GitHub'a giriş yapman gerekir:

```bash
sudo apt install -y gh git && gh auth login
```

```bash
gh repo clone tensorburger/WYL ~/WYL && bash ~/WYL/install.sh
```

Yeni sürüm için: `cd ~/WYL && git pull && bash install.sh`. AI adresi yanlışsa `wyl host <ip:port>` ile düzelt.

## 3. WYL AI: işi sen söyle, o yapsın

```bash
wyl-ai
```

Ne istediğini kendi sözlerinle yaz: `Ağımda güvensiz bir cihaz var mı bak, ben anlamam`. WYL AI adım adım ilerler:
komutu seçer, aracın yardımına göre denetler, çalıştırır, çıktıdan öğrendiğini yazar ve sonunda rapor verir.

- **Senden bilgi isterse:** Bildiğini yaz. Bilmiyorsan sadece Enter'a bas; kendisi bulmaya çalışır ve bir daha sormaz.
- **İş sürerken:** Yazmaya devam edebilirsin. Yazdığın şey soru sayılır, iş durmaz; bir sonraki adım da dikkate alır.
- **Onay:** İlk işte bir kez sorar: senin verdiğin hedeflerde salt okunur komutlar sormadan çalışsın mı? Başka bir
  adrese giden, root isteyen, dosyaya yazan, saldırı ya da parola denemesi yapan her komut yine tek tek sorulur.

| Komut | Ne yapar |
|---|---|
| `/skip` veya Ctrl+C | Çalışan komutu bitirir, iş sürer |
| `/stop` | Tüm işi bitirir |
| `/status`, `/output` | Yapılanları / son komutun tam çıktısını gösterir |
| `/auto on` / `/auto off` | Salt okunur komutları sormadan çalıştırır / hep sorar |
| `/save` | Oturumu `~/wyl-reports` içine kaydeder |
| `/language turkish` | Dili değiştirir |
| `/host 192.168.1.6:1234` | AI sunucusunun adresini değiştirir |
| `? soru` | İş başlatmadan soru sorar |

Yapay zekâ yanılabilir: raporu bir başlangıç say, önemli bulguları doğrula. Yazdığın parola ve bilgiler AI sunucuna
ağ üzerinden şifresiz gider; gerçek parolaları yazma.

## 4. WYL: klasik kabuk

| Komut | Ne yapar |
|---|---|
| `wyl install` | Kategori seçtirir, eksik araçları kurar |
| `wyl discover` | Kali'deki tüm güvenlik araçlarını bulur ve gruplar |
| `wyl discover web` / `wyl discover sql` | Bir grubu ya da kelimeyle eşleşen araçları gösterir |
| `wyl update` | Kurulu araçları hemen günceller |
| `wyl update auto off` | Otomatik güncellemeyi kapatır (`on` açar) |
| `wyl tool` | WYL'in kendi araçlarını listeler |
| `wyl language.turkish` | Dili değiştirir (`english`, `german`) |
| `wyl host 192.168.1.6:1234` | AI sunucusunun adresini ayarlar |
| `wyl status` | AI bağlantısını denetler |
| `wyl ai` | WYL AI'ı açar (`wyl-ai` ile aynı) |
| `wyl ai 192.168.1.10 açık portları bul` | Komut önerir, onayla çalıştırır, özetler |
| `help`, `clear`, `exit` | Yardım, ekranı temizle, çık |

Kabuğun içinde `wyl ai` yazmadan doğrudan cümle de kurabilirsin.

**Onay:** `[E/h]` görünürse Enter "evet" demektir. Root isteyen, dosyaya yazan ya da tanınmayan programlarda
`[e/H]` görünür ve Enter "hayır" demektir. `rm -rf /` gibi komutlar hiç çalıştırılmaz. Bu denetim bir yardımcıdır,
tam koruma değildir: onaylamadan önce komutu oku. Çalışan komutu Ctrl+C ile durdurabilirsin.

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
- `agent.max_steps`: WYL AI'ın bir işte en çok kaç adım atacağı.
- `agent.command_minutes`: tek bir komutun en uzun süresi (dakika).
- `update.interval_days`: otomatik güncelleme aralığı (gün).
- `llm.timeout`: yanıt için beklenecek saniye.
- `llm.max_output_chars`: modele gönderilen çıktının üst sınırı. Modelin bağlamı küçükse düşür.

## Kaldırma

```bash
sudo rm /usr/local/bin/wyl /usr/local/bin/wyl-ai
rm -r ~/.local/share/wyl ~/.local/share/applications/wyl-ai.desktop
```

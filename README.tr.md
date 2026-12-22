<div align="center">

<a href="https://aralem.dev/arslan/">
  <img src="docs/assets/readme/banner.jpg" alt="Arslan — işi yapar, harekete geçmeden önce sorar. Mac'in çentiğindeki Arslan Island, dosyaları taşımak için onay bekliyor." width="100%">
</a>

<br/><br/>

**Mac'inde yaşayan — ve iPhone'unu dinleyen — açık kaynaklı bir yapay zekâ ajanı.**<br/>
**Terminalini ve uygulamalarını kullanır, sen konuşurken çalışmaya devam eder.**<br/>
**Senin adına yapılan her şey *senin* tıklamanı bekler.**

<br/>

[![Release](https://img.shields.io/github/v/release/mirzatghayrat/arslan?style=flat-square&color=34d399&label=release)](https://github.com/mirzatghayrat/arslan/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-4c72e0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/macOS_11+-Apple_Silicon-111?style=flat-square)](README.md#status--honest-about-whats-proven)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?style=flat-square)](CONTRIBUTING.md)

<br/>

<a href="https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg"><img src="docs/assets/btn/tr-download.png" alt="macOS için indir" height="28"></a>&nbsp;&nbsp;<a href="https://aralem.dev/arslan/"><img src="docs/assets/btn/tr-website.png" alt="Web sitesi" height="28"></a>&nbsp;&nbsp;<a href="docs/QUICKSTART.md"><img src="docs/assets/btn/tr-quickstart.png" alt="Hızlı başlangıç" height="28"></a>&nbsp;&nbsp;<a href="SECURITY.md"><img src="docs/assets/btn/tr-security.png" alt="Güvenlik" height="28"></a>&nbsp;&nbsp;<a href="CONTRIBUTING.md"><img src="docs/assets/btn/tr-contributing.png" alt="Katkıda bulun" height="28"></a>

<a href="README.md"><a href="https://aralem.dev/arslan/docs/"><b>📖 Teknik belgeler</b></a> <sub>(İngilizce · Çince)</sub>

<img src="docs/assets/btn/lang-en.png" alt="English" height="22"></a>&nbsp;<a href="README.zh-CN.md"><img src="docs/assets/btn/lang-zh.png" alt="简体中文" height="22"></a>&nbsp;<a href="README.de.md"><img src="docs/assets/btn/lang-de.png" alt="Deutsch" height="22"></a>&nbsp;<a href="README.ja.md"><img src="docs/assets/btn/lang-ja.png" alt="日本語" height="22"></a>&nbsp;<a href="README.es.md"><img src="docs/assets/btn/lang-es.png" alt="Español" height="22"></a>&nbsp;<img src="docs/assets/btn/lang-tr-on.png" alt="Türkçe" height="22">

</div>

---

<div align="center">
  <img src="docs/assets/readme/island.gif" alt="Arslan — işi yapar, harekete geçmeden önce sorar. Mac'in çentiğindeki Arslan Island, dosyaları taşımak için onay bekliyor." width="760">
  <br/>
  <sub>Çentikte canlı bir arka plan işi: çalışır, dosyalarını taşımadan önce <b>durup sorar</b>, sonra ne bulduğunu söyler.</sub>
</div>

## Ondan şunları isteyebilirsin

> *“Bu yılın faturalarını İndirilenler'den tek bir klasörde topla ve hangi ayların eksik olduğunu söyle.”*<br/>
> *“İndirilenler'de kaç kopya dosya var? Kopyaları Çöp Sepeti'ne taşı, en yenisini tut.”*<br/>
> *“sales_q3.csv dosyasını grafikli tek sayfalık bir rapora dönüştür.”*<br/>
> *“Notlar'da bu toplantının üç maddesiyle bir not oluştur.”*<br/>
> *“Her sabah 9'da bu sayfaya bak, fiyat değiştiyse bana söyle.”*

O çalışırken sen konuşmaya devam edersin. Gönderen, yayımlayan, çalışma klasörünün dışında silen, bir yetenek kuran ya da başka bir uygulamaya dokunan her şey **önce sana sorar** — Mac'inde ya da iPhone'unda.

## Bir dakikada başla

1. **[macOS için Arslan'ı indir](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)** (Apple Silicon, macOS 11+) — imzalı, noter onaylı, kendini günceller.
2. **Uygulamalar**'a sürükle ve aç.
3. Ayarlar'a bir model API anahtarı yapıştır — OpenAI, Anthropic, Gemini, DeepSeek, Qwen, Kimi, OpenRouter ve diğerleri — ya da **Ollama** ile yerel bir modele bağla.

Bu kadar. Hesap yok, kayıt yok, Arslan sunucusu yok.

## 0.1.67'de yeni — daha sakin bir sohbet sayfası, üç izin modu, dolar sınırı yok, Claude Fable 5.2 için kısa bir istem

Biten bir tur artık tıklayınca açılan tek bir satır, giriş kutusu daha küçük ve kısa bir model menüsü var, izin modu da üç seçenekten biri: “Plan” (Plan), “Yalnızca riskliyse sor” (Ask only when risky) ve “Tam erişim” (Full access). Arslan artık bir görevi maliyeti yüzünden durdurmuyor; bu yüzden aylık bir sınırı model sağlayıcında ayarla. Bir görevi ortasında durduran sınırlar azaldı: kesilen bir yanıt sohbeti koruyor, bir komut bir saate kadar çalışabiliyor ve bir araç aynı çalışmada bir eylemi tekrarlayabiliyor. Bağlı bir sunucunun silebilecek araçları her sohbette sunucu başına bir kez soruyor, Mac'inde kod çalıştıran bir araç ise her seferinde soruyor. Claude Fable 5.2 çok daha kısa bir istem alıyor, Claude'un güncel modelleri 1M pencerelerinin tamamını kullanıyor, hassas bellek tek bir anahtarın arkasında duruyor ve yapıştırdığın bir resim mesajında görünüyor. **0.1.67 veritabanını bir kez açtıktan sonra 0.1.66 ve daha eski sürümler onu açamaz.** [Tüm sürüm notları →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.67)

Son sürümler:
- **[0.1.66](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.66)** — sanal alan sınırdır: içinde Arslan daha az sorar ve Claude Code'un varsayılanlarını izler (uzun bir komut arka planda çalışmayı sürdürür, sanal alanda bir geliştirme sunucusu çalışabilir, çalışma klasöründeki bir dosya yazması, geri almanın kapsadığı yerde kart sormaz); sanal alandan çıkmak her komut için sorulur; araçların döndürdükleri ve yapıştırdığın resimler turlar boyunca kalır; kartlar sohbette durur ve yalnızca bütünüyle gösterildikleri yerde onaylanır; sanal alanı aşmanın birçok yolu kapatıldı ve kimlik bilgisi dosyaların modele yalnızca maskelenmiş bir görünüm olarak ulaşır.
- **[0.1.65](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.65)** — 0.1.64 üzerine bir hotfix: bir programa başka bir program çalıştırtan bir seçenek daha komut olarak okunur, daha fazla başlatıcı biçiminin arkasındaki, asla listesindeki (**forbid**) bir komut reddedilir, bir MCP sunucusu, beceri ya da eklenti ekleme isteği kurulum kartına yönlendirilir ve meşgul bir sohbete denk gelen zamanlanmış bir görev bir sonraki tiki bekler.

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Mac'te Arslan — arka planda faturaları toplayan bir iş — ve bekleyen bir onayı gösteren iPhone için Arslan" width="100%">
</div>

<p align="center"><sub>Mac: 0.1.52 tanıtım filminden; arayüz kaynak koddan yeniden kuruldu, sahne kurgudur. iPhone: gerçek bir ekran kaydı. <a href="https://aralem.dev/arslan/#film">▶ Tüm sistem 60 saniyede</a></sub></p>

## Neden Arslan

| | |
|---|---|
| **Tek döngü, her işlem bir kapının ardında** | Bir mesaj tek bir yerel araç çağırma döngüsüne girer. Model önerir; her kabuk komutu çalışmadan önce sabit bir politika fonksiyonu — başka bir model değil — **run**, **ask** ya da **forbid** der. Sonuçlar güvenilmez veri olarak sarılı döner; bir web sayfasına gizlenmiş talimatlar okunur, uygulanmaz. |
| **Sen konuşurken çalışmaya devam eder** | Uzun iş arka plan işine dönüşür ve tur biter. Bir iş **done**, **partial**, **blocked** ya da **stopped** ile biter — asla sessizce değil. Zamanlanmış görevler en sık 15 dakikada bir çalışır (en fazla 10) ve Mac uyurken kaçırılanlar sonradan tekrarlanmaz. |
| **Durum çentikte** | **Arslan Island** ne yaptığını gösterir, sana ihtiyaç olduğunda sorar ve bittiğinde haber verir. Menü çubuğu, bas-konuş ve süren her şey için bir Stop düğmesi. |
| **Eller — varsayılmaz, sorulur** | Arslan Hands ile Mac uygulamaları, Arslan'ın kendi tarayıcısı, Kestirmelerin, AppleScript. Asla bir parola alanına yazmaz; Anahtar Zinciri Erişimi'ne, parola yöneticilerine, Sistem Ayarları'na, macOS güvenlik istemlerine, Bildirim Merkezi'ne ve kendisine asla dokunmaz. |
| **Mac'in cebinde** | [iPhone için Arslan](https://apps.apple.com/us/app/arslan-ai-agent-for-your-mac/id6819063473) (App Store'da) Mac'inle **kendi özel iCloud'un** üzerinden, uçtan uca şifreli konuşur. Aynı onay kartı ikisinde de görünür; ilk cevap geçerlidir. Yanıtsız kalan bir kart 30 dakika bekler ve sürenin dolması bir ret sayılmaz (0.1.61'den itibaren; önceki sürümler 300 saniye sonra reddederdi). |
| **Önce yerel, kendi anahtarınla** | Bellek Mac'indeki SQLite'ta durur; model sağlayıcın yalnızca gönderdiğin turları, senin anahtarınla görür. **Arslan hiçbir sunucu çalıştırmaz.** Bir kez düzelt, o yöntemi hatırlar — Geri Al ile. |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **Kimlik bilgileri senin kalır** | Arslan hesap kimlik bilgilerini asla almaz ya da enjekte etmez. Kimlik doğrulamalı bağlayıcılar (App Store Connect gibi), yalıtılmış bir kimlik bilgisi aracısı güvenlik incelemesinden geçene kadar devre dışıdır — bkz. [W11](docs/companion/W11-security-boundary.md). Sandbox dışında çalıştırmayı onayladığın bir komut kendi yetkilerinle çalışır. |

## Bir tur, baştan sona

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="Döngü: Mesaj, Döngü, Politika, Sanal alan, Sonuç — her adım onu uygulayan dosyayı gösterir" width="100%">
</div>

| Adım | Ne olur | Uygulandığı yer |
|---|---|---|
| **Mesaj** | Pencereden, iPhone'undan ya da sesinle — tek sohbet, tek döngü | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **Döngü** | Yerel araç çağrıları; planı ana süreç tutar; yarıda kesilen yanıt tahmin yerine devam eder; model çağrısı başına 75 sn | `server/orchestrator/tool_loop.py` |
| **Politika** | `run` · `ask` · `forbid`, komut metninin saf bir fonksiyonu | `server/services/terminal_policy.py` (komut okuma ve sert taban Hermes Agent'tan uyarlandı, MIT) |
| **Sanal alan** | macOS seatbelt, 0.1.64'ten beri varsayılan olarak her şeyi reddeder: bir komut yalnızca çalışma klasörüne, kendi geçici klasörüne ve Arslan'ın araç önbelleğine yazar; SSH anahtarları, anahtar zinciri, diğer uygulamaların verileri ve Arslan'ın verileri kapalı kalır; ağa yalnızca Arslan'ın kendi proxy'si üzerinden ulaşır; model anahtarları bir komuta asla ulaşmaz; bir komut kendi sınırına kadar çalışır, varsayılan 2 dk, en fazla bir saat (0.1.67) | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
| **Sonuç** | Güvenilmez veri olarak sarılır ve sana ulaşmadan kontrol edilir; hiç yapılmamış işle ilgili iddiaları deterministik bir koruma yakalar | `server/orchestrator/untrusted.py`, `promise_guard.py` |

## Kapı

<div align="center">
  <img src="docs/assets/readme/gate.jpg" alt="Proje sitesindeki kapı: bir komut yaz ve Arslan'ın gerçek cevabını gör — anahtar zinciri parolalarını okumak forbid" width="100%">
</div>

| Cevap | Ne zaman | Örnekler (her biri `terminal_policy.assess()`'in gerçek cevabı) |
|---|---|---|
| **run** | Okuma, listeleme, dönüştürme, derleme, bir sayfa çekme, çalışma klasöründeki dosyaları değiştirme | `ls -la ~/Downloads` · `ffmpeg -i talk.mov talk.mp4` · `npm run build` · `curl -s https://example.com` · `rm -rf build/` |
| **ask** | Senin adına dışarıya dönük, çalışma klasörünün dışına ya da sisteme uzanan, ya da Arslan'ın okuyamadığı bir komut | `git push --force` · `npm publish` · `mail -s …` · `scp … mac-mini:` · `osascript …` · `rm -rf ~/Documents/old` · `kill -9 4242` · `curl … \| sh` |
| **forbid** | Asla, hiçbir modda; kart gösterilmez | `security find-generic-password … -w` · `cat ~/.arslan/secret_key` · `rm -rf ~` · `sudo …` · `shutdown` |

Tablo, yalnızca komutun metninin belirlediği şeydir. 0.1.64'ten itibaren sonrasında ne olacağına, giriş kutusunun yanından seçilen sohbet modu karar verir: “Plan” (Plan), “Yalnızca riskliyse sor” (Ask only when risky; varsayılan) ya da “Tam erişim” (Full access). “Yalnızca riskliyse sor” modunda bir **run** komutu sanal alanın içinde kart olmadan çalışır, bir **ask** komutu ise yanıtı yalnızca bu sefer için geçerli olan bir kart gösterir. Yalnızca Arslan okuyamadığı için **ask** olan bir komut (`curl … | sh`) sanal alanın içinde, çevrimdışı ve kart olmadan çalışır. Her yeni komuttan önce soran “Her adımda sor” (Ask every step) 0.1.67'den beri seçilemez (önceden seçilmiş olan, sen değiştirene kadar geçerli kalır); sanal alan kapalıyken ya da başlatılamıyorken, ya da çalışma klasörü ev klasörünken “Yalnızca riskliyse sor” ona geri döner ve nedenini söyler. Arslan geri alma için bir kontrol noktası kaydedemezse komutlar yine çalışır ve pencere bu klasördeki değişikliklerin geri alınamayacağını bir kez söyler. Bir komut sanal alandan yalnızca sen kartına tıklayınca çıkar (yalnızca o komut için) ya da “Tam erişim” modunda çıkar; bu mod yine de `launchctl`, `open`, `at`/`batch`, crontab ve oturum açma öğeleri, AppleScript ve Kestirmeler, bir kimlik bilgisi ya da ayar dosyasına veya sonradan çalışacak bir dosyaya yazma, çalışma klasörünün içine yerleştiremediği bir silme ve Arslan'ın okuyamadığı bir komut için sorar. Bir **forbid** komutu asla çalışmaz. Arslan'a hatırlamasını söylediklerin Ayarlar › Arslan'ın neye izni var › Hatırlanan yanıtlar (Remembered answers) altında listelenir; her yanıtı oradan geri alabilirsin. Kapı hatalara ve araya sızdırılmış talimatlara karşı korur — kafes değildir: sanal alanın dışına çıkardığın bir komut senin yetkilerinle çalışır. 64 komutu [proje sitesinde](https://aralem.dev/arslan/#gate) dene.

## Eller, arka plan işleri ve iPhone

<div align="center">
  <img src="docs/assets/readme/hands.jpg" alt="Eller: Arslan Hands ile Mac uygulamaları, tarayıcı, Kestirmeler ve AppleScript; görünür ve durdurulabilir; asla dokunulmayan uygulamalar" width="100%">
</div>

<div align="center">
  <img src="docs/assets/readme/iphone.jpg" alt="Mac ve iPhone: özel iCloud'un üzerinden uçtan uca şifreleme (X25519, HKDF-SHA256, ChaCha20-Poly1305, Ed25519), ilk cevap geçerli, Island'ın yüzü" width="100%">
</div>

iPhone bağlantısında Arslan sunucusu ya da aktarıcı yoktur: mesajlar özel iCloud veritabanındaki bir CloudKit bölgesinden geçer — X25519 anahtar anlaşması, HKDF-SHA256, ChaCha20-Poly1305, Ed25519 imzaları. Teslim edilen mesajlar silinir; geride kalanları Arslan for Mac 7 günden eski olduklarında siler — Mac açık ve çevrimiçiyken yaklaşık günde bir kez kontrol eder, değilse daha sonra.

## Gizlilik

<div align="center">
  <img src="docs/assets/readme/privacy.jpg" alt="Kim neyi görür: bu Mac her şeyi, model sağlayıcın gönderdiğin turları, iCloud şifreli metni ve yönlendirmeyi, Arslan'ın sunucuları hiçbir şeyi — çünkü yoklar" width="100%">
</div>

## Kurulum

Kaynak koddan çalıştırmak için (katkıda bulunanlar): **[docs/QUICKSTART.md](docs/QUICKSTART.md)**.

Görsellerde ve taranmış PDF'lerde metin tanıma, güvenlik duruşunun tamamı, ortam değişkenleri ve veri yedekleme için [İngilizce README](README.md#install)'ye bak (esas olan İngilizce sürümdür).

## Durum — kanıtlanana dair dürüst

- **Pre-v1.** Şimdilik yalnızca Apple Silicon'da macOS 11+. Sanal alanlar macOS seatbelt'tir; diğer platformlarda üretilen Python reddedilir, bir kabuk komutu ise önce sorar (sohbet “Tam erişim” modunda değilse), sonra sanal alan olmadan çalışır ve bu açıkça belirtilir.
- **Kendi model anahtarın.** Arslan senin hesabınla çalışır; faturayı sağlayıcın keser. Yerel araç taşıma OpenAI uyumlu, Anthropic ve Gemini yolları için uygulanmış ve protokol düzeyinde test edilmiştir — bu her model ya da uç noktanın canlı sertifikası değildir.
- **Hands henüz ekrandaki bir konuma tıklayamıyor ya da sürükleyemiyor.** Başka bir masaüstündeki pencereye kısa bir süre oraya giderek ulaşır (önü ödünç alma açıkken). Bir uygulamanın öne fırladığı ~50 ms içinde basılan tuş o uygulamaya gider ve büyük bir pencerenin (çok notlu Notlar) okunması 10–20 saniye sürebilir.
- **[iPhone için Arslan App Store'da.](https://apps.apple.com/us/app/arslan-ai-agent-for-your-mac/id6819063473)** Mac tarafı 0.1.53 ile geldi.
- **Dolar sınırı yok.** Her yanıt ve her arka plan görevi token, model isteği, araç çağrısı veya süre sınırında durur (Ayarlar › Arka plan), para tutarında durmaz; modelin fiyatı biliniyorsa harcama gösterilir. Sağlayıcının fatura panelinde kesin bir sınır koy.
- **“Yalnızca riskliyse sor” yeniden varsayılan (0.1.64).** Bir komut, bir kural onu işaretlemedikçe kart olmadan, varsayılan olarak her şeyi reddeden ve tek ağı Arslan'ın kendi proxy'si olan bir sanal alanın içinde çalışır. Bu sanal alanda yalnızca Arslan'ın kurduğu MCP sunucuları çalışır; elle eklediğin ya da Claude Code veya Codex'ten içe aktardığın bir sunucu onun dışında çalışır. Zamanlanmış bir görevin kendi çalışması, sanal alanın içinde, yalnızca bu modun kart olmadan çalıştıracağı komutları çalıştırır; geri kalanlar reddedilir ve “Zamanlanmış” sayfasında görevin altında listelenir.
- **Bazı komutlar hâlâ başka bir programın kendi komutu olarak okunuyor (0.1.65).** Bir paket çalıştırıcısı üzerinden ya da komut başlatan ve Arslan'ın listesinde olmayan bir program üzerinden başlatılan, asla listesindeki (**forbid**) bir komut kart olmadan çalışabilir: sanal alanın içinde ve sohbet onun dışında komut çalıştırabiliyorsa dışında da; ayrıca veri gönderebilir. 0.1.66 için planlanan düzeltme gelmedi; ayrıntılar [SECURITY.md](SECURITY.md) içinde.
- API'ler, şemalar ve varsayılanlar v1'den önce değişebilir.

## Topluluk

- Bir hata mı buldun ya da bir fikrin mi var? [Issue aç](https://github.com/mirzatghayrat/arslan/issues).
- Yardım etmek mi istiyorsun? [CONTRIBUTING.md](CONTRIBUTING.md) ile başla.
- Proje sitesi [`docs/index.html`](docs/index.html) içinde (GitHub Pages). Bu README'deki görseller o sitenin ekran görüntüleridir.

## Lisans

Apache-2.0. [LICENSE](LICENSE) ve [NOTICE](NOTICE) dosyalarına bak. Hermes Agent (MIT) ve agent-desktop (Apache-2.0, Arslan'ın bir değişikliğini taşıyan bir fork'tan derlenip Arslan Hands içinde dağıtılır) dahil üçüncü taraf bildirimleri [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) içinde. Simgeler: [Lucide](https://lucide.dev) (ISC).

---

<div align="center">
<sub>Arslan sana hitap ediyorsa, <a href="https://github.com/mirzatghayrat/arslan/stargazers">bir <img src="docs/assets/icons/star.svg" width="12" height="12"> başkalarının onu bulmasına yardım eder</a>.</sub>
</div>

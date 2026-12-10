<div align="center">

<img src="icon/app.png" alt="EMT Translator" width="96" height="96">

# EMT Translator

**Re:Zero Web Novel bölümlerini Gemini API ile Türkçeye çeviren Android uygulaması.**<br>
*An Android app that translates Re:Zero Web Novel chapters into Turkish with the Gemini API.*

[![CI](https://github.com/AlimIcten/ReZero_APKv3/actions/workflows/android.yml/badge.svg?branch=main)](https://github.com/AlimIcten/ReZero_APKv3/actions/workflows/android.yml)
[![Release](https://img.shields.io/github/v/release/AlimIcten/ReZero_APKv3)](https://github.com/AlimIcten/ReZero_APKv3/releases/latest)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)
![Kivy](https://img.shields.io/badge/Kivy-2.3.1-191A1B)
![Android](https://img.shields.io/badge/Android-8.0%2B%20%C2%B7%20arm64--v8a-3DDC84?logo=android&logoColor=white)

[Türkçe](#türkçe) · [English](#english)

</div>

<!-- Ekran görüntüsü / Screenshot: docs/ klasörü .gitignore'da olduğundan görselleri ör. `assets/screenshots/` altına ekleyin. -->
<!-- ![Ekran görüntüsü](assets/screenshots/home.png) -->

---

## Türkçe

EMT Translator; **Witch Cult Translations (İngilizce)** ve **Syosetu (Japonca)** kaynaklarındaki Re:Zero Web Novel bölümlerini Google Gemini API ile Türkçeye çeviren, okuyan ve EPUB olarak dışa aktaran Kivy tabanlı bir Android uygulamasıdır.

### Özellikler

- **Çift kaynaklı çeviri** — WCT (İngilizce) ve Syosetu (Japonca) bölümlerini kesintiden devam korumasıyla atomik olarak çevirir.
- **Çoklu API anahtarı ve model failover** — Birden fazla Gemini API anahtarı ve sıralı model listesi; 429/503 durumlarında otomatik yedek modele geçiş ve yerel kota/kullanım özeti.
- **Uygulama içi okuyucu ve EPUB 3.0** — Koyu tema okuyucu (`A-`/`A+`, okundu işareti, sonraki bölüm), tek bölüm veya kapaklı Arc tek cilt (Omnibus) EPUB 3.0 çıktısı.
- **Sözlük yönetimi** — ~2.700 yerleşik Re:Zero terimi, bağlamlı oto-sözlük korumaları, özel terim ekleme/düzenleme, JSON içe/dışa aktarma.
- **Re:Zero Wiki illüstrasyon galerisi** — Arc ve Light Novel ciltlerine göre görseller; çevrimdışı önbellek, tam ekran yakınlaştırma, kaydetme ve paylaşma.
- **Arka planda yeni bölüm takibi** — Android `JobScheduler` ve foreground servis ile bildirim.
- **Uygulama içi güncelleme** — GitHub Releases üzerinden sürüm kontrolü ve `SHA256SUMS.txt` ile doğrulanan APK indirme.
- **Karakter temaları** — Re:Zero karakter temaları ve okuyucu temaları, canlı tema değişimi.

### Teknoloji yığını

| Katman | Teknoloji |
|---|---|
| Dil | Python 3.14 (CI ayrıca 3.10 ile test eder) |
| Arayüz | Kivy 2.3.1 |
| Android köprüsü | pyjnius 1.7.0, python-for-android / Buildozer 1.6.0 |
| Çeviri | Google Gemini API |
| HTML ayrıştırma | Beautiful Soup 4 + soupsieve (`libs/` altında gömülü) |
| Gizli bilgi saklama | Android Keystore (AES-GCM) |

### Kurulum (Android)

1. [GitHub Releases](https://github.com/AlimIcten/ReZero_APKv3/releases/latest) sayfasından güncel `EMT_Translator-*-arm64-v8a.apk` dosyasını indirin (**Android 8.0+ / arm64-v8a**).
2. İsteğe bağlı: APK'nın SHA-256 özetini aynı sürümdeki `SHA256SUMS.txt` ile karşılaştırın.
3. APK'yı kurun (gerekirse *Bilinmeyen kaynaklardan yükleme* iznini verin).
4. Uygulamada **Ayarlar** sekmesinden ücretsiz Google AI Studio Gemini API anahtarınızı ekleyin (*"Nasıl alınır?"* rehberi uygulama içindedir).

### Geliştirme

```bash
git clone https://github.com/AlimIcten/ReZero_APKv3.git
cd ReZero_APKv3
python3.10 -m venv .buildenv   # CI'daki Kivy/UI testleriyle aynı sürüm
.buildenv/bin/pip install -r ci/requirements-test.txt

# Masaüstünde çalıştır
.buildenv/bin/python main.py

# Çevrimdışı test paketi (API anahtarı veya ağ gerekmez)
KIVY_NO_CONSOLELOG=1 .buildenv/bin/python tools/run_tests.py --report /tmp/emt-tests.json
python -m compileall -q main.py src service tests tools
```

Kivy kurulu değilse `python tools/run_tests.py` yalnızca çekirdek testleri çalıştırır ve UI testlerini açıkça atlar. `python tools/benchmark_core.py` geçici verilerle performans ölçümü üretir.

**Android paketleme:** Yapılandırma `buildozer.spec` içindedir. Anahtarsız derleme kaynağı `tools/prepare_android_build.py` ile hazırlanır, `tools/build_android.py` ile derlenir ve `tools/verify_apk.py` ile doğrulanır. CI'daki APK işi (`workflow_dispatch` → `build_apk`) aynı kapıyı kullanır. Masaüstü testlerinin geçmesi APK'nın cihazda doğrulandığı anlamına gelmez.

### Yapılandırma

API anahtarları uygulama içinden girilir. Android'de anahtar, Android Keystore ile şifrelenmiş `gemini_api_key.enc` dosyasında; masaüstünde uygulama veri dizinindeki `.env` dosyasında saklanır. **`.env` dosyasını asla commit etmeyin** (zaten `.gitignore` içindedir).

| Değişken | Açıklama | Zorunlu |
|---|---|---|
| `GEMINI_API_KEYS` | Virgülle ayrılmış Gemini API anahtarları | Evet (masaüstü) |
| `GEMINI_API_MODELS` | Virgülle ayrılmış, öncelik sıralı model listesi | Hayır |
| `GEMINI_API_MODELS_<n>` | `n`. anahtar için anahtara özel model listesi | Hayır |

### Proje yapısı

```text
main.py              Kivy uygulama giriş noktası
service/             Android arka plan servisi
src/                 Çekirdek: scraper, çeviri hattı, Gemini istemcisi, sözlük, EPUB, güncelleme
src/ui/              Ekranlar, okuyucu, kütüphane, tema
android_native/      Java servisleri ve python-for-android hook'ları
libs/                Gömülü bağımlılıklar (bs4, soupsieve, typing_extensions)
tools/               Derleme, doğrulama, benchmark ve sözlük araçları
tests/               Çevrimdışı test paketi
ci/                  CI için sabitlenmiş bağımlılıklar
glossary.json        Yerleşik terim sözlüğü
character_voices.json Karakter konuşma tarzları
buildozer.spec       Android paketleme yapılandırması
```

### Yol haritası

Planlanan çalışmalar için [Issues](https://github.com/AlimIcten/ReZero_APKv3/issues) sayfasına bakın. Öneriler için *Feature request* şablonunu kullanabilirsiniz.

### Katkı

Katkılarınızı memnuniyetle karşılıyoruz. Lütfen önce [CONTRIBUTING.md](CONTRIBUTING.md) ve [Davranış Kuralları](CODE_OF_CONDUCT.md) dosyalarını okuyun.

### Güvenlik

Güvenlik açıklarını **herkese açık issue olarak bildirmeyin**; süreç için [SECURITY.md](SECURITY.md) dosyasına bakın.

### Lisans

[GNU General Public License v3.0](LICENSE) altında lisanslanmıştır.

### İletişim

[@AlimIcten](https://github.com/AlimIcten) · Sorular ve hata bildirimleri için [Issues](https://github.com/AlimIcten/ReZero_APKv3/issues).

---

## English

EMT Translator is a Kivy-based Android app that translates Re:Zero Web Novel chapters from **Witch Cult Translations (English)** and **Syosetu (Japanese)** into Turkish using the Google Gemini API, with a built-in reader and EPUB export.

### Features

- **Dual-source translation** — Translates WCT (English) and Syosetu (Japanese) chapters atomically with resume protection.
- **Multiple API keys and model failover** — Several Gemini API keys and an ordered model list; automatic fallback on 429/503 plus a local quota/usage summary.
- **In-app reader and EPUB 3.0** — Dark-theme reader (`A-`/`A+`, read markers, next chapter); single-chapter or illustrated per-Arc omnibus EPUB 3.0 export.
- **Glossary management** — ~2,700 built-in Re:Zero terms, context-aware glossary guards, custom term editing, JSON import/export.
- **Re:Zero Wiki illustration gallery** — Images grouped by Arc and Light Novel volume; offline cache, fullscreen zoom, save and share.
- **Background new-chapter tracking** — Notifications via Android `JobScheduler` and a foreground service.
- **In-app updates** — Release checks via GitHub Releases and APK downloads verified against `SHA256SUMS.txt`.
- **Character themes** — Re:Zero character themes and reader themes with live switching.

### Tech stack

| Layer | Technology |
|---|---|
| Language | Python 3.14 (CI also tests on 3.10) |
| UI | Kivy 2.3.1 |
| Android bridge | pyjnius 1.7.0, python-for-android / Buildozer 1.6.0 |
| Translation | Google Gemini API |
| HTML parsing | Beautiful Soup 4 + soupsieve (vendored in `libs/`) |
| Secret storage | Android Keystore (AES-GCM) |

### Installation (Android)

1. Download the latest `EMT_Translator-*-arm64-v8a.apk` from [GitHub Releases](https://github.com/AlimIcten/ReZero_APKv3/releases/latest) (**Android 8.0+ / arm64-v8a**).
2. Optional: compare the APK's SHA-256 with `SHA256SUMS.txt` from the same release.
3. Install the APK (allow *Install unknown apps* if prompted).
4. Open **Settings** in the app and add your free Google AI Studio Gemini API key (an in-app *"How to get one?"* guide is included).

### Development

```bash
git clone https://github.com/AlimIcten/ReZero_APKv3.git
cd ReZero_APKv3
python3.10 -m venv .buildenv   # same version CI uses for Kivy/UI tests
.buildenv/bin/pip install -r ci/requirements-test.txt

# Run on desktop
.buildenv/bin/python main.py

# Offline test suite (no API key or network required)
KIVY_NO_CONSOLELOG=1 .buildenv/bin/python tools/run_tests.py --report /tmp/emt-tests.json
python -m compileall -q main.py src service tests tools
```

Without Kivy, `python tools/run_tests.py` runs only the core tests and explicitly skips UI tests. `python tools/benchmark_core.py` produces a performance baseline using temporary data.

**Android packaging:** Configuration lives in `buildozer.spec`. Prepare key-free sources with `tools/prepare_android_build.py`, build with `tools/build_android.py`, and verify with `tools/verify_apk.py`. The CI APK job (`workflow_dispatch` → `build_apk`) uses the same gate. Passing desktop tests does not mean the APK has been validated on a device.

### Configuration

API keys are entered in the app. On Android the key is stored in `gemini_api_key.enc`, encrypted with the Android Keystore; on desktop it is stored in a `.env` file in the app data directory. **Never commit `.env`** (it is already in `.gitignore`).

| Variable | Description | Required |
|---|---|---|
| `GEMINI_API_KEYS` | Comma-separated Gemini API keys | Yes (desktop) |
| `GEMINI_API_MODELS` | Comma-separated model list in priority order | No |
| `GEMINI_API_MODELS_<n>` | Per-key model list for key number `n` | No |

### Project structure

See the [Turkish section](#proje-yapısı) for the annotated tree: `main.py` (entry point), `service/` (Android background service), `src/` (core logic), `src/ui/` (screens), `android_native/` (Java services and p4a hooks), `libs/` (vendored deps), `tools/` (build/verify/benchmark), `tests/` (offline suite), `ci/` (pinned CI deps).

### Roadmap

See [Issues](https://github.com/AlimIcten/ReZero_APKv3/issues) for planned work; use the *Feature request* template for ideas.

### Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md) first.

### Security

**Do not report vulnerabilities in public issues**; see [SECURITY.md](SECURITY.md).

### License

Licensed under the [GNU General Public License v3.0](LICENSE).

### Contact

[@AlimIcten](https://github.com/AlimIcten) · Use [Issues](https://github.com/AlimIcten/ReZero_APKv3/issues) for questions and bug reports.

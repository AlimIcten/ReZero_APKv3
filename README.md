# EMT Translator

Re:Zero Web Novel bölümlerini (**Witch Cult Translations — İngilizce** ve **Syosetu — Japonca**) Gemini API ile Türkçeye çeviren, Android (Kivy) tabanlı çeviri, okuma ve EPUB uygulaması.

## Özellikler

- **Çift Kaynaklı Çeviri**: WCT (İngilizce) ve Syosetu (Japonca) bölümlerini kesintiden devam korumasıyla atomik olarak çevirir.
- **Çoklu API Anahtarı & Akıllı Model Failover**: Birden fazla Gemini API anahtarını ve kullanıcı sıralı model listesini destekler; 429/503 durumlarında otomatik yedek modele geçer ve yerel kota/kullanım özeti tutar.
- **Uygulama İçi Koyu Tema Okuyucu & EPUB 3.0**: Çevrilen bölümleri uygulama içinde anlık koyu tema okuyucuyla (`A-`/`A+`, okundu işareti, sonraki bölüm) okuyabilir, tek bölüm veya kapaklı **Arc tek cilt (Omnibus) EPUB 3.0** çıktısı üretebilir ve harici e-kitap okuyucularda açıp paylaşabilirsiniz.
- **Sözlük Yönetimi**: ~2.700 doğrulanmış yerleşik Re:Zero terimi, bağlamlı oto-sözlük korumaları, özel terim ekleme, hem özel hem yerleşik terimleri doğrudan düzenleme ve JSON dışa/içe aktarma.
- **Re:Zero Wiki İllüstrasyonlar Galerisi**: Arc ve Light Novel ciltlerine göre kapak, renkli görsel ve çizimleri çevrimdışı disk önbelleği, tam ekran çift dokunma + iki parmakla yakınlaştırma, kaydetme ve paylaşma desteğiyle sunar.
- **Arka Plan Yeni Bölüm Takibi**: Android `JobScheduler` ve foreground servis ile yeni bölümleri bildirir.

## Kurulum (Android)

1. [GitHub Releases](https://github.com/AlimIcten/ReZero_APKv3/releases/latest) sayfasından güncel `EMT_Translator-*-arm64-v8a.apk` dosyasını indirin (**Android 8.0+ / arm64-v8a**).
2. APK'yı cihazınıza kurun (gerekirse *Bilinmeyen kaynaklardan uygulama yükleme* iznini verin).
3. Uygulamayı açıp **Ayarlar** sekmesinden ücretsiz Google AI Studio Gemini API anahtarınızı ekleyin (*"Nasıl alınır?"* rehberi uygulama içindedir).

---

## Geliştirme ve Doğrulama

Mevcut geliştirme ortamında masaüstünde çalıştırma:

```bash
.buildenv/bin/python main.py
```

Çevrimdışı test paketi (gerçek API anahtarı veya ağ erişimi gerektirmez):

```bash
KIVY_NO_CONSOLELOG=1 .buildenv/bin/python tools/run_tests.py --report /tmp/emt-tests.json
python -m compileall -q main.py src service tests tools
```

Kivy bulunmayan ortamda `python tools/run_tests.py` çekirdek testlerini çalıştırır ve UI testlerini açıkça atlar. `python tools/benchmark_core.py` geçici verilerle performans başlangıç ölçümünü üretir.

Android paketleme yapılandırması `buildozer.spec` içindedir. Anahtarsız derleme kaynağını `tools/prepare_android_build.py` ile hazırlayıp `tools/build_android.py` ve `tools/verify_apk.py` ile doğrulayabilirsiniz; ayrı CI APK işi de aynı kapıyı kullanır. Masaüstü testlerinin geçmesi APK'nın cihazda doğrulandığı anlamına gelmez.

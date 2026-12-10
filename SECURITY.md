# Güvenlik Politikası / Security Policy

## Desteklenen sürümler / Supported versions

Yalnızca [en son sürüm](https://github.com/AlimIcten/ReZero_APKv3/releases/latest) güvenlik düzeltmesi alır.
Only the [latest release](https://github.com/AlimIcten/ReZero_APKv3/releases/latest) receives security fixes.

| Sürüm / Version | Destek / Supported |
|---|---|
| Son sürüm / Latest | ✅ |
| Eski sürümler / Older | ❌ |

## Açık bildirme / Reporting a vulnerability

**Güvenlik açıklarını herkese açık issue, tartışma veya PR olarak bildirmeyin.**
**Please do not report security vulnerabilities through public issues, discussions or pull requests.**

Bunun yerine GitHub'ın gizli bildirim özelliğini kullanın:
Instead, use GitHub private vulnerability reporting:

1. [Security → Report a vulnerability](https://github.com/AlimIcten/ReZero_APKv3/security/advisories/new) sayfasını açın / open the page.
2. Şunları ekleyin / include:
   - Etkilenen sürüm ve bileşen / affected version and component
   - Yeniden üretme adımları veya PoC / reproduction steps or PoC
   - Olası etki / potential impact

> Bu bağlantı çalışmıyorsa, kişisel bilgi veya açık ayrıntısı içermeyen kısa bir issue açarak
> bakımcıdan özel iletişim kanalı isteyin.
> If the link does not work, open a short issue **without any vulnerability details** asking the maintainer for a private contact channel.

## Süreç / Process

| Adım / Step | Hedef süre / Target |
|---|---|
| Alındı bildirimi / Acknowledgement | 7 gün / 7 days |
| İlk değerlendirme / Initial assessment | 14 gün / 14 days |
| Düzeltme veya azaltma / Fix or mitigation | Önem derecesine göre / depending on severity |

Bu, gönüllü olarak yürütülen kişisel bir projedir; süreler hedeftir, garanti değildir.
This is a volunteer-run personal project; timelines are goals, not guarantees.

Düzeltme yayımlandıktan sonra, isterseniz katkınız GitHub Security Advisory'de belirtilir.
Once a fix is released, you will be credited in the GitHub Security Advisory if you wish.

## Kapsam / Scope

Kapsam içi / In scope: bu depodaki kaynak kod, CI iş akışları ve resmi Release APK'ları.
Kapsam dışı / Out of scope: üçüncü taraf servisler (Gemini API, Witch Cult Translations, Syosetu, Re:Zero Wiki) ve rootlu/değiştirilmiş cihazlar.

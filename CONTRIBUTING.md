# Katkı Rehberi / Contributing

Katkıda bulunmak istediğiniz için teşekkürler! / Thanks for your interest in contributing!
Bu projeye katılan herkes [Davranış Kuralları](CODE_OF_CONDUCT.md)'na uymayı kabul eder.
Everyone participating agrees to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Hata ve öneri / Bugs and ideas

- Önce mevcut [issue'ları](https://github.com/AlimIcten/ReZero_APKv3/issues) arayın. / Search existing issues first.
- *Bug report* veya *Feature request* şablonunu kullanın. / Use the issue templates.
- **API anahtarı, log içindeki kişisel veri veya token paylaşmayın.** / **Never paste API keys, tokens or personal data from logs.**
- Güvenlik açıkları için [SECURITY.md](SECURITY.md). / For vulnerabilities see SECURITY.md.

## Geliştirme ortamı / Development setup

```bash
git clone https://github.com/AlimIcten/ReZero_APKv3.git
cd ReZero_APKv3
python3.10 -m venv .buildenv
.buildenv/bin/pip install -r ci/requirements-test.txt
```

## Pull request süreci / Pull request workflow

1. `main` dalından yeni bir dal açın / branch off `main`: `feat/...`, `fix/...`, `docs/...`, `chore/...`
2. Değişikliği küçük ve odaklı tutun. / Keep changes small and focused.
3. Gönderiminizden önce testleri çalıştırın / run the checks before pushing:

   ```bash
   python -m compileall -q main.py src service tests tools
   KIVY_NO_CONSOLELOG=1 .buildenv/bin/python tools/run_tests.py --report /tmp/emt-tests.json
   ```

4. Davranış değişikliği için test ekleyin (`tests/`). / Add tests for behavior changes.
5. Commit mesajlarında [Conventional Commits](https://www.conventionalcommits.org/) biçimini tercih edin (`feat:`, `fix:`, `docs:`…).
6. PR şablonunu doldurun; CI yeşil olmalıdır. / Fill in the PR template; CI must be green.

## Kurallar / Guidelines

- Yeni bağımlılık eklemeden önce issue'da tartışın; `ci/requirements-*.txt` ve `buildozer.spec` sürümleri sabitlenmiştir.
  Discuss new dependencies first; versions in `ci/requirements-*.txt` and `buildozer.spec` are pinned.
- Gizli bilgileri asla commit etmeyin (`.env`, `*.keystore`, `gemini_api_key.enc`).
  Never commit secrets.
- Arayüz metinleri Türkçedir. / UI strings are in Turkish.

# Adım 09 — Testler, README ve PyPI yayını

**Proje:** RepoPulse · **Bağımlılık:** Adım 08 · **Tahmini süre:** 1 gün

## Hedef
`pip install gh-repopulse` ile kurulabilen, portfolyoya hazır paket.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (paralel çalışabilir)
- [x] **T1** · `python-test` — Kapsam raporu, eksik testler, CI'da kapsam eşiği (%85). → Ajan gerekmedi: kapsam zaten %100, eşik %90; şef sürüm regresyon testini ekledi.
- [x] **T2** · `python-architect` — PyPI trusted publishing iş akışı (tag → yayın), sürümleme, `py.typed`.

### Grup B (tek görev)
- [x] **T3** · `docs-writer` — Final README: terminal GIF'i (asciinema/vhs), HTML rapor ekran görüntüsü, metrik tanımları tablosu, kurulum (`pipx install gh-repopulse`), CLI ve API örnekleri, mimari diyagram. CHANGELOG `v1.0.0`.
- [x] GitHub Pages'i aç (Settings → Pages → Source: GitHub Actions; `pages.yml` `docs/`'tan yayınlar) ve README'ye canlı örnek rapor linkini ekle (`https://efenlbnt.github.io/repopulse/example-report.html`).

### Kapanış
- [x] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [x] TestPyPI'de deneme yayını başarılı
- [x] README'de terminal GIF'i ve rapor görseli
- [x] CI yeşil, kapsam ≥ %85
- [x] Lint, test ve build yeşil
- [x] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- PyPI hesabı ve trusted publisher tanımı senin işin — şef adımları anlatır

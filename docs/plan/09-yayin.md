# Adım 09 — Testler, README ve PyPI yayını

**Proje:** RepoPulse · **Bağımlılık:** Adım 08 · **Tahmini süre:** 1 gün

## Hedef
`pip install gh-repopulse` ile kurulabilen, portfolyoya hazır paket.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (paralel çalışabilir)
- [ ] **T1** · `python-test` — Kapsam raporu, eksik testler, CI'da kapsam eşiği (%85).
- [ ] **T2** · `python-architect` — PyPI trusted publishing iş akışı (tag → yayın), sürümleme, `py.typed`.

### Grup B (tek görev)
- [ ] **T3** · `docs-writer` — Final README: terminal GIF'i (asciinema/vhs), HTML rapor ekran görüntüsü, metrik tanımları tablosu, kurulum (`pipx install gh-repopulse`), CLI ve API örnekleri, mimari diyagram. CHANGELOG `v1.0.0`.
- [ ] GitHub Pages'i aç (Settings → Pages → main /docs; açılış sayfası `docs/index.html`) ve README'ye canlı örnek rapor linkini ekle (`https://efenlbnt.github.io/repopulse/example-report.html`).

### Kapanış
- [ ] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] TestPyPI'de deneme yayını başarılı
- [ ] README'de terminal GIF'i ve rapor görseli
- [ ] CI yeşil, kapsam ≥ %85
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- PyPI hesabı ve trusted publisher tanımı senin işin — şef adımları anlatır

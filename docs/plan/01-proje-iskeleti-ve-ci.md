# Adım 01 — Proje iskeleti ve CI

**Proje:** RepoPulse · **Bağımlılık:** Yok · **Tahmini süre:** 0.5 gün

## Hedef
`uv run repopulse --help` çalışan, lint/tip/test zinciri CI'da koşan iskelet.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `python-architect` — `uv init --package`, `src/repopulse/` layout, Typer giriş noktası (`repopulse` komutu), pydantic-settings ile `config.py`, `.env.example`.

### Grup B (paralel çalışabilir)
- [ ] **T2** · `python-architect` — ruff + mypy --strict + pre-commit; `.github/workflows/ci.yml` (Python 3.12 ve 3.13 matrisi).
- [ ] **T3** · `python-test` — pytest yapılandırması, `pytest-socket`, örnek test, kapsam raporu.

### Grup C (tek görev)
- [ ] **T4** · `docs-writer` — README taslağı, MIT LICENSE.

### Kapanış
- [ ] **T5** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `uv run repopulse --help` çalışıyor
- [ ] CI'daki tüm komutlar yerelde geçiyor
- [ ] `git init` + ilk commit
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Makinede `uv` kurulu olmalı (`brew install uv`)

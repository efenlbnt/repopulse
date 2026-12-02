# Adım 08 — Docker ve canlı demo

**Proje:** RepoPulse · **Bağımlılık:** Adım 07 · **Tahmini süre:** 0.5–1 gün

## Hedef
Tek komutla çalışan Docker imajı ve işverenin tıklayabileceği canlı demo.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `python-architect` — Çok aşamalı `Dockerfile` (uv, slim, non-root), `docker-compose.yml`, GitHub Actions'ta GHCR'ye imaj yayınlama.

### Grup B (tek görev)
- [ ] **T2** · `python-architect` — Örnek raporu GitHub Pages'e yayınlayan iş akışı (Pages ayarı Adım 09'da repo public olunca açılır).
- ~~Render/Fly.io deploy yapılandırması~~ — 2026-12-02 kullanıcı kararı: API yalnız yerelde (`docker compose`) kullanılacak; hosting BACKLOG'a alındı.

### Kapanış
- [ ] **T3** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `docker compose up` ile API ayağa kalkıyor
- [ ] GitHub Pages örnek rapor linki README'de (link Adım 09'da canlanır)
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Yerelde denemek için Docker (OrbStack / Docker Desktop) kurmak
- Adım 09'da Settings → Pages → Source: GitHub Actions

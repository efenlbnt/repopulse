# Adım 08 — Docker ve canlı demo

**Proje:** RepoPulse · **Bağımlılık:** Adım 07 · **Tahmini süre:** 0.5–1 gün

## Hedef
Tek komutla çalışan Docker imajı ve işverenin tıklayabileceği canlı demo.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `python-architect` — Çok aşamalı `Dockerfile` (uv, slim, non-root), `docker-compose.yml`, GitHub Actions'ta GHCR'ye imaj yayınlama.

### Grup B (tek görev)
- [ ] **T2** · `python-architect` — Render veya Fly.io için deploy yapılandırması (ücretsiz katman); örnek raporu GitHub Pages'e yayınlayan iş akışı.

### Kapanış
- [ ] **T3** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `docker compose up` ile API ayağa kalkıyor
- [ ] Canlı demo veya GitHub Pages örnek rapor linki README'de
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Render/Fly.io hesabı açmak ve token'ları GitHub Secrets'a eklemek senin işin

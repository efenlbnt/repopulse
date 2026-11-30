# Adım 07 — FastAPI servisi

**Proje:** RepoPulse · **Bağımlılık:** Adım 06 · **Tahmini süre:** 1 gün

## Hedef
Aynı analizi HTTP üzerinden sunan, dokümante edilmiş API.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `python-architect` — `api/app.py`: `GET /repos/{owner}/{repo}/metrics`, `GET /repos/{owner}/{repo}/report` (HTML), `GET /health`. Uzun analizler için arka plan görevi + `GET /jobs/{id}`. Basit IP tabanlı rate limit.

### Grup B (paralel çalışabilir)
- [ ] **T2** · `python-test` — `httpx.AsyncClient` + `ASGITransport` ile API testleri (GitHub istemcisi fake).
- [ ] **T3** · `docs-writer` — OpenAPI açıklamaları ve örnekleri; README'ye API bölümü.

### Kapanış
- [ ] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `/docs` (Swagger) düzgün ve örnekli
- [ ] API testleri geçiyor
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

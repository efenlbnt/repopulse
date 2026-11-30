# Adım 02 — GitHub API istemcisi ve önbellek

**Proje:** RepoPulse · **Bağımlılık:** Adım 01 · **Tahmini süre:** 1.5 gün

## Hedef
Büyük repolarda da güvenilir çalışan, rate limit'e saygılı, önbellekli async GitHub istemcisi.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `python-architect` — Paylaşılan Pydantic modelleri: `Repo`, `Commit`, `PullRequest`, `Issue`, `Contributor`, `Release`.

### Grup B (paralel çalışabilir)
- [ ] **T2** · `api-integrations` — `GitHubClient` (httpx.AsyncClient): token auth, `Link` sayfalama, `since` filtresi, rate limit takibi ve bekleme, eşzamanlılık semaforu, hata tipleri (`RepoNotFound`, `RateLimited`).
- [ ] **T3** · `api-integrations` — SQLite önbellek: URL → (ETag, gövde, zaman); `If-None-Match` ile koşullu istek; `--no-cache` ve TTL desteği.
- [ ] **T4** · `python-test` — Gerçekçi fixture JSON'ları (küçültülmüş) ve respx ile istemci testleri: sayfalama, 304, 403 rate limit, 404.

### Kapanış
- [ ] **T5** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] Tüm istemci testleri ağsız geçiyor
- [ ] Aynı analiz ikinci kez çalışınca önbellekten (gözle görülür hızlı) dönüyor
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

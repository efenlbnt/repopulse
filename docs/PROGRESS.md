# RepoPulse — İlerleme

Durumlar: ⏳ Bekliyor · 🚧 Devam ediyor · ✅ Tamamlandı · ⏸️ Ertelendi

| # | Adım | Durum | Tarih | Not |
|---|---|---|---|---|
| 01 | Proje iskeleti ve CI | ✅ Tamamlandı | 2026-11-30 | 27 test, %100 kapsam; CI 3.12+3.13 yerelde yeşil |
| 02 | GitHub API istemcisi ve önbellek | ✅ Tamamlandı | 2026-11-30 | 179 test, %99.5 kapsam; fastapi ilk 13.6 sn → önbellekten 0.13 sn |
| 03 | Metrik motoru | ⏳ Bekliyor | | |
| 04 | CLI deneyimi | ⏳ Bekliyor | | |
| 05 | Etkileşimli HTML rapor | ⏳ Bekliyor | | |
| 06 | AI destekli özet | ⏳ Bekliyor | | |
| 07 | FastAPI servisi | ⏳ Bekliyor | | |
| 08 | Docker ve canlı demo | ⏳ Bekliyor | | |
| 09 | Testler, README ve PyPI yayını | ⏳ Bekliyor | | |

## Alınan kararlar
<!-- Şef: önemli teknik kararları buraya tarihleriyle yaz (ör. "2026-12-01 — Grafik kütüphanesi olarak X seçildi, çünkü ...") -->
- 2026-11-30 — Build backend: hatchling; Python 3.12 (CI matrisi 3.12 + 3.13).
- 2026-11-30 — Ayarlar: `GITHUB_TOKEN` / `ANTHROPIC_API_KEY` öneksiz, diğerleri `REPOPULSE_` önekli (`REPOPULSE_AI_MODEL`, `REPOPULSE_CACHE_PATH`). Boş env değerleri ayarlanmamış sayılır (`env_ignore_empty`), böylece boş anahtar AI'ı açmaz.
- 2026-11-30 — Varsayılan önbellek yolu `~/.cache/repopulse/cache.sqlite3`; `~` açılır, klasörü Adım 02 oluşturacak.
- 2026-11-30 — Ruff line-length 100; mypy --strict hem `src` hem `tests` için; testlerde ağ pytest-socket ile kapalı, kapsam eşiği %90.
- 2026-11-30 — Proje sahibi / GitHub kullanıcı adı: `efenlbnt` (LICENSE, pyproject, README).
- 2026-11-30 — GitHub reposu `efenlbnt/repopulse` private açıldı; proje bitince (Adım 09) public yapılacak.
- 2026-11-30 — Varsayılan analiz penceresi son 90 gün (`--since-days`); varsayılan başlangıç UTC gece yarısına yuvarlanır (aynı gün içinde önbellek isabeti).
- 2026-11-30 — Önbellek: SQLite, anahtar = token parmak izi (sha256 ilk 12) + tam URL; TTL 1 saat, sonra ETag/If-None-Match (304 kota harcamaz). Dosya 0600, dizin 0700. Önbellek hatası aracı durdurmaz (NullCache'e düşer).
- 2026-11-30 — PR'lar `sort=updated desc` ile çekilip ilk eski PR'da durulur; pencereden önce açılıp hâlâ açık PR'lar snapshot'ta yok — Adım 03'te metrik ihtiyacına göre ele alınacak.
- 2026-11-30 — `/contributors` 403 "too large" → boş liste + uyarı (analiz düşmez).
- 2026-11-30 — Orkestrasyon `service.fetch_repository` → `FetchResult(snapshot, rate_limit)`; CLI ve ileride FastAPI aynı fonksiyonu kullanır. `analyze` şimdilik sadece sayıları basıyor (tablolar Adım 04).

## Son oturum
<!-- Şef: her oturum sonunda 2-3 satırlık özet ve sıradaki adımı yaz -->
2026-11-30 — Adım 01 tamamlandı: uv iskeleti, Typer CLI (`--help`, `--version`, `analyze` iskeleti), ayarlar, ruff/mypy/pre-commit, GitHub Actions CI, testler, README + MIT LICENSE. Kod incelemesindeki bulgular (boş anahtarın AI'ı açması, `owner/..` kabulü vb.) düzeltildi. Sıradaki: Adım 02 — GitHub API istemcisi ve önbellek (paylaşılan `models.py` de burada).
2026-11-30 — Adım 02 tamamlandı: modeller, async GitHubClient (sayfalama, rate limit, semafor, hata tipleri), SQLite+ETag önbellek, `analyze` minimal bağlandı. Kod incelemesi ONAY; önemli bulgular (önbellek hatalarında çökme, kimliğe bağlı olmayan önbellek anahtarı, dosya izinleri) düzeltildi. Sıradaki: Adım 03 — Metrik motoru.

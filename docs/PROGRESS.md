# RepoPulse — İlerleme

Durumlar: ⏳ Bekliyor · 🚧 Devam ediyor · ✅ Tamamlandı · ⏸️ Ertelendi

| # | Adım | Durum | Tarih | Not |
|---|---|---|---|---|
| 01 | Proje iskeleti ve CI | ✅ Tamamlandı | 2026-11-30 | 27 test, %100 kapsam; CI 3.12+3.13 yerelde yeşil |
| 02 | GitHub API istemcisi ve önbellek | ✅ Tamamlandı | 2026-11-30 | 179 test, %99.5 kapsam; fastapi ilk 13.6 sn → önbellekten 0.13 sn |
| 03 | Metrik motoru | ✅ Tamamlandı | 2026-12-01 | 9 metrik + 0–100 sağlık skoru; 390 test, metrics/ %100; fastapi 84 B, flask 50 D |
| 04 | CLI deneyimi | ✅ Tamamlandı | 2026-12-01 | analyze/compare/cache, table+json, SVG ekran görüntüleri; 521 test, 7 snapshot |
| 05 | Etkileşimli HTML rapor | ✅ Tamamlandı | 2026-12-01 | Tek dosyalık offline HTML (plotly-basic, ~1.2 MB), 4 grafik, tema düğmesi, mobil; 636 test, 8 snapshot; örnek rapor fastapi 84 B |
| 06 | AI destekli özet | ✅ Tamamlandı | 2026-12-01 | Opsiyonel Claude özeti (terminal paneli, HTML kartı, JSON `ai_summary`), `--no-ai`; 713 test, `ai/` %100; gerçek API denemesi sonraya |
| 07 | FastAPI servisi | ✅ Tamamlandı | 2026-12-02 | `/metrics`, `/report`, `/jobs`, `/health`; 202+job, IP ve global rate limit, API'de AI yok; 760 test, kapsam %100 |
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
- 2026-12-01 — PR review bekleme ve issue ilk yanıt süresi için penceredeki en yeni 100 PR/issue örneklenir (kullanıcı kararı; `REPOPULSE_RESPONSE_SAMPLE_SIZE`, `--sample-size`). Örneklemden önce bot, draft ve pencere öncesi öğeler elenir. Token yoksa örneklem varsayılan olarak kapalı. Yalnızca resmi PR review'ları yanıt sayılır (sohbet yorumları değil).
- 2026-12-01 — Metrik kuralları: pencere [since, until] kapalı aralık; bot'lar katkıcı ve PR/issue süre metriklerinden hariç, commit aktivitesinde dahil. Yanıtsız kapanan PR/issue "bekleyen" değil, `unanswered_closed` (skora girmez). Haftalık ortalama = toplam / (pencere süresi / 7 gün). "Yeni katkıcı" yaklaşımı: tüm zamanlar katkısı ≤ pencere içi commit sayısı.
- 2026-12-01 — Sağlık skoru: 8 bileşen, parçalı-doğrusal eğriler, varsayılan ağırlıklar activity 20, bus factor 15, merge süresi 15, ilk yanıt 15, katkıcı 10, review bekleme 10, sürüm 10, issue kapanma 5. Ölçülemeyen bileşen ağırlığı yeniden dağıtılır; review/yanıt bileşenlerinde bekleyenler cezalandırılır (puan × n/(n+bekleyen)). GitHub Releases kullanmayan projeler sürüm bileşeninden 0 alır (bilinçli).
- 2026-12-01 — "Pencereden önce açılıp hâlâ açık PR" metriği bu adımda yok (BACKLOG).
- 2026-12-01 — Adım 05: HTML rapor plotly.js'in `plotly-basic` paketini vendor ederek gömer (`report/vendor/`, MIT lisansı wheel metadata'sında); Python'da plotly bağımlılığı yok, rapor ~1.2 MB ve tamamen offline. Grafikler önceden kovalanmış bar.
- 2026-12-01 — Grafik verisi rapora eklendi: `metrics.distributions` (PR merge histogramı `<1h…30d+`, açık issue yaşı `<1d…90d+`, ilk 10 yazar + others). Kovalar `[lower, upper)`. Zorunlu alan eklendiği halde `schema_version` 1 kaldı (henüz yayın yok).
- 2026-12-01 — `issue_ratio` (ve açık issue yaşı) artık bot yazarlı issue'ları hariç tutar; tüm issue metrikleri aynı kuralı izler. Açık issue yaşları pencere uzunluğuyla sınırlı (pencere öncesi açık issue'lar BACKLOG).
- 2026-12-01 — `analyze --format html` `-o` yoksa `./OWNER-REPO-report.html`'e yazar; `-o -` her formatta stdout; `--open` tarayıcıda açar (yalnız html, stdout ile değil). `compare` yalnız table/json (`CompareFormat`).
- 2026-12-01 — Terminal ve HTML raporu satır metinlerini tek kaynaktan alır: `report/rows.py`. `import repopulse.report` jinja2 yüklemez.
- 2026-12-01 — Örnek rapor `docs/example-report.html` gerçek CLI verisinden: bulut oturumu fastapi'nin API'sine erişemediği için JSON kullanıcının Mac'inde geçici bir klonda (commit 4024004) üretildi, sha256 doğrulanıp HTML burada render edildi. GitHub Pages `docs/` (açılış `docs/index.html`) Adım 09'da repo public olunca açılacak.
- 2026-12-01 — Kullanıcının Mac'inde ayrıca yapılmış (commit'lenmemiş) bir Adım 05 uygulaması karşılaştırıldı; bulut sürümü esas alındı, Mac sürümündeki iyi fikirler (tema düğmesi, `--open`, `-o -`, dosya boyutu, medyan/p90 işaretleri, bus factor vurgusu, aria, Pages açılış sayfası, `.gitattributes`) buraya taşındı.
- 2026-12-01 — Adım 06: AI özeti `ANTHROPIC_API_KEY` varsa `analyze` sırasında otomatik (kullanıcı kararı), `--no-ai` ile kapanır; `compare` özet yazmaz. Özet `AnalysisReport.ai_summary`'de (opsiyonel alan, `schema_version` 1 kaldı); terminal, HTML, JSON ve ileride API aynı kaynaktan.
- 2026-12-01 — Varsayılan AI modeli `claude-sonnet-5-5` yerine `claude-opus-5-5` (claude-api skill varsayılanı; `REPOPULSE_AI_MODEL` ile değişir). `effort` medium, thinking parametresi gönderilmez (Opus 5.5'te kapatılamaz), structured outputs (`output_config.format` + `transform_schema`), sunucu tarafı refusal fallback (`fallbacks="default"`). `parse` yerine `create`: önce `stop_reason`, sonra doğrulama.
- 2026-12-01 — AI hataları analizi durdurmaz: tek tip `AISummaryError`, mesajlar yalnız hata tipinden (sunucu metni / anahtar yok), stderr'e "AI summary skipped: …". SDK `max_retries=1`, timeout 120 sn. Model metnindeki kontrol karakterleri temizlenir; prompt repo açıklamasını veri sayar.
- 2026-12-01 — Prompt `ai/prompts.py`'de, `PROMPT_VERSION` + system ve user prompt snapshot testleri; prompt değişirse versiyon artırılır. Modele ham veri değil metrikler gider (login, commit, distributions yok). `anthropic` SDK lazy import (CLI açılışı ~1 sn hızlı kalsın).
- 2026-12-01 — Gerçek API ile uçtan uca deneme kullanıcı isteğiyle ertelendi; testler sahte istemci + gerçek SDK tipleriyle. Anahtar tanımlanınca kod değişmeden çalışır.
- 2026-12-02 — Adım 07: FastAPI servisi (`repopulse.api.app:app`, `create_app` fabrikası). Uzun analizler için 202 + `Location: /jobs/{id}` (kullanıcı kararı); sonuç hazırsa 200. Bellek içi job deposu ve sonuç önbelleği (TTL 1 sa, aynı anahtar tek job, en fazla 2 eşzamanlı analiz) — tek worker zorunlu.
- 2026-12-02 — API hiçbir zaman AI özeti üretmez (kullanıcı kararı: repo public, demo herkese açık, Anthropic maliyeti olmasın); `analyze` her zaman `no_ai=True`. AI özeti CLI'da ve örnek rapor/README üzerinden gösterilir.
- 2026-12-02 — Rate limit (ek kütüphane yok): IP başına 60 istek/dk ve 10 yeni analiz/sa, sunucu geneli 30 yeni analiz/sa (aşılınca 503 — GitHub kotasını korur). Önce IP limiti, sonra global; reddedilen istek diğer limitten hak düşmez. `X-Forwarded-For` yalnız `REPOPULSE_API_TRUST_PROXY=true` ise (en sağdaki değer) — Adım 08'de platforma göre yeniden bakılacak.
- 2026-12-02 — FastAPI/Uvicorn opsiyonel `api` extra'sı (`pip install "repopulse[api]"`); CLI açılışı fastapi yüklemez. `owner/repo` ve `--since` doğrulaması `validation.py`'ye taşındı (CLI ve API ortak). Başarısız job hatası bir kez döner, sonraki istek yeniden başlatır.

## Son oturum
<!-- Şef: her oturum sonunda 2-3 satırlık özet ve sıradaki adımı yaz -->
2026-11-30 — Adım 01 tamamlandı: uv iskeleti, Typer CLI (`--help`, `--version`, `analyze` iskeleti), ayarlar, ruff/mypy/pre-commit, GitHub Actions CI, testler, README + MIT LICENSE. Kod incelemesindeki bulgular (boş anahtarın AI'ı açması, `owner/..` kabulü vb.) düzeltildi. Sıradaki: Adım 02 — GitHub API istemcisi ve önbellek (paylaşılan `models.py` de burada).
2026-11-30 — Adım 02 tamamlandı: modeller, async GitHubClient (sayfalama, rate limit, semafor, hata tipleri), SQLite+ETag önbellek, `analyze` minimal bağlandı. Kod incelemesi ONAY; önemli bulgular (önbellek hatalarında çökme, kimliğe bağlı olmayan önbellek anahtarı, dosya izinleri) düzeltildi. Sıradaki: Adım 03 — Metrik motoru.
2026-12-01 — Adım 03 tamamlandı: `metrics/` saf metrik motoru (9 metrik, docstring'lerde tanım+formül) ve 0–100 sağlık skoru; review/yorum örneklemi istemciye eklendi. Gerçek veriyle yapılan kontrolde bot PR'ları ve yanıtsız kapananlarla ilgili tanım hatası bulunup düzeltildi; kod incelemesi ONAY. Sıradaki: Adım 04 — CLI deneyimi (Rich tablolar, skorun gösterimi, ağırlık ayarları).
- 2026-12-01 — Adım 04 kararları: tek rapor modeli `AnalysisReport` (JSON şeması docs/schema, schema_version 1) tüm çıktıların kaynağı; `--since 90d|12w|YYYY-MM-DD` (`--since-days` kaldırıldı, üst sınır 36500d); `--format html` ve `--no-ai` Adım 05/06'ya ertelendi; ağırlıklar `REPOPULSE_HEALTH_WEIGHTS__*`; ekran görüntüleri Rich SVG export ile.
2026-12-01 — Adım 04 tamamlandı: Rich rapor (başlık, skor göstergesi, bileşen ve metrik tabloları, sparkline, transient ilerleme), compare, cache komutları, JSON + snapshot testleri, README güncellendi. Kod incelemesindeki iki önemli bulgu (büyük --since taşması, geçersiz ayarda traceback) düzeltildi. Sıradaki: Adım 05 — Etkileşimli HTML rapor.
2026-12-01 — Adım 05 tamamlandı: tek dosyalık etkileşimli HTML rapor (`--format html`, `--open`, `-o -`), dağılım metriği, `report/rows.py` ortak satır kaynağı, tema düğmesi, erişilebilirlik; fastapi örnek raporu ve Pages açılış sayfası. Üç kod incelemesi turu ONAY; bulgular düzeltildi. Sıradaki: Adım 06 — AI destekli özet.
2026-12-01 — Adım 06 tamamlandı: `ai/` (prompt, summarizer, modeller), `--no-ai`, terminal paneli ve HTML kartı, mock'lu testler (ai/ ve service %100), README. Kod incelemesi ONAY; bulgular (retry docstring, prompt injection cümlesi, kontrol karakterleri) düzeltildi. Sıradaki: Adım 07 — FastAPI servisi.
2026-12-02 — Adım 07 tamamlandı: FastAPI servisi, job deposu, rate limit, OpenAPI açıklamaları, README API bölümü, API testleri (kapsam %100). Kod incelemesindeki kritik bulgu (rate limiter threadpool yarışı) ve global analiz tavanı düzeltildi. Sıradaki: Adım 08 — Docker ve canlı demo.

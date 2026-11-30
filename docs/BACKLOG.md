# RepoPulse — Backlog

Kapsam dışı ama ileride yapılabilecek fikirler.

- GitLab desteği
- GitHub Action olarak paketleme (PR'lara repo sağlığı yorumu)
- Organizasyon geneli analiz
- Zaman içinde skor takibi (trend)
- CI action'larını commit SHA'ya sabitleme + Dependabot (github-actions ve uv)
- Kapsam raporunu CI'da yayınlama (artifact veya Codecov rozeti)
- `fetch_snapshot` içinde `asyncio.gather` yerine `TaskGroup` (bir istek düşünce diğerlerini temiz iptal)
- `repopulse cache clear` CLI komutu
- `github_api_url` için https doğrulaması (http'de token şifresiz gider)
- Proaktif yavaşlama: rate limit kalanı düşükken istekleri seyreltme
- Çok aktif repolar için commit sayfa/öğe üst sınırı ayarı
- Önbellek çalışma anı hataları için "bir kez uyar" (CLI logging yapılandırılınca)

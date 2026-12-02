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
- Pencereden önce açılıp hâlâ açık PR'lar (`state=open` ayrı sorgu) → "açık PR yaşı / birikim" metriği
- PR sohbet yorumlarını da "ilk yanıt" sayma (yorumla yanıt veren bakımcılar için daha adil review_wait)
- `new_contributors` için bot filtresi (`issue_ratio` Adım 05'te yapıldı); hesaba bağlı olmayan bot commit'lerini e-posta/isimden tanıma
- Raporda `unanswered_closed` gösterimi (ör. "10 closed without review")
- Release kullanmayan, sadece tag atan projeler için tag tabanlı sürüm sıklığı
- `compare` için `--output` / `--sample-size`; aynı repo iki kez verilince uyarı
- `ComparisonReport` için ayrı JSON şeması
- CLI'ya enjekte edilebilir saat (`--since` "bugün" kontrolü testlerde fixed_clock ile uyumlu olsun)
- API (Adım 07) Rich yüklemesin: `report.models`'ı doğrudan import et
- `compare` için HTML rapor (`compare --format html`: iki repoyu yan yana gösteren tek dosyalık rapor)
- Açık issue yaşı grafiğine pencereden önce açılıp hâlâ açık issue'ları da dahil etme (`state=open` ayrı sorgu; şu an yaşlar pencere uzunluğuyla sınırlı)
- AI özeti gerçek API ile uçtan uca deneme; örnek rapor ve README ekran görüntüleri özetli yeniden üretilsin
- Fallback'te özeti yazan modeli `usage.iterations` (`fallback_message`) ile kesinleştirme
- API: bekleyen (`pending`) job kuyruğuna üst sınır; `render_html` sonucunu önbelleğe alma (şu an her report isteğinde yeniden üretiliyor)
- README için Swagger `/docs` ekran görüntüsü (`docs/media/api-docs.png`): Swagger UI CDN gerektirdiği için Adım 08 canlı demodan alınacak
- API: GitHub rate limit (503) hatasından sonra analizi `Retry-After` geçene kadar yeniden başlatmama (şu an hemen sonraki istek yeni analiz açıp kotayı harcıyor); kapanışta iptal edilen job'un durumunu güncelleme
- API'yi Render/Fly.io gibi bir platformda herkese açık canlı demo olarak yayınlama (Adım 08'de yalnız yerel `docker compose` seçildi)
- GHCR imajını çok mimarili yayınlama (linux/arm64, QEMU); şu an yalnız amd64

# Adım 03 — Metrik motoru

**Proje:** RepoPulse · **Bağımlılık:** Adım 02 · **Tahmini süre:** 1.5 gün

## Hedef
Repo sağlığını anlatan, iyi tanımlanmış ve test edilmiş metrikler.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (paralel çalışabilir)
- [ ] **T1** · `analytics` — Metrikler: haftalık commit aktivitesi, aktif katkıcı sayısı (son 90 gün), bus factor (commit'lerin %50'sini yapan en az kişi sayısı), PR birleşme süresi (medyan/p90), PR inceleme bekleme süresi, issue ilk yanıt süresi, açık/kapalı issue oranı, sürüm sıklığı, 'yeni katkıcı' oranı.
- [ ] **T2** · `python-test` — Her metrik için elle hesaplanmış küçük veri setleriyle testler + sınır durumlar (boş repo, tek katkıcı, hiç PR yok).

### Grup B (tek görev)
- [ ] **T3** · `analytics` — Metriklerden 0–100 'sağlık skoru' (ağırlıklar dokümante edilmiş, ayarlanabilir).

### Kapanış
- [ ] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `metrics/` kapsamı %95+
- [ ] Her metriğin docstring'inde tanım ve formül var
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

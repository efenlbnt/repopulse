# Adım 06 — AI destekli özet

**Proje:** RepoPulse · **Bağımlılık:** Adım 05 · **Tahmini süre:** 1 gün

## Hedef
Metrikleri okuyup repo hakkında insan gibi bir değerlendirme yazan opsiyonel AI katmanı.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (tek görev)
- [ ] **T1** · `api-integrations` — `ai/summarizer.py`: metrikleri (ham veri değil — token tasarrufu) yapılandırılmış prompt'a koy, güçlü yönler / riskler / öneriler formatında özet üret; model ve maks token ayarlardan; anahtar yoksa atla; hata olursa analiz yine tamamlanır. Önce `claude-api` skill'ini yükle.

### Grup B (paralel çalışabilir)
- [ ] **T2** · `analytics` — Özeti terminal (Rich panel) ve HTML rapora ekle.
- [ ] **T3** · `python-test` — SDK istemcisi mock'lanarak testler: anahtar yok, API hatası, başarılı yanıt.

### Kapanış
- [ ] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `ANTHROPIC_API_KEY` yokken her şey çalışıyor
- [ ] Prompt `ai/prompts.py`'da, versiyonlanmış
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Denemek için bir Anthropic API anahtarı gerekir (opsiyonel)

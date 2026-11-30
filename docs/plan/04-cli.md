# Adım 04 — CLI deneyimi

**Proje:** RepoPulse · **Bağımlılık:** Adım 03 · **Tahmini süre:** 1 gün

## Hedef
Terminalde etkileyici görünen, kullanışlı bir CLI.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (paralel çalışabilir)
- [ ] **T1** · `python-architect` — Komutlar: `analyze <owner/repo> [--since 90d] [--format table|json|html] [--output FILE] [--no-ai]`, `compare <repo1> <repo2>`, `cache clear`. Hata mesajları kullanıcı dostu (token yoksa nasıl alınır).
- [ ] **T2** · `analytics` — Rich çıktısı: başlık paneli, sağlık skoru göstergesi, metrik tabloları, terminal içi sparkline'lar, veri çekilirken ilerleme çubukları.

### Grup B (tek görev)
- [ ] **T3** · `python-test` — Typer `CliRunner` testleri + JSON çıktısı için snapshot testleri.

### Kapanış
- [ ] **T4** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular ilgili ajana düzelttirilir.

## Kabul kriterleri
- [ ] `repopulse analyze fastapi/fastapi` gerçek repoda çalışıyor (manuel)
- [ ] `--format json` geçerli ve şemaya uygun JSON üretiyor
- [ ] Terminal çıktısının ekran görüntüsü `docs/media/`
- [ ] Lint, test ve build yeşil
- [ ] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Gerçek test için bir GitHub kişisel erişim token'ı (`GITHUB_TOKEN`, sadece public repo okuma yetkisi) gerekir — sen oluşturup `.env` dosyasına koyarsın

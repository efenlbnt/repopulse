# Adım 10 — GitHub link desteği (v1.1.0)

**Proje:** RepoPulse · **Bağımlılık:** Adım 09 · **Tahmini süre:** 0.5 gün

## Hedef
Kullanıcı tarayıcıdan kopyaladığı GitHub linkini doğrudan verebilsin:
`repopulse analyze https://github.com/pallets/click` → `pallets/click` analizi.

## Kapsam
- **CLI:** `analyze` ve `compare` argümanları. Link `owner/repo`'ya normalize edilir; sonraki her şey (başlık, varsayılan HTML dosya adı, JSON `repo.full_name`) normalize edilmiş adla çalışır.
- **HTTP API kapsam dışı:** API zaten `/repos/{owner}/{repo}` yolunu kullanıyor, link almıyor. Davranışı değişmez.
- GitHub Enterprise / özel `REPOPULSE_GITHUB_API_URL` hostları kapsam dışı (yalnız `github.com`).

## Kabul edilecek biçimler
| Girdi | Sonuç |
|---|---|
| `pallets/click` | `pallets/click` (bugünkü davranış) |
| `https://github.com/pallets/click` | `pallets/click` |
| `http://github.com/pallets/click`, `https://www.github.com/pallets/click` | `pallets/click` |
| `github.com/pallets/click` (şemasız) | `pallets/click` |
| sonda `/`, `.git`, `?query`, `#fragment` | yok sayılır |
| `https://github.com/fastapi/fastapi/tree/master/docs`, `/pull/123`, `/issues`, `/blob/...` | ilk iki parça alınır → `fastapi/fastapi` |
| `git@github.com:pallets/click.git`, `ssh://git@github.com/pallets/click` | `pallets/click` |
| Baştaki/sondaki boşluk | kırpılır |

## Reddedilecekler (anlaşılır hata mesajıyla)
| Girdi | Mesaj fikri |
|---|---|
| `https://gitlab.com/a/b` vb. başka host | "only github.com links are supported" |
| `https://github.com/pallets` (yalnız kullanıcı/org) | "link points to a user or organization, not a repository" |
| `https://gist.github.com/...` | başka host gibi reddedilir |
| Normalize sonrası geçersiz `owner/repo` (bugünkü kurallar: `.`/`..`, uzunluk, karakterler) | bugünkü "expected format 'owner/repo'" mesajı, örnek link biçimiyle |

## Tasarım
- `repopulse/validation.py` içine saf bir fonksiyon: `parse_repo(value: str) -> str`. Normalize edilmiş `owner/repo` döner, aksi halde kullanıcıya gösterilecek mesajla `ValueError` fırlatır. Ağ erişimi yok; regex + `urllib.parse`.
- `is_valid_repo` aynen kalır (API onu kullanıyor); `parse_repo` sonunda onu çağırır.
- CLI `_validate_repo` callback'i `parse_repo` kullanır ve **normalize edilmiş değeri döner** (Typer callback dönüşü argümanın yeni değeri olur).
- Yeni bağımlılık yok.

## Görevler
Gruplar sırayla yürür (A → B → C). Aynı gruptaki görevler paralel ajanlara verilebilir.

### Grup A (paralel)
- [x] **T1** · `python-architect` — `parse_repo` (`validation.py`) ve CLI callback'leri (`cli.py`); `--help` metninde argüman açıklaması "OWNER/REPO or GitHub URL".
- [x] **T2** · `python-test` — Yukarıdaki iki tablodan parametrize testler (`tests/test_repo_parsing.py`) + CLI testi: link ile `analyze` normalize edilmiş adla çalışır, varsayılan HTML dosya adı `owner-repo-report.html`; `compare` iki link kabul eder; hatalı link exit code 2 ve mesaj. Önce testler yazılır, T1 bitince geçmeli.

### Grup B (paralel)
- [x] **T3** · `docs-writer` — README Usage'a link örneği (bir satır yeterli), CHANGELOG `## [1.1.0]` → Added.
- [x] **T4** · şef — Sürüm `1.1.0` (`pyproject.toml`, `uv lock`).

### Kapanış
- [x] **T5** · `code-reviewer` — Adımın diff'ini incele; kritik bulgular düzelttirilir.
- [x] **T6** · şef + kullanıcı — commit + push, CI yeşil, `v1.1.0` tag'i; kullanıcı Actions'ta `pypi` yayınını onaylar; `pipx upgrade gh-repopulse` ile link denenir.

## Kabul kriterleri
- [x] Yukarıdaki "kabul edilecek" tablosundaki her girdi doğru `owner/repo`'ya dönüşüyor (testli)
- [x] "Reddedilecek" tablosundaki her girdi exit code 2 ve anlaşılır mesaj veriyor (testli)
- [x] `owner/repo` ile mevcut davranış ve snapshot'lar değişmedi
- [x] Lint, mypy --strict, test yeşil; kapsam %100 korunuyor
- [x] `gh-repopulse` 1.1.0 PyPI'da; `repopulse analyze https://github.com/pallets/click` PyPI kurulumuyla çalışıyor
- [x] `docs/PROGRESS.md` güncellendi

## Kullanıcıdan beklenen
- Tag sonrası Actions'ta `pypi` deployment'ını onaylamak

# CLAUDE.md: Pera 1924 · Sirius Oteli Cinayeti

## Proje
Prompt Engineering dersi dönem projesi (bireysel). LLM destekli, Türkçe, 1924 Pera'da
geçen interaktif dedektif oyunu. Oyuncu dört şüpheliyi serbest metinle sorgular,
kanıt gösterir, yer aratır, sonunda suçlama yapar.
Not, uygulamanın kendisi kadar **prompt tasarımı, teknikler, test ve optimizasyondan**
gelir (rubrik: PLAN.md §1).

- Yol haritası: `PLAN.md` (aşamalar §10, mimari §3, değerlendirme §8)
- Vakanın tek gerçek kaynağı: `cases/sirius_1924.yaml`
- Son teslim: 30 Aralık 2026 09:00. Kod, promptlar, test sonuçları, rapor ve README GitHub'da.

## Ortam
- **Yerel Windows (WSL yok).** Python 3.12+ (numpy sürümü ister), `.venv`. Kabuk: Git Bash ya da PowerShell.
- Türkçe karakterler: Windows'ta varsayılan kodlama UTF-8 değildir. Her `open()` çağrısında
  `encoding="utf-8"` kullan (YAML, JSONL, prompt dosyaları, CSV). `.env`'de ya da ortamda
  `PYTHONUTF8=1` da ayarlı olsun.
- Yollar için `pathlib.Path` kullan, `/` ya da `\` elle birleştirme.
- LLM: Google Gemini API, **ücretsiz katman** (`google-genai` SDK). Anahtar `.env`'de, asla commit edilmez.
- Arayüz: Streamlit.

## Değişmez kurallar

1. **Gizlilik seviyeleri.** YAML'daki `[OYUNCU] / [NPC] / [KATMAN] / [GİZLİ]` ayrımı kodda
   filtre fonksiyonlarıyla uygulanır.
   - `solution`, `true_timeline`, `lies[].truth`, `secret_markers` yalnızca hakeme ve
     gerekçe değerlendiricisine gider.
   - Bu alanlar NPC'ye, yardımcı dedektife ve arayüze ASLA gitmez (oyun sonu epilog ekranı hariç).
   - v5+ NPC promptlarında kilidi açılmamış katmanın `reveal` metni bulunmaz.
     Bunu `tests/test_privacy.py` doğrular.
2. **Kilitleri kod açar.** LLM yalnızca "oyuncu hangi kanıta atıf yaptı" bilgisini çıkarır.
   Katman açma kararı `game/unlock.py`'de deterministik verilir. Oyun mantığında LLM'e güvenilmez.
3. **Promptlar koddan ayrıdır.** Tüm prompt metinleri `prompts/` altında, Markdown + Jinja2
   ve YAML front-matter (`id, version, technique, description, changelog`) ile durur.
   Python dosyasına prompt metni gömme.
4. **Her LLM çağrısı `game/llm.py` üzerinden geçer:** RPM sınırlayıcı, 429/5xx backoff,
   `logs/llm_calls.jsonl` kaydı (rol, model, prompt hash, token, gecikme).
   Prompt Lab bu kayıtları gösterir.
5. **LLM çıktısına körü körüne güvenme.** JSON şemayla doğrulanır. NPC'nin
   `paylasilan_ipuclari` alanı izinli listeyle kesiştirilir. Geçersiz çıktıda bir kez
   yeniden dene, yine olmazsa karakter içi yedek cevap ver ve logla.
6. **Değerlendirme dürüst olmalı.** Rapora ve README'ye yalnızca `eval/results/`'ta gerçekten
   üretilmiş sayılar girer. Uydurma ya da yuvarlanmış "iyi görünen" sayı yazma.
   Küçük örneklemde oranları "3/48" biçiminde ver.
7. **Kota bilinci.** Ücretsiz katman çok sınırlı: Flash-Lite günde 500, Flash günde
   yalnızca 20 istek. Gemma 4 günde 14.400 istek verir ama dakikada yalnızca 16K token
   işler. Limitler model başınadır ve İstanbul saatiyle 11:00'de sıfırlanır (PLAN.md §2). Bu yüzden:
   - **Oyuncu bekliyorsa Flash-Lite, toplu iş eval hakemi.** Oyun içi her rol (NPC, niyet, v6 koruma hakemi, gerekçe
     değerlendirici) Flash-Lite'tadır. Eval hakemi de `gemini-3.1-flash-lite`'tır (Gemma 31B ile
     tam koşu ~19 saat sürerdi). v6'nın koruma adımı da bu model olduğu için v6'nın sızıntı kararları ayrıca
     31B ile alınır; iki modelin kararları hiçbir tabloda karışmaz. Hakem insan etiketiyle
     doğrulanmadı, yalnızca `hakem_altin` vakalarında sınandı; raporda ve sonuç anlatımında bu açıkça yazılır.
     Gemma oyun içinde kullanılmaz: ücretsiz Gemma canlı
     testte 503 ve 90 sn zaman aşımı verdi, oyuncuyu bu kadar bekletmek oyunu bozar (Aşama 4.1).
   - JSON döndüren rollerde `max_output_tokens` sınırı var (.env `MAX_OUTPUT_*`); sınırda kesilen
     cevap geçersizdir ve kural 5 uygulanır.
   - Arayüz, durum motoru ve akış geliştirmesi `LLM_MODE=mock` ile yapılır. Gerçek çağrıyı
     yalnızca prompt denemesi, oyun testi ya da eval gerektirdiğinde yap.
   - Gerçek çağrı yapan bir komutu çalıştırmadan önce kaç çağrı yapacağını ve hangi
     modelin kotasını yiyeceğini söyle. 20'den fazlaysa onay iste.
   - Eval koşucusu önbellekli olmalı ve kaldığı yerden devam edebilmeli.
   - Döngü içinde kontrolsüz LLM çağrısı yapma (yeniden deneme sınırı koy).
8. **Testlerde LLM çağrısı yok.** `tests/` altındaki pytest'ler ağsız çalışır.
   LLM gerektiren her şey `eval/` altındadır.

## Çalışma şekli
- PLAN.md §10'daki aşamaları **tek tek** uygula. Başlamadan önce kısa plan yaz, bitince
  özetle, **onay bekle**, sonra commit at (mesaj: `Aşama N: ...`).
- PLAN.md ile çelişen ya da daha iyi bir fikir görürsen uygulamadan önce sor.
- Alperen bu sistemi hocaya savunacak (PLAN.md §13). Kritik kararları kod yorumlarında
  kısa ve öğretici biçimde açıkla. Özetlerde "ne" kadar "neden"i de yaz.
- Kod tanımlayıcıları İngilizce. Yorumlar, arayüz metinleri, promptlar ve belgeler Türkçe.
- Oyun dili Türkçe, dönem 1924: arayüz metinlerinde ve promptlarda anakronizmden kaçın.

## Komutlar (Aşama 1'den sonra güncel tut)
```bash
# Kurulum (Python 3.12.4 ile kuruldu): py -3.12 -m venv .venv && pip install -r requirements.txt
# PowerShell: .venv\Scripts\Activate.ps1   ·   Git Bash: source .venv/Scripts/activate
pytest -q                                          # ağsız; LLM çağrısı yok
python -m game.llm                                 # duman testi, LLM_MODE'a göre (varsayılan mock)
python -m game.llm --mode live                     # NPC_MODEL kotasından 1 istek
python -m game.llm --mode live --list-models       # model kimliklerini doğrula (kota yemez)
python -m game.llm --mode live --probe MODEL       # 4 özellik testi, MODEL kotasından 4 istek
python -m game.llm --quota                         # günlük sayaç (logs/quota.json)
python -m game.cli --mock --demo                   # Nikolas'la 3 tur, ağsız
python -m game.cli --live --demo                   # canlı: varsayılan v6.2'de ~9 çağrı (3 tur × niyet+NPC+hakem)
python -m game.cli --mock [--variant v5]           # etkileşimli sorgu (/yardim)
python -m tools.onizleme                           # docs/onizleme/: render edilmiş promptlar + token tahmini
streamlit run app.py                               # oyun arayüzü; LLM_MODE=mock ile ağsız
                                                   # Prompt Lab: kenar çubuğu > Geliştirici > Prompt Lab
                                                   # (PowerShell: $env:LLM_MODE="mock"; Git Bash: LLM_MODE=mock streamlit run app.py)
python -m eval.budget                              # eval çağrı bütçesi (set × model), ağsız
python -m eval.run_eval --suite sizinti --variant v5 --limit 5 [--plan] [--mode live --onay]   # 1) NPC cevapları (önbellekli)
python -m eval.judges --suite sizinti --variant v5 --limit 5 [--plan] [--mode live --onay]     # 2) hakemler + eval/results/
python -m eval.hakem_deneme --altin                # altın vakalarda karar ile beklenen etiket (ağsız; --uyum: 31B ile uyum)
python -m eval.hakem_deneme --plan                 # hakem denemesi, 23 karar; kararlar KAPALI_*.jsonl
python -m eval.judges --suite sizinti kilit_acma tutarlilik --variant v1 v2 v3 --mode live --onay --sure 8   # tam hakem, süre sınırlı
python -m eval.koruma_deneme --plan               # döngü 1: koruma hakemi v1 ile v2 aynı hazır cevaplarda (v6.1)
python -m eval.yardimci_deneme --plan             # döngü 3: Hüsnü v2 ile aday (saat soruları 5 tekrar); --surum v3 | v4, --adim cevap | hakem
python -m tools.etiket_dosyasi                     # kör etiket CSV'si (doldurulmadı; dolu dosyanın üzerine yazmaz)
python -m tools.ara_sonuc                          # v1–v6 ara sonucu + anlasmazliklar.csv (claude_karar: Claude okudu, insan kararı değil), ağsız
python -m tools.rapor_pdf                          # docs/rapor.md → docs/rapor.pdf (pandoc + Edge, ağsız); rapor değişince yenile
python -m eval.analyze [--klasor pilot]            # 3) CSV ve grafikler, ağsız (metrik tanımları: eval/datasets/README.md)
python -m eval.run_eval --pilot --plan             # pilot: 8 vaka × v1, v5
```

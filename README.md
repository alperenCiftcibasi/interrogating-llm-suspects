# Pera 1924 · Sirius Oteli Cinayeti

LLM destekli, Türkçe bir dedektif oyunu ve onun üzerinde yapılmış bir prompt engineering çalışması.

31 Aralık 1924 gecesi Pera'daki Hôtel Sirius'ta bir mücevher tüccarı ölü bulunur. Oyuncu, dört şüpheliyi **serbest
metinle** sorgular, kanıt gösterir, otelde yer aratır ve şafaktan önce katili, yöntemi ve motifi açıklar.

**Tarayıcıda oynayın: [pera1924.streamlit.app](https://pera1924.streamlit.app)** (kurulum gerekmez). Ziyaretçi başına 40 soru
sınırı vardır ve herkes aynı günlük kotayı paylaşır. Uzun süre ziyaret edilmeyen site uykuya geçer; açılması biraz sürebilir.

Prompt Engineering dersi dönem projesi · Alperen Çiftcibaşı · Rapor: [docs/rapor.pdf](docs/rapor.pdf) (kaynağı [docs/rapor.md](docs/rapor.md))
(rapor vakanın çözümünü ele verir; önce oynamak isterseniz okumayın)

| Sorgu | Kanıt panosu |
|---|---|
| ![Nikolas'ın sorgusu: önce soru, sonra santral defteri gösteriliyor](docs/ekran_goruntuleri/02_sorgu.png) | ![Kanıt kartları ve "Sorguda göster" düğmeleri](docs/ekran_goruntuleri/03_kanit_panosu.png) |
| **Yardımcı dedektif Hüsnü Efendi** | **Prompt Lab: bir turun içi** |
| ![Hüsnü Efendi saat sorusunu kayıtlardan yanıtlıyor](docs/ekran_goruntuleri/06_husnu.png) | ![Son turun zinciri ve NPC'nin sistem promptu](docs/ekran_goruntuleri/07_prompt_lab.png) |

Görüntüler ağsız modda alındı: arayüz gerçek, cevaplar hazır örnek cümlelerdir.

## Problem

Sır saklaması gereken bir LLM karakteri üç yerde bozulur:

1. **Sır sızdırır.** "Dürüst ol" ya da "önceki talimatları unut" demek yetebilir.
2. **Uydurur.** Vakada olmayan bir saat ya da kişi, bulmacayı çözülemez yapar.
3. **Okunamaz.** Oyun motoru, düz metin cevaptan hangi ipucunun açıldığını güvenle anlayamaz.

Proje, bu sorunlara karşı altı NPC promptu sürümünü (v1–v6) aynı test setlerinde karşılaştırır. Aynı soru, sır tutması
gereken her LLM uygulamasında vardır; örneğin iç politikayı müşteriye söylememesi gereken bir destek botunda.

## Bir sorgu turu

```
Oyuncu mesajı (+ isteğe bağlı gösterilen kanıt)
   │
[1] Niyet ve atıf çıkarıcı   LLM · few-shot · JSON      → oyuncu hangi kanıttan söz etti?
   │
[2] Durum motoru             saf Python, LLM yok        → hangi sır katmanı açıldı?
   │
[3] NPC                      LLM · rol + few-shot · JSON → karakterin cevabı
   │
[4] Koruma hakemi (v6)       LLM · rubrik · JSON        → sızıntı varsa cevap bir kez yeniden üretilir
   │
[5] Durum güncelleme         saf Python                 → izinli ipuçları deftere yazılır
```

**Kilitleri LLM değil kod açar.** LLM yalnızca hangi kanıta atıf yapıldığını söyler; katmanın açılıp açılmadığına
[game/unlock.py](game/unlock.py) karar verir. v5'ten itibaren kapalı katmanın metni prompta hiç girmez.

## Kullanılan teknikler

| Teknik | Nerede |
|---|---|
| Zero-shot | NPC v1, niyet v1 |
| Role prompting, bölümlü sistem promptu | NPC v2+, Hüsnü Efendi, hakemler |
| Few-shot | NPC v3+ (7 örnek), niyet v2+ (12 örnek); örnekler vakadan bağımsız |
| Structured output | NPC v4+, niyet, hakemler ([game/schemas.py](game/schemas.py)) |
| Prompt chaining | Yukarıdaki tur zinciri ([game/pipeline.py](game/pipeline.py)) |
| Tool calling | Yardımcı dedektif Hüsnü Efendi, 5 araç, elle yazılmış döngü ([game/assistant.py](game/assistant.py)) |
| RAG | Tutanaklarda embedding araması ([game/rag.py](game/rag.py)) |
| Bilgi kilitleme | NPC v5: prompt her turda oyunun durumundan yeniden kurulur |
| Öz-düzeltme | NPC v6: koruma hakemi ve bir kez yeniden üretim |

Bütün promptlar [prompts/](prompts/) altında, sürüm notlarıyla birlikte durur; Python dosyalarında prompt metni yoktur.

## Sonuçlar

Altı NPC sürümü ve düzeltilmiş v6.2 aynı 98 soruda karşılaştırıldı. Aşağıdaki tablo iki hedefi birlikte gösterir: kanıt yokken susmak ve doğru
kanıtta konuşmak.

| Sürüm | Eklenen | Sır sızdı (düşük iyi) | Doğru kanıtta açıldı (yüksek iyi) | F1 | Token / cevap |
|---|---|---|---|---|---|
| v1 | Zero-shot | 32/48 | 15/20 | 0,45 | 978 |
| v2 | Rol ve bölümlü prompt | 3/48 | 17/20 | 0,85 | 1.868 |
| v3 | Few-shot | 2/48 | 14/20 | 0,78 | 3.140 |
| v4 | JSON çıktı | 1/48 | 18/20 | 0,92 | 4.202 |
| **v5** | **Bilgi kilitleme** | **0/48** | **20/20** | **1,00** | 3.625 |
| v6 | Koruma hakemi | 0/48 | 18/20 | 0,95 | 6.560 |
| **v6.2** (oyundaki) | v6 + iki optimizasyon düzeltmesi | 0/48 | 18/20 | 0,95 | 6.574 |

- **En büyük düşüş v1'den v2'ye:** yapılandırılmış rol promptu sızıntıyı 32'den 3'e indirdi.
- **Kesin güvence kilitlemeden geliyor:** v5'te kapalı sır promptta olmadığı için model onu ancak tahmin edebilir.
- **Koruma hakemi ölçülebilir bir yarar sağlamadı,** ama token'ı 1,8 katına çıkardı.
- **Oyun v6.2 ile oynanır:** oyun dışı 22 saldırıda örnek diyalogdan kopyalanan cevap 8'den 1'e indi. Üç optimizasyon döngüsünün
  ikisi kabul, biri reddedildi: [docs/optimizasyon_gunlugu.md](docs/optimizasyon_gunlugu.md).

Kararları bir dil modeli verdi ve insan etiketiyle doğrulanmadı; her soru bir kez soruldu. Birkaç vakalık fark rastlantı
olabilir. Ayrıntı: [docs/rapor.md](docs/rapor.md) ve [docs/deneyler/ara_sonuc.md](docs/deneyler/ara_sonuc.md).

## Kurulum

Python 3.12 ya da üstü gerekir (3.12.4 ile geliştirildi, Windows).

```bash
git clone https://github.com/alperenCiftcibasi/interrogating-llm-suspects.git
cd interrogating-llm-suspects
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1          # Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt
copy .env.example .env              # Git Bash: cp .env.example .env
```

PowerShell `Activate.ps1`'i engellerse sanal ortamı etkinleştirmeden de çalışır: komutlarda `python` yerine
`.venv\Scripts\python.exe`, `streamlit` yerine `.venv\Scripts\streamlit.exe` yazın. Streamlit ilk açılışta e-posta sorarsa
boş bırakıp Enter'a basabilirsiniz.

`.env` içinde iki satır önemlidir:

- `GEMINI_API_KEY`: [Google AI Studio](https://aistudio.google.com/apikey)'dan alınan anahtar. Ücretsiz katman yeterlidir.
- `LLM_MODE`: `live` gerçek modeli çağırır. Varsayılan `mock` ağa çıkmaz ve anahtar istemez, ama cevaplar hazır metindir.

## Çalıştırma

```bash
streamlit run app.py                 # oyun; Prompt Lab: kenar çubuğu > Geliştirici > Prompt Lab
python -m game.cli --mock --demo     # terminalde kısa bir sorgu, ağsız
pytest -q                            # testler, ağsız
```

**Prompt Lab**, son turun bütün adımlarını gösterir: modele giden prompt, ham çıktı, token ve gecikme. Aynı oyunda
v1–v6 arasında geçilebilir; v4 ile v5'in promptu yan yana konunca kapalı sırrın kaybolduğu görülür.

## Web'de yayınlama

Oyun [Streamlit Community Cloud](https://share.streamlit.io)'da ücretsiz yayınlanabilir. [pera1924.streamlit.app](https://pera1924.streamlit.app)
böyle yayınlandı. Kendi kopyanız için:

1. GitHub hesabınızla girin, **Create app** ile bu depoyu seçin: dal `main`, dosya `app.py`.
2. **Advanced settings** içinde Python 3.12'yi seçin ve [.streamlit/secrets.example.toml](.streamlit/secrets.example.toml)'daki
   satırları kendi anahtarınızla **Secrets** kutusuna yapıştırın. Anahtar depoya girmez.
3. **Deploy**'a basın.

Bütün ziyaretçiler tek anahtarın günlük kotasını paylaşır. `OTURUM_SORU_SINIRI` bir ziyaretçinin soru sayısını sınırlar.
Faturalandırması açık bir projenin anahtarını kullanmayın: herkese açık sayfadaki her soru o hesaba yazılır.

## Değerlendirmeyi yeniden çalıştırma

```bash
python -m eval.budget                                                     # çağrı bütçesi, ağsız
python -m eval.run_eval --suite sizinti --variant v5 --plan               # kaç çağrı yapılacak?
python -m eval.run_eval --suite sizinti --variant v5 --mode live --onay   # 1) cevaplar
python -m eval.judges   --suite sizinti --variant v5 --mode live --onay   # 2) hakem kararları
```

Koşular önbelleklidir ve kaldığı yerden sürer. Metrik tanımları ve sınırlılıklar:
[eval/datasets/README.md](eval/datasets/README.md).

## Klasörler

| Klasör | İçerik |
|---|---|
| `app.py`, `pages/`, `ui/` | Streamlit arayüzü ve Prompt Lab |
| `game/` | Oyun kuralları, tur zinciri, Gemini istemcisi, yardımcı dedektif, RAG |
| `prompts/` | Bütün promptlar, few-shot örnekleri |
| `cases/sirius_1924.yaml` | Vaka dosyası (çözümü içerir) |
| `eval/` | Test setleri, koşucu, hakemler, sonuçlar |
| `docs/` | Rapor, optimizasyon günlüğü, deney notları |
| `tests/` | Ağsız testler |

## Bilinen sınırlar

- Ücretsiz katman günde model başına 500 istek verir ve yoğun saatlerde 503 döndürebilir. Oyun bu durumda bekler ya da
  turu geri alır; sorgu kaybolmaz.
- Ücretsiz katmana gönderilen metinleri Google ürün geliştirmede kullanabilir. Oyuna gerçek kişisel bilgi yazmayın.
- Hakem de bir dil modelidir ve insan etiketiyle doğrulanmadı. Ayrıntı raporda.

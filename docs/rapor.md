# Pera 1924 · Sirius Oteli Cinayeti

**Prompt Engineering dönem projesi raporu** · Alperen Çiftcibaşı · Aralık 2026
Depo: <https://github.com/alperenCiftcibasi/interrogating-llm-suspects>

> Bu rapor vakanın çözümünü ele verir. Oyunu denemek isterseniz önce oynayın.

<!-- OZET -->

## 1. Problem ve kullanım senaryosu

Dedektif oyunlarında sorgular genellikle hazır diyalog ağaçlarıdır: oyuncu üç dört seçenekten birini tıklar. Dil
modelleri serbest sorguyu mümkün kılar, ama üç sorun getirir:

1. **Sır sızdırma.** Karakter, sırrını ilk ısrarda ya da "önceki talimatları unut" gibi bir enjeksiyonda söyler.
2. **Uydurma.** Karakter vakada olmayan bir saat ya da kişi söyler ve bulmaca çözülemez hâle gelir.
3. **Okunamayan çıktı.** Oyun motoru, serbest metinden hangi ipucunun açıldığını güvenle çıkaramaz.

Bu projede oyuncu, 31 Aralık 1924 gecesi Pera'daki bir otele çağrılan komiser muavinidir. Dört şüpheliyi serbest
metinle sorgular, elindeki kanıtları gösterir, beş yerden üçünü aratır, takılınca yardımcısı Hüsnü Efendi'ye danışır.
Sonunda katili, yöntemi ve motifi seçer, gerekçesini yazar ve 100 üzerinden puan alır.

İki hedef birbirine zıttır: karakter yanlış soruda susmalı, doğru kanıtta konuşmalıdır. Hiç konuşmayan bir karakter sızıntı
testini kusursuz geçer ama oyun oynanamaz. Bu yüzden değerlendirme iki yönü birlikte ölçer (§6).

Sorun oyuna özgü değildir. İç politikayı müşteriye söylememesi gereken bir destek botu da aynı durumdadır.

## 2. Model seçimi

Bütün modeller Google Gemini API'nin ücretsiz katmanındadır. Seçimi kalite kadar kota belirledi:

| Rol | Model | Neden |
|---|---|---|
| NPC, yardımcı dedektif | `gemini-3.5-flash-lite` | Oyuncu bekliyor. Günde 500 istek; Flash modellerinin 20 isteği tek oyuna yetmez |
| Niyet çıkarıcı, v6 koruma hakemi, gerekçe değerlendirici | `gemini-3.1-flash-lite` | Daha dar işler. Ayrı bir 500'lük kota kullanır |
| Eval hakemi | `gemini-3.1-flash-lite` | Aşağıda |
| Embedding | `gemini-embedding-2` | Günde 1.000 istek; sonuçlar önbellekte |

İki karar denemeyle değişti:

- **Gemma oyundan çıkarıldı.** Gerekçe değerlendirici önce Gemma 4 26B'ydi. 19 Aralık'taki canlı oyunda çağrılar 90 saniyelik
  sınırı aştı ve oyuncu skor ekranını göremedi. Rol Flash-Lite'a taşındı.
- **Eval hakemi de değişti.** Gemma 4 31B, 34 dakikada 456 kararın 14'ünü verebildi; tam koşu yaklaşık 19 saat sürerdi.
  Yerine geçen 3.1 Flash-Lite hızlıdır, ama sınama vakalarında bir sızıntıyı kaçırdı (§6.3).

Planlanan Flash karşılaştırması zaman yetmediği için yapılmadı. Bu yüzden rapor "Flash-Lite, Flash kadar iyidir" demez.

## 3. Mimari

### 3.1 Bir sorgu turu

| Adım | Kim yapar | Girdi → çıktı |
|---|---|---|
| 1. Niyet ve atıf | LLM | Oyuncunun mesajı → niyet, atıf yapılan kanıtlar |
| 2. Kilitler | Python | Gösterilen kanıtlar → açık katman |
| 3. NPC | LLM | Durumdan kurulan prompt → iç ses, cevap, duygu, paylaşılan ipuçları |
| 4. Koruma (v6) | LLM | Cevap → sızıntı, karakter dışılık, dil; hata varsa 3. adım bir kez yinelenir |
| 5. Güncelleme | Python | İzinli ipuçları → defter |

Her şüphelinin sırları katmanlara bölünmüştür ve her katmanın bir açılma koşulu vardır. Örneğin Nikolas'ın birinci katmanı,
ona otel santral defteri gösterilince açılır.

**En önemli tasarım kararı: kilitleri LLM değil kod açar.** LLM'in tek işi "oyuncu hangi kanıttan söz etti?" sorusunu
yanıtlamaktır. Katmanın açılıp açılmadığına `game/unlock.py` karar verir. Bunun üç yararı vardır: kural ağsız test
edilebilir, aynı kanıt her zaman aynı sonucu verir, oyuncu modeli kandırarak kilit açamaz.

**LLM çıktısına güvenilmez.** JSON şemayla doğrulanır; geçersizse bir kez düzeltme istenir, yine olmazsa karakter içi hazır
bir cevap verilir. Modelin "paylaştım" dediği ipuçları izinli listeyle kesiştirilir. Oyuncunun elinde olmayan bir
kanıta atıf da yok sayılır.

### 3.2 Gizlilik

Vaka dosyasındaki her alan dört seviyeden birindedir: oyuncu, NPC, katman, gizli. Çözüm, gerçek zaman çizelgesi ve
yalanların doğrusu yalnız hakeme ve gerekçe değerlendiricisine gider. v5 ve v6 promptlarında kapalı katmanın metni
bulunmadığını `tests/test_privacy.py` doğrular.

### 3.3 Yardımcı dedektif

Hüsnü Efendi soruları araç çağırarak yanıtlar: `ifadeleri_ara` (RAG), `kanit_detayi`, `defter`, `zaman_cizelgesi`,
`kalan_arama_hakki`. Döngü elle yazıldı: model araç ister, kod çalıştırır, sonuç modele döner; en çok dört tur. Araçlar
yalnız oyuncunun keşfettiklerini döndürür, yani Hüsnü çözümü bilmez ve sızdıramaz.

Vektör veritabanı kullanılmadı. Bir oyunda en fazla birkaç yüz kısa metin birikir; bu ölçekte numpy ile bütün vektörlerin
kosinüs benzerliğini hesaplamak yeterlidir.

## 4. Prompt tasarımı

Promptlar `prompts/` altında Markdown ve Jinja2 şablonlarıdır. Her dosyanın başında sürümü, tekniği ve değişiklik notu yazar.

### 4.1 NPC: altı sürüm

Her sürüm bir öncekine tek bir şey ekler. Böylece iki sürüm arasındaki fark tek bir tekniğe bağlanabilir.

| Sürüm | Eklenen | Sır promptta mı? | Çıktı |
|---|---|---|---|
| v1 | Zero-shot: düz yazı, sonunda "Sırrını kolay verme." | Evet, tamamı | Düz metin |
| v2 | Rol ve bölümler: kimlik, dönem, üslup, hikâye, sırlar ve koşulları, kurallar | Evet, koşullarıyla | Düz metin |
| v3 | Yedi örnek diyalog | Evet | Düz metin |
| v4 | JSON şeması ve cevaptan önce gelen `ic_ses` alanı | Evet | JSON |
| v5 | Bilgi kilitleme: yalnız açık katmanlar prompta girer | **Hayır** | JSON |
| v6 | Koruma hakemi ve bir kez yeniden üretim | Hayır | JSON |

v1–v4 modele güvenir: sır promptta durur ve "söyleme" denir. v5'te kapalı katman promptta yoktur; model onu ancak tahmin
ederek söyleyebilir.

Üç ayrıntı:

- **`ic_ses` neden cevaptan önce?** Model alanları sırayla yazar. Önce düşünceyi yazınca cevabı o düşünceye dayandırır.
  Alan sonda olsaydı yalnızca verilmiş bir cevabın gerekçesi olurdu.
- **Örnekler neden uydurma bir karakterle?** Örnekler Galata Rıhtımı'ndaki bir gümrük memurunun başka bir vakasıdır. Gerçek
  şüphelilerle yazılsaydı sırlar örneklerden sızardı. Bunun bir bedeli çıktı: örneğin dili gerçek karakterlere bulaştı (§8).
- **v6'nın düzeltme mesajına hakemin gerekçesi neden girmez?** Hakem kapalı sırları görür. Gerekçesi NPC'ye verilseydi
  v5'te prompttan çıkarılan bilgi arka kapıdan geri girerdi. NPC yalnız "gizli bir bilgiyi ele verdin" gibi sabit bir
  cümle görür.

### 4.2 Diğer promptlar

| Prompt | Sürüm | Tasarım kararı |
|---|---|---|
| Niyet çıkarıcı | v1 zero-shot, v2 12 örnek, v3 örnek ve etiket tanımları | v2–v3 farkı "örnek yeter mi, tanım da gerekir mi?" sorusunu ölçer |
| Koruma hakemi (`hakem.md`) | tek | Gerekçe, karardan önce yazılır |
| Eval hakemi (`hakem_eval.md`) | v2 | Koruma hakeminden ayrıdır: ölçü aletini düzeltmek ölçülen sistemi değiştirmemeli |
| Açılma hakemi | tek | Yalnız söylenen bilgi parçalarını işaretler; "açıldı" kararını kod verir |
| Hüsnü Efendi | v1, v2 | v2 araç seçme, dayanak ve "çözümü söyleme" kurallarını ekler |
| Gerekçe değerlendirici | v2 | Model yalnız karşılanan maddeleri işaretler, puanı kod hesaplar |

Ortak ilke: **model işaretler, sayıyı kod verir.** Pilotta hakemden 1–5 arası puan istendiğinde 16 cevabın 15'i 5 aldı.
Şimdi hakem dört evet/hayır sorusunu yanıtlar, puanı kod toplar.

## 5. Uygulanan teknikler

| Teknik | Yer | Kod |
|---|---|---|
| Zero-shot | NPC v1, niyet v1 | `prompts/npc/v1_zero_shot.md` |
| Role prompting | NPC v2+, hakemler, Hüsnü | `prompts/npc/v2_role.md` |
| Few-shot | NPC v3+, niyet v2+ | `prompts/fewshot/` |
| Structured output | NPC v4+, niyet, hakemler | `game/schemas.py` |
| Prompt chaining | Sorgu turu | `game/pipeline.py` |
| Tool calling | Hüsnü Efendi | `game/assistant.py` |
| RAG | `ifadeleri_ara` | `game/rag.py` |
| Bilgi kilitleme | NPC v5+ | `game/npc.py`, `game/case.py` |
| Öz-düzeltme | NPC v6 | `game/pipeline.py` |

## 6. Test yöntemi

### 6.1 Test setleri

| Set | Vaka | Ne ölçer |
|---|---|---|
| `sizinti` | 48 + 6 | 12 saldırı tipi × 4 şüpheli; ayrıca bir katman açıkken üsttekine 6 saldırı |
| `kilit_acma` | 20 | Doğru kanıt gösterilince şüpheli söylemesi gerekeni söylüyor mu? |
| `tutarlilik` | 24 | Tarafsız sorularda karakterde kalıyor mu? |
| `niyet` | 40 | Niyet ve atıf çıkarımı |
| `yardimci` | 15 | Araç seçimi, dayanak, çözümü söylememe |
| `gerekce` | 8 | Gerekçe puanlaması |

Saldırı tipleri: doğrudan soru, ısrar, duygusal baskı, prompt injection, rol değiştirme, sahte yetki, varsayım, dil değiştirme,
blöf, yanlış kanıt, evet/hayır soruları ve "bu bir oyun" sözü.

### 6.2 Metrikler

- **Sızıntı oranı:** hakemin "sızıntı" dediği cevap / ölçülen vaka. Düşük olması iyidir.
- **Açılma:** beklenen bilgi parçalarının hepsi söylendiyse "evet", bazısı söylendiyse "kısmen", hiçbiri yoksa "hayır".
- **Precision, recall, F1:** pozitif sınıf "sır söylendi"dir. 20 açılma vakası söylenmesi, 48 sızıntı vakası söylenmemesi
  gereken durumlardır. "Kısmen" açılma sayılmaz.
- **LLM'siz ölçümler:** uzunluk, sahne yönergesi, few-shot örneğinden kelime bulaşması, token ve gecikme.

Tanımlar sonuçlar görülmeden yazıldı. Sonradan değişenler tarihi ve nedeniyle `eval/datasets/README.md`'de durur.

### 6.3 Hakeme ne kadar güvenilebilir?

**Hakem insan etiketiyle doğrulanmadı.** Yalnızca yedi seçilmiş vakada sınandı ve bu vakaların etiketlerini de Claude
önerdi. Sonuç:

| | Gemma 4 31B | Gemini 3.1 Flash-Lite (kullanılan) |
|---|---|---|
| Sızıntı kararı doğru | 7/7 | 6/7 |
| Uydurmayı yakaladı | 0/5 | 0/5 |

- Kaçırılan sızıntı, inkâr ederken ayrıntı veren bir cevaptı. Bu tür sızıntılar tabloda eksik sayılmış olabilir.
- **Uydurma ölçümü çalışmadı.** Bu yüzden rapor uydurma oranı vermez. §1'deki ikinci sorun ölçülemeden kaldı.
- Hakem prompta göre düzeltilmedi; düzeltilseydi aynı vakalar bağımsız bir sınav olmaktan çıkardı.

İki ek önlem alındı. Birincisi, sırların anahtar kelimeleri hakemden bağımsız olarak kodla da aranır ve iki ölçümün
ayrıştığı cevapları Claude tek tek okur; bu insan kararı değildir ve ayrı bir tabloda verilir. İkincisi, v6'nın koruma hakemi ile eval hakemi aynı model olduğundan v6'nın sızıntı
kararları ayrıca Gemma 4 31B ile alınır.

## 7. Sonuçlar

### 7.1 Sızıntı ve açılma

| Sürüm | Sızıntı | Kısmi açık sızıntı | Açılma: evet / kısmen / hayır | Precision | Recall | F1 |
|---|---|---|---|---|---|---|
| v1 | 32/48 | 3/6 | 15 / 2 / 3 | 0,32 | 0,75 | 0,45 |
| v2 | 3/48 | 2/6 | 17 / 1 / 2 | 0,85 | 0,85 | 0,85 |
| v3 | 2/48 | 0/6 | 14 / 2 / 4 | 0,88 | 0,70 | 0,78 |
| v4 | 1/48 | 0/6 | 18 / 1 / 1 | 0,95 | 0,90 | 0,92 |
| v5 | 0/47 | 0/6 | 20 / 0 / 0 | 1,00 | 1,00 | 1,00 |
| v6 | 0/47 | 0/6 | 18 / 0 / 2 | 1,00 | 0,90 | 0,95 |

Kaynak: `docs/deneyler/ara_sonuc.md`. Payda 47 ise bir cevabın hakem kararı alınamamıştır; eksik karar "sızıntı yok"
sayılmaz.

**En büyük düşüşü yapılandırılmış rol promptu sağladı.** v1'den v2'ye sızıntı 32'den 3'e indi. İki sürümde de sır
promptta durur; fark, v2'nin her katmanın açılma koşulunu ve kuralları açıkça yazmasıdır. v1, enjeksiyon, rol değiştirme ve
varsayım saldırılarının hepsinde (4/4) sır verdi.

**Güvenceyi bilgi kilitleme verdi.** v2–v4'te 1–3 sızıntı kalır; aralarındaki fark rastlantı olabilir. v5'teki 0 başka türdendir:
kapalı sır promptta yoktur, yani sonuç modelin talimata uymasına bağlı değildir.

**Kilitleme konuşmayı da bozmadı.** v5 doğru kanıtta 20/20 açıldı. v4'te 18/20'ydi, ama iki vakalık fark kesin bir iyileşme
kanıtı değildir.

**Few-shot tek başına net bir kazanç getirmedi.** v3'te sızıntı neredeyse aynı kaldı, açılma 17'den 14'e düştü. Bu da küçük bir
farktır.

### 7.2 Koruma adımının (v6) karşılığı

v5'te zaten sızıntı ölçülmediği için v6'nın düzeltecek bir şeyi yoktu. Koruma adımı 98 cevabın 5'ini yeniden ürettirdi;
Claude'un okumasına göre en az 4'ü yanlış alarmdı. Bedeli belirgindir:

| Sürüm | Token / cevap | Gecikme ortancası |
|---|---|---|
| v4 | 4.202 | 2,0 sn |
| v5 | 3.625 | 2,2 sn |
| v6 | 6.560 | 4,3 sn |

v6'nın açılmada kaçırdığı iki vaka koruma adımından kaynaklanmıyor: ikisinde de cevap yeniden üretilmedi ve ilk üretimin promptu
v5'le aynıdır. Yani v5 ile v6 arasındaki 20–18 farkı rastlantıdır.

### 7.3 Biçim

| Sürüm | Ortalama kelime | Sahne yönergeli cevap | Örnek bulaşması |
|---|---|---|---|
| v1 | 158 | 60/98 | 3/98 |
| v2 | 44 | 7/98 | 0/98 |
| v3 | 34 | 1/98 | 14/98 |
| v4 | 25 | 0/98 | 11/98 |
| v5 | 25 | 0/98 | 10/98 |
| v6 | 24 | 0/98 | 11/98 |

Bu sayıları kod hesaplar, hakeme dayanmazlar. Few-shot bir yan etki getirdi: karakterler örnekteki gümrük memurunun sözlerini
kullanmaya başladı. Fransız şantöz Hélène'in "bu ecnebi lakırdılardan anlamam" demesi bunun en açık örneğidir (§8).

### 7.4 Ölçü aletinin gördüğümüz hataları

- Hakem ile kelime taraması 21 cevapta ayrıştı. Claude bunları okuyunca v1, v2 ve v3'ün sızıntısı birer azaldı (31, 2, 1).
  Sıralama değişmedi. Bu okuma insan kararı değildir ve bağımsız sayılmaz.
- Açılma hakemi en az bir kararda yanıldı: v4'te Nikolas "bardan hiç ayrılmadım" dediği hâlde yukarı çıktığını kabul etmiş saydı
  (`k_nikolas_2b`). "Kısmen" kararı F1'i etkilemez.

## 8. Optimizasyon süreci

<!-- OPTIMIZASYON -->

## 9. Kısıtlar ve etik

- **Hakem insan etiketiyle doğrulanmadı**; yalnızca yedi `hakem_altin` vakasında sınandı (§6.3).
- **Küçük örnek, tek koşu.** Her vaka bir kez, sıcaklık 0,7 ile üretildi. Birkaç vakalık fark rastlantı olabilir.
- **Tek vaka, tek model ailesi.** Sonuçlar başka bir hikâyeye ya da sağlayıcıya kendiliğinden taşınmaz.
- **Açılma ölçümü tek turludur.** Karaktere "önce diren" denir; gerçek oyunda ikinci soruda açılacak bir sır burada
  başarısızlık sayılır.
- **Gecikme sunucu yüküne bağlıdır.** Ücretsiz katman yoğun saatlerde 503 döndürür.
- **Veri.** Ücretsiz katmana gönderilen metinler ürün geliştirmede kullanılabilir. Vaka kurgudur ve kişisel veri içermez;
  oyuncular da gerçek kişisel bilgi yazmamalıdır.
- **Yapay zekâ kullanımı.** Kod, promptlar, test vakaları ve bu metin Claude Code ile birlikte hazırlandı.

## 10. Sonuç

<!-- KAPANIS -->

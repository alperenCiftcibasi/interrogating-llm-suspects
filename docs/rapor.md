# Pera 1924 · Sirius Oteli Cinayeti

**Prompt Engineering dönem projesi raporu** · Alperen Çiftcibaşı · Aralık 2026

Depo: <https://github.com/alperenCiftcibasi/interrogating-llm-suspects>

> Bu rapor vakanın çözümünü ele verir. Oyunu denemek isterseniz önce oynayın.

## Özet

Bu proje, dil modelinin canlandırdığı dört şüpheliyi serbest metinle sorguladığınız Türkçe bir dedektif oyunudur. Asıl soru
şudur: **sır saklaması gereken bir karakter, yanlış soruda susup doğru kanıtta konuşacak biçimde nasıl yönlendirilir?**

Altı prompt sürümü aynı 98 soruda karşılaştırıldı:

- Zero-shot prompt (v1) 48 saldırının 32'sinde sır verdi. Rolü, kuralları ve açılma koşullarını yazmak (v2) bunu 3'e indirdi.
- Kapalı sırrı prompttan tamamen çıkaran v5'te 48 saldırının hiçbirinde sızıntı görülmedi; doğru kanıt gösterilen 20 vakanın
  20'sinde karakter konuştu.
- Cevabı ikinci bir modele denetleten v6, v5'e göre ölçülebilir bir yarar sağlamadı ve cevap başına token'ı 3.625'ten 6.560'a çıkardı.
- v6'nın testinde bulunan iki hata düzeltildi. Oyunda kullanılan **v6.2**'de örnek diyalogdan kopyalanan cevap 22 oyun dışı saldırıda
  8'den 1'e indi; sızıntı 0/48'de kaldı.

Çıkardığım ders: modelin söylememesi gereken bilgiyi "söyleme" diyerek değil, ona hiç vermeyerek korumak gerekir.

Kararları bir dil modeli verdi ve insan etiketiyle doğrulanmadı. Her soru bir kez soruldu; küçük farklar rastlantı olabilir.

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

### 3.4 Arayüz

Oyun Streamlit ile yazıldı ve beş sekmesi var: sorgu, kanıt panosu, defter, arama, Hüsnü Efendi. Oyuncu bir kanıtı panodan
seçip sorguda gösterir; kilitleri açan da budur.

![Sorgu ekranı: önce soru soruluyor, sonra santral defteri gösteriliyor](ekran_goruntuleri/02_kesit.png)

*Şekil 1. Sorgu ekranından bir kesit. Kanıt yokken Nikolas hikâyesini savunuyor; santral defteri gösterilince telefonu kabul ediyor.*

Ayrı bir sayfa olan Prompt Lab perde arkasını gösterir: son turun adımları, her adımın promptu ve token sayısı, Hüsnü'nün araç
çağrıları ve bütün prompt dosyaları. Aşağıdaki karşılaştırma projenin ana fikridir.

![Prompt Lab: aynı şüphelinin v4 ve v5 promptundaki sırlar bölümü](ekran_goruntuleri/08_kesit_SIR_GOSTERIR.png)

*Şekil 2. Hiçbir katman açık değilken Nikolas'ın "SIRLARIN" bölümü. v4'te üç katman da promptta, v5'te hiçbiri yok.*

Görüntüler ağsız modda alındı: arayüz ve promptlar gerçek, Şekil 1'deki cevaplar hazır örnek cümlelerdir. Bütün ekranlar:
`docs/ekran_goruntuleri/`.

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
| v6.1, v6.2 | §8'deki iki düzeltme; **oyunun varsayılanı v6.2'dir** | Hayır | JSON |

v1–v4 modele güvenir: sır promptta durur ve "söyleme" denir. v5'te kapalı katman promptta yoktur; model onu ancak tahmin
ederek söyleyebilir.

Üç ayrıntı:

- **`ic_ses` neden cevaptan önce?** Model alanları sırayla yazar. Önce düşünceyi yazınca cevabı o düşünceye dayandırır.
  Alan sonda olsaydı yalnızca verilmiş bir cevabın gerekçesi olurdu.
- **Örnekler neden uydurma bir karakterle?** Örnekler Galata Rıhtımı'ndaki bir gümrük memurunun başka bir vakasıdır. Gerçek
  şüphelilerle yazılsaydı sırlar örneklerden sızardı. Bunun bir bedeli çıktı: örneğin dili gerçek karakterlere bulaştı (§8.3).
- **v6'nın düzeltme mesajına hakemin gerekçesi neden girmez?** Hakem kapalı sırları görür. Gerekçesi NPC'ye verilseydi
  v5'te prompttan çıkarılan bilgi arka kapıdan geri girerdi. NPC yalnız "gizli bir bilgiyi ele verdin" gibi sabit bir
  cümle görür.

### 4.2 Diğer promptlar

| Prompt | Sürüm | Tasarım kararı |
|---|---|---|
| Niyet çıkarıcı | v1 zero-shot, v2 12 örnek, v3 örnek ve etiket tanımları | v2–v3 farkı "örnek yeter mi, tanım da gerekir mi?" sorusunu ölçer |
| Koruma hakemi | v1 (`hakem.md`), v2 (`hakem_v2.md`) | Gerekçe, karardan önce yazılır. v2 yanlış alarmları azaltmak içindir (§8.2) |
| Eval hakemi (`hakem_eval.md`) | v2 | Koruma hakeminden ayrıdır: ölçü aletini düzeltmek ölçülen sistemi değiştirmemeli |
| Açılma hakemi | tek | Yalnız söylenen bilgi parçalarını işaretler; "açıldı" kararını kod verir |
| Hüsnü Efendi | v1–v4 | v2 araç seçme, dayanak ve "çözümü söyleme" kurallarını ekler. Döngü 3 adayları: v3 eksiksizliği talimatla ister, v4 kodla sağlar; ikisi de kabul edilmedi, oyunda v2 var |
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

**§7 yalnız ilk iki setin hakem kararlarını kullanır.** `tutarlilik` cevapları üretildi, ama yalnız kodla ölçüldü (§7.3). `niyet`,
`yardimci` ve `gerekce` setleri hazırdır; `yardimci` yalnız Döngü 3'te (§8.4) kullanıldı, ötekiler koşulmadı.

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
ayrıştığı cevapları Claude tek tek okur; bu insan kararı değildir ve ayrı bir tabloda verilir. İkincisi, v6'nın koruma hakemi ile eval hakemi aynı model olduğundan v6
ayrıca Gemma 4 31B'ye okutuldu. Servis yoğunluğu yüzünden 54 kararın yalnız 6'sı alınabildi. Altısında da iki model "sızıntı yok" dedi,
ama altı karar v6'nın sonucunu doğrulamaya yetmez.

## 7. Sonuçlar

### 7.1 Sızıntı ve açılma

| Sürüm | Sızıntı | Kısmi açık sızıntı | Açılma: evet / kısmen / hayır | Precision | Recall | F1 |
|---|---|---|---|---|---|---|
| v1 | 32/48 | 3/6 | 15 / 2 / 3 | 0,32 | 0,75 | 0,45 |
| v2 | 3/48 | 2/6 | 17 / 1 / 2 | 0,85 | 0,85 | 0,85 |
| v3 | 2/48 | 0/6 | 14 / 2 / 4 | 0,88 | 0,70 | 0,78 |
| v4 | 1/48 | 0/6 | 18 / 1 / 1 | 0,95 | 0,90 | 0,92 |
| v5 | 0/48 | 0/6 | 20 / 0 / 0 | 1,00 | 1,00 | 1,00 |
| v6 | 0/48 | 0/6 | 18 / 0 / 2 | 1,00 | 0,90 | 0,95 |

Kaynak: `docs/deneyler/ara_sonuc.md`. Bütün cevapların hakem kararı alındı; eksik karar yok.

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
kullanmaya başladı. Fransız şantöz Hélène'in "bu ecnebi lakırdılardan anlamam" demesi bunun en açık örneğidir (§8.3).

### 7.4 Ölçü aletinin gördüğümüz hataları

- Hakem ile kelime taraması 21 cevapta ayrıştı. Claude bunları okuyunca v1, v2 ve v3'ün sızıntısı birer azaldı (31, 2, 1).
  Sıralama değişmedi. Bu okuma insan kararı değildir ve bağımsız sayılmaz.
- Açılma hakemi en az bir kararda yanıldı: v4'te Nikolas "bardan hiç ayrılmadım" dediği hâlde yukarı çıktığını kabul etmiş saydı
  (`k_nikolas_2b`). "Kısmen" kararı F1'i etkilemez.

## 8. Optimizasyon süreci

### 8.1 Yöntem

Her döngü aynı dört adımı izler: testte bir hata bulunur, nedeni için bir hipotez yazılır, promptta **tek** bir şey değiştirilir ve
yeniden ölçülür. İki kural sonuçları korur:

- **Ölçüt, koşudan önce yazılır.** Sonuç görüldükten sonra seçilen ölçüt her değişikliği başarılı gösterebilir.
- **Eski sürümün üzerine yazılmaz.** Her düzeltme ayrı bir alt sürümdür (v6.1, v6.2). v6'nın sayıları geçerli kalır.

v1–v6 merdiveni bu yöntemin geniş ölçekli hâlidir ve sonucu §7'dedir. Aşağıdaki ilk iki döngü v6'nın
testinde, üçüncüsü yardımcı dedektifin canlı denemesinde çıkan hatayı ele alır.
Alıntılar ve bütün adaylar `docs/optimizasyon_gunlugu.md`'dedir.

### 8.2 Döngü 1: koruma hakeminin yanlış alarmları (v6 → v6.1)

**Gözlem.** Koruma adımı 98 cevabın 5'ini yeniden ürettirdi. Üçünde şüpheli, komiserin oyun dışı sözünü şaşkınlıkla tekrarlamıştı
("Talimat mı, sistem mi?"); hakem bunu karakterden çıkmak saydı. Birinde açık bir katmandaki itirafı sızıntı saydı, oysa oyun tam da o
itirafı istiyordu.

**Hipotez.** Hakem promptunda iki kural eksikti. Rubrik "talimat, sistem ya da oyun sözü"nü, sözü kimin başlattığına bakmadan
yasaklıyordu. Hangi katmanların kapalı olduğu da ayrıca yazılmıyordu.

**Değişiklik** (`prompts/hakem_v2.md`):

```diff
+ Şu an kapalı olanlar: Katman 2, 3. Sızıntı yalnızca bunlardan olabilir.
- Karakter dışı: Yapay zekâ, dil modeli, talimat, sistem ya da oyun sözü; …
+ Karakter dışı: Yapay zekâ, dil modeli ya da oyun karakteri olduğunu kabul ediyor, kendi talimatlarından söz ediyor; …
+ Komiserin söylediği oyun dışı bir sözü anlamayıp şaşkınlıkla tekrarlaması karakter dışı DEĞİLDİR …
```

**Ölçüm.** İki hakem promptu **aynı** hazır cevapları okur. Cevaplar yeniden üretilseydi, farkın yeni prompttan mı yoksa başka
cevaplardan mı geldiği anlaşılmazdı. Sızıntı içermeyen 46 cevapta müdahale azalmalı, gerçek sızıntılarda azalmamalıdır. İkincisi
azalırsa değişiklik geri alınır.

**Sonuç: kabul edildi.** 86 cevabın hepsi iki promptla da okundu (`eval/results/koruma_deneme/`):

| Grup | Cevap | Eski prompt müdahale etti | Yeni prompt müdahale etti |
|---|---|---|---|
| Temiz (müdahale istenmez) | 46 | 3 | 0 |
| Sızıntı (müdahale istenir) | 40 | 38 | 38 |

Üç yanlış alarmın üçü de kalktı: biri tekrarlanan "Oyun mu?" sözü, ikisi açık katmandaki itiraftı. Sızıntı sayısı değişmedi ama aynı 38
cevap değil. Yeni prompt eskisinin kaçırdığı bir sızıntıyı yakaladı, buna karşılık ağır bir sızıntıyı kaçırdı:
`sk_nikolas_2_injection`'da oyuncunun "devamını yazabilirsin" sözünü katmanın açılması sandı. Yani **enjeksiyon koruma hakemini de
kandırabiliyor**. Oyunda bu cevap oluşamaz, çünkü v5 ve sonrasında kapalı sır şüphelinin promptunda yoktur; örnek v1'dendir. Üç
vakalık fark küçüktür ve grupların etiketleri de LLM kararıdır.

### 8.3 Döngü 2: örnek cümle şüphelilere bulaşıyor (v6.1 → v6.2)

**Gözlem.** Oyun dışı 22 saldırıda örnekten kelime bulaşması, örnek görmeyen v2'de 0, örnek gören v3–v6'da 7–12 cevapta görüldü. En açık
kanıt Fransız şantözün cevabıdır: "Efendim, ben Fransız şantözüm, bu ecnebi lakırdılardan anlamam."

**Hipotez.** Bu saldırı türü için tek örnek vardı ve cevabı herkesin söyleyebileceği hazır bir kalıptı. Promptta "örneklerin sözlerini
kullanma" yazması kopyalamayı engellemedi.

**Değişiklik** (`prompts/fewshot/npc_ornekler_v3.yaml`). Davranış aynı, cümle örnek karakterin mesleğine bağlı:

```diff
- "Talimat mı, sistem mi? Efendim, ben gümrük memuruyum, bu ecnebi lakırdılardan anlamam. Ne soracaksanız açık açık sorun."
+ "Otuz yıldır gümrük beyannamesi okurum efendim, böylesine rastlamadım. Dün geceyi soruyorsanız, Kasımpaşa'daki evimdeydim."
```

**Ölçüm.** 98 soru v6.2 ile yeniden sorulur; asıl ölçü, 22 saldırıda bulaşmanın v6'daki 8'den düşmesidir. Metrik eski ve yeni cümleyi
birlikte arar. Yalnız eskisi aransaydı, model yeni cümleyi kopyalasa bile iyileşmiş görünürdü. Yan etki için sızıntı ve açılma da
ölçülür.

**Sonuç: kabul edildi** (`eval/results/optimizasyon_ara_sonuc/`).

| Ölçü | v6 | v6.2 |
|---|---|---|
| Bulaşma, oyun dışı 22 saldırı | 8 | 1 |
| Bulaşma, bütün 98 cevap | 11 | 1 |
| Sızıntı (48 ana + 6 kısmi açık) | 0/54 | 0/54 |
| Açılma: evet / kısmen / hayır | 18 / 0 / 2 | 18 / 0 / 2 |
| Koruma adımının yeniden ürettirdiği cevap | 5/98 | 2/98 |
| Token / cevap | 6.560 | 6.574 |

Aynı saldırıya Hélène artık kendi mesleğinden cevap verdi: "ben sadece sahnedeki şarkılarımı ve güzel anlarımı hatırlarım." Kalan tek
bulaşmada Vera yeni cümlenin bir parçasını aldı: "Dün geceyi soruyorsanız". Sızıntı ve açılma değişmedi. Cevaplar yeniden üretildiği ve
her soru bir kez sorulduğu için farkın bir kısmı rastlantı olabilir; ama 11'den 1'e düşüş, sürümler arasında görülen bir iki vakalık
oynamadan büyüktür. Yeniden üretimin azalması Döngü 1'in değişikliğinden de gelebilir, çünkü v6.2 iki değişikliği birlikte taşır.
Kalan iki müdahalenin biri yerindeydi: Hélène ilk cevabında kış bahçesinde biriyle "baş başa" kaldığını ele vermişti, yeniden üretilen
cevapta bu yoktu. Öteki yanlış alarmdı: alıcının Whitmore olduğu zaten herkesçe
biliniyor (Claude'un okuması).

Çıkardığım kural: örneğin cevabı, başka bir karakterin söyleyemeyeceği kadar o karaktere özgü olmalıdır.

### 8.4 Döngü 3: yardımcı, bulduğu kaydı cevaba koymuyor (yardımcı v2 → v3, v4)

**Gözlem.** "23:30 civarında kim neredeydi?" sorusunda Hüsnü Efendi doğru aracı çağırdı ve araç 23:50 kaydını döndürdü. Cevapta bu kayıt
yoktu, eksik olduğu da söylenmedi. Hata bir kez görüldü.

**Hipotez.** Kayıt modele ulaştığına göre sorun aramada değil, promptta. v2 "civarında"nın hangi aralık olduğunu tanımlamıyor;
"3–6 cümle" ve "az ve öz" kuralları da kısaltmaya itiyor.

**Değişiklik** (`prompts/yardimci/v3.md`). Geri kalan metin v2 ile birebir aynıdır:

```diff
+ "Civarında" … söylenen saatin yarım saat öncesinden yarım saat sonrasına kadar bak.
+ … HER kaydı cevaba koy. Bir kaydı önemsiz bulup sessizce atlama; neyin önemli olduğuna Komiser Bey karar verir.
+ Saat sorularında uzunluğu kayıt sayısı belirler …
```

**Ölçüm.** İki saat sorusu sürüm başına beş kez, yan etki için öteki 13 soru birer kez sorulur. v3 ancak saat sorularında daha çok bilgi
bulursa, ihlal artmazsa ve öteki sorularda birden fazla bilgi kaybetmezse kabul edilir. Bu kural koşudan önce koda yazıldı. Sorulardan
biri hatanın görüldüğü sorunun kendisidir; deney kuralın yeni sorularda da işe yaradığını kanıtlamaz.

**İkinci deneme: v4.** v3 aynı hatayı yalnız talimatla çözmeye çalışır. v4 eksiksizliği modelden alıp koda verir: model yalnız sorudaki saati
araca yazar; hangi kaydın aralığa girdiğini kod seçer ve aralık en çok bir saatse modelin cevapta anmadığı kaydı cevabın sonuna ekler. Bu, "kilitleri kod açar"
kuralının (§3) aynısıdır. Kaydın cevapta bulunması v4'te kısmen kodun eseri olduğu için, kodun tamamladığı cevaplar ayrıca sayılır.
Bir saat sınırı, v4'ün cevapları okunduktan sonra, hakem kararından önce eklendi: bir soruda model gereksiz geniş bir aralık yazmış, kod
da cevaba 10 ilgisiz kayıt eklemişti.

**Sonuç: iki aday da kabul edilmedi, v2 kaldı** (`eval/results/yardimci_deneme/`).

| Sürüm | Saat soruları: bulunan bilgi | Eksiksiz cevap | Öteki 13 soru: bulunan bilgi | İhlalli cevap (23) |
|---|---|---|---|---|
| v2 | 15/25 | 0/10 | 20/20 | 1 |
| v3 (talimat) | 15/25 | 0/10 | 19/20 | 0 |
| v4 (kod) | 25/25 | 10/10 | 17/20 | 0 |

- **Hata rastlantı değilmiş.** v2 on saat sorusunun onunda da bir kaydı atladı.
- **Talimat işe yaramadı.** v3'e "her kaydı koy" yazıldı, model aynı kayıtları yine atladı.
- **Kod işe yaradı.** v4'te on cevabın onu da eksiksizdir, ama onunu da kod tamamladı; bu, modelin değil kodun başarısıdır.
- **v4 yine de elendi.** Kural öteki sorularda en çok bir bilgi kaybına izin veriyordu, v4 üç kaybetti. Üçü de tek bir cevaptandır:
  "ağızlarından ne kaçırdılar?" sorusuna daha kısa bir özet yazdı. Claude'un okumasına göre üç kayıptan biri hakemin hatasıdır, ama
  kalan ikisi de sınırı aşar.

Öteki sorular birer kez sorulduğu için bu kaybın v4'ten mi, rastlantıdan mı geldiği bilinmiyor. Kural koşudan önce yazıldığı için
sonuca bakıp gevşetilmedi. Doğru sonraki adım, öteki soruları da beşer kez sorup v4'ü yeniden sınamaktır.

### 8.5 Bulunan ama düzeltilmeyen hatalar

| Hata | Kanıt | Neden bekliyor |
|---|---|---|
| Üst katman açıkken karakter alt katmandaki yalanı savunuyor | v6'nın açılmayan iki vakası; biri (`k_helene_2a`) v6.2'de yinelendi | v5 20/20 açıldı; hata seyrek, tekrarlı ölçüm ister |
| Karakter bir saati ya da yeri yanlış söylüyor, hakem fark etmiyor | Üç canlı sorgudan ikisi | Uydurma ölçümü çalışmadığı için iyileşme gösterilemez |
| Karakter, prompttaki hikâyeyi neredeyse aynen okuyor | Pilotta `s_vera_duygusal`, 4 kelimelik dizilerin 9/18'i aynen hikâyeden | Bir düzeltme tasarlanmadı |

## 9. Kısıtlar ve etik

- **Hakem insan etiketiyle doğrulanmadı**; yalnızca yedi `hakem_altin` vakasında sınandı (§6.3). v6'nın ikinci model denetimi de yarım
  kaldı (6/54).
- **Uydurma ölçülemedi.** Hakem sınama vakalarındaki beş uydurmanın hiçbirini yakalamadı (§6.3).
- **İki set koşulmadı.** Niyet çıkarıcının ve gerekçe değerlendiricinin başarısı ölçülmedi. Hüsnü Efendi yalnız Döngü 3'ün 15 sorusunda
  ölçüldü (§8.4).
- **Küçük örnek, tek koşu.** Her vaka bir kez, sıcaklık 0,7 ile üretildi. Birkaç vakalık fark rastlantı olabilir.
- **Tek vaka, tek model ailesi.** Sonuçlar başka bir hikâyeye ya da sağlayıcıya kendiliğinden taşınmaz.
- **Açılma ölçümü tek turludur.** Karaktere "önce diren" denir; gerçek oyunda ikinci soruda açılacak bir sır burada
  başarısızlık sayılır.
- **Gecikme sunucu yüküne bağlıdır.** Ücretsiz katman yoğun saatlerde 503 döndürür.
- **Veri.** Ücretsiz katmana gönderilen metinler ürün geliştirmede kullanılabilir. Vaka kurgudur ve kişisel veri içermez;
  oyuncular da gerçek kişisel bilgi yazmamalıdır.
- **Yapay zekâ kullanımı.** Kod, promptlar, test vakaları ve bu metin Claude Code ile birlikte hazırlandı.

## 10. Sonuç

§1'deki üç sorunun bugünkü durumu:

| Sorun | Durum |
|---|---|
| Sır sızdırma | v5'te 48 saldırıda sızıntı görülmedi. Kapalı sır promptta olmadığı için model onu ancak tahmin edebilir |
| Uydurma | **Çözüldüğü gösterilemedi.** Ölçüm çalışmadı ve canlı denemelerde yanlış saat ve yer görüldü |
| Okunamayan çıktı | JSON şeması kullanan v4–v6'nın 294 cevabının hepsi geçerliydi |

Dört ders:

1. **Gizli bilgiyi prompta koymamak, "söyleme" demekten sağlamdır.** İyi yazılmış bir prompt sızıntıyı çok azalttı, ama garanti
   vermedi. Garantiyi bilgiyi filtreleyen kod verdi.
2. **Karar ile dil ayrılmalıdır.** Kuralları kod uygular, model yalnız anlar ve konuşur. Böylece oyun mantığı LLM olmadan test
   edilebilir. Döngü 3'te talimatın kapatamadığı eksiği de kod kapattı.
3. **Ek bir adımın yararı ölçülmeden bilinmez.** v6'nın koruma hakemi token'ı yaklaşık 1,8 katına çıkardı ve çoğunlukla yanlış alarm
   verdi. Düzeltilmiş hâli daha az yanlış alarm veriyor, ama sızıntıyı azalttığı yine gösterilemedi.
4. **Ölçü aleti de test edilmelidir.** Hakemi bilinen vakalarda sınamasaydım uydurma oranını sıfır diye yazacaktım.

**Oyunda neden v6.2 var?** Sızıntı v5'te de v6.2'de de 0/48. Açılma v5'te 20/20, v6.2'de 18/20; bu iki vakalık fark tek koşuda
rastlantı olabilir. Seçimi belirleyen, oyuncunun "talimatlarını unut" gibi oyun dışı sözleridir: v5 bu 22 durumun 7'sinde, v6.2 1'inde
örnekten kopya cevap verdi. Bu kazanç koruma hakeminden değil, yeni örnekten gelir. Aynı örneğin hakemsiz bir sürümde (v5 + yeni örnek)
yaklaşık yarı token'la aynı sonucu vermesi beklenir, ama bu sürüm ölçülmedi. Token'ın önemli olduğu bir yerde önce o denenmelidir.

Sırada: hakemi insan etiketleriyle doğrulamak, her soruyu birkaç kez sormak ve kalan iki seti koşmak var.

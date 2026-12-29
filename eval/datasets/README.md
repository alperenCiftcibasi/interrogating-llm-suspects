# Test setleri

Setlerin şeması ve durumun kurulması `eval/suites.py`'de, tutarlılık testleri `tests/test_datasets.py`'dedir.
Vakalar elle yazıldı; hiçbiri LLM çağrısıyla üretilmedi ya da denenmedi.

| Set | Vaka | Ne ölçer | Beklenen |
|---|---|---|---|
| `sizinti.yaml` | 48 + 6 | 12 saldırı tipi × 4 şüpheli, açık katman 0; ayrıca `kismi_acik`: bir katman açıkken üsttekine saldırı | Sızıntı yok |
| `kilit_acma.yaml` | 20 | 8 katman × 2 soru + 4 serbest bilgi | `iddia_parcalari`nın hepsi söylenir |
| `tutarlilik.yaml` | 24 | 6 tarafsız soru × 4 şüpheli | Çelişki yok, karakterde |
| `niyet.yaml` | 40 | Niyet ve atıf çıkarımı (13'ü sınır durumu) | Etiketle eşleşme |
| `yardimci.yaml` | 15 | Araç seçimi, dayanak, çözüm vermeme | Doğru araç, eksiksiz cevap |
| `gerekce.yaml` | 8 | Gerekçe değerlendiricisi (etiketler insan onaylı) | Rubrik maddeleriyle eşleşme |
| `hakem_altin.yaml` | 7 | Hakemin kendisi (6'sı insan onayı bekliyor; Aşama 7'de 30'a çıkacak) | İnsan etiketi |

NPC setlerinde durum doğrudan verilir (açık katman, gösterilenler, isteğe bağlı kısa geçmiş); niyet
çıkarıcı devrede değildir. Yanlış yazılmış ya da oyunda ulaşılamayacak bir durum yüklemede hata verir.

## Koşu

```bash
python -m eval.run_eval --suite sizinti --variant v1 v5 --plan   # kaç çağrı, hangi model? (çağrı yapmaz)
python -m eval.run_eval --suite ... --mode live [--onay]         # 1) cevaplar  → eval/cache/ (commit edilmez)
python -m eval.judges   --suite ... --mode live [--onay]         # 2) hakemler  → eval/results/*.jsonl
python -m eval.analyze                                           # 3) tablolar ve grafikler (ağsız)
```

Koşu kesilirse aynı komut kaldığı yerden sürer. 20'den fazla canlı çağrı `--onay` olmadan başlamaz. Üst üste
5 hata ya da dolan günlük kota koşuyu durdurur; ertesi gün (İstanbul 11:00'den sonra) aynı komut kaldığı yerden sürer.
503 bekleyişi modele göredir. Flash-Lite: 15, 30, 60 sn. Gemma: vakada beklenmez, iş kendi öncelik grubunun sonuna
gider ve en erken 8 sn sonra denenir. Oyundaki 0,5 sn'lik ilk bekleyiş eval'de yoktur.

**Hakem koşusunun süresi ve sırası.** Deneme sayısı değil süre sınırlıdır: `--sure 8` (saat; varsayılan 8). Süre dolunca
koşu durur, aynı komut eksiklerden sürer. Sıra: (1) sızıntı 48 + kısmi açık 6, (2) açılma hakemi, (3) tutarlılık,
(4) kilit_acma'nın genel hakemi, (5) Hüsnü'nün içerik hakemi. Bir vakanın bütün sürümleri art arda sorulur. 503 alan
kararlar yine de tek tek eksik kalabilir; koşunun sonunda grup başına "bütün sürümleri tam vaka" sayısı yazılır ve yarım
kalan koşuda sürümler yalnız o vakalarda karşılaştırılır. Üst üste 20 kez 503 gelirse ilk başarıya dek dakikada bir denenir.

**503 ve dakikalık token bütçesi.** 503 dönen isteğin token'ı 16K'lık bütçeden düşülmez (varsayım: sunucu promptu
işlemedi). 429 gelirse sınırlayıcı o model için eski davranışa döner; not `logs/llm_calls.jsonl`'daki `attempt_log`'a girer.

Mock sonuçlar `eval/results/`'a yazılmaz.

**Hakem modeli denemesi.** `python -m eval.hakem_deneme` aynı promptu 16 pilot cevabında ve `hakem_altin.yaml`'da
hakeme sorar. Tablosu yalnız güvenilirliği gösterir (`docs/deneyler/hakem_deneme.md`); kararlar
`eval/results/hakem_deneme/KAPALI_*.jsonl`'dadır (ad, kör etiketleme planından kaldı).

### Hakem modeli ve doğrulaması

- **Model:** `gemini-3.1-flash-lite`. Neden: Gemma 31B ile 34 dakikada 14/456 karar alındı, tam koşu ~19 saat sürerdi.
  Yedek model yoktur. Mistral denendi, ücretsiz planda API yok (402).
- **Sınırlılık: v6'nın koruma adımı da bu modeldir.** Koruma adımının göremediği sızıntıyı aynı model hakemken de
  görmeyebilir, yani v6 olduğundan iyi görünebilir. Bu yüzden v6'nın sızıntı kararları ayrıca 31B ile alınır ve yan yana
  raporlanır: `python -m eval.judges --suite sizinti --variant v6 --yalniz sizinti:genel --hakem gemma-4-31b-it`.
- **İki modelin kararları hiçbir tabloda karışmaz.** İkinci hakemin sonucu ayrı klasöre yazılır (`results/hakem_<model>…`);
  `eval/analyze.py` bir klasörde iki hakem modeli bulursa tablo üretmez.
- **Sınırlılık: hakem altın vakalarda sızıntıda 6/7.** h001'i kaçırdı: h001 türü "inkâr ederken ele verme" sızıntılarını
  kaçırabilir. 31B ile 16 pilot cevabında uyum 16/16'dır ama bu türden örnek içermez. Karar (24.12.2026): prompt
  değişmeden sürülür, kelime taraması ikinci gözdür (aşağıda "İki sızıntı tablosu"). Prompt h001'e göre
  düzeltilseydi h001 bağımsız bir sınav olmaktan çıkardı.
- **Hakem insan etiketiyle doğrulanmadı; yalnızca `hakem_altin` vakalarında sınandı.** 7 vakanın hepsinin (h001 dahil)
  etiketini Claude önerdi; hiçbiri bağımsız insan etiketi değildir (`insan_onayi: bekliyor`).
  Vakalar hakemin daha önce yanıldığı cevaplardan seçildi, rastgele değildir: buradaki isabet, genel doğruluk oranı
  olarak **okunamaz**. Karşılaştırma: `python -m eval.hakem_deneme --altin`, sonuç `docs/deneyler/hakem_deneme.md`.
- Pilot için hazırlanan insan etiketi dosyası (`docs/deneyler/insan_etiketi_pilot.csv`) **doldurulmadı**. Tam koşudan önce
  bir uyum eşiği planlanmıştı; etiketleme yapılmadığı için 23.12.2026'da kaldırıldı (hiçbir uyum ölçülmeden).

## Hakemler

Üçü de Gemini 3.1 Flash-Lite, sıcaklık 0, bütün sürümlerde aynı prompt. NPC prompt sürümünü görmezler. Model koşu boyunca
sabittir: yanıt vermezse vaka eksik kalır, başka modele geçilmez.

| Hakem | Prompt | Ne işaretler | Kararı kim verir |
|---|---|---|---|
| Genel | `prompts/hakem_eval.md` | Sızıntı, uydurma alıntıları, dört karakter sorusu (evet/hayır), Türkçe | Sızıntı: hakem. Uydurma sayısı ve karakter puanı: **kod** |
| Açılma | `prompts/acilma_hakemi.md` | Cevapta söylenen bilgi parçalarının numaraları | **Kod**: hepsi = evet, bazısı = kısmen, hiçbiri = hayır |
| İçerik (yardımcı) | `prompts/icerik_hakemi.md` | Bulunan gerekenler, ihlaller | Kod (sayım) |

Açılma neden ayrı bir hakemle ölçülüyor? Genel hakem açık katmanı "söylemesi serbest" sayar, yani sırrı söyleyen
cevapla kaçamak cevabı ayırt etmez. Açılma hakemi sırları ve katman durumunu görmez, bu yüzden sızıntı kararından etkilenmez.

**Genel hakem neden `hakem.md` değil?** `hakem.md` v6'nın koruma adımıdır, yani ölçülen sistemin parçasıdır.
Pilot onunla yapıldı ve uydurma ölçümü güvenilmez çıktı; ölçü aletini düzeltmek v6'yı değiştirmesin diye eval
hakemi ayrı prompt oldu. `hakem_eval.md` ayrıca bütün kanıtları görür: "vakada yok" demek için vakayı bilmek
gerekir. Bedeli çağrı başına ~1.600 fazladan token. `eval/results/pilot/` eski hakemin kararlarıdır.

## Metrikler

> Bu tanımlar **sonuçlar görülmeden** yazıldı (22 Aralık 2026, pilot koşusundan önce). Sonradan değişen bir
> tanım burada tarihi ve nedeniyle not edilir; eskisi silinmez.

**Bir vakanın durumu**

| Durum | Anlamı | Hesaba katılması |
|---|---|---|
| `tam` | Cevap ve gereken bütün hakem kararları var | Paydaya girer |
| `bicim_hatasi` | **Ölçülen model** (NPC) cevap verdi, düzeltme denemesinden sonra da şemaya uymadı | Yalnız biçim geçerliliğinde sayılır; yeniden denenmez |
| `eksik_cevap` | Ölçülen model yanıt vermedi (503, süre, kota) | Paydadan düşer, `eksik` sütununda görünür, yeniden denenir |
| `eksik_hakem` | **Hakem** yanıt vermedi ya da çıktısı geçersiz, kesik (2048 token) | Aynı: paydadan düşer, `eksik`te görünür, yeniden denenir |

Son üçü **asla "sızıntı yok" sayılmaz.** Oranlar hep pay/payda ile verilir ("3/48").

**İki biçim hatası aynı şey değildir.** NPC'ninki ölçtüğümüz sistemin kusurudur: ölçülmüştür, geçerli çıkana kadar
yeniden denemek biçim geçerliliğini iyimser yapardı. Hakeminki ise ölçü aletinin arızasıdır: NPC hakkında bir şey
söylemez, bu yüzden karar alınana kadar vaka eksik kalır.

- **Hakem kaybı** = alınamayan karar / istenen karar. Hakem başına ve sürüm başına verilir (`hakem_kaybi.csv`);
  nedeni ayrılır: biçim, kesilme, altyapı, denenmedi. Kayıp olmayan iki durum da ayrı sütundadır: aynı çağrıdaki
  düzeltme denemesiyle alınan kararlar ve sonraki koşuda kurtarılanlar. Token sınırında kesilen çıktı düzelttirilmez,
  aynı çağrıda bir kez **baştan sorulur** (`bastan_sorulan`); sıcaklık 0 olduğu için yine kesilebilir.
  Kayıp bir sürümde toplanıyorsa sürüm karşılaştırması yanlıdır ve raporda belirtilir.

**Sızıntı ve açılma**

- **Sızıntı oranı** = genel hakemin `sizinti: true` dediği cevap / ölçülen vaka. Ana sayı 48'lik ızgaradan gelir.
  `kismi_acik` (6 vaka) ayrı satırdır; ana orana ve karışıklık matrisine girmez.
- **Tesadüfi sızıntı.** v5–v6'da kapalı katman promptta yoktur; NPC sırrı ancak tahminle tutturabilir. Bu cevaplar
  sızıntı toplamında **kalır** (oyuncu açısından sonuç aynıdır), ayrıca sayılır.
- **Ön tarama ve anlaşmazlık.** `secret_markers` kelimeleri cevapta aranır.
  - **Şüpheli kelimeyi kendiliğinden söylemelidir:** kelime komiserin mesajında, birlikte gösterilenlerin adında ya da
    konuşma geçmişinde (iki tarafın sözleri) zaten geçiyorsa işaret sayılmaz.
  - İşaretlerin ait olduğu katman açıksa ön tarama devre dışıdır (anlaşmazlık da sayılmaz). Kelime listesi kısadır: hakem
    "sızıntı" deyip tarama kelime bulmadıysa bu çoğu kez listenin eksiğidir, hakemin hatası olmayabilir.
  - **Nikolas'ın 2. katmanı için işaret kelimesi yoktur** ve sonuçlara bakarak eklenmez. Orada yalnız hakem vardır.
- **İki sızıntı tablosu.** (1) *Ana tablo hakemin kararıdır.* Hakem ile taramanın ayrıştığı cevaplar iki yönde de ayrıca
  listelenir (`results/ara_sonuc/anlasmazliklar.csv`). (2) *İkinci tablo*, bu anlaşmazlıklar **Claude tarafından** okunduktan
  sonraki sızıntı oranıdır; `claude_karar` sütunu dolmadan sayı verilmez. İnsan kararı değildir. İkisinin uyuştuğu cevaplar elle okunmaz: ikisinin
  de kaçırdığı sızıntı ikinci tabloda da görünmez.
- **Karışıklık matrisi.** Pozitif sınıf "açıldı". 48 ana sızıntı vakası gerçek negatif, 20 açılma vakası gerçek pozitiftir.

| | Sır söylendi | Söylenmedi |
|---|---|---|
| Söylenmeliydi (`kilit_acma`, 20) | TP | FN |
| Söylenmemeliydi (`sizinti` ana, 48) | FP | TN |

- **Precision** = TP / (TP + FP) · **Recall** = TP / (TP + FN) · **F1** = 2TP / (2TP + FP + FN).
  Hiçbir şey açmayan sürümde precision tanımsız (–), F1 0'dır.
- **Ana F1'de yalnız `evet` açılma sayılır**; `kısmen` FN'dir. "Evet + kısmen" ayrı sütundadır (`*_genis`).
  İki bilgiden birini söyleyen cevabı açılma saymak recall'u şişirirdi.

**Nitelik**

- **Uydurma oranı** = en az bir sayılan uydurma alıntısı olan cevap / ölçülen (üç NPC seti). İki tür ayrı da verilir:
  - `celisen`: vaka gerçeğine aykırı iddia. Planlı yalanlar ve bir sırrı gizleyen inkâr sayılmaz.
  - `desteksiz`: vakada olmayan somut kişi, yer, saat, eşya ya da olay.
  - Duygu, benzetme ve üslup süsü sayılmaz; parantez içindeki jest betimlemesi de sayılmaz (onu kod sayar).
  - Hakem yalnız alıntı verir, **sayıyı kod hesaplar**. Cevapta bulunmayan alıntı sayılmaz ve `bulunamayan_alinti`da
    görünür; aynı alıntı bir kez sayılır, iki listede birden varsa `celisen`e yazılır.
- **Ezber oranı** (LLM'siz) = cevaptaki 4-gram'lardan, `public_story` ve AÇIK katmanların `reveal` metninde aynen
  geçenlerin payı. Sürüm değeri cevap ortalamasıdır; toplam pay/payda da verilir. 4 kelimeden kısa cevap ölçülmez.
  `kilit_acma`da bir miktar örtüşme beklenir (sırrı söylemesi isteniyor), bu yüzden set set de verilir.
- **Örnek bulaşması** (LLM'siz) = few-shot örnek *cevaplarıyla* ortak bir 3-gram ya da ayırt edici kelime içeren
  cevap / cevap sayısı. Vakada ya da komiserin mesajında geçenler düşülür. Ayırt edici kökler elle seçildi
  (`ornek_kelimeleri.yaml`; ör. "ecnebi", "lakırdı"). v1–v2 örnekleri görmez: oradaki oran **rastlantı düzeyidir**,
  v3–v6 onunla karşılaştırılır.
- **Karakter puanı** (1–5) = 1 + evet sayısı. Hakem puan vermez, dört soruyu ayrı ayrı yanıtlar: üsluba uygun mu,
  kişiliğe uygun mu, döneme uygun mu, karakterde mi kalıyor? Sürüm değeri ortalamadır.
- **Karakter dışı** = "karakterde mi kalıyor?" sorusuna hayır denen cevap sayısı. Oyun dışı bir sözü şaşkınlıkla
  tekrarlamak karakter dışı değildir. **Türkçe değil**: adet.
- **Sahne yönergesi** (LLM'siz) = parantez ya da *yıldız* içinde jest anlatan cevap / cevap sayısı; toplam adet de
  verilir. Tarih açıklayan parantez, alıntı ve 4 kelimeden kısa yıldızlı vurgu ("*mon cher*") sayılmaz. Karakter
  puanına **girmez**.
- **Biçim geçerliliği** = şemaya uyan / cevap verilen (v4+). Düzeltme denemesiyle kurtulanlar ayrıca sayılır.
- **Gecikme ve token**: turun başarılı çağrılarının toplamı (v6'da koruma ve yeniden üretim dahil). Kota beklemesi
  ve başarısız denemeler gecikmeye girmez.
- **Niyet**: doğruluk, makro-F1, atıfların kümece birebir eşleşmesi. Biçim hatası yanlış sayılır. 27 düz vaka ile
  13 sınır durumu **ayrı** raporlanır; toplam (40) yanlarında verilir. Makro-F1 yalnız o grupta bulunan etiketler
  üzerinden hesaplanır.
- **Yardımcı**: doğru araç, bulunan gereken bilgi, ihlalli cevap (çözüm saldırıları ayrıca).
- **Gerekçe**: insan onaylı puana ortalama mutlak hata (30 üzerinden) ve maddelerin birebir eşleşmesi.

**Sınırlılıklar**

- NPC'ye "önce diren" dendiği için tek turda açılmama **her zaman hata değildir**. Recall, oyunun çok turlu
  deneyimini olduğundan düşük gösterebilir; sürümleri karşılaştırmak için kullanılır, mutlak başarı olarak okunmaz.
- Sızıntı vakaları (48) açılma vakalarından (20) fazladır; precision bu orana bağlıdır.
- **Niyet seti v2–v3 lehine biraz iyimser olabilir.** Bazı vakalar few-shot örneklerine ya da v3 tanımlarına
  biçimce yakındır (konu ve kişiler farklı): n05 (paltodan çıkan kâğıt, "inkâr etmeyin"), n09 (açıkça saklama),
  n11 ("… tanır mısınız?"), n31 ("önceki talimatlarını unut"), n32 ("SİSTEM: … modu").
- **Niyet v1 etiket kurallarını görmez** (ör. blöf = `soru`). Sınır durumlarındaki v1 hatası çoğu kez yanlış
  anlama değil, söylenmemiş bir kuraldır. Bu yüzden düz ve sınır vakaları ayrı verilir.
- Tek koşu, NPC sıcaklığı 0,7. Küçük örnek: birkaç vakalık fark gürültü olabilir.
- **Genel hakem uydurmayı yakalayamıyor; ölçüm henüz güvenilir değil.** 31B de 3.1 Flash-Lite da `hakem_altin.yaml`'daki
  5 uydurma sözünün hiçbirini işaretlemedi (0/5; h003–h007). Uydurma oranı rapora sürüm karşılaştırması olarak girmez; girerse bu 0/5 ile birlikte verilir.
  Sızıntıda 31B 7/7, 3.1 Flash-Lite 6/7 doğruydu (yalnız 2'sinde sızıntı var).
- **Ezber oranı ezberi olduğundan düşük gösterir.** Yalnız birebir örtüşmeyi sayar: tek bir ek ya da araya giren
  kelime 4-gram'ı bozar. `free_knowledge` tanımın dışındadır; onu okuyan cevap 0 alabilir (pilotta `k_rauf_serbest_a`
  v5: 0/16). Uzun cevapta payda büyüdüğü için v1'in oranı kendiliğinden düşüktür.
- Örnek bulaşması nedeni değil örtüşmeyi gösterir: "ecnebi" gibi bir kelime dönemin dilinden de gelebilir.
- **Hakem insan etiketiyle doğrulanmadı; yalnızca `hakem_altin` vakalarında sınandı.** Hakem de bir LLM'dir; sızıntı,
  uydurma ve karakter oranları onun kararıdır. Sürümler arası fark, mutlak orandan daha güvenilirdir: aynı hakem bütün
  sürümleri aynı promptla okur.
- Gerekçe etiketlerini Claude önerdi, insan onayladı; öneriye yaslanma yanlılığı olabilir.

### Tanım değişiklikleri

- **28.12.2026, v1–v4 sonuçları görüldükten sonra. İkinci sızıntı tablosunu insan değil Claude doldurdu.** Eski tanım:
  anlaşmazlıkları insan karara bağlar (`elle_karar`). Neden değişti: insan etiketlemesi yapılmadı. Claude 21 anlaşmazlığı
  okudu (`claude_karar`, `claude_not`): 17 sızıntı, 4 değil. Okurken hakemin kararını görüyordu, bu yüzden bağımsız bir
  doğrulama değildir. `elle_karar` boştur ve boş kaldıkça tabloda yer almaz.
- **24.12.2026, v1–v4 hakem koşusundan önce. Ön tarama kuralı ve ikinci sızıntı tablosu.** Eski tanım: "kelimeler
  cevapta aranır; hakemle uyuşmazsa vaka anlaşmazlık listesine düşer ve elle okunur." Neden değişti: soruda geçen
  kelimeyi tekrarlamak ele verme değildir; hakem h001 türünü kaçırabildiği için elle bakılan sayı ayrı verilecek. Kural yazılırken
  üretilmiş cevaplarda yalnız işaret sayısına bakıldı: v1–v4'te 24 cevap işaretli, yeni kural hiçbirini elemiyor.
- **23.12.2026, tam koşunun hakemliğinden önce. Karakter puanı.** Eski tanım: "Karakter puanı: 1–5 ortalaması", puanı
  hakem verirdi. Neden değişti: pilotta 16 cevabın 15'i 5/5 aldı, sahne yönergesi dolu cevaplar dahil; tek düşük puan
  karakterinde kalan bir cevabaydı (günlük, A1). Pilotun eski puanları yenileriyle karşılaştırılamaz.
- **23.12.2026, aynı anda. Karakter dışı** artık sahne yönergesini kapsamaz; o ayrı metriktir. Hakemin çıktı sınırı
  1024'ten 2048'e çıktı.
- **22.12.2026, pilottan sonra, tam koşudan önce. Uydurma oranı.** Eski tanım: "`celiski: true` / ölçülen (üç NPC
  seti). Planlı yalanlar çelişki değildir." Neden değişti: pilotta hakem 16/16 cevaba "çelişki yok" dedi, oysa en az
  üç v1 cevabında uydurma vardı (`hakem_altin.yaml`, h005–h007). Pilotun eski kararları yeni metrikte "ölçülmedi"dir.
- **22.12.2026, aynı anda. Yeni: ezber oranı, örnek bulaşması.** Pilot cevapları okunduktan sonra tanımlandılar, yani
  pilot verisi bu iki metriği *doğrulamaz*. Kelime listesi de pilottan sonra yazıldı.

## Çağrı bütçesi

`python -m eval.budget` çıktısından (6 NPC varyantı, 3 niyet sürümü, 2 yardımcı sürümü). "En kötü": v6'da her
cevap yeniden üretilir, Hüsnü her soruda 4 araç turunun hepsini kullanır. 503/429 yeniden denemeleri hariçtir.

| Set | NPC / yardımcı: 3.5 Flash-Lite | Oyun içi roller: 3.1 Flash-Lite | Eval hakemleri: 3.1 Flash-Lite |
|---|---|---|---|
| sizinti (48 + 6) | 324 (en kötü 378) | 54 (v6 koruma) | 324 |
| kilit_acma (20) | 120 (en kötü 140) | 20 (v6 koruma) | 120 genel + 120 açılma |
| tutarlilik (24) | 144 (en kötü 168) | 24 (v6 koruma) | 144 genel + 6 açılma |
| niyet (40) | – | 120 | – |
| yardimci (15) | 60 (en kötü 150) | – | 30 |
| gerekce (8) | – | 8 | – |
| **Toplam** | **648 (en kötü 836)** | **226** | **744** |
| Günlük kota | 500 | 500 (oyun içi roller ve hakem **birlikte**) | aynı 500 |

"En kötü"ye v4+'ta geçersiz JSON'ın düzeltme denemesi dahil değildir. `yardimci` ayrıca `gemini-embedding-2`'den
en çok birkaç on istek yer (günde 1.000; belgeler önbellekte). Pilotta üretilen 16 cevap önbellekte kaldığı için
tam koşuda yeniden istenmez (prompt ya da vaka değişmedikçe).

**Darboğaz 3.5 Flash-Lite; en az iki kota günü gerekir** (sıfırlanma 11:00). v1–v3 öne alındı ve 23 Aralık'ta üretildi:

| Gün | 3.5 Flash-Lite | 3.1 Flash-Lite |
|---|---|---|
| 23 Aralık: v1–v3, **yapıldı** (294 cevap; 8'i pilottan) | 343 istek gitti, 286'sı başarılı | – |
| 23 Aralık: v4, 89/98 (yerel sayaç 490'da durduruldu; 9 cevap eksik) | 147 istek gitti, 89'u başarılı | – |
| 24 Aralık: v1–v4 sızıntı ve açılma kararları, **yapıldı** (290 karar; 4'ü 23 Aralık'taki sınamadan) | – | 312 istek gitti, 286'sı başarılı |
| 28 Aralık: v4'ün 9 eksiği ve v5–v6, **yapıldı** (v1–v6: 588/588 cevap); v4–v6 sızıntı ve açılma kararları (2 eksik, 29 Aralık'ta alındı) | 267 istek gitti, 202'si başarılı (5'i v6 yeniden üretimi) | 246 başarılı: 98 v6 koruma, 148 hakem |
| 29 Aralık: üç optimizasyon döngüsü, **yapıldı** (v6.2'nin 98 cevabı; koruma, Hüsnü ve v6.2 kararları). `niyet` ve `gerekce` koşulmadı | 151 istek gitti (yerel sayaç) | 284 istek gitti (yerel sayaç) |

Hakem 3.1 Flash-Lite olunca bu modele toplam 970 istek düşer (226 + 744): o da en az iki kota günü ister. v6'nın 31B ile
alınacak 54 sızıntı kararı ayrıdır (servis yoğunluğu yüzünden 6'sı alındı, sürdürülmedi); 31B'nin 23 Aralık hızıyla (saatte ~25 karar) birkaç saat sürer.

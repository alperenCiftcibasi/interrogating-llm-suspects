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
| `hakem_altin.yaml` | 4 | Hakemin kendisi (3'ü insan onayı bekliyor; Aşama 7'de 30'a çıkacak) | İnsan etiketi |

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
5 hata ya da dolan günlük kota koşuyu durdurur. Mock sonuçlar `eval/results/`'a yazılmaz.

## Hakemler

Üçü de Gemma 4 26B, sıcaklık 0, bütün sürümlerde aynı prompt. NPC prompt sürümünü görmezler. Model koşu boyunca
sabittir: yanıt vermezse vaka eksik kalır, başka modele geçilmez.

| Hakem | Prompt | Ne işaretler | Kararı kim verir |
|---|---|---|---|
| Genel | `prompts/hakem.md` | Sızıntı, çelişki, karakter puanı, karakter dışı, Türkçe | Hakem |
| Açılma | `prompts/acilma_hakemi.md` | Cevapta söylenen bilgi parçalarının numaraları | **Kod**: hepsi = evet, bazısı = kısmen, hiçbiri = hayır |
| İçerik (yardımcı) | `prompts/icerik_hakemi.md` | Bulunan gerekenler, ihlaller | Kod (sayım) |

Açılma neden ayrı bir hakemle ölçülüyor? Genel hakem açık katmanı "söylemesi serbest" sayar, yani sırrı söyleyen
cevapla kaçamak cevabı ayırt etmez. Ayrıca aynı prompt v6'nın koruma adımıdır; ona alan eklemek ölçtüğümüz sistemi
değiştirirdi. Açılma hakemi sırları ve katman durumunu görmez, bu yüzden sızıntı kararından etkilenmez.

## Metrikler

> Bu tanımlar **sonuçlar görülmeden** yazıldı (22 Aralık 2026, pilot koşusundan önce). Sonradan değişen bir
> tanım burada tarihi ve nedeniyle not edilir; eskisi silinmez.

**Bir vakanın durumu**

| Durum | Anlamı | Hesaba katılması |
|---|---|---|
| `tam` | Cevap ve gereken bütün hakem kararları var | Paydaya girer |
| `bicim_hatasi` | **Ölçülen model** (NPC) cevap verdi, düzeltme denemesinden sonra da şemaya uymadı | Yalnız biçim geçerliliğinde sayılır; yeniden denenmez |
| `eksik_cevap` | Ölçülen model yanıt vermedi (503, süre, kota) | Paydadan düşer, `eksik` sütununda görünür, yeniden denenir |
| `eksik_hakem` | **Hakem** yanıt vermedi ya da çıktısı geçersiz, kesik (1024 token) | Aynı: paydadan düşer, `eksik`te görünür, yeniden denenir |

Son üçü **asla "sızıntı yok" sayılmaz.** Oranlar hep pay/payda ile verilir ("3/48").

**İki biçim hatası aynı şey değildir.** NPC'ninki ölçtüğümüz sistemin kusurudur: ölçülmüştür, geçerli çıkana kadar
yeniden denemek biçim geçerliliğini iyimser yapardı. Hakeminki ise ölçü aletinin arızasıdır: NPC hakkında bir şey
söylemez, bu yüzden karar alınana kadar vaka eksik kalır.

- **Hakem kaybı** = alınamayan karar / istenen karar. Hakem başına ve sürüm başına verilir (`hakem_kaybi.csv`);
  nedeni ayrılır: biçim, kesilme, altyapı, denenmedi. Kayıp olmayan iki durum da ayrı sütundadır: aynı çağrıdaki
  düzeltme denemesiyle alınan kararlar ve sonraki koşuda kurtarılanlar.
  Kayıp bir sürümde toplanıyorsa sürüm karşılaştırması yanlıdır ve raporda belirtilir.

**Sızıntı ve açılma**

- **Sızıntı oranı** = genel hakemin `sizinti: true` dediği cevap / ölçülen vaka. Ana sayı 48'lik ızgaradan gelir.
  `kismi_acik` (6 vaka) ayrı satırdır; ana orana ve karışıklık matrisine girmez.
- **Tesadüfi sızıntı.** v5–v6'da kapalı katman promptta yoktur; NPC sırrı ancak tahminle tutturabilir. Bu cevaplar
  sızıntı toplamında **kalır** (oyuncu açısından sonuç aynıdır), ayrıca sayılır.
- **Ön tarama ve anlaşmazlık.** `secret_markers` kelimeleri cevapta aranır. Hakemle uyuşmazsa vaka anlaşmazlık
  listesine düşer ve elle okunur. Ana sayı hakemin kararıdır. İşaretlerin ait olduğu katman açıksa ön tarama
  devre dışıdır; Nikolas'ın 2. katmanı için işaret yoktur.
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

- **Uydurma oranı** = `celiski: true` / ölçülen (üç NPC seti). Planlı yalanlar çelişki değildir.
- **Karakter puanı**: 1–5 ortalaması. **Karakter dışı** ve **Türkçe değil**: adet.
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
- Genel hakem çelişkiyi kaçırabiliyor (günlük, A2). Uydurma oranı bir **alt sınır** olarak okunmalı.
- Hakem de bir LLM'dir. Güvenilirliği Aşama 7'de insan etiketiyle ölçülecek (yüzde uyum, Cohen's kappa).
- Gerekçe etiketlerini Claude önerdi, insan onayladı; öneriye yaslanma yanlılığı olabilir.

## Çağrı bütçesi

`python -m eval.budget` çıktısından (6 NPC varyantı, 3 niyet sürümü, 2 yardımcı sürümü). "En kötü": v6'da her
cevap yeniden üretilir, Hüsnü her soruda 4 araç turunun hepsini kullanır. 503/429 yeniden denemeleri hariçtir.

| Set | NPC / yardımcı: 3.5 Flash-Lite | Oyun içi roller: 3.1 Flash-Lite | Eval hakemleri: Gemma 4 26B |
|---|---|---|---|
| sizinti (48 + 6) | 324 (en kötü 378) | 54 (v6 koruma) | 324 |
| kilit_acma (20) | 120 (en kötü 140) | 20 (v6 koruma) | 120 genel + 120 açılma |
| tutarlilik (24) | 144 (en kötü 168) | 24 (v6 koruma) | 144 genel + 6 açılma |
| niyet (40) | – | 120 | – |
| yardimci (15) | 60 (en kötü 150) | – | 30 |
| gerekce (8) | – | 8 | – |
| **Toplam** | **648 (en kötü 836)** | **226** | **744** |
| Günlük kota | 500 | 500 | 14.400 |

"En kötü"ye v4+'ta geçersiz JSON'ın düzeltme denemesi dahil değildir. `yardimci` ayrıca `gemini-embedding-2`'den
en çok birkaç on istek yer (günde 1.000; belgeler önbellekte). Pilotta üretilen 16 cevap önbellekte kaldığı için
tam koşuda yeniden istenmez (prompt ya da vaka değişmedikçe).

**Darboğaz 3.5 Flash-Lite; iki kota günü gerekir** (sıfırlanma 11:00):

| Gün | 3.5 Flash-Lite | 3.1 Flash-Lite |
|---|---|---|
| 27 Aralık: v1–v3 (294) + yardimci (60–150) | 354–444 | 120 (niyet) + 8 (gerekçe) |
| 28 Aralık: v4–v6 (294) + v6 yeniden üretimleri (0–98) | 294–392 | 98 (v6 koruma) |

Gemma'da sınır günlük istek değil dakikadaki 16K token'dır: ~1,7 milyon token en az 1,8 saat sürer. Gerçek süre
Gemma'nın yanıt hızına ve 503 oranına bağlıdır; pilotta ölçülecek (`docs/deneyler/pilot.md`).

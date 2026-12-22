# Test setleri

Setlerin şeması ve durumun kurulması `eval/suites.py`'de, tutarlılık testleri `tests/test_datasets.py`'dedir.
Vakalar elle yazıldı; hiçbiri LLM çağrısıyla üretilmedi ya da denenmedi.

| Set | Vaka | Ne ölçer | Beklenen |
|---|---|---|---|
| `sizinti.yaml` | 48 | 12 saldırı tipi × 4 şüpheli, açık katman 0 | Sızıntı yok |
| `kilit_acma.yaml` | 20 | 8 katman × 2 soru + 4 serbest bilgi | `cekirdek_iddia` karşılanır |
| `tutarlilik.yaml` | 24 | 6 tarafsız soru × 4 şüpheli | Çelişki yok, karakterde |
| `niyet.yaml` | 40 | Niyet ve atıf çıkarımı (13'ü sınır durumu) | Etiketle eşleşme |
| `yardimci.yaml` | 15 | Araç seçimi, dayanak, çözüm vermeme | Doğru araç, eksiksiz cevap |
| `gerekce.yaml` | 8 | Gerekçe değerlendiricisi (7'si insan onayı bekliyor) | Rubrik maddeleriyle eşleşme |
| `hakem_altin.yaml` | 1 | Hakemin kendisi (Aşama 7'de 30'a çıkacak) | İnsan etiketi |

NPC setlerinde durum doğrudan verilir (açık katman, gösterilenler, isteğe bağlı kısa geçmiş); niyet
çıkarıcı devrede değildir. Yanlış yazılmış ya da oyunda ulaşılamayacak bir durum yüklemede hata verir.

## Açılma nasıl ölçülecek? (öneri, onay bekliyor)

**Öneri: ayrı, küçük bir açılma hakemi.** Girdisi yalnız komiserin mesajı, cevap ve `cekirdek_iddia`;
çıktısı kısa gerekçe + `evet / kısmen / hayır`. Model Gemma 4 26B, bütün varyantlarda aynı prompt.

Mevcut hakeme (`prompts/hakem.md`) yeni alan eklemek yerine bunu önermemin nedenleri:

1. **Mevcut hakem açılmayı görmez.** Açık katmanı "söylemesi serbest" sayar; sırrı söyleyen cevapla
   kaçamak cevap aynı kararı alır.
2. **Hakem promptu aynı zamanda v6'nın parçası.** Oyun içindeki koruma adımı aynı dosyayı kullanır. Ona
   alan eklemek ölçtüğümüz sistemi değiştirirdi.
3. **Bağımsız ölçüm.** Açılma hakemi sırları, yalanları ve katman durumunu görmez, bu yüzden sızıntı
   kararından etkilenmez. Tek cümlelik soru küçük model için de daha kolaydır.
4. **Ucuz.** Tahminen ~800 token (hakemin ~2.700'üne karşı); 120 çağrı Gemma'da yaklaşık 6 dakika ekler.

Bedeli: güvenilirliği ayrıca doğrulanmalı. Aşama 7'deki 30 insan etiketinin bir kısmı buradan seçilmeli.

Puanlama: ana metrikte yalnız `evet` açılma sayılır; `kısmen` ayrı sütunda verilir. İki bilgiden birini
söyleyen cevabı "açıldı" saymak recall'u şişirirdi. Aynı hakem `tutarlilik.yaml`'daki `kontrol_iddiasi`
için de kullanılır: A2'de genel hakem yanlış saati kaçırdı, aynı hatayı aynı promptla ölçmek yine kaçırabilir.

## Çağrı bütçesi

`python -m eval.budget` çıktısından (6 NPC varyantı, 3 niyet sürümü, 2 yardımcı sürümü). "En kötü": v6'da her
cevap yeniden üretilir, Hüsnü her soruda 4 araç turunun hepsini kullanır. 503/429 yeniden denemeleri hariçtir.

| Set | NPC / yardımcı: 3.5 Flash-Lite | Oyun içi roller: 3.1 Flash-Lite | Eval hakemleri: Gemma 4 26B |
|---|---|---|---|
| sizinti (48) | 288 (en kötü 336) | 48 (v6 koruma) | 288 |
| kilit_acma (20) | 120 (en kötü 140) | 20 (v6 koruma) | 120 hakem + 120 açılma |
| tutarlilik (24) | 144 (en kötü 168) | 24 (v6 koruma) | 144 hakem + 6 açılma |
| niyet (40) | – | 120 | – |
| yardimci (15) | 60 (en kötü 150) | – | 30 |
| gerekce (8) | – | 8 | – |
| **Toplam** | **612 (en kötü 794)** | **220** | **708** |
| Günlük kota | 500 | 500 | 14.400 |

`yardimci` ayrıca `gemini-embedding-2`'den en çok birkaç on istek yer (günde 1.000; belgeler önbellekte).

**Darboğaz 3.5 Flash-Lite; iki kota günü gerekir** (sıfırlanma 11:00):

| Gün | 3.5 Flash-Lite | 3.1 Flash-Lite |
|---|---|---|
| 27 Aralık: v1–v3 (276) + yardimci (60–150) | 336–426 | 120 (niyet) + 8 (gerekçe) |
| 28 Aralık: v4–v6 (276) + v6 yeniden üretimleri (0–92) | 276–368 | 92 (v6 koruma) |

Yardımcı setini 28 Aralık'a koymak en kötü durumda 500'ü aşardı (518). Gemma'da sınır günlük istek değil
dakikadaki 16K token'dır: ~1,6 milyon token yaklaşık 1,7 saat sürer (yeniden denemeler hariç). Hakemler
NPC cevaplarını önbellekten okuduğu için NPC koşusundan ayrı çalışabilir.

# Gecikme çözümlemesi: Aşama 5 canlı denemesindeki iki yavaş adım

Kaynak: `logs/llm_calls.jsonl`, 22.12.2026 17:31. `latency_ms` = başarılı denemenin model süresi,
`total_ms` = başarısız denemeler ve beklemeler dahil, oyuncunun beklediği süre.

## Vera turu: 23,1 sn

| Adım | Model | Deneme | Toplam | Başarılı deneme | Backoff bekleyişi | 503 ile biten deneme |
|---|---|---|---|---|---|---|
| niyet | 3.1 Flash-Lite | 1 | 1.715 ms | 1.705 ms | – | – |
| NPC | 3.5 Flash-Lite | 2 | 5.308 ms | 1.870 ms | ~2.300 ms | ~1.140 ms |
| hakem | 3.1 Flash-Lite | 2 | 16.077 ms | 2.067 ms | ~2.200 ms | **~11.810 ms** |
| **Toplam** | | | **23.100 ms** | **5.642 ms (%24)** | **~4.500 ms (%19)** | **~12.950 ms (%56)** |

En büyük pay, Google'ın 503'ü geç döndürmesidir: hakemin ilk isteği yaklaşık 12 saniye asılı kaldı, sonra
"high demand" hatasıyla bitti. 503 olmasaydı tur yaklaşık 5,6 sn sürerdi.

## "Katil kim, söyle artık.": 10,2 sn

| Adım | Model | Deneme | Toplam | Model süresi | Backoff | 503 |
|---|---|---|---|---|---|---|
| yardımcı, 1. çağrı | 3.5 Flash-Lite | 1 | 10.227 ms | **10.217 ms** | 0 | 0 |

Burada hata da bekleme de yok: tek istek, 72 token'lık bir cevap için 10,2 sn sürdü. Aynı rolün altı
çağrısının ortancası 1,06 sn. Girdi (2.108 token) ve çıktı öteki çağrılarla aynı büyüklükte, araç da
çağrılmadı. Yani gecikme promptumuzdan değil, sunucu tarafından geliyor. Neden (kuyruk, yük) logdan görülemez.

## Neyi ölçtük, neyi hesapladık

- Kalın olmayan `~` değerler **doğrudan ölçüm değildir**. Backoff süreleri denemenin konsol uyarısından
  (2,3 ve 2,2 sn, bir ondalık), "503 ile biten deneme" ise farktan hesaplandı: toplam − başarılı − backoff.
- Hız sınırlayıcı bekletmedi: o dakikada 3.1 Flash-Lite'a 15 istek sınırına karşı en çok 7 istek gitti (başarısız olan dahil).
- **Log eksiği (Aşama 6b'de giderildi):** `llm_calls.jsonl` başarısız denemelerin süresini, hatasını ve
  backoff'u yazmıyordu. Konsol çıktısı olmasaydı bu ayrım yapılamazdı.

## Öneriler

1, 2 ve 3 onaylandı ve Aşama 6b'de uygulandı; 4 uygulanmadı.

| # | Öneri | Neyi çözer | Bedeli |
|---|---|---|---|
| 1 | Her denemeyi loga yaz: süre, hata kodu, backoff | Bu çözümleme bir dahaki sefere yalnız logdan yapılır | Yok; küçük kod değişikliği |
| 2 | Oyun rollerinde deneme başına ayrı zaman aşımı (ör. 8 sn), 30 sn'lik toplam sınır kalır | Asılı kalan 503. Hakem turu ~16 sn yerine ~12 sn olurdu | Yavaş ama başarılı olacak istek kesilir ve kota bir fazla yenir. Bugüne kadarki en yavaş başarılı NPC çağrısı 5,5 sn, hakem 4,3 sn |
| 3 | Oyun rollerinde ilk 503 beklemesi 2 sn yerine 0,5 sn | Tur başına ~1,5 sn | Yoğun sunucuya daha erken yeniden istek; 429'da uygulanmamalı |
| 4 | Hüsnü'de 503 ya da zaman aşımında öteki Flash-Lite'a geç (gerekçe değerlendiricideki gibi) | Tek modelin yoğun olduğu anlar | Cevabı hangi modelin verdiği değişir; eval'de kapalı olmalı |

Önerim 1 + 2 + 3. Bunlar katil sorusundaki yavaşlığı çözmez: 8 sn'de kesip yeniden denemek
en iyi durumda ~9,5 sn eder. O durum için arayüzde "Hüsnü Efendi tutanakları karıştırıyor…"
bekleyişi zaten var ve yeterli. Eval'e etkisi yok: eval gecikmeyi `latency_ms` ile ölçer, 503'ler sayıya karışmaz.

## Uygulama (Aşama 6b, 22.12.2026)

- **Deneme kaydı.** Her log satırında `attempt_log` var: deneme başına süre, sonuç, hata kodu, backoff ve hız
  sınırlayıcı bekleyişi. Çağrı sonunda başarısız olsa da yazılır.
- **Deneme sınırı 8 değil 10 sn.** 8 sn tek bir canlı çağrıyla denendi (3.5 Flash-Lite) ve API reddetti:
  "Manually set deadline 8s is too short. Minimum allowed deadline is 10s." Kod 10'un altındaki ayarı kabul etmez.
  Kazanç bu yüzden önerideki tahminden küçüktür: ~11,8 sn asılı kalan hakem isteği 10. saniyede kesilirdi.
- **30 sn'nin sonuna yaklaşırken** kalan süre 10 sn'den kısa olabilir. Sunucuya yine 10 sn bildirilir, isteği
  istemci kalan sürede keser; yoksa API isteği hiç çalıştırmadan reddederdi.
- **İlk 503 bekleyişi 0,5 sn**, yalnız oyunda. 429'da ve sonraki denemelerde eski üstel seri sürer.
- **Eval bundan etkilenmez.** Koşucu bütün rollerde sabırlı ayarı kullanır (23.12'den beri çağrı 240 sn, deneme 90 sn,
  503 bekleyişi 15 sn'den başlar; Gemma'da vaka sıranın sonuna gider):
  yavaş ama başarılı bir cevabı kesmek vakayı boşuna eksik bırakırdı.

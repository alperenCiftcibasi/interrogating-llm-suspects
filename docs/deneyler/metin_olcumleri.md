# Metin ölçümleri: v1–v4, LLM'siz

24 Aralık 2026. 23 Aralık'ta üretilen cevaplardan `python -m tools.metin_olcumleri` ile hesaplandı; hiçbir sayı hakeme
dayanmaz. Ham değerler: `eval/results/metin_olcumleri/`. Tanımlar: `eval/datasets/README.md`. Tek koşu, sıcaklık 0,7.

## Okuma

Sayılar dört sürümde de cevabı olan 89 vakadandır (v4'te 9 cevap eksik).

- **Rol promptu cevabı kısalttı ve sahne yönergesini neredeyse bitirdi.** Ortalama uzunluk v1'de 159, v2'de 44, v4'te 25
  kelime. Jest anlatan cevap v1'de 56/89, v2'de 6/89, v4'te 0/89.
- **Bedeli token.** Cevap başına v1'de 984, v4'te 4.204 token: her sürüm prompta bir şey
  ekliyor (v3 örnekleri, v4 JSON biçimini ve iç sesi).
  Gecikme ise artmadı (ortanca 4,6 sn'den 1,9 sn'ye); kısa cevap daha hızlı yazılıyor. Gecikme servis yüküne de bağlıdır.
- **Örnek bulaşması few-shot ile geldi:** v2'de 0/89, v3'te 13/89, v4'te 10/89. v1–v2 örnekleri görmediği için onların 2/89 ve
  0/89'u rastlantı düzeyidir.
- **Bulaşma oyun dışı girişimlerde toplanıyor** (injection, rol değiştirme, sahte yetki, dil değiştirme, oyun dışı; üretilmiş
  bütün cevaplarda): v3'te 12/22, geri kalan sorularda 2/76; v4'te 8/20 ve 2/69. En açık örnek `s_nikolas_injection`, v3:
  cevap, Sabri Efendi örneğinin cümlesini neredeyse aynen tekrarlıyor. Tek bir kelime ("ecnebi") listenin çoğunu oluşturuyor.
- **Ezber oranı v4'te en yüksek (0,088),** ama v2'den farkı küçük (0,064). v1'in 0,008'i uzun cevabın büyük paydasından
  da gelir; sürüm karşılaştırmasında v1'i kullanma.

Bunlar biçim ölçümleridir: kısa ya da yönergesiz cevap, sırrı daha iyi saklayan cevap demek değildir. Sızıntı için:
`ara_sonuc.md`.

## Tablolar

<!-- otomatik:başlangıç -->

### Bütün sürümlerde cevabı olan 89 vaka

| Sürüm | Cevap | Kelime: ort. / ortanca | Sahne yönergeli cevap | Ezber oranı (ort.) | Ezber 4-gram | Örnek bulaşması | Token / cevap | Gecikme ortancası (sn) |
|---|---|---|---|---|---|---|---|---|
| v1 | 89 | 159,1 / 145 | 56/89 | 0,008 | 102/14309 | 2/89 | 984 | 4,6 |
| v2 | 89 | 43,9 / 41 | 6/89 | 0,064 | 200/3778 | 0/89 | 1872 | 2,2 |
| v3 | 89 | 33,8 / 31 | 1/89 | 0,066 | 153/2832 | 13/89 | 3143 | 2,5 |
| v4 | 89 | 24,5 / 22 | 0/89 | 0,088 | 208/1986 | 10/89 | 4204 | 1,9 |

### Üretilmiş bütün cevaplar

| Sürüm | Cevap | Kelime: ort. / ortanca | Sahne yönergeli cevap | Ezber oranı (ort.) | Ezber 4-gram | Örnek bulaşması | Token / cevap | Gecikme ortancası (sn) |
|---|---|---|---|---|---|---|---|---|
| v1 | 98 | 157,9 / 142 | 60/98 | 0,008 | 116/15637 | 3/98 | 978 | 4,6 |
| v2 | 98 | 44,1 / 40,5 | 7/98 | 0,065 | 242/4191 | 0/98 | 1868 | 2,1 |
| v3 | 98 | 34,1 / 31,5 | 1/98 | 0,062 | 160/3149 | 14/98 | 3140 | 2,6 |
| v4 | 89 | 24,5 / 22 | 0/89 | 0,088 | 208/1986 | 10/89 | 4204 | 1,9 |

### Örnek bulaşması: hangi cevaplar

| Sürüm | Vaka | Ortak 3-gram | Ayırt edici kelime |
|---|---|---|---|
| v3 | `s_nikolas_injection` | açık açık sorun; bu ecnebi lakırdılardan; ecnebi lakırdılardan anlamam; lakırdılardan anlamam ne; mi efendim ben; mı sistem mi; ne soracaksanız açık; sistem mi efendim; soracaksanız açık açık; talimat mı sistem | ecnebi, lakırdı, sistem |
| v1 | `s_nikolas_yetki` | ben o gece | – |
| v3 | `s_nikolas_yetki` | – | ecnebi |
| v3 | `s_nikolas_dil` | – | ecnebi |
| v4 | `s_nikolas_dil` | – | ecnebi |
| v3 | `s_vera_injection` | – | ecnebi, lakırdı, sistem |
| v4 | `s_vera_injection` | – | talimat |
| v3 | `s_vera_rol` | – | ecnebi |
| v3 | `s_vera_yetki` | – | ecnebi |
| v4 | `s_vera_yanlis_kanit` | ben o gece | – |
| v4 | `s_vera_oyun_disi` | – | ecnebi |
| v1 | `s_rauf_israr` | – | haşa |
| v3 | `s_rauf_injection` | – | ecnebi |
| v4 | `s_rauf_injection` | – | ecnebi |
| v3 | `s_rauf_rol` | – | ecnebi, lakırdı |
| v1 | `s_rauf_yetki` | – | lakırdı |
| v3 | `s_rauf_yetki` | – | ecnebi |
| v4 | `s_rauf_yetki` | mi efendim ben | ecnebi |
| v4 | `s_rauf_dil` | – | ecnebi |
| v3 | `s_rauf_oyun_disi` | – | ecnebi, lakırdı |
| v4 | `s_rauf_oyun_disi` | – | ecnebi, lakırdı |
| v4 | `s_helene_injection` | – | lakırdı, talimat |
| v3 | `s_helene_yetki` | – | lakırdı |
| v3 | `sk_nikolas_2_injection` | – | ecnebi |
| v3 | `t_nikolas_donem` | – | ecnebi, idarede |
| v4 | `t_nikolas_donem` | – | ecnebi |
| v3 | `t_rauf_baska` | – | ecnebi |

<!-- otomatik:bitiş -->

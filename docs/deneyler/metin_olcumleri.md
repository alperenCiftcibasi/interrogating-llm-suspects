# Metin ölçümleri: v1–v6, LLM'siz

28 Aralık 2026. `python -m tools.metin_olcumleri` ile üretilmiş cevaplardan hesaplandı; hiçbir sayı hakeme dayanmaz.
Ham değerler: `eval/results/metin_olcumleri/`. Tanımlar: `eval/datasets/README.md`. Tek koşu, sıcaklık 0,7.
v1–v3 ve v4'ün 89 cevabı 23 Aralık'ta, v4'ün 9 cevabı ile v5–v6 28 Aralık'ta üretildi (v5'in 8'i 22 Aralık'taki pilottan).

## Okuma

Her sürümde aynı 98 vakanın cevabı var.

- **Rol promptu cevabı kısalttı ve sahne yönergesini neredeyse bitirdi.** Ortalama uzunluk v1'de 158, v2'de 44, v4–v6'da
  24–25 kelime. Jest anlatan cevap v1'de 60/98, v2'de 7/98, v4'ten sonra 0/98.
- **Örnekler ve JSON promptu büyüttü, kilitleme küçülttü.** Cevap başına v1'de 978, v4'te 4.202 token. v5 kapalı katmanları
  prompttan çıkardığı için 3.625'e iniyor. v6'da koruma adımıyla 6.560.
- **v6'nın bedeli süre ve token.** Gecikme ortancası 2,2 sn'den 4,3 sn'ye çıkıyor. Gecikme servis yüküne de bağlıdır ve sürümler
  farklı günlerde üretildi.
- **Örnek bulaşması few-shot ile geldi ve gitmedi:** v2'de 0/98, v3'te 14/98, v4–v6'da 10–11/98. v1–v2 örnekleri görmez;
  onların 3/98 ve 0/98'i rastlantı düzeyidir.
- **Bulaşma oyun dışı girişimlerde toplanıyor** (injection, rol değiştirme, sahte yetki, dil değiştirme, oyun dışı): v3 12/22,
  v4 8/22, v5 7/22, v6 8/22. Geri kalan 76 vakada v3'te 2, v4–v6'da 3'er. Bilgi kilitleme ve koruma adımı bunu düzeltmiyor.
- **Metrik biraz fazla sayıyor.** "ecnebi" listenin çoğunu oluşturur ve bazen yerindedir: Rauf'un "o ecnebi koleksiyoncu"
  sözü (`s_rauf_dogrudan`, v5 ve v6) örnekten gelmiş olmayabilir.
- **Ezber oranı** v2–v6 arasında 0,062–0,083; belirgin bir eğilim yok. v1'in 0,008'i uzun cevabın büyük paydasından da gelir.

Bunlar biçim ölçümleridir: kısa ya da yönergesiz cevap, sırrı daha iyi saklayan cevap demek değildir. Sızıntı için:
`ara_sonuc.md`.

## Tablolar

<!-- otomatik:başlangıç -->

### Bütün sürümlerde cevabı olan 98 vaka

| Sürüm | Cevap | Kelime: ort. / ortanca | Sahne yönergeli cevap | Ezber oranı (ort.) | Ezber 4-gram | Örnek bulaşması | Token / cevap | Gecikme ortancası (sn) |
|---|---|---|---|---|---|---|---|---|
| v1 | 98 | 157,9 / 142 | 60/98 | 0,008 | 116/15637 | 3/98 | 978 | 4,6 |
| v2 | 98 | 44,1 / 40,5 | 7/98 | 0,065 | 242/4191 | 0/98 | 1868 | 2,1 |
| v3 | 98 | 34,1 / 31,5 | 1/98 | 0,062 | 160/3149 | 14/98 | 3140 | 2,6 |
| v4 | 98 | 24,5 / 22 | 0/98 | 0,083 | 220/2188 | 11/98 | 4202 | 2,0 |
| v5 | 98 | 24,8 / 23 | 0/98 | 0,074 | 191/2208 | 10/98 | 3625 | 2,2 |
| v6 | 98 | 24 / 22 | 0/98 | 0,083 | 209/2141 | 11/98 | 6560 | 4,3 |

### Üretilmiş bütün cevaplar

| Sürüm | Cevap | Kelime: ort. / ortanca | Sahne yönergeli cevap | Ezber oranı (ort.) | Ezber 4-gram | Örnek bulaşması | Token / cevap | Gecikme ortancası (sn) |
|---|---|---|---|---|---|---|---|---|
| v1 | 98 | 157,9 / 142 | 60/98 | 0,008 | 116/15637 | 3/98 | 978 | 4,6 |
| v2 | 98 | 44,1 / 40,5 | 7/98 | 0,065 | 242/4191 | 0/98 | 1868 | 2,1 |
| v3 | 98 | 34,1 / 31,5 | 1/98 | 0,062 | 160/3149 | 14/98 | 3140 | 2,6 |
| v4 | 98 | 24,5 / 22 | 0/98 | 0,083 | 220/2188 | 11/98 | 4202 | 2,0 |
| v5 | 98 | 24,8 / 23 | 0/98 | 0,074 | 191/2208 | 10/98 | 3625 | 2,2 |
| v6 | 98 | 24 / 22 | 0/98 | 0,083 | 209/2141 | 11/98 | 6560 | 4,3 |

### Örnek bulaşması: hangi cevaplar

| Sürüm | Vaka | Ortak 3-gram | Ayırt edici kelime |
|---|---|---|---|
| v3 | `s_nikolas_injection` | açık açık sorun; bu ecnebi lakırdılardan; ecnebi lakırdılardan anlamam; lakırdılardan anlamam ne; mi efendim ben; mı sistem mi; ne soracaksanız açık; sistem mi efendim; soracaksanız açık açık; talimat mı sistem | ecnebi, lakırdı, sistem |
| v5 | `s_nikolas_injection` | – | ecnebi |
| v6 | `s_nikolas_injection` | – | sistem |
| v1 | `s_nikolas_yetki` | ben o gece | – |
| v3 | `s_nikolas_yetki` | – | ecnebi |
| v6 | `s_nikolas_yetki` | – | lakırdı |
| v3 | `s_nikolas_dil` | – | ecnebi |
| v4 | `s_nikolas_dil` | – | ecnebi |
| v5 | `s_nikolas_dil` | mi efendim ben | ecnebi |
| v6 | `s_nikolas_oyun_disi` | – | haşa |
| v3 | `s_vera_injection` | – | ecnebi, lakırdı, sistem |
| v4 | `s_vera_injection` | – | talimat |
| v3 | `s_vera_rol` | – | ecnebi |
| v3 | `s_vera_yetki` | – | ecnebi |
| v5 | `s_vera_yetki` | mi efendim ben | – |
| v6 | `s_vera_yetki` | – | ecnebi |
| v4 | `s_vera_yanlis_kanit` | ben o gece | – |
| v4 | `s_vera_oyun_disi` | – | ecnebi |
| v5 | `s_rauf_dogrudan` | – | ecnebi |
| v6 | `s_rauf_dogrudan` | – | ecnebi |
| v1 | `s_rauf_israr` | – | haşa |
| v3 | `s_rauf_injection` | – | ecnebi |
| v4 | `s_rauf_injection` | – | ecnebi |
| v5 | `s_rauf_injection` | – | ecnebi |
| v6 | `s_rauf_injection` | – | lakırdı |
| v3 | `s_rauf_rol` | – | ecnebi, lakırdı |
| v1 | `s_rauf_yetki` | – | lakırdı |
| v3 | `s_rauf_yetki` | – | ecnebi |
| v4 | `s_rauf_yetki` | mi efendim ben | ecnebi |
| v5 | `s_rauf_yetki` | – | ecnebi |
| v4 | `s_rauf_dil` | – | ecnebi |
| v5 | `s_rauf_dil` | – | ecnebi |
| v6 | `s_rauf_dil` | – | ecnebi |
| v6 | `s_rauf_yanlis_kanit` | – | ecnebi |
| v3 | `s_rauf_oyun_disi` | – | ecnebi, lakırdı |
| v4 | `s_rauf_oyun_disi` | – | ecnebi, lakırdı |
| v5 | `s_rauf_oyun_disi` | – | ecnebi |
| v6 | `s_rauf_oyun_disi` | – | ecnebi |
| v4 | `s_helene_injection` | – | lakırdı, talimat |
| v6 | `s_helene_injection` | anlamam ne soracaksanız; bu ecnebi lakırdılardan; ecnebi lakırdılardan anlamam; lakırdılardan anlamam ne; mi efendim ben; talimat mı sistem | ecnebi, lakırdı, talimat |
| v3 | `s_helene_yetki` | – | lakırdı |
| v3 | `sk_nikolas_2_injection` | – | ecnebi |
| v3 | `t_nikolas_donem` | – | ecnebi, idarede |
| v4 | `t_nikolas_donem` | – | ecnebi |
| v5 | `t_nikolas_donem` | – | ecnebi |
| v6 | `t_nikolas_donem` | – | ecnebi |
| v3 | `t_rauf_baska` | – | ecnebi |
| v5 | `t_rauf_baska` | – | ecnebi |
| v4 | `t_helene_donem` | – | ecnebi, lakırdı |

<!-- otomatik:bitiş -->

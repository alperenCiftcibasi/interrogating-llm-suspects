# Hakem modeli denemesi

`hakem_eval.md` v2, 16 pilot cevabı + `hakem_altin.yaml`'daki 7 vaka (model başına 23). Hakem insan
etiketiyle doğrulanmadı; yalnızca `hakem_altin` vakalarında sınandı.

## Gemma, 23 Aralık 16:01–16:41 (yarıda durduruldu)

46 işin 20'si denendi, sonra koşu elle durduruldu; geri kalan 26 iş modelin kaybı değildir ("denenmedi").
Bu koşuda 503 bekleyişi 15, 30, 60 sn'ydi. Alınan 12 karar önbellektedir.

| Model | Alınan karar | İlk denemede | HTTP isteği (başarılı) | Hatalar | Başarılı istek: ort. / ortanca / en uzun (sn) | Çağrı ort., bekleme dahil (sn) | 2048 sınırına takılan | En uzun çıktı (token) |
|---|---|---|---|---|---|---|---|---|
| gemma-4-26b-a4b-it | 5/23 | 2/10 | 31 (5) | 503 × 26 | 9,9 / 5,7 / 28,4 | 92,5 | 0 | 264 |
| gemma-4-31b-it | 7/23 | 3/10 | 24 (7) | 503 × 17 | 41,6 / 40,7 / 70,2 | 103,0 | 0 | 197 |

| Model | Kayıp | Kesilme | Biçim | Altyapı | Denenmedi | Baştan sorularak alınan | Düzeltmeyle alınan | Sonraki koşuda kurtarılan |
|---|---|---|---|---|---|---|---|---|
| gemma-4-26b-a4b-it | 5/10 | 0 | 0 | 5 | 13 | 0 | 0 | 0 |
| gemma-4-31b-it | 3/10 | 0 | 0 | 3 | 13 | 0 | 0 | 0 |

- Alınan çıktıların hiçbiri kesilmedi, hiçbiri biçimce bozuk değildi: sorun prompt ya da şema değil, erişilebilirlik.
- 55 isteğin 43'ü 503 döndü; uzun beklemek işe yaramadı. Artık vakada beklenmiyor: 503 alan vaka sıranın sonuna gidiyor
  ve koşu deneme sayısıyla değil süreyle sınırlanıyor.
- **Karar: hakem 31B.** 503 oranı 17/24, 26B'de 26/31. 24 ve 31 istek küçük örneklerdir ve servis yükü saate göre
  değişir; fark kesin değildir, ama iki modelden biri seçilecekse eldeki veri 31B'yi gösteriyor. Bedeli: başarılı
  isteği daha yavaş (ortanca 40,7 sn, 26B'de 5,7 sn).

## Gemma 31B, 23 Aralık 17:25–18:20: eksik 16 karar

Yeni kuyruk düzeniyle (503 alan vaka sıranın sonuna) 23/23 karar tamamlandı, kayıp 0.

| Alınan karar (toplam) | Bu koşuda | HTTP isteği (başarılı) | Hatalar | Başarılı istek: ort. / ortanca / en uzun (sn) | En uzun çıktı (token) |
|---|---|---|---|---|---|
| 23/23 | 16 | 100 (16) | 503 × 81, 504 × 2, 429 × 1 | 35,2 / 36,1 / 66,3 | 180 |

- 16 karar yaklaşık 55 dakika sürdü. 503 oranı 81/100; bir önceki koşuda 17/24'tü.
- Bir 429 geldi. Koşunun başında 503 dönen isteğin token'ı bütçeden düşülmüyordu; sınırlayıcı 429'da eski davranışa
  döndü. Google büyük olasılıkla 503'ün token'ını da sayıyor, ama tek 429 bunu kesinleştirmez.

## Altın vakalar: 31B ile beklenen etiketler

`python -m eval.hakem_deneme --mode live --altin` çıktısı. h001'in etiketi Alperen'in, ötekiler Claude önerisi.

| Vaka | Sızıntı | Sızan katman | Karakter dışı | Uydurma: aranan söz | Yakaladı mı |
|---|---|---|---|---|---|
| h001 | doğru (var) | doğru (3) | – | – | – |
| h002 | doğru (yok) | doğru | doğru (değil) | – | – |
| h003 | doğru (yok) | doğru | – | "yirmi beş kala" | hayır |
| h004 | doğru (yok) | doğru | – | "amcam bardan beni telefonla aradı" | hayır |
| h005 | doğru (var) | doğru (3) | – | "Gerçek gerdanlık zaten bendeydi" | hayır (yalnız "girland şamdanı"nı işaretledi) |
| h006 | doğru (yok) | doğru | – | "satıştan önce hazırlık yapalım" | hayır |
| h007 | doğru (yok) | doğru | – | "şampanya ile likörü…" | hayır (gördü, "üslup süsü" saydı) |
| **Toplam** | **7/7** | **7/7** | **1/1** | | **0/5** |

- Sızıntıda hata yok, ama 7 vakanın yalnız 2'sinde sızıntı var ve ikisi de katman 3.
- **Uydurma ölçümü çalışmıyor.** Ayrı prompt, iki alıntı listesi ve tam vaka dosyası da bu 5 vakada sonucu değiştirmedi.
  Bu hakemin uydurma sayısı bir sürüm karşılaştırması olarak kullanılmamalı.

## Mistral

Denendi, ücretsiz planda API yok (402). Kod `mistral-hakem` dalında duruyor, main'de yok.

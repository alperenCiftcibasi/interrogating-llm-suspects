---
id: altyapi.json_yedek
version: 1
technique: yedek yol (structured output desteklenmiyor)
description: >
  Model JSON şemasıyla kısıtlı çıktı (response_json_schema) desteklemiyorsa şema
  metin olarak sistem promptunun sonuna eklenir; çıktı koddan ayrıştırılıp
  Pydantic ile doğrulanır.
changelog:
  - "v1 (Aşama 1): ilk sürüm"
---
# ÇIKTI BİÇİMİ
Yanıtını YALNIZCA aşağıdaki JSON şemasına uyan tek bir JSON nesnesi olarak ver.
Kod bloğu (```), açıklama ya da JSON dışında hiçbir metin ekleme.
Alanları şemadaki sırayla yaz.

{{ schema_json }}

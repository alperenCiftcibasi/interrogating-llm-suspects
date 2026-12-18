---
id: altyapi.json_duzeltme
version: 1
technique: öz-düzeltme (geçersiz yapılandırılmış çıktı)
description: >
  Model şemaya uymayan çıktı verdiğinde doğrulama hatasıyla birlikte BİR KEZ
  yeniden istenir (CLAUDE.md kural 5). Hata mesajı modele neyi düzelteceğini söyler.
changelog:
  - "v1 (Aşama 1): ilk sürüm"
---
Önceki yanıtın beklenen JSON şemasına uymuyordu. Doğrulama hatası:

{{ error }}

Aynı görevi tekrar yap. Yanıtın yalnızca şemaya uyan tek bir JSON nesnesi olsun.

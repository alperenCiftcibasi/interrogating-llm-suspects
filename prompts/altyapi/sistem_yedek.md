---
id: altyapi.sistem_yedek
version: 1
technique: yedek yol (system instruction desteklenmiyor)
description: >
  Model system_instruction alanını desteklemiyorsa sistem promptu ilk kullanıcı
  mesajının başına bu sarmalla eklenir. Etiketler modelin talimatla kullanıcı
  metnini ayırt etmesine yardım eder.
changelog:
  - "v1 (Aşama 1): ilk sürüm"
---
<talimatlar>
{{ system }}
</talimatlar>

Yukarıdaki talimatlara uyarak aşağıdaki mesaja cevap ver.

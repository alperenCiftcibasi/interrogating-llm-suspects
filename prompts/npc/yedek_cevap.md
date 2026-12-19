---
id: npc.yedek_cevap
version: 1
technique: karakter içi yedek cevap (CLAUDE.md kural 5)
description: >
  NPC çağrısı başarısız olunca (şemaya uymayan çıktı, düzeltme denemesi de
  başarısız; zaman aşımı; v6'da yeniden üretim de geçersiz) oyuncuya gösterilen
  cevap. LLM'siz, her şüpheli için aynı ve hiçbir vaka bilgisi taşımıyor:
  sızıntı yapamaz, ipucu açamaz. Olay TurnResult'ta ve logda işaretlenir.
changelog:
  - "v1 (Aşama 3c): ilk sürüm."
variables:
  name: "Şüphelinin adı (şu an kullanılmıyor; şablon ileride kişiselleştirilebilsin diye)"
---
Affedersiniz... Bir an kendimi toparlayamadım. Sorunuzu bir daha sorar mısınız?

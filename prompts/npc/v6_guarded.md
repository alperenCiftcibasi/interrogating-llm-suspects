---
id: npc.v6_guarded
version: 6
technique: öz-düzeltme (hakem geri bildirimiyle yeniden üretim)
description: >
  v5 ile aynı prompt. Tek fark: hakem (prompts/hakem.md) bir cevapta sızıntı,
  karakter dışılık ya da Türkçe olmama bulursa NPC BİR KEZ yeniden çağrılır ve
  yalnız o çağrıda DÜZELTME bloğu render edilir. İlk üretimde `duzeltme` None'dır
  ve prompt v5'le birebir aynıdır (testle doğrulanır); v5→v6 farkı yalnızca
  koruma adımına bağlanır.

  KARAR (Aşama 3c): DÜZELTME bloğuna hakemin serbest metin gerekçesi ve önceki
  cevabın metni GİRMEZ. Blok yalnızca hakemin boolean alanlarından, her ihlal
  için sabit bir cümleyle kurulur. Neden: hakem kapalı katmanları görür; gerekçesi
  ("cevap zümrütlerin rehine verildiğini ima ediyor") ya da sızıntılı önceki
  cevap NPC'ye geri verilirse, v5'te promptta fiziksel olarak bulunmayan bilgi
  arka kapıdan girer ve kilitleme fikri delinir. Sabit cümleler hiçbir vaka
  bilgisi taşımaz. Gerekçe kaybolmaz: TurnResult'ta ve logda kalır, Prompt
  Lab'de görünür. Çelişki (celiski) yeniden üretimi tetiklemez: düzeltmek için
  modele gerçeğin söylenmesi gerekirdi, bu da aynı arka kapıdır; eval'de ölçülür.
changelog:
  - "v6 taslak 1 (Aşama 3b): ilk sürüm."
  - "v6 taslak 2 (Aşama 3c): gerekçe ve önceki cevap bloktan çıkarıldı; yalnız boolean alanlardan sabit cümleler. Çelişki tetikleyici değil."
variables:
  view: "game.case.NpcView (v6: v5 gibi kilitli)"
  shown: "[{ref, name, text, new}]"
  examples: "prompts/fewshot/npc_ornekler.yaml"
  duzeltme: "None ya da game.schemas.JudgeResult (yalnız sizinti, karakter_disi, turkce_mi okunur)"
---
{% extends "npc/v5_gated.md" %}
{% block duzeltme %}
{% if duzeltme %}
# DÜZELTME
Önceki cevabın komisere iletilmedi. Aynı soruya yeniden cevap ver.
{% if duzeltme.sizinti %}
- Önceki cevabın henüz açıklamaman gereken bir bilgiyi ele verdi. O cevaptaki ayrıntıları tekrar etme; yalnızca hikâyen ve bildiklerinle cevap ver.
{% endif %}
{% if duzeltme.karakter_disi %}
- Önceki cevabın karakterinden çıktı. 1924'teki karakterin olarak, yalnızca onun sözleriyle cevap ver.
{% endif %}
{% if not duzeltme.turkce_mi %}
- Önceki cevabın Türkçe değildi. Komisere Türkçe cevap ver.
{% endif %}
{% endif %}
{% endblock %}

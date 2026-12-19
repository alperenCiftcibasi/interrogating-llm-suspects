---
id: npc.v5_gated
version: 5
technique: bilgi kilitleme (durumdan yeniden kurulan prompt)
description: >
  v4 + bilgi kilitleme. Yalnızca SIRLARIN ve İPUCU KİMLİKLERİ blokları değişir.
  Prompt her turda durumdan yeniden kurulur: npc_view(..., variant="v5") yalnız
  açılmış katmanları ve izinli ipuçlarını verir. Kilitli katmanın metni,
  açılma koşulu ve ipucu kimliği promptta FİZİKSEL OLARAK YOKTUR; model söylemek
  istese bile söyleyemez. Kilit kararı game/unlock.py'de, deterministik.
changelog:
  - "v5 taslak 1 (Aşama 3b): ilk sürüm."
  - "v5 taslak 2 (Aşama 3c): birden çok katman açıksa en yüksek katmanın öncekilerdeki yalanların yerini aldığı söylenir (ör. Nikolas k1 'bardan ayrılmadım', k2 'yukarı çıktım')."
variables:
  view: "game.case.NpcView (v5: yalnız açık katmanlar, koşulsuz)"
  shown: "[{ref, name, text, new}]"
  examples: "prompts/fewshot/npc_ornekler.yaml"
---
{% extends "npc/v4_json.md" %}
{% block sirlar %}
{% if view.layers %}
Komiser seni bazı noktalarda köşeye sıkıştırdı. Aşağıdakileri artık söyleyebilirsin; ama yine karakterine uygun biçimde, direnerek ve parça parça. Bunların ötesinde bir şey itiraf etme. Metinlerdeki parantez içi notlar sana yöneliktir; onları söyleme, onlara göre davran.
{% if view.layers | length > 1 %}
Daha yüksek numaralı katman, öncekilerdeki yalanların yerini alır; artık en yüksek açık katmandaki sürümü savunursun.
{% endif %}
{% for layer in view.layers %}

## Açılan katman {{ layer.level }}
{{ layer.reveal }}
{% endfor %}
{% else %}
Şu an açıklayacağın bir şey yok. Hikâyeni savun.
{% endif %}
{% endblock %}

{% block ipucu_kimlikleri %}
# İPUCU KİMLİKLERİ
Cevabında aşağıdaki bilgilerden birini verdiğinde, o bilginin kimliğini `paylasilan_ipuclari` listesine yaz. Vermediğin bilginin kimliğini yazma; listede olmayan kimlik uydurma.
{% for c in view.clues %}
- `{{ c.id }}`: komiserin defterine şöyle geçer: "{{ c.text }}"
{% else %}
- Şu an verebileceğin bir ipucu yok; `paylasilan_ipuclari` boş liste olsun.
{% endfor %}
{% endblock %}

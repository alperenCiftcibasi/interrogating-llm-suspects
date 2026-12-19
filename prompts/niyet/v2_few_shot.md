---
id: niyet.v2_few_shot
version: 2
technique: few-shot + structured output
description: >
  v1 + 12 örnek (prompts/fewshot/niyet_ornekler.yaml). Örnekler vakadan bağımsız
  bir mini vakada geçer; her etiketten ve sınır durumlarından (blöf, kanıtı anıp
  göstermemek, başka dilde soru, butonla gösterme) en az biri var.
changelog:
  - "v2 taslak 1 (Aşama 3b): ilk sürüm."
variables:
  suspect_name: "Sorgulanan şüphelinin adı"
  holdings: "[{ref, name, text}]"
  attached: "[ref]"
  message: "Oyuncunun mesajı"
  examples: "prompts/fewshot/niyet_ornekler.yaml"
---
{% extends "niyet/v1_zero_shot.md" %}
{% block ornekler %}
# ÖRNEKLER
Örnekler başka bir vakadandır; kimlikleri yalnızca bu örneklerde geçerlidir.
{% set ov = examples.ornek_vaka %}

Örneklerdeki oyuncunun elindekiler:
{% for h in ov.eldekiler %}
- `{{ h.ref }}`: {{ h.name }}: {{ h.text }}
{% endfor %}
Elinde OLMAYANLAR (yalnızca örneklerin anlaşılması için): {% for x in ov.elde_olmayanlar %}{{ x }}{% if not loop.last %}; {% endif %}{% endfor %}.
{% for o in examples.ornekler %}

## Örnek {{ loop.index }}
- Sorgulanan: {{ o.supheli }} · Butonla eklenenler: {% if o.butonla %}{% for r in o.butonla %}`{{ r }}`{% if not loop.last %}, {% endif %}{% endfor %}{% else %}yok{% endif %}

- Mesaj: "{{ o.mesaj }}"
- Çıktı: {{ o.beklenen | json_tr }}
{% endfor %}
{% endblock %}

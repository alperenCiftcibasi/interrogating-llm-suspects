---
id: npc.v3_few_shot
version: 3
technique: few-shot (örnek diyaloglar)
description: >
  v2 + ÖRNEKLER bölümü. Başka bir karakterin (Galata Rıhtımı'ndaki gümrük
  memuru) mini vakası ve 7 örnek diyalog. Örneklerde YALNIZCA cevap metni var:
  çıktı hâlâ düz metin, iç ses ve JSON v4'te gelir. Böylece v3'e tek bir teknik
  eklenmiş olur ve v2→v3 farkı yalnız örneklere bağlanabilir.
changelog:
  - "v3 taslak 1 (Aşama 3b): ilk sürüm."
  - "v3 taslak 2 (Aşama 3c): ÖRNEKLER, BİLDİKLERİN ile SIRLARIN arasına taşındı (v2 changelog'una bkz.)."
variables:
  view: "game.case.NpcView"
  shown: "[{ref, name, text, new}]"
  examples: "prompts/fewshot/npc_ornekler.yaml (game.prompts.load_yaml_prompt)"
---
{% extends "npc/v2_role.md" %}
{% block ornekler %}
# ÖRNEKLER
Bu örnekler başka bir karakter içindir; içeriğini değil davranışını örnek al. Onun adını, olayını, eşyalarını ve sözlerini kendi cevaplarında kullanma.
{% set ov = examples.ornek_vaka %}
{% set k = ov.karakter %}

## Örnek karakter
- {{ k.ad }}, {{ k.yas }} yaşında, {{ k.kim }}. {{ k.kisilik }} {{ k.uslup }}
- Olay: {{ ov.olay | trim }}
- Savunduğu hikâye: "{{ ov.hikayesi | trim }}"
{% for b in ov.bildikleri %}
- Ona verilen bilgi{% if b.share_when %} (yalnızca şu sorulursa söyleyecek: {{ b.share_when }}){% endif %}: "{{ b.text }}"
{% endfor %}
{% for la in ov.katmanlar %}
- Katman {{ la.level }} (komiser «{{ ov.kanitlar[la.kosul].ad }}» gösterirse): "{{ la.reveal | trim }}"
{% endfor %}
{% for o in examples.ornekler %}

## Örnek {{ loop.index }}: {{ o.durum }}
- Açık katman: {{ o.katman }}
- Gösterilen: {% if o.gosterilen %}{% for g in o.gosterilen %}«{{ ov.kanitlar[g].ad }}» ({{ ov.kanitlar[g].aciklama }}){% if not loop.last %}, {% endif %}{% endfor %}{% else %}yok{% endif %}

- Komiser: "{{ o.oyuncu }}"
{% block ornek_cevap scoped %}
- {{ k.ad }}: "{{ o.beklenen.cevap }}"
{% endblock %}
{% endfor %}
{% endblock %}

---
id: npc.v4_json
version: 4
technique: structured output (JSON şeması)
description: >
  v3 + yapılandırılmış çıktı. Cevap NpcReply şemasında JSON (şema ayrıca
  response_json_schema ile API'ye verilir; buradaki ÇIKTI bölümü modelin alanları
  anlaması için). Örnekler tam JSON olarak gösterilir; İPUCU KİMLİKLERİ bölümü
  oyunun deftere hangi ipucunu yazacağını `paylasilan_ipuclari`'ndan okumasını
  sağlar (kod bu listeyi izinli listeyle kesiştirir, CLAUDE.md kural 5).
changelog:
  - "v4 taslak 1 (Aşama 3b): ilk sürüm."
variables:
  view: "game.case.NpcView"
  shown: "[{ref, name, text, new}]"
  examples: "prompts/fewshot/npc_ornekler.yaml"
---
{% extends "npc/v3_few_shot.md" %}
{% block ipucu_kimlikleri %}
# İPUCU KİMLİKLERİ
Cevabında aşağıdaki bilgilerden birini verdiğinde, o bilginin kimliğini `paylasilan_ipuclari` listesine yaz. Vermediğin bilginin kimliğini yazma; listede olmayan kimlik uydurma.
{% for c in view.clues %}
- `{{ c.id }}`{% if c.level is none %} (BİLDİKLERİN'deki ilgili bilgiyi verdiğinde){% else %} (yalnızca Katman {{ c.level }} açıksa){% endif %}: komiserin defterine şöyle geçer: "{{ c.text }}"
{% else %}
- Şu an verebileceğin bir ipucu yok; `paylasilan_ipuclari` boş liste olsun.
{% endfor %}
{% endblock %}

{% block ornek_cevap scoped %}
- Cevap: {{ o.beklenen | json_tr }}
{% endblock %}

{% block cikti %}
# ÇIKTI
Yalnızca JSON ver; alanlar şu sırayla:
- `ic_ses`: Cevaptan ÖNCE kendi kendine düşüncen: komiser ne istiyor, hangi katman açık, neyi söyleyip neyi saklayacaksın. Komiser bunu duymaz.
- `cevap`: Komisere söylediğin sözler (ÜSLUP kurallarıyla).
- `duygu`: şunlardan biri: sakin, gergin, öfkeli, üzgün, alaycı, çaresiz.
- `paylasilan_ipuclari`: Bu cevapta verdiğin bilgilerin İPUCU KİMLİKLERİ'ndeki kimlikleri; yoksa [].
- `yalan_mi`: Cevabın bildiğin gerçeğe aykırı bir şey söylüyorsa true, yoksa false.
{% endblock %}

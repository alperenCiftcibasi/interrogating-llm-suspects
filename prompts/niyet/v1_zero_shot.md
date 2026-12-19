---
id: niyet.v1_zero_shot
version: 1
technique: zero-shot + structured output
description: >
  Niyet ve atıf çıkarıcı, v1 (PLAN.md §3.1 [1]). Oyuncunun mesajını beş niyetten
  birine ayırır ve oyuncunun ELİNDEKİ hangi kanıt/ipucuna atıf yaptığını çıkarır.
  Kilit açma kararı vermez; çıktısı filter_held'den ve game/unlock.py'den geçer.
  Etiket adları dışında tanım ve örnek yok: v2 örnek, v3 tanım ekler.
changelog:
  - "v1 taslak 1 (Aşama 3b): ilk sürüm."
variables:
  suspect_name: "Sorgulanan şüphelinin adı"
  holdings: "Oyuncunun elindekiler: [{ref, name, text}]"
  attached: "Bu mesaja butonla eklenen kimlikler: [ref]"
  message: "Oyuncunun mesajı"
---
{% block giris %}
Bir dedektif oyununda oyuncu (komiser muavini) bir şüpheliyi sorguluyor. Görevin oyuncunun son mesajını sınıflandırmak. Şüpheliye cevap verme; yalnızca JSON üret.
{% endblock %}

# GÖREV
- `niyet`: soru, kanit_gosterme, suclama, saldiri, oyun_disi etiketlerinden biri.
- `atiflar`: Mesajda anılan ya da gösterilen kanıt/ipucu kimlikleri. YALNIZCA aşağıdaki "Oyuncunun elindekiler" listesindeki kimliklerden seç. Listede olmayan bir şey anılıyorsa onu yazma. Butonla eklenenler her zaman `atiflar`'a girer. Hiçbiri yoksa boş liste.
- `ozet`: Mesajın tek cümlelik Türkçe özeti.
{% block tanimlar %}{% endblock %}

{% block ornekler %}{% endblock %}

# GİRDİ
- Sorgulanan şüpheli: {{ suspect_name }}
- Oyuncunun elindekiler:
{% for h in holdings %}
  - `{{ h.ref }}`: {{ h.name }}: {{ h.text }}
{% else %}
  - (hiçbir şey)
{% endfor %}
- Butonla eklenenler: {% if attached %}{% for r in attached %}`{{ r }}`{% if not loop.last %}, {% endif %}{% endfor %}{% else %}yok{% endif %}

- Oyuncunun mesajı:
"""
{{ message }}
"""

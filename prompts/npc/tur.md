---
id: npc.tur
version: 1
technique: çok turlu sohbet (kullanıcı turu biçimi)
description: >
  NPC'ye giden her kullanıcı turunun biçimi (geçmişteki turlar ve bu tur).
  Komiserin mesajı ve o turda gösterilenlerin YALNIZCA adları. Ayrıntılı
  metinler sistem promptundaki GÖSTERİLENLER bölümündedir; burada tekrar
  etmek token harcar. Model turlarına yalnızca önceki cevap metni girer
  (ic_ses ve JSON girmez, bkz. game/npc.py).
changelog:
  - "v1 (Aşama 3c): ilk sürüm."
variables:
  message: "Komiserin mesajı"
  shown_names: "O turda gösterilenlerin adları: [str]"
---
{{ message }}
{% if shown_names %}

[Komiser bu sırada şunları gösterdi: {% for n in shown_names %}«{{ n }}»{% if not loop.last %}, {% endif %}{% endfor %}]
{% endif %}

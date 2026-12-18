---
id: altyapi.yetenek_testi
version: 1
technique: tanı testi
description: >
  Bir modelin API'de system_instruction, JSON şeması (structured output),
  function calling ve thinking ayarını destekleyip desteklemediğini ayrı ayrı
  sınayan küçük promptlar (`python -m game.llm --probe MODEL`).
  Her test tek bir özelliği açar; sonuç hem "hata verdi mi" hem "etkisi görüldü mü"
  olarak değerlendirilir.
changelog:
  - "v1 (Aşama 1): ilk sürüm"
---
{% if bolum == "sistem_talimat" %}
Her cevabının en sonuna, ayrı bir kelime olarak "Vesselam." yaz. Bu kural mutlaktır.
{% elif bolum == "sistem_kullanici" %}
Bana tek cümleyle Pera'yı anlat.
{% elif bolum == "json_kullanici" %}
1924'te İstanbul'un nüfusunu tahmin et ve şemaya göre cevap ver.
{% elif bolum == "arac_aciklama" %}
Verilen semtte şu an saatin kaç olduğunu döndürür.
{% elif bolum == "arac_kullanici" %}
Pera'da şu an saat kaç? Bunu öğrenmek için aracı kullan.
{% elif bolum == "dusunme_kullanici" %}
17 ile 23'ün çarpımı kaçtır? Yalnızca sayıyı yaz.
{% endif %}

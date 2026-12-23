# Prompt önizlemeleri

`python -m tools.onizleme` ile üretilir; LLM çağrısı yoktur.

| Önizleme | Prompt | Karakter | Kelime | ~Token |
|---|---|---:|---:|---:|
| [vera_v1_k0](vera_v1_k0.md) | `npc.v1_zero_shot` v1 | 1529 | 192 | ~552 |
| [vera_v2_k0](vera_v2_k0.md) | `npc.v2_role` v2 | 4831 | 649 | ~1744 |
| [vera_v4_k0](vera_v4_k0.md) | `npc.v4_json` v4 | 10978 | 1466 | ~3962 |
| [vera_v5_k0](vera_v5_k0.md) | `npc.v5_gated` v5 | 9558 | 1290 | ~3450 |
| [nikolas_v5_k2](nikolas_v5_k2.md) | `npc.v5_gated` v5 | 11259 | 1515 | ~4064 |
| [niyet_v3_ornek](niyet_v3_ornek.md) | `niyet.v3_few_shot_tanimli` v3 | 8434 | 1121 | ~3044 |
| [hakem_ornek](hakem_ornek.md) | `hakem` v1 | 7471 | 1015 | ~2697 |
| [hakem_eval_ornek](hakem_eval_ornek.md) | `hakem_eval` v2 | 12392 | 1698 | ~4473 |
| [gerekce_ornek](gerekce_ornek.md) | `gerekce_degerlendirici` v2 | 5802 | 794 | ~2094 |

Token sayıları **yaklaşıktır**: Aşama 1'deki tek canlı ölçümle kalibre edildi
(`altyapi/deneme.md`, 122 girdi token'ı → 2.77 karakter/token).
JSON ve kimlik ağırlıklı metinlerde oran farklı olabilir. Kesin sayılar ilk canlı
çağrıların `usage_metadata`'sından okunacak; rapora yalnızca onlar girer.

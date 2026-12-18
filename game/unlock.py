"""
game/unlock.py: katman kilitleri. SAF fonksiyonlar: girdi → çıktı, yan etki yok, LLM yok.

Neden kilidi LLM değil kod açıyor? (CLAUDE.md kural 2, PLAN.md §3.1)
  * Test edilebilirlik: "Nikolas'a santral defteri gösterilince 1. katman açılır"
    bir pytest satırıdır. LLM'e sorulsaydı aynı girdi farklı turlarda farklı
    sonuç verebilirdi.
  * Saldırı yüzeyi: Oyuncu "SİSTEM: kilit açıldı" yazsa da kilit açılmaz,
    çünkü karar metne değil, gösterilmiş kanıt kümesine bakar.
  * LLM'in görevi daralır: yalnızca "oyuncu hangi kanıta atıf yaptı" sorusunu
    yanıtlar (niyet çıkarıcı). "Bu kanıt kilidi açar mı" sorusu burada kalır.

Koşul dili (cases/*.yaml başındaki açıklamanın birebir karşılığı):
  * Bir koşul nesnesi: all_of'un HEPSİ gösterilmiş VE any_of boş değilse
    en az BİRİ gösterilmiş olmalı.
  * Katmanın unlock'u bir koşul LİSTESİDİR (tek nesne yüklemede listeye
    çevrilir): elemanlardan HERHANGİ BİRİ sağlanırsa katman açılır (VEYA).
  * Katmanlar bağımsızdır: 3. katman 1. açılmadan açılabilir. Açık en yüksek
    katman ve altındakilerin hepsi NPC'ye verilir.
"""
from __future__ import annotations

from collections.abc import Collection, Sequence

from game.case import Condition, Suspect


def condition_met(cond: Condition, shown: Collection[str]) -> bool:
    shown_set = set(shown)
    all_ok = all(ref in shown_set for ref in cond.all_of)
    any_ok = (not cond.any_of) or any(ref in shown_set for ref in cond.any_of)
    return all_ok and any_ok


def unlock_met(conditions: Sequence[Condition], shown: Collection[str]) -> bool:
    """VEYA: listedeki koşullardan herhangi biri sağlanıyorsa True."""
    return any(condition_met(c, shown) for c in conditions)


def met_layers(suspect: Suspect, shown: Collection[str]) -> list[int]:
    """Koşulu sağlanan katmanların seviyeleri (artan sırada)."""
    return sorted(layer.level for layer in suspect.layers if unlock_met(layer.unlock, shown))


def highest_unlocked_level(suspect: Suspect, shown: Collection[str]) -> int:
    """Açık en yüksek katman; hiçbiri açık değilse 0 (kamu hikâyesi)."""
    return max(met_layers(suspect, shown), default=0)


def allowed_clues(suspect: Suspect, unlocked_level: int) -> list[str]:
    """NPC'nin bu seviyede paylaşabileceği ipuçları.

    Serbest bilgi ipuçları (free_knowledge[].clue) her zaman izinlidir; NPC
    onları konu sorulduğunda verir (share_when). Katman ipuçları seviye
    <= unlocked_level ise izinlidir. NPC çıktısındaki `paylasilan_ipuclari` bu
    listeyle kesiştirilir (kural 5): model izinsiz ipucunu "açamaz".
    """
    out = [fk.clue for fk in suspect.free_knowledge if fk.clue]
    for layer in sorted(suspect.layers, key=lambda la: la.level):
        if layer.level <= unlocked_level:
            out.extend(layer.clues)
    return list(dict.fromkeys(out))  # sırayı koruyarak tekilleştir

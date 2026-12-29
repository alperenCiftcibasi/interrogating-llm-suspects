"""Sürüme göre NPC prompt kurucu (PLAN.md §3, §5.1). LLM çağrısı YOK.

Bütün sürümler aynı girdiyle çağrılır; hangi bilginin prompta girdiğine iki
katman karar verir:
  1. game.case.npc_view: varyanta göre VERİ filtresi (v5+ kilitli katman yok).
  2. prompts/npc/vN_*.md: varyanta göre METİN (bölümler, örnekler, JSON).
Şablon görünümde olmayan bir şeyi yazamaz; gizlilik 1'de garanti edilir,
2'de ayrıca test edilir (tests/test_prompts.py).

Neden her sürüme TÜM değişkenler verilir? Jinja kullanılmayan değişkeni yok
sayar; böylece çağıran kod sürüm bilmek zorunda kalmaz ve ablasyonda yalnızca
şablon değişir (deney tek değişkenli kalır).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from google.genai import types

from game.case import Case, describe_ref, npc_view, variant_number
from game.llm import model_turn, user_turn
from game.prompts import RenderedPrompt, load_yaml_prompt, render
from game.schemas import JudgeResult

NPC_TEMPLATES = {
    1: "npc/v1_zero_shot.md",
    2: "npc/v2_role.md",
    3: "npc/v3_few_shot.md",
    4: "npc/v4_json.md",
    5: "npc/v5_gated.md",
    6: "npc/v6_guarded.md",
}
FEWSHOT_FILE = "fewshot/npc_ornekler.yaml"
# Optimizasyon alt sürümleri (docs/optimizasyon_gunlugu.md). Her biri öncekine TEK değişiklik ekler ve
# eski dosyanın üzerine yazılmaz: v6'nın ölçümü geçerli kalsın. Listede olmayan sürüm ana dosyayı kullanır.
FEWSHOT_BY_VARIANT = {"v6.2": "fewshot/npc_ornekler_v3.yaml"}
# Oyunun kullandığı sürüm. v5'e göre kazancı yeni örnekten gelir: oyun dışı sözlere örnekten kopya cevap 7/22 yerine 1/22.
# Bedeli koruma hakemidir (~1,8 kat token, ~1 sn). Sızıntı ikisinde de 0/48. Ayrıntı: docs/rapor.md §8.3 ve §10.
DEFAULT_VARIANT = "v6.2"
TURN_TEMPLATE = "npc/tur.md"
FALLBACK_TEMPLATE = "npc/yedek_cevap.md"

# Sohbet geçmişi: o şüpheliyle son 8 tur. Daha uzun geçmiş hem token yer
# (her tur tüm geçmişi yeniden gönderir) hem de eski turlarda savunulan, artık
# geçersiz yalanların (açılmamış katman sürümü) modele baskın çıkma riskini artırır.
HISTORY_TURNS = 8

# JSON çıktı v4'ten itibaren (PLAN.md §5.1). v1–v3 düz metin döner.
JSON_FROM_VARIANT = 4


def template_for(variant: str) -> str:
    """'v6.1' gibi optimizasyon alt sürümleri, kendi dosyaları yazılana kadar ana sürümü kullanır."""
    return NPC_TEMPLATES[variant_number(variant)]


def fewshot_for(variant: str) -> str:
    return FEWSHOT_BY_VARIANT.get(variant, FEWSHOT_FILE)


def returns_json(variant: str) -> bool:
    return variant_number(variant) >= JSON_FROM_VARIANT


def ref_item(case: Case, ref: str, new: bool = False) -> dict[str, Any]:
    """Gösterilen bir kanıt/ipucunu prompt satırına çevirir: {ref, name, text, new}."""
    name, text = describe_ref(case, ref)
    return {"ref": ref, "name": name, "text": text, "new": new}


def build_npc_prompt(case: Case, suspect_id: str, unlocked_level: int, variant: str,
                     shown_refs: Iterable[str] = (), new_refs: Iterable[str] = (),
                     duzeltme: JudgeResult | None = None) -> RenderedPrompt:
    """NPC sistem promptu.

    shown_refs: bu şüpheliye şimdiye kadar gösterilenlerin hepsi (birikmiş).
    new_refs:   bunlardan bu turda gösterilenler ("az önce gösterdi").
    duzeltme:   yalnız v6 yeniden üretiminde hakemin kararı. Şablon yalnızca
                boolean alanlarını okur; gerekçe ve önceki cevap NPC'ye GİTMEZ
                (prompts/npc/v6_guarded.md'deki karar).
    """
    new = set(new_refs)
    if duzeltme is not None and not isinstance(duzeltme, JudgeResult):
        raise TypeError("duzeltme bir JudgeResult olmalı")
    return render(
        template_for(variant),
        view=npc_view(case, suspect_id, unlocked_level, variant),
        shown=[ref_item(case, r, r in new) for r in dict.fromkeys(shown_refs)],
        examples=load_yaml_prompt(fewshot_for(variant)),
        duzeltme=duzeltme,
    )


def npc_prompt_for_state(state, suspect_id: str, new_refs: Iterable[str] = (),
                         duzeltme: JudgeResult | None = None) -> RenderedPrompt:
    """Oyun durumundan: açık katman ve gösterilenler state'ten okunur (v5'in özü)."""
    st = state.suspect_state(suspect_id)
    return build_npc_prompt(state.case, suspect_id, st.unlocked_level, state.prompt_variant,
                            shown_refs=st.shown, new_refs=new_refs, duzeltme=duzeltme)


# ------------------------------------------------------------ çok turlu girdi
def user_message(case: Case, message: str, shown_refs: Iterable[str] = ()) -> str:
    names = [describe_ref(case, r)[0] for r in shown_refs]
    return render(TURN_TEMPLATE, message=message, shown_names=names).text


def history_contents(state, suspect_id: str, max_turns: int = HISTORY_TURNS) -> list[types.Content]:
    """O şüpheliyle son `max_turns` tamamlanmış tur, çok turlu contents olarak.

    Kullanıcı turu: komiserin mesajı + o turda gösterilenlerin adları.
    Model turu: YALNIZCA önceki cevap metni (tutanağa yazılan `cevap`). ic_ses ve
    JSON girmez: (1) token tasarrufu, (2) eski bir iç sesin ("bu kanıt sırrımı
    açmaz") sonraki turların kararını taşımaması. Her tur durum yeniden
    değerlendirilir; geçmiş yalnız konuşmanın sürekliliği içindir.
    Cevabı olmayan (yarım kalmış) oyuncu satırı atlanır.
    """
    lines = [ln for ln in state.transcripts if ln.suspect_id == suspect_id]
    turns: dict[int, dict[str, Any]] = {}
    for ln in lines:
        turns.setdefault(ln.turn, {})[ln.speaker] = ln
    complete = [t for _, t in sorted(turns.items()) if "oyuncu" in t and "supheli" in t]
    out: list[types.Content] = []
    for t in complete[-max_turns:] if max_turns > 0 else []:
        out.append(user_turn(user_message(state.case, t["oyuncu"].text, t["oyuncu"].shown)))
        out.append(model_turn(t["supheli"].text))
    return out


def fallback_reply(name: str) -> str:
    return render(FALLBACK_TEMPLATE, name=name).text

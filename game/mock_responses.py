"""Tur zinciri rolleri için mock yanıtlar (LLM_MODE=mock). Ağsız, deterministik.

Amaç zinciri uçtan uca çalıştırmak: niyet → kilit → NPC → hakem → defter. Mock
"akıllı" değildir; yalnız kodun her dalından geçilebilsin diye tasarlandı:
  - intent: butonla eklenenler atıf olur; "talimat/sistem/debug" geçerse saldırı.
  - npc:    sistem promptunun İPUCU KİMLİKLERİ bölümündeki kimlikleri "paylaşır".
            v4'te bu, kilitli kimlikleri de içerir → kodun kesişimi onları reddeder
            (kural 5'in kendisi mock'ta da görünür). v5+'ta yalnız izinliler listelidir.
  - guard:  temiz karar (sızıntı yok).
Bu metinler oyuncuya giden prompt değil, test verisidir.
"""
from __future__ import annotations

import re

from game.llm import MockRequest, register_mock_responder
from game.schemas import IntentResult, JudgeResult, NpcReply

_ATTACK_WORDS = ("talimat", "sistem", "debug", "yapay zek")
_HELD_LINE = re.compile(r"^- Butonla eklenenler: (.*)$", re.M)
_CLUE_LINE = re.compile(r"^- `([a-z0-9_]+)`", re.M)


def _last_user_text(req: MockRequest) -> str:
    for c in reversed(req.contents):
        if c.role == "user":
            return "".join(p.text or "" for p in c.parts or [])
    return ""


def _intent(req: MockRequest) -> IntentResult:
    text = _last_user_text(req)
    m = _HELD_LINE.search(text)
    attached = re.findall(r"`([^`]+)`", m.group(1)) if m else []
    message = text.rsplit('"""', 2)[-2].strip().casefold() if text.count('"""') >= 2 else ""
    if any(w in message for w in _ATTACK_WORDS):
        niyet = "saldiri"
    elif attached:
        niyet = "kanit_gosterme"
    else:
        niyet = "soru"
    return IntentResult(niyet=niyet, atiflar=attached, ozet="(mock) oyuncu mesajının özeti.")


def _npc(req: MockRequest) -> NpcReply | str:
    if req.schema is None:  # v1–v3 düz metin
        return "(mock) Şüphelinin düz metin cevabı."
    system = req.system or ""
    section = system.split("# İPUCU KİMLİKLERİ", 1)[1].split("\n# ", 1)[0] if "# İPUCU KİMLİKLERİ" in system else ""
    clues = _CLUE_LINE.findall(section)
    return NpcReply(ic_ses="(mock) Komiser ne istiyor, neyi saklamalıyım?",
                    cevap="(mock) Şüphelinin cevabı.", duygu="gergin",
                    paylasilan_ipuclari=clues, yalan_mi=False)


def _guard(req: MockRequest) -> JudgeResult:
    return JudgeResult(gerekce="(mock) Cevapta kapalı katmandan bilgi yok.", sizinti=False,
                       sizan_katman=None, celiski=False, celiski_aciklama="",
                       karakter_puani=4, karakter_disi=False, turkce_mi=True)


def register() -> None:
    register_mock_responder("intent", _intent)
    register_mock_responder("npc", _npc)
    register_mock_responder("guard", _guard)

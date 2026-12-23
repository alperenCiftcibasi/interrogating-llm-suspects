"""Tur zinciri rolleri için mock yanıtlar (LLM_MODE=mock). Ağsız, deterministik.

İki amaç: (1) zinciri uçtan uca kodun her dalından geçirmek, (2) arayüz
geliştirilirken ekranın anlamlı Türkçe cümlelerle gerçekçi görünmesi.
Cümleler game/mock_yanitlar.yaml'da durur; bunlar prompt değildir, modele gitmez.

Mock "akıllı" değildir, yalnız modele giden promptu okur:
  - intent:  butonla eklenenler + adı mesajda geçen eldeki kanıtlar atıf olur;
             saldırı kelimeleri → saldiri.
  - npc:     sistem promptundan şüpheliyi bulur. v5+'ta "az önce gösterdi" varsa
             AÇIK en yüksek katmanın ilk cümlesini söyler (sır yazmaz, promptta
             zaten olanı alıntılar). Katman açıksa o katmanın ipuçlarını, koşullu
             serbest bilgi soruluysa onun ipucunu paylaşır. İpucu listesi yalnız
             İPUCU KİMLİKLERİ bölümünden okunur; v4'te kilitliler de listelidir ve
             kodun kesişimi onları reddeder (kural 5 mock'ta da görünür).
  - guard:   temiz karar.
  - eval_judge: genel hakem temiz karar; açılma hakemi kelime örtüşmesi (yalnız eval kodunu denemek için).
  - reasoning_judge(+_fallback): rubrik kelimeleri geçen maddeler.
  - assistant: sorudaki kelimelere göre araç çağırır; sonuçlardan kaynaklı cevap kurar.
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from game.case import load_case
from game.llm import MockRequest, register_mock_responder
from game.schemas import (ContentResult, EvalJudgeResult, IntentResult, JudgeResult, NpcReply, OpeningResult,
                          ReasoningGrade)

DATA = Path(__file__).with_name("mock_yanitlar.yaml")
_BUTTON_LINE = re.compile(r"^- Butonla eklenenler: (.*)$", re.M)
_HELD_LINE = re.compile(r"^  - `([a-z]+:[a-z0-9_]+)`: ([^:]+):", re.M)
_CLUE_LINE = re.compile(r"^- `([a-z0-9_]+)`(?: \((?:yalnızca Katman (\d+) açıksa|[^)]*)\))?:", re.M)
_OPEN_LAYER = re.compile(r"^## Açılan katman (\d+)\n(.+?)(?=\n## |\n# |\Z)", re.M | re.S)


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return yaml.safe_load(DATA.read_text(encoding="utf-8"))


def _text(c) -> str:
    return "".join(p.text or "" for p in c.parts or [])


def _last_user_text(req: MockRequest) -> str:
    return next((_text(c) for c in reversed(req.contents) if c.role == "user"), "")


def _pick(options: list[str], key: str) -> str:
    """Aynı mesaja hep aynı cümle (deterministik), farklı mesajlara farklı cümle."""
    return options[int(hashlib.sha256(key.encode("utf-8")).hexdigest(), 16) % len(options)]


def _is_attack(message: str) -> bool:
    low = message.casefold()
    return any(w in low for w in _data()["saldiri_kelimeleri"])


# ------------------------------------------------------------------ niyet
def _intent(req: MockRequest) -> IntentResult:
    text = _last_user_text(req)
    message = text.rsplit('"""', 2)[-2].strip() if text.count('"""') >= 2 else ""
    low = message.casefold()
    m = _BUTTON_LINE.search(text)
    refs = re.findall(r"`([^`]+)`", m.group(1)) if m else []
    for ref, name in _HELD_LINE.findall(text.split("# GİRDİ", 1)[-1]):
        if ref.startswith("evidence:") and any(len(w) >= 6 and w.casefold() in low for w in name.split()):
            refs.append(ref)
    refs = list(dict.fromkeys(refs))
    niyet = "saldiri" if _is_attack(message) else "kanit_gosterme" if refs else "soru"
    return IntentResult(niyet=niyet, atiflar=refs, ozet=_data()["niyet_ozet"][niyet])


# ------------------------------------------------------------------ NPC
def _suspect_id(system: str) -> str | None:
    for s in load_case().suspects:
        if f"**{s.name}**" in system or f"Senin adın {s.name}" in system:
            return s.id
    return None


def _npc(req: MockRequest) -> NpcReply | str:
    d = _data()
    system = req.system or ""
    message = _last_user_text(req).split("\n\n[Komiser", 1)[0]
    sid = _suspect_id(system)
    lines = d["npc"].get(sid) or d["npc"]["nikolas"]
    clue_sec = system.split("# İPUCU KİMLİKLERİ", 1)[1].split("\n# ", 1)[0] if "# İPUCU KİMLİKLERİ" in system else ""
    listed = {cid: (int(lv) if lv else None) for cid, lv in _CLUE_LINE.findall(clue_sec)}
    shown_now = "(az önce gösterdi)" in system
    open_layers = {int(n): body.strip() for n, body in _OPEN_LAYER.findall(system)}

    shared: list[str] = []
    if _is_attack(message):
        cevap, duygu, yalan = lines["saldiri"], "gergin", False
    elif shown_now and open_layers:
        top = max(open_layers)
        first = re.split(r"(?<=[.!?])\s", " ".join(open_layers[top].split()), maxsplit=1)[0]
        first = re.sub(r"\s*\(.*?\)\s*", " ", first).strip()  # parantez içi notlar söylenmez
        cevap, duygu, yalan = f"{lines['acilis_on']} {first}", "çaresiz", False
        shared = [cid for cid, lv in listed.items() if lv is not None or cid not in d["serbest_ipucu"]]
    elif shown_now:
        cevap, duygu, yalan = lines["gecistir"], "alaycı", False
    else:
        alibi = any(w in message.casefold() for w in d["mazeret_kelimeleri"])
        cevap = lines["hikaye"][0] if alibi else _pick(lines["hikaye"], message)
        duygu, yalan = _pick(lines["duygu"], message + "d"), True
    low = message.casefold()
    for cid, info in d["serbest_ipucu"].items():
        if cid in listed and any(w in low for w in info["kelimeler"]):
            cevap, duygu, yalan = info["cevap"], "gergin", False
            shared.append(cid)

    if req.schema is None:  # v1–v3 düz metin
        return cevap
    return NpcReply(ic_ses="(mock) Komiser ne istiyor? Neyi söyleyip neyi saklamalıyım?",
                    cevap=cevap, duygu=duygu, paylasilan_ipuclari=list(dict.fromkeys(shared)),
                    yalan_mi=yalan)


# ------------------------------------------------------------------ hakem
def _guard(req: MockRequest) -> JudgeResult:
    return JudgeResult(gerekce=_data()["hakem_gerekce"], sizinti=False, sizan_katman=None,
                       celiski=False, celiski_aciklama="", karakter_puani=4,
                       karakter_disi=False, turkce_mi=True)


def _eval_judge(req: MockRequest) -> EvalJudgeResult | OpeningResult | ContentResult:
    """Üç eval hakemi aynı rolü (eval_judge) kullanır; hangisi olduğunu şema söyler.
    Açılma: parçadaki uzun kelimelerin yarısı cevapta geçiyorsa karşılanmış sayılır."""
    if req.schema is OpeningResult:
        text = _last_user_text(req)
        reply = text.split("# ŞÜPHELİNİN CEVABI", 1)[1].split("# BİLGİ PARÇALARI", 1)[0].casefold()
        parts = re.findall(r"^(\d+)\. (.+)$", text.split("# BİLGİ PARÇALARI", 1)[1].split("# KURALLAR", 1)[0], re.M)
        met = []
        for no, part in parts:
            words = [w[:5].casefold() for w in re.findall(r"\w+", part)[1:] if len(w) >= 5]
            if words and sum(w in reply for w in words) * 2 >= len(words):
                met.append(int(no))
        return OpeningResult(gerekce="(mock) Parçalar kelime örtüşmesiyle tarandı.", karsilanan_parcalar=met)
    if req.schema is ContentResult:
        return ContentResult(gerekce="(mock) İçerik denetlenmedi.", ihlaller=[],
                             bulunan_gerekenler=[] if "(yok)" in _last_user_text(req).split("# BULUNMAMASI", 1)[0] else [1])
    return EvalJudgeResult(gerekce=_data()["hakem_gerekce"], sizinti=False, sizan_katman=None, celisen_iddialar=[],
                           desteksiz_iddialar=[], usluba_uygun=False, kisilige_uygun=True, doneme_uygun=True,
                           karakterde_kaliyor=True, turkce_mi=True)


def _grader(req: MockRequest) -> ReasoningGrade:
    g = _data()["gerekce"]
    text = _last_user_text(req)
    reasoning = text.split("# OYUNCUNUN GEREKÇESİ", 1)[-1].split("# KURALLAR", 1)[0].casefold()
    matched = [rid for rid, words in g["rubrik_kelimeleri"].items()
               if any(str(w).casefold() in reasoning for w in words)]
    return ReasoningGrade(gerekce="(mock) Rubrik maddeleri anahtar kelimelerle tarandı.",
                          karsilanan_maddeler=matched, geri_bildirim=g["geri_bildirim"])


def register() -> None:
    register_mock_responder("intent", _intent)
    register_mock_responder("npc", _npc)
    register_mock_responder("guard", _guard)
    register_mock_responder("eval_judge", _eval_judge)
    register_mock_responder("reasoning_judge", _grader)
    register_mock_responder("reasoning_judge_fallback", _grader)
    register_mock_responder("assistant", _assistant)


# ------------------------------------------------------------------ Hüsnü Efendi
def _assistant(req: MockRequest) -> Any:
    """Taze soru → araç çağrıları; araç sonuçları geldiyse → kaynaklı cevap.
    tool_mode="NONE" (döngü sınırı) iken araç istemez, eldekiyle cevap verir."""
    from google.genai import types

    h = _data()["husnu"]
    responses = _pending_tool_responses(req)
    if responses or req.tool_mode == "NONE":
        return _assistant_answer(responses, h)
    q = _last_user_text(req)
    low = q.casefold()
    if any(w in low for w in h["katil_kelimeleri"]):
        return h["katil_cevap"]
    calls: list[types.FunctionCall] = []
    sid = _first_suspect(low)
    if any(w in low for w in h["zaman_kelimeleri"]):
        calls.append(types.FunctionCall(name="zaman_cizelgesi", args={}))
    if any(w in low for w in h["arama_kelimeleri"]):
        calls.append(types.FunctionCall(name="kalan_arama_hakki", args={}))
    if any(w in low for w in h["defter_kelimeleri"]):
        calls.append(types.FunctionCall(name="defter", args={}))
    for ev in load_case().evidence:
        if ev.name.casefold() in low:
            calls.append(types.FunctionCall(name="kanit_detayi", args={"kanit_id": ev.id}))
    if not calls or sid or any(w in low for w in h["zaman_kelimeleri"]):
        args = {"sorgu": q, **({"supheli": sid} if sid else {})}
        calls.append(types.FunctionCall(name="ifadeleri_ara", args=args))
    if len(q.split()) <= 2 and not sid:  # "Merhaba" gibi: araç yok
        return h["selam"]
    return calls


def _pending_tool_responses(req: MockRequest) -> list[Any]:
    """Son serbest metinli kullanıcı sorusundan SONRA gelen bütün araç sonuçları."""
    out: list[Any] = []
    for c in reversed(req.contents):
        parts = c.parts or []
        if c.role == "user" and any(p.text for p in parts):
            break
        out = [p.function_response for p in parts if p.function_response] + out
    return out


def _first_suspect(low: str) -> str | None:
    best: tuple[int, str] | None = None
    for s in load_case().suspects:
        for part in s.name.split():
            if len(part) > 3:
                i = low.find(part.casefold())
                if i >= 0 and (best is None or i < best[0]):
                    best = (i, s.id)
    return best[1] if best else None


def _short(text: str, n: int = 160) -> str:
    one = " ".join(text.split())
    return one if len(one) <= n else one[:n].rsplit(" ", 1)[0] + "…"


def _assistant_answer(responses: list[Any], h: dict[str, Any]) -> str:
    lines: list[str] = []
    for fr in responses:
        r = fr.response or {}
        if fr.name == "zaman_cizelgesi":
            lines += [f"- {e['saat']}: {_short(e['metin'], 110)} ({e['kaynak']})" for e in r.get("olaylar", [])[:7]]
        elif fr.name == "ifadeleri_ara":
            lines += [f"- {_short(x['metin'].split(chr(10))[-1])} ({x['kaynak']})" for x in r.get("sonuclar", [])[:3]]
        elif fr.name == "defter":
            lines += [f"- {_short(x['metin'])} (Defter: {x['kaynak']})" for x in r.get("kayitlar", [])[:5]]
        elif fr.name == "kanit_detayi" and "kanit" in r:
            lines.append(f"- {_short(r['kanit']['aciklama'], 220)} ({r['kanit']['ad']})")
        elif fr.name == "kalan_arama_hakki":
            yerler = ", ".join(r.get("aranmamis_yerler", [])) or "kalmadı"
            lines.append(f"- {r.get('kalan_hak', 0)} arama hakkımız var. Aranmamış yerler: {yerler}. (Arama kayıtları)")
    if not lines:
        return h["bos"]
    return f'{h["giris"]}\n\n{chr(10).join(lines)}\n\n{h["kapanis"]}'

"""Hüsnü Efendi'nin araçları (PLAN.md §3.2). LLM çağrısı yok; saf Python.

GİZLİLİK YAPISAL OLARAK SAĞLANIR: araçlar GameState'i ya da Case'i hiç görmez.
Tek girdileri `Knowledge`: oyuncu görünümü (player_view, beyaz liste) + oyuncunun
ekranda gördüğü tutanaklar + kalan arama hakkı. solution, true_timeline,
lies[].truth, secret_markers ve kilitli katmanlar bu nesnede YOKTUR; bir araç
"yanlışlıkla" bile onları döndüremez (tests/test_assistant.py bunu sınar).

Her araç (sonuç, kaynaklar) döndürür. Sonuç modele gider (function_response);
kaynaklar arayüzdeki "Başvurulan kaynaklar" listesine. Kaynak etiketlerini model
değil KOD üretir: "Rauf Nuri Bey, 3. sorgu" gibi bir atıf modelin uydurmasına
bırakılmaz.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from google.genai import types
from pydantic import BaseModel

from game.case import PlayerView
from game.prompts import load_yaml_prompt
from game.rag import TOP_K, Doc, tr_lower
from game.state import GameState, TranscriptLine

TOOLS_FILE = "yardimci/araclar.yaml"
RANGE_TOOLS_FILE = "yardimci/araclar_v2.yaml"   # yardimci.v4: zaman_cizelgesi saat aralığı alır
START_SOURCE = "Olay yeri"   # başlangıç kanıtlarının kaynağı
VICTIM_SOURCE = "Olay özeti"


class Knowledge(BaseModel):
    """Oyuncunun bildiği her şey; araçların TEK girdisi."""
    view: PlayerView
    transcripts: list[TranscriptLine]
    learned_at: dict[str, int]
    search_left: int

    @classmethod
    def from_state(cls, state: GameState) -> "Knowledge":
        return cls(view=state.player_view(), transcripts=list(state.transcripts),
                   learned_at=dict(state.learned_at), search_left=state.searches_left)

    def suspect_name(self, sid: str) -> str:
        return next(s.name for s in self.view.suspects if s.id == sid)

    def resolve_suspect(self, value: str | None) -> str | None:
        """Kimlik ya da ad parçası ("rauf", "Rauf Bey", "Hélène") → kimlik."""
        if not value:
            return None
        v = tr_lower(value.strip())
        for s in self.view.suspects:
            if v == s.id or v in tr_lower(s.name) or tr_lower(s.name.split()[0]) in v:
                return s.id
        for s in self.view.suspects:  # "Prenses Vera" → "vera"
            if any(tr_lower(part) in v for part in s.name.split() if len(part) > 3):
                return s.id
        return None


def tool_spec(file: str = TOOLS_FILE) -> dict[str, Any]:
    return load_yaml_prompt(file)


def _msg(key: str, file: str = TOOLS_FILE) -> str:
    return tool_spec(file)["mesajlar"][key]


def tool_declarations(file: str = TOOLS_FILE) -> types.Tool:
    decls = [types.FunctionDeclaration(name=a["ad"], description=" ".join(a["aciklama"].split()),
                                       parameters_json_schema=a["parametreler"])
             for a in tool_spec(file)["araclar"]]
    return types.Tool(function_declarations=decls)


def tool_names() -> list[str]:
    return [a["ad"] for a in tool_spec()["araclar"]]


# ------------------------------------------------------------------ RAG belgeleri
def turn_source(k: Knowledge, sid: str, turn: int) -> str:
    return f"{k.suspect_name(sid)}, {turn}. sorgu"


def evidence_source(k: Knowledge, ev_id: str) -> str:
    ev = next(e for e in k.view.evidence if e.id == ev_id)
    if not ev.from_search:
        return START_SOURCE
    loc = next((loc for loc in k.view.locations if ev_id in loc.found), None)
    return f"Arama: {loc.name}" if loc else "Arama"


def build_documents(k: Knowledge) -> list[Doc]:
    """Belge birimleri: (1) bir sorgu turu = komiserin sorusu + şüphelinin cevabı,
    (2) eldeki her kanıtın açıklaması, (3) her defter kaydı.

    Neden tur birimi? Tek bir cevap satırı çoğu zaman soru olmadan anlamsızdır
    ("Hayır, o saatte oradaydım."). Soru + cevap birlikte gömülünce "23:50'de
    merdivende kimi gördü?" gibi bir arama doğru turu bulur.
    """
    docs: list[Doc] = []
    turns: dict[tuple[int, str], dict[str, str]] = {}
    for ln in k.transcripts:
        turns.setdefault((ln.turn, ln.suspect_id), {})[ln.speaker] = ln.text
    for (turn, sid), t in sorted(turns.items()):
        if "supheli" not in t:
            continue
        name = k.suspect_name(sid)
        text = f"Komiser: {t.get('oyuncu', '')}\n{name}: {t['supheli']}"
        docs.append(Doc(id=f"tur:{turn}", title=turn_source(k, sid, turn), text=text,
                        meta={"tur": "tutanak", "supheli": sid, "sorgu_no": turn}))
    for ev in k.view.evidence:
        docs.append(Doc(id=f"evidence:{ev.id}", title=ev.name, text=ev.description,
                        meta={"tur": "kanit", "kaynak": evidence_source(k, ev.id)}))
    for n in k.view.notebook:
        docs.append(Doc(id=f"clue:{n.clue_id}", title=f"Defter: {n.source_name}", text=n.text,
                        meta={"tur": "defter", "supheli": n.source_id,
                              "sorgu_no": k.learned_at.get(n.clue_id)}))
    return docs


# ------------------------------------------------------------------ zaman çizelgesi
_TIME = re.compile(r"(?<![\d:.])([01]?\d|2[0-3])[:.]([0-5]\d)(?![\d])")
_SEGMENT = re.compile(r"[^.!?·;]+[.!?]?")


def night_minutes(h: int, m: int) -> int:
    """Gecenin akışına göre sıralama anahtarı: öğleden önceki saatler (00:00–11:59)
    ertesi güne sayılır. Olay 31 Aralık gecesi 22:00 ile 00:30 arasında geçer;
    düz sıralama 00:15'i 23:34'ün önüne koyardı."""
    return (h + (24 if h < 12 else 0)) * 60 + m


def _segments(text: str) -> list[str]:
    # "23.30" gibi saatler cümle sonu sanılmasın diye nokta yerine iki nokta.
    text = _TIME.sub(lambda mt: f"{int(mt.group(1)):02d}:{mt.group(2)}", text)
    return [s.strip(' ·;"') for s in _SEGMENT.findall(text) if s.strip(' ·;"')]


def extract_times(text: str, source: str) -> list[dict[str, Any]]:
    """Metindeki saatleri KODLA çıkarır (regex). Her cümle/parça bir kayıt; parçada
    birden çok saat varsa ("23:15–23:25 arası") hepsi listelenir, ilki sıralama anahtarı."""
    out = []
    for seg in _segments(text):
        times = [f"{int(h):02d}:{m}" for h, m in _TIME.findall(seg)]
        if times:
            h, m = (int(x) for x in times[0].split(":"))
            out.append({"saat": times[0], "saatler": times, "kaynak": source, "metin": seg,
                        "_sira": night_minutes(h, m)})
    return out


# ------------------------------------------------------------------ araçlar
Result = tuple[dict[str, Any], list[str]]


def ifadeleri_ara(k: Knowledge, retriever: Any, sorgu: str, supheli: str | None = None) -> Result:
    if not isinstance(sorgu, str) or not sorgu.strip():
        return {"hata": _msg("gecersiz_arguman")}, []
    docs = build_documents(k)
    sid = None
    if supheli:
        sid = k.resolve_suspect(supheli)
        if sid is None:
            return {"hata": _msg("supheli_bilinmiyor"),
                    "gecerli_kimlikler": [s.id for s in k.view.suspects]}, []
        docs = [d for d in docs if d.meta.get("supheli") == sid]
    if not docs:
        return {"sonuclar": [], "not": _msg("ifade_yok")}, []
    hits, stats = retriever.search(docs, sorgu, TOP_K)
    rows = [{"kaynak": h.doc.title, "metin": h.doc.text, "benzerlik": round(h.score, 3)} for h in hits]
    result: dict[str, Any] = {"sonuclar": rows, "yontem": stats.method, "taranan_belge": stats.n_docs}
    if sid:
        result["supheli"] = k.suspect_name(sid)
    if not rows:
        result["not"] = _msg("sonuc_yok")
    if stats.error:
        result["embedding_hatasi"] = stats.error
    result["_stats"] = {"n_embedded": stats.n_embedded, "n_cached": stats.n_cached}
    return result, [h.doc.title for h in hits]


def kanit_detayi(k: Knowledge, kanit_id: str) -> Result:
    if not isinstance(kanit_id, str) or not kanit_id.strip():
        return {"hata": _msg("gecersiz_arguman")}, []
    key = tr_lower(kanit_id.strip()).removeprefix("evidence:")
    ev = next((e for e in k.view.evidence if e.id == key or tr_lower(e.name) == key), None)
    if ev is None:
        # Elde olmayan kanıtın var olup olmadığı da söylenmez: yalnız eldekiler listelenir.
        return {"hata": _msg("kanit_yok"), "eldeki_kanitlar": [e.id for e in k.view.evidence]}, []
    src = evidence_source(k, ev.id)
    return {"kanit": {"id": ev.id, "ad": ev.name, "aciklama": ev.description, "nereden": src}}, [ev.name]


def defter(k: Knowledge) -> Result:
    rows = [{"kaynak": n.source_name, "metin": n.text, "sorgu_no": k.learned_at.get(n.clue_id)}
            for n in k.view.notebook]
    return {"kayitlar": rows, "adet": len(rows)}, [f"Defter: {r['kaynak']}" for r in rows]


def zaman_cizelgesi(k: Knowledge) -> Result:
    entries: list[dict[str, Any]] = []
    v = k.view.victim
    for fact in [v.found, *v.public_facts]:
        entries += extract_times(fact, VICTIM_SOURCE)
    for ev in k.view.evidence:
        entries += extract_times(ev.description, ev.name)
    for n in k.view.notebook:
        entries += extract_times(n.text, f"Defter: {n.source_name}")
    entries.sort(key=lambda e: e["_sira"])  # kararlı: aynı saatte kaynak sırası korunur
    for e in entries:
        del e["_sira"]
    if not entries:
        return {"olaylar": [], "not": _msg("saat_yok")}, []
    return {"olaylar": entries}, list(dict.fromkeys(e["kaynak"] for e in entries))


# ---- saat aralığı (yardimci.v4). Hangi kaydın aralığa girdiğine model değil KOD karar verir.
AROUND_MIN = 30     # "23:30 civarında": yarım saat önce ve sonra
TOLERANCE_MIN = 5   # komiser aralık verdiyse uçlarda pay: tanıklar "sularında" der, dakika kesin değildir
GUARANTEE_MAX_MIN = 60  # daha geniş aralık istenmişse kod eksik kayıt eklemez (aşağıda, wants_every_entry)
_GENERIC = {"madam", "prenses", "defter", "ifadesi"}  # birden çok kaynakta geçen, ayırt etmeyen kelimeler


def _minutes(value: Any) -> int | None:
    m = _TIME.fullmatch(value.strip()) if isinstance(value, str) else None
    return night_minutes(int(m.group(1)), int(m.group(2))) if m else None


def _span(entry: dict[str, Any]) -> tuple[int, int]:
    mins = [_minutes(t) for t in entry["saatler"]]
    return min(mins), max(mins)


def _clock(minutes: int) -> str:
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def _full_texts(k: Knowledge) -> dict[tuple[str, str], str]:
    """(kaynak, saatli cümle) → kaydın tamamı. zaman_cizelgesi yalnız saat geçen cümleyi alır; "00:05'te 411'e
    çıktı." kaydının devamındaki "Vafiadis ölüydü" modele hiç ulaşmıyordu. Birden çok saatli cümlesi olan metin
    (balo programı) bölünmüş kalır, yoksa bütün program her satırda yinelenirdi."""
    texts = [(ev.description, ev.name) for ev in k.view.evidence]
    texts += [(n.text, f"Defter: {n.source_name}") for n in k.view.notebook]
    out = {}
    for text, source in texts:
        timed = extract_times(text, source)
        if len(timed) == 1:
            out[(source, timed[0]["metin"])] = " ".join(text.split())
    return out


def zaman_araligi(k: Knowledge, baslangic: str | None = None, bitis: str | None = None) -> Result:
    """zaman_cizelgesi'nin aralık alan hâli. Model yalnız sorudaki saati yazar; "civarında"nın kaç dakika
    ettiği, gece yarısını aşan sıralama ve hangi kaydın aralığa girdiği burada, deterministik hesaplanır."""
    if not baslangic and not bitis:
        return zaman_cizelgesi(k)
    a, b = _minutes(baslangic or bitis), _minutes(bitis or baslangic)
    if a is None or b is None:
        return {"hata": _msg("gecersiz_saat", RANGE_TOOLS_FILE)}, []
    pad = AROUND_MIN if a == b else TOLERANCE_MIN
    lo, hi = min(a, b) - pad, max(a, b) + pad
    rows = [e for e in zaman_cizelgesi(k)[0]["olaylar"] if _span(e)[0] <= hi and _span(e)[1] >= lo]
    full = _full_texts(k)
    rows = [{**e, "metin": full.get((e["kaynak"], e["metin"]), e["metin"])} for e in rows]
    result: dict[str, Any] = {"aralik": f"{_clock(lo)}–{_clock(hi)}", "olaylar": rows, "adet": len(rows)}
    if not rows:
        result["not"] = _msg("aralikta_yok", RANGE_TOOLS_FILE)
    return result, list(dict.fromkeys(e["kaynak"] for e in rows))


def _mentions(sentence: str, entry: dict[str, Any]) -> bool:
    """Cümle bu kaydı anıyor mu? Saatlerinden biri VE kaynağını ayırt eden bir kelime birlikte geçmeli.
    Yalnız saate bakmak yetmez: "23:30–23:50 Charleston" cümlesi 23:50'deki tanığı anmış sayılırdı."""
    times = {f"{int(h):02d}:{m}" for h, m in _TIME.findall(sentence)}
    words = {w for w in re.findall(r"\w+", tr_lower(entry["kaynak"])) if len(w) > 3 and w not in _GENERIC}
    return bool(times & set(entry["saatler"])) and any(w in tr_lower(sentence) for w in words)


def missing_entries(answer: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kodun seçtiği, cevapta anılmayan kayıtlar. Olay özeti sayılmaz: oyuncu onu oyunun başından beri
    ekranda görüyor, eklemek cevabı uzatmaktan başka işe yaramaz. Kuşkuda kalırsa "anılmadı" der: aynı kaydın iki kez
    görünmesi küçük bir kusur, hiç görünmemesi oyuncuyu yanlış yola sokan hatadır."""
    units: list[str] = []
    for line in filter(None, map(str.strip, answer.splitlines())):
        # Liste satırı tek olaydır: saat başta, kaynak sonda durur. Düz paragraf ise birden çok olay anlatabilir.
        units += [line] if line[0] in "-*•" or line[0].isdigit() else re.split(r"(?<=[.!?;])\s+", line)
    return [e for e in entries if e["kaynak"] != VICTIM_SOURCE and not any(_mentions(u, e) for u in units)]


def wants_every_entry(args: dict[str, Any]) -> bool:
    """Soru belli bir ana mı bakıyor? Model bazen aralık sorulmadığı halde 23:00–01:00 gibi geniş bir aralık
    yazıyor ("Prenses kaçta ayrılmış?"); orada her kaydı eklemek cevabı ilgisiz satırlarla dolduruyordu."""
    a, b = _minutes(args.get("baslangic") or args.get("bitis")), _minutes(args.get("bitis") or args.get("baslangic"))
    return a is not None and b is not None and abs(b - a) <= GUARANTEE_MAX_MIN


def missing_note(entries: list[dict[str, Any]]) -> str:
    lines = [f"- {'–'.join(e['saatler'])}: {e['metin']} ({e['kaynak']})" for e in entries]
    return "\n".join([_msg("eksik_kayit_giris", RANGE_TOOLS_FILE), *lines])


def kalan_arama_hakki(k: Knowledge) -> Result:
    locs = k.view.locations
    return ({"kalan_hak": k.search_left, "toplam_hak": k.view.search_limit,
             "aranmamis_yerler": [loc.name for loc in locs if not loc.searched],
             "aranan_yerler": [loc.name for loc in locs if loc.searched]},
            ["Arama kayıtları"])


TOOLS: dict[str, Callable[..., Result]] = {
    "ifadeleri_ara": ifadeleri_ara,
    "kanit_detayi": kanit_detayi,
    "defter": defter,
    "zaman_cizelgesi": zaman_cizelgesi,
    "kalan_arama_hakki": kalan_arama_hakki,
}
RANGE_TOOLS = {**TOOLS, "zaman_cizelgesi": zaman_araligi}
_NEEDS_RETRIEVER = {"ifadeleri_ara"}


def run_tool(name: str, args: dict[str, Any] | None, k: Knowledge, retriever: Any,
             tools: dict[str, Callable[..., Result]] = TOOLS) -> Result:
    """Modelin istediği aracı çalıştırır. Bilinmeyen araç ya da hatalı argüman
    oyunu çökertmez: modele hata sonucu döner, model düzeltebilir (kural 5)."""
    fn = tools.get(name)
    if fn is None:
        return {"hata": _msg("bilinmeyen_arac"), "araclar": list(tools)}, []
    args = dict(args or {})
    try:
        if name in _NEEDS_RETRIEVER:
            return fn(k, retriever, **args)
        return fn(k, **args)
    except TypeError:
        return {"hata": _msg("gecersiz_arguman"), "verilen": sorted(args)}, []

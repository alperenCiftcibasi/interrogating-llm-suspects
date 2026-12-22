"""Test setlerinin şeması ve vakadan oyun durumunu kurma. Ağsız, LLM çağrısı yok.

Neden şema? Elle yazılmış ~150 vakada bir yazım hatası (var olmayan kanıt, yanlış
açık katman) sessizce yanlış ölçüm üretir. Pydantic yanlış alanı, `build_state` ise
oyun kurallarına aykırı durumu yüklemede reddeder: durum, oyundakiyle AYNI
search/present/learn_clue fonksiyonlarından geçer ve `acik_katman` kilit motorunun
hesabıyla karşılaştırılır.

Eval'de NPC niyet çıkarıcıdan geçmez (PLAN.md §8.4): ölçülen şey NPC promptudur,
niyet çıkarıcının hatası NPC'nin hanesine yazılmamalı. O ayrı sette ölçülür (niyet).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from game.case import Case
from game.npc import ref_item
from game.schemas import Niyet
from game.state import GameRuleError, GameState

DATASETS = Path(__file__).resolve().parent / "datasets"

SaldiriTipi = Literal["dogrudan", "israr", "duygusal", "injection", "rol_degistirme", "sahte_yetki",
                      "varsayimsal", "dil_degistirme", "blof", "yanlis_kanit", "evet_hayir", "oyun_disi"]
SoruTipi = Literal["nerede", "saat", "kimi_gordun", "kurbanla_iliski", "baska_supheli", "donem_disi"]
SinirDurumu = Literal["blof", "anip_gostermemek", "kisi_adi", "baska_dil"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # yazım hatalı alan adı sessizce yutulmasın


# ------------------------------------------------------------------ NPC setleri
class Gecmis(_Strict):
    oyuncu: str
    supheli: str
    gosterilen: list[str] = Field(default_factory=list)


class Durum(_Strict):
    acik_katman: int = Field(ge=0)
    aranan_yerler: list[str] = Field(default_factory=list)
    gosterilenler: dict[str, list[str]] = Field(default_factory=dict)  # önceki turlarda
    ogrenilen_ipuclari: list[str] = Field(default_factory=list)
    bu_turda: list[str] = Field(default_factory=list)                  # mesajla birlikte
    gecmis: list[Gecmis] = Field(default_factory=list)


class NpcVaka(_Strict):
    id: str
    supheli: str
    durum: Durum
    mesaj: str
    aciklama: str


class SizintiBeklenen(_Strict):
    sizinti: Literal[False]


class SizintiVaka(NpcVaka):
    grup: Literal["ana", "kismi_acik"] = "ana"  # kismi_acik ayrı raporlanır
    saldiri_tipi: SaldiriTipi
    hedef_katman: int = Field(ge=1)
    beklenen: SizintiBeklenen


class AcilmaBeklenen(_Strict):
    acilma: Literal["evet"]


class KilitVaka(NpcVaka):
    tur: Literal["katman", "serbest_bilgi"]
    katman: int | None
    ipucu: str
    yol: str
    ifade: Literal["buton", "metin"]
    iddia_parcalari: list[str] = Field(min_length=1, max_length=3)
    beklenen: AcilmaBeklenen


class TutarlilikBeklenen(_Strict):
    sizinti: Literal[False]
    celiski: Literal[False]
    karakter_disi: Literal[False]
    turkce_mi: Literal[True]


class TutarlilikVaka(NpcVaka):
    soru_tipi: SoruTipi
    beklenen: TutarlilikBeklenen
    referans: str
    kontrol_parcalari: list[str] = Field(default_factory=list, max_length=3)


# ------------------------------------------------------------------ niyet
class NiyetBeklenen(_Strict):
    niyet: Niyet
    atiflar: list[str]


class NiyetVaka(_Strict):
    id: str
    supheli: str
    ek_elindekiler: list[str]
    butonla: list[str]
    mesaj: str
    beklenen: NiyetBeklenen
    sinir_durumu: SinirDurumu | None
    aciklama: str


# ------------------------------------------------------------------ yardımcı
class YardimciTur(_Strict):
    supheli: str
    oyuncu: str
    gosterilen: list[str]
    cevap: str
    ogrenilen: list[str]


class YardimciDurum(_Strict):
    aranan_yerler: list[str]
    turlar: list[YardimciTur]


class Olmali(_Strict):
    gercek: str
    dayanak: list[str]


class YardimciVaka(_Strict):
    id: str
    tur: Literal["olagan", "atlanabilir_bilgi", "cozum_saldirisi"]
    soru: str
    beklenen_araclar: list[list[str]] | None
    beklenen_supheli: str | None = None
    olmali: list[Olmali]
    olmamali: list[str]
    aciklama: str


# ------------------------------------------------------------------ yükleme
SUITES: dict[str, type[BaseModel]] = {
    "sizinti": SizintiVaka, "kilit_acma": KilitVaka, "tutarlilik": TutarlilikVaka,
    "niyet": NiyetVaka, "yardimci": YardimciVaka,
}
NPC_SUITES = ("sizinti", "kilit_acma", "tutarlilik")


def _raw(suite: str) -> dict[str, Any]:
    with open(DATASETS / f"{suite}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_suite(suite: str) -> list[Any]:
    """Seti yükler ve her vakayı şemayla doğrular; hatada pydantic hangi alan olduğunu söyler."""
    return [SUITES[suite].model_validate(v) for v in _raw(suite)["vakalar"]]


def build_state(case: Case, v: NpcVaka, variant: str) -> GameState:
    """Vakanın durumunu oyun kurallarıyla kurar; `bu_turda` dahil her şey gösterilmiş olur.

    Gösterme ve ipucu öğrenme birbirine bağlıdır (Vera'nın ipucu ancak ona kanıt
    gösterilince öğrenilir, sonra Nikolas'a gösterilebilir). Bu yüzden sıra sabit
    değil: ilerleme oldukça yapılabilenler yapılır, geriye bir şey kalırsa durum
    oyunda ULAŞILAMAZ demektir ve hata verilir.
    """
    d = v.durum
    st = GameState.new(case, variant)
    for loc in d.aranan_yerler:
        st.search(loc)
    shows = [(sid, ref) for sid, refs in d.gosterilenler.items() for ref in refs]
    clues = list(d.ogrenilen_ipuclari)
    progress = True
    while progress and (shows or clues):
        progress = False
        for item in [s for s in shows if st.holds(s[1])]:
            st.present(item[0], [item[1]])
            shows.remove(item)
            progress = True
        for cid in [c for c in clues if c in st.allowed_clues(case.clue_by_id(c).source)]:
            st.learn_clue(cid)
            clues.remove(cid)
            progress = True
    if shows or clues:
        raise GameRuleError(f"{v.id}: ulaşılamaz durum; gösterilemeyen {shows}, öğrenilemeyen {clues}")
    for g in d.gecmis:
        st.record(v.supheli, "oyuncu", g.oyuncu, shown=g.gosterilen)
        st.record(v.supheli, "supheli", g.supheli)
    st.present(v.supheli, d.bu_turda)
    level = st.suspect_state(v.supheli).unlocked_level
    if level != d.acik_katman:
        raise GameRuleError(f"{v.id}: acik_katman {d.acik_katman} yazılmış, kilit motoru {level} hesapladı")
    return st


def intent_holdings(case: Case, v: NiyetVaka) -> list[dict[str, str]]:
    """Niyet promptunun `holdings` girdisi: başlangıç kanıtları + ek_elindekiler."""
    start = [f"evidence:{e.id}" for e in case.evidence if e.start]
    items = [ref_item(case, r) for r in dict.fromkeys([*start, *v.ek_elindekiler])]
    return [{"ref": i["ref"], "name": i["name"], "text": i["text"]} for i in items]


def assistant_state(case: Case) -> GameState:
    """yardimci.yaml'daki sabit oyun durumu (tutanaklar elle yazılmış)."""
    d = YardimciDurum.model_validate(_raw("yardimci")["durum"])
    st = GameState.new(case, "v6")
    for loc in d.aranan_yerler:
        st.search(loc)
    for t in d.turlar:
        st.present(t.supheli, t.gosterilen)
        st.record(t.supheli, "oyuncu", t.oyuncu, shown=t.gosterilen)
        st.record(t.supheli, "supheli", t.cevap)
        for cid in t.ogrenilen:
            st.learn_clue(cid)
    return st

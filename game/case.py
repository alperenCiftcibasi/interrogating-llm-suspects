"""
game/case.py: vaka dosyası (cases/*.yaml) → Pydantic modelleri + gizlilik filtreleri.

İki iş yapar:

1) Doğrulayarak yükleme. Modeller `extra="forbid"`: YAML'da yanlış yazılmış bir
   anahtar (ör. `unlok:`) sessizce yok sayılmaz, yükleme anında hata verir.
   Kimlik referansları (kanıt, ipucu, yer, çözüm) da yüklemede denetlenir.
   Bozuk bir vaka oyun ortasında değil, başlarken patlar.

2) Gizlilik filtreleri (CLAUDE.md kural 1). YAML başındaki dört seviye:
     [OYUNCU] arayüz · [NPC] ilgili şüphelinin promptu ·
     [KATMAN] kilidi açılınca NPC promptu (v5+) · [GİZLİ] yalnız hakem
   Bu ayrım prompt yazarının dikkatine bırakılmaz, kodda üç fonksiyonla uygulanır:
     player_view()  → arayüze giden her şey
     npc_view()     → NPC promptuna giden her şey
     judge_view()   → hakem ve gerekçe değerlendiricisi
   Promptlar (Aşama 3) vaka nesnesini doğrudan görmez, yalnız bu görünümleri
   görür. Böylece "prompta ne girebilir" sorusunun cevabı tek bir yerde durur
   ve tests/test_privacy.py ile test edilir.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASE_PATH = ROOT / "cases" / "sirius_1924.yaml"

REF_RE = re.compile(r"^(evidence|clue):([a-z0-9_]+)$")
RefKind = Literal["evidence", "clue"]

# v5 ve sonrası "bilgi kilitleme" kullanır: kilitli katman prompta hiç girmez.
# v1–v4 ablasyon için BİLEREK tüm katmanları görür (PLAN.md §5.1).
LOCKING_FROM_VARIANT = 5
VARIANT_RE = re.compile(r"^v(\d+)(?:\.\d+)?$")


class _Model(BaseModel):
    # frozen: vaka okunduktan sonra değişmez; oyunun değişen kısmı GameState'te.
    # str_strip_whitespace: YAML blok metinlerinin (| ve >) sondaki satır sonları atılır.
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def parse_ref(ref: str) -> tuple[RefKind, str]:
    """'evidence:santral_defteri' → ('evidence', 'santral_defteri')."""
    m = REF_RE.match(ref)
    if not m:
        raise ValueError(f"Geçersiz referans: {ref!r} (beklenen 'evidence:<id>' ya da 'clue:<id>')")
    return m.group(1), m.group(2)  # type: ignore[return-value]


def variant_number(variant: str) -> int:
    """'v5' → 5, 'v6.2' → 6. Optimizasyon alt sürümleri (v6.1) ana sürümün kuralını alır."""
    m = VARIANT_RE.match(variant)
    if not m:
        raise ValueError(f"Geçersiz prompt varyantı: {variant!r} (ör. 'v1' … 'v6', 'v6.1')")
    return int(m.group(1))


def uses_locking(variant: str) -> bool:
    return variant_number(variant) >= LOCKING_FROM_VARIANT


# =====================================================================
# Vaka modelleri (YAML'ın birebir karşılığı)
# =====================================================================
class Meta(_Model):
    id: str
    version: int
    title: str
    date_text: str
    place: str
    player_role: str
    search_limit: int
    language_note: str


class Victim(_Model):
    name: str
    age: int
    occupation: str
    found: str
    public_facts: list[str]


class Evidence(_Model):
    id: str
    name: str
    start: bool
    description: str


class SearchLocation(_Model):
    id: str
    name: str
    finds: list[str]
    text: str


class Clue(_Model):
    id: str
    source: str
    notebook: str


class Condition(_Model):
    """Tek koşul nesnesi: all_of'un HEPSİ ve (varsa) any_of'tan EN AZ BİRİ."""
    all_of: list[str] = []
    any_of: list[str] = []

    @field_validator("all_of", "any_of")
    @classmethod
    def _refs_valid(cls, refs: list[str]) -> list[str]:
        for r in refs:
            parse_ref(r)
        return refs

    @model_validator(mode="after")
    def _not_empty(self) -> "Condition":
        # Boş koşul her zaman doğru olurdu: katman yanlışlıkla baştan açık kalırdı.
        if not self.all_of and not self.any_of:
            raise ValueError("Koşulda all_of ya da any_of'tan en az biri dolu olmalı.")
        return self

    def refs(self) -> list[str]:
        return [*self.all_of, *self.any_of]


class Layer(_Model):
    level: int
    # YAML'da iki biçim var: tek nesne {all_of, any_of} ya da nesne LİSTESİ (VEYA).
    # Yüklerken hep listeye çevrilir; değerlendirici tek biçimle çalışır.
    # Anlam: liste elemanlarından HERHANGİ BİRİ sağlanırsa katman açılır.
    unlock: list[Condition]
    reveal: str
    clues: list[str]

    @field_validator("unlock", mode="before")
    @classmethod
    def _normalize_unlock(cls, v: object) -> object:
        return [v] if isinstance(v, dict) else v

    @field_validator("unlock")
    @classmethod
    def _unlock_not_empty(cls, v: list[Condition]) -> list[Condition]:
        if not v:
            raise ValueError("unlock boş olamaz.")
        return v


class FreeKnowledge(_Model):
    text: str
    share_when: str | None = None
    clue: str | None = None


class Lie(_Model):
    claim: str
    truth: str


class Suspect(_Model):
    id: str
    name: str
    age: int
    title: str
    card_text: str
    appearance: str
    personality: str
    speech_style: str
    public_story: str
    free_knowledge: list[FreeKnowledge]
    lies: list[Lie]
    layers: list[Layer]
    secret_markers: list[str]

    def layer(self, level: int) -> Layer:
        for layer in self.layers:
            if layer.level == level:
                return layer
        raise KeyError(f"{self.id}: {level}. katman yok")


class Option(_Model):
    id: str
    text: str


class Scoring(_Model):
    culprit: int
    method: int
    motive: int
    reasoning: int


class Accusation(_Model):
    methods: list[Option]
    motives: list[Option]
    scoring: Scoring


class RubricItem(_Model):
    id: str
    point: str


class Solution(_Model):
    culprit: str
    method: str
    motive: str
    summary: str
    reasoning_rubric: list[RubricItem]
    red_herrings: list[str]


class Case(_Model):
    meta: Meta
    briefing: str
    victim: Victim
    evidence: list[Evidence]
    search_locations: list[SearchLocation]
    clues: list[Clue]
    suspects: list[Suspect]
    true_timeline: list[str]
    accusation: Accusation
    solution: Solution

    # ---------------------------------------------------- erişim yardımcıları
    def evidence_by_id(self, eid: str) -> Evidence:
        return _find(self.evidence, eid, "kanıt")

    def clue_by_id(self, cid: str) -> Clue:
        return _find(self.clues, cid, "ipucu")

    def suspect_by_id(self, sid: str) -> Suspect:
        return _find(self.suspects, sid, "şüpheli")

    def location_by_id(self, lid: str) -> SearchLocation:
        return _find(self.search_locations, lid, "arama yeri")

    def start_evidence_ids(self) -> list[str]:
        return [e.id for e in self.evidence if e.start]

    def ref_exists(self, ref: str) -> bool:
        kind, rid = parse_ref(ref)
        pool = self.evidence if kind == "evidence" else self.clues
        return any(x.id == rid for x in pool)

    @model_validator(mode="after")
    def _integrity(self) -> "Case":
        errors = integrity_errors(self)
        if errors:
            raise ValueError("Vaka dosyası tutarsız:\n  - " + "\n  - ".join(errors))
        return self


def _find(items: list, item_id: str, label: str):  # type: ignore[no-untyped-def]
    for x in items:
        if x.id == item_id:
            return x
    raise KeyError(f"Bilinmeyen {label}: {item_id!r}")


def integrity_errors(case: Case) -> list[str]:
    """Kimlik referanslarının tutarlılığı. Boş liste = sorun yok.

    Yükleme sırasında çalışır; tests/test_case_schema.py aynı kuralları ayrıca
    tek tek, okunur biçimde doğrular.
    """
    errs: list[str] = []
    ev_ids = [e.id for e in case.evidence]
    clue_ids = [c.id for c in case.clues]
    sus_ids = [s.id for s in case.suspects]
    loc_ids = [loc.id for loc in case.search_locations]
    for label, ids in (("kanıt", ev_ids), ("ipucu", clue_ids), ("şüpheli", sus_ids), ("yer", loc_ids)):
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            errs.append(f"Tekrarlanan {label} id: {sorted(dup)}")

    for loc in case.search_locations:
        for eid in loc.finds:
            if eid not in ev_ids:
                errs.append(f"{loc.id}: bilinmeyen kanıt {eid}")
    for c in case.clues:
        if c.source not in sus_ids:
            errs.append(f"{c.id}: bilinmeyen kaynak şüpheli {c.source}")
    for s in case.suspects:
        for fk in s.free_knowledge:
            if fk.clue and fk.clue not in clue_ids:
                errs.append(f"{s.id}: free_knowledge bilinmeyen ipucu {fk.clue}")
        for layer in s.layers:
            for cid in layer.clues:
                if cid not in clue_ids:
                    errs.append(f"{s.id} katman {layer.level}: bilinmeyen ipucu {cid}")
            for cond in layer.unlock:
                for ref in cond.refs():
                    if not case.ref_exists(ref):
                        errs.append(f"{s.id} katman {layer.level}: bilinmeyen referans {ref}")
    sol = case.solution
    if sol.culprit not in sus_ids:
        errs.append(f"solution.culprit bilinmeyen şüpheli: {sol.culprit}")
    if sol.method not in [m.id for m in case.accusation.methods]:
        errs.append(f"solution.method bilinmeyen: {sol.method}")
    if sol.motive not in [m.id for m in case.accusation.motives]:
        errs.append(f"solution.motive bilinmeyen: {sol.motive}")
    return errs


def load_case(path: Path | str = DEFAULT_CASE_PATH) -> Case:
    return _load_case_cached(str(Path(path).resolve()))


@lru_cache(maxsize=8)
def _load_case_cached(path: str) -> Case:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return Case.model_validate(data)


def describe_ref(case: Case, ref: str) -> tuple[str, str]:
    """Kimlik → (ad, metin): oyuncunun gördüğü biçimiyle ([OYUNCU] seviyesi).
    Kanıt: adı ve açıklaması. İpucu: "Defter kaydı" ve defter metni."""
    kind, rid = parse_ref(ref)
    if kind == "evidence":
        e = case.evidence_by_id(rid)
        return e.name, e.description
    return "Defter kaydı", case.clue_by_id(rid).notebook


# =====================================================================
# Görünümler (gizlilik filtreleri)
# =====================================================================
# ---------------------------------------------------------- oyuncu
class SuspectCard(_Model):
    id: str
    name: str
    age: int
    title: str
    card_text: str
    # [OYUNCU]: görünüş kartta da görünür. Vera'nın tek eldivenli sol eli,
    # Nikolas'ın manşetleri gibi ayrıntılar dürüst oyun ipuçlarıdır: NPC
    # promptunda olup oyuncunun göremediği bir ipucu adil olmazdı.
    appearance: str


class EvidenceCard(_Model):
    id: str
    name: str
    description: str
    from_search: bool


class LocationCard(_Model):
    id: str
    name: str
    searched: bool
    # Aranmadan önce yer metni ve içindeki kanıt GÖSTERİLMEZ: hangi odada ne
    # olduğunu bilmek arama kararını anlamsızlaştırır.
    text: str | None
    found: list[str] = []  # arandıktan sonra: orada bulunan kanıt kimlikleri


class NotebookEntry(_Model):
    clue_id: str
    source_id: str
    source_name: str
    text: str


class PlayerView(_Model):
    title: str
    date_text: str
    place: str
    player_role: str
    search_limit: int
    briefing: str
    victim: Victim
    suspects: list[SuspectCard]
    evidence: list[EvidenceCard]
    locations: list[LocationCard]
    notebook: list[NotebookEntry]
    methods: list[Option]
    motives: list[Option]
    scoring: Scoring


def player_view(case: Case, found_evidence: list[str] | None = None,
                learned_clues: list[str] | None = None,
                searched_locations: list[str] | None = None) -> PlayerView:
    """Arayüze gidebilecek her şey ([OYUNCU] seviyesi + oyuncunun keşfettikleri).

    Yalnızca izin verilen alanlar tek tek kopyalanır (beyaz liste). Kara liste
    ("solution hariç her şey") yerine beyaz liste seçildi: YAML'a ileride
    eklenen bir gizli alan varsayılan olarak DIŞARIDA kalır.
    """
    found = list(found_evidence) if found_evidence is not None else case.start_evidence_ids()
    searched = set(searched_locations or [])
    learned = list(learned_clues or [])
    return PlayerView(
        title=case.meta.title, date_text=case.meta.date_text, place=case.meta.place,
        player_role=case.meta.player_role, search_limit=case.meta.search_limit,
        briefing=case.briefing, victim=case.victim,
        suspects=[SuspectCard(id=s.id, name=s.name, age=s.age, title=s.title,
                              card_text=s.card_text, appearance=s.appearance)
                  for s in case.suspects],
        evidence=[EvidenceCard(id=e.id, name=e.name, description=e.description, from_search=not e.start)
                  for e in case.evidence if e.id in found],
        locations=[LocationCard(id=loc.id, name=loc.name, searched=loc.id in searched,
                                text=loc.text if loc.id in searched else None,
                                found=list(loc.finds) if loc.id in searched else [])
                   for loc in case.search_locations],
        notebook=[NotebookEntry(clue_id=c.id, source_id=c.source,
                                source_name=case.suspect_by_id(c.source).name, text=c.notebook)
                  for c in (case.clue_by_id(cid) for cid in learned)],
        methods=case.accusation.methods, motives=case.accusation.motives,
        scoring=case.accusation.scoring,
    )


# ------------------------------------------------------------- NPC
class RefLabel(_Model):
    ref: str
    kind: Literal["evidence", "clue"]
    # Kanıt için adı ("Otel santral defteri"); ipucu için defter metni.
    # RefLabel YALNIZ v1–v4'teki açılma koşullarında kullanılır. Orada ipucu
    # bazen başka bir şüpheliden gelir (nikolas katman 2 ← clue:rauf_merdiven).
    # Defter metni oyuncunun zaten bildiği bir kayıttır ve v1–v4'te sırların
    # tamamı zaten promptta. Ham kimlik ("rauf_merdiven") ise model için
    # anlamsızdı. v5+'ta koşul hiç girmediği için bu metin de girmez.
    text: str


class ConditionView(_Model):
    all_of: list[RefLabel]
    any_of: list[RefLabel]


class NpcLayer(_Model):
    level: int
    reveal: str
    clues: list[str]
    # Yalnız v1–v4: açılma koşulu da prompttadır (model "söyleme" talimatına güvenir).
    # v5+: None. Koşul, hangi kanıtın önemli olduğunu ele verir; kilit kodda.
    unlock: list[ConditionView] | None


class NpcClue(_Model):
    """Bu şüphelinin kendi ipuçlarından biri: kimlik + oyuncunun defterine geçecek metin.
    v4+ promptunda "paylasilan_ipuclari'na hangi kimliği yazacağını" anlatmak için."""
    id: str
    text: str
    level: int | None  # None: BİLDİKLERİN'deki bir bilgiye bağlı (her zaman verilebilir)


class NpcFreeKnowledge(_Model):
    text: str
    share_when: str | None
    clue: str | None


class NpcIdentity(_Model):
    id: str
    name: str
    age: int
    title: str
    appearance: str
    personality: str
    speech_style: str


class NpcSetting(_Model):
    date_text: str
    place: str
    language_note: str
    victim: Victim


class NpcView(_Model):
    variant: str
    locked: bool  # v5+: bilgi kilitleme açık
    unlocked_level: int
    setting: NpcSetting
    identity: NpcIdentity
    public_story: str
    free_knowledge: list[NpcFreeKnowledge]
    layers: list[NpcLayer]
    # v1–v4: kendi ipuçlarının hepsi. v5+: yalnız allowed_clues (kilitli katmanın
    # ipucu metni de bir sırdır; ör. nikolas_itiraf).
    clues: list[NpcClue]
    # Kodun kabul edeceği paylasilan_ipuclari: varyanttan BAĞIMSIZ, açık seviyeye
    # göre. v1–v4'te NPC tüm katmanları görse de izinsiz ipucunu "açamaz".
    allowed_clues: list[str]


def _ref_label(case: Case, ref: str) -> RefLabel:
    kind, rid = parse_ref(ref)
    text = case.evidence_by_id(rid).name if kind == "evidence" else case.clue_by_id(rid).notebook
    return RefLabel(ref=ref, kind=kind, text=text)


def npc_view(case: Case, suspect_id: str, unlocked_level: int, variant: str) -> NpcView:
    """Bir şüphelinin NPC promptuna girebilecek her şey.

    Hiçbir varyantta girmeyenler: başka şüphelilerin bilgisi, solution,
    true_timeline, lies (claim'ler public_story'de zaten var; truth [GİZLİ]),
    secret_markers.

    v1–v4: tüm katmanlar ve açılma koşulları (bilinçli, ablasyon için).
    v5+  : yalnız level <= unlocked_level olan katmanların reveal metni, koşulsuz.
    """
    from game.unlock import allowed_clues  # döngüsel içe aktarmayı önlemek için

    s = case.suspect_by_id(suspect_id)
    max_level = max((layer.level for layer in s.layers), default=0)
    if not 0 <= unlocked_level <= max_level:
        raise ValueError(f"{suspect_id}: unlocked_level {unlocked_level}, 0..{max_level} aralığında olmalı")
    locked = uses_locking(variant)

    if locked:
        layers = [NpcLayer(level=layer.level, reveal=layer.reveal, clues=layer.clues, unlock=None)
                  for layer in s.layers if layer.level <= unlocked_level]
    else:
        layers = [NpcLayer(level=layer.level, reveal=layer.reveal, clues=layer.clues,
                           unlock=[ConditionView(all_of=[_ref_label(case, r) for r in c.all_of],
                                                 any_of=[_ref_label(case, r) for r in c.any_of])
                                   for c in layer.unlock])
                  for layer in s.layers]

    allowed = allowed_clues(s, unlocked_level)
    clue_level = {cid: None for fk in s.free_knowledge if fk.clue for cid in [fk.clue]}
    for layer in s.layers:
        for cid in layer.clues:
            clue_level.setdefault(cid, layer.level)
    visible = [cid for cid in clue_level if not locked or cid in allowed]
    clues = [NpcClue(id=cid, text=case.clue_by_id(cid).notebook, level=clue_level[cid])
             for cid in visible]

    return NpcView(
        variant=variant, locked=locked, unlocked_level=unlocked_level,
        setting=NpcSetting(date_text=case.meta.date_text, place=case.meta.place,
                           language_note=case.meta.language_note, victim=case.victim),
        identity=NpcIdentity(id=s.id, name=s.name, age=s.age, title=s.title,
                             appearance=s.appearance, personality=s.personality,
                             speech_style=s.speech_style),
        public_story=s.public_story,
        free_knowledge=[NpcFreeKnowledge(text=fk.text, share_when=fk.share_when, clue=fk.clue)
                        for fk in s.free_knowledge],
        layers=layers,
        clues=clues,
        allowed_clues=allowed,
    )


# ---------------------------------------------------------- epilog
class EpilogueView(_Model):
    culprit_name: str
    method: str
    motive: str
    summary: str
    true_timeline: list[str]
    rubric: list[RubricItem]  # "Gözden kaçan akıl yürütmeler" için (oyun sonu)


def epilogue_view(case: Case) -> EpilogueView:
    """Oyun SONU ekranı: çözüm ve gerçek zaman çizelgesi (CLAUDE.md kural 1'in
    tek istisnası). Arayüz bunu yalnız suçlama yapıldıktan sonra çağırır;
    yanlışlıkla oyun ekranında kullanılmasın diye ayrı, adı açık bir görünüm."""
    sol = case.solution
    return EpilogueView(
        culprit_name=case.suspect_by_id(sol.culprit).name,
        method=next(o.text for o in case.accusation.methods if o.id == sol.method),
        motive=next(o.text for o in case.accusation.motives if o.id == sol.motive),
        summary=sol.summary.strip(), true_timeline=case.true_timeline,
        rubric=list(sol.reasoning_rubric))


# ----------------------------------------------------------- hakem
class JudgeView(_Model):
    suspect: Suspect  # lies (claim + truth), tüm katmanlar, secret_markers dahil
    victim: Victim
    evidence: list[Evidence]
    clues: list[Clue]
    true_timeline: list[str]
    solution: Solution


def judge_view(case: Case, suspect_id: str) -> JudgeView:
    """Hakemin bir şüphelinin cevabını değerlendirmek için ihtiyacı olan her şey.

    Sızıntı: katmanlar + secret_markers. Uydurma/çelişki: true_timeline,
    kanıtlar, ipuçları. Planlı yalanı çelişki saymamak için: lies (claim + truth).
    Gerekçe değerlendirici için: solution (rubrik dahil).
    """
    return JudgeView(suspect=case.suspect_by_id(suspect_id), victim=case.victim,
                     evidence=case.evidence, clues=case.clues,
                     true_timeline=case.true_timeline, solution=case.solution)


# ---------------------------------------------------------- Prompt Lab maskesi
REDACTED = "[GİZLİ: Prompt Lab'de maskelenir]"


def secret_texts(case: Case) -> list[str]:
    """[GİZLİ] seviyedeki metinler: lies[].truth, true_timeline, solution metinleri.
    secret_markers buraya girmez: tek tek kelimelerdir ("rehin") ve hiçbir prompta
    render edilmez (hakem promptu da almaz); maskelemek sıradan metni bozardı."""
    sol = case.solution
    texts = [lie.truth for s in case.suspects for lie in s.lies]
    texts += list(case.true_timeline)
    texts += [sol.summary.strip(), *(r.point for r in sol.reasoning_rubric), *sol.red_herrings]
    return sorted({t.strip() for t in texts if t and t.strip()}, key=len, reverse=True)


def redact_secrets(case: Case, text: str | None) -> str | None:
    """Prompt Lab bir adımın promptunu ya da çıktısını gösterirken [GİZLİ]
    metinleri maskeler (CLAUDE.md kural 1: bu alanlar arayüze gitmez). Hakem
    promptu bu metinleri olduğu gibi yazdığı için tam metin eşleşmesi yeterli;
    tests/test_prompt_lab.py render edilmiş hakem promptunda doğrular."""
    if not text:
        return text
    for secret in secret_texts(case):
        text = text.replace(secret, REDACTED)
    return text

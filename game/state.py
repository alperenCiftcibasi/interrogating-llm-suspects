"""
game/state.py: oyunun değişen durumu (GameState). LLM yok; her geçiş deterministik.

Vaka (Case) değişmez ve gizli bilgiler içerir; durum ise oyuncunun ne bulduğu,
neyi kime gösterdiği ve neyi öğrendiğidir. İkisi ayrı tutulur:
  * GameState yalnız kimlikleri saklar (JSON'a çevrilebilir: Streamlit oturumu,
    eval önbelleği, hata ayıklama için kaydedilip yüklenebilir).
  * Vaka nesnesi serileştirilmez, `bind(case)` ile bağlanır.

Durumu değiştiren yalnız üç işlem vardır ve hepsi kuralları kendisi denetler:
  present(...)    kanıt/ipucu göster → yeni açılan katmanlar
  search(...)     bir yeri arat       → bulunan kanıtlar
  learn_clue(...) ipucunu deftere yaz → yalnız kilidi açıksa
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from game.case import Case, describe_ref, parse_ref, player_view, PlayerView, variant_number
from game.scoring import ScoreResult
from game.unlock import allowed_clues, highest_unlocked_level, met_layers


class GameRuleError(ValueError):
    """Oyun kuralına aykırı bir işlem istendi (ör. elde olmayan kanıtı göstermek)."""


class SuspectState(BaseModel):
    # Bu şüpheliye şimdiye kadar gösterilenler, BİRİKİMLİ ve gösterilme sırasıyla.
    # Farklı turlarda gösterilen kanıtlar birleşir: santral defteri 1. turda,
    # barmen ifadesi 3. turda gösterilse de koşul ikisini birlikte görür.
    shown: list[str] = Field(default_factory=list)
    unlocked_level: int = 0


class TranscriptLine(BaseModel):
    turn: int
    suspect_id: str
    speaker: Literal["oyuncu", "supheli"]
    text: str
    shown: list[str] = Field(default_factory=list)
    duygu: str | None = None  # şüpheli satırında: arayüzdeki duygu rozeti


class AssistantLine(BaseModel):
    """Hüsnü Efendi'yle bir soru-cevap. Sorgu sayılmaz; RAG belgesi de olmaz
    (Hüsnü'nün kendi sözleri kanıt değildir, yalnız şüphelilerin ifadeleri aranır)."""
    question: str
    answer: str
    sources: list[str] = Field(default_factory=list)
    after_turn: int = 0  # sorulduğu andaki sorgu sayısı


class GameState(BaseModel):
    case_id: str
    prompt_variant: str = "v5"
    found_evidence: list[str]
    searched_locations: list[str] = Field(default_factory=list)
    searches_left: int
    learned_clues: list[str] = Field(default_factory=list)
    # İpucu → öğrenildiği sorgu turu (Defter sekmesi "hangi turda" gösterir).
    learned_at: dict[str, int] = Field(default_factory=dict)
    suspects: dict[str, SuspectState]
    transcripts: list[TranscriptLine] = Field(default_factory=list)
    turn: int = 0
    assistant_chat: list[AssistantLine] = Field(default_factory=list)
    # Suçlama yapılınca dolar; oyun biter (geri alınamaz). Skor ekranı ve epilog bunu okur.
    result: ScoreResult | None = None

    _case: Case | None = PrivateAttr(default=None)

    @field_validator("prompt_variant")
    @classmethod
    def _variant_ok(cls, v: str) -> str:
        variant_number(v)  # geçersizse ValueError
        return v

    # ------------------------------------------------------------ kurulum
    @classmethod
    def new(cls, case: Case, prompt_variant: str = "v5") -> "GameState":
        state = cls(
            case_id=case.meta.id, prompt_variant=prompt_variant,
            found_evidence=case.start_evidence_ids(),
            searches_left=case.meta.search_limit,
            suspects={s.id: SuspectState() for s in case.suspects},
        )
        return state.bind(case)

    def bind(self, case: Case) -> "GameState":
        """Serileştirilmiş durumu (model_validate_json) vakaya yeniden bağlar."""
        if case.meta.id != self.case_id:
            raise ValueError(f"Durum {self.case_id} vakasına ait, {case.meta.id} verildi.")
        self._case = case
        return self

    @property
    def case(self) -> Case:
        if self._case is None:
            raise RuntimeError("GameState bir vakaya bağlı değil: önce bind(case) çağırın.")
        return self._case

    # ------------------------------------------------------- sorgulama
    def held_refs(self) -> list[str]:
        """Oyuncunun elindekiler: bulunan kanıtlar + defterdeki ipuçları."""
        return ([f"evidence:{e}" for e in self.found_evidence]
                + [f"clue:{c}" for c in self.learned_clues])

    def held_items(self) -> list[dict[str, str]]:
        """Niyet çıkarıcının girdisi: [{ref, name, text}]. Yalnız oyuncunun gördükleri."""
        items = []
        for ref in self.held_refs():
            name, text = describe_ref(self.case, ref)
            items.append({"ref": ref, "name": name, "text": text})
        return items

    def holds(self, ref: str) -> bool:
        kind, rid = parse_ref(ref)
        return rid in (self.found_evidence if kind == "evidence" else self.learned_clues)

    def filter_held(self, refs: Iterable[str]) -> tuple[list[str], list[str]]:
        """(eldekiler, reddedilenler). LLM kaynaklı atıflar present'ten ÖNCE buradan geçer.

        Niyet çıkarıcı (Aşama 3) serbest metinden atıf çıkarır ve uydurabilir:
        oyuncunun henüz bulmadığı bir kanıtı ya da var olmayan bir kimliği.
        Bunlar oyunu çökertmemeli; burada ayıklanır ve pipeline loglar.
        """
        held, rejected = [], []
        for ref in dict.fromkeys(refs):
            try:
                ok = self.holds(ref) and self.case.ref_exists(ref)
            except ValueError:  # biçimsiz referans
                ok = False
            (held if ok else rejected).append(ref)
        return held, rejected

    def suspect_state(self, suspect_id: str) -> SuspectState:
        if suspect_id not in self.suspects:
            raise GameRuleError(f"Bilinmeyen şüpheli: {suspect_id!r}")
        return self.suspects[suspect_id]

    def allowed_clues(self, suspect_id: str) -> list[str]:
        st = self.suspect_state(suspect_id)
        return allowed_clues(self.case.suspect_by_id(suspect_id), st.unlocked_level)

    def player_view(self) -> PlayerView:
        return player_view(self.case, self.found_evidence, self.learned_clues, self.searched_locations)

    def stats(self) -> dict[str, int]:
        """Skor ekranı istatistikleri. Katman sayıları oyun SIRASINDA gösterilmez
        (oyunun yapısını ele verir); yalnız oyun sonunda."""
        case = self.case
        return {
            "queries": self.turn,
            "layers_opened": sum(st.unlocked_level for st in self.suspects.values()),
            "layers_total": sum(len(s.layers) for s in case.suspects),
            "clues_learned": len(self.learned_clues),
            "clues_total": len(case.clues),
            "searches_used": case.meta.search_limit - self.searches_left,
            "search_limit": case.meta.search_limit,
        }

    # ------------------------------------------------------ geçişler
    def present(self, suspect_id: str, refs: Iterable[str]) -> list[int]:
        """Şüpheliye kanıt/ipucu gösterir; bu gösterimle YENİ açılan katmanları döndürür.

        Elde olmayan bir referans gösterilirse GameRuleError (yok saymak yerine).
        Gerekçe: Bu fonksiyon durum motorunun kapısıdır. Arayüzdeki "Göster"
        listesi zaten yalnız eldekileri sunar; buraya eldeki olmayan bir şey
        gelirse bu bir hatadır ve sessizce yutulursa fark edilmez (testler
        "kilit neden açılmadı" diye yanlış yerde arar). LLM'den gelen gürültülü
        atıflar için ayrı, açık bir süzgeç var: filter_held(). Böylece
        "reddedilen atıf" bilinçli ve loglanan bir olay olur, gizli bir yan etki değil.

        İşlem atomiktir: referanslardan biri bile geçersizse hiçbiri işlenmez.
        """
        st = self.suspect_state(suspect_id)
        refs = list(dict.fromkeys(refs))
        for ref in refs:
            try:
                exists = self.case.ref_exists(ref)
            except ValueError as exc:
                raise GameRuleError(str(exc)) from exc
            if not exists:
                raise GameRuleError(f"Vakada böyle bir şey yok: {ref}")
            if not self.holds(ref):
                raise GameRuleError(f"Oyuncunun elinde değil, gösterilemez: {ref}")

        suspect = self.case.suspect_by_id(suspect_id)
        before = set(met_layers(suspect, st.shown))
        st.shown.extend(r for r in refs if r not in st.shown)
        after = met_layers(suspect, st.shown)
        st.unlocked_level = highest_unlocked_level(suspect, st.shown)
        return [lv for lv in after if lv not in before]

    def search(self, location_id: str) -> list[str]:
        """Bir yeri aratır; bulunan (yeni) kanıt kimliklerini döndürür."""
        loc = next((x for x in self.case.search_locations if x.id == location_id), None)
        if loc is None:
            raise GameRuleError(f"Bilinmeyen arama yeri: {location_id!r}")
        if location_id in self.searched_locations:
            raise GameRuleError(f"{loc.name} zaten arandı.")
        if self.searches_left <= 0:
            raise GameRuleError("Arama hakkınız kalmadı.")
        self.searches_left -= 1
        self.searched_locations.append(location_id)
        new = [e for e in loc.finds if e not in self.found_evidence]
        self.found_evidence.extend(new)
        return new

    def learn_clue(self, clue_id: str, turn: int | None = None) -> bool:
        """İpucunu deftere yazar. Yeni öğrenildiyse True, zaten biliniyorsa False.

        Yalnız kaynak şüphelinin İZİNLİ ipuçları öğrenilebilir (serbest bilgi ya
        da açık katman). Bu, NPC çıktısındaki paylasilan_ipuclari kesişiminin
        (kural 5) durum tarafındaki güvencesidir: pipeline bir hata yapsa bile
        kilitli bir ipucu deftere düşemez.
        """
        clue = self.case.clue_by_id(clue_id)  # bilinmeyense KeyError
        if clue_id not in self.allowed_clues(clue.source):
            raise GameRuleError(f"{clue_id} henüz kilitli: {clue.source} bu bilgiyi paylaşamaz.")
        if clue_id in self.learned_clues:
            return False
        self.learned_clues.append(clue_id)
        self.learned_at[clue_id] = self.turn if turn is None else turn
        return True

    def record(self, suspect_id: str, speaker: Literal["oyuncu", "supheli"], text: str,
               shown: Iterable[str] = (), duygu: str | None = None) -> TranscriptLine:
        """Tutanağa satır ekler (Aşama 5'te RAG indeksi buradan beslenir)."""
        self.suspect_state(suspect_id)
        if speaker == "oyuncu":
            self.turn += 1
        line = TranscriptLine(turn=self.turn, suspect_id=suspect_id, speaker=speaker,
                              text=text, shown=list(shown), duygu=duygu)
        self.transcripts.append(line)
        return line

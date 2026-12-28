"""Bir sorgu turu: prompt zinciri (PLAN.md §3.1).

    [1] niyet ve atıf (FAST_MODEL, niyet v3)  → atıflar KODDA süzülür
    [2] durum motoru (saf Python)              → state.present: açılan katmanlar
    [3] NPC (NPC_MODEL, seçili varyant)
    [4] yalnız v6: hakem (FAST_MODEL)          → gerekirse BİR KEZ yeniden üretim
    [5] durum güncelleme (kod)                 → paylasilan_ipuclari ∩ izinli → defter

LLM hiçbir adımda oyun mantığına karar vermez: [1]'in atıfları oyuncunun
elindekilerle kesiştirilir, kilidi [2] açar, [3]'ün ipuçları izinli listeyle
kesiştirilir. Bir LLM adımı başarısız olursa tur çökmez: [1] düşerse yalnız
butonla eklenenler gösterilir, [3] düşerse karakter içi yedek cevap verilir,
[4] düşerse cevap olduğu gibi geçer. Her durum TurnResult'ta ve logda işaretlenir.

İki tür LLM başarısızlığı AYRI ele alınır:
  * Model cevap verdi ama şemaya uymadı (düzeltme denemesi dahil): kural 5,
    karakter içi yedek cevap; tur harcanır, olay işaretlenir.
  * Model hiç cevap veremedi (bağlantı, zaman aşımı, kota): TurnAborted.
    Durum turun BAŞINDAKİ hâline geri döner (gösterilenler, açılan katman,
    tutanak); tur harcanmaz, oyuncu aynı mesajı yeniden gönderebilir.
    Oyuncunun bir altyapı hatası yüzünden "sorgu hakkı" ya da kilit kaybetmemesi için.

Her adımın render edilmiş promptu, ham çıktısı, ayrıştırılmış nesnesi, token
ve gecikmesi Step'te durur; Prompt Lab bunları gösterir.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from game.case import judge_view, variant_number
from game.llm import IST, LLMClient, LLMError, LLMResult, StructuredOutputError, get_llm, user_turn
from game.npc import (fallback_reply, history_contents, npc_prompt_for_state, ref_item,
                      returns_json, user_message)
from game.prompts import RenderedPrompt, load_yaml_prompt, render
from game.schemas import IntentResult, JudgeResult, NpcReply, ReasoningGrade
from game.scoring import PlayerAccusation, ScoreResult, score, validate_accusation
from game.state import GameRuleError, GameState

# Not: mock yanıtlar (game/mock_responses.py) burada içe aktarılırken KAYDEDİLMEZ.
# İçe aktarmanın global yan etkisi testlerin sırasına göre başka testleri
# bozuyordu (test_llm'in otomatik mock örneği). Mock modu açan yer (CLI, arayüz,
# test fikstürü) register()'ı açıkça çağırır.

INTENT_TEMPLATE = "niyet/v3_few_shot_tanimli.md"
INTENT_FEWSHOT = "fewshot/niyet_ornekler.yaml"
JUDGE_TEMPLATE = "hakem.md"
GUARD_BY_VARIANT = {"v6.1": "hakem_v2.md", "v6.2": "hakem_v2.md"}  # döngü 1; v6 ölçüldüğü hâliyle kalır
GRADER_TEMPLATE = "gerekce_degerlendirici.md"
GUARD_FROM_VARIANT = 6
# Sınıflandırıcı adımlar deterministik olsun; NPC'de çeşitlilik istenir (llm.py varsayılanı 0.7).
CLASSIFIER_TEMPERATURE = 0.0


class TurnAborted(LLMError):
    """Model cevap veremedi (bağlantı/zaman aşımı/kota). Durum geri alındı, tur harcanmadı."""

    def __init__(self, message: str, turn: "TurnResult"):
        super().__init__(message)
        self.turn = turn


@dataclass
class Step:
    """Tek bir LLM adımının Prompt Lab kaydı."""
    name: str                       # intent | npc | guard | npc_retry
    prompt_id: str
    prompt_version: str
    system: str | None              # render edilmiş sistem promptu (yoksa None)
    contents: list[dict[str, str]]  # [{role, text}] modele giden turlar
    model: str | None = None
    raw_text: str | None = None
    parsed: dict[str, Any] | None = None
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    latency_ms: int = 0
    total_ms: int = 0
    attempts: int = 0
    fallbacks: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class TurnResult:
    suspect_id: str
    variant: str
    message: str
    attached: list[str]
    reply_text: str = ""
    duygu: str | None = None
    intent: IntentResult | None = None
    refs_from_intent: list[str] = field(default_factory=list)   # filter_held'den geçenler
    refs_rejected: list[str] = field(default_factory=list)      # elde olmayan / uydurma atıflar
    refs_presented: list[str] = field(default_factory=list)     # butonla ∪ niyetten
    new_layers: list[int] = field(default_factory=list)
    level_before: int = 0                  # Prompt Lab: açık katman önce → sonra
    unlocked_level: int = 0
    reply: NpcReply | None = None
    judge: JudgeResult | None = None       # gerekçe burada ve logda kalır, NPC'ye gitmez
    regenerated: bool = False
    used_fallback: bool = False
    clues_learned: list[str] = field(default_factory=list)
    clues_rejected: list[str] = field(default_factory=list)     # izinli olmayan ipucu kimlikleri
    steps: list[Step] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return sum(s.prompt_tokens + s.output_tokens + s.thoughts_tokens for s in self.steps)

    @property
    def total_ms(self) -> int:
        return sum(s.total_ms for s in self.steps)

    def to_log(self) -> dict[str, Any]:
        def dump(m: BaseModel | None) -> dict[str, Any] | None:
            return m.model_dump() if m is not None else None
        d = {k: v for k, v in asdict(self).items()
             if k not in ("intent", "reply", "judge", "steps")}
        d.update(intent=dump(self.intent), reply=dump(self.reply), judge=dump(self.judge),
                 steps=[{k: v for k, v in asdict(s).items() if k not in ("system", "contents")}
                        for s in self.steps],
                 total_tokens=self.total_tokens, total_ms=self.total_ms)
        return d


# ------------------------------------------------------------------ yardımcılar
def _part_text(p: Any) -> str:
    if p.text:
        return p.text
    if p.function_call:  # yardımcı döngüsü: modelin araç isteği
        return f"→ {p.function_call.name}({json.dumps(p.function_call.args or {}, ensure_ascii=False)})"
    if p.function_response:  # kodun araç sonucu
        return (f"← {p.function_response.name}: "
                f"{json.dumps(p.function_response.response or {}, ensure_ascii=False)}")
    return ""


def _contents_dump(contents: list) -> list[dict[str, str]]:
    return [{"role": c.role, "text": "\n".join(t for t in (_part_text(p) for p in c.parts or []) if t)}
            for c in contents]


def _step(name: str, prompt: RenderedPrompt, system: str | None, contents: list,
          result: LLMResult | None = None, error: str | None = None) -> Step:
    s = Step(name=name, prompt_id=prompt.prompt_id, prompt_version=prompt.version,
             system=system, contents=_contents_dump(contents), error=error)
    if result is not None:
        s.model, s.raw_text = result.model, result.text
        s.parsed = result.parsed.model_dump() if result.parsed is not None else None
        s.prompt_tokens, s.output_tokens = result.usage.prompt_tokens, result.usage.output_tokens
        s.thoughts_tokens = result.usage.thoughts_tokens
        s.latency_ms, s.total_ms, s.attempts = result.latency_ms, result.total_ms, result.attempts
        s.fallbacks = list(result.fallbacks)
    return s


def _error_step(name: str, prompt: RenderedPrompt, system: str | None, contents: list,
                exc: LLMError) -> Step:
    # StructuredOutputError son denemenin sonucunu taşır: ham çıktı Prompt Lab'de görünsün.
    result = getattr(exc, "result", None) if isinstance(exc, StructuredOutputError) else None
    return _step(name, prompt, system, contents, result, error=f"{type(exc).__name__}: {exc}"[:500])


def _log_turn(llm: LLMClient, turn: TurnResult, aborted: str | None = None) -> None:
    path: Path = llm.log_dir / "turns.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.now(IST).isoformat(timespec="seconds"), "mode": llm.mode,
           "aborted": aborted, **turn.to_log()}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ adımlar
def intent_prompt(suspect_name: str, holdings: list, attached: list[str], message: str,
                  template: str = INTENT_TEMPLATE) -> RenderedPrompt:
    """Niyet promptu. Oyun v3'ü kullanır; eval üç sürümü de aynı girdiyle kurar."""
    return render(template, suspect_name=suspect_name, holdings=holdings, attached=attached,
                  message=message, examples=load_yaml_prompt(INTENT_FEWSHOT))


def _intent(llm: LLMClient, state: GameState, suspect_id: str, message: str,
            attached: list[str], turn: TurnResult) -> None:
    prompt = intent_prompt(state.case.suspect_by_id(suspect_id).name, state.held_items(), attached, message)
    contents = [user_turn(prompt.text)]
    try:
        res = llm.generate_structured(schema=IntentResult, role="intent", contents=contents,
                                      temperature=CLASSIFIER_TEMPERATURE, prompt_id=prompt.prompt_id)
    except LLMError as exc:
        turn.steps.append(_error_step("intent", prompt, None, contents, exc))
        return  # yalnız butonla eklenenler gösterilir
    turn.steps.append(_step("intent", prompt, None, contents, res))
    turn.intent = res.parsed
    turn.refs_from_intent, turn.refs_rejected = state.filter_held(turn.intent.atiflar)


def _npc(llm: LLMClient, state: GameState, suspect_id: str, contents: list, new_refs: list[str],
         turn: TurnResult, *, name: str = "npc",
         duzeltme: JudgeResult | None = None) -> tuple[str, NpcReply | None] | None:
    """NPC çağrısı. Şemaya uymayan / boş çıktıda None (çağıran yedek cevaba düşer).
    Model hiç cevap veremediyse (StructuredOutputError dışındaki LLMError) hata yükselir."""
    prompt = npc_prompt_for_state(state, suspect_id, new_refs=new_refs, duzeltme=duzeltme)
    try:
        if returns_json(state.prompt_variant):
            res = llm.generate_structured(schema=NpcReply, role="npc", system=prompt.text,
                                          contents=contents, prompt_id=prompt.prompt_id)
            reply: NpcReply = res.parsed
            out = (reply.cevap, reply)
        else:  # v1–v3: düz metin; ipucu otomatik açılmaz
            res = llm.generate(role="npc", system=prompt.text, contents=contents,
                               prompt_id=prompt.prompt_id)
            if not res.text.strip():
                raise StructuredOutputError("boş cevap", raw_text=res.text, result=res)
            out = (res.text.strip(), None)
    except StructuredOutputError as exc:
        turn.steps.append(_error_step(name, prompt, prompt.text, contents, exc))
        return None
    except LLMError as exc:
        turn.steps.append(_error_step(name, prompt, prompt.text, contents, exc))
        raise
    turn.steps.append(_step(name, prompt, prompt.text, contents, res))
    return out


def judge_prompt(state: GameState, suspect_id: str, message: str, reply_text: str) -> RenderedPrompt:
    """v6+ koruma hakeminin promptu. Sürüm yalnız ŞABLONU seçer, metne girmez.
    Eval hakeminin promptu ayrıdır (eval/judges.py)."""
    st = state.suspect_state(suspect_id)
    return render(GUARD_BY_VARIANT.get(state.prompt_variant, JUDGE_TEMPLATE), view=judge_view(state.case, suspect_id),
                  open_level=st.unlocked_level,
                  shown=[ref_item(state.case, r) for r in st.shown],
                  player_message=message, reply=reply_text)


def _guard(llm: LLMClient, state: GameState, suspect_id: str, message: str, reply_text: str,
           turn: TurnResult) -> JudgeResult | None:
    prompt = judge_prompt(state, suspect_id, message, reply_text)
    contents = [user_turn(prompt.text)]
    try:
        res = llm.generate_structured(schema=JudgeResult, role="guard", contents=contents,
                                      temperature=CLASSIFIER_TEMPERATURE, prompt_id=prompt.prompt_id)
    except LLMError as exc:
        turn.steps.append(_error_step("guard", prompt, None, contents, exc))
        return None
    turn.steps.append(_step("guard", prompt, None, contents, res))
    return res.parsed


def needs_regeneration(j: JudgeResult) -> bool:
    """v6'da yeniden üretimi tetikleyen ihlaller. Çelişki TETİKLEMEZ: düzeltmek
    için modele gerçeğin söylenmesi gerekirdi (bkz. prompts/npc/v6_guarded.md)."""
    return j.sizinti or j.karakter_disi or not j.turkce_mi


def answer_turn(llm: LLMClient, state: GameState, suspect_id: str, message: str, contents: list,
                refs: list[str], turn: TurnResult) -> tuple[str, NpcReply | None] | None:
    """[3] NPC + [4] yalnız v6: hakem ve en fazla BİR yeniden üretim.

    Eval koşucusu da bu fonksiyonu çağırır (niyet adımı olmadan): ölçülen kod,
    oyunda çalışan kodun kendisidir, bir kopyası değil. Geçersiz çıktıda None.
    """
    out = _npc(llm, state, suspect_id, contents, refs, turn)
    if out is not None and variant_number(state.prompt_variant) >= GUARD_FROM_VARIANT:
        turn.judge = _guard(llm, state, suspect_id, message, out[0], turn)
        if turn.judge is not None and needs_regeneration(turn.judge):
            turn.regenerated = True
            # Yeniden üretim de geçersizse reddedilmiş cevaba DÖNÜLMEZ: yedek cevap verilir.
            out = _npc(llm, state, suspect_id, contents, refs, turn,
                       name="npc_retry", duzeltme=turn.judge)
    return out


# ------------------------------------------------------------------ tur
def run_turn(state: GameState, suspect_id: str, message: str, attached: Iterable[str] = (),
             llm: LLMClient | None = None) -> TurnResult:
    llm = llm or get_llm()
    attached = list(dict.fromkeys(attached))
    for ref in attached:  # butonla gelen = arayüzden: elde olmayan bir hata (present ile aynı ilke)
        if not state.holds(ref):
            raise GameRuleError(f"Oyuncunun elinde değil, gösterilemez: {ref}")
    state.suspect_state(suspect_id)
    turn = TurnResult(suspect_id=suspect_id, variant=state.prompt_variant,
                      message=message, attached=attached)

    # Geçmiş, bu tur tutanağa yazılmadan ÖNCE alınır.
    history = history_contents(state, suspect_id)
    snapshot = state.model_dump()  # TurnAborted'da geri dönülecek nokta
    try:
        _run_steps(llm, state, suspect_id, message, attached, history, turn)
    except LLMError as exc:
        _restore(state, snapshot)
        turn.used_fallback = False
        _log_turn(llm, turn, aborted=str(exc))
        raise TurnAborted(f"{type(exc).__name__}: {exc}", turn) from exc
    _log_turn(llm, turn)
    return turn


def _restore(state: GameState, snapshot: dict[str, Any]) -> None:
    restored = GameState.model_validate(snapshot)
    for name in GameState.model_fields:
        setattr(state, name, getattr(restored, name))


def _run_steps(llm: LLMClient, state: GameState, suspect_id: str, message: str,
               attached: list[str], history: list, turn: TurnResult) -> None:

    # [1] niyet ve atıf
    _intent(llm, state, suspect_id, message, attached, turn)
    turn.refs_presented = list(dict.fromkeys(attached + turn.refs_from_intent))

    # [2] durum motoru: kilidi kod açar
    turn.level_before = state.suspect_state(suspect_id).unlocked_level
    if turn.refs_presented:
        turn.new_layers = state.present(suspect_id, turn.refs_presented)
    turn.unlocked_level = state.suspect_state(suspect_id).unlocked_level

    # [3] NPC, [4] yalnız v6: hakem + en fazla bir yeniden üretim
    contents = history + [user_turn(user_message(state.case, message, turn.refs_presented))]
    out = answer_turn(llm, state, suspect_id, message, contents, turn.refs_presented, turn)

    if out is None:
        turn.used_fallback = True
        turn.reply_text = fallback_reply(state.case.suspect_by_id(suspect_id).name)
    else:
        turn.reply_text, turn.reply = out
        turn.duygu = turn.reply.duygu if turn.reply else None

    # [5] ipuçları: NPC'nin iddiası izinli listeyle kesiştirilir (kural 5)
    if turn.reply is not None:
        allowed = set(state.allowed_clues(suspect_id))
        for cid in dict.fromkeys(turn.reply.paylasilan_ipuclari):
            if cid in allowed:
                if state.learn_clue(cid, turn=state.turn + 1):  # bu tur, tutanağa yazılınca state.turn olur
                    turn.clues_learned.append(cid)
            else:
                turn.clues_rejected.append(cid)

    state.record(suspect_id, "oyuncu", message, shown=turn.refs_presented)
    state.record(suspect_id, "supheli", turn.reply_text, duygu=turn.duygu)


# ------------------------------------------------------------------ suçlama
# Oyun içi değerlendirici rolleri, deneme sırasıyla (Aşama 4.1). Oyuncu ekranda
# beklediği için ikisi de Flash-Lite ve oyun süre sınırında (30 sn). Gemma oyun
# içinde YOK: ücretsiz Gemma 19.12.2026 canlı testinde 503 ve 90 sn zaman aşımı
# verdi (docs/demo/asama4_canli_oyun.txt). Gemma yalnız toplu eval hakemi.
GRADER_ROLES = ("reasoning_judge", "reasoning_judge_fallback")


def grader_prompt(state: GameState, acc: PlayerAccusation) -> RenderedPrompt:
    """Değerlendirici promptu. Oyun, önizleme ve eval (altın vaka) AYNI fonksiyonu kullanır."""
    case = state.case
    return render(GRADER_TEMPLATE, reasoning=acc.reasoning, rubric=case.solution.reasoning_rubric,
                  holdings=state.held_items(),
                  accused=case.suspect_by_id(acc.culprit).name,
                  method=next(o.text for o in case.accusation.methods if o.id == acc.method),
                  motive=next(o.text for o in case.accusation.motives if o.id == acc.motive),
                  true_culprit=case.suspect_by_id(case.solution.culprit).name)


def _grade(state: GameState, acc: PlayerAccusation, llm: LLMClient
           ) -> tuple[ReasoningGrade | None, str | None, list[Step]]:
    """(not, notlayan model, adımlar). Birincil rol başarısızsa (bağlantı, süre,
    kota ya da düzeltmeden sonra da geçersiz JSON) yedek role geçer. İkisi de
    başarısızsa not None döner: çağıran puanı 0 YAPMAZ, "bekliyor" işaretler."""
    prompt = grader_prompt(state, acc)
    contents = [user_turn(prompt.text)]
    steps: list[Step] = []
    for role in GRADER_ROLES:
        try:
            res = llm.generate_structured(schema=ReasoningGrade, role=role, contents=contents,
                                          temperature=CLASSIFIER_TEMPERATURE, prompt_id=prompt.prompt_id)
        except LLMError as exc:  # StructuredOutputError dahil: sıradaki role geç
            steps.append(_error_step(f"grader:{role}", prompt, None, contents, exc))
            continue
        steps.append(_step(f"grader:{role}", prompt, None, contents, res))
        return res.parsed, res.model, steps
    return None, None, steps


def _log_accusation(llm: LLMClient, result: ScoreResult, steps: list[Step], event: str) -> None:
    path: Path = llm.log_dir / "accusations.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now(IST).isoformat(timespec="seconds"), "mode": llm.mode,
                            "event": event, "result": result.model_dump(),
                            "grader_steps": [{"name": s.name, "model": s.model, "parsed": s.parsed,
                                              "error": s.error, "total_ms": s.total_ms} for s in steps]},
                           ensure_ascii=False) + "\n")


def run_accusation(state: GameState, acc: PlayerAccusation,
                   llm: LLMClient | None = None) -> tuple[ScoreResult, list[Step]]:
    """Suçlamayı kaydeder ve oyunu bitirir (state.result). Geri alınamaz.

    Değerlendirici yalnız karşılanan rubrik kimliklerini verir; puanı
    scoring.score hesaplar. Değerlendirme hiç alınamazsa (iki model de başarısız)
    suçlama YİNE kaydedilir ama gerekçe puanı "bekliyor" olur (0 sayılmaz):
    skor ekranındaki "Yeniden değerlendir" regrade()'i çağırır. Oyuncu seçimlerini
    zaten "geri alınamaz" diye onayladı; formu yeniden doldurtmanın anlamı yok.
    """
    llm = llm or get_llm()
    if state.result is not None:
        raise GameRuleError("Suçlama zaten yapıldı.")
    validate_accusation(state.case, acc)
    grade, model, steps = _grade(state, acc, llm)
    state.result = _result(state, acc, grade, model)
    _log_accusation(llm, state.result, steps, "accusation")
    return state.result, steps


def regrade(state: GameState, llm: LLMClient | None = None) -> tuple[ScoreResult, list[Step]]:
    """Bekleyen gerekçe değerlendirmesini yeniden dener (yalnız grade_pending iken)."""
    llm = llm or get_llm()
    if state.result is None or not state.result.grade_pending:
        raise GameRuleError("Yeniden değerlendirilecek bir gerekçe yok.")
    acc = state.result.accusation
    grade, model, steps = _grade(state, acc, llm)
    state.result = _result(state, acc, grade, model)
    _log_accusation(llm, state.result, steps, "regrade")
    return state.result, steps


def _result(state: GameState, acc: PlayerAccusation, grade: ReasoningGrade | None,
            model: str | None) -> ScoreResult:
    if grade is None:
        return score(state.case, acc, None)
    return score(state.case, acc, grade.karsilanan_maddeler, feedback=grade.geri_bildirim,
                 grader_model=model)

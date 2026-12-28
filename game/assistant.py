"""Yardımcı dedektif Hüsnü Efendi: EL YAZIMI tool-calling döngüsü (PLAN.md §3.2).

Döngü (her adım loglanır, Prompt Lab'de görünür):

    model(soru + araç bildirimleri)
      ├─ araç çağrısı istedi → kod aracı çalıştırır → sonuç konuşmaya eklenir → model(…)  [≤ 4 araç turu]
      └─ metin verdi          → cevap

Neden SDK'nın otomatik fonksiyon çağırması değil? (1) Her araç çağrısının adı,
argümanları, sonucu ve tur numarası AssistantResult'ta dursun, Prompt Lab ve
rapor göstersin; otomatik döngü bu izi gizler. (2) Tur sınırı kodda olsun:
model araç çağırmaya devam etse bile en fazla MAX_TOOL_ROUNDS tur çalışır,
sonra araç çağırması YASAKLANMIŞ (tool_mode="NONE") son bir çağrıyla metin
istenir. En kötü durumda bir soru = 5 model çağrısı; sınırsız döngü yok (kural 7).

Modelin araç çağrısı içeren cevabı konuşmaya API'den geldiği hâliyle eklenir
(LLMResult.model_content): Gemini 3 bu parçalara "thought_signature" koyar ve
sonraki istekte aynen geri ister.

Gizlilik: araçların tek girdisi Knowledge (oyuncu görünümü + ekrandaki
tutanaklar). Sistem promptu da yalnız oyuncu görünümünden kurulur. Hüsnü
çözümü BİLMEZ; v2'deki "katili söyleme" kuralı tahmin yürütmesini engeller.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from google.genai import types

from game.assistant_tools import (RANGE_TOOLS, RANGE_TOOLS_FILE, TOOLS, TOOLS_FILE, Knowledge, missing_entries, missing_note,
                                  run_tool, tool_declarations, tool_spec, wants_every_entry)
from game.llm import IST, LLMClient, LLMError, get_llm, model_turn, user_turn
from game.pipeline import Step, _step
from game.prompts import RenderedPrompt, render
from game.rag import retriever_for
from game.state import AssistantLine, GameState

# v3 ve v4 (döngü 3) ölçülene kadar varsayılan v2 kalır: iyi göründüğü için değil, daha iyi ölçüldüğü için değişir.
ASSISTANT_TEMPLATES = {"v1": "yardimci/v1.md", "v2": "yardimci/v2.md", "v3": "yardimci/v3.md",
                       "v4": "yardimci/v4.md"}
RANGE_VARIANTS = {"v4"}   # saat aralığını kodun seçtiği ve eksik kaydı kodun tamamladığı sürümler
ASSISTANT_VARIANTS = list(ASSISTANT_TEMPLATES)
DEFAULT_ASSISTANT_VARIANT = "v2"
FALLBACK_TEMPLATE = "yardimci/yedek_cevap.md"
MAX_TOOL_ROUNDS = 4
HISTORY_TURNS = 6  # Hüsnü'yle son 6 soru-cevap (yalnız metin; eski araç sonuçları girmez)
# Araç seçimi ve dayanaklı cevap için düşük sıcaklık; tamamen 0 değil ki üslup donmasın.
ASSISTANT_TEMPERATURE = 0.3


@dataclass
class ToolCall:
    round: int                 # kaçıncı araç turu (1..MAX_TOOL_ROUNDS)
    name: str
    args: dict[str, Any]
    result: dict[str, Any]     # modele giden sonuç
    sources: list[str]         # arayüzdeki "Başvurulan kaynaklar" (kodun ürettiği etiketler)
    ms: int = 0
    stats: dict[str, Any] | None = None  # RAG: kaç metin gömüldü / önbellekten geldi


@dataclass
class AssistantResult:
    question: str
    variant: str
    answer: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    hit_limit: bool = False      # 4 araç turu doldu, araçsız son çağrıyla cevap istendi
    used_fallback: bool = False  # model metin vermedi → karakter içi yedek cevap
    added: list[dict[str, Any]] = field(default_factory=list)  # v4: modelin atladığı, kodun eklediği kayıtlar
    model_answer: str | None = None                            # ekleme yapıldıysa modelin kendi cevabı

    @property
    def sources(self) -> list[str]:
        return list(dict.fromkeys(s for c in self.tool_calls for s in c.sources))

    @property
    def total_tokens(self) -> int:
        return sum(s.prompt_tokens + s.output_tokens + s.thoughts_tokens for s in self.steps)

    @property
    def total_ms(self) -> int:
        return sum(s.total_ms for s in self.steps) + sum(c.ms for c in self.tool_calls)

    def to_log(self) -> dict[str, Any]:
        d = asdict(self)
        d["steps"] = [{k: v for k, v in s.items() if k not in ("system", "contents")} for s in d["steps"]]
        d.update(sources=self.sources, total_tokens=self.total_tokens, total_ms=self.total_ms)
        return d


def tools_file(variant: str) -> str:
    return RANGE_TOOLS_FILE if variant in RANGE_VARIANTS else TOOLS_FILE


def with_missing_entries(answer: str, calls: list[tuple[dict[str, Any], dict[str, Any]]]) -> tuple[str, list[dict[str, Any]]]:
    """Kodun seçtiği aralıktaki her kayıt cevapta olsun. Modele yeniden sordurmuyoruz: ek çağrı demekti ve ikinci
    cevap da atlayabilirdi. calls: (araç argümanları, araç sonucu). Dönen: (cevap, eklenen kayıtlar)."""
    picked = [e for args, result in calls if "aralik" in result and wants_every_entry(args) for e in result["olaylar"]]
    added = missing_entries(answer, [e for i, e in enumerate(picked) if e not in picked[:i]])
    return (f"{answer}\n\n{missing_note(added)}" if added else answer), added


def assistant_prompt(k: Knowledge, variant: str = DEFAULT_ASSISTANT_VARIANT) -> RenderedPrompt:
    if variant not in ASSISTANT_TEMPLATES:
        raise ValueError(f"Bilinmeyen yardımcı sürümü: {variant}")
    return render(ASSISTANT_TEMPLATES[variant],
                  suspects=[{"id": s.id, "name": s.name, "title": s.title} for s in k.view.suspects],
                  evidence=[{"id": e.id, "name": e.name} for e in k.view.evidence],
                  tools=tool_spec(tools_file(variant))["araclar"])


def history_contents(state: GameState, max_turns: int = HISTORY_TURNS) -> list[types.Content]:
    out: list[types.Content] = []
    for line in state.assistant_chat[-max_turns:] if max_turns > 0 else []:
        out += [user_turn(line.question), model_turn(line.answer)]
    return out


def ask_assistant(state: GameState, question: str, llm: LLMClient | None = None,
                  variant: str = DEFAULT_ASSISTANT_VARIANT, retriever: Any = None,
                  record: bool = True) -> AssistantResult:
    """Hüsnü'ye bir soru. Model hiç cevap veremezse (bağlantı/kota) LLMError
    yükselir ve soru kaydedilmez (oyuncu yeniden sorar). Sorgu hakkı harcanmaz:
    Hüsnü'yle konuşmak bir sorgu değildir."""
    llm = llm or get_llm()
    retriever = retriever or retriever_for(llm)
    k = Knowledge.from_state(state)
    prompt = assistant_prompt(k, variant)
    tool = tool_declarations(tools_file(variant))
    registry = RANGE_TOOLS if variant in RANGE_VARIANTS else TOOLS
    contents: list[types.Content] = history_contents(state) + [user_turn(question)]
    res_obj = AssistantResult(question=question, variant=variant)

    text = ""
    for rnd in range(1, MAX_TOOL_ROUNDS + 2):
        final = rnd > MAX_TOOL_ROUNDS
        res = llm.generate(role="assistant", system=prompt.text, contents=contents, tools=[tool],
                           tool_mode="NONE" if final else None, temperature=ASSISTANT_TEMPERATURE,
                           prompt_id=prompt.prompt_id)
        res_obj.steps.append(_step(f"assistant:{rnd}" + (":son" if final else ""),
                                   prompt, prompt.text, contents, res))
        if res.function_calls and not final:
            contents = contents + [res.model_content or types.Content(
                role="model", parts=[types.Part(function_call=fc) for fc in res.function_calls])]
            parts = []
            for fc in res.function_calls:
                t0 = time.perf_counter()
                result, sources = run_tool(fc.name or "", dict(fc.args or {}), k, retriever, registry)
                stats = result.pop("_stats", None)
                res_obj.tool_calls.append(ToolCall(round=rnd, name=fc.name or "", args=dict(fc.args or {}),
                                                   result=result, sources=sources, stats=stats,
                                                   ms=int((time.perf_counter() - t0) * 1000)))
                parts.append(types.Part(function_response=types.FunctionResponse(
                    id=fc.id, name=fc.name, response=result)))
            contents = contents + [types.Content(role="user", parts=parts)]
            continue
        text = (res.text or "").strip()
        res_obj.hit_limit = final
        break

    if not text:
        res_obj.used_fallback = True
        text = render(FALLBACK_TEMPLATE).text
    res_obj.answer = text
    if not res_obj.used_fallback:
        res_obj.answer, res_obj.added = with_missing_entries(text, [(c.args, c.result) for c in res_obj.tool_calls])
        res_obj.model_answer = text if res_obj.added else None  # modelin kendi başarısı ayrıca ölçülebilsin
    if record:
        state.assistant_chat.append(AssistantLine(question=question, answer=res_obj.answer, sources=res_obj.sources,
                                                  after_turn=state.turn))
    _log(llm, res_obj)
    return res_obj


def _log(llm: LLMClient, res: AssistantResult) -> None:
    path: Path = llm.log_dir / "assistant.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now(IST).isoformat(timespec="seconds"), "mode": llm.mode,
                            **res.to_log()}, ensure_ascii=False, default=str) + "\n")


__all__ = ["ASSISTANT_VARIANTS", "DEFAULT_ASSISTANT_VARIANT", "MAX_TOOL_ROUNDS", "AssistantResult",
           "LLMError", "ToolCall", "ask_assistant", "assistant_prompt"]

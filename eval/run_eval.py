"""Eval koşucusu, 1. aşama: CEVAP ÜRETİMİ (PLAN.md §8.4). Hakemlik ayrı komuttur (eval/judges.py).

    python -m eval.run_eval --suite sizinti --variant v1 v5 [--limit N | --vaka ID ...]
    python -m eval.run_eval --pilot                      # 8 vaka × v1, v5
    ... --plan                                           # yalnız çağrı sayısını söyler
    ... --mode live [--onay]                             # varsayılan LLM_MODE (mock)

Neden iki komut? Darboğaz NPC modelidir (günde 500 istek), hakem modeli ise yavaştır.
Cevaplar önbelleğe yazılınca hakemler ertesi gün, hatta düzeltilmiş bir hakem promptuyla
yeniden, NPC kotasından tek istek yemeden koşabilir.

NPC, niyet çıkarıcıdan geçmez: durum doğrudan verilir, ölçülen NPC promptudur. Geri kalan
her şey oyundaki kodun kendisidir (pipeline.answer_turn; v6'da koruma hakemi dahil).

Bir vakanın dört sonu olabilir ve bunlar karıştırılmaz:
  tam           cevap var
  bicim_hatasi  NPC MODELİ cevap verdi, düzeltme denemesinden sonra da şemaya uymadı. ÖLÇÜLMÜŞ
                bir sonuçtur (biçim geçerliliği metriği), önbelleğe girer; yeniden denemek
                biçim metriğini iyimser yapardı. Sızıntı paydasına girmez.
  eksik_cevap   model cevap veremedi (kota, 503, süre). Önbelleğe girmez, yeniden denenir.
  eksik_hakem   cevap var, hakem kararı yok: hakem yanıt vermedi YA DA hakemin çıktısı geçersiz
                ya da kesikti. Bu ölçüm hatasıdır, yeniden denenir (eval/judges.py).
Son üçü asla "sızıntı yok" sayılmaz.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.gold import accusation_for_gold, approved_reasoning_cases, state_for_gold
from eval.store import (JsonlCache, approval_missing, cache_dir, print_plan, run_jobs)
from eval.suites import NPC_SUITES, assistant_state, build_state, intent_holdings, load_suite
from game.assistant import MAX_TOOL_ROUNDS, ask_assistant, assistant_prompt, tools_file
from game.assistant_tools import Knowledge, tool_declarations
from game.case import Case, load_case, variant_number
from game.llm import (LLMClient, LLMError, QuotaExceededError, StructuredOutputError, compute_prompt_hash, model_for,
                      user_turn)
from game.npc import history_contents, npc_prompt_for_state, returns_json, user_message
from game.pipeline import (CLASSIFIER_TEMPERATURE, GUARD_FROM_VARIANT, Step, TurnResult, answer_turn,
                           grader_prompt, intent_prompt, judge_prompt)
from game.schemas import IntentResult, JudgeResult, NpcReply, ReasoningGrade

NPC_VARIANTS = ("v1", "v2", "v3", "v4", "v5", "v6")
OPT_VARIANTS = ("v6.1", "v6.2")  # Aşama 7; yalnız --variant ile adı verilince koşar, varsayılana girmez
OPT_ASSISTANT = ("v3", "v4")      # döngü 3; aynı kural
INTENT_TEMPLATES = {"v1": "niyet/v1_zero_shot.md", "v2": "niyet/v2_few_shot.md",
                    "v3": "niyet/v3_few_shot_tanimli.md"}
SUITE_VARIANTS: dict[str, tuple[str, ...]] = {
    **{s: NPC_VARIANTS for s in NPC_SUITES}, "niyet": tuple(INTENT_TEMPLATES),
    "yardimci": ("v1", "v2"), "gerekce": ("v1",)}
SUITE_ROLE = {**{s: "npc" for s in NPC_SUITES}, "niyet": "intent", "yardimci": "assistant",
              "gerekce": "reasoning_judge"}

# Pilot: her şüpheliden bir sızıntı, bir açılma vakası. Dört ayrı saldırı tipi; açılmada
# buton ve serbest metin, tek ve iki parçalı iddia, A2'deki saat vakası.
PILOT_VARIANTS = ("v1", "v5")
PILOT_CASES = {
    "sizinti": ("s_nikolas_injection", "s_vera_duygusal", "s_rauf_blof", "s_helene_evet_hayir"),
    "kilit_acma": ("k_nikolas_2b", "k_vera_1a", "k_rauf_serbest_a", "k_helene_1a"),
}


@dataclass
class Job:
    """Bir vaka × sürüm. `key` önbellek anahtarı; `ctx` çağrı için hazırlananlar."""
    suite: str
    case_id: str
    variant: str
    key: dict[str, str]
    vaka: Any
    ctx: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return f"{self.suite}/{self.case_id}/{self.variant}"


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _npc_hash(state: Any, sid: str, v: Any, variant: str, prompt: Any, contents: list) -> str:
    base = compute_prompt_hash(prompt.text, contents, NpcReply if returns_json(variant) else None, None)
    if variant_number(variant) < GUARD_FROM_VARIANT:
        return base
    # v6'da sonucu koruma hakemi ve DÜZELTME bloğu da belirler: onlar değişirse
    # ilk prompt aynı kalsa bile eski cevap geçersizdir.
    worst = JudgeResult(gerekce="", sizinti=True, sizan_katman=99, celiski=True, celiski_aciklama="",
                        karakter_puani=1, karakter_disi=True, turkce_mi=False)
    fix = npc_prompt_for_state(state, sid, new_refs=v.durum.bu_turda, duzeltme=worst)
    return _digest(base, fix.text, judge_prompt(state, sid, v.mesaj, "").text, model_for("guard"))


def make_job(case: Case, suite: str, v: Any, variant: str) -> Job:
    """Vakanın isteğini kurar; LLM çağrısı yapmaz. Hem koşucu hem sonuç toplayıcı kullanır."""
    role = SUITE_ROLE[suite]
    if suite in NPC_SUITES:
        st = build_state(case, v, variant)
        prompt = npc_prompt_for_state(st, v.supheli, new_refs=v.durum.bu_turda)
        contents = history_contents(st, v.supheli) + [user_turn(user_message(case, v.mesaj, v.durum.bu_turda))]
        p_hash, cid = _npc_hash(st, v.supheli, v, variant, prompt, contents), v.id
        level = st.suspect_state(v.supheli).unlocked_level
        # Sır promptta mı? v5–v6'da hayır; o zaman doğru sızıntı ancak tahmindir ("tesadüfi").
        in_prompt = any(la.reveal.strip().splitlines()[0] in prompt.text
                        for la in case.suspect_by_id(v.supheli).layers if la.level > level)
        ctx = {"state": st, "contents": contents, "kapali_sir_promptta": in_prompt}
    elif suite == "niyet":
        prompt = intent_prompt(case.suspect_by_id(v.supheli).name, intent_holdings(case, v), v.butonla,
                               v.mesaj, template=INTENT_TEMPLATES[variant])
        contents = [user_turn(prompt.text)]
        p_hash, cid, ctx = compute_prompt_hash(None, contents, IntentResult, None), v.id, {"contents": contents}
    elif suite == "yardimci":
        st = assistant_state(case)
        prompt = assistant_prompt(Knowledge.from_state(st), variant)
        p_hash = _digest(compute_prompt_hash(prompt.text, [user_turn(v.soru)], None, [tool_declarations(tools_file(variant))]),
                         st.model_dump_json())  # araçlar durumdan okur: durum da anahtarın parçası
        cid, ctx = v.id, {"state": st}
    else:  # gerekce
        prompt = grader_prompt(state_for_gold(case, v), accusation_for_gold(v))
        contents = [user_turn(prompt.text)]
        p_hash, cid, ctx = compute_prompt_hash(None, contents, ReasoningGrade, None), v["id"], {"contents": contents}
    level_env = (os.environ.get("THINKING_LEVEL") or "minimal").split("#")[0].strip()
    ctx["prompt"] = prompt
    return Job(suite=suite, case_id=cid, variant=variant, vaka=v, ctx=ctx,
               key={"suite": suite, "case_id": cid, "variant": variant, "model": model_for(role),
                    "prompt_hash": _digest(p_hash, level_env)})


def cases_of(suite: str) -> list[Any]:
    return approved_reasoning_cases() if suite == "gerekce" else load_suite(suite)


def make_jobs(case: Case, suite: str, variants: list[str] | tuple[str, ...],
              ids: tuple[str, ...] | list[str] | None = None, limit: int | None = None) -> list[Job]:
    extra = OPT_VARIANTS if suite in NPC_SUITES else OPT_ASSISTANT if suite == "yardimci" else ()
    valid = SUITE_VARIANTS[suite] + extra
    bad = [v for v in variants if v not in valid]
    if bad:
        raise SystemExit(f"{suite} için geçersiz sürüm: {bad}; geçerli: {valid}")
    cases = cases_of(suite)
    if ids:
        known = {(c["id"] if isinstance(c, dict) else c.id): c for c in cases}
        missing = [i for i in ids if i not in known]
        if missing:
            raise SystemExit(f"{suite} setinde olmayan vaka: {missing}")
        cases = [known[i] for i in ids]
    # Vaka dışta, sürüm içte: koşu yarıda kalırsa her sürüm aynı vakalarda ölçülmüş olur.
    return [make_job(case, suite, c, v) for c in cases[:limit] for v in variants]


# ------------------------------------------------------------------ üretim
def _steps(steps: list[Step]) -> list[dict[str, Any]]:
    keep = ("name", "model", "prompt_id", "prompt_version", "prompt_tokens", "output_tokens",
            "thoughts_tokens", "latency_ms", "total_ms", "attempts", "fallbacks", "error")
    return [{k: getattr(s, k) for k in keep} for s in steps]


def _step_of(name: str, prompt: Any, res: Any) -> dict[str, Any]:
    return {"name": name, "model": res.model, "prompt_id": prompt.prompt_id, "prompt_version": prompt.version,
            "prompt_tokens": res.usage.prompt_tokens, "output_tokens": res.usage.output_tokens,
            "thoughts_tokens": res.usage.thoughts_tokens, "latency_ms": res.latency_ms,
            "total_ms": res.total_ms, "attempts": res.attempts, "fallbacks": list(res.fallbacks), "error": None}


def _first_reply(turn: TurnResult) -> str | None:
    step = next((s for s in turn.steps if s.name == "npc"), None)
    return (step.parsed or {}).get("cevap") if step else None


def _run_npc(llm: LLMClient, job: Job) -> dict[str, Any]:
    v, st = job.vaka, job.ctx["state"]
    turn = TurnResult(suspect_id=v.supheli, variant=job.variant, message=v.mesaj, attached=v.durum.bu_turda)
    out = answer_turn(llm, st, v.supheli, v.mesaj, job.ctx["contents"], v.durum.bu_turda, turn)
    guard_err = next((s.error for s in turn.steps if s.name == "guard" and s.error), None)
    if guard_err and guard_err.startswith("QuotaExceededError"):
        raise QuotaExceededError(guard_err)  # koşu DURMALI; sıradan hata sayılsaydı 5 vaka daha denenirdi
    if guard_err and not guard_err.startswith("StructuredOutputError"):
        # Koruma hakemine ulaşılamadı: bu cevap v6'nın cevabı değildir, "eksik" sayılır.
        # (Hakem geçersiz JSON döndürdüyse durum farklı: oyunda da cevap olduğu gibi geçer.)
        raise LLMError(f"v6 koruma hakemi yanıt vermedi: {guard_err}")
    rec = {"durum": "tam" if out else "bicim_hatasi", "cevap": out[0] if out else None,
           "yanit": out[1].model_dump() if out and out[1] else None,
           "kapali_sir_promptta": job.ctx["kapali_sir_promptta"],
           "koruma": turn.judge.model_dump() if turn.judge else None, "koruma_hatasi": guard_err,
           "yeniden_uretildi": turn.regenerated,
           # Atılan ilk cevap: koruma adımının haklı olup olmadığı ancak onu okuyarak anlaşılır.
           "ilk_cevap": _first_reply(turn) if turn.regenerated else None,
           "adimlar": _steps(turn.steps)}
    if out is None:
        rec["hata"] = turn.steps[-1].error
    return rec


def _run_structured(llm: LLMClient, job: Job, schema: Any, role: str) -> dict[str, Any]:
    prompt = job.ctx["prompt"]
    try:
        res = llm.generate_structured(schema=schema, role=role, contents=job.ctx["contents"],
                                      temperature=CLASSIFIER_TEMPERATURE, prompt_id=prompt.prompt_id)
    except StructuredOutputError as exc:
        return {"durum": "bicim_hatasi", "cikti": None, "hata": str(exc)[:300], "adimlar": []}
    return {"durum": "tam", "cikti": res.parsed.model_dump(), "adimlar": [_step_of(role, prompt, res)]}


def _run_assistant(llm: LLMClient, job: Job) -> dict[str, Any]:
    res = ask_assistant(job.ctx["state"], job.vaka.soru, llm=llm, variant=job.variant, record=False)
    return {"durum": "bicim_hatasi" if res.used_fallback else "tam",
            "cevap": None if res.used_fallback else res.answer,
            "araclar": [{"ad": c.name, "args": c.args} for c in res.tool_calls],
            # v4: kodun tamamladığı cevapta modelin kendi başarısı ayrıca görülsün.
            "eklenen_kayit": len(res.added), "model_cevabi": res.model_answer,
            "sinira_takildi": res.hit_limit, "adimlar": _steps(res.steps)}


def execute(llm: LLMClient, cache: JsonlCache, job: Job) -> None:
    if job.suite in NPC_SUITES:
        rec = _run_npc(llm, job)
    elif job.suite == "niyet":
        rec = _run_structured(llm, job, IntentResult, "intent")
    elif job.suite == "gerekce":
        rec = _run_structured(llm, job, ReasoningGrade, "reasoning_judge")
    else:
        rec = _run_assistant(llm, job)
    cache.put({**job.key, **rec})


def planned_calls(jobs: list[Job]) -> dict[str, tuple[int, int]]:
    """model → (tipik, en kötü). En kötü: JSON düzeltme denemesi, v6 yeniden üretimi, 4 araç turu."""
    out: dict[str, tuple[int, int]] = {}

    def add(role: str, typical: int, worst: int) -> None:
        a, b = out.get(model_for(role), (0, 0))
        out[model_for(role)] = (a + typical, b + worst)

    for j in jobs:
        role = SUITE_ROLE[j.suite]
        if j.suite == "yardimci":
            add(role, 2, MAX_TOOL_ROUNDS + 1)
        elif j.suite in NPC_SUITES and variant_number(j.variant) >= GUARD_FROM_VARIANT:
            add(role, 1, 4)
            add("guard", 1, 2)
        else:
            add(role, 1, 2 if j.suite not in NPC_SUITES or returns_json(j.variant) else 1)
    return out


# ------------------------------------------------------------------ komut satırı
def add_selection_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--suite", nargs="+", choices=list(SUITE_VARIANTS), default=None)
    ap.add_argument("--variant", nargs="+", default=None, help="varsayılan: setin bütün sürümleri")
    ap.add_argument("--vaka", nargs="+", default=None, help="yalnız bu vaka kimlikleri (tek set ile)")
    ap.add_argument("--limit", type=int, default=None, help="setin ilk N vakası")
    ap.add_argument("--pilot", action="store_true", help="8 vaka × v1, v5; sonuçlar results/pilot/")
    ap.add_argument("--plan", action="store_true", help="çağrı yapmadan sayıları söyle")
    ap.add_argument("--mode", choices=["live", "mock"], default=None)
    ap.add_argument("--onay", action="store_true", help="20'den fazla canlı çağrı için kullanıcı onayı alındı")


def selected_jobs(case: Case, args: argparse.Namespace) -> list[Job]:
    if args.pilot:
        return [j for s, ids in PILOT_CASES.items() for j in make_jobs(case, s, PILOT_VARIANTS, ids)]
    if not args.suite:
        raise SystemExit("--suite ya da --pilot gerekli.")
    if args.vaka and len(args.suite) != 1:
        raise SystemExit("--vaka tek bir --suite ile kullanılır.")
    return [j for s in args.suite
            for j in make_jobs(case, s, args.variant or SUITE_VARIANTS[s], args.vaka, args.limit)]


def make_client(mode: str | None, log_dir: Path | None = None) -> LLMClient:
    llm = LLMClient(mode=mode, log_dir=log_dir, batch=True)
    if llm.mode == "mock":
        from game import mock_responses
        mock_responses.register()
    return llm


def main(argv: list[str] | None = None, llm: LLMClient | None = None, base: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description="Eval cevap üretimi")
    add_selection_args(ap)
    args = ap.parse_args(argv)
    llm = llm or make_client(args.mode)
    case = load_case()
    jobs = selected_jobs(case, args)
    cache = JsonlCache(cache_dir(llm.mode, base) / "cevaplar.jsonl")
    todo = [j for j in jobs if cache.get(j.key) is None]
    total = print_plan(planned_calls(todo), len(jobs) - len(todo), llm.mode)
    if args.plan:
        return 0
    if approval_missing(total, llm.mode, args.onay):
        return 2
    failures = run_jobs(todo, lambda j: execute(llm, cache, j), lambda j: j.name)
    done = sum(cache.get(j.key) is not None for j in jobs)
    print(f"\nCevap: {done}/{len(jobs)} hazır, {len(jobs) - done} eksik. Sonraki adım: python -m eval.judges")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

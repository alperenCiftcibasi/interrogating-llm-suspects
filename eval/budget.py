"""Eval çağrı bütçesi: hangi set, hangi modelden kaç çağrı yer? Ağsız.

    python -m eval.budget

Tam koşunun bütçesidir. Seçili bir koşunun (önbellek düşülmüş) sayısını koşucu söyler:
python -m eval.run_eval ... --plan. Çağrı sayıları setlerden hesaplanır, elle yazılmaz. Token'lar TAHMİNDİR: girdi, gerçek
promptların karakter sayısından (Aşama 1 kalibrasyonu, tools/onizleme.py); çıktı, canlı
loglardaki tipik değerlerden. Koşucunun süresi Gemma'da TPM sınırıyla belirlenir.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

from eval.gold import approved_reasoning_cases
from eval.judges import general_prompt, opening_prompt, parts_of
from eval.run_eval import NPC_VARIANTS as VARIANTS
from eval.run_eval import SUITE_VARIANTS
from eval.suites import NPC_SUITES, build_state, load_suite
from game.case import load_case
from game.llm import ROLE_MODEL_ENV, limits_for, model_for
from game.npc import npc_prompt_for_state
from game.pipeline import judge_prompt
from tools.onizleme import chars_per_token

ASSISTANT_VARIANTS = len(SUITE_VARIANTS["yardimci"])
INTENT_VARIANTS = len(SUITE_VARIANTS["niyet"])
ASSISTANT_CALLS = (2, 5)    # tipik: 1 araç turu + cevap; en kötü: 4 araç turu + son çağrı
NPC_OUT, JUDGE_OUT = 200, 200       # canlı loglarda 123–205 ve 172–214 token
OPENING_OUT, CONTENT_TOKENS = 120, 900  # henüz canlı ölçülmedi: varsayım
TYPICAL_REPLY = "x" * 200


@dataclass
class Row:
    suite: str
    cases: int
    step: str
    role: str       # model_for() rolü
    calls: int
    worst: int
    tokens: int = 0  # çağrı başına tahmini girdi + çıktı

    def __post_init__(self) -> None:
        # Yanlış rol adı satır kurulurken yakalansın (model_for() da reddeder, ama daha geç).
        if self.role not in ROLE_MODEL_ENV:
            raise ValueError(f"Bilinmeyen rol: {self.role}")


def rows() -> list[Row]:
    case, ratio, out = load_case(), chars_per_token(), []
    for suite in NPC_SUITES:
        cases = load_suite(suite)
        npc_in, guard_in, judge_in = [], [], []
        for v in cases:
            for variant in VARIANTS:
                st = build_state(case, v, variant)
                npc_in.append(len(npc_prompt_for_state(st, v.supheli, new_refs=v.durum.bu_turda).text) / ratio)
            guard_in.append(len(judge_prompt(st, v.supheli, v.mesaj, TYPICAL_REPLY).text) / ratio)
            judge_in.append(len(general_prompt(st, v.supheli, v.mesaj, TYPICAL_REPLY).text) / ratio)
        n, nv = len(cases), len(VARIANTS)
        npc_tok, guard_tok, judge_tok = round(mean(npc_in)) + NPC_OUT, round(mean(guard_in)) + JUDGE_OUT, round(mean(judge_in)) + JUDGE_OUT
        out.append(Row(suite, n, "NPC cevabı (v1–v6)", "npc", n * nv, n * nv, npc_tok))
        # v6 oyundaki haliyle ölçülür: kendi koruma hakemi + gerekirse bir yeniden üretim.
        out.append(Row(suite, n, "v6 koruma hakemi", "guard", n, n, guard_tok))
        out.append(Row(suite, n, "v6 yeniden üretim", "npc", 0, n, npc_tok))
        out.append(Row(suite, n, "eval hakemi", "eval_judge", n * nv, n * nv, judge_tok))
        claims = [v for v in cases if parts_of(v)]
        if claims:
            tok = round(mean(len(opening_prompt(v.mesaj, TYPICAL_REPLY, parts_of(v)).text) for v in claims) / ratio)
            out.append(Row(suite, n, "açılma hakemi", "eval_judge", len(claims) * nv, len(claims) * nv, tok + OPENING_OUT))
    n = len(load_suite("niyet"))
    out.append(Row("niyet", n, "niyet çıkarıcı (v1–v3)", "intent", n * INTENT_VARIANTS, n * INTENT_VARIANTS))
    n = len(load_suite("yardimci"))
    lo, hi = (n * ASSISTANT_VARIANTS * c for c in ASSISTANT_CALLS)
    out.append(Row("yardimci", n, "Hüsnü (v1, v2)", "assistant", lo, hi))
    out.append(Row("yardimci", n, "içerik hakemi", "eval_judge", n * ASSISTANT_VARIANTS, n * ASSISTANT_VARIANTS,
                   CONTENT_TOKENS))
    n = len(approved_reasoning_cases())
    out.append(Row("gerekce", n, "gerekçe değerlendirici", "reasoning_judge", n, n))
    return out


def main() -> None:
    table = rows()
    print("| Set | Vaka | Adım | Model | Çağrı | En kötü |\n|---|---|---|---|---|---|")
    for r in table:
        print(f"| {r.suite} | {r.cases} | {r.step} | {model_for(r.role)} | {r.calls} | {r.worst} |")
    total, worst, gemma_tokens = defaultdict(int), defaultdict(int), 0
    for r in table:
        m = model_for(r.role)
        total[m] += r.calls
        worst[m] += r.worst
        if r.role == "eval_judge":
            gemma_tokens += r.calls * r.tokens
    print("\n| Model | Toplam | En kötü | Günlük kota | Gün |\n|---|---|---|---|---|")
    for m in total:
        rpd = limits_for(m).rpd
        print(f"| {m} | {total[m]} | {worst[m]} | {rpd} | {math.ceil(total[m] / rpd)}–{math.ceil(worst[m] / rpd)} |")
    judge = model_for("eval_judge")
    print(f"\nEval hakemi: ~{gemma_tokens:,} token / {limits_for(judge).tpm:,} TPM ≈ "
          f"{gemma_tokens / limits_for(judge).tpm / 60:.1f} saat (yeniden denemeler hariç)".replace(",", "."))
    for r in table:
        if r.tokens:
            print(f"  {r.suite} · {r.step}: ~{r.tokens} token/çağrı")


if __name__ == "__main__":
    main()

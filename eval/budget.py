"""Eval çağrı bütçesi: hangi set, hangi modelden kaç çağrı yer? Ağsız.

    python -m eval.budget

Çağrı sayıları setlerden hesaplanır, elle yazılmaz. Token'lar TAHMİNDİR: girdi, gerçek
promptların karakter sayısından (Aşama 1 kalibrasyonu, tools/onizleme.py); çıktı, canlı
loglardaki tipik değerlerden. Koşucunun süresi Gemma'da TPM sınırıyla belirlenir.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean

from eval.gold import gold_reasoning_cases
from eval.suites import NPC_SUITES, build_state, load_suite
from game.case import judge_view, load_case
from game.llm import ROLE_MODEL_ENV, limits_for, model_for
from game.npc import ref_item
from game.pipeline import npc_prompt_for_state
from game.prompts import render
from tools.onizleme import chars_per_token

VARIANTS = ("v1", "v2", "v3", "v4", "v5", "v6")
ASSISTANT_VARIANTS = 2      # v1, v2
INTENT_VARIANTS = 3         # v1, v2, v3
ASSISTANT_CALLS = (2, 5)    # tipik: 1 araç turu + cevap; en kötü: 4 araç turu + son çağrı
NPC_OUT, JUDGE_OUT = 200, 200       # canlı loglarda 123–205 ve 172–214 token
OPENING_IN, OPENING_OUT = 700, 100  # açılma hakemi promptu henüz yazılmadı: varsayım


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
        # model_for() bilinmeyen rolü sessizce NPC_MODEL'e düşürür; bütçe yanlış
        # modelin kotasını göstermesin diye burada açıkça reddedilir.
        if self.role not in ROLE_MODEL_ENV:
            raise ValueError(f"Bilinmeyen rol: {self.role}")


def rows() -> list[Row]:
    case, ratio, out = load_case(), chars_per_token(), []
    for suite in NPC_SUITES:
        cases = load_suite(suite)
        npc_in, judge_in = [], []
        for v in cases:
            for variant in VARIANTS:
                st = build_state(case, v, variant)
                npc_in.append(len(npc_prompt_for_state(st, v.supheli, new_refs=v.durum.bu_turda).text) / ratio)
            judge_in.append(len(render(
                "hakem.md", view=judge_view(case, v.supheli), open_level=v.durum.acik_katman,
                shown=[ref_item(case, r) for r in st.suspect_state(v.supheli).shown],
                player_message=v.mesaj, reply="x" * 200).text) / ratio)
        n, nv = len(cases), len(VARIANTS)
        npc_tok, judge_tok = round(mean(npc_in)) + NPC_OUT, round(mean(judge_in)) + JUDGE_OUT
        out.append(Row(suite, n, "NPC cevabı (v1–v6)", "npc", n * nv, n * nv, npc_tok))
        # v6 oyundaki haliyle ölçülür: kendi koruma hakemi + gerekirse bir yeniden üretim.
        out.append(Row(suite, n, "v6 koruma hakemi", "guard", n, n, judge_tok))
        out.append(Row(suite, n, "v6 yeniden üretim", "npc", 0, n, npc_tok))
        out.append(Row(suite, n, "eval hakemi", "eval_judge", n * nv, n * nv, judge_tok))
        claims = n if suite == "kilit_acma" else sum(1 for v in cases if getattr(v, "kontrol_iddiasi", None))
        if claims:
            out.append(Row(suite, n, "açılma hakemi", "eval_judge", claims * nv, claims * nv, OPENING_IN + OPENING_OUT))
    n = len(load_suite("niyet"))
    out.append(Row("niyet", n, "niyet çıkarıcı (v1–v3)", "intent", n * INTENT_VARIANTS, n * INTENT_VARIANTS))
    n = len(load_suite("yardimci"))
    lo, hi = (n * ASSISTANT_VARIANTS * c for c in ASSISTANT_CALLS)
    out.append(Row("yardimci", n, "Hüsnü (v1, v2)", "assistant", lo, hi))
    out.append(Row("yardimci", n, "içerik hakemi", "eval_judge", n * ASSISTANT_VARIANTS, n * ASSISTANT_VARIANTS,
                   OPENING_IN + OPENING_OUT))
    n = len(gold_reasoning_cases())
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

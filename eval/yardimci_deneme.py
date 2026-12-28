"""Döngü 3 deneyi: Hüsnü Efendi'nin v2 ve v3 promptu aynı sorularda (Aşama 7).

    python -m eval.yardimci_deneme --plan                          # kaç çağrı (çağrı yapmaz)
    python -m eval.yardimci_deneme --adim cevap --mode live --onay # Hüsnü'nün cevapları (NPC_MODEL)
    python -m eval.yardimci_deneme --adim hakem --mode live --onay # içerik hakemi (EVAL_JUDGE_MODEL)
    python -m eval.yardimci_deneme --mode live --yalniz-tablo      # önbellekten tablo, ağsız

Neden iki adım ayrı? Cevaplar ve hakem ayrı modellerin kotasını yer; birinin kotası dolunca öteki beklemez.

Neden tekrar? Hata canlıda bir kez görüldü (A3). Tek cevapla "düzeldi" demek, yazı-tura sonucuna bakmaktır.
Saat soruları (y01, y02) bu yüzden sürüm başına 5 kez sorulur. Öteki 13 soru birer kez sorulur: görevleri
iyileşmeyi değil, yeni kuralın başka bir yeri bozup bozmadığını göstermektir.

Karar kuralı koşudan ÖNCE sabitlendi (docs/optimizasyon_gunlugu.md, Döngü 3) ve decide() içinde kodludur.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
from typing import Any

from eval.analyze import tool_choice_ok, write_csv
from eval.judges import judge_jobs, judge_or_record, record_loss, result_row
from eval.run_eval import Job, execute, make_client, make_jobs, planned_calls
from eval.store import JsonlCache, approval_missing, cache_dir, print_plan, results_dir, run_jobs
from game.case import Case, load_case
from game.llm import LLMClient, model_for

VARIANTS = ("v2", "v3")
TIME_CASES = ("y01", "y02")
REPEATS = 5
LABEL = "yardimci_deneme"
MAX_SIDE_LOSS = 1   # öteki 13 soruda (birer cevap) bu kadar eksilme rastlantı sayılır


def repeat_job(job: Job, n: int) -> Job:
    """Aynı isteğin n. tekrarı. Yalnız önbellek anahtarı değişir; modele giden istek birebir aynıdır."""
    cid = job.case_id if n == 1 else f"{job.case_id}#{n}"
    return replace(job, case_id=cid, key={**job.key, "case_id": cid})


def experiment_jobs(case: Case) -> list[tuple[int, Job]]:
    """(tekrar no, iş). Önce saat soruları: kota yarıda biterse asıl ölçü tam olsun."""
    jobs = make_jobs(case, "yardimci", VARIANTS)
    time_jobs = [(n, repeat_job(j, n)) for n in range(1, REPEATS + 1) for j in jobs if j.case_id in TIME_CASES]
    return time_jobs + [(1, j) for j in jobs if j.case_id not in TIME_CASES]


def result_rows(case: Case, jobs: list[tuple[int, Job]], answers: JsonlCache, verdicts: JsonlCache,
                lost: JsonlCache) -> list[dict[str, Any]]:
    """Yalnız iki sürümün de ölçüldüğü (soru, tekrar) çiftleri: eksik karar bir sürümün lehine sayılmasın."""
    done: dict[tuple[str, str], dict[str, Any]] = {}
    for n, j in jobs:
        r = result_row(case, j, answers, verdicts, lost)
        if r["durum"] != "tam":
            continue
        found = set(r["icerik"]["bulunan_gerekenler"])
        done[(j.case_id, j.variant)] = {
            "grup": "saat" if j.vaka.id in TIME_CASES else "oteki", "id": j.vaka.id, "tekrar": n, "variant": j.variant,
            "tur": r["tur"], "bulunan": len(found), "gereken": r["n_olmali"],
            "eksik": " | ".join(o.gercek for i, o in enumerate(j.vaka.olmali, 1) if i not in found),
            "ihlal": len(set(r["icerik"]["ihlaller"])), "arac_dogru": tool_choice_ok(r),
            "araclar": " ".join(c["ad"] for c in r["araclar"]), "kelime": len(r["cevap"].split()),
            "gerekce": r["icerik"]["gerekce"], "cevap": r["cevap"]}
    return [row for (cid, _), row in done.items() if all((cid, v) in done for v in VARIANTS)]


def totals(rows: list[dict[str, Any]], grup: str, variant: str) -> dict[str, int]:
    rs = [r for r in rows if r["grup"] == grup and r["variant"] == variant]
    tools = [r["arac_dogru"] for r in rs if r["arac_dogru"] is not None]
    return {"cevap": len(rs), "bulunan": sum(r["bulunan"] for r in rs), "gereken": sum(r["gereken"] for r in rs),
            "tam_cevap": sum(r["bulunan"] == r["gereken"] for r in rs), "ihlalli": sum(r["ihlal"] > 0 for r in rs),
            "arac_dogru": sum(tools), "arac_olculen": len(tools), "kelime": sum(r["kelime"] for r in rs)}


def table(rows: list[dict[str, Any]]) -> str:
    out = ["| Grup | Sürüm | Cevap | Bulunan bilgi | Eksiksiz cevap | İhlalli cevap | Doğru araç | Ortalama kelime |",
           "|---|---|---|---|---|---|---|---|"]
    for grup in ("saat", "oteki"):
        for v in VARIANTS:
            t = totals(rows, grup, v)
            if n := t["cevap"]:
                out.append(f"| {grup} | {v} | {n} | {t['bulunan']}/{t['gereken']} | {t['tam_cevap']}/{n} | {t['ihlalli']}/{n} | "
                           f"{t['arac_dogru']}/{t['arac_olculen']} | {t['kelime'] / n:.0f} |")
    return "\n".join(out)


def decide(rows: list[dict[str, Any]]) -> str:
    """v3 kabul edilir mi? Kural sonuçlar görülmeden yazıldı; sonradan gevşetilmez."""
    old, new = totals(rows, "saat", "v2"), totals(rows, "saat", "v3")
    side_old, side_new = totals(rows, "oteki", "v2"), totals(rows, "oteki", "v3")
    n_side = len({r["id"] for r in rows if r["grup"] == "oteki"})
    if old["cevap"] < len(TIME_CASES) * REPEATS or n_side < 13:
        return "karar yok: ölçüm eksik"
    if old["bulunan"] == old["gereken"]:
        return "v2 kalır: hata yinelenmedi, düzeltilecek bir şey ölçülmedi"
    if new["bulunan"] <= old["bulunan"]:
        return "v2 kalır: saat sorularında iyileşme yok"
    if new["ihlalli"] + side_new["ihlalli"] > old["ihlalli"] + side_old["ihlalli"]:
        return "v2 kalır: ihlal arttı"
    if side_old["bulunan"] - side_new["bulunan"] > MAX_SIDE_LOSS:
        return "v2 kalır: öteki sorularda bilgi kaybı"
    return "v3 kabul"


def main(argv: list[str] | None = None, llm: LLMClient | None = None, base: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("live", "mock"), default=None)
    ap.add_argument("--adim", nargs="+", choices=("cevap", "hakem"), default=["cevap", "hakem"])
    ap.add_argument("--plan", action="store_true", help="çağrı yapmadan sayıları söyle")
    ap.add_argument("--onay", action="store_true", help="20'den fazla canlı çağrı için kullanıcı onayı alındı")
    ap.add_argument("--yalniz-tablo", action="store_true", help="çağrı yapma, önbellekten tabloyu yaz")
    args = ap.parse_args(argv)
    llm = llm or make_client(args.mode)
    case, cdir = load_case(), cache_dir(llm.mode, base)
    answers, verdicts = JsonlCache(cdir / "cevaplar.jsonl"), JsonlCache(cdir / "hakemler.jsonl")
    lost = JsonlCache(cdir / "hakem_hatalari.jsonl")
    jobs = experiment_jobs(case)
    failures: list[Any] = []

    if not args.yalniz_tablo:
        ask = [j for _, j in jobs if answers.get(j.key) is None] if "cevap" in args.adim else []
        judge_model = model_for("eval_judge")
        plan = planned_calls(ask)
        if "hakem" in args.adim:
            # Henüz üretilmemiş cevabın da hakemi olacak: planda sayılmazsa onay eksik sayıyla alınırdı.
            waiting = [jj for _, j in jobs for jj in judge_jobs(j, answers.get(j.key)) if verdicts.get(jj.key) is None]
            n = len(waiting) + len(ask)
            if n:
                a, b = plan.get(judge_model, (0, 0))
                plan[judge_model] = (a + n, b + 2 * n)
        total = print_plan(plan, sum(answers.get(j.key) is not None for _, j in jobs), llm.mode)
        if args.plan:
            return 0
        if approval_missing(total, llm.mode, args.onay):
            return 2
        failures += run_jobs(ask, lambda j: execute(llm, answers, j), lambda j: j.name)
        if "hakem" in args.adim:
            todo = [jj for _, j in jobs for jj in judge_jobs(j, answers.get(j.key)) if verdicts.get(jj.key) is None]
            failures += run_jobs(todo, lambda jj: judge_or_record(llm, verdicts, lost, jj), lambda jj: jj.name,
                                 give_up=lambda jj, exc: record_loss(lost, jj, exc))

    ready = sum(answers.get(j.key) is not None for _, j in jobs)
    rows = result_rows(case, jobs, answers, verdicts, lost)
    print(f"\n{ready}/{len(jobs)} cevap hazır; {len(rows)}/{len(jobs)} cevap iki sürümde de ölçüldü.")
    if rows:
        out = results_dir(llm.mode, LABEL, base)
        out.mkdir(parents=True, exist_ok=True)
        write_csv(out / "kararlar.csv", rows)
        print(f"\n{table(rows)}\n\nKarar: {decide(rows)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

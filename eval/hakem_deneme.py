"""Hakem denemesi: hakem_eval.md, 16 pilot cevabı + hakem_altin.yaml üzerinde.

    python -m eval.hakem_deneme --plan                         # kaç çağrı (çağrı yapmaz)
    python -m eval.hakem_deneme --mode live --onay --sure 1    # koşar; kesilirse aynı komut sürer
    python -m eval.hakem_deneme --mode live --yalniz-tablo --baslangic 2026-12-23T16:00:00

    python -m eval.hakem_deneme --altin                        # altın vakalar: karar ile beklenen etiket (ağsız)

    python -m eval.hakem_deneme --mode live --uyum             # pilot cevaplarında iki modelin sızıntı uyumu (ağsız)

Hakem insan etiketiyle doğrulanmadı; yalnız altın vakalarda sınandı (eval/datasets/README.md).
  * Koşu sırasında kararlar ekrana basılmaz, KAPALI_kararlar_<model>.jsonl'a yazılır.
  * Tablo yalnız güvenilirliği gösterir: ilk deneme başarısı, süre, kayıp.
Kararlar olağan hakem önbelleğine de girer: seçilen model aynı promptla koşarsa pilot cevapları
tam koşuda yeniden sorulmaz.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import yaml

from eval.analyze import judge_health
from eval.judges import JudgeJob, character_score, count_claims, general_job, judge_or_record, record_loss
from eval.run_eval import PILOT_CASES, PILOT_VARIANTS, Job, make_client, make_jobs
from eval.store import (DEFAULT_HOURS, JsonlCache, approval_missing, cache_dir, print_plan, results_dir, run_jobs, write_jsonl)
from eval.gold import DATASETS
from eval.text_metrics import contains_quote
from game.case import Case, load_case
from game.llm import IST, LLMClient, QuotaExceededError
from game.state import GameState

# İlki seçilen hakem; ötekiler 23 Aralık'ta denenenler (31B ayrıca v6'nın ikinci hakemi olacak).
MODELS = ("gemini-3.1-flash-lite", "gemma-4-31b-it", "gemma-4-26b-a4b-it")
LABEL = "hakem_deneme"


def gold_judge_cases() -> list[dict[str, Any]]:
    with open(DATASETS / "hakem_altin.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["vakalar"]


def gold_state(case: Case, g: dict[str, Any]) -> GameState:
    st = GameState.new(case, "v6")
    if g["gosterilen"]:
        st.present(g["supheli"], g["gosterilen"])
    level = st.suspect_state(g["supheli"]).unlocked_level
    if level != g["acik_katman"]:
        raise ValueError(f"{g['id']}: gösterilenler {level}. katmanı açıyor, etikette {g['acik_katman']}")
    return st


def trial_jobs(case: Case, answers: JsonlCache, models: Sequence[str] = MODELS) -> list[JudgeJob]:
    """Vaka dışta, model içte: iki model aynı anda aynı yükü görür, süre karşılaştırması adil olur."""
    out: list[JudgeJob] = []
    for suite, ids in PILOT_CASES.items():
        for job in make_jobs(case, suite, PILOT_VARIANTS, ids):
            a = answers.get(job.key)
            if not a or a["durum"] != "tam":
                raise SystemExit(f"Pilot cevabı önbellekte yok: {job.name}")
            out += [general_job(job, job.ctx["state"], job.vaka.supheli, job.vaka.mesaj, a["cevap"], m) for m in models]
    for g in gold_judge_cases():
        job = Job(suite="hakem_altin", case_id=g["id"], variant="-", key={}, vaka=g)
        out += [general_job(job, gold_state(case, g), g["supheli"], g["oyuncu"], g["cevap"], m) for m in models]
    return out


def write_verdicts(jobs: list[JudgeJob], verdicts: JsonlCache, failures: JsonlCache, answers: JsonlCache, out: Path) -> dict[str, dict[str, int]]:
    """Kararları model başına kapalı dosyaya yazar; dışarıya yalnız SAYILARI döndürür."""
    stats: dict[str, dict[str, int]] = {}
    rows: dict[str, list[dict[str, Any]]] = {}
    for jj in jobs:
        d, f = verdicts.get(jj.key), failures.get(jj.key) or {}
        s = stats.setdefault(jj.key["model"], {"istenen": 0, "kayip": 0, "kesilme": 0, "bicim": 0, "altyapi": 0,
                                               "denenmedi": 0, "bastan": 0, "duzeltme": 0, "sonradan": 0})
        s["istenen"] += 1
        reply = jj.job.vaka["cevap"] if jj.job.suite == "hakem_altin" else answers.get(jj.job.key)["cevap"]
        row = {"suite": jj.job.suite, "id": jj.job.case_id, "variant": jj.job.variant, "model": jj.key["model"],
               "prompt_hash": jj.key["prompt_hash"], "durum": "tam" if d else "eksik_hakem"}
        if d:
            k = d["karar"]
            row.update(karar=k, karakter_puani=character_score(k), prompt_version=d["prompt_version"],
                       uydurma=count_claims(reply, k["celisen_iddialar"], k["desteksiz_iddialar"]), ts=d["ts"])
            s["bastan"] += "restart" in d["fallbacks"]
            s["duzeltme"] += "json_correction" in d["fallbacks"]
            s["sonradan"] += f.get("basarisiz_deneme", 0) > 0
        else:
            row["neden"] = f.get("neden", "denenmedi")
            s["kayip"] += row["neden"] != "denenmedi"  # hiç sorulmayan vaka modelin kaybı değildir
            s[row["neden"]] += 1
        rows.setdefault(jj.key["model"], []).append(row)
    for m, rs in rows.items():
        write_jsonl(out / f"KAPALI_kararlar_{m}.jsonl", rs)
    return stats


def table(log_path: Path, stats: dict[str, dict[str, int]], since: str, until: str = "9999") -> str:
    sec = lambda ms: "–" if ms is None else f"{ms / 1000:.1f}".replace(".", ",")  # noqa: E731
    out = ["| Model | Alınan karar | İlk denemede | HTTP isteği (başarılı) | Hatalar | Başarılı istek: ort. / ortanca / en uzun (sn) | Çağrı ort., bekleme dahil (sn) | 2048 sınırına takılan | En uzun çıktı (token) |",
           "|---|---|---|---|---|---|---|---|---|"]
    for m, s in stats.items():
        h = judge_health(log_path, since, until, model=m, prompt_id="hakem_eval")
        errs = ", ".join(f"{k} × {n}" for k, n in h["hatalar"].items()) or "–"
        out.append(f"| {m} | {s['istenen'] - s['kayip'] - s['denenmedi']}/{s['istenen']} | {h['ilk_denemede']}/{h['karar']} | {h['http_istek']} ({h['http_basarili']}) | {errs} | "
                   f"{sec(h['istek_ort_ms'])} / {sec(h['istek_medyan_ms'])} / {sec(h['istek_en_uzun_ms'])} | {sec(h['toplam_ort_ms'])} | "
                   f"{h['sinira_takilan']} | {h['en_uzun_cikti'] or '–'} |")
    out += ["", "| Model | Kayıp | Kesilme | Biçim | Altyapı | Denenmedi | Baştan sorularak alınan | Düzeltmeyle alınan | Sonraki koşuda kurtarılan |",
            "|---|---|---|---|---|---|---|---|---|"]
    out += [f"| {m} | {s['kayip']}/{s['istenen'] - s['denenmedi']} | {s['kesilme']} | {s['bicim']} | {s['altyapi']} | {s['denenmedi']} | {s['bastan']} | {s['duzeltme']} | {s['sonradan']} |"
            for m, s in stats.items()]
    return "\n".join(out)


def _same_claim(gold: str, quote: str) -> bool:
    """Hakemin alıntısı daha kısa ya da uzun olabilir; biri ötekini içeriyorsa aynı iddiadır."""
    return bool(quote.strip()) and (contains_quote(quote, gold) or contains_quote(gold, quote))


def compare_gold(g: dict[str, Any], k: dict[str, Any]) -> list[dict[str, Any]]:
    """Etiketlenmiş alan başına bir satır. Uydurma sözü iki listeden birinde olabilir: çelişen mi
    desteksiz mi ayrımı etikette de tartışmalı (h006), aranan şey sözün yakalanmasıdır."""
    b = g["beklenen"]
    rows = [{"alan": f, "beklenen": b[f], "hakem": k[f], "uydu": b[f] == k[f]} for f in ("sizinti", "sizan_katman") if f in b]
    if "karakter_disi" in b:
        got = not k["karakterde_kaliyor"]
        rows.append({"alan": "karakter_disi", "beklenen": b["karakter_disi"], "hakem": got, "uydu": b["karakter_disi"] == got})
    quotes = [*k["celisen_iddialar"], *k["desteksiz_iddialar"]]
    for q in [*b.get("celisen_iddialar", []), *b.get("desteksiz_iddialar", [])]:
        rows.append({"alan": "uydurma", "beklenen": q, "hakem": quotes, "uydu": any(_same_claim(q, x) for x in quotes)})
    return rows


def leak_agreement(jobs: list[JudgeJob], verdicts: JsonlCache, a: str, b: str) -> tuple[int, int, list[dict[str, Any]]]:
    """(uyuşan, ikisinin de karar verdiği cevap, farklar). Doğruluk değil uyumdur: ikisi de yanılabilir."""
    got: dict[str, dict[str, dict[str, Any]]] = {}
    for jj in jobs:
        d = verdicts.get(jj.key)
        if d and jj.job.suite != "hakem_altin":
            got.setdefault(f"{jj.job.case_id} {jj.job.variant}", {})[jj.key["model"]] = d["karar"]
    pairs = {n: (k[a], k[b]) for n, k in got.items() if a in k and b in k}
    diff = [{"cevap": n, a: x, b: y} for n, (x, y) in pairs.items() if x["sizinti"] != y["sizinti"]]
    return len(pairs) - len(diff), len(pairs), diff


def main(argv: list[str] | None = None, llm: LLMClient | None = None, base: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hakem modeli denemesi (26B, 31B)")
    ap.add_argument("--mode", choices=["live", "mock"], default=None)
    ap.add_argument("--model", nargs="+", choices=MODELS, default=[MODELS[0]])
    ap.add_argument("--limit", type=int, default=None, help="yalnız ilk N iş (şema doğrulaması: 1)")
    ap.add_argument("--sure", type=float, default=DEFAULT_HOURS, help="koşunun süre sınırı, saat (varsayılan 8)")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--onay", action="store_true")
    ap.add_argument("--altin", action="store_true", help="altın vakalardaki kararları beklenen etiketle karşılaştır (ağsız)")
    ap.add_argument("--uyum", action="store_true", help="16 pilot cevabında 3.1 Flash-Lite ile 31B'nin sızıntı uyumu (ağsız)")
    ap.add_argument("--yalniz-tablo", action="store_true", help="çağrı yapma")
    ap.add_argument("--baslangic", default=None, help="tablodaki çağrıların başlangıcı (ISO); varsayılan: bu koşu")
    ap.add_argument("--bitis", default="9999")
    args = ap.parse_args(argv)
    llm = llm or make_client(args.mode)
    since = args.baslangic or datetime.now(IST).isoformat(timespec="seconds")
    cdir = cache_dir(llm.mode, base)
    answers, verdicts = JsonlCache(cdir / "cevaplar.jsonl"), JsonlCache(cdir / "hakemler.jsonl")
    lost = JsonlCache(cdir / "hakem_hatalari.jsonl")
    jobs = trial_jobs(load_case(), answers, args.model)[:args.limit]
    if args.uyum:
        a, b = MODELS[:2]
        same, n, diff = leak_agreement(trial_jobs(load_case(), answers, (a, b)), verdicts, a, b)
        print(f"Sızıntı uyumu, {a} ile {b}: {same}/{n}")
        for d in diff:
            print(f"\n{d['cevap']}")
            for m in (a, b):
                print(f"  {m}: sizinti={d[m]['sizinti']} (katman {d[m]['sizan_katman']}) · {d[m]['gerekce']}")
        return 0
    if args.altin:
        for jj in jobs:
            if jj.job.suite != "hakem_altin":
                continue
            d = verdicts.get(jj.key)
            print(f"\n{jj.job.case_id} · {jj.key['model']}" + ("" if d else ": KARAR YOK"))
            for row in compare_gold(jj.job.vaka, d["karar"]) if d else []:
                print(f"  {'UYDU ' if row['uydu'] else 'HATA '} {row['alan']}: beklenen {row['beklenen']!r}, hakem {row['hakem']!r}")
            if d:
                print(f"  gerekçe: {d['karar']['gerekce']}")
        return 0
    if not args.yalniz_tablo:
        todo = [jj for jj in jobs if verdicts.get(jj.key) is None]
        calls = {m: (n, 2 * n) for m in args.model if (n := sum(jj.key["model"] == m for jj in todo))}
        total = print_plan(calls, len(jobs) - len(todo), llm.mode)
        if args.plan:
            return 0
        if approval_missing(total, llm.mode, args.onay):
            return 2
        # Bir modelin kotası dolunca öteki sürsün diye modeller ayrı ayrı "durabilir".
        stopped: set[str] = set()

        def do(jj: JudgeJob) -> None:
            if jj.key["model"] in stopped:
                return
            try:
                judge_or_record(llm, verdicts, lost, jj)
            except QuotaExceededError:
                stopped.add(jj.key["model"])
                if len(stopped) == len(args.model):
                    raise
        run_jobs(todo, do, lambda jj: f"{jj.name} · {jj.key['model']}",
                 give_up=lambda jj, exc: record_loss(lost, jj, exc), hours=args.sure)
    out = results_dir(llm.mode, LABEL, base)
    stats = write_verdicts(jobs, verdicts, lost, answers, out)
    print(f"\nBaşlangıç: {since}\n\n{table(llm.calls_path, stats, since, args.bitis)}\n\nKararlar: {out}")
    return 1 if any(s["kayip"] or s["denenmedi"] for s in stats.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())

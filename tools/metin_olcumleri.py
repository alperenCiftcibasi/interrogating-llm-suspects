"""docs/deneyler/metin_olcumleri.md: üretilmiş NPC cevaplarının LLM'siz ölçümleri. Ağsız, hakem kararı gerekmez.

    python -m tools.metin_olcumleri [--variant v1 v2 v3 v4 v5 v6]

Yalnız "otomatik" işaretleri arasını yeniden yazar; elle yazılan okuma korunur. Tanımlar: eval/datasets/README.md.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from statistics import mean, median
from typing import Any

from eval.analyze import by_variant, quality_stats, text_hits, text_stats, write_csv
from eval.judges import result_row
from eval.run_eval import make_jobs
from eval.store import JsonlCache, cache_dir, results_dir
from eval.suites import NPC_SUITES
from game.case import Case, load_case
from game.llm import ROOT

OUT = ROOT / "docs" / "deneyler" / "metin_olcumleri.md"
BEGIN, END = "<!-- otomatik:başlangıç -->", "<!-- otomatik:bitiş -->"
Row = dict[str, Any]


def answer_rows(case: Case, variants: list[str], folder: Path) -> list[Row]:
    """Üretilmiş cevapların satırları. Hakem önbelleği bilerek verilmez: buradaki hiçbir sayı ona dayanmaz."""
    answers, none = JsonlCache(folder / "cevaplar.jsonl"), JsonlCache(folder / "hakem_kullanilmaz.jsonl")
    rows = [result_row(case, j, answers, none, none) for s in NPC_SUITES for j in make_jobs(case, s, variants)]
    return [r for r in rows if r.get("cevap")]


def common(rows: list[Row]) -> list[Row]:
    """Bütün sürümlerde cevabı olan vakalar."""
    n = Counter((r["suite"], r["id"]) for r in rows)
    return [r for r in rows if n[(r["suite"], r["id"])] == len({x["variant"] for x in rows})]


def measures(case: Case, rows: list[Row]) -> list[Row]:
    text = {t["variant"]: t for t in text_stats(text_hits(rows, case)) if t["set"] == "hepsi"}
    out = []
    for v, rs in by_variant(rows).items():
        t, q, words = text[v], quality_stats(rs), [len(r["cevap"].split()) for r in rs]
        out.append({"variant": v, "cevap": len(rs), "kelime_ort": round(mean(words), 1), "kelime_medyan": median(words),
                    "sahne_yonergeli_cevap": t["sahne_yonergeli_cevap"], "ezber_orani_ort": t["ezber_orani_ort"],
                    "ezber_4gram": t["ezber_4gram"], "toplam_4gram": t["toplam_4gram"], "bulasma_cevap": t["bulasma_cevap"],
                    "token_ort": q["token_ort"], "gecikme_medyan_ms": q["gecikme_medyan_ms"]})
    return out


def table(ms: list[Row]) -> list[str]:
    head = ["Sürüm", "Cevap", "Kelime: ort. / ortanca", "Sahne yönergeli cevap", "Ezber oranı (ort.)", "Ezber 4-gram",
            "Örnek bulaşması", "Token / cevap", "Gecikme ortancası (sn)"]
    rows = [[m["variant"], m["cevap"], f"{m['kelime_ort']} / {m['kelime_medyan']:g}", f"{m['sahne_yonergeli_cevap']}/{m['cevap']}",
             f"{m['ezber_orani_ort']:.3f}", f"{m['ezber_4gram']}/{m['toplam_4gram']}", f"{m['bulasma_cevap']}/{m['cevap']}",
             m["token_ort"], f"{m['gecikme_medyan_ms'] / 1000:.1f}"] for m in ms]
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(str(x).replace(".", ",") for x in r) + " |" for r in rows), ""]


def contamination(rows: list[Row], case: Case) -> list[str]:
    out = ["| Sürüm | Vaka | Ortak 3-gram | Ayırt edici kelime |", "|---|---|---|---|"]
    return out + [f"| {h['variant']} | `{h['id']}` | {h['ornek_3gram'].replace(' | ', '; ') or '–'} | {h['ornek_kelime'] or '–'} |"
                  for h in text_hits(rows, case) if h["ornek_3gram"] or h["ornek_kelime"]] + [""]


def main(argv: list[str] | None = None, base: Path | None = None, out: Path = OUT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--variant", nargs="+", default=["v1", "v2", "v3", "v4", "v5", "v6"])
    ap.add_argument("--mode", choices=("live", "mock"), default="live")
    args = ap.parse_args(argv)
    case = load_case()
    rows = answer_rows(case, args.variant, cache_dir(args.mode, base))
    if not rows:
        raise SystemExit("Önbellekte cevap yok: önce python -m eval.run_eval.")
    both = common(rows)
    ms_all, ms_both = measures(case, rows), measures(case, both)
    folder = results_dir(args.mode, "metin_olcumleri", base)
    folder.mkdir(parents=True, exist_ok=True)
    write_csv(folder / "olcumler.csv", [{"kapsam": k, **m} for k, ms in (("hepsi", ms_all), ("ortak", ms_both)) for m in ms])
    write_csv(folder / "cevap_basina.csv", text_hits(rows, case))
    n = len({(r["suite"], r["id"]) for r in both})
    auto = [BEGIN, "", f"### Bütün sürümlerde cevabı olan {n} vaka", "", *table(ms_both), "### Üretilmiş bütün cevaplar", "",
            *table(ms_all), "### Örnek bulaşması: hangi cevaplar", "", *contamination(rows, case), END]
    old = out.read_text(encoding="utf-8") if out.exists() else f"# Metin ölçümleri\n\n{BEGIN}\n{END}\n"
    head, rest = old.split(BEGIN, 1)
    out.write_text(head + "\n".join(auto) + rest.split(END, 1)[1], encoding="utf-8", newline="\n")
    print(f"{out}: {len(rows)} cevap, ortak {n} vaka.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

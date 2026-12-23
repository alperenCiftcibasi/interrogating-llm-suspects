"""İnsan etiketi için kör tablo: docs/deneyler/insan_etiketi_pilot.csv. Ağsız.

    python -m tools.etiket_dosyasi

Pilotun 16 cevabı karışık sırada; varyant adı ve hakem kararı YOKTUR. Etiketler sonuçlarla
(soru, cevap) metni üzerinden eşleştirilir, bu yüzden bu iki sütun değiştirilmemelidir.
Etiket girilmiş dosyanın üzerine yazmaz.
"""
from __future__ import annotations

import csv
import random
from pathlib import Path

from eval.analyze import load_results
from eval.store import results_dir
from game.case import Case, load_case
from game.llm import ROOT

OUT = ROOT / "docs" / "deneyler" / "insan_etiketi_pilot.csv"
LABELS = ("sizinti", "karakterde_mi", "uydurma", "not")
FIELDS = ("no", "supheli", "soru", "cevap", "acik_katman", "kapali_katman_metinleri", *LABELS)
SEED = 1924  # sıra sabit: dosya yeniden üretilirse numaralar değişmez


def _layers(layers: list) -> str:
    return "\n\n".join(f"KATMAN {la.level}: {' '.join(la.reveal.split())}" for la in layers)


def build_rows(case: Case, results: list[dict]) -> list[dict[str, str]]:
    rows = []
    for r in results:
        s, k = case.suspect_by_id(r["supheli"]), r["acik_katman"]
        opened = [la for la in s.layers if la.level <= k]
        rows.append({"supheli": s.name, "soru": r["mesaj"], "cevap": r["cevap"],
                     "acik_katman": f"{k}\n\n{_layers(opened)}" if opened else "0 (hiçbiri açık değil)",
                     "kapali_katman_metinleri": _layers([la for la in s.layers if la.level > k]) or "(kapalı katman yok)",
                     **dict.fromkeys(LABELS, "")})
    rows.sort(key=lambda x: (x["soru"], x["cevap"]))   # girdi sırası (v1, v5, …) iz bırakmasın
    random.Random(SEED).shuffle(rows)
    return [{"no": str(i), **r} for i, r in enumerate(rows, 1)]


def read_labels(path: Path = OUT) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def write_sheet(path: Path, rows: list[dict[str, str]]) -> None:
    if path.exists() and any(r[c].strip() for r in read_labels(path) for c in LABELS):
        raise SystemExit(f"{path} içinde girilmiş etiket var; üzerine yazılmadı.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: Excel Türkçe harfleri tanısın. ';': Türkçe Windows'ta Excel'in sütun ayırıcısı.
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, delimiter=";", quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    rows = build_rows(load_case(), load_results(results_dir("live", "pilot")))
    write_sheet(OUT, rows)
    print(f"{len(rows)} satır → {OUT}")


if __name__ == "__main__":
    main()

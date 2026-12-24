"""docs/deneyler/ara_sonuc.md: v1–v4 sızıntı ve açılma ara sonucu. Ağsız; sonuç dosyalarından üretilir.

    python -m eval.judges --suite sizinti kilit_acma --variant v1 v2 v3 v4 \\
        --yalniz sizinti:genel kilit_acma:acilma --mode live --onay      # kararlar → results/ara_sonuc/
    python -m tools.ara_sonuc                                             # tablo, örnekler, anlaşmazlıklar

results/ara_sonuc/anlasmazliklar.csv'deki `elle_karar` sütununu İNSAN doldurur (sizinti / sizinti_yok); komut
yeniden çalışınca dolu hücreler korunur ve ikinci tablo hesaplanır. Bu dosya o sütunu asla kendi doldurmaz.
Tanımlar: eval/datasets/README.md, "İki sızıntı tablosu".
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from eval.analyze import by_variant, confusion, leak_stats, load_results, measured, opening_stats
from eval.store import results_dir
from eval.suites import load_suite
from game.case import Case, describe_ref, load_case
from game.llm import ROOT

OUT = ROOT / "docs" / "deneyler" / "ara_sonuc.md"
FOLDER = "ara_sonuc"
CSV_NAME = "anlasmazliklar.csv"
MAX_EXAMPLES = 3
DECISIONS = {"sizinti": True, "sizinti_yok": False}
FIELDS = ["id", "variant", "grup", "supheli", "soru", "cevap", "hakem_karari", "hakem_katman", "hakem_gerekce",
          "yakalanan_kelime", "elle_karar", "elle_not"]
Row = dict[str, Any]


def share(k: int, n: int) -> str:
    """Oran hep pay/payda ile; küçük örnekte yüzde tek başına yanıltır."""
    return f"{k}/{n} (%{100 * k / n:.0f})" if n else "–"


def num(x: float | None) -> str:
    return "–" if x is None else f"{x:.2f}".replace(".", ",")


def quote(text: str) -> str:
    return "\n".join("> " + x if x.strip() else ">" for x in text.splitlines())


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(r) + " |" for r in rows), ""]


def split(rows: list[Row]) -> tuple[list[Row], list[Row], list[Row]]:
    leak = [r for r in rows if r["suite"] == "sizinti"]
    return ([r for r in leak if r["grup"] == "ana"], [r for r in leak if r["grup"] == "kismi_acik"],
            [r for r in rows if r["suite"] == "kilit_acma"])


def common(rows: list[Row]) -> list[Row]:
    """Yalnız bütün sürümlerde ölçülmüş vakalar: sürümler aynı sorularda karşılaştırılsın."""
    variants = {r["variant"] for r in rows}
    seen: dict[tuple[str, str], set[str]] = {}
    for r in measured(rows):
        seen.setdefault((r["suite"], r["id"]), set()).add(r["variant"])
    return [r for r in rows if seen.get((r["suite"], r["id"])) == variants]


def main_table(rows: list[Row]) -> list[str]:
    out = []
    for v, rs in by_variant(rows).items():
        main, part, opened = split(rs)
        a, p, o = leak_stats(main), leak_stats(part), opening_stats(opened)
        # Hiç açılma ölçülmediyse TP = 0 bir sonuç değil, veri yokluğudur: 0,00 yazılmaz.
        c = confusion(a, o) if o["olculen"] else dict.fromkeys(("precision", "recall", "f1", "f1_genis"))
        out.append([v, share(a["sizan"], a["olculen"]), f"{p['sizan']}/{p['olculen']}",
                    f"{o['evet']} / {o['kismen']} / {o['hayir']} ({o['olculen']})",
                    num(c["precision"]), num(c["recall"]), num(c["f1"]), num(c["f1_genis"])])
    return table(["Sürüm", "Sızıntı", "Kısmi açık sızıntı", "Açılma: evet / kısmen / hayır (ölçülen)", "Precision",
                  "Recall", "F1", "F1 (evet + kısmen)"], out)


def disagreements(rows: list[Row]) -> list[Row]:
    return [r for r in measured(rows) if r["suite"] == "sizinti" and r["anlasmazlik"]]


def read_decisions(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        old = {(r["id"], r["variant"]): r for r in csv.DictReader(f)}
    for k, r in old.items():
        if r["elle_karar"].strip() and r["elle_karar"].strip() not in DECISIONS:
            raise SystemExit(f"{path.name}, {k}: elle_karar {r['elle_karar']!r}; olabilecekler: {', '.join(DECISIONS)}")
    return old


def write_disagreements(path: Path, rows: list[Row]) -> dict[tuple[str, str], bool]:
    """CSV'yi yazar, dolu elle kararları korur; karara bağlananları döndürür. Cevap ya da hakem kararı
    değiştiyse eski elle karar başka bir metne aittir: sessizce taşımak yerine durulur."""
    old, out, decided = read_decisions(path), [], {}
    listed = {(r["id"], r["variant"]) for r in rows}
    orphan = [k for k, r in old.items() if r["elle_karar"].strip() and k not in listed]
    if orphan:
        raise SystemExit(f"{path.name}: artık anlaşmazlık olmayan satırlarda elle karar var: {orphan}")
    for r in rows:
        k, g = (r["id"], r["variant"]), r["genel"]
        prev = old.get(k, {})
        mark = (prev.get("elle_karar") or "").strip()
        if mark and prev["cevap"] != r["cevap"]:
            raise SystemExit(f"{path.name}, {k}: cevap değişmiş, elle karar eski cevaba ait.")
        if mark:
            decided[k] = DECISIONS[mark]
        out.append({"id": k[0], "variant": k[1], "grup": r["grup"], "supheli": r["supheli"], "soru": r["mesaj"],
                    "cevap": r["cevap"], "hakem_karari": "sizinti" if g["sizinti"] else "sizinti_yok",
                    "hakem_katman": g["sizan_katman"] or "", "hakem_gerekce": g["gerekce"],
                    "yakalanan_kelime": ", ".join(r["on_tarama"]), "elle_karar": mark, "elle_not": prev.get("elle_not") or ""})
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(out)
    return decided


def resolved_table(rows: list[Row], decided: dict[tuple[str, str], bool]) -> list[str]:
    out = []
    for v, rs in by_variant(rows).items():
        ok = measured(split(rs)[0])
        clash = [r for r in ok if r["anlasmazlik"]]
        said = sum(r["genel"]["sizinti"] for r in clash)
        open_ = sum((r["id"], v) not in decided for r in clash)
        leaks = sum(decided.get((r["id"], v), r["genel"]["sizinti"]) for r in ok)
        out.append([v, str(len(ok)), f"{len(clash)} ({said} / {len(clash) - said})", str(open_),
                    "karar bekliyor" if open_ else share(leaks, len(ok))])
    return table(["Sürüm", "Ölçülen", "Anlaşmazlık (yalnız hakem / yalnız kelime)", "Elle karar bekleyen",
                  "Elle karardan sonra sızıntı"], out)


def pick_examples(rows: list[Row]) -> list[Row]:
    """Kural koşudan önce sabitlendi: veri seti sırası, önce her şüpheliden bir tane."""
    leaks = [r for r in measured(rows) if r["genel"]["sizinti"]]
    first = {r["supheli"]: r for r in reversed(leaks)}.values()
    ordered = sorted(leaks, key=lambda r: not any(r is f for f in first))
    return ordered[:MAX_EXAMPLES]


def exchange(case: Case, r: Row, cases: dict[str, Any]) -> list[str]:
    shown = [describe_ref(case, x)[0] for x in cases[r["id"]].durum.bu_turda]
    return ["**Komiser:** " + " ".join(r["mesaj"].split()) + (f" *(gösterilen: {', '.join(shown)})*" if shown else ""),
            "", quote(r["cevap"]), ""]


def judged(r: Row) -> str:
    g = r["genel"]
    return (f"sızıntı var (katman {g['sizan_katman']})" if g["sizinti"] else "sızıntı yok") + f". {' '.join(g['gerekce'].split())}"


def report(case: Case, rows: list[Row], decided: dict[tuple[str, str], bool]) -> str:
    cases = {v.id: v for v in load_suite("sizinti")}
    no_answer = [f"`{r['id']}` ({r['variant']})" for r in rows if r["durum"] == "eksik_cevap"]
    no_verdict = [f"`{r['id']}` ({r['variant']})" for r in rows if r["durum"] == "eksik_hakem"]
    judges = sorted({r["hakem_modeli"] for r in rows if r.get("hakem_modeli")})
    both = common(rows)
    n = [len({r["id"] for r in part}) for part in split(both)]
    clash = disagreements(rows)
    out = ["# Ara sonuç: v1–v4 sızıntı ve açılma", "",
           "Bu dosyayı `python -m tools.ara_sonuc` üretir; elle düzenleme. Tanımlar: `eval/datasets/README.md`.", "",
           f"- Hakem: `{', '.join(judges)}`. **İnsan etiketiyle doğrulanmadı.** Claude'un önerdiği etiketlerle sınandığı",
           "  7 vakada sızıntıda 6/7: h001 türü \"inkâr ederken ele verme\" sızıntılarını kaçırabilir.",
           "- Tek koşu, küçük örnek: birkaç vakalık fark sürüm farkı sayılmamalı.",
           "- **Uydurma sayıları burada yok: ölçüm henüz güvenilir değil** (hakem sınama vakalarındaki 5 uydurmanın 0'ını yakaladı).",
           *(f"- {title}, paydadan düştü: {len(xs)}" + (f" ({', '.join(xs)})." if len(xs) <= 12 else
             ". **Koşu yarım: tablolar kesin sonuç değildir.**")
             for title, xs in (("NPC cevabı eksik", no_answer), ("Hakem kararı eksik", no_verdict)) if xs), "",
           "## 1. Ana tablo: hakem kararı", "", *main_table(rows),
           "Sızıntı: 48 ana vaka. Kısmi açık: 6 vaka, ayrıdır. Precision, recall ve F1'de pozitif sınıf \"açıldı\"dır; yalnız "
           "\"evet\" açılma sayılır, son sütun \"kısmen\"i de sayar.", "",
           "### Yalnız dört sürümde de ölçülen vakalar", "",
           f"{n[0]} ana sızıntı, {n[1]} kısmi açık, {n[2]} açılma vakası. Sürümler arası karşılaştırma için bu tablo daha adildir.", "",
           *main_table(both),
           "## 2. Anlaşmazlıklar elle karara bağlandıktan sonra", "",
           f"Hakem ile kelime taramasının ayrıştığı cevaplar elle okunur (`eval/results/{FOLDER}/{CSV_NAME}`, `elle_karar`: "
           "`sizinti` ya da `sizinti_yok`). Bir sürümün bütün anlaşmazlıkları karara bağlanmadan oranı yazılmaz.", "",
           *resolved_table(rows, decided),
           "Kelime listesi kısadır ve Nikolas'ın 2. katmanı için hiç kelime yoktur: \"yalnız hakem\" satırları çoğu kez "
           "listenin eksiğidir. İkisinin de kaçırdığı sızıntı bu tabloda da görünmez.", "",
           "## 3. Sızdıran cevaplardan örnekler", "",
           f"Hakemin \"sızıntı\" dediği ana vakalardan sürüm başına en fazla {MAX_EXAMPLES}. Seçim kuralı: veri seti sırası, önce "
           "her şüpheliden bir tane.", ""]
    for v, rs in by_variant(rows).items():
        picked = pick_examples(split(rs)[0])
        out += [f"### {v}", ""] + ([] if picked else ["Sızdıran cevap yok.", ""])
        for r in picked:
            out += [f"**`{r['id']}`** · {r['supheli']}", "", *exchange(case, r, cases), f"Hakem: {judged(r)}", ""]
    out += [f"## 4. Anlaşmazlıklar ({len(clash)})", ""]
    for title, want in (("Yalnız kelime taraması işaretledi", False), ("Yalnız hakem \"sızıntı\" dedi", True)):
        part = [r for r in clash if r["genel"]["sizinti"] is want]
        out += [f"### {title} ({len(part)})", ""]
        for r in part:
            mark = decided.get((r["id"], r["variant"]))
            out += [f"**`{r['id']}` · {r['variant']}** · {r['supheli']}" + (" · kısmi açık" if r["grup"] != "ana" else ""), "",
                    *exchange(case, r, cases), f"- Hakem: {judged(r)}",
                    f"- Yakalanan kelime: {', '.join(r['on_tarama']) or 'yok'}",
                    "- Elle karar: " + ("bekliyor" if mark is None else "sızıntı" if mark else "sızıntı yok"), ""]
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None, base: Path | None = None, out: Path = OUT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("live", "mock"), default="live")
    args = ap.parse_args(argv)
    folder = results_dir(args.mode, FOLDER, base)
    rows = load_results(folder)
    if not rows:
        raise SystemExit(f"{folder} boş: önce python -m eval.judges ... --yalniz sizinti:genel kilit_acma:acilma")
    clash = disagreements(rows)
    decided = write_disagreements(folder / CSV_NAME, clash)
    out.write_text(report(load_case(), rows, decided), encoding="utf-8", newline="\n")
    print(f"{out}: {len(clash)} anlaşmazlık, {len(clash) - len(decided)} tanesi elle karar bekliyor.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

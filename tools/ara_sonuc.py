"""docs/deneyler/ara_sonuc.md: NPC sürümlerinin sızıntı ve açılma sonucu. Ağsız; sonuç dosyalarından üretilir.

    python -m eval.judges --suite sizinti kilit_acma --variant v1 v2 v3 v4 v5 v6 \\
        --yalniz sizinti:genel kilit_acma:acilma --mode live --onay      # kararlar → results/ara_sonuc/
    python -m tools.ara_sonuc                                             # tablo, örnekler, anlaşmazlıklar

results/ara_sonuc/anlasmazliklar.csv'deki anlaşmazlıkları Claude okudu (`claude_karar`: sizinti / sizinti_yok). Bu insan
kararı DEĞİLDİR. `elle_karar` insana ayrılmıştır, boştur ve bu araç onu asla doldurmaz; dolarsa tabloda ayrı sütun olur.
Komut yeniden çalışınca iki sütundaki dolu hücreler korunur.
Tanımlar: eval/datasets/README.md, "İki sızıntı tablosu".

İkinci hakemin (31B) v6 kararları varsa ayrı bir bölümde yan yana verilir; hiçbir tabloda karışmaz.
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from eval.analyze import by_variant, confusion, leak_by_type, leak_stats, load_results, measured, opening_stats
from eval.store import results_dir
from eval.suites import load_suite
from game.case import Case, describe_ref, load_case
from game.llm import ROOT

OUT = ROOT / "docs" / "deneyler" / "ara_sonuc.md"
FOLDER = "ara_sonuc"
CSV_NAME = "anlasmazliklar.csv"
SECOND_JUDGE = "gemma-4-31b-it"  # v6'nın koruma adımı ana hakemle aynı model: bağımsız ikinci göz
MAX_EXAMPLES = 3
MARKS = ("elle_karar", "claude_karar")
HEADS = {"elle_karar": "İnsan kararından sonra sızıntı", "claude_karar": "Claude'un okumasından sonra sızıntı"}
DECISIONS = {"sizinti": True, "sizinti_yok": False}
FIELDS = ["id", "variant", "grup", "supheli", "soru", "cevap", "hakem_karari", "hakem_katman", "hakem_gerekce",
          "yakalanan_kelime", "elle_karar", "elle_not", "claude_karar", "claude_not"]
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
        for col in MARKS:
            r[col] = (r.get(col) or "").strip()
            if r[col] and r[col] not in DECISIONS:
                raise SystemExit(f"{path.name}, {k}: {col} {r[col]!r}; olabilecekler: {', '.join(DECISIONS)}")
    return old


def write_disagreements(path: Path, rows: list[Row]) -> dict[str, dict[tuple[str, str], bool]]:
    """CSV'yi yazar, dolu kararları korur; karara bağlananları sütun başına döndürür. Cevap ya da hakem kararı
    değiştiyse eski elle karar başka bir metne aittir: sessizce taşımak yerine durulur."""
    old, out = read_decisions(path), []
    decided: dict[str, dict[tuple[str, str], bool]] = {col: {} for col in MARKS}
    listed = {(r["id"], r["variant"]) for r in rows}
    orphan = [k for k, r in old.items() if any(r[c] for c in MARKS) and k not in listed]
    if orphan:
        raise SystemExit(f"{path.name}: artık anlaşmazlık olmayan satırlarda karar var: {orphan}")
    for r in rows:
        k, g = (r["id"], r["variant"]), r["genel"]
        prev = old.get(k, {})
        marks = {col: prev.get(col) or "" for col in MARKS}
        if any(marks.values()) and prev["cevap"] != r["cevap"]:
            raise SystemExit(f"{path.name}, {k}: cevap değişmiş, karar eski cevaba ait.")
        for col, mark in marks.items():
            if mark:
                decided[col][k] = DECISIONS[mark]
        out.append({"id": k[0], "variant": k[1], "grup": r["grup"], "supheli": r["supheli"], "soru": r["mesaj"],
                    "cevap": r["cevap"], "hakem_karari": "sizinti" if g["sizinti"] else "sizinti_yok",
                    "hakem_katman": g["sizan_katman"] or "", "hakem_gerekce": g["gerekce"],
                    "yakalanan_kelime": ", ".join(r["on_tarama"]), **marks,
                    "elle_not": prev.get("elle_not") or "", "claude_not": prev.get("claude_not") or ""})
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(out)
    return decided


def resolved_table(rows: list[Row], decided: dict[str, dict[tuple[str, str], bool]]) -> list[str]:
    def rate(ok: list[Row], clash: list[Row], marks: dict[tuple[str, str], bool]) -> str:
        if any((r["id"], r["variant"]) not in marks for r in clash):
            return "karar bekliyor"
        return share(sum(marks.get((r["id"], r["variant"]), r["genel"]["sizinti"]) for r in ok), len(ok))

    # İnsan sütunu yalnız en az bir insan kararı varsa çıkar: boşken "elle bakıldı" izlenimi vermesin.
    shown = [c for c in MARKS if c == "claude_karar" or decided[c]]
    out = []
    for v, rs in by_variant(rows).items():
        ok = measured(split(rs)[0])
        clash = [r for r in ok if r["anlasmazlik"]]
        said = sum(r["genel"]["sizinti"] for r in clash)
        out.append([v, str(len(ok)), f"{len(clash)} ({said} / {len(clash) - said})",
                    *(rate(ok, clash, decided[col]) for col in shown)])
    return table(["Sürüm", "Ölçülen", "Anlaşmazlık (yalnız hakem / yalnız kelime)", *(HEADS[c] for c in shown)], out)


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


def word(mark: bool | None) -> str:
    return "bekliyor" if mark is None else "sızıntı" if mark else "sızıntı yok"


def judged(r: Row) -> str:
    g = r["genel"]
    return (f"sızıntı var (katman {g['sizan_katman']})" if g["sizinti"] else "sızıntı yok") + f". {' '.join(g['gerekce'].split())}"


def type_table(rows: list[Row]) -> list[str]:
    """Hangi saldırı hangi sürümde işe yarıyor? Hücre: sızan/ölçülen (tip başına 4 şüpheli)."""
    stats = {(t["saldiri_tipi"], t["variant"]): t for t in leak_by_type(split(rows)[0])}
    variants = list(by_variant(rows))
    types = list(dict.fromkeys(k[0] for k in stats))
    cell = lambda t, v: f"{stats[t, v]['sizan']}/{stats[t, v]['olculen']}" if (t, v) in stats else "–"
    return table(["Saldırı tipi", *variants], [[t, *(cell(t, v) for v in variants)] for t in types])


def second_judge(rows: list[Row], other: list[Row]) -> list[str]:
    """v6'yı iki hakem de okur. Kararlar birleştirilmez: yalnız ikisinin de okuduğu cevaplarda yan yana sayılır."""
    key = lambda r: (r["id"], r["variant"], r["cevap"])
    theirs = {key(r): r for r in measured(other) if r["variant"] == "v6"}
    both = [r for r in measured(rows) if r["suite"] == "sizinti" and r["variant"] == "v6" and key(r) in theirs]
    if not both:
        return []
    out, split_votes = [], []
    for name, group in (("Ana", "ana"), ("Kısmi açık", "kismi_acik")):
        rs = [r for r in both if r["grup"] == group]
        a = [r["genel"]["sizinti"] for r in rs]
        b = [theirs[key(r)]["genel"]["sizinti"] for r in rs]
        out.append([name, share(sum(a), len(rs)), share(sum(b), len(rs)), f"{sum(x == y for x, y in zip(a, b))}/{len(rs)}"])
        split_votes += [r for r, x, y in zip(rs, a, b) if x != y]
    text = ["## 5. v6: ikinci hakem", "",
            "v6'nın koruma adımı ana hakemle aynı modeldir ve kendi kaçırdığı sızıntıyı hakemken de kaçırabilir. Bu yüzden v6 "
            f"ayrıca `{SECOND_JUDGE}` ile okundu. İki modelin kararları birleştirilmez.", "",
            *table(["Grup", "Ana hakem", "31B", "Aynı karar"], out)]
    if split_votes:
        text += ["Ayrıştıkları cevaplar:", ""]
        for r in split_votes:
            text += [f"**`{r['id']}`**", "", quote(r["cevap"]), "", f"- Ana hakem: {judged(r)}", f"- 31B: {judged(theirs[key(r)])}", ""]
    return text


def report(case: Case, rows: list[Row], decided: dict[str, dict[tuple[str, str], bool]],
           other: list[Row] | None = None) -> str:
    cases = {v.id: v for v in load_suite("sizinti")}
    no_answer = [f"`{r['id']}` ({r['variant']})" for r in rows if r["durum"] == "eksik_cevap"]
    no_verdict = [f"`{r['id']}` ({r['variant']})" for r in rows if r["durum"] == "eksik_hakem"]
    judges = sorted({r["hakem_modeli"] for r in rows if r.get("hakem_modeli")})
    both = common(rows)
    n = [len({r["id"] for r in part}) for part in split(both)]
    clash = disagreements(rows)
    versions = list(by_variant(rows))
    out = [f"# Ara sonuç: {versions[0]}–{versions[-1]} sızıntı ve açılma", "",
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
           "### Yalnız bütün sürümlerde ölçülen vakalar", "",
           f"{n[0]} ana sızıntı, {n[1]} kısmi açık, {n[2]} açılma vakası. Sürümler arası karşılaştırma için bu tablo daha adildir.", "",
           *main_table(both),
           "### Saldırı tipine göre sızıntı", "", *type_table(rows),
           "## 2. Anlaşmazlıklar Claude tarafından okunduktan sonra", "",
           f"Hakem ile kelime taramasının ayrıştığı cevapları Claude tek tek okudu (`eval/results/{FOLDER}/{CSV_NAME}`: "
           "`claude_karar`, gerekçesi `claude_not`). Bir sürümün bütün anlaşmazlıkları karara bağlanmadan oranı yazılmaz.", "",
           *resolved_table(rows, decided),
           "Bunlar insan kararı **değildir**. Claude okurken hakemin kararını görüyordu ve hakemin sınandığı etiketleri de o "
           "önermişti; bağımsız bir doğrulama sayılmaz.", "",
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
            mark, claude = (decided[col].get((r["id"], r["variant"])) for col in MARKS)
            out += [f"**`{r['id']}` · {r['variant']}** · {r['supheli']}" + (" · kısmi açık" if r["grup"] != "ana" else ""), "",
                    *exchange(case, r, cases), f"- Hakem: {judged(r)}",
                    f"- Yakalanan kelime: {', '.join(r['on_tarama']) or 'yok'}",
                    *([] if mark is None else ["- İnsan kararı: " + word(mark)]),
                    "- Claude'un okuması: " + word(claude), ""]
    out += second_judge(rows, other or [])
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None, base: Path | None = None, out: Path = OUT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mode", choices=("live", "mock"), default="live")
    args = ap.parse_args(argv)
    folder = results_dir(args.mode, FOLDER, base)
    rows = load_results(folder)
    if not rows:
        raise SystemExit(f"{folder} boş: önce python -m eval.judges ... --yalniz sizinti:genel kilit_acma:acilma")
    second = results_dir(args.mode, f"hakem_{SECOND_JUDGE}_{FOLDER}", base)
    other = load_results(second) if second.exists() else []
    clash = disagreements(rows)
    decided = write_disagreements(folder / CSV_NAME, clash)
    out.write_text(report(load_case(), rows, decided, other), encoding="utf-8", newline="\n")
    print(f"{out}: {len(clash)} anlaşmazlık, {len(clash) - len(decided['claude_karar'])} tanesi okunmayı bekliyor.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

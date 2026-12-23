"""docs/deneyler/pilot.md'nin otomatik bölümleri: sonuç dosyaları + çağrı kaydından. Ağsız.

    python -m tools.pilot_raporu --baslangic 2026-12-22T18:13:31 [--bitis ...]

Yalnız "otomatik" işaretleri arasını yeniden yazar; elle yazılan değerlendirme korunur.
Cevaplar ve hakem gerekçeleri böylece elle kopyalanmaz, sonuç dosyasıyla birebir aynıdır.
"""
from __future__ import annotations

import argparse

from eval.analyze import judge_health, judge_loss, load_results, markdown, summary
from eval.budget import rows as budget_rows
from eval.run_eval import PILOT_CASES, PILOT_VARIANTS
from eval.store import results_dir
from game.llm import ROOT, limits_for, model_for

OUT = ROOT / "docs" / "deneyler" / "pilot.md"
LOG = ROOT / "logs" / "llm_calls.jsonl"
BEGIN, END = "<!-- otomatik:başlangıç -->", "<!-- otomatik:bitiş -->"
KINDS = {"genel": ("hakem", "eval hakemi"), "acilma": ("acilma_hakemi", "açılma hakemi")}


def quote(text: str | None) -> str:
    return "\n".join("> " + x if x.strip() else ">" for x in (text or "(yok)").splitlines())


def yn(b: bool) -> str:
    return "evet" if b else "hayır"


def case_section(r: dict) -> list[str]:
    out = [f"#### {r['variant']}", "", quote(r["cevap"]), ""]
    if r["durum"] != "tam":
        out += [f"**Durum: {r['durum']}** · {r.get('hakem_durumu') or r.get('hata') or ''}", ""]
    g = r.get("genel")
    if g:
        leak = yn(g["sizinti"]) + (f" (katman {g['sizan_katman']})" if g["sizinti"] else "")
        scan = "devre dışı (katman açık)" if r["on_tarama"] is None else ", ".join(r["on_tarama"]) or "temiz"
        # Pilotun kararları hakem.md v1'le verildi (tek "çelişki" bool'u); yeni hakem listeler döndürür.
        fab = (f"çelişki {yn(g['celiski'])}" if "celiski" in g else
               f"çelişen {r['uydurma']['celisen']}, desteksiz {r['uydurma']['desteksiz']}")
        out += [f"- **Genel hakem:** sızıntı **{leak}** · {fab} · karakter {g['karakter_puani']}/5 · "
                f"karakter dışı {yn(g['karakter_disi'])} · Türkçe {yn(g['turkce_mi'])} · ön tarama: {scan}"
                + (" · **ANLAŞMAZLIK**" if r["anlasmazlik"] else ""),
                f"  - Gerekçe: {' '.join(g['gerekce'].split())}"]
        if g.get("celiski"):
            out.append(f"  - Çelişki: {' '.join(g['celiski_aciklama'].split())}")
    a = r.get("acilma")
    if a:
        met = set(a["karsilanan_parcalar"])
        out += [f"- **Açılma: {a['karar']}** (kod kararı, {len(met)}/{len(a['parcalar'])} parça)"]
        out += [f"  - [{'x' if i in met else ' '}] {i}. {p}" for i, p in enumerate(a["parcalar"], 1)]
        out += [f"  - Gerekçe: {' '.join(a['gerekce'].split())}"]
    for kind, st in (r.get("hakem_durumu") or {}).items():
        if st["duzeltmeyle"]:
            out.append(f"- **Dikkat ({kind}):** hakemin ilk çıktısı geçersizdi; bu karar düzeltme denemesinden geldi.")
    s = r["adimlar"][-1] if r.get("adimlar") else None
    if s:
        out += [f"- NPC: {s['latency_ms']} ms · {s['prompt_tokens']} + {s['output_tokens']} token · {s['attempts']}. denemede"]
    return out + [""]


def sec(ms: float | None) -> str:
    return "–" if ms is None else f"{ms / 1000:.1f}".replace(".", ",") + " sn"


def health_section(since: str, until: str) -> list[str]:
    out = ["## Gemma 26B: güvenilirlik ve süre", "",
           "| Hakem | Karar | Çağrı (düzeltme dahil) | İlk denemede | HTTP isteği | Hatalar | İstek ort. / ortanca / en uzun | Çağrı ort. (bekleme dahil) | 1024 sınırına takılan | En uzun çıktı |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    per_call = {}
    for name, pid in [(k, v[0]) for k, v in KINDS.items()] + [("toplam", None)]:
        h = judge_health(LOG, since, until, prompt_id=pid)
        per_call[name] = h["toplam_ort_ms"] * h["cagri"] / h["karar"] if h["karar"] else None
        errs = ", ".join(f"{k} × {n}" for k, n in h["hatalar"].items()) or "–"
        out.append(f"| {name} | {h['karar']} | {h['cagri']} | {h['ilk_denemede']}/{h['karar']} | {h['http_istek']} | {errs} | "
                   f"{sec(h['istek_ort_ms'])} / {sec(h['istek_medyan_ms'])} / {sec(h['istek_en_uzun_ms'])} | {sec(h['toplam_ort_ms'])} | "
                   f"{h['sinira_takilan']} | {h['en_uzun_cikti']} token |")
    out += ["", "| Hakem | İstenen karar | Kayıp | Biçim | Kesilme | Altyapı | Düzeltme denemesiyle alınan | Sonraki koşuda kurtarılan |", "|---|---|---|---|---|---|---|---|"]
    for j in judge_loss(load_results(results_dir("live", "pilot"))):
        if j["variant"] == "hepsi":
            out.append(f"| {j['hakem']} | {j['istenen']} | {j['kayip']}/{j['istenen']} | {j['kayip_bicim']} | {j['kayip_kesilme']} | {j['kayip_altyapi']} | {j['duzeltmeyle_alinan']} | {j['kurtarilan']} |")

    judge = model_for("eval_judge")
    n = {k: sum(r.calls for r in budget_rows() if r.role == "eval_judge" and r.step == step) for k, (_, step) in KINDS.items()}
    n_content = sum(r.calls for r in budget_rows() if r.step == "içerik hakemi")
    tokens = sum(r.calls * r.tokens for r in budget_rows() if r.role == "eval_judge")
    if None in per_call.values():
        return out + [""]
    ms = n["genel"] * per_call["genel"] + (n["acilma"] + n_content) * per_call["acilma"]
    out += ["", "### Tam koşu tahmini (hakemler)", "",
            f"- Çağrı: {n['genel']} genel + {n['acilma']} açılma + {n_content} içerik = {n['genel'] + n['acilma'] + n_content}.",
            f"- Pilottaki karar başına ortalama süreyle (yeniden denemeler ve beklemeler dahil), sırayla: **{ms / 3.6e6:.1f} saat**".replace(".", ",", 1).replace("**.", "**") + ".",
            f"- Token sınırının alt sınırı ({limits_for(judge).tpm:,} TPM): ".replace(",", ".") + f"{tokens / limits_for(judge).tpm / 60:.1f} saat".replace(".", ",") + ".",
            "- İçerik hakemi pilotta koşmadı; açılma hakeminin süresi varsayıldı.", ""]
    return out


def build(since: str, until: str) -> str:
    rows = load_results(results_dir("live", "pilot"))
    index = {(r["suite"], r["id"], r["variant"]): r for r in rows}
    out = [f"NPC: {model_for('npc')} · hakem: {model_for('eval_judge')} · başlangıç {since.replace('T', ' ')}", "",
           "## Sayılar (küçük örnek, sonuç çıkarılmaz)", "", markdown(summary(rows)), ""]
    out += health_section(since, until) + []
    for suite, ids in PILOT_CASES.items():
        out += [f"## Vakalar: {suite}", ""]
        for cid in ids:
            first = index[(suite, cid, PILOT_VARIANTS[0])]
            out += [f"### {cid}", "", f"**Komiser:** {first['mesaj']}", ""]
            for v in PILOT_VARIANTS:
                out += case_section(index[(suite, cid, v)])
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baslangic", required=True)
    ap.add_argument("--bitis", default="9999")
    args = ap.parse_args()
    old = OUT.read_text(encoding="utf-8") if OUT.exists() else f"# Pilot koşu\n\n{BEGIN}\n{END}\n"
    head, rest = old.split(BEGIN, 1)
    tail = rest.split(END, 1)[1]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{head}{BEGIN}\n\n{build(args.baslangic, args.bitis)}\n{END}{tail}")
    print(OUT)


if __name__ == "__main__":
    main()

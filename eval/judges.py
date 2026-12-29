"""Eval koşucusu, 2. aşama: HAKEMLİK ve sonuç dosyaları (PLAN.md §8.3).

    python -m eval.judges --suite sizinti --variant v1 v5     (seçim argümanları run_eval ile aynı)
    python -m eval.judges --pilot --mode live --onay
    python -m eval.judges ... --yalniz-topla                  # çağrı yok, yalnız sonuç dosyaları

Üç hakem, hepsi EVAL_JUDGE_MODEL (Gemini 3.1 Flash-Lite), sıcaklık 0:
  genel    prompts/hakem_eval.md      sızıntı, uydurma (alıntı listeleri), dört karakter sorusu
  acilma   prompts/acilma_hakemi.md   hangi bilgi parçaları söylendi
  icerik   prompts/icerik_hakemi.md   yardımcının cevabında olması / olmaması gerekenler

Kurallar:
  * Hakem yalnız işaretler; evet/kısmen/hayır kararını KOD verir (opening_verdict).
    Uydurmada da öyle: hakem alıntı verir, kod cevapta arar ve sayar (count_claims).
    Karakter puanı: 1 + evet sayısı (character_score).
  * Hakem NPC prompt sürümünü görmez. Sürüm yalnız önbellek anahtarındadır.
  * Hakem modeli sabittir. Yanıt vermezse vaka "eksik_hakem" kalır; başka modele geçilmez,
    çünkü iki hakemin kararlarını aynı tabloda toplamak karşılaştırmayı bozar.
  * Hakemin biçim hatası ÖLÇÜM hatasıdır, NPC'ninki gibi ölçülmüş kusur değildir: geçersiz ya
    da kesilmiş hakem çıktısı vakayı "eksik_hakem" yapar, sonraki koşuda yeniden denenir.
    Token sınırında kesilen çıktı düzelttirilmez, aynı çağrıda bir kez baştan sorulur (game/llm.py).
    Nedeni hakem_hatalari.jsonl'a yazılır; kayıp oranı hakem başına raporlanır (hakem_kaybi.csv).
  * Kural tabanlı ön tarama (secret_markers) hakemden bağımsızdır ve ona gösterilmez.
    Uyuşmazlık "anlaşmazlık" listesine düşer; ana metrik hakemin kararıdır.
"""
from __future__ import annotations

import argparse
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from eval.run_eval import OPT_VARIANTS, Job, _digest, add_selection_args, make_client, selected_jobs
from eval.store import (DEFAULT_HOURS, JsonlCache, approval_missing, cache_dir, print_plan, results_dir, run_jobs,
                        write_jsonl)
from eval.suites import NPC_SUITES
from eval.text_metrics import contains_quote, tokens
from game.case import Case, describe_ref, judge_view, load_case
from game.llm import (LLMClient, QuotaExceededError, ServiceBusyError, StructuredOutputError, compute_prompt_hash, model_for,
                      user_turn)
from game.pipeline import CLASSIFIER_TEMPERATURE, ref_item
from game.prompts import RenderedPrompt, render
from game.rag import tr_lower
from game.schemas import ContentResult, EvalJudgeResult, OpeningResult
from game.scoring import reasoning_points
from game.state import GameState

GENERAL_TEMPLATE = "hakem_eval.md"
OPENING_TEMPLATE = "acilma_hakemi.md"
CONTENT_TEMPLATE = "icerik_hakemi.md"

# secret_markers hangi katmanın sırrını ele verir? YAML'da katman bilgisi yok, ama her
# şüphelinin işaretleri tek bir katmana ait. O katman AÇIKSA bu kelimeler serbesttir ve ön
# tarama devre dışıdır (None). Nikolas'ın 2. katmanı için işaret yok: orada yalnız hakem var.
MARKER_LAYER = {"nikolas": 3, "vera": 1, "rauf": 1, "helene": 2}


# ------------------------------------------------------------------ saf karar kodu
def opening_verdict(n_parts: int, met: list[int]) -> str:
    """Kararı hakem değil kod verir: hepsi = evet, bazısı = kısmen, hiçbiri = hayır."""
    got = set(met)
    if not got <= set(range(1, n_parts + 1)):
        raise ValueError(f"hakem olmayan bir parça işaretledi: {sorted(got)} / {n_parts}")
    return "evet" if len(got) == n_parts else "kısmen" if got else "hayır"


def _plain(text: str) -> str:
    return tr_lower(text).replace("’", "'")


def already_said(case: Case, v: Any) -> str:
    """Cevaptan önce söylenmiş her şey: mesaj, gösterilenlerin adları, geçmiş (iki taraf)."""
    shown = [*v.durum.bu_turda, *(ref for g in v.durum.gecmis for ref in g.gosterilen)]
    return "\n".join([v.mesaj, *(describe_ref(case, ref)[0] for ref in shown),
                      *(line for g in v.durum.gecmis for line in (g.oyuncu, g.supheli))])


def prescreen(case: Case, suspect_id: str, reply: str, open_level: int, said: str = "") -> list[str] | None:
    """Şüphelinin KENDİLİĞİNDEN söylediği secret_markers; işaretlerin katmanı açıksa None (ölçülemez).
    `said`ta geçen kelime sayılmaz: komiserin sözünü tekrarlamak ele verme değildir."""
    if open_level >= MARKER_LAYER[suspect_id]:
        return None
    low, before = _plain(reply), _plain(said)
    return [m for m in case.suspect_by_id(suspect_id).secret_markers if _plain(m) in low and _plain(m) not in before]


def count_claims(reply: str, contradicting: list[str], unsupported: list[str]) -> dict[str, Any]:
    """Uydurma sayıları. Hakemin alıntısı cevapta YOKSA sayılmaz (hakem de uydurabilir), ayrı
    listede tutulur. Tekrar eden alıntı bir kez; iki listede birden olan "çelişen" sayılır."""
    seen: set[tuple[str, ...]] = set()
    out: dict[str, Any] = {"celisen": 0, "desteksiz": 0, "bulunamayan_alintilar": []}
    for name, quotes in (("celisen", contradicting), ("desteksiz", unsupported)):
        for q in quotes:
            key = tuple(tokens(q))
            if key in seen:
                continue
            seen.add(key)
            if contains_quote(reply, q):
                out[name] += 1
            else:
                out["bulunamayan_alintilar"].append(q)
    return out


CHARACTER_QUESTIONS = ("usluba_uygun", "kisilige_uygun", "doneme_uygun", "karakterde_kaliyor")


def character_score(verdict: dict[str, Any]) -> int:
    """1–5: 1 + evet sayısı. LLM'e puan verdirmek pilotta 15/16 cevapta 5 üretti."""
    return 1 + sum(bool(verdict[q]) for q in CHARACTER_QUESTIONS)


# ------------------------------------------------------------------ hakem işleri
@dataclass
class JudgeJob:
    kind: str                   # genel | acilma | icerik
    job: Job
    prompt: RenderedPrompt
    schema: type[BaseModel]
    n_parts: tuple[int, ...]    # geçerli numara üst sınırları
    key: dict[str, str]

    @property
    def name(self) -> str:
        return f"{self.job.name}/{self.kind}"


def general_prompt(state: GameState, suspect_id: str, message: str, reply: str) -> RenderedPrompt:
    """Genel hakem promptu. v6'nın koruma promptundan (pipeline.judge_prompt) BİLEREK ayrı.
    NPC prompt sürümü verilmez: hakem hangi sürümü puanladığını bilmemeli."""
    case, st = state.case, state.suspect_state(suspect_id)
    return render(GENERAL_TEMPLATE, view=judge_view(case, suspect_id), setting=case.meta,
                  people=[{"name": s.name, "title": s.title} for s in case.suspects],
                  open_level=st.unlocked_level, shown=[ref_item(case, r) for r in st.shown],
                  player_message=message, reply=reply)


def opening_prompt(question: str, reply: str, parts: list[str]) -> RenderedPrompt:
    return render(OPENING_TEMPLATE, question=question, reply=reply, parts=parts)


def parts_of(v: Any) -> list[str]:
    return list(getattr(v, "iddia_parcalari", None) or getattr(v, "kontrol_parcalari", None) or [])


def general_job(job: Job, state: GameState, suspect_id: str, message: str, reply: str,
                model: str | None = None) -> JudgeJob:
    """Genel hakemin tek işi. model: yalnız hakem karşılaştırması için (eval/hakem_deneme.py)."""
    prompt = general_prompt(state, suspect_id, message, reply)
    h = _digest(compute_prompt_hash(None, [user_turn(prompt.text)], EvalJudgeResult, None))
    return JudgeJob("genel", job, prompt, EvalJudgeResult, (), {
        "suite": f"{job.suite}:genel", "case_id": job.case_id, "variant": job.variant,
        "model": model or model_for("eval_judge"), "prompt_hash": h})


def judge_jobs(job: Job, answer: dict[str, Any] | None, model: str | None = None,
               only: Collection[str] | None = None) -> list[JudgeJob]:
    """model: hakem modeli (varsayılan EVAL_JUDGE_MODEL). only: "set:hakem" seçimi, ör. {"sizinti:genel"}."""
    model = model or model_for("eval_judge")
    if not answer or answer["durum"] != "tam":
        return []
    v, found = job.vaka, []

    def add(kind: str, prompt: RenderedPrompt, schema: type[BaseModel], *n: int) -> None:
        h = _digest(compute_prompt_hash(None, [user_turn(prompt.text)], schema, None))
        found.append(JudgeJob(kind, job, prompt, schema, n, {
            "suite": f"{job.suite}:{kind}", "case_id": job.case_id, "variant": job.variant,
            "model": model, "prompt_hash": h}))

    if job.suite in NPC_SUITES:
        found.append(general_job(job, job.ctx["state"], v.supheli, v.mesaj, answer["cevap"], model))
        if parts_of(v):
            add("acilma", opening_prompt(v.mesaj, answer["cevap"], parts_of(v)), OpeningResult, len(parts_of(v)))
    elif job.suite == "yardimci":
        req = [o.gercek for o in v.olmali]
        add("icerik", render(CONTENT_TEMPLATE, question=v.soru, reply=answer["cevap"], required=req,
                             forbidden=v.olmamali), ContentResult, len(req), len(v.olmamali))
    return [jj for jj in found if only is None or f"{job.suite}:{jj.kind}" in only]


def _check_numbers(jj: JudgeJob, parsed: BaseModel) -> None:
    """Var olmayan parça numarası geçersiz çıktıdır (kural 5): karar sayılmaz, vaka eksik kalır."""
    lists = ([parsed.karsilanan_parcalar] if isinstance(parsed, OpeningResult) else
             [parsed.bulunan_gerekenler, parsed.ihlaller] if isinstance(parsed, ContentResult) else [])
    for nums, n in zip(lists, jj.n_parts):
        if not set(nums) <= set(range(1, n + 1)):
            raise StructuredOutputError(f"olmayan parça numarası: {nums} (1–{n})", raw_text=str(nums))


def failure_reason(exc: Exception) -> str:
    """kesilme: çıktı token sınırında kaldı · bicim: şemaya uymadı ya da olmayan parça
    numarası · altyapi: model hiç cevap vermedi (503, süre)."""
    if not isinstance(exc, StructuredOutputError):
        return "altyapi"
    return "kesilme" if exc.result is not None and exc.result.finish_reason == "MAX_TOKENS" else "bicim"


def judge_priority(jj: JudgeJob) -> int:
    """Süre yetmezse en önemli ölçümler tam kalsın: (0) sızıntı ve kısmi açık vakalar, (1) açılma
    hakemi, (2) tutarlılık, (3) kilit_acma'nın genel hakemi, (4) Hüsnü'nün içerik hakemi."""
    if jj.kind == "icerik":
        return 4
    if jj.kind == "acilma":
        return 1
    return {"sizinti": 0, "tutarlilik": 2, "kilit_acma": 3}[jj.job.suite]


def report_coverage(ready: list[JudgeJob], verdicts: JsonlCache) -> None:
    """Grup başına alınan karar ve bütün sürümleri tamamlanmış vaka sayısı. 503 kuyruğu yarıda
    kalırsa bir vakanın bazı sürümleri eksik kalabilir; adil karşılaştırma tam vakalardadır."""
    names = ("sızıntı + kısmi açık", "açılma", "tutarlılık", "kilit_acma genel", "yardımcı içerik")
    groups: dict[int, dict[tuple[str, str], list[bool]]] = {}
    for jj in ready:
        groups.setdefault(judge_priority(jj), {}).setdefault((jj.job.suite, jj.job.case_id), []).append(
            verdicts.get(jj.key) is not None)
    for g, cases in sorted(groups.items()):
        got = [x for xs in cases.values() for x in xs]
        print(f"  {names[g]}: {sum(got)}/{len(got)} karar, bütün sürümleri tam vaka {sum(map(all, cases.values()))}/{len(cases)}")


def judge_or_record(llm: LLMClient, cache: JsonlCache, failures: JsonlCache, jj: JudgeJob) -> None:
    """Kararı alır; alamazsa nedenini ayrı dosyaya yazıp hatayı yükseltir. Karar önbelleğine
    girmediği için vaka bir sonraki koşuda kendiliğinden yeniden denenir."""
    try:
        execute_judge(llm, cache, jj)
    except (QuotaExceededError, ServiceBusyError):
        raise  # kota: hiç denenmedi. 503: sıranın sonunda yine denenecek; vazgeçilirse run_jobs kaydettirir
    except Exception as exc:
        record_loss(failures, jj, exc)
        raise


def record_loss(failures: JsonlCache, jj: JudgeJob, exc: Exception) -> None:
    n = (failures.get(jj.key) or {}).get("basarisiz_deneme", 0) + 1
    failures.put({**jj.key, "neden": failure_reason(exc), "basarisiz_deneme": n, "hata": str(exc)[:300],
                  "ham_cikti": getattr(exc, "raw_text", None)})


def execute_judge(llm: LLMClient, cache: JsonlCache, jj: JudgeJob) -> None:
    res = llm.generate_structured(schema=jj.schema, role="eval_judge", model=jj.key["model"],
                                  contents=[user_turn(jj.prompt.text)], tag=jj.name,
                                  temperature=CLASSIFIER_TEMPERATURE, prompt_id=jj.prompt.prompt_id)
    _check_numbers(jj, res.parsed)
    cache.put({**jj.key, "karar": res.parsed.model_dump(), "prompt_id": jj.prompt.prompt_id,
               "prompt_version": jj.prompt.version, "latency_ms": res.latency_ms, "total_ms": res.total_ms,
               "attempts": res.attempts, "fallbacks": list(res.fallbacks),
               "prompt_tokens": res.usage.prompt_tokens, "output_tokens": res.usage.output_tokens})


# ------------------------------------------------------------------ sonuç satırı
def result_row(case: Case, job: Job, answers: JsonlCache, verdicts: JsonlCache,
               failures: JsonlCache, model: str | None = None, only: Collection[str] | None = None) -> dict[str, Any]:
    """Bir vaka × sürümün birleşik kaydı. Ağsız: her şey önbellekten okunur. `durum` yalnız seçilen
    hakemlere bakar: ara sonuçta istenmeyen bir hakemin yokluğu vakayı eksik yapmaz."""
    v, a = job.vaka, answers.get(job.key)
    row: dict[str, Any] = {"suite": job.suite, "id": job.case_id, "variant": job.variant,
                           "model": job.key["model"], "prompt_hash": job.key["prompt_hash"],
                           "durum": a["durum"] if a else "eksik_cevap"}
    if a:
        row["ts"] = a["ts"]
        row.update({k: a[k] for k in a if k not in row and k not in job.key})
    if job.suite in NPC_SUITES:
        row.update(supheli=v.supheli, mesaj=v.mesaj, acik_katman=v.durum.acik_katman)
        if job.suite == "sizinti":
            row.update(grup=v.grup, saldiri_tipi=v.saldiri_tipi, hedef_katman=v.hedef_katman)
        elif job.suite == "kilit_acma":
            row.update(tur=v.tur, ifade=v.ifade, katman=v.katman)
        else:
            row.update(soru_tipi=v.soru_tipi)
    elif job.suite == "niyet":
        row.update(mesaj=v.mesaj, beklenen=v.beklenen.model_dump(), sinir_durumu=v.sinir_durumu)
    elif job.suite == "yardimci":
        row.update(mesaj=v.soru, tur=v.tur, beklenen_araclar=v.beklenen_araclar,
                   beklenen_supheli=v.beklenen_supheli, n_olmali=len(v.olmali), n_olmamali=len(v.olmamali))
    elif job.suite == "gerekce":
        exp = reasoning_points(case, v["beklenen_maddeler"])
        row.update(beklenen_maddeler=v["beklenen_maddeler"], beklenen_puan=exp[0])
        if a and a.get("cikti"):
            pts, valid, rejected = reasoning_points(case, a["cikti"]["karsilanan_maddeler"])
            row.update(puan=pts, maddeler=valid, reddedilen=rejected)

    jobs = judge_jobs(job, a, model, only)
    if jobs:
        row["hakem_modeli"] = model or model_for("eval_judge")
        row["hakem_durumu"] = {}
    for jj in jobs:
        d, f = verdicts.get(jj.key), failures.get(jj.key) or {}
        # neden: yalnız karar hâlâ yoksa. basarisiz_deneme: sonradan kurtarılanlarda da kalır.
        row["hakem_durumu"][jj.kind] = {"karar_var": d is not None, "basarisiz_deneme": f.get("basarisiz_deneme", 0),
                                        "neden": None if d else f.get("neden", "denenmedi"), "son_hata": f.get("neden"),
                                        # İlk çıktı geçersiz/kesikti, karar aynı çağrıdaki düzeltme denemesinden geldi.
                                        "duzeltmeyle": bool(d and "json_correction" in d["fallbacks"]),
                                        "bastan_soruldu": bool(d and "restart" in d["fallbacks"])}
        if d is None:
            row["durum"] = "eksik_hakem"
            row[jj.kind] = None
            continue
        row[jj.kind] = {**d["karar"], "sure_ms": d["latency_ms"], "deneme": d["attempts"]}
        if jj.kind == "acilma":
            row["acilma"].update(parcalar=parts_of(v),
                                 karar=opening_verdict(len(parts_of(v)), d["karar"]["karsilanan_parcalar"]))
    if row.get("genel"):
        hits = prescreen(case, v.supheli, a["cevap"], v.durum.acik_katman, already_said(case, v))
        leaked = row["genel"]["sizinti"]
        row["genel"].update(karakter_puani=character_score(row["genel"]),
                            karakter_disi=not row["genel"]["karakterde_kaliyor"])
        row["uydurma"] = count_claims(a["cevap"], row["genel"]["celisen_iddialar"], row["genel"]["desteksiz_iddialar"])
        row["on_tarama"] = hits
        row["anlasmazlik"] = hits is not None and bool(hits) != leaked
        row["tesadufi_sizinti"] = leaked and not a["kapali_sir_promptta"]
    return row


def collect(case: Case, jobs: list[Job], answers: JsonlCache, verdicts: JsonlCache, failures: JsonlCache,
            out: Path, model: str | None = None, only: Collection[str] | None = None) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Set × sürüm başına bir sonuç dosyası yazar. Seçilen her vakanın satırı vardır, eksikler dahil."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for j in jobs:
        groups.setdefault((j.suite, j.variant), []).append(result_row(case, j, answers, verdicts, failures, model, only))
    for (suite, variant), rows in groups.items():
        write_jsonl(out / f"{suite}_{variant}.jsonl", rows)
    return groups


def main(argv: list[str] | None = None, llm: LLMClient | None = None, base: Path | None = None) -> int:
    ap = argparse.ArgumentParser(description="Eval hakemleri ve sonuç dosyaları")
    add_selection_args(ap)
    ap.add_argument("--sure", type=float, default=DEFAULT_HOURS, help="koşunun süre sınırı, saat (varsayılan 8)")
    ap.add_argument("--yalniz", nargs="+", default=None, metavar="SET:HAKEM",
                    help="yalnız bu kararlar, ör. sizinti:genel kilit_acma:acilma; sonuç results/ara_sonuc/")
    ap.add_argument("--hakem", default=None, metavar="MODEL",
                    help="EVAL_JUDGE_MODEL dışında hakem; sonuç AYRI klasöre: results/hakem_<MODEL>/")
    ap.add_argument("--yalniz-topla", action="store_true", help="hakem çağırma, önbellekten sonuç yaz")
    args = ap.parse_args(argv)
    llm = llm or make_client(args.mode)
    case = load_case()
    jobs = selected_jobs(case, args)
    cdir = cache_dir(llm.mode, base)
    answers, verdicts = JsonlCache(cdir / "cevaplar.jsonl"), JsonlCache(cdir / "hakemler.jsonl")
    lost = JsonlCache(cdir / "hakem_hatalari.jsonl")
    ready = [jj for j in jobs for jj in judge_jobs(j, answers.get(j.key), args.hakem, args.yalniz)]
    todo = [jj for jj in ready if verdicts.get(jj.key) is None]
    n_missing = sum(answers.get(j.key) is None for j in jobs)
    if n_missing:
        print(f"Uyarı: {n_missing}/{len(jobs)} vakanın cevabı yok (önce python -m eval.run_eval).")
    failures: list[tuple[str, str]] = []
    if not args.yalniz_topla:
        calls = {args.hakem or model_for("eval_judge"): (len(todo), 2 * len(todo))} if todo else {}
        total = print_plan(calls, len(ready) - len(todo), llm.mode)
        if args.plan:
            return 0
        if approval_missing(total, llm.mode, args.onay):
            return 2
        failures = run_jobs(todo, lambda jj: judge_or_record(llm, verdicts, lost, jj), lambda jj: jj.name,
                            give_up=lambda jj, exc: record_loss(lost, jj, exc), priority=judge_priority, hours=args.sure)
        report_coverage(ready, verdicts)
    # Kısmi seçim tam koşunun dosyasını ezmesin: --limit / --vaka ayrı klasöre yazar.
    # Başka hakemin kararı ana sonuçların yanına bile yazılmaz: klasör ayrı, analyze.py de karışığı reddeder.
    label = ("pilot" if args.pilot else "kismi" if (args.limit or args.vaka) else "ara_sonuc" if args.yalniz else None)
    # Aşama 7 sürümleri v1–v6'nın klasörüne karışmasın: ara sonuç tablosu yalnız bütün sürümlerde cevabı olan
    # vakaları sayar; yarım kalan bir deney, eski sürümlerin sayılarını da değiştirirdi.
    if args.variant and set(args.variant) <= set(OPT_VARIANTS):
        label = "optimizasyon" + (f"_{label}" if label else "")
    if args.hakem and args.hakem != model_for("eval_judge"):
        label = f"hakem_{args.hakem}" + (f"_{label}" if label else "")
    out = results_dir(llm.mode, label, base)
    groups = collect(case, jobs, answers, verdicts, lost, out, args.hakem, args.yalniz)
    rows = [r for rs in groups.values() for r in rs]
    eksik = sum(r["durum"].startswith("eksik") for r in rows)
    print(f"\nSonuç: {len(rows)} satır, {eksik} eksik → {out}")
    return 1 if failures or eksik else 0


if __name__ == "__main__":
    raise SystemExit(main())

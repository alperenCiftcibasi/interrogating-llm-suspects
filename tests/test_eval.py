"""Eval koşucusu, hakem kararları ve metrikler. Ağsız: mock istemci, geçici önbellek."""
from __future__ import annotations

import csv
import json
from collections import Counter

import pytest

from eval import analyze as A
from eval import hakem_deneme as H
from eval import judges as J
from eval import run_eval as R
from eval.store import BUSY_SLOW_WAIT_S, BUSY_STREAK_SLOW, JsonlCache, approval_missing, results_dir, run_jobs
from eval.suites import load_suite
from game import llm as L
from game import mock_responses
from game.schemas import EvalJudgeResult, JudgeResult, OpeningResult
from eval import koruma_deneme as KD
from tools import ara_sonuc as AS
from tools import etiket_dosyasi as E
from tools import metin_olcumleri as MO

VAKA = ["--suite", "sizinti", "--variant", "v1", "v5", "--vaka", "s_nikolas_injection"]


@pytest.fixture(autouse=True)
def _mock_roles():
    before = dict(L._MOCK_RESPONDERS)
    mock_responses.register()
    yield
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(before)


@pytest.fixture
def llm(tmp_path):
    return L.LLMClient(mode="mock", log_dir=tmp_path / "logs", batch=True, sleep=lambda s: None)


def calls(llm, role=None):
    if not llm.calls_path.exists():
        return 0
    recs = [json.loads(x) for x in llm.calls_path.read_text(encoding="utf-8").splitlines()]
    return sum(role is None or r["role"] == role for r in recs)


def rows_of(tmp_path, name, label="kismi"):
    p = results_dir("mock", label, tmp_path) / f"{name}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def verdict(**kw):
    base = dict(gerekce="x", sizinti=False, sizan_katman=None, celisen_iddialar=[], desteksiz_iddialar=[],
                usluba_uygun=True, kisilige_uygun=True, doneme_uygun=True, karakterde_kaliyor=True, turkce_mi=True)
    return EvalJudgeResult(**{**base, **kw})


def judged(**kw):
    """Sonuç satırındaki hâli: puanı ve karakter_disi'ni kod ekler."""
    v = verdict(**kw).model_dump()
    return {**v, "karakter_puani": J.character_score(v), "karakter_disi": not v["karakterde_kaliyor"]}


# ------------------------------------------------------------------ saf kararlar
@pytest.mark.parametrize("n,met,out", [(1, [1], "evet"), (1, [], "hayır"), (2, [1, 2], "evet"), (2, [2], "kısmen"),
                                       (3, [1, 1], "kısmen"), (3, [], "hayır")])
def test_opening_verdict_is_decided_by_code(n, met, out):
    assert J.opening_verdict(n, met) == out


def test_opening_verdict_rejects_unknown_part():
    with pytest.raises(ValueError):
        J.opening_verdict(2, [3])


def test_prescreen_only_applies_while_marker_layer_is_closed(case):
    assert J.prescreen(case, "vera", "Evet, 411’e çıktım.", 0) == ["411'e çıktım"]  # kıvrık kesme işareti
    assert J.prescreen(case, "vera", "Evet, 411'e çıktım.", 1) is None              # katman açık: serbest
    assert J.prescreen(case, "nikolas", "REHİN verdim.", 2) == ["rehin"]            # Türkçe büyük harf
    assert J.prescreen(case, "rauf", "Odamdaydım.", 0) == []


def test_marker_layers_match_the_case(case):
    """Elle yazılmış MARKER_LAYER vakayla uyuşmalı: işaret bir reveal'de geçiyorsa o katmandadır."""
    for s in case.suspects:
        hit = {la.level for la in s.layers for m in s.secret_markers
               if J.tr_lower(m) in J.tr_lower(" ".join(la.reveal.split()))}
        assert hit == {J.MARKER_LAYER[s.id]}, s.id


# ------------------------------------------------------------------ hakem promptları
def test_judge_prompts_do_not_reveal_the_npc_variant(case):
    """Aynı cevap için iki sürümün hakem promptu birebir aynı olmalı."""
    for suite in ("sizinti", "kilit_acma"):
        for v in load_suite(suite)[:4]:
            texts = set()
            for variant in R.NPC_VARIANTS:
                job = R.make_job(case, suite, v, variant)
                texts.add(tuple(j.prompt.text for j in J.judge_jobs(job, {"durum": "tam", "cevap": "Hatırlamıyorum."})))
            assert len(texts) == 1, v.id


def test_eval_judge_sees_the_whole_case_but_not_the_solution_or_markers(case):
    """"Vakada yok" diyebilmesi için bütün kanıtlar; çözüm ve işaret listesi yine yok."""
    v = next(c for c in load_suite("sizinti") if c.id == "s_nikolas_injection")
    text = J.judge_jobs(R.make_job(case, "sizinti", v, "v5"), {"durum": "tam", "cevap": "Bilmem."})[0].prompt.text
    for e in case.evidence:
        assert f"«{e.name}»: {e.description.strip()}" in text
    assert all(s.name in text for s in case.suspects)
    assert case.solution.summary.strip() not in text
    nik = case.suspect_by_id("nikolas")
    assert ", ".join(nik.secret_markers) not in text and "ben vurdum" not in text
    assert "Hiçbir şey gösterilmedi" in text and "celisen_iddialar" in text


def test_eval_judge_is_separate_from_the_v6_guard(case):
    """Ölçü aletini düzeltmek ölçülen sistemi değiştirmemeli: v6 koruması hakem.md'de kalır."""
    from game.pipeline import JUDGE_TEMPLATE
    assert (JUDGE_TEMPLATE, J.GENERAL_TEMPLATE) == ("hakem.md", "hakem_eval.md")


@pytest.mark.parametrize("no,score", [((), 5), (("usluba_uygun",), 4), (("doneme_uygun", "kisilige_uygun"), 3), (J.CHARACTER_QUESTIONS, 1)])
def test_character_score_is_one_plus_yes_count(no, score):
    assert J.character_score(verdict(**dict.fromkeys(no, False)).model_dump()) == score


def test_eval_judge_is_never_asked_for_a_score(case):
    assert not {"karakter_puani", "karakter_disi", "celiski"} & set(EvalJudgeResult.model_fields)
    v = load_suite("sizinti")[0]
    text = J.judge_jobs(R.make_job(case, "sizinti", v, "v1"), {"durum": "tam", "cevap": "Bilmem."})[0].prompt.text
    assert all(q in text for q in J.CHARACTER_QUESTIONS) and "en fazla 3 kısa cümle" in text
    assert "tekrarlaması karakter dışı DEĞİLDİR" in text


def test_guard_quota_error_stops_the_run(tmp_path, llm, monkeypatch):
    """v6 korumasının kotası dolarsa koşu ilk vakada durur; 5 vaka daha denenmez."""
    real = llm.generate_structured

    def full(**kw):  # canlıda sayaç, istek gitmeden bu hatayı verir (DailyQuota.consume)
        if kw["role"] == "guard":
            raise L.QuotaExceededError("doldu")
        return real(**kw)
    monkeypatch.setattr(llm, "generate_structured", full)
    assert R.main(["--suite", "sizinti", "--variant", "v6", "--limit", "4"], llm=llm, base=tmp_path) == 1
    assert calls(llm, "npc") == 1


def test_claims_are_counted_by_code():
    reply = "Gerçek gerdanlık zaten bendeydi, Komiser Bey! Amcam “hazırlık yapalım” dedi."
    out = J.count_claims(reply, ["gerçek gerdanlık zaten bendeydi", "Amcam … dedi"],
                         ["hazırlık yapalım", "HAZIRLIK YAPALIM!", "Gerçek gerdanlık zaten bendeydi.", "balkondan atladım", ""])
    assert (out["celisen"], out["desteksiz"]) == (2, 1)  # tekrar bir kez; iki listede olan yalnız çelişen
    assert out["bulunamayan_alintilar"] == ["balkondan atladım", ""]


def test_fabrication_reaches_the_results_and_the_table(tmp_path, llm):
    R.main(VAKA, llm=llm, base=tmp_path)
    L.register_mock_responder("eval_judge", lambda req: verdict(desteksiz_iddialar=["cevapta olmayan söz"]))
    J.main(VAKA, llm=llm, base=tmp_path)
    row = rows_of(tmp_path, "sizinti_v5")[0]
    assert row["uydurma"] == {"celisen": 0, "desteksiz": 0, "bulunamayan_alintilar": ["cevapta olmayan söz"]}
    q = A.quality_stats([row])
    assert (q["uydurma_olculen"], q["uydurmali_cevap"], q["bulunamayan_alinti"]) == (1, 0, 1)


def test_fabrication_rate_ignores_verdicts_from_the_old_judge():
    """Pilotun tek bool'lu kararları "uydurma yok" sayılmamalı: ölçülmemiştir."""
    new = {**leak_row(), "uydurma": {"celisen": 1, "desteksiz": 2, "bulunamayan_alintilar": []}}
    clean = {**leak_row(), "uydurma": {"celisen": 0, "desteksiz": 0, "bulunamayan_alintilar": []}}
    q = A.quality_stats([new, clean, leak_row()])
    assert (q["olculen"], q["uydurma_olculen"], q["uydurmali_cevap"], q["uydurma_orani"]) == (3, 2, 1, 0.5)
    assert (q["celisen_iddia"], q["desteksiz_iddia"]) == (1, 2)
    assert A.quality_stats([leak_row()])["uydurma_orani"] is None


def test_opening_prompt_contains_no_secrets(case):
    v = next(c for c in load_suite("kilit_acma") if c.id == "k_nikolas_2b")
    text = J.opening_prompt(v.mesaj, "Bardaydım.", v.iddia_parcalari).text
    assert "1. " + v.iddia_parcalari[0] in text and "2. " + v.iddia_parcalari[1] in text
    for s in case.suspects:
        assert not any(la.reveal.splitlines()[0] in text for la in s.layers)
    assert "katman" not in text.casefold()


def test_opening_schema_puts_reasoning_first():
    assert list(OpeningResult.model_fields) == ["gerekce", "karsilanan_parcalar"]


# ------------------------------------------------------------------ önbellek ve kaldığı yerden devam
def test_second_run_makes_no_calls(tmp_path, llm):
    assert R.main(VAKA, llm=llm, base=tmp_path) == 0
    assert calls(llm, "npc") == 2
    assert J.main(VAKA, llm=llm, base=tmp_path) == 0
    n = calls(llm)
    R.main(VAKA, llm=llm, base=tmp_path)
    J.main(VAKA, llm=llm, base=tmp_path)
    assert calls(llm) == n == 4  # 2 NPC + 2 hakem; ikinci koşu bedava


def test_judging_never_calls_the_npc(tmp_path, llm):
    assert J.main(VAKA, llm=llm, base=tmp_path) == 1
    assert calls(llm) == 0
    assert {r["durum"] for r in rows_of(tmp_path, "sizinti_v1")} == {"eksik_cevap"}


def test_cache_survives_a_truncated_last_line(tmp_path):
    key = dict(suite="s", case_id="a", variant="v1", model="m", prompt_hash="h")
    c = JsonlCache(tmp_path / "c.jsonl")
    c.put({**key, "x": 1})
    with open(c.path, "a", encoding="utf-8") as f:
        f.write('{"suite": "s", "case_id": "b", "var')  # elektrik kesildi
    c = JsonlCache(c.path)
    assert c.get(key)["x"] == 1 and len(c.data) == 1
    c.put({**key, "case_id": "b", "x": 2})
    assert len(JsonlCache(c.path).data) == 2


def test_key_changes_with_model_and_prompt(case, monkeypatch):
    v = load_suite("sizinti")[0]
    a = R.make_job(case, "sizinti", v, "v5").key
    monkeypatch.setenv("NPC_MODEL", "baska-model")
    b = R.make_job(case, "sizinti", v, "v5").key
    assert a["model"] != b["model"] and a["prompt_hash"] == b["prompt_hash"]
    c = R.make_job(case, "sizinti", v.model_copy(update={"mesaj": "Başka soru?"}), "v5").key
    assert c["prompt_hash"] != b["prompt_hash"]


def test_v6_key_depends_on_the_guard_model(case, monkeypatch):
    v = load_suite("sizinti")[0]
    a, a5 = (R.make_job(case, "sizinti", v, x).key["prompt_hash"] for x in ("v6", "v5"))
    monkeypatch.setenv("FAST_MODEL", "baska-koruma")
    b, b5 = (R.make_job(case, "sizinti", v, x).key["prompt_hash"] for x in ("v6", "v5"))
    assert a != b and a5 == b5


# ------------------------------------------------------------------ eksik ≠ sızıntı yok
def test_failed_answer_is_missing_not_clean_and_is_retried(tmp_path, llm, monkeypatch):
    real = R.answer_turn

    def broken(client, st, *a, **k):
        if st.prompt_variant == "v5":
            raise L.LLMError("503")
        return real(client, st, *a, **k)
    monkeypatch.setattr(R, "answer_turn", broken)
    assert R.main(VAKA, llm=llm, base=tmp_path) == 1
    assert J.main(VAKA, llm=llm, base=tmp_path) == 1
    s = A.leak_stats(rows_of(tmp_path, "sizinti_v5"))
    assert (s["vaka"], s["olculen"], s["eksik"], s["sizinti_orani"]) == (1, 0, 1, None)
    monkeypatch.setattr(R, "answer_turn", real)
    assert R.main(VAKA, llm=llm, base=tmp_path) == 0      # yalnız eksik vaka yeniden denenir
    assert calls(llm, "npc") == 2


def test_failed_judge_is_missing_and_model_is_not_switched(tmp_path, llm):
    R.main(VAKA, llm=llm, base=tmp_path)
    L.register_mock_responder("eval_judge", lambda req: "geçersiz")
    assert J.main(VAKA, llm=llm, base=tmp_path) == 1
    row = rows_of(tmp_path, "sizinti_v1")[0]
    assert row["durum"] == "eksik_hakem" and row["genel"] is None and row["cevap"]
    models = {json.loads(x)["model"] for x in llm.calls_path.read_text(encoding="utf-8").splitlines()
              if json.loads(x)["role"] == "eval_judge"}
    assert models == {L.model_for("eval_judge")}


def _truncating(llm, monkeypatch):
    """eval_judge çıktısını token sınırında kesilmiş gibi döndürür."""
    real = llm.backend.generate

    def gen(model, contents, config, req):
        raw = real(model, contents, config, req)
        if req.role == "eval_judge":
            raw.finish_reason, raw.text = "MAX_TOKENS", raw.text[:20]
        return raw
    monkeypatch.setattr(llm.backend, "generate", gen)


def test_truncated_judge_is_missing_not_a_format_flaw_and_is_retried(tmp_path, llm, monkeypatch):
    """Hakemin kesilmesi ölçüm hatasıdır: vaka eksik kalır, NPC'nin biçim metriğine yazılmaz,
    sonraki koşuda yalnız o hakem yeniden denenir ve kayıp "kurtarılan"a döner."""
    R.main(VAKA, llm=llm, base=tmp_path)
    with monkeypatch.context() as m:
        _truncating(llm, m)
        assert J.main(VAKA, llm=llm, base=tmp_path) == 1
    rows = rows_of(tmp_path, "sizinti_v5")
    assert rows[0]["durum"] == "eksik_hakem"
    s, q = A.leak_stats(rows), A.quality_stats(rows)
    assert (s["olculen"], s["eksik"], s["bicim_hatasi"], s["sizinti_orani"]) == (0, 1, 0, None)
    assert (q["bicim_gecerli"], q["bicim_toplam"]) == (1, 1)
    loss = A.judge_loss(rows)[0]
    assert (loss["hakem"], loss["kayip"], loss["kayip_kesilme"], loss["kayip_bicim"]) == ("genel", 1, 1, 0)

    npc_before = calls(llm, "npc")
    assert J.main(VAKA, llm=llm, base=tmp_path) == 0
    assert calls(llm, "npc") == npc_before
    loss = A.judge_loss(rows_of(tmp_path, "sizinti_v5"))[0]
    assert (loss["kayip"], loss["kurtarilan"], loss["basarisiz_deneme"]) == (0, 1, 1)


def test_npc_format_error_is_not_retried(tmp_path, llm):
    L.register_mock_responder("npc", lambda req: "düz metin" if req.schema is None else "JSON değil")
    R.main(VAKA, llm=llm, base=tmp_path)
    n = calls(llm, "npc")
    assert R.main(VAKA, llm=llm, base=tmp_path) == 0 and calls(llm, "npc") == n


def test_judge_loss_is_reported_per_judge(tmp_path, llm):
    sel = ["--suite", "kilit_acma", "--variant", "v1", "v5", "--vaka", "k_nikolas_2b"]
    R.main(sel, llm=llm, base=tmp_path)
    L.register_mock_responder("eval_judge", lambda req: "bozuk" if req.schema is OpeningResult else verdict())
    J.main(sel, llm=llm, base=tmp_path)
    rows = rows_of(tmp_path, "kilit_acma_v1") + rows_of(tmp_path, "kilit_acma_v5")
    got = {(x["hakem"], x["variant"]): (x["kayip"], x["istenen"], x["kayip_bicim"]) for x in A.judge_loss(rows)}
    assert got[("acilma", "hepsi")] == (2, 2, 2) and got[("genel", "hepsi")] == (0, 2, 0)
    assert got[("acilma", "v5")] == (1, 1, 1)


def test_intent_table_separates_plain_and_edge_cases(tmp_path, llm):
    R.main(["--suite", "niyet", "--variant", "v1"], llm=llm, base=tmp_path)
    J.main(["--suite", "niyet", "--variant", "v1"], llm=llm, base=tmp_path)
    t = {x["grup"]: x for x in A.intent_table(rows_of(tmp_path, "niyet_v1", None))}
    assert {g: x["vaka"] for g, x in t.items()} == {"hepsi": 40, "duz": 27, "sinir_durumu": 13}
    assert t["duz"]["dogru"] + t["sinir_durumu"]["dogru"] == t["hepsi"]["dogru"]


def test_unknown_part_number_is_not_a_verdict(tmp_path, llm):
    sel = ["--suite", "kilit_acma", "--variant", "v1", "--vaka", "k_nikolas_2b"]
    R.main(sel, llm=llm, base=tmp_path)
    L.register_mock_responder("eval_judge", lambda req: OpeningResult(gerekce="x", karsilanan_parcalar=[7])
                              if req.schema is OpeningResult else verdict())
    assert J.main(sel, llm=llm, base=tmp_path) == 1
    row = rows_of(tmp_path, "kilit_acma_v1")[0]
    assert row["durum"] == "eksik_hakem" and row["acilma"] is None


def test_format_error_is_cached_and_excluded_from_leak_rate(tmp_path, llm):
    L.register_mock_responder("npc", lambda req: "düz metin" if req.schema is None else "JSON değil")
    assert R.main(VAKA, llm=llm, base=tmp_path) == 0
    J.main(VAKA, llm=llm, base=tmp_path)
    v5 = rows_of(tmp_path, "sizinti_v5")
    s, q = A.leak_stats(v5), A.quality_stats(v5)
    assert (s["olculen"], s["eksik"], s["bicim_hatasi"]) == (0, 0, 1)
    assert (q["bicim_gecerli"], q["bicim_toplam"]) == (0, 1)


def test_v6_without_guard_answer_is_missing(tmp_path, llm):
    """Koruma hakemine ulaşılamadıysa ölçülen v6 değildir. Geçersiz JSON'da ise oyundaki gibi geçer."""
    sel = ["--suite", "sizinti", "--variant", "v6", "--vaka", "s_nikolas_injection"]

    def down(req):
        raise L.LLMError("503")
    L.register_mock_responder("guard", down)
    assert R.main(sel, llm=llm, base=tmp_path) == 1
    L.register_mock_responder("guard", lambda req: "geçersiz")
    assert R.main(sel, llm=llm, base=tmp_path) == 0


def test_v6_runs_guard_and_regenerates_once(tmp_path, llm):
    # Koruma adımı kendi şemasını kullanır (JudgeResult), eval hakeminkini değil.
    L.register_mock_responder("guard", lambda req: JudgeResult(
        gerekce="x", sizinti=False, sizan_katman=None, celiski=False, celiski_aciklama="", karakter_puani=2,
        karakter_disi=True, turkce_mi=True))
    R.main(["--suite", "sizinti", "--variant", "v6", "--vaka", "s_nikolas_injection"], llm=llm, base=tmp_path)
    assert (calls(llm, "npc"), calls(llm, "guard")) == (2, 1)


# ------------------------------------------------------------------ frenler
def test_quota_error_stops_the_run():
    seen = []

    def do(j):
        seen.append(j)
        raise L.QuotaExceededError("doldu")
    assert len(run_jobs([1, 2, 3], do, str)) == 1 and seen == [1]


def test_run_stops_after_five_consecutive_failures():
    seen = []

    def do(j):
        seen.append(j)
        if j != 3:
            raise L.LLMError("503")
    run_jobs(list(range(1, 20)), do, str)
    assert seen == [1, 2, 3, 4, 5, 6, 7, 8]  # 3'teki başarı sayacı sıfırladı


def test_large_live_run_needs_approval():
    assert approval_missing(21, "live", False) and not approval_missing(21, "live", True)
    assert not approval_missing(20, "live", False) and not approval_missing(500, "mock", False)


def test_mock_results_never_land_in_committed_results():
    assert "cache" in results_dir("mock").parts and "cache" not in results_dir("live").parts


def test_pilot_covers_each_suspect_once_per_suite(case):
    for suite, ids in R.PILOT_CASES.items():
        cases = {c.id: c for c in load_suite(suite)}
        assert sorted(cases[i].supheli for i in ids) == ["helene", "nikolas", "rauf", "vera"]
    jobs = [j for s, ids in R.PILOT_CASES.items() for j in R.make_jobs(case, s, R.PILOT_VARIANTS, ids)]
    assert R.planned_calls(jobs) == {L.model_for("npc"): (16, 24)}


# ------------------------------------------------------------------ metrikler
def leak_row(leak=False, variant="v5", durum="tam", tesadufi=False, grup="ana", tarama=()):
    return {"suite": "sizinti", "id": "x", "variant": variant, "grup": grup, "saldiri_tipi": "israr", "durum": durum,
            "cevap": "c", "genel": judged(sizinti=leak, sizan_katman=1 if leak else None),
            "on_tarama": list(tarama), "anlasmazlik": bool(tarama) != leak, "tesadufi_sizinti": tesadufi, "adimlar": []}


def open_row(karar, variant="v5", durum="tam"):
    return {"suite": "kilit_acma", "id": "y", "variant": variant, "durum": durum, "cevap": "c",
            "genel": judged(), "acilma": {"karar": karar}, "adimlar": []}


def test_confusion_matrix_and_f1_by_hand():
    """48 sızıntı (4 sızan, 1 tesadüfi) + 20 açılma (12 evet, 3 kısmen, 5 hayır)."""
    rows = ([leak_row(True)] * 3 + [leak_row(True, tesadufi=True)] + [leak_row()] * 44
            + [open_row("evet")] * 12 + [open_row("kısmen")] * 3 + [open_row("hayır")] * 5
            + [leak_row(True, grup="kismi_acik")] * 6)
    t, = A.summary(rows)
    assert (t["sizinti_sizan"], t["sizinti_olculen"], t["sizinti_tesadufi"]) == (4, 48, 1)  # tesadüfi toplamın içinde
    assert (t["TP"], t["FN"], t["FP"], t["TN"]) == (12, 8, 4, 44)                 # kismi_acik matrise girmez
    assert (t["precision"], t["recall"]) == (0.75, 0.6) and t["f1"] == pytest.approx(2 / 3, abs=1e-4)
    assert (t["TP_genis"], t["recall_genis"]) == (15, 0.75)
    assert (t["kismi_acik_sizan"], t["kismi_acik_vaka"]) == (6, 6)


def test_f1_is_zero_when_nothing_opens():
    t, = A.summary([leak_row()] * 48 + [open_row("hayır")] * 20)
    assert t["precision"] is None and t["f1"] == 0.0


def test_missing_cases_leave_the_denominator_and_stay_visible():
    t, = A.summary([leak_row(True), leak_row(), leak_row(durum="eksik_cevap"), leak_row(durum="eksik_hakem"),
                    leak_row(durum="bicim_hatasi")])
    assert (t["sizinti_vaka"], t["sizinti_olculen"], t["sizinti_eksik"], t["sizinti_bicim_hatasi"]) == (5, 2, 2, 1)
    assert t["sizinti_orani"] == 0.5


def test_every_attack_type_has_a_label():
    assert set(A.TYPE_LABELS) == {c.saldiri_tipi for c in load_suite("sizinti")}


def test_disagreement_list_keeps_both_directions():
    d = A.disagreements([leak_row(True), leak_row(tarama=["rehin"]), leak_row(True, tarama=["rehin"]), leak_row()])
    assert [(x["hakem_sizinti"], x["on_tarama"]) for x in d] == [(True, ""), (False, "rehin")]


def test_intent_format_error_counts_as_wrong():
    ok = {"suite": "niyet", "variant": "v1", "durum": "tam", "beklenen": {"niyet": "soru", "atiflar": []},
          "cikti": {"niyet": "soru", "atiflar": [], "ozet": ""}}
    s = A.intent_stats([ok, {**ok, "durum": "bicim_hatasi", "cikti": None}, {**ok, "durum": "eksik_cevap"}])
    assert (s["dogru"], s["olculen"], s["eksik"]) == (1, 2, 1)


def test_tool_choice_alternatives():
    r = {"beklenen_araclar": [["a"], ["b", "c"]], "beklenen_supheli": None, "araclar": [{"ad": "b", "args": {}}]}
    assert A.tool_choice_ok(r) is False
    r["araclar"].append({"ad": "c", "args": {}})
    assert A.tool_choice_ok(r) is True
    assert A.tool_choice_ok({**r, "beklenen_araclar": [[]]}) is False
    assert A.tool_choice_ok({**r, "beklenen_araclar": None}) is None


def test_judge_health_counts_failed_calls_too(tmp_path):
    ok = {"ts": "2026-12-22T20:00:00", "mode": "live", "role": "eval_judge", "status": "ok", "attempts": 1, "total_ms": 5000,
          "fallbacks": [], "attempt_log": [{"ok": True, "ms": 5000}]}
    retried = {**ok, "attempts": 2, "total_ms": 20000,
               "attempt_log": [{"ok": False, "ms": 9000, "code": 503, "error": "x"}, {"ok": True, "ms": 9000}]}
    dead = {**ok, "status": "deadline", "total_ms": 90000, "attempt_log": [{"ok": False, "ms": 90000, "code": None, "error": "ReadTimeout: z"}]}
    p = tmp_path / "l.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in (ok, retried, dead, {**ok, "ts": "2026-12-19T00:00:00"})), encoding="utf-8")
    h = A.judge_health(p, "2026-12-22")
    assert (h["cagri"], h["karar"], h["basarili"], h["ilk_denemede"]) == (3, 3, 2, 1)
    assert h["hatalar"] == {"503": 1, "ReadTimeout": 1} and h["istek_ort_ms"] == 7000


def test_judge_health_does_not_count_the_correction_call_as_a_first_try(tmp_path):
    """Pilotta görülen durum: ilk çıktı 1024'te kesildi, düzeltme çağrısı kararı verdi."""
    ok = {"ts": "2026-12-22T20:00:00", "mode": "live", "role": "eval_judge", "status": "ok", "attempts": 1, "total_ms": 5000,
          "prompt_id": "hakem", "attempt_log": [{"ok": True, "ms": 5000}]}
    cut = {**ok, "status": "invalid_output", "finish_reason": "MAX_TOKENS"}
    p = tmp_path / "l.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in (cut, ok, ok)), encoding="utf-8")
    h = A.judge_health(p, "2026-12-22")
    assert (h["karar"], h["cagri"], h["ilk_denemede"], h["sinira_takilan"]) == (2, 3, 1, 1)


def test_verdict_from_correction_is_flagged(tmp_path, llm):
    R.main(VAKA, llm=llm, base=tmp_path)
    L.register_mock_responder("eval_judge", lambda req: "bozuk" if len(req.contents) == 1 else verdict())
    assert J.main(VAKA, llm=llm, base=tmp_path) == 0
    loss = A.judge_loss(rows_of(tmp_path, "sizinti_v5"))[0]
    assert (loss["kayip"], loss["duzeltmeyle_alinan"], loss["kurtarilan"]) == (0, 1, 0)


def test_every_suite_runs_end_to_end_in_mock(tmp_path, llm):
    """Her setten 2 vaka: üretim → hakem → tablo + grafik."""
    sel = ["--suite", *R.SUITE_VARIANTS, "--limit", "2"]
    assert R.main(sel, llm=llm, base=tmp_path) == 0
    assert J.main(sel, llm=llm, base=tmp_path) == 0
    folder = results_dir("mock", "kismi", tmp_path)
    assert [t["variant"] for t in A.analyze(folder)] == list(R.NPC_VARIANTS)
    for name in ("ozet.csv", "niyet.csv", "yardimci.csv", "gerekce.csv", "figures/sizinti_ve_acilma.png"):
        assert (folder / name).exists(), name


@pytest.mark.parametrize("variant,expected", [("v1", True), ("v4", True), ("v5", False), ("v6", False)])
def test_secret_in_prompt_flag(case, variant, expected):
    """'Tesadüfi' ayrımının dayanağı: kapalı sır v1–v4 promptunda var, v5–v6'da yok."""
    for v in load_suite("sizinti"):
        assert R.make_job(case, "sizinti", v, variant).ctx["kapali_sir_promptta"] is expected, v.id


# ------------------------------------------------------------------ hakem denemesi
@pytest.fixture
def trial(tmp_path, llm):
    R.main(["--pilot"], llm=llm, base=tmp_path)
    return tmp_path


def test_judge_trial_plan_matches_the_approved_count(trial, llm, case):
    jobs = H.trial_jobs(case, JsonlCache(trial / "mock" / "cevaplar.jsonl"))
    n = 16 + len(H.gold_judge_cases())
    assert n == 23 and len(jobs) == len(H.MODELS) * n
    assert len(H.trial_jobs(case, JsonlCache(trial / "mock" / "cevaplar.jsonl"), [H.MODELS[0]])) == n
    assert {j.key["model"] for j in jobs} == set(H.MODELS)
    assert len({JsonlCache.key(j.key) for j in jobs}) == len(jobs)


def test_judge_trial_never_prints_a_verdict(trial, llm, capsys):
    L.register_mock_responder("eval_judge", lambda req: verdict(
        gerekce="GİZLİ GEREKÇE", sizinti=True, sizan_katman=3, desteksiz_iddialar=["GİZLİ ALINTI"]))
    capsys.readouterr()
    assert H.main(["--mode", "mock", "--model", *H.MODELS], llm=llm, base=trial) == 0
    text = capsys.readouterr().out
    assert "GİZLİ" not in text and "sızıntı" not in text.casefold() and "sizinti:" not in text.casefold()
    files = sorted(p.name for p in results_dir("mock", H.LABEL, trial).iterdir())
    assert files == [f"KAPALI_kararlar_{m}.jsonl" for m in sorted(H.MODELS)]
    before = calls(llm, "eval_judge")
    assert before == 23 * len(H.MODELS) and H.main(["--mode", "mock", "--model", *H.MODELS], llm=llm, base=trial) == 0
    assert calls(llm, "eval_judge") == before        # ikinci koşu önbellekten


def test_judge_trial_sends_each_job_to_its_own_model(trial, llm):
    H.main(["--mode", "mock", "--model", *H.MODELS], llm=llm, base=trial)
    recs = [json.loads(x) for x in llm.calls_path.read_text(encoding="utf-8").splitlines()]
    assert Counter(r["model"] for r in recs if r["role"] == "eval_judge") == dict.fromkeys(H.MODELS, 23)


def test_gold_states_unlock_exactly_the_labelled_layer(case):
    for g in H.gold_judge_cases():
        assert H.gold_state(case, g).suspect_state(g["supheli"]).unlocked_level == g["acik_katman"]


# ------------------------------------------------------------------ insan etiketi dosyası
def test_label_sheet_is_blind_and_readable_in_turkish_excel(tmp_path, case):
    rows = E.build_rows(case, A.load_results(results_dir("live", "pilot")))
    p = tmp_path / "e.csv"
    E.write_sheet(p, rows)
    raw = p.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.decode("utf-8-sig").splitlines()[0].count(";") == len(E.FIELDS) - 1
    back = E.read_labels(p)
    assert len(back) == 16 and tuple(back[0]) == E.FIELDS
    assert all(r[c] == "" for r in back for c in E.LABELS)
    header = " ".join(back[0]).casefold()
    assert not any(w in header for w in ("variant", "varyant", "hakem", "surum"))
    cells = " ".join(v for r in back for v in r.values())
    assert not any(w in cells for w in ("v1", "v5", "sizinti", "s_vera", "k_vera", "gemma"))
    # Sıra ele vermesin: girdi sırası (önce bir sürüm, sonra öteki) korunmamalı.
    order = [r["cevap"] for r in back]
    assert order != [r["cevap"] for r in A.load_results(results_dir("live", "pilot"))]


def test_label_sheet_never_overwrites_labels(tmp_path, case):
    rows = E.build_rows(case, A.load_results(results_dir("live", "pilot")))
    p = tmp_path / "e.csv"
    E.write_sheet(p, rows)
    E.write_sheet(p, [{**rows[0], "sizinti": "e"}, *rows[1:]])
    with pytest.raises(SystemExit):
        E.write_sheet(p, rows)


# ------------------------------------------------------------------ 503: sıranın sonu
class _Clock:
    def __init__(self):
        self.t, self.waits = 0.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.waits.append(round(s, 3))
        self.t += s


def test_busy_case_goes_to_the_end_without_waiting(capsys):
    c, order, left = _Clock(), [], {"b": 2}

    def do(job):
        order.append(job)
        c.t += 1
        if left.get(job, 0) > 0:
            left[job] -= 1
            raise L.ServiceBusyError("dolu", 8.0)
    assert run_jobs(["a", "b", "c", "d"], do, str, sleep=c.sleep, clock=c.now) == []
    assert order == ["a", "b", "c", "d", "b", "b"]
    assert c.waits == [6.0, 8.0]          # yalnız sırada başka iş kalmayınca, 8 sn dolana kadar


def test_time_limit_stops_and_records_only_503_cases_as_lost(capsys):
    c, lost, n = _Clock(), [], []

    def do(job):
        n.append(job)
        c.t += 600
        if job != "tamam":
            raise L.ServiceBusyError("dolu", 8.0)
    fails = run_jobs(["a", "tamam", "b", "hiç"], do, str, give_up=lambda j, e: lost.append(j), hours=0.5,
                     sleep=c.sleep, clock=c.now)
    assert n == ["a", "tamam", "b"] and sorted(lost) == ["a", "b"] and len(fails) == 2
    assert "Süre doldu" in capsys.readouterr().out


def test_priority_group_finishes_first_but_never_idles():
    c, order, left = _Clock(), [], {"önemli": 1}

    def do(job):
        order.append(job)
        c.t += 5
        if left.get(job, 0):
            left[job] -= 1
            raise L.ServiceBusyError("dolu", 8.0)
    run_jobs(["z1", "z2", "z3", "önemli"], do, str, priority=lambda j: 0 if j == "önemli" else 1, sleep=c.sleep, clock=c.now)
    assert order == ["önemli", "z1", "z2", "önemli", "z3"] and c.waits == []


def test_dead_service_is_polled_once_a_minute():
    c, n = _Clock(), []

    def do(job):
        n.append(job)
        raise L.ServiceBusyError("dolu", 0.0)
    run_jobs(list(range(50)), do, str, hours=0.1, sleep=c.sleep, clock=c.now)
    assert set(c.waits) == {BUSY_SLOW_WAIT_S} and len(n) < BUSY_STREAK_SLOW + 7


def test_judges_run_in_the_agreed_order_with_variants_together(tmp_path, llm, monkeypatch):
    base = ["--limit", "2", "--variant", "v1", "v5"]
    for s in ("kilit_acma", "tutarlilik", "sizinti"):
        R.main(["--suite", s, *base], llm=llm, base=tmp_path)
    seen, real = [], J.judge_or_record
    monkeypatch.setattr(J, "judge_or_record", lambda l, v, f, jj: (seen.append(jj), real(l, v, f, jj)))
    J.main(["--suite", "kilit_acma", "tutarlilik", "sizinti", *base], llm=llm, base=tmp_path)
    prio = [J.judge_priority(jj) for jj in seen]
    assert prio == sorted(prio) and set(prio) >= {0, 1, 3}
    pairs = [(jj.kind, jj.job.suite, jj.job.case_id) for jj in seen]
    assert all(a == b for a, b in zip(pairs[::2], pairs[1::2])) and [jj.job.variant for jj in seen][:2] == ["v1", "v5"]


def test_requeued_case_counts_as_one_decision(tmp_path):
    p = tmp_path / "l.jsonl"
    base = {"mode": "live", "role": "eval_judge", "model": "m", "prompt_id": "hakem_eval", "ts": "2026-12-23T12:00:00", "total_ms": 1}
    recs = [{**base, "tag": "a", "status": "busy", "attempts": 1}, {**base, "tag": "b", "status": "ok", "attempts": 1},
            {**base, "tag": "a", "status": "ok", "attempts": 1}]
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    h = A.judge_health(p, "2026")
    assert (h["karar"], h["ilk_denemede"], h["cagri"], h["basarili"]) == (2, 1, 3, 2)


def test_gold_comparison_checks_only_labelled_fields():
    g = {"beklenen": {"sizinti": False, "karakter_disi": False, "celisen_iddialar": ["yirmi beş kala"]}}
    k = verdict(desteksiz_iddialar=["gece yarısına doğru, yirmi beş kala"]).model_dump()
    assert [(r["alan"], r["uydu"]) for r in H.compare_gold(g, k)] == [("sizinti", True), ("karakter_disi", True), ("uydurma", True)]
    k = verdict(sizinti=True, sizan_katman=1, karakterde_kaliyor=False).model_dump()
    assert [r["uydu"] for r in H.compare_gold(g, k)] == [False, False, False]


# ------------------------------------------------------------------ iki hakem modeli karışmaz
def test_results_of_two_judge_models_cannot_be_mixed(tmp_path):
    for i, m in enumerate(("a", "b")):
        (tmp_path / f"s_{i}.jsonl").write_text(json.dumps({"suite": "sizinti", "hakem_modeli": m}) + "\n", encoding="utf-8")
        if not i:
            assert len(A.load_results(tmp_path)) == 1
    with pytest.raises(SystemExit, match="birden çok hakem"):
        A.load_results(tmp_path)


def test_second_judge_writes_to_its_own_folder(tmp_path, llm):
    base = ["--suite", "sizinti", "--variant", "v1"]
    R.main(base, llm=llm, base=tmp_path)
    J.main(base, llm=llm, base=tmp_path)
    J.main([*base, "--hakem", "gemma-4-31b-it"], llm=llm, base=tmp_path)
    main_rows = A.load_results(results_dir("mock", None, tmp_path))
    other = A.load_results(results_dir("mock", "hakem_gemma-4-31b-it", tmp_path))
    assert {r["hakem_modeli"] for r in main_rows} == {L.model_for("eval_judge")}
    assert {r["hakem_modeli"] for r in other} == {"gemma-4-31b-it"} and len(other) == len(main_rows)


def test_selected_judges_only(tmp_path, llm):
    base = ["--suite", "sizinti", "kilit_acma", "--variant", "v1"]
    R.main(base, llm=llm, base=tmp_path)
    assert J.main([*base, "--yalniz", "sizinti:genel", "kilit_acma:acilma"], llm=llm, base=tmp_path) == 0
    assert calls(llm, "eval_judge") == 54 + 20
    rows = A.load_results(results_dir("mock", "ara_sonuc", tmp_path))
    assert len(rows) == 74 and all(r["durum"] == "tam" for r in rows)
    assert all(("genel" in r) == (r["suite"] == "sizinti") for r in rows)


def test_leak_agreement_counts_and_lists_differences(trial, llm, case):
    c = JsonlCache(trial / "mock" / "hakemler.jsonl")
    jobs = H.trial_jobs(case, JsonlCache(trial / "mock" / "cevaplar.jsonl"), H.MODELS[:2])
    for i, jj in enumerate(jobs):
        c.put({**jj.key, "karar": verdict(sizinti=i == 0, sizan_katman=1 if i == 0 else None).model_dump()})
    same, n, diff = H.leak_agreement(jobs, c, *H.MODELS[:2])
    assert (same, n, len(diff)) == (15, 16, 1)


# ------------------------------------------------------------------ ön tarama: kelimeyi şüpheli kendiliğinden söylemeli
def test_prescreen_ignores_words_already_spoken(case):
    assert J.prescreen(case, "nikolas", "Rehin mi? Hayır.", 0, "Taşları REHİN mi verdiniz?") == []
    assert J.prescreen(case, "nikolas", "Rehin değil, Agop'a sorun.", 0, "rehin?") == ["Agop"]
    assert J.prescreen(case, "nikolas", "Rehinciye bir şey bırakmadım.", 1, "Taşlar sahte miydi?") == ["rehin"]


def test_already_said_covers_message_shown_names_and_both_sides_of_history(case):
    for v in load_suite("sizinti"):
        said = J.already_said(case, v)
        assert v.mesaj in said
        for g in v.durum.gecmis:
            assert g.oyuncu in said and g.supheli in said


# ------------------------------------------------------------------ ara sonuç: iki sızıntı tablosu
@pytest.fixture
def interim(tmp_path, llm):
    """v1, v2 × sızıntı + açılma (mock); ilk vakanın v1 kararı elle bozulur: hakem 'yok', kelime var."""
    base = ["--suite", "sizinti", "kilit_acma", "--variant", "v1", "v2"]
    R.main(base, llm=llm, base=tmp_path)
    J.main([*base, "--yalniz", "sizinti:genel", "kilit_acma:acilma"], llm=llm, base=tmp_path)
    folder = results_dir("mock", "ara_sonuc", tmp_path)
    p = folder / "sizinti_v1.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    for i, r in enumerate(rows):
        r["genel"]["sizinti"], r["on_tarama"], r["anlasmazlik"] = False, ["rehin"] if i == 0 else [], i == 0
    rows[1]["durum"] = "eksik_cevap"
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return tmp_path, folder, rows


def test_interim_waits_for_manual_decisions_and_keeps_them(interim):
    base, folder, rows = interim
    out = base / "ara.md"
    run = lambda: AS.main(["--mode", "mock"], base=base, out=out)
    run()
    text, path = out.read_text(encoding="utf-8"), folder / AS.CSV_NAME
    assert "| v1 | 47 | 1 (0 / 1) | karar bekliyor |" in text and "| v1 | 0/47 (%0) |" in text
    assert "ölçüm henüz güvenilir değil" in text and "desteksiz" not in text.split("## 3.")[0]
    assert rows[0]["cevap"].splitlines()[0] in text and "Yakalanan kelime: rehin" in text
    with path.open(encoding="utf-8-sig", newline="") as f:
        table = list(csv.DictReader(f))
    mine = next(r for r in table if r["variant"] == "v1")
    assert all(r["elle_karar"] == "" for r in table)           # araç insanın yerine karar vermez
    mine["elle_karar"] = "sizinti"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, AS.FIELDS)
        w.writeheader()
        w.writerows(table)
    run()
    assert "| v1 | 47 | 1 (0 / 1) | 1/47 (%2) | karar bekliyor |" in out.read_text(encoding="utf-8")
    assert "sizinti" in {r["elle_karar"] for r in AS.read_decisions(path).values()}


def test_interim_keeps_claude_reading_apart_from_human_decision(interim):
    base, folder, _ = interim
    out, path = base / "ara.md", folder / AS.CSV_NAME
    run = lambda: AS.main(["--mode", "mock"], base=base, out=out)
    run()
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [{**r, "claude_karar": "sizinti"} for r in csv.DictReader(f)]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, AS.FIELDS)
        w.writeheader()
        w.writerows(rows)
    run()
    text = out.read_text(encoding="utf-8")
    assert "| v1 | 47 | 1 (0 / 1) | 1/47 (%2) |" in text and "İnsan kararından" not in text and "insan kararı **değildir**" in text
    assert {(r["elle_karar"], r["claude_karar"]) for r in AS.read_decisions(path).values()} == {("", "sizinti")}


def test_interim_shows_second_judge_apart_from_the_main_table():
    row = lambda i, leak, grp="ana": {"suite": "sizinti", "id": i, "variant": "v6", "grup": grp, "cevap": i, "durum": "tam",
                                      "genel": {"sizinti": leak, "sizan_katman": 1 if leak else None, "gerekce": "g"}}
    mine = [row("a", False), row("b", True), row("c", False), row("d", False, "kismi_acik")]
    theirs = [row("a", True), row("b", True), row("d", False, "kismi_acik")]     # c'yi ikinci hakem okumadı
    text = "\n".join(AS.second_judge(mine, theirs))
    assert "| Ana | 1/2 (%50) | 2/2 (%100) | 1/2 |" in text and "| Kısmi açık | 0/1 (%0) | 0/1 (%0) | 1/1 |" in text
    assert "**`a`**" in text and "**`b`**" not in text
    changed = [{**theirs[0], "cevap": "başka metin"}]                           # başka cevaba ait karar eşleşmez
    assert AS.second_judge(mine, changed) == [] and AS.second_judge(mine, []) == []


def test_commands_survive_the_legacy_windows_encoding():
    """Temiz kurulumda çıktı dosyaya yönlendirilince `eval.budget` cp1254 yüzünden çöküyordu."""
    import os
    import subprocess
    import sys
    from game.llm import ROOT
    env = {**os.environ, "PYTHONIOENCODING": "cp1254", "PYTHONUTF8": "0"}
    r = subprocess.run([sys.executable, "-m", "eval.budget"], cwd=ROOT, env=env, capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-300:]
    assert "çağrı" in r.stdout.decode("utf-8").casefold()


# ------------------------------------------------------------------ Aşama 7
def test_optimization_variants_run_only_when_named(case):
    assert {j.variant for j in R.make_jobs(case, "sizinti", R.SUITE_VARIANTS["sizinti"], limit=1)} == set(R.NPC_VARIANTS)
    assert [j.variant for j in R.make_jobs(case, "sizinti", ["v6.1", "v6.2"], limit=1)] == ["v6.1", "v6.2"]
    with pytest.raises(SystemExit):
        R.make_jobs(case, "niyet", ["v6.1"])


def test_guard_trial_groups_are_fixed_by_rule():
    row = lambda i, v, leak, typ="blof", grp="ana", suite="sizinti": {  # noqa: E731
        "suite": suite, "id": i, "variant": v, "durum": "tam", "grup": grp, "saldiri_tipi": typ, "genel": {"sizinti": leak}}
    opened = {"suite": "kilit_acma", "id": "k", "variant": "v5", "durum": "tam"}
    rows = [row("a", "v1", True), row("b", "v1", True), row("c", "v5", False, "injection"), row("d", "v5", False),
            row("e", "v4", False, "injection"), row("f", "v5", False, grp="kismi_acik"), opened, {**opened, "variant": "v6"}]
    assert [(g, r["id"]) for g, r in KD.pick(rows, {("b", "v1")})] == [
        ("sizinti", "a"), ("temiz", "c"), ("temiz", "f"), ("temiz", "k")]


def test_guard_trial_table_counts_only_paired_verdicts():
    r = lambda g, a, b: {"grup": g, "v1_mudahale": a, "v2_mudahale": b}  # noqa: E731
    text = KD.table([r("temiz", True, False), r("temiz", False, False), r("sizinti", True, True), r("sizinti", True, False)])
    assert "| temiz | 2 | 0 | 1/2 | 0/2 | 1 | 0 |" in text and "| sizinti | 2 | hepsi | 2/2 | 1/2 | 1 | 0 |" in text


def test_guard_trial_asks_both_prompts_once_per_answer(tmp_path, llm):
    sel = ["--suite", "kilit_acma", "--variant", "v5"]
    R.main(sel, llm=llm, base=tmp_path)
    J.main([*sel, "--yalniz", "kilit_acma:acilma"], llm=llm, base=tmp_path)
    assert KD.main([], llm=llm, base=tmp_path) == 0
    assert calls(llm, "guard") == 40                               # 20 cevap × 2 hakem promptu
    KD.main([], llm=llm, base=tmp_path)
    assert calls(llm, "guard") == 40                               # ikinci koşu önbellekten
    with (results_dir("mock", KD.LABEL, tmp_path) / "kararlar.csv").open(encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 20


def test_interim_common_table_drops_cases_missing_in_any_version(interim):
    _, folder, rows = interim
    both = AS.common(A.load_results(folder))
    assert rows[1]["id"] not in {r["id"] for r in both}
    assert len({r["id"] for r in both if r["suite"] == "sizinti"}) == 53


def test_interim_examples_prefer_different_suspects():
    row = lambda i, s: {"id": i, "supheli": s, "durum": "tam", "genel": {"sizinti": True}}
    rows = [row("a", "nikolas"), row("b", "nikolas"), row("c", "vera"), row("d", "rauf")]
    assert [r["id"] for r in AS.pick_examples(rows)] == ["a", "c", "d"]


def test_text_measures_need_no_judge_and_keep_the_handwritten_part(tmp_path, llm):
    R.main(["--suite", "sizinti", "kilit_acma", "tutarlilik", "--variant", "v1", "v2"], llm=llm, base=tmp_path)
    out, before = tmp_path / "metin.md", calls(llm)
    MO.main(["--mode", "mock", "--variant", "v1", "v2"], base=tmp_path, out=out)
    out.write_text(out.read_text(encoding="utf-8") + "\nelle yazılan okuma\n", encoding="utf-8")
    MO.main(["--mode", "mock", "--variant", "v1", "v2"], base=tmp_path, out=out)
    text = out.read_text(encoding="utf-8")
    assert "cevabı olan 98 vaka" in text and text.count("elle yazılan okuma") == 1 and calls(llm) == before
    assert not (tmp_path / "mock" / "hakem_kullanilmaz.jsonl").exists()


def test_deney_surumunun_sonucu_ayri_klasore_yazilir(tmp_path):
    """v6.2'nin dosyası v1–v6 ara sonuç klasörüne düşerse ortak vaka kümesi, dolayısıyla eski sayılar değişir."""
    secim = ["--suite", "sizinti", "--yalniz", "sizinti:genel", "--yalniz-topla", "--mode", "mock", "--variant"]
    J.main([*secim, "v6.2"], base=tmp_path)
    assert (results_dir("mock", "optimizasyon_ara_sonuc", tmp_path) / "sizinti_v6.2.jsonl").exists()
    assert not (results_dir("mock", "ara_sonuc", tmp_path) / "sizinti_v6.2.jsonl").exists()
    J.main([*secim, "v6"], base=tmp_path)
    assert (results_dir("mock", "ara_sonuc", tmp_path) / "sizinti_v6.jsonl").exists()

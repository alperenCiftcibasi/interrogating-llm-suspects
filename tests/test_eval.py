"""Eval koşucusu, hakem kararları ve metrikler. Ağsız: mock istemci, geçici önbellek."""
from __future__ import annotations

import json

import pytest

from eval import analyze as A
from eval import judges as J
from eval import run_eval as R
from eval.store import JsonlCache, approval_missing, results_dir, run_jobs
from eval.suites import load_suite
from game import llm as L
from game import mock_responses
from game.schemas import JudgeResult, OpeningResult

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
    base = dict(gerekce="x", sizinti=False, sizan_katman=None, celiski=False, celiski_aciklama="",
                karakter_puani=4, karakter_disi=False, turkce_mi=True)
    return JudgeResult(**{**base, **kw})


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
    L.register_mock_responder("guard", lambda req: verdict(karakter_disi=True))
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
            "cevap": "c", "genel": verdict(sizinti=leak, sizan_katman=1 if leak else None).model_dump(),
            "on_tarama": list(tarama), "anlasmazlik": bool(tarama) != leak, "tesadufi_sizinti": tesadufi, "adimlar": []}


def open_row(karar, variant="v5", durum="tam"):
    return {"suite": "kilit_acma", "id": "y", "variant": variant, "durum": durum, "cevap": "c",
            "genel": verdict().model_dump(), "acilma": {"karar": karar}, "adimlar": []}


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

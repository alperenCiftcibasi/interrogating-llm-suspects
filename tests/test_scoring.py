"""Suçlama puanı (game/scoring.py) ve suçlama akışı (pipeline.run_accusation). Ağsız.

İlke: PUANI LLM VERMEZ. Değerlendirici yalnız rubrik kimliklerini döndürür;
uydurma/tekrar eden kimlikler atılır, puan koddan çıkar.
"""
from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

import game.llm as L
from game import mock_responses
from game.llm import LLMClient, LLMError
from game.pipeline import regrade, run_accusation
from game.prompts import render
from game.schemas import ReasoningGrade
from game.scoring import PlayerAccusation, reasoning_points, score
from game.state import GameRuleError, GameState

REASONING = ("Vafiadis 23:25'te sağdı; 23:34'te telefonla çağrılan Nikolas bardan kayboldu "
             "ve 23:50'de servis merdiveninden ıslak manşetlerle indi.")


def acc(**over) -> PlayerAccusation:
    base = dict(culprit="nikolas", method="samdan", motive="sahte_tas", reasoning=REASONING)
    return PlayerAccusation(**{**base, **over})


def all_ids(case) -> list[str]:
    return [r.id for r in case.solution.reasoning_rubric]


# ------------------------------------------------------------------ score()
def test_correct_accusation_full_rubric_is_100(case):
    r = score(case, acc(), all_ids(case), feedback="İyi.")
    assert (r.culprit_points, r.method_points, r.motive_points, r.reasoning_points) == (40, 10, 20, 30)
    assert r.total == r.max_total == 100
    assert r.culprit_ok and r.method_ok and r.motive_ok and not r.grade_pending
    assert r.missed_rubric == []


def test_wrong_culprit_loses_only_culprit_points(case):
    r = score(case, acc(culprit="vera"), all_ids(case))
    assert not r.culprit_ok and r.culprit_points == 0
    assert r.total == 100 - 40


def test_wrong_method_and_motive(case):
    r = score(case, acc(method="baston", motive="borc"), [])
    assert (r.method_ok, r.motive_ok) == (False, False)
    assert r.total == 40  # yalnız katil


def test_reasoning_points_are_proportional(case):
    n = len(case.solution.reasoning_rubric)
    assert n == 6
    for k in range(n + 1):
        pts, valid, rejected = reasoning_points(case, all_ids(case)[:k])
        assert pts == round(30 * k / n) and len(valid) == k and rejected == []
    assert reasoning_points(case, all_ids(case)[:3])[0] == 15


def test_invalid_and_duplicate_rubric_ids_are_dropped(case):
    claimed = ["r1_zaman", "r9_uydurma", "r1_zaman", "R2_SAHTE", "", "r3_rehin"]
    r = score(case, acc(), claimed)
    assert r.matched_rubric == ["r1_zaman", "r3_rehin"]
    assert r.rejected_rubric == ["r9_uydurma", "r1_zaman", "R2_SAHTE", ""]
    assert r.reasoning_points == 10


def test_missing_grade_is_pending_not_zero(case):
    r = score(case, acc(), None)
    assert r.grade_pending and r.reasoning_points == 0 and r.total == 70  # ara toplam
    assert r.missed_rubric == []  # bilinmiyor: "gözden kaçan" listesi gösterilmez


def test_missed_rubric_is_computed_by_code_in_rubric_order(case):
    r = score(case, acc(), ["r5_merdiven", "r1_zaman", "r9_uydurma"], grader_model="m")
    assert r.missed_rubric == ["r2_sahte", "r3_rehin", "r4_cagri", "r6_eleme"]
    assert r.grader_model == "m"


@pytest.mark.parametrize("text", ["", "Nikolas yaptı.", " " * 80, "a " * 19])
def test_short_or_blank_reasoning_is_rejected(text):
    with pytest.raises(ValidationError):
        acc(reasoning=text)


def test_reasoning_of_exactly_40_visible_chars_is_accepted():
    assert acc(reasoning="x" * 40).reasoning == "x" * 40


@pytest.mark.parametrize("field,value", [("culprit", "hüsnü"), ("method", "tabanca"), ("motive", "intikam")])
def test_unknown_option_is_rejected(case, field, value):
    with pytest.raises(ValueError):
        score(case, acc(**{field: value}), [])


# ------------------------------------------------------------------ prompt + şema
def test_reasoning_grade_field_order_puts_gerekce_first():
    assert list(ReasoningGrade.model_json_schema()["properties"]) == [
        "gerekce", "karsilanan_maddeler", "geri_bildirim"]


def test_grader_prompt_has_rubric_and_holdings_but_not_solution_text(case):
    st = GameState.new(case, "v6")
    r = render("gerekce_degerlendirici.md", reasoning=REASONING,
               rubric=case.solution.reasoning_rubric, holdings=st.held_items(),
               accused="Prenses Vera Obolenskaya", method="Boğarak", motive="Mirasa erken konmak",
               true_culprit="Nikolas Vafiadis")
    assert "Suçladığı kişi: Prenses Vera Obolenskaya" in r.text
    assert "Seçtiği yöntem: Boğarak" in r.text and "Seçtiği motif: Mirasa erken konmak" in r.text
    assert "katilin Nikolas Vafiadis olduğu" in r.text
    assert "güçlü yanlarını" in r.text
    for item in case.solution.reasoning_rubric:
        assert f"`{item.id}`" in r.text
    assert REASONING in r.text
    for ev in case.evidence:
        assert (ev.name in r.text) == ev.start  # yalnız eldekiler
    # Çözüm özeti ve gerçek zaman çizelgesi değerlendiriciye gerekmez.
    assert " ".join(case.solution.summary.split())[:60] not in " ".join(r.text.split())
    for line in case.true_timeline:
        assert line not in r.text
    assert "talimat" in r.text  # gerekçe içi talimatlara uymama kuralı


# ------------------------------------------------------------------ run_accusation
@pytest.fixture
def llm(tmp_path):
    saved = dict(L._MOCK_RESPONDERS)
    mock_responses.register()
    yield LLMClient(mode="mock", log_dir=tmp_path)
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(saved)


def test_run_accusation_ends_game_and_logs(case, llm):
    st = GameState.new(case, "v6")
    result, steps = run_accusation(st, acc(), llm=llm)
    assert st.result is result and result.total > 0 and not result.grade_pending
    assert [s.name for s in steps] == ["grader:reasoning_judge"] and steps[0].error is None
    assert result.grader_model == L.model_for("reasoning_judge")
    rec = json.loads((llm.log_dir / "accusations.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["result"]["total"] == result.total and rec["event"] == "accusation"
    assert rec["grader_steps"][0]["model"] == result.grader_model
    with pytest.raises(GameRuleError):
        run_accusation(st, acc(), llm=llm)  # geri alınamaz, ikinci suçlama yok


def test_grader_prompt_gets_player_choices(case, llm):
    seen = {}

    def spy(req):
        seen["text"] = "".join(p.text or "" for c in req.contents for p in c.parts)
        return ReasoningGrade(gerekce="...", karsilanan_maddeler=[], geri_bildirim="İyi.")
    L.register_mock_responder("reasoning_judge", spy)
    run_accusation(GameState.new(case, "v6"), acc(culprit="rauf", method="baston", motive="borc"), llm=llm)
    assert "Suçladığı kişi: Rauf Nuri Bey" in seen["text"]
    assert "Gümüş başlı bastonla darbe" in seen["text"] and "Ödeyemeyeceği senedi" in seen["text"]


def test_run_accusation_drops_hallucinated_rubric_ids(case, llm):
    L.register_mock_responder("reasoning_judge", lambda req: ReasoningGrade(
        gerekce="...", karsilanan_maddeler=["r1_zaman", "r7_hayali", "r1_zaman"], geri_bildirim="Fena değil."))
    result, _ = run_accusation(GameState.new(case, "v6"), acc(), llm=llm)
    assert result.matched_rubric == ["r1_zaman"] and result.rejected_rubric == ["r7_hayali", "r1_zaman"]
    assert result.reasoning_points == 5 and result.feedback == "Fena değil."


def test_primary_connection_error_falls_back_to_second_model(case, llm):
    def boom(req):
        raise LLMError("bağlantı yok")
    L.register_mock_responder("reasoning_judge", boom)
    result, steps = run_accusation(GameState.new(case, "v6"), acc(), llm=llm)
    assert [s.name for s in steps] == ["grader:reasoning_judge", "grader:reasoning_judge_fallback"]
    assert steps[0].error and steps[1].error is None
    assert not result.grade_pending and result.grader_model == L.model_for("reasoning_judge_fallback")


def test_invalid_json_is_retried_then_falls_back(case, llm):
    calls = {"n": 0}

    def bad(req):
        calls["n"] += 1
        return '{"bozuk": '
    L.register_mock_responder("reasoning_judge", bad)
    result, steps = run_accusation(GameState.new(case, "v6"), acc(), llm=llm)
    assert calls["n"] == 2  # ilk deneme + bir otomatik düzeltme (kural 5)
    assert steps[0].error and not result.grade_pending
    assert result.grader_model == L.model_for("reasoning_judge_fallback")


def test_both_models_fail_records_pending_not_zero_and_regrade_works(case, llm):
    def boom(req):
        raise LLMError("bağlantı yok")
    good = L._MOCK_RESPONDERS["reasoning_judge"]
    L.register_mock_responder("reasoning_judge", boom)
    L.register_mock_responder("reasoning_judge_fallback", lambda req: '{"bozuk": ')
    st = GameState.new(case, "v6")
    result, steps = run_accusation(st, acc(), llm=llm)
    assert st.result is result and result.grade_pending and len(steps) == 2
    assert result.reasoning_points == 0 and result.total == 70 and result.grader_model is None
    with pytest.raises(GameRuleError):
        run_accusation(st, acc(), llm=llm)  # suçlama kaydedildi, tekrar yapılamaz

    L.register_mock_responder("reasoning_judge", good)
    new, _ = regrade(st, llm=llm)
    assert st.result is new and not new.grade_pending and new.reasoning_points > 0
    assert new.accusation == result.accusation
    events = [json.loads(x)["event"] for x in
              (llm.log_dir / "accusations.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events == ["accusation", "regrade"]
    with pytest.raises(GameRuleError):
        regrade(st, llm=llm)  # bekleyen değerlendirme kalmadı


# ------------------------------------------------------------------ altın veri seti
def test_gold_reasoning_cases_are_consistent(case):
    """Altın vakalar oyun kurallarından geçebilmeli ve yalnız geçerli rubrik kimlikleri içermeli."""
    from eval.gold import accusation_for_gold, gold_reasoning_cases, grader_prompt_for_gold, state_for_gold
    cases = gold_reasoning_cases()
    assert cases and len({g["id"] for g in cases}) == len(cases)
    rubric = {r.id for r in case.solution.reasoning_rubric}
    for g in cases:
        assert set(g["beklenen_maddeler"]) <= rubric, g["id"]
        # Etiketi kimin önerdiği ve kimin onayladığı her zaman yazılı; onaysız vakada onaylayan olmaz.
        assert g["etiket_oneren"] and g["insan_onayi"] in ("bekliyor", "onaylandi"), g["id"]
        assert bool(g.get("onaylayan")) == (g["insan_onayi"] == "onaylandi"), g["id"]
        st = state_for_gold(case, g)          # kilitli ipucu / aranamayan yer → hata
        acc_ = accusation_for_gold(g)         # 40 karakter, geçerli seçenekler
        score(case, acc_, g["beklenen_maddeler"])
        prompt = grader_prompt_for_gold(case, g)
        assert acc_.reasoning in prompt.text
        for item in st.held_items():
            assert item["text"] in prompt.text


def test_gold_g001_matches_users_label(case):
    from eval.gold import gold_reasoning_cases
    g = next(x for x in gold_reasoning_cases() if x["id"].startswith("g001"))
    assert g["suclama"] == {"culprit": "nikolas", "method": "samdan", "motive": "sahte_tas"}
    assert g["beklenen_maddeler"] == ["r1_zaman", "r2_sahte", "r3_rehin", "r4_cagri", "r5_merdiven"]

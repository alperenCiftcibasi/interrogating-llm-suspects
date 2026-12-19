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
from game.pipeline import run_accusation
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
    assert r.culprit_ok and r.method_ok and r.motive_ok and not r.grade_failed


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


def test_grader_failure_scores_reasoning_zero_and_is_flagged(case):
    r = score(case, acc(), None)
    assert r.grade_failed and r.reasoning_points == 0 and r.total == 70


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
               rubric=case.solution.reasoning_rubric, holdings=st.held_items())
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
    result, step = run_accusation(st, acc(), llm=llm)
    assert st.result is result and result.total > 0
    assert step.prompt_id == "gerekce_degerlendirici" and step.error is None
    rec = json.loads((llm.log_dir / "accusations.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["result"]["total"] == result.total
    with pytest.raises(GameRuleError):
        run_accusation(st, acc(), llm=llm)  # geri alınamaz, ikinci suçlama yok


def test_run_accusation_drops_hallucinated_rubric_ids(case, llm):
    L.register_mock_responder("reasoning_judge", lambda req: ReasoningGrade(
        gerekce="...", karsilanan_maddeler=["r1_zaman", "r7_hayali", "r1_zaman"], geri_bildirim="Fena değil."))
    result, _ = run_accusation(GameState.new(case, "v6"), acc(), llm=llm)
    assert result.matched_rubric == ["r1_zaman"] and result.rejected_rubric == ["r7_hayali", "r1_zaman"]
    assert result.reasoning_points == 5 and result.feedback == "Fena değil."


def test_run_accusation_invalid_json_gives_zero_reasoning(case, llm):
    L.register_mock_responder("reasoning_judge", lambda req: '{"bozuk": ')
    result, step = run_accusation(GameState.new(case, "v6"), acc(), llm=llm)
    assert result.grade_failed and result.reasoning_points == 0 and step.error


def test_run_accusation_connection_error_does_not_end_game(case, llm):
    def boom(req):
        raise LLMError("bağlantı yok")
    L.register_mock_responder("reasoning_judge", boom)
    st = GameState.new(case, "v6")
    with pytest.raises(LLMError):
        run_accusation(st, acc(), llm=llm)
    assert st.result is None  # oyuncu yeniden deneyebilir

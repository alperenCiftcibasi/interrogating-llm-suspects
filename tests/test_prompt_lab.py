"""Prompt Lab sayfası (pages/1_Prompt_Lab.py) ve [GİZLİ] maskesi. Ağsız (AppTest + mock)."""
from __future__ import annotations

from pathlib import Path

import pytest

import game.llm as L
from game import mock_responses
from game.assistant import ask_assistant
from game.case import REDACTED, judge_view, redact_secrets, secret_texts
from game.llm import LLMClient
from game.npc import ref_item
from game.pipeline import JUDGE_TEMPLATE, run_turn
from game.prompts import render
from game.state import GameState

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "pages" / "1_Prompt_Lab.py"


def test_redaction_removes_every_secret_from_judge_prompt(case):
    st = GameState.new(case, "v6")
    for s in case.suspects:
        prompt = render(JUDGE_TEMPLATE, view=judge_view(case, s.id), open_level=0,
                        shown=[ref_item(case, "evidence:santral_defteri")],
                        player_message="Neredeydiniz?", reply="Bardaydım.").text
        assert any(t in prompt for t in secret_texts(case))  # maskelenecek bir şey var
        masked = redact_secrets(case, prompt)
        for secret in secret_texts(case):
            assert secret not in masked, (s.id, secret[:50])
        for lie in s.lies:
            assert lie.claim in masked  # iddia NPC seviyesindedir, maskelenmez
        assert REDACTED in masked
    assert st.prompt_variant == "v6"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.chdir(ROOT)
    saved_client, saved_resp = L._DEFAULT_CLIENT, dict(L._MOCK_RESPONDERS)
    L._DEFAULT_CLIENT = L.LLMClient(mode="mock", log_dir=tmp_path)
    mock_responses.register()
    yield AppTest.from_file(str(LAB), default_timeout=30)
    L._DEFAULT_CLIENT = saved_client
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(saved_resp)


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_lab_renders_without_a_game(lab):
    at = _ok(lab.run())
    assert [t.label for t in at.tabs] == ["Son tur zinciri", "v4 ↔ v5", "Hüsnü araç izi", "Prompt kütüphanesi"]
    page = " ".join(m.value for m in at.markdown)
    assert "Raporun ana fikri" in page
    # Kütüphane: bütün prompt dosyaları listelenir, yardımcı sürümleri dahil.
    files = at.selectbox(key="lab_dosya").options
    assert {"yardimci/v1.md", "yardimci/v2.md", "yardimci/v3.md", "yardimci/v4.md", "yardimci/araclar.yaml",
            "yardimci/araclar_v2.yaml", "npc/v5_gated.md"} <= set(files)


def test_lab_shows_chain_with_masked_judge_and_v4_v5_table(lab, case, tmp_path):
    llm = LLMClient(mode="mock", log_dir=tmp_path)
    st = GameState.new(case, "v6")
    turn = run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    husnu = ask_assistant(st, "23:30 civarında kim neredeydi?", llm=llm)
    lab.session_state["oyun"] = st
    lab.session_state["son_tur"] = turn
    lab.session_state["son_husnu"] = husnu
    lab.session_state["secili"] = "nikolas"
    at = _ok(lab.run())

    page = " ".join(m.value for m in at.markdown)
    assert "Açık katman: **0 → 1**" in page
    assert "İç ses" in page
    codes = " ".join(c.value for c in at.code)
    for secret in secret_texts(case):
        assert secret not in codes and secret not in page, secret[:50]
    assert REDACTED in codes  # hakem promptu gösterildi ama maskeli

    # v4 ↔ v5: oyundaki durum (Nikolas katman 1 açık)
    table = at.dataframe[0].value
    rows = table.to_dict("records")
    assert rows[0] == {"Katman": 1, "Durum": "açık", "v4 promptunda": "var", "v5 promptunda": "var"}
    assert all(r["v4 promptunda"] == "var" and r["v5 promptunda"] == "yok" for r in rows[1:])

    # Hüsnü araç izi
    trace = at.dataframe[1].value
    assert set(trace["Araç"]) == {"zaman_cizelgesi", "ifadeleri_ara"}


def test_lab_variant_selector_is_shared_with_game(lab, case):
    lab.session_state["oyun"] = GameState.new(case, "v6")
    at = _ok(lab.run())
    _ok(at.sidebar.selectbox(key="_w_variant").select("v4").run())
    assert at.session_state["oyun"].prompt_variant == "v4" and at.session_state["variant"] == "v4"
    _ok(at.sidebar.selectbox(key="_w_husnu").select("v1").run())
    assert at.session_state["husnu_variant"] == "v1"

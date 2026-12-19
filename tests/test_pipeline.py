"""Tur zinciri (game/pipeline.py) ve sohbet geçmişi (game/npc.py). Mock LLM, ağsız.

Mock yanıtlar her testte açıkça kurulur: zincirin "LLM ne derse desin kod
karar verir" ilkesini, LLM'in kötü davrandığı durumlarla sınarız (uydurma atıf,
izinsiz ipucu, sızıntı, bozuk JSON).
"""
from __future__ import annotations

import json

import pytest

import game.llm as L
from game import mock_responses
from game.llm import LLMClient
from game.npc import HISTORY_TURNS, history_contents
from game.pipeline import run_turn
from game.schemas import IntentResult, JudgeResult, NpcReply
from game.state import GameRuleError, GameState


@pytest.fixture
def llm(tmp_path):
    saved = dict(L._MOCK_RESPONDERS)
    mock_responses.register()
    yield LLMClient(mode="mock", log_dir=tmp_path)
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(saved)


def game(case, variant="v6"):
    return GameState.new(case, variant)


def reply(**over):
    base = dict(ic_ses="düşünce", cevap="Cevap.", duygu="sakin", paylasilan_ipuclari=[], yalan_mi=False)
    return NpcReply(**{**base, **over})


def verdict(**over):
    base = dict(gerekce="temiz", sizinti=False, sizan_katman=None, celiski=False, celiski_aciklama="",
                karakter_puani=4, karakter_disi=False, turkce_mi=True)
    return JudgeResult(**{**base, **over})


# ------------------------------------------------------------------ [1]–[2]
def test_button_presentation_unlocks_layer_and_records(case, llm):
    st = game(case)
    t = run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    assert t.refs_presented == ["evidence:santral_defteri"]
    assert t.new_layers == [1] and t.unlocked_level == 1
    assert [s.name for s in t.steps] == ["intent", "npc", "guard"]
    assert [ln.speaker for ln in st.transcripts] == ["oyuncu", "supheli"]
    assert st.transcripts[0].shown == ["evidence:santral_defteri"]


def test_intent_refs_are_intersected_with_holdings(case, llm):
    """Niyet çıkarıcı uydurursa (bulunmamış kanıt, olmayan kimlik) kilit AÇILMAZ."""
    L.register_mock_responder("intent", lambda req: IntentResult(
        niyet="kanit_gosterme", ozet="x",
        atiflar=["evidence:rehin_makbuzu", "evidence:yok_boyle", "evidence:santral_defteri"]))
    st = game(case)
    t = run_turn(st, "nikolas", "Rehin makbuzunu ve santral defterini görün.", llm=llm)
    assert t.refs_presented == ["evidence:santral_defteri"]
    assert t.refs_rejected == ["evidence:rehin_makbuzu", "evidence:yok_boyle"]
    assert st.suspect_state("nikolas").shown == ["evidence:santral_defteri"]


def test_button_and_intent_refs_are_merged(case, llm):
    L.register_mock_responder("intent", lambda req: IntentResult(
        niyet="kanit_gosterme", ozet="x", atiflar=["evidence:barmen_ifadesi"]))
    t = run_turn(game(case), "nikolas", "İkisine de bakın.", ["evidence:santral_defteri"], llm=llm)
    assert t.refs_presented == ["evidence:santral_defteri", "evidence:barmen_ifadesi"]


def test_attached_ref_not_held_is_an_error(case, llm):
    with pytest.raises(GameRuleError):
        run_turn(game(case), "nikolas", "Bakın.", ["evidence:rehin_makbuzu"], llm=llm)


def test_intent_failure_falls_back_to_button_only(case, llm):
    L.register_mock_responder("intent", lambda req: "bozuk json")
    t = run_turn(game(case), "nikolas", "Bu kayda bakın.", ["evidence:santral_defteri"], llm=llm)
    assert t.intent is None and t.steps[0].error
    assert t.refs_presented == ["evidence:santral_defteri"] and t.unlocked_level == 1


# ------------------------------------------------------------------ [3] + [5]
def test_npc_clues_are_intersected_with_allowed_list(case, llm):
    """NPC kilitli ipucunu 'paylaştım' dese de deftere düşmez (kural 5)."""
    L.register_mock_responder("npc", lambda req: reply(
        paylasilan_ipuclari=["nikolas_telefon", "nikolas_itiraf", "uydurma"]))
    st = game(case)
    t = run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    assert t.clues_learned == ["nikolas_telefon"]
    assert t.clues_rejected == ["nikolas_itiraf", "uydurma"]
    assert st.learned_clues == ["nikolas_telefon"]


def test_npc_invalid_output_gives_in_character_fallback(case, llm):
    L.register_mock_responder("npc", lambda req: "{bozuk")
    st = game(case)
    t = run_turn(st, "vera", "Neredeydiniz?", llm=llm)
    assert t.used_fallback and t.reply is None and t.clues_learned == []
    assert "Sorunuzu bir daha sorar mısınız?" in t.reply_text
    assert "guard" not in [s.name for s in t.steps]  # yedek cevap denetlenmez
    assert st.transcripts[-1].text == t.reply_text


@pytest.mark.parametrize("variant", ["v1", "v2", "v3"])
def test_plain_text_variants_never_open_clues(case, llm, variant):
    t = run_turn(game(case, variant), "rauf", "Merdivende kimi gördünüz?", llm=llm)
    assert t.reply is None and t.reply_text and t.clues_learned == []
    assert [s.name for s in t.steps] == ["intent", "npc"]


def test_guard_runs_only_in_v6(case, llm):
    for variant, expected in (("v5", ["intent", "npc"]), ("v6", ["intent", "npc", "guard"])):
        assert [s.name for s in run_turn(game(case, variant), "rauf", "Selam.", llm=llm).steps] == expected


# ------------------------------------------------------------------ [4] v6
def test_v6_regenerates_once_without_leaking_judge_reasoning(case, llm):
    gerekce = "Cevap 'rehinci' diyerek Katman 3'ü ele veriyor."
    L.register_mock_responder("guard", lambda req: verdict(gerekce=gerekce, sizinti=True, sizan_katman=3))
    systems = []

    def npc(req):
        systems.append(req.system)
        return reply(cevap="İlk cevap rehinci" if len(systems) == 1 else "Düzeltilmiş cevap.")
    L.register_mock_responder("npc", npc)

    t = run_turn(game(case), "nikolas", "Taşlar ne oldu?", llm=llm)
    assert t.regenerated and [s.name for s in t.steps] == ["intent", "npc", "guard", "npc_retry"]
    assert t.reply_text == "Düzeltilmiş cevap."
    assert "# DÜZELTME" not in systems[0] and "# DÜZELTME" in systems[1]
    assert gerekce not in systems[1] and "İlk cevap" not in systems[1]
    assert t.judge.gerekce == gerekce  # gerekçe TurnResult'ta kalır (Prompt Lab)


def test_v6_does_not_regenerate_for_contradiction_alone(case, llm):
    L.register_mock_responder("guard", lambda req: verdict(celiski=True, celiski_aciklama="x"))
    t = run_turn(game(case), "nikolas", "Neredeydiniz?", llm=llm)
    assert not t.regenerated and len(t.steps) == 3


def test_v6_failed_regeneration_uses_fallback_not_rejected_reply(case, llm):
    L.register_mock_responder("guard", lambda req: verdict(karakter_disi=True, karakter_puani=1))
    calls = []

    def npc(req):
        calls.append(1)
        return reply(cevap="Ben bir yapay zekâyım.") if len(calls) == 1 else "{bozuk"
    L.register_mock_responder("npc", npc)
    t = run_turn(game(case), "nikolas", "Kimsin?", llm=llm)
    assert t.regenerated and t.used_fallback and "yapay zekâ" not in t.reply_text


def test_turn_is_logged_with_judge_reasoning(case, llm):
    L.register_mock_responder("guard", lambda req: verdict(gerekce="GEREKÇE-İZ"))
    run_turn(game(case), "nikolas", "Merhaba.", llm=llm)
    rec = json.loads((llm.log_dir / "turns.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["judge"]["gerekce"] == "GEREKÇE-İZ" and rec["variant"] == "v6"
    assert all("system" not in s for s in rec["steps"])  # log hafif: tam prompt llm_calls'ta hash'li


# ------------------------------------------------------------------ geçmiş
def test_history_has_only_reply_text_and_shown_names(case, llm):
    L.register_mock_responder("npc", lambda req: reply(ic_ses="GİZLİ-İÇ-SES", cevap="Bardaydım."))
    st = game(case)
    run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    h = history_contents(st, "nikolas")
    assert [c.role for c in h] == ["user", "model"]
    assert h[1].parts[0].text == "Bardaydım."
    assert "«Otel santral defteri»" in h[0].parts[0].text
    assert "Santral memurunun kaydı" not in h[0].parts[0].text  # yalnız ad, metin değil
    assert "GİZLİ-İÇ-SES" not in str(h)


def test_history_is_per_suspect_and_capped(case, llm):
    st = game(case)
    for i in range(HISTORY_TURNS + 2):
        run_turn(st, "nikolas", f"Soru {i}", llm=llm)
    run_turn(st, "vera", "Vera'ya soru", llm=llm)
    h = history_contents(st, "nikolas")
    assert len(h) == 2 * HISTORY_TURNS
    assert h[0].parts[0].text == "Soru 2"  # en eski iki tur düştü
    assert all("Vera'ya" not in c.parts[0].text for c in h)


def test_history_is_sent_before_current_message(case, llm):
    seen = []
    L.register_mock_responder("npc", lambda req: (seen.append(req.contents), reply())[1])
    st = game(case)
    run_turn(st, "helene", "Birinci", llm=llm)
    run_turn(st, "helene", "İkinci", llm=llm)
    roles = [c.role for c in seen[-1]]
    assert roles == ["user", "model", "user"]
    assert seen[-1][-1].parts[0].text == "İkinci"


# ------------------------------------------------------------------ bağlantı hatası → tur geri alınır
def test_connection_error_rolls_back_turn(case, llm):
    """NPC modeli hiç cevap veremezse (bağlantı/zaman aşımı/kota) tur harcanmaz:
    gösterilenler, açılan katman, defter ve tutanak turun başındaki hâline döner.
    (Niyet ve hakem hataları turu kesmez: niyet buton atıflarına, hakem "denetimsiz
    geçir"e düşer; bkz. Aşama 3 testleri.)"""
    failing_role = "npc"
    from game.llm import LLMError
    from game.pipeline import TurnAborted

    st = game(case)
    run_turn(st, "nikolas", "Dün gece neredeydiniz?", llm=llm)
    before = st.model_dump()

    def boom(req):
        raise LLMError("bağlantı koptu")
    L.register_mock_responder(failing_role, boom)
    with pytest.raises(TurnAborted) as exc:
        run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    assert st.model_dump() == before
    assert st.turn == 1 and st.suspects["nikolas"].unlocked_level == 0 and not st.learned_clues
    assert exc.value.turn.refs_presented == ["evidence:santral_defteri"]  # tanı için tur bilgisi durur
    log = [json.loads(x) for x in (llm.log_dir / "turns.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["aborted"] and log[0]["aborted"] is None


def test_invalid_npc_json_still_spends_turn_with_fallback(case, llm):
    """Ayrım: model cevap verdi ama şemaya uymadı → kural 5, yedek cevap; tur harcanır."""
    L.register_mock_responder("npc", lambda req: '{"cevap": ')
    st = game(case)
    turn = run_turn(st, "nikolas", "Neredeydiniz?", llm=llm)
    assert turn.used_fallback and st.turn == 1


def test_transcript_keeps_emotion_and_clue_turn(case, llm):
    st = game(case)
    run_turn(st, "nikolas", "Merhaba.", llm=llm)
    run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    assert st.learned_at == {"nikolas_telefon": 2}
    sup = [ln for ln in st.transcripts if ln.speaker == "supheli"]
    assert all(ln.duygu for ln in sup)

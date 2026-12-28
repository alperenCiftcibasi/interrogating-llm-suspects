"""Döngü 3 deney aracı ve yardimci.v3 promptu. Ağsız."""
from __future__ import annotations

import json
import re

import pytest

from eval import yardimci_deneme as Y
from eval.run_eval import SUITE_VARIANTS, make_jobs
from eval.store import results_dir
from eval.suites import assistant_state
from google.genai import types

from game import mock_responses

import game.llm as L
from game.assistant import DEFAULT_ASSISTANT_VARIANT, ask_assistant, assistant_prompt, tools_file
from game.assistant_tools import (TOOLS_FILE, Knowledge, missing_entries, missing_note, run_tool, tool_declarations,
                                  wants_every_entry, zaman_araligi, zaman_cizelgesi)
from game.case import load_case
from game.llm import LLMClient
from game.state import GameState


@pytest.fixture(scope="module")
def case():
    return load_case()


@pytest.fixture
def llm(tmp_path):
    mock_responses.register()
    return LLMClient(mode="mock", log_dir=tmp_path / "logs", batch=True)


def rows(old, new, side_old=20, side_new=20, side_viol=(0, 0)):
    """5 tekrar × 2 saat sorusu, soru başına 2 bilgi; öteki 13 soruda toplam 20 bilgi."""
    def r(grup, cid, n, v, found, need, bad=0):
        return {"grup": grup, "id": cid, "tekrar": n, "variant": v, "bulunan": found, "gereken": need, "ihlal": bad,
                "arac_dogru": True, "kelime": 50, "eklenen": 0}
    out = []
    for v, total, side, bad in (("v2", old, side_old, side_viol[0]), ("v3", new, side_new, side_viol[1])):
        cells = [(c, n) for c in Y.TIME_CASES for n in range(1, Y.REPEATS + 1)]
        out += [r("saat", c, n, v, 2 if 2 * i + 2 <= total else max(0, total - 2 * i), 2) for i, (c, n) in enumerate(cells)]
        out += [r("oteki", f"o{i}", 1, v, side if i == 0 else 0, 20 if i == 0 else 0, bad if i == 0 else 0) for i in range(13)]
    return out


def test_v3_changes_only_the_time_rules(case):
    k = Knowledge.from_state(assistant_state(case))
    v2, v3 = assistant_prompt(k, "v2").text, assistant_prompt(k, "v3").text
    added = re.search(r"# SAAT SORULARI\n.*?(?=# SINIR)", v3, re.S).group(0)
    tail = " Saat sorularında uzunluğu kayıt sayısı belirler: liste gerektiği kadar uzar, satırlar kısa kalır."
    assert v3.replace(added, "").replace(tail, "") == v2
    # Kural genel: vakadan saat, kişi ya da yer verilseydi ölçüm kuralı değil ezberi sınardı.
    assert not re.search(r"\d{2}:\d{2}", added)
    assert not any(w in added for w in ("Rauf", "Nikolas", "Vera", "Hélène", "Whitmore", "merdiven", "411"))


def test_v3_is_opt_in_until_it_is_measured(case):
    assert DEFAULT_ASSISTANT_VARIANT == "v2" and SUITE_VARIANTS["yardimci"] == ("v1", "v2")
    assert make_jobs(case, "yardimci", ["v3"], ["y01"])[0].variant == "v3"
    with pytest.raises(SystemExit):
        make_jobs(case, "sizinti", ["v3.1"])


def test_time_questions_are_repeated_first_and_repeats_differ_only_in_name(case):
    jobs = Y.experiment_jobs(case)
    assert len(jobs) == 2 * (2 * Y.REPEATS + 13) and len({tuple(j.key.values()) for _, j in jobs}) == len(jobs)
    assert all(j.vaka.id in Y.TIME_CASES for _, j in jobs[:4 * Y.REPEATS])
    same = [j for _, j in jobs if j.vaka.id == "y01" and j.variant == "v3"]
    assert len({j.key["prompt_hash"] for j in same}) == 1 and [j.case_id for j in same][:2] == ["y01", "y01#2"]


@pytest.mark.parametrize("data, out", [
    (rows(12, 19), "v3 kabul"),
    (rows(20, 20), "v2 kalır: hata yinelenmedi"),
    (rows(15, 15), "v2 kalır: saat sorularında iyileşme yok"),
    (rows(12, 19, side_viol=(0, 1)), "v2 kalır: ihlal arttı"),
    (rows(12, 19, 20, 18), "v2 kalır: öteki sorularda bilgi kaybı"),
    (rows(12, 19, 20, 19), "v3 kabul"),
    (rows(12, 19)[1:], "karar yok"),
])
def test_decision_rule(data, out):
    assert Y.decide(data).startswith(out)


def test_experiment_runs_in_two_steps_and_resumes(tmp_path, llm):
    log = tmp_path / "logs" / "llm_calls.jsonl"
    n_calls = lambda role: sum(f'"role": "{role}"' in ln for ln in log.read_text(encoding="utf-8").splitlines())
    assert Y.main(["--adim", "cevap"], llm=llm, base=tmp_path) == 0
    asked = n_calls("assistant")
    assert asked and n_calls("eval_judge") == 0
    assert Y.main(["--adim", "hakem"], llm=llm, base=tmp_path) == 0
    assert n_calls("assistant") == asked and n_calls("eval_judge") == 46
    assert Y.main([], llm=llm, base=tmp_path) == 0      # ikinci koşu: her şey önbellekte
    assert n_calls("assistant") == asked and n_calls("eval_judge") == 46
    text = (results_dir("mock", Y.LABEL, tmp_path) / "kararlar_v3.csv").read_text(encoding="utf-8-sig")
    assert text.startswith("grup,id,tekrar,variant") and "gerekce" in text


def test_plan_counts_judgements_of_answers_not_yet_written(tmp_path, llm, capsys):
    Y.main(["--plan"], llm=llm, base=tmp_path)
    out = capsys.readouterr().out
    assert "92 çağrı" in out and "46 çağrı" in out


# ------------------------------------------------------------------ v4: seçimi ve eksiksizliği kod yapar
@pytest.fixture
def k(case):
    return Knowledge.from_state(assistant_state(case))


def picked(k, *args):
    return [(e["saat"], e["kaynak"].removeprefix("Defter: ")) for e in zaman_araligi(k, *args)[0]["olaylar"]]


def test_single_hour_means_half_an_hour_each_way(k):
    r = zaman_araligi(k, "23:30")[0]
    assert r["aralik"] == "23:00–00:00" and ("23:50", "Rauf Nuri Bey") in picked(k, "23:30")
    assert ("00:05", "Rauf Nuri Bey") not in picked(k, "23:30")


def test_range_crosses_midnight_and_tolerates_approximate_times(k):
    for args in (("23:50", "00:10"), ("23:55", "00:05"), ("23.55", "0:05")):
        assert {("23:50", "Rauf Nuri Bey"), ("00:05", "Rauf Nuri Bey")} <= set(picked(k, *args))
        assert ("23:15", "Prenses Vera Obolenskaya") not in picked(k, *args)


def test_selected_records_come_whole(k):
    """zaman_cizelgesi saatsiz devam cümlelerini kesiyordu: 00:05 kaydındaki ölüm modele hiç gitmiyordu."""
    cut = json.dumps(zaman_cizelgesi(k)[0], ensure_ascii=False)
    whole = json.dumps(zaman_araligi(k, "00:05")[0], ensure_ascii=False)
    assert "Vafiadis ölüydü" not in cut and "Vafiadis ölüydü" in whole


def test_bad_or_empty_hours_do_not_crash(k):
    assert "hata" in zaman_araligi(k, "gece yarısı")[0] and "hata" in zaman_araligi(k, "25:99")[0]
    assert zaman_araligi(k, "04:00")[0]["olaylar"] == [] and "not" in zaman_araligi(k, "04:00")[0]
    assert zaman_araligi(k) == zaman_cizelgesi(k)


def test_mention_needs_both_hour_and_source(k):
    rows = zaman_araligi(k, "23:30")[0]["olaylar"]
    left = lambda text: {(e["saat"], e["kaynak"]) for e in missing_entries(text, rows)}
    rauf = ("23:50", "Defter: Rauf Nuri Bey")
    assert rauf in left("23:30–23:50 arasında orkestra çaldı (Balo programı).")           # saat var, tanık yok
    assert rauf in left("Rauf Bey senedini yakmış.")                                       # tanık var, saat yok
    assert rauf not in left("Rauf Bey, 23.50 sularında Nikolas'ı merdivende görmüş.")      # etiketsiz ama açık
    assert not any(src == "Olay özeti" for _, src in left(""))
    # Liste satırında saat başta, kaynak sonda olabilir; düz paragrafta iki olay birbirine karışmamalı.
    assert rauf not in left("- 23:50: Nikolas merdivendeydi. Manşetleri ıslaktı. (Defter: Rauf Nuri Bey)")
    assert rauf in left("Orkestra 23:50'ye dek çaldı. Rauf Bey senedini yakmış.")


def _model_says(text, args):
    """Aracı verilen aralıkla çağıran, sonra ne gelirse gelsin `text` diyen model."""
    def reply(req):
        if any(p.function_response for c in req.contents for p in c.parts or []):
            return text
        return [types.FunctionCall(name="zaman_cizelgesi", args=args)]
    return reply


@pytest.mark.parametrize("start", [f"{h:02d}:{m:02d}" for h in (22, 23, 0) for m in (0, 10, 20, 30, 40, 50)])
def test_no_selected_record_is_ever_lost(case, llm, start):
    """Asıl güvence: model hiçbir kaydı anmasa bile oyuncu hepsini görür."""
    L.register_mock_responder("assistant", _model_says("Bakayım, Komiser Bey.", {"baslangic": start}))
    r = ask_assistant(assistant_state(case), "O sıralarda kim neredeydi?", llm=llm, variant="v4", record=False)
    rows = r.tool_calls[0].result["olaylar"]
    assert missing_entries(r.answer, rows) == []
    assert len(r.added) == len({(e["saat"], e["kaynak"], e["metin"]) for e in rows if e["kaynak"] != "Olay özeti"})


def test_complete_answer_is_left_alone_and_additions_are_recorded(case, k, llm):
    rows = zaman_araligi(k, "23:30")[0]["olaylar"]
    full = missing_note(rows)
    for text, touched in ((full, False), ("Kayıtlara baktım.", True)):
        L.register_mock_responder("assistant", _model_says(text, {"baslangic": "23:30"}))
        st = assistant_state(case)
        r = ask_assistant(st, "23:30 civarında kim neredeydi?", llm=llm, variant="v4")
        assert bool(r.added) is touched and (r.model_answer == text if touched else r.model_answer is None)
        assert st.assistant_chat[-1].answer == r.answer and r.answer.startswith(text)


@pytest.mark.parametrize("variant, args", [("v2", {}), ("v3", {}), ("v4", {})])
def test_nothing_is_added_without_a_range(case, llm, variant, args):
    L.register_mock_responder("assistant", _model_says("Baktım.", args))
    r = ask_assistant(assistant_state(case), "Neler olmuş?", llm=llm, variant=variant, record=False)
    assert r.answer == "Baktım." and r.added == []


def test_only_v4_sees_the_range_tool(k):
    assert [tools_file(v) == TOOLS_FILE for v in ("v1", "v2", "v3", "v4")] == [True, True, True, False]
    params = lambda v: next(d for d in tool_declarations(tools_file(v)).function_declarations
                            if d.name == "zaman_cizelgesi").parameters_json_schema["properties"]
    assert params("v2") == {} and set(params("v4")) == {"baslangic", "bitis"}
    assert "hata" in run_tool("zaman_cizelgesi", {"baslangic": "23:30"}, k, None)[0]   # eski araç aynen duruyor


def test_range_tool_only_knows_what_the_player_found(case):
    new = json.dumps(zaman_araligi(Knowledge.from_state(GameState.new(case, "v6")), "23:30")[0], ensure_ascii=False)
    assert "Rauf" not in new and "merdiven" not in new


def test_v4_experiment_reuses_v2_answers(tmp_path, llm, capsys):
    Y.main([], llm=llm, base=tmp_path)
    capsys.readouterr()
    Y.main(["--surum", "v4", "--plan"], llm=llm, base=tmp_path)
    out = capsys.readouterr().out
    assert "46 çağrı" in out and "23 çağrı" in out


@pytest.mark.parametrize("args, out", [
    ({"baslangic": "23:30"}, True), ({"baslangic": "23:50", "bitis": "00:10"}, True),
    ({"baslangic": "23:00", "bitis": "00:00"}, True), ({"baslangic": "23:00", "bitis": "01:00"}, False),
    ({}, False), ({"baslangic": "akşam"}, False)])
def test_records_are_added_only_for_a_narrow_range(args, out):
    assert wants_every_entry(args) is out


def test_wide_range_answer_is_left_alone(case, llm):
    """Canlı v4 cevabı (y04): "Prenses kaçta ayrılmış?" sorusunda model 23:00–01:00 yazdı, kod 10 ilgisiz satır ekledi."""
    L.register_mock_responder("assistant", _model_says("23:25'te ayrılmış.", {"baslangic": "23:00", "bitis": "01:00"}))
    r = ask_assistant(assistant_state(case), "Prenses kaçta ayrılmış?", llm=llm, variant="v4", record=False)
    assert r.answer == "23:25'te ayrılmış." and r.added == [] and r.tool_calls[0].result["adet"] > 5


def test_replay_applies_the_current_rule_without_calls(tmp_path, case, llm):
    from eval.store import JsonlCache
    job = next(j for _, j in Y.experiment_jobs(case, "v4") if j.case_id == "y04" and j.variant == "v4")
    cache = JsonlCache(tmp_path / "c.jsonl")
    base = {**job.key, "durum": "tam", "araclar": [{"ad": "zaman_cizelgesi", "args": {"baslangic": "23:00", "bitis": "01:00"}}]}
    cache.put({**base, "cevap": "Kısa.\n\nEski kuralın eki", "model_cevabi": "Kısa.", "eklenen_kayit": 10})
    assert Y.replay_completion([(1, job)], cache) == ["y04"]
    assert cache.get(job.key)["cevap"] == "Kısa." and cache.get(job.key)["eklenen_kayit"] == 0
    cache.put({**base, "araclar": [{"ad": "zaman_cizelgesi", "args": {"baslangic": "23:30"}}],
               "cevap": "Kısa.", "model_cevabi": None, "eklenen_kayit": 0})
    assert Y.replay_completion([(1, job)], cache) == ["y04"] and "Rauf" in cache.get(job.key)["cevap"]
    assert Y.replay_completion([(1, job)], cache) == []      # ikinci uygulama bir şey değiştirmez
    assert not (tmp_path / "logs" / "llm_calls.jsonl").exists()

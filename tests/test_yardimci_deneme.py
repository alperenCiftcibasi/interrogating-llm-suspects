"""Döngü 3 deney aracı ve yardimci.v3 promptu. Ağsız."""
from __future__ import annotations

import re

import pytest

from eval import yardimci_deneme as Y
from eval.run_eval import SUITE_VARIANTS, make_jobs
from eval.store import results_dir
from eval.suites import assistant_state
from game import mock_responses
from game.assistant import DEFAULT_ASSISTANT_VARIANT, assistant_prompt
from game.assistant_tools import Knowledge
from game.case import load_case
from game.llm import LLMClient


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
                "arac_dogru": True, "kelime": 50}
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
    text = (results_dir("mock", Y.LABEL, tmp_path) / "kararlar.csv").read_text(encoding="utf-8-sig")
    assert text.startswith("grup,id,tekrar,variant") and "gerekce" in text


def test_plan_counts_judgements_of_answers_not_yet_written(tmp_path, llm, capsys):
    Y.main(["--plan"], llm=llm, base=tmp_path)
    out = capsys.readouterr().out
    assert "92 çağrı" in out and "46 çağrı" in out

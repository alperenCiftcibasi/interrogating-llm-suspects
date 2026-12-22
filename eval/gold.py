"""Altın veri setlerini yükleme ve vakadan oyun durumunu yeniden kurma. Ağsız.

eval/datasets/gerekce.yaml'daki her vaka, oyuncunun suçlama anındaki durumunu
(aranan yerler, gösterilenler, öğrenilen ipuçları) kimliklerle tarif eder.
Buradan kurulan GameState, oyundakiyle AYNI kurallardan geçer (search/present/
learn_clue): altın vakada oyuncunun elinde olamayacak bir şey varsa yükleme hata verir.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from game.case import Case
from game.pipeline import grader_prompt
from game.prompts import RenderedPrompt
from game.scoring import PlayerAccusation
from game.state import GameState

DATASETS = Path(__file__).resolve().parent / "datasets"


def gold_reasoning_cases(path: Path = DATASETS / "gerekce.yaml") -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["vakalar"]


def approved_reasoning_cases(path: Path = DATASETS / "gerekce.yaml") -> list[dict[str, Any]]:
    """Yalnız insan onaylı vakalar. Eval bunu kullanır: LLM'in önerdiği etiketle
    LLM'i ölçmek döngüsel olurdu, onay bekleyen vaka altın standart değildir.
    Alan yoksa da onaysız sayılır (unutulan onay sessizce geçmesin)."""
    return [g for g in gold_reasoning_cases(path) if g.get("insan_onayi") == "onaylandi" and g.get("onaylayan")]


def state_for_gold(case: Case, g: dict[str, Any]) -> GameState:
    st = GameState.new(case, "v6")
    for loc in g.get("aranan_yerler", []):
        st.search(loc)
    for sid, refs in (g.get("gosterilenler") or {}).items():
        st.present(sid, refs)
    for cid in g.get("ogrenilen_ipuclari", []):
        st.learn_clue(cid)  # kilitliyse GameRuleError: vaka tutarsız
    return st


def accusation_for_gold(g: dict[str, Any]) -> PlayerAccusation:
    return PlayerAccusation(**g["suclama"], reasoning=" ".join(g["gerekce"].split()))


def grader_prompt_for_gold(case: Case, g: dict[str, Any]) -> RenderedPrompt:
    return grader_prompt(state_for_gold(case, g), accusation_for_gold(g))

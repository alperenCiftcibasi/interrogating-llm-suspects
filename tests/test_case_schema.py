"""Vaka dosyasının bütünlüğü ve çözülebilirliği. Ağsız, LLM'siz."""
from __future__ import annotations

import copy
from itertools import combinations

import pytest
import yaml
from pydantic import ValidationError

from game.case import DEFAULT_CASE_PATH, Case, integrity_errors, parse_ref
from game.state import GameState
from game.unlock import met_layers

ALL_LAYERS = {("nikolas", 1), ("nikolas", 2), ("nikolas", 3),
              ("vera", 1), ("vera", 2), ("rauf", 1), ("helene", 1), ("helene", 2)}


# ------------------------------------------------------------- referanslar
def test_case_loads_without_integrity_errors(case):
    assert integrity_errors(case) == []


def test_ids_are_unique(case):
    for items in (case.evidence, case.clues, case.suspects, case.search_locations):
        ids = [x.id for x in items]
        assert len(ids) == len(set(ids))


def test_all_unlock_refs_point_to_existing_items(case):
    ev = {e.id for e in case.evidence}
    cl = {c.id for c in case.clues}
    for s in case.suspects:
        for layer in s.layers:
            for cond in layer.unlock:
                for ref in cond.refs():
                    kind, rid = parse_ref(ref)
                    assert rid in (ev if kind == "evidence" else cl), f"{s.id}/{layer.level}: {ref}"


def test_layer_levels_are_1_to_n(case):
    for s in case.suspects:
        assert [la.level for la in s.layers] == list(range(1, len(s.layers) + 1))
    assert {(s.id, la.level) for s in case.suspects for la in s.layers} == ALL_LAYERS


def test_every_clue_is_released_by_its_own_source_suspect_exactly_once(case):
    """Her ipucu tam bir yerden açılır ve o yer, ipucunun `source` şüphelisidir."""
    released: dict[str, list[str]] = {}
    for s in case.suspects:
        for fk in s.free_knowledge:
            if fk.clue:
                released.setdefault(fk.clue, []).append(s.id)
        for layer in s.layers:
            for cid in layer.clues:
                released.setdefault(cid, []).append(s.id)
    for clue in case.clues:
        assert released.get(clue.id) == [clue.source], f"{clue.id}: {released.get(clue.id)}"
    assert set(released) == {c.id for c in case.clues}  # yetim ya da tanımsız ipucu yok


def test_non_start_evidence_is_reachable_by_search(case):
    findable = {eid for loc in case.search_locations for eid in loc.finds}
    non_start = {e.id for e in case.evidence if not e.start}
    start = {e.id for e in case.evidence if e.start}
    assert non_start == findable          # her arama kanıtı bir yerde var
    assert not (start & findable)         # başlangıç kanıtı aramada tekrar çıkmaz
    assert len(case.search_locations) == 5 and case.meta.search_limit == 3


def test_solution_ids_are_valid(case):
    sol = case.solution
    assert sol.culprit in {s.id for s in case.suspects}
    assert sol.method in {m.id for m in case.accusation.methods}
    assert sol.motive in {m.id for m in case.accusation.motives}
    rubric_ids = [r.id for r in sol.reasoning_rubric]
    assert len(rubric_ids) == len(set(rubric_ids)) == 6


def test_scoring_sums_to_100(case):
    sc = case.accusation.scoring
    assert sc.culprit + sc.method + sc.motive + sc.reasoning == 100


def test_unlock_single_object_is_normalized_to_list(case):
    # YAML'da nikolas 1 tek nesne, nikolas 2 liste: ikisi de liste olarak yüklenir
    nik = case.suspect_by_id("nikolas")
    assert len(nik.layer(1).unlock) == 1 and len(nik.layer(2).unlock) == 2
    assert nik.layer(3).unlock[0].all_of and nik.layer(3).unlock[0].any_of


# -------------------------------------------- bozuk vaka yüklemede yakalanır
def _raw():
    return yaml.safe_load(DEFAULT_CASE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("mutate, fragment", [
    (lambda d: d["suspects"][0]["layers"][0].update(unlock={"any_of": ["evidence:yok_boyle"]}), "yok_boyle"),
    (lambda d: d["search_locations"][0]["finds"].append("hayali_kanit"), "hayali_kanit"),
    (lambda d: d["solution"].update(culprit="kimse"), "kimse"),
    (lambda d: d["suspects"][0]["layers"][0].update(unlok={}), "unlok"),  # yazım hatası
    (lambda d: d["suspects"][0]["layers"][0].update(unlock={"any_of": ["santral_defteri"]}), "santral_defteri"),
    (lambda d: d["suspects"][0]["layers"][0].update(unlock={}), "en az biri"),
])
def test_broken_case_fails_at_load(mutate, fragment):
    data = copy.deepcopy(_raw())
    mutate(data)
    with pytest.raises(ValidationError, match=fragment):
        Case.model_validate(data)


# ------------------------------------------------------------ çözülebilirlik
def simulate(case, locations) -> set[tuple[str, int]]:
    """Verilen yerleri aratıp, elde olan HER ŞEYİ HER şüpheliye gösterip,
    açılan her izinli ipucunu öğrenerek sabit noktaya kadar ilerler.

    Bu, oyuncunun yapabileceği en iyi oyundur; NPC'nin izinli ipucunu
    paylaştığı varsayılır. Gerçek GameState kodu kullanılır (ayrı bir model
    değil), yani test durum motorunu da sınar. İpucunun başka bir şüphelide
    yeni katman açması (ör. rauf_merdiven → nikolas 2) zincirleme olarak yakalanır.
    """
    st = GameState.new(case)
    for loc in locations:
        st.search(loc)
    changed = True
    while changed:
        changed = False
        held = st.held_refs()
        for sid in st.suspects:
            if set(held) - set(st.suspects[sid].shown):
                st.present(sid, held)
        for sid in st.suspects:
            for cid in st.allowed_clues(sid):
                changed |= st.learn_clue(cid)
    # Sıkı ölçüt: her katmanın KENDİ koşulu sağlanmış mı? ("En yüksek açık
    # katmanın altındakiler de prompta girer" kuralıyla örtük sayılmaz.)
    return {(sid, lv) for sid, sst in st.suspects.items()
            for lv in met_layers(case.suspect_by_id(sid), sst.shown)}


def all_combos(case):
    ids = [loc.id for loc in case.search_locations]
    return list(combinations(ids, case.meta.search_limit))


def test_there_are_10_search_combinations(case):
    assert len(all_combos(case)) == 10  # C(5,3)


def test_every_layer_is_unlockable_in_some_combination(case):
    union: set[tuple[str, int]] = set()
    for combo in all_combos(case):
        union |= simulate(case, combo)
    assert union == ALL_LAYERS


@pytest.mark.parametrize("combo", list(combinations(
    ["oda_207", "oda_305", "oda_312", "kulis", "camasirhane"], 3)), ids=lambda c: "+".join(c))
def test_nikolas_confession_requires_room_207(case, combo):
    opened = simulate(case, combo)
    assert (("nikolas", 3) in opened) == ("oda_207" in combo)


def test_combination_table_matches_case_design(case):
    """Her kombinasyonda hangi katmanların açıldığı: tasarımın beklentisiyle karşılaştır.

    Aramasız açılabilenler (başlangıç kanıtları + serbest bilgi ipuçlarıyla):
    nikolas 1–2, vera 1, helene 1–2. Arama gerektirenler: nikolas 3 (oda_207),
    vera 2 (camasirhane), rauf 1 (oda_305). oda_312 ve kulis yeni katman açmaz
    (kulis'teki not helene 2'nin ikinci yoludur, o zaten başlangıçta açılabilir).
    """
    always = {("nikolas", 1), ("nikolas", 2), ("vera", 1), ("helene", 1), ("helene", 2)}
    needs = {"oda_207": ("nikolas", 3), "camasirhane": ("vera", 2), "oda_305": ("rauf", 1)}
    for combo in all_combos(case):
        expected = always | {layer for loc, layer in needs.items() if loc in combo}
        assert simulate(case, combo) == expected, combo

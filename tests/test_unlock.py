"""Kilit değerlendirici ve durum motoru. Ağsız, LLM'siz."""
from __future__ import annotations

import pytest

from game.case import Condition
from game.state import GameRuleError, GameState
from game.unlock import allowed_clues, condition_met, highest_unlocked_level, met_layers, unlock_met

E = "evidence:"
C = "clue:"


# ------------------------------------------------- koşul dili (sentetik)
def test_all_of_requires_every_ref():
    cond = Condition(all_of=[E + "a", E + "b"])
    assert condition_met(cond, {E + "a", E + "b"})
    assert not condition_met(cond, {E + "a"})


def test_any_of_requires_at_least_one():
    cond = Condition(any_of=[E + "a", E + "b"])
    assert condition_met(cond, {E + "b"})
    assert not condition_met(cond, {E + "c"})


def test_all_of_and_any_of_together_are_AND():
    cond = Condition(all_of=[E + "a"], any_of=[E + "b", C + "x"])
    assert condition_met(cond, {E + "a", C + "x"})
    assert not condition_met(cond, {E + "a"})           # any_of eksik
    assert not condition_met(cond, {E + "b", C + "x"})  # all_of eksik


def test_condition_list_is_OR():
    conds = [Condition(all_of=[E + "a", E + "b"]), Condition(any_of=[C + "x"])]
    assert unlock_met(conds, {C + "x"})
    assert unlock_met(conds, {E + "a", E + "b"})
    assert not unlock_met(conds, {E + "a"})


# ------------------------------------- her katman: açılır / açılmaz
# (şüpheli, gösterilenler, beklenen en yüksek katman). Saf fonksiyon düzeyi:
# burada eldelik kuralı yok, yalnız koşul mantığı sınanır.
CASES = [
    # --- nikolas 1: santral defteri
    ("nikolas", [], 0),
    ("nikolas", [E + "santral_defteri"], 1),
    ("nikolas", [E + "barmen_ifadesi"], 0),
    # --- nikolas 2: VEYA listesi → (a) rauf_merdiven ipucu, (b) üç kanıt birlikte
    ("nikolas", [C + "rauf_merdiven"], 2),
    ("nikolas", [E + "santral_defteri", E + "barmen_ifadesi", E + "banyo_izi"], 2),
    ("nikolas", [E + "santral_defteri", E + "barmen_ifadesi"], 1),  # (b) eksik: yalnız 1
    ("nikolas", [E + "barmen_ifadesi", E + "banyo_izi"], 0),
    # --- nikolas 3: rehin makbuzu VE (lup | sahte gerdanlık | vera_taslar_degismis)
    ("nikolas", [E + "rehin_makbuzu", E + "lup_ve_not"], 3),
    ("nikolas", [E + "rehin_makbuzu", E + "sahte_gerdanlik"], 3),
    ("nikolas", [E + "rehin_makbuzu", C + "vera_taslar_degismis"], 3),
    ("nikolas", [E + "rehin_makbuzu"], 0),
    ("nikolas", [E + "lup_ve_not", E + "sahte_gerdanlik"], 0),
    # --- vera
    ("vera", [E + "dantel_eldiven"], 1),
    ("vera", [E + "bronz_samdan"], 0),
    ("vera", [E + "sahte_gerdanlik"], 2),
    ("vera", [E + "lup_ve_not"], 0),
    # --- rauf
    ("rauf", [E + "yanik_senet"], 1),
    ("rauf", [E + "gumus_baston"], 0),
    # --- helene 1: konser programı
    ("helene", [E + "konser_programi"], 1),
    ("helene", [E + "whitmore_ifadesi"], 0),
    # --- helene 2: VEYA listesi → (a) kulis notu, (b) program + Whitmore ifadesi
    ("helene", [E + "whitmore_notu"], 2),
    ("helene", [E + "konser_programi", E + "whitmore_ifadesi"], 2),
    ("helene", [E + "santral_defteri", E + "whitmore_ifadesi"], 0),
]


@pytest.mark.parametrize("sid, shown, expected", CASES,
                         ids=[f"{s}-{'+'.join(r.split(':')[1] for r in sh) or 'hic'}" for s, sh, _ in CASES])
def test_layer_open_and_closed(case, sid, shown, expected):
    assert highest_unlocked_level(case.suspect_by_id(sid), shown) == expected


def test_layers_are_independent(case):
    # 3. katman, 1 ve 2'nin koşulları sağlanmadan açılabilir
    nik = case.suspect_by_id("nikolas")
    shown = [E + "rehin_makbuzu", E + "sahte_gerdanlik"]
    assert met_layers(nik, shown) == [3]
    assert highest_unlocked_level(nik, shown) == 3


def test_allowed_clues_follow_level(case):
    nik = case.suspect_by_id("nikolas")
    assert allowed_clues(nik, 0) == []
    assert allowed_clues(nik, 2) == ["nikolas_telefon", "nikolas_yukari_cikti"]
    rauf = case.suspect_by_id("rauf")
    assert allowed_clues(rauf, 0) == ["rauf_merdiven"]  # serbest bilgi her zaman izinli
    assert allowed_clues(rauf, 1) == ["rauf_merdiven", "rauf_sahne", "nikolas_kumar_borcu"]


# ------------------------------------------------ durum motoru: present
def test_present_returns_newly_unlocked_layers(state):
    assert state.present("nikolas", [E + "santral_defteri"]) == [1]
    assert state.suspects["nikolas"].unlocked_level == 1
    assert state.present("nikolas", [E + "santral_defteri"]) == []  # tekrar: yeni yok


def test_present_is_cumulative_across_turns(state):
    """Farklı turlarda gösterilen kanıtlar birleşir (nikolas 2, yol b)."""
    assert state.present("nikolas", [E + "santral_defteri"]) == [1]
    assert state.present("nikolas", [E + "barmen_ifadesi"]) == []
    assert state.present("nikolas", [E + "banyo_izi"]) == [2]
    assert state.suspects["nikolas"].shown == [E + "santral_defteri", E + "barmen_ifadesi", E + "banyo_izi"]


def test_evidence_shown_to_another_suspect_does_not_count(state):
    state.present("vera", [E + "santral_defteri"])
    assert state.suspects["nikolas"].unlocked_level == 0
    assert state.suspects["nikolas"].shown == []
    assert state.present("nikolas", [E + "barmen_ifadesi", E + "banyo_izi"]) == []


def test_unheld_evidence_cannot_be_presented(state):
    with pytest.raises(GameRuleError, match="elinde değil"):
        state.present("nikolas", [E + "rehin_makbuzu"])  # aranmadı
    with pytest.raises(GameRuleError, match="elinde değil"):
        state.present("nikolas", [C + "rauf_merdiven"])  # öğrenilmedi


def test_present_is_atomic_on_error(state):
    with pytest.raises(GameRuleError):
        state.present("nikolas", [E + "santral_defteri", E + "rehin_makbuzu"])
    assert state.suspects["nikolas"].shown == []  # geçerli olan da işlenmedi
    assert state.suspects["nikolas"].unlocked_level == 0


@pytest.mark.parametrize("bad", [E + "yok_boyle", "santral_defteri", "kanit:x", C + "uydurma"])
def test_unknown_or_malformed_ref_is_rejected(state, bad):
    with pytest.raises(GameRuleError):
        state.present("nikolas", [bad])


def test_unknown_suspect_is_rejected(state):
    with pytest.raises(GameRuleError):
        state.present("whitmore", [E + "santral_defteri"])


def test_filter_held_separates_llm_noise(state):
    held, rejected = state.filter_held(
        [E + "santral_defteri", E + "rehin_makbuzu", "çöp", C + "uydurma", E + "santral_defteri"])
    assert held == [E + "santral_defteri"]
    assert rejected == [E + "rehin_makbuzu", "çöp", C + "uydurma"]


def test_search_then_present_unlocks(state):
    assert state.search("oda_207") == ["rehin_makbuzu"]
    # Yalnız 3. katmanın koşulu sağlandı (bağımsız katmanlar); ama açık en
    # yüksek seviye 3 olduğu için NPC'ye 1–3 birlikte verilir.
    assert state.present("nikolas", [E + "rehin_makbuzu", E + "lup_ve_not"]) == [3]
    assert state.suspects["nikolas"].unlocked_level == 3
    assert state.allowed_clues("nikolas") == ["nikolas_telefon", "nikolas_yukari_cikti", "nikolas_itiraf"]


def test_learned_clue_can_unlock_another_suspect(state):
    # Rauf'un serbest bilgisi (konu sorulunca) → deftere → Nikolas'a gösterilir
    assert state.learn_clue("rauf_merdiven") is True
    assert state.present("nikolas", [C + "rauf_merdiven"]) == [2]


# ----------------------------------------------- arama ve ipucu kuralları
def test_search_rules(state):
    assert state.searches_left == 3
    state.search("oda_305")
    with pytest.raises(GameRuleError, match="zaten"):
        state.search("oda_305")
    state.search("kulis")
    state.search("oda_312")
    assert state.searches_left == 0
    with pytest.raises(GameRuleError, match="hakkınız"):
        state.search("camasirhane")
    with pytest.raises(GameRuleError, match="Bilinmeyen"):
        GameState.new(state.case).search("mutfak")


def test_locked_clue_cannot_be_learned(state):
    with pytest.raises(GameRuleError, match="kilitli"):
        state.learn_clue("nikolas_itiraf")
    state.present("nikolas", [E + "santral_defteri"])
    assert state.learn_clue("nikolas_telefon") is True
    assert state.learn_clue("nikolas_telefon") is False  # ikinci kez: yeni değil


def test_state_round_trips_through_json(case, state):
    state.search("oda_207")
    state.present("nikolas", [E + "santral_defteri"])
    state.learn_clue("nikolas_telefon")
    state.record("nikolas", "oyuncu", "Amcanız sizi aradı mı?", shown=[E + "santral_defteri"])
    restored = GameState.model_validate_json(state.model_dump_json()).bind(case)
    assert restored == state
    assert restored.present("nikolas", [E + "rehin_makbuzu", E + "lup_ve_not"]) == [3]


def test_invalid_variant_is_rejected(case):
    with pytest.raises(ValueError):
        GameState.new(case, prompt_variant="v99x")

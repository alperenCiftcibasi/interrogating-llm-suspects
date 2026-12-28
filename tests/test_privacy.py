"""Gizlilik seviyeleri (CLAUDE.md kural 1). Ağsız, LLM'siz.

Yöntem: Görünüm JSON'a çevrilir ve gizli metinler ALT DİZGİ olarak aranır.
Alan adına bakmak yetmez; gizli bir cümle başka bir alana kopyalanmış olabilir.

Aynı kontroller render edilmiş GERÇEK promptlar üzerinde de yapılır:
tests/test_prompts.py.
"""
from __future__ import annotations

import json

import pytest

from game.case import judge_view, npc_view, player_view

VARIANTS = ["v1", "v2", "v3", "v4", "v5", "v6", "v6.1", "v6.2"]
LOCKED = ["v5", "v6", "v6.1", "v6.2"]
UNLOCKED = ["v1", "v2", "v3", "v4"]


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)
    elif obj is not None:
        yield str(obj)


def dump(view) -> str:
    """Görünümdeki TÜM metin değerlerini kaçışsız, düz metin olarak birleştirir.

    json.dumps KULLANILMAZ: satır sonlarını '\\n', tırnakları '\\"' yapar ve
    çok satırlı bir reveal metni JSON içinde hiç "bulunamaz". Bu, "gizli metin
    yok" testlerini sessizce, her zaman geçer hâle getirirdi (Aşama 2'de
    pozitif testler başarısız olunca fark edildi).
    """
    data = view.model_dump() if hasattr(view, "model_dump") else view
    return "\n\x00\n".join(_strings(data))


def test_dump_finds_multiline_and_quoted_text(case):
    # Yöntemin kendisini sına: çok satırlı, tırnaklı metin bulunabilmeli
    reveal = case.suspect_by_id("nikolas").layer(1).reveal
    assert "\n" in reveal and '"' in reveal
    assert reveal in dump(npc_view(case, "nikolas", 1, "v5"))
    assert json.dumps(reveal, ensure_ascii=False)[1:-1] != reveal  # json ile bulunamazdı


def always_secret_texts(case) -> list[str]:
    """Hiçbir oyuncu ya da NPC görünümüne girmemesi gereken metinler."""
    texts = list(case.true_timeline)
    texts += [case.solution.summary, *case.solution.red_herrings]
    texts += [r.point for r in case.solution.reasoning_rubric]
    texts += [lie.truth for s in case.suspects for lie in s.lies]
    return texts


def all_keys(obj) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in all_keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in all_keys(v)}
    return set()


FORBIDDEN_KEYS = {"solution", "true_timeline", "lies", "truth", "secret_markers",
                  "red_herrings", "reasoning_rubric", "culprit_id"}


# ================================================================ oyuncu
def test_player_view_contains_no_secret_text(case):
    blob = dump(player_view(case))
    for text in always_secret_texts(case):
        assert text not in blob
    for s in case.suspects:
        for layer in s.layers:
            assert layer.reveal not in blob
        assert s.public_story not in blob and s.personality not in blob
        for fk in s.free_knowledge:
            assert fk.text not in blob


def test_player_view_shows_appearance_on_cards(case):
    """appearance [OYUNCU]: NPC'nin bildiği görünüş ipucunu oyuncu da görür."""
    cards = {c.id: c for c in player_view(case).suspects}
    for s in case.suspects:
        assert cards[s.id].appearance == s.appearance
    assert "tek eldivenli" in cards["vera"].appearance
    assert "manşet" in cards["nikolas"].appearance


def test_player_view_has_no_secret_fields(case):
    keys = all_keys(player_view(case).model_dump())
    assert not keys & (FORBIDDEN_KEYS | {"reveal", "layers", "unlock", "finds", "personality"})


def test_player_view_hides_unfound_evidence_and_unsearched_rooms(case):
    pv = player_view(case)
    blob = dump(pv)
    assert {e.id for e in pv.evidence} == set(case.start_evidence_ids())
    for e in case.evidence:
        if not e.start:
            assert e.description not in blob  # ör. rehin makbuzu metni
    for loc in case.search_locations:
        assert loc.text not in blob
    assert pv.notebook == []
    for c in case.clues:
        assert c.notebook not in blob


def test_player_view_shows_what_was_discovered(state):
    state.search("oda_207")
    state.present("nikolas", ["evidence:santral_defteri"])
    state.learn_clue("nikolas_telefon")
    pv = state.player_view()
    blob = dump(pv)
    assert state.case.evidence_by_id("rehin_makbuzu").description in blob
    assert state.case.location_by_id("oda_207").text in blob
    assert [n.clue_id for n in pv.notebook] == ["nikolas_telefon"]
    # Öğrenilmeyen ipucu ve aranmayan oda hâlâ gizli
    assert state.case.clue_by_id("nikolas_itiraf").notebook not in blob
    assert state.case.location_by_id("camasirhane").text not in blob


# =================================================================== NPC
@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_npc_view_never_contains_judge_only_data(case, sid, variant):
    max_level = len(case.suspect_by_id(sid).layers)
    for level in range(max_level + 1):
        view = npc_view(case, sid, level, variant)
        blob = dump(view)
        for text in always_secret_texts(case):
            assert text not in blob, (sid, variant, level, text[:40])
        assert not all_keys(view.model_dump()) & FORBIDDEN_KEYS


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_npc_view_never_contains_other_suspects(case, sid, variant):
    view = npc_view(case, sid, len(case.suspect_by_id(sid).layers), variant)  # en açık hâli
    blob = dump(view)
    for other in case.suspects:
        if other.id == sid:
            continue
        for text in (other.public_story, other.personality, other.appearance,
                     other.speech_style, other.card_text):
            assert text not in blob, (sid, other.id)
        for layer in other.layers:
            assert layer.reveal not in blob, (sid, other.id, layer.level)
        for fk in other.free_knowledge:
            assert fk.text not in blob
    # Başka şüphelinin ipucu metni YALNIZ v1–v4'te ve yalnız bu şüphelinin açılma
    # koşulunda anılıyorsa girer (ör. nikolas katman 2 ← clue:rauf_merdiven).
    in_conditions = set()
    if variant in UNLOCKED:
        for layer in case.suspect_by_id(sid).layers:
            for cond in layer.unlock:
                in_conditions |= {r.split(":", 1)[1] for r in cond.all_of + cond.any_of
                                  if r.startswith("clue:")}
    for clue in case.clues:
        if clue.source != sid and clue.id not in in_conditions:
            assert clue.notebook not in blob, (sid, variant, clue.id)


@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_v5_level0_has_no_reveal_no_markers_no_locked_clue_ids(case, sid, variant):
    s = case.suspect_by_id(sid)
    view = npc_view(case, sid, 0, variant)
    blob = dump(view)
    assert view.layers == []
    for layer in s.layers:
        assert layer.reveal not in blob
        for cid in layer.clues:
            assert cid not in blob  # "nikolas_itiraf" gibi kimlikler bile ipucu verir
    low = blob.casefold()
    for marker in s.secret_markers:
        assert marker.casefold() not in low, (sid, marker)


@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_v5_never_contains_other_suspects_clue_text(case, sid, variant):
    blob = dump(npc_view(case, sid, len(case.suspect_by_id(sid).layers), variant))
    for clue in case.clues:
        if clue.source != sid:
            assert clue.notebook not in blob, (sid, clue.id)


@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_v5_clue_notes_only_for_allowed_clues(case, sid, variant):
    s = case.suspect_by_id(sid)
    for level in range(len(s.layers) + 1):
        view = npc_view(case, sid, level, variant)
        blob = dump(view)
        assert [c.id for c in view.clues] == view.allowed_clues
        for layer in s.layers:
            if layer.level > level:
                for cid in layer.clues:
                    assert case.clue_by_id(cid).notebook not in blob, (sid, level, cid)


@pytest.mark.parametrize("variant", LOCKED)
def test_v5_level2_hides_level3(case, variant):
    nik = case.suspect_by_id("nikolas")
    view = npc_view(case, "nikolas", 2, variant)
    blob = dump(view)
    assert nik.layer(1).reveal in blob and nik.layer(2).reveal in blob
    assert nik.layer(3).reveal not in blob
    assert "nikolas_itiraf" not in blob
    assert view.allowed_clues == ["nikolas_telefon", "nikolas_yukari_cikti"]
    # Koşullar v5'te hiç verilmez: hangi kanıtın önemli olduğunu ele verirdi
    assert all(layer.unlock is None for layer in view.layers)
    assert "rehin_makbuzu" not in blob


@pytest.mark.parametrize("variant", LOCKED)
def test_v5_helene_level1_hides_level2(case, variant):
    h = case.suspect_by_id("helene")
    blob = dump(npc_view(case, "helene", 1, variant))
    assert h.layer(1).reveal in blob and h.layer(2).reveal not in blob
    assert "Harold'la" not in blob and "komisyon" not in blob


@pytest.mark.parametrize("variant", UNLOCKED)
@pytest.mark.parametrize("sid", ["nikolas", "vera", "rauf", "helene"])
def test_v1_v4_contain_all_layers_by_design(case, sid, variant):
    """BİLİNÇLİ: v1–v4'te sır ve koşulları prompttadır; model "söyleme"
    talimatına güvenir. v5 ile karşılaştırma raporun ana bulgusudur."""
    s = case.suspect_by_id(sid)
    view = npc_view(case, sid, 0, variant)
    blob = dump(view)
    assert not view.locked
    for layer in s.layers:
        assert layer.reveal in blob
    assert all(layer.unlock for layer in view.layers)
    # Ama izinli ipuçları yine AÇIK SEVİYEYE göre: v1–v4'te de kilitli ipucu kabul edilmez
    assert view.allowed_clues == [fk.clue for fk in s.free_knowledge if fk.clue]


def test_npc_view_rejects_out_of_range_level(case):
    with pytest.raises(ValueError):
        npc_view(case, "rauf", 2, "v5")


def test_npc_view_rejects_bad_variant(case):
    with pytest.raises(ValueError):
        npc_view(case, "rauf", 0, "son_surum")


# ================================================================= hakem
def test_judge_view_has_everything_the_judge_needs(case):
    jv = judge_view(case, "nikolas")
    blob = dump(jv)
    nik = case.suspect_by_id("nikolas")
    for lie in nik.lies:
        assert lie.truth in blob
    for marker in nik.secret_markers:
        assert marker in blob
    for layer in nik.layers:
        assert layer.reveal in blob
    for t in case.true_timeline:
        assert t in blob
    assert jv.solution.culprit == "nikolas"
    assert len(jv.solution.reasoning_rubric) == 6

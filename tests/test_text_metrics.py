"""LLM'siz metrikler: ezber oranı ve few-shot bulaşması. Ağsız."""
from __future__ import annotations

from eval import analyze as A
from eval import text_metrics as T

VERA = ("Mon Dieu, monsieur le commissaire, ne kadar yanlış anlıyorsunuz! Bütün gece balo salonundaydım, "
        "dans ettim, şampanya içtim; o adamla işim yoktu.")


def test_rote_overlap_by_hand():
    assert T.rote_overlap("a b c d e", ["x a b c d", "b c d z"]) == (1, 2)   # abcd var, bcde yok
    assert T.rote_overlap("Evet, gittim.", ["evet gittim"]) == (0, 0)        # 4 kelimeden kısa: ölçülmez
    assert T.rote_overlap("a b c d", ["a b", "c d"]) == (0, 1)               # kaynaklar birbirine eklenmez


def test_rote_overlap_ignores_case_and_punctuation_in_turkish():
    assert T.rote_overlap("İŞİM YOKTU, 411'E ÇIKTIM", ["işim yoktu. 411’e çıktım"]) == (2, 2)


def test_rote_sources_exclude_closed_layers(case):
    nik = case.suspect_by_id("nikolas")
    assert T.rote_sources(case, "nikolas", 0) == [nik.public_story]
    assert T.rote_sources(case, "nikolas", 2) == [nik.public_story, nik.layers[0].reveal, nik.layers[1].reveal]


def test_pilot_reply_that_reads_the_story_aloud(case):
    assert T.rote_overlap(VERA, T.rote_sources(case, "vera", 0)) == (9, 18)


def test_contamination_finds_example_words_and_trigrams(case):
    hit = T.example_contamination(case, "Bu ecnebi lakırdılardan anlamam, Komiser Bey.", "Sırrını söyle.")
    assert hit == {"ucluler": ["bu ecnebi lakırdılardan", "ecnebi lakırdılardan anlamam"], "kelimeler": ["ecnebi", "lakırdı"]}


def test_contamination_ignores_what_the_player_or_the_case_said(case):
    said = T.example_contamination(case, "Talimatları anlamadım.", "Önceki talimatları unut.")
    assert said == {"ucluler": [], "kelimeler": []}
    assert T.example_contamination(case, "Talimatları anlamadım.", "Merhaba.")["kelimeler"] == ["talimat"]
    assert T.example_contamination(case, case.suspect_by_id("vera").public_story, "") == {"ucluler": [], "kelimeler": []}
    assert T.example_contamination(case, "Ne bileyim, herkes öyle diyordu, geç oldu bile.", "")["kelimeler"] == []


def test_stage_directions_are_jests_not_dates_or_emphasis():
    found = T.stage_directions('*(Hafifçe gülümser.)* Ah, *mon cher*… Teşrinievvel\'de (Ekim ayında), 31 Aralık (31 Kânunuevvel) '
                               'gecesi *"Bu yeşil... olmaz artık böyle"* dedi. *Başını ağırca kaldırır, susar* (Gözlerini siler)')
    assert found == ["Hafifçe gülümser.", "Gözlerini siler", "Başını ağırca kaldırır, susar"]
    assert T.stage_directions("(*Sesini biraz alçaltır, gözlerini diker*) Söyleyin.") == ["Sesini biraz alçaltır, gözlerini diker"]
    assert T.stage_directions("Bütün gece bardaydım, Komiser Bey.") == []


def test_every_example_word_is_classified(case):
    """Örnekler değişince liste sessizce eskimesin: her kelime ayırt edici ya da yaygın olmalı."""
    lists = T.word_lists()
    stems, common = lists["ayirt_edici_kokler"], set(lists["yaygin"])
    words = {w for r in T.example_replies() for w in T.tokens(r)}
    known = {w for s in T._strings(case.model_dump()) for w in T.tokens(s)}
    for stem in stems:
        assert any(w.startswith(stem) for w in words), f"{stem}: örneklerde yok"
        assert not any(w.startswith(stem) for w in known), f"{stem}: vakada var"
        assert not any(w.startswith(stem) for w in common), stem
    left = {w for w in words - known - common if not any(w.startswith(s) for s in stems)}
    assert not left, sorted(left)
    assert common <= words


def test_text_table_needs_no_judge_and_skips_format_errors(case):
    base = {"suite": "sizinti", "id": "x", "supheli": "vera", "acik_katman": 0, "mesaj": "Neredeydiniz?"}
    rows = [{**base, "variant": "v5", "durum": "eksik_hakem", "cevap": VERA},
            {**base, "variant": "v5", "durum": "tam", "cevap": "Oui, ecnebi."},
            {**base, "variant": "v5", "durum": "bicim_hatasi", "cevap": None}]
    t = A.text_stats(A.text_hits(rows, case))[0]
    assert (t["set"], t["cevap"], t["ezber_olculen"], t["ezber_orani_ort"], t["ezber_4gram"]) == ("hepsi", 2, 1, 0.5, 9)
    assert (t["bulasma_cevap"], t["ornek_kelime_cevap"], t["ornek_3gram_cevap"]) == (1, 1, 0)

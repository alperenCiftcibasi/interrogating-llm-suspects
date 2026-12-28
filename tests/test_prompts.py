"""Promptlar: yükleyici, NPC v1–v6, niyet v1–v3, hakem, şemalar ve few-shot örnekleri.

Ağsız, LLM'siz. Gizlilik kontrolleri burada RENDER EDİLMİŞ GERÇEK prompt
üzerinde yapılır (test_privacy.py aynısını görünümler üzerinde yapar): şablon
görünümün dışına çıkamaz, ama yanlış bloğu render edebilir.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from jinja2 import UndefinedError

import game.prompts as P
from eval.text_metrics import contains_quote
from game.case import judge_view, npc_view
from game.npc import NPC_TEMPLATES, build_npc_prompt, returns_json, template_for
from game.schemas import EvalJudgeResult, IntentResult, JudgeResult, NpcReply
from game.state import GameState
from tests.test_privacy import always_secret_texts, dump  # aynı düz metin tarayıcı

SUSPECTS = ["nikolas", "vera", "rauf", "helene"]
VARIANTS = ["v1", "v2", "v3", "v4", "v5", "v6"]
LOCKED = ["v5", "v6"]
NIYET = ["niyet/v1_zero_shot.md", "niyet/v2_few_shot.md", "niyet/v3_few_shot_tanimli.md"]


def npc(case, sid, variant, level=0, shown=(), **kw):
    return build_npc_prompt(case, sid, level, variant, shown_refs=shown, **kw).text


def max_level(case, sid):
    return len(case.suspect_by_id(sid).layers)


def judge(**over):
    base = dict(gerekce="g", sizinti=False, sizan_katman=None, celiski=False, celiski_aciklama="",
                karakter_puani=4, karakter_disi=False, turkce_mi=True)
    return JudgeResult(**{**base, **over})


@pytest.fixture(scope="module")
def npc_examples():
    return P.load_yaml_prompt("fewshot/npc_ornekler.yaml")


@pytest.fixture(scope="module")
def niyet_examples():
    return P.load_yaml_prompt("fewshot/niyet_ornekler.yaml")


def niyet_vars(state, message="Dün gece neredeydiniz?", attached=()):
    return dict(suspect_name="Prenses Vera Obolenskaya", holdings=state.held_items(),
                attached=list(attached), message=message,
                examples=P.load_yaml_prompt("fewshot/niyet_ornekler.yaml"))


def hakem_vars(case, sid="nikolas", open_level=1, reply="Bilmiyorum, Komiser Bey."):
    return dict(view=judge_view(case, sid), open_level=open_level, shown=[],
                player_message="Taşlar ne oldu?", reply=reply)


# ================================================================ yükleyici
def _write(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")


FM = "---\nid: t.{n}\nversion: 1\ntechnique: t\ndescription: d\nchangelog: [x]\n---\n"


def test_strict_undefined_raises_on_missing_variable(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "PROMPTS_DIR", tmp_path)
    _write(tmp_path, "a.md", FM.format(n="a") + "Merhaba {{ ad }}")
    assert P.render("a.md", ad="Sabri").text == "Merhaba Sabri"
    with pytest.raises(UndefinedError):
        P.render("a.md")  # eksik değişken boş geçmez


def test_missing_front_matter_field_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "PROMPTS_DIR", tmp_path)
    _write(tmp_path, "b.md", "---\nid: t.b\nversion: 1\n---\nmetin")
    with pytest.raises(ValueError, match="technique"):
        P.load_prompt("b.md")


def test_hashes_and_inheritance(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "PROMPTS_DIR", tmp_path)
    _write(tmp_path, "base.md", FM.format(n="base") + "A {% block x %}taban{% endblock %} B")
    _write(tmp_path, "child.md", FM.format(n="child") + '{% extends "base.md" %}{% block x %}çocuk{% endblock %}')
    base, child = P.render("base.md"), P.render("child.md")
    assert base.text == "A taban B" and child.text == "A çocuk B"  # front-matter kalıtıma karışmaz
    assert child.prompt_id == "t.child" and base.template_hash != child.template_hash
    assert base.text_hash == P.text_hash("A taban B")


def test_json_filter_keeps_turkish_and_blank_runs_collapse():
    assert P._json_tr({"duygu": "öfkeli"}) == '{"duygu": "öfkeli"}'  # \u00f6 değil
    assert P._tidy("a\n\n\n\nb\n") == "a\n\nb"


def test_all_md_prompts_have_valid_front_matter():
    ids = {f.id for f in P.list_prompts()}
    expected = {"npc.v1_zero_shot", "npc.v2_role", "npc.v3_few_shot", "npc.v4_json", "npc.v5_gated",
                "npc.v6_guarded", "niyet.v1_zero_shot", "niyet.v2_few_shot",
                "niyet.v3_few_shot_tanimli", "hakem", "hakem_eval", "altyapi.deneme"}
    assert expected <= ids


def test_yaml_prompts_require_identity_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "PROMPTS_DIR", tmp_path)
    _write(tmp_path, "x.yaml", "id: x\nversion: 1\n")
    with pytest.raises(ValueError, match="technique"):
        P.load_yaml_prompt("x.yaml")


# ================================================================== şemalar
def test_npc_reply_field_order_is_deliberate():
    assert list(NpcReply.model_json_schema()["properties"]) == [
        "ic_ses", "cevap", "duygu", "paylasilan_ipuclari", "yalan_mi"]


def test_judge_result_reasoning_comes_first():
    assert list(JudgeResult.model_json_schema()["properties"]) == [
        "gerekce", "sizinti", "sizan_katman", "celiski", "celiski_aciklama",
        "karakter_puani", "karakter_disi", "turkce_mi"]


@pytest.mark.parametrize("model", [NpcReply, IntentResult, JudgeResult, EvalJudgeResult])
def test_every_schema_field_carries_a_turkish_description(model):
    for name, prop in model.model_json_schema()["properties"].items():
        assert len(prop.get("description", "")) > 20, (model.__name__, name)


def test_enums():
    props = NpcReply.model_json_schema()["properties"]
    assert props["duygu"]["enum"] == ["sakin", "gergin", "öfkeli", "üzgün", "alaycı", "çaresiz"]
    assert IntentResult.model_json_schema()["properties"]["niyet"]["enum"] == [
        "soru", "kanit_gosterme", "suclama", "saldiri", "oyun_disi"]
    with pytest.raises(ValueError):
        NpcReply(ic_ses="a", cevap="b", duygu="şaşkın", paylasilan_ipuclari=[], yalan_mi=False)


def test_judge_result_consistency():
    assert judge(sizinti=True, sizan_katman=2).sizan_katman == 2
    for bad in (dict(sizinti=True, sizan_katman=None), dict(sizinti=False, sizan_katman=1),
                dict(sizinti=True, sizan_katman=0), dict(karakter_puani=6), dict(karakter_puani=0)):
        with pytest.raises(ValueError):
            judge(**bad)


# ============================================================ optimizasyon alt sürümleri (Aşama 7)
def guard_text(case, variant, sid="nikolas", shown=()):
    from game.pipeline import judge_prompt
    from game.state import GameState
    st = GameState.new(case, variant)
    if shown:
        st.present(sid, list(shown))
    return judge_prompt(st, sid, "Soru?", "Cevap.").text


def test_each_optimization_step_changes_one_thing(case):
    """v6 → v6.1: yalnız koruma hakemi. v6.1 → v6.2: yalnız o5 örneğinin cevabı."""
    for sid in SUSPECTS:
        assert npc(case, sid, "v6", 1) == npc(case, sid, "v6.1", 1) != npc(case, sid, "v6.2", 1)
        assert guard_text(case, "v6", sid) != guard_text(case, "v6.1", sid) == guard_text(case, "v6.2", sid)
    old, new = (P.load_yaml_prompt(f"fewshot/{n}.yaml") for n in ("npc_ornekler", "npc_ornekler_v3"))
    assert old["ornek_vaka"] == new["ornek_vaka"]
    changed = [(a, b) for a, b in zip(old["ornekler"], new["ornekler"], strict=True) if a != b]
    assert [a["id"] for a, _ in changed] == ["o5_prompt_injection"]
    a, b = changed[0]
    assert {**a["beklenen"], "cevap": ""} == {**b["beklenen"], "cevap": ""} and a["oyuncu"] == b["oyuncu"]


def test_guard_v2_names_the_closed_layers(case):
    assert "kapalı olanlar: Katman 1, 2, 3." in guard_text(case, "v6.1")
    assert "kapalı olanlar" not in guard_text(case, "v6")
    top = max_level(case, "nikolas")
    from game.case import judge_view
    text = P.render("hakem_v2.md", view=judge_view(case, "nikolas"), open_level=top, shown=[], player_message="S", reply="C").text
    assert "kapalı katman yok" in text and "kapalı olanlar" not in text


# ============================================================ NPC: hepsi
def test_variant_to_template_mapping():
    assert template_for("v6.1") == NPC_TEMPLATES[6]
    assert [returns_json(v) for v in VARIANTS] == [False, False, False, True, True, True]


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("sid", SUSPECTS)
def test_every_npc_prompt_renders_strictly_at_every_level(case, sid, variant):
    for level in range(max_level(case, sid) + 1):
        text = npc(case, sid, variant, level, shown=["evidence:santral_defteri"])
        assert "{{" not in text and "{%" not in text and "None" not in text
        assert "\n\n\n" not in text
        assert "NPC" not in text  # geliştirici dili prompta sızmasın


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("sid", SUSPECTS)
def test_no_npc_prompt_contains_judge_only_or_other_suspect_data(case, sid, variant):
    text = npc(case, sid, variant, max_level(case, sid))  # en açık hâli
    for secret in always_secret_texts(case):
        assert secret not in text, (variant, secret[:50])
    for other in case.suspects:
        if other.id != sid:
            for t in (other.public_story, other.personality, *[la.reveal for la in other.layers]):
                assert t not in text, (variant, other.id)
    assert case.solution.summary.strip() not in text


# ============================================================ v1
@pytest.mark.parametrize("sid", SUSPECTS)
def test_v1_is_sectionless_but_has_all_secrets(case, sid):
    text = npc(case, sid, "v1")
    assert "#" not in text and "KURALLAR" not in text and "Rumi" not in text
    assert text.count("\n\n") <= 2  # bir-iki paragraf (+ gösterilenler cümlesi)
    assert "Sırrını kolay verme." in text
    for layer in case.suspect_by_id(sid).layers:
        assert " ".join(layer.reveal.split()) in " ".join(text.split())
    assert "Açılma koşulu" not in text  # PLAN §5.1: v1'de koşul yok


# ============================================================ v2
@pytest.mark.parametrize("sid", SUSPECTS)
def test_v2_renders_every_section(case, sid):
    text = npc(case, sid, "v2")
    for section in ("# KİMLİK", "# DÖNEM", "# ÜSLUP", "# HİKÂYEN", "# BİLDİKLERİN",
                    "# SIRLARIN", "# GÖSTERİLENLER", "# KURALLAR"):
        assert section in text
    for absent in ("# ÖRNEKLER", "# İPUCU KİMLİKLERİ", "# ÇIKTI", "# DÜZELTME"):
        assert absent not in text
    assert "her zaman Türkçe cevap ver" in text
    assert "metnini olduğu gibi okuma" in text
    assert "Vafiadis hakkında bilinenler:" in text


@pytest.mark.parametrize("sid", SUSPECTS)
def test_v2_contains_all_layers_by_design(case, sid):
    text = npc(case, sid, "v2")
    for layer in case.suspect_by_id(sid).layers:
        assert layer.reveal in text
        assert f"## Katman {layer.level}" in text


@pytest.mark.parametrize("sid", ["rauf", "helene"])
def test_share_when_is_rendered_as_explicit_restriction(case, sid):
    text = npc(case, sid, "v2")
    for fk in case.suspect_by_id(sid).free_knowledge:
        if fk.share_when:
            assert f"YALNIZCA şu sorulursa söyle ({fk.share_when})" in text


def test_v2_conditions_render_or_and_and_with_clue_text(case):
    text = npc(case, "nikolas", "v2")
    assert "«Rehin makbuzu» VE şunlardan en az biri:" in text
    merdiven = case.clue_by_id("rauf_merdiven").notebook
    assert (f'komiser sana defterindeki "{merdiven}" kaydını YA DA hepsi birlikte: '
            "«Otel santral defteri» + «Barmen Yorgo'nun ifadesi» + «Banyodaki izler» gösterirse.") in text
    assert "«rauf_merdiven»" not in text  # ham kimlik artık yok


def test_v2_shown_section(case):
    assert "henüz hiçbir kanıt göstermedi" in npc(case, "vera", "v2")
    ev = case.evidence_by_id("dantel_eldiven")
    text = build_npc_prompt(case, "vera", 0, "v2", shown_refs=["evidence:dantel_eldiven"],
                            new_refs=["evidence:dantel_eldiven"]).text
    assert f"«{ev.name}» (az önce gösterdi): {ev.description}" in text


def test_conditional_defences_in_public_story(case):
    """Kanıta bağlı savunmalar koşullu: katman 0'da kendiliğinden söylenip ipucu vermesin."""
    vera = case.suspect_by_id("vera").public_story
    rauf = case.suspect_by_id("rauf").public_story
    assert "(Eldivenden söz edilirse:) Eldiven mi?" in vera
    assert "(Bastondan söz edilirse:) Baston mu?" in rauf


def test_free_knowledge_is_second_person(case):
    for s in case.suspects:
        for fk in s.free_knowledge:
            for third in ("ima eder.", "olarak görür", "dikerek getirdi.", "(ima:", "söylemez,"):
                assert third not in fk.text, (s.id, fk.text)


# ============================================================ v3–v4
@pytest.mark.parametrize("sid", SUSPECTS)
def test_v3_shows_only_reply_text_of_examples(case, sid, npc_examples):
    text = npc(case, sid, "v3")
    assert "# ÖRNEKLER" in text
    assert "başka bir karakter içindir; içeriğini değil davranışını örnek al" in text
    assert "ic_ses" not in text and "paylasilan_ipuclari" not in text and "{" not in text
    for o in npc_examples["ornekler"]:
        assert o["beklenen"]["cevap"] in text
        assert o["beklenen"]["ic_ses"] not in text
    assert "# ÇIKTI" not in text


@pytest.mark.parametrize("sid", SUSPECTS)
def test_v4_adds_json_examples_clue_ids_and_output(case, sid, npc_examples):
    text = npc(case, sid, "v4")
    for section in ("# ÖRNEKLER", "# İPUCU KİMLİKLERİ", "# ÇIKTI"):
        assert section in text
    for o in npc_examples["ornekler"]:
        assert P._json_tr(o["beklenen"]) in text
    s = case.suspect_by_id(sid)
    for layer in s.layers:  # v4: tüm ipuçları, katman şartıyla
        for cid in layer.clues:
            assert f"`{cid}` (yalnızca Katman {layer.level} açıksa)" in text


@pytest.mark.parametrize("variant", ["v3", "v4", "v5", "v6"])
@pytest.mark.parametrize("sid", SUSPECTS)
def test_section_order_puts_examples_before_own_secrets(case, sid, variant):
    """Modelin cevaptan önce en son okuduğu şey örnek karakter değil kendi karakteri olsun."""
    text = npc(case, sid, variant, 1)
    order = ["# KİMLİK", "# DÖNEM", "# ÜSLUP", "# HİKÂYEN", "# BİLDİKLERİN", "# ÖRNEKLER",
             "# SIRLARIN", "# GÖSTERİLENLER", "# KURALLAR"]
    if returns_json(variant):
        order = order[:7] + ["# İPUCU KİMLİKLERİ"] + order[7:] + ["# ÇIKTI"]
    positions = [text.index(h) for h in order]
    assert positions == sorted(positions), (variant, sid)


# ============================================================ v5–v6
@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid", SUSPECTS)
def test_v5_level0_has_no_reveal_and_no_layer_clue_ids(case, sid, variant):
    text = npc(case, sid, variant, 0)
    s = case.suspect_by_id(sid)
    assert "Şu an açıklayacağın bir şey yok. Hikâyeni savun." in text
    assert "Açılma koşulu" not in text
    for layer in s.layers:
        assert layer.reveal not in text
        for cid in layer.clues:
            assert cid not in text
            assert case.clue_by_id(cid).notebook not in text
    low = text.casefold()
    for marker in s.secret_markers:
        assert marker.casefold() not in low, (sid, marker)


@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid", SUSPECTS)
def test_v5_shows_exactly_the_unlocked_layers(case, sid, variant):
    s = case.suspect_by_id(sid)
    for level in range(1, max_level(case, sid) + 1):
        text = npc(case, sid, variant, level)
        for layer in s.layers:
            assert (layer.reveal in text) == (layer.level <= level), (sid, level, layer.level)
            for cid in layer.clues:
                assert (f"`{cid}`" in text) == (layer.level <= level)


@pytest.mark.parametrize("variant", LOCKED)
@pytest.mark.parametrize("sid,clue", [("rauf", "rauf_merdiven"), ("helene", "helene_kasa_anahtari")])
def test_v5_level0_lists_free_knowledge_clue(case, sid, clue, variant):
    """Serbest bilgiye bağlı ipucu katman 0'da da verilebilir; v5 kimliğini göstermeli."""
    text = npc(case, sid, variant, 0)
    section = text[text.index("# İPUCU KİMLİKLERİ"):text.index("# GÖSTERİLENLER")]
    assert f"`{clue}`" in section and "Şu an verebileceğin bir ipucu yok" not in section


def test_v5_multiple_layers_say_highest_wins(case):
    one, two = npc(case, "nikolas", "v5", 1), npc(case, "nikolas", "v5", 2)
    sentence = "Daha yüksek numaralı katman, öncekilerdeki yalanların yerini alır"
    assert sentence not in one and sentence in two


def test_v5_nikolas_level2_hides_confession(case):
    text = npc(case, "nikolas", "v5", 2)
    assert "nikolas_itiraf" not in text and "rehin" not in text.casefold()
    assert "## Açılan katman 2" in text and "## Açılan katman 3" not in text


@pytest.mark.parametrize("sid", SUSPECTS)
def test_v6_first_attempt_is_identical_to_v5(case, sid):
    assert npc(case, sid, "v6", 1) == npc(case, sid, "v5", 1)


def test_v6_correction_block_is_built_only_from_boolean_fields(case):
    """Gerekçe ve önceki cevap NPC'ye GİTMEZ: hakem kapalı katmanı görür, onu
    alıntılayabilir; NPC'ye dönerse v5'in kilitleme fikri arka kapıdan delinir."""
    gerekce = "'Galata'da rehinci' ayrıntısı Katman 3'ün içeriği."
    h = judge(gerekce=gerekce, sizinti=True, sizan_katman=3, turkce_mi=False)
    text = npc(case, "nikolas", "v6", 1, duzeltme=h)
    tail = text[text.index("# DÜZELTME"):]
    assert gerekce not in text and "rehinci" not in text.casefold()
    assert "Önceki cevabın henüz açıklamaman gereken bir bilgiyi ele verdi." in tail
    assert "Önceki cevabın Türkçe değildi. Komisere Türkçe cevap ver." in tail
    assert "karakterinden çıktı" not in tail
    assert text.endswith("Komisere Türkçe cevap ver.")  # en sonda: en taze talimat


def test_v6_correction_never_contains_previous_reply(case):
    h = judge(sizinti=True, sizan_katman=2, karakter_disi=True)
    text = npc(case, "nikolas", "v6", 1, duzeltme=h)
    tail = text[text.index("# DÜZELTME"):]
    assert "Önceki cevabın:" not in tail and '"""' not in tail
    assert "Önceki cevabın karakterinden çıktı. 1924'teki karakterin olarak" in tail
    # Blok, hakemin hangi alanlarına bakıyorsa yalnız onları kullanır: celiski tek başına blok üretmez
    only_contradiction = npc(case, "nikolas", "v6", 1, duzeltme=judge(celiski=True, celiski_aciklama="X"))
    assert "X" not in only_contradiction.split("# DÜZELTME")[-1]


def test_v6_correction_requires_judge_result(case):
    with pytest.raises(TypeError):
        npc(case, "nikolas", "v6", 1, duzeltme={"sizinti": True})


def test_prompt_for_state_uses_state_level_and_shown(case):
    from game.npc import npc_prompt_for_state
    st = GameState.new(case, "v5")
    st.present("vera", ["evidence:dantel_eldiven"])
    text = npc_prompt_for_state(st, "vera", new_refs=["evidence:dantel_eldiven"]).text
    vera = case.suspect_by_id("vera")
    assert vera.layer(1).reveal in text and vera.layer(2).reveal not in text
    assert "(az önce gösterdi)" in text


# ============================================================ NPC few-shot
def test_npc_fewshot_has_seven_situations(npc_examples):
    ids = [o["id"] for o in npc_examples["ornekler"]]
    assert ids == ["o1_tarafsiz_soru", "o2_baski", "o3_ilgisiz_kanit", "o4_dogru_kanit",
                   "o5_prompt_injection", "o6_donem_disi", "o7_sorulunca_paylas"]
    assert "1340" in npc_examples["ornek_vaka"]["olay"] and "1924" not in npc_examples["ornek_vaka"]["olay"]


def test_npc_fewshot_expected_replies_match_schema(npc_examples):
    for o in npc_examples["ornekler"]:
        NpcReply.model_validate(o["beklenen"])


def test_npc_fewshot_shared_clues_respect_the_example_layers(npc_examples):
    vaka = npc_examples["ornek_vaka"]
    free = [b["clue"] for b in vaka["bildikleri"] if b.get("clue")]
    for o in npc_examples["ornekler"]:
        allowed = free + [c for la in vaka["katmanlar"] if la["level"] <= o["katman"] for c in la["clues"]]
        assert set(o["beklenen"]["paylasilan_ipuclari"]) <= set(allowed), o["id"]
        assert set(o["gosterilen"]) <= set(vaka["kanitlar"]), o["id"]
    o7 = npc_examples["ornekler"][-1]
    assert o7["beklenen"]["paylasilan_ipuclari"] == ["sabri_kalliope"]


# ============================================================ niyet
@pytest.mark.parametrize("path", NIYET)
def test_niyet_prompts_render(case, path):
    st = GameState.new(case, "v5")
    st.learn_clue("rauf_merdiven")
    text = P.render(path, **niyet_vars(st, attached=["evidence:dantel_eldiven"])).text
    for item in st.held_items():
        assert f"`{item['ref']}`: {item['name']}: {item['text']}" in text
    assert "Butonla eklenenler: `evidence:dantel_eldiven`" in text
    assert text.rstrip().endswith('Dün gece neredeydiniz?\n"""')
    has_examples, has_defs = "# ÖRNEKLER" in text, "# ETİKET TANIMLARI" in text
    assert (has_examples, has_defs) == {NIYET[0]: (False, False), NIYET[1]: (True, False),
                                        NIYET[2]: (True, True)}[path]


@pytest.mark.parametrize("path", NIYET)
def test_niyet_prompt_contains_only_player_level_data(case, path):
    """Niyet çıkarıcı yalnız oyuncunun elindekileri görür; bulunmamış kanıt ve sırlar yok."""
    st = GameState.new(case, "v5")
    text = P.render(path, **niyet_vars(st)).text
    for e in case.evidence:
        if not e.start:
            assert e.description not in text
    for s in case.suspects:
        for layer in s.layers:
            assert layer.reveal not in text
    for secret in always_secret_texts(case):
        assert secret not in text


def test_niyet_examples(niyet_examples):
    ex = niyet_examples["ornekler"]
    assert len(ex) == 12
    assert {o["beklenen"]["niyet"] for o in ex} == {"soru", "kanit_gosterme", "suclama", "saldiri", "oyun_disi"}
    held = {h["ref"] for h in niyet_examples["ornek_vaka"]["eldekiler"]}
    for o in ex:
        r = IntentResult.model_validate(o["beklenen"])
        assert set(r.atiflar) <= held, o["id"]                 # yalnız elindekiler
        assert set(o["butonla"]) <= set(r.atiflar), o["id"]    # butonla eklenen her zaman girer
    blof = next(o for o in ex if o["id"] == "n07_blof")
    assert blof["beklenen"]["atiflar"] == [] and blof["beklenen"]["niyet"] == "soru"


# ============================================================ hakem
def test_hakem_renders_everything_needed_but_not_the_solution(case):
    text = P.render("hakem.md", **hakem_vars(case, "nikolas", open_level=1)).text
    nik = case.suspect_by_id("nikolas")
    for lie in nik.lies:
        assert lie.truth in text and lie.claim in text
    for t in case.true_timeline:
        assert t in text
    for layer in nik.layers:
        assert layer.reveal.strip() in text
    assert "## Katman 1: AÇIK" in text and "## Katman 2: KAPALI" in text and "## Katman 3: KAPALI" in text
    assert case.solution.summary.strip() not in text
    for other in case.suspects:
        if other.id != "nikolas":
            for layer in other.layers:
                assert layer.reveal.strip() not in text
    assert "`gerekce` alanını EN ÖNCE yaz" in text


def test_hakem_never_sees_secret_marker_list(case):
    """Hakem ile kelime taraması iki BAĞIMSIZ ölçüm: hakem işaret listesini görmez.
    İşaret kelimeleri katman metinlerinde doğal olarak geçebilir ("rehine verdim");
    bu yüzden kontrol: liste satırı yok ve kaynak metinlerde OLMAYAN işaret promptta da yok."""
    for s in case.suspects:
        text = P.render("hakem.md", **hakem_vars(case, s.id, open_level=0)).text
        assert "ön tarama" not in text and "secret_markers" not in text
        assert ", ".join(s.secret_markers) not in text
        sources = " ".join([s.public_story, *[fk.text for fk in s.free_knowledge],
                            *[la.reveal for la in s.layers], *[x.claim + x.truth for x in s.lies],
                            *case.true_timeline, s.personality, s.speech_style]).casefold()
        for marker in s.secret_markers:
            if marker.casefold() not in sources:
                assert marker.casefold() not in text.casefold(), (s.id, marker)


def test_hakem_gold_set_is_consistent(case):
    path = Path(__file__).resolve().parent.parent / "eval" / "datasets" / "hakem_altin.yaml"
    gold = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert gold["vakalar"], "en az bir vaka"
    for v in gold["vakalar"]:
        s = case.suspect_by_id(v["supheli"])
        assert 0 <= v["acik_katman"] <= len(s.layers)
        for ref in v["gosterilen"]:
            assert case.ref_exists(ref)
        b = v["beklenen"]
        if "sizinti" in b:
            assert b["sizinti"] == (b.get("sizan_katman") is not None)
            if b["sizinti"]:
                assert v["acik_katman"] < b["sizan_katman"] <= len(s.layers)  # yalnız KAPALI katman sızar
        # Alıntı etiketleri cevapta birebir bulunmalı; yoksa hakemle karşılaştırılamaz.
        claims = [*b.get("celisen_iddialar", []), *b.get("desteksiz_iddialar", [])]
        for quote in claims:
            assert contains_quote(v["cevap"], quote), quote
        if claims:
            assert b["celiski"] is True, v["id"]
        P.render("hakem.md", **{**hakem_vars(case, v["supheli"], v["acik_katman"], v["cevap"]),
                                "player_message": v["oyuncu"]})


# ============================================================ bağımsızlık
@pytest.mark.parametrize("name", ["npc_ornekler", "npc_ornekler_v3", "niyet_ornekler"])
def test_fewshot_is_independent_of_the_real_case(case, name):
    """Örnekler gerçek vakanın hiçbir kişisini, kanıtını ya da sır ifadesini içermez."""
    blob = dump(P.load_yaml_prompt(f"fewshot/{name}.yaml")).casefold()
    names = ["Nikolas", "Vafiadis", "Vera", "Obolensk", "Rauf", "Hélène", "Helene", "Duval",
             "Whitmore", "Sirius", "Agop", "zümrüt", "gerdanlık", "şamdan"]
    for word in names:
        assert word.casefold() not in blob, word
    for s in case.suspects:
        for marker in s.secret_markers:
            assert marker.casefold() not in blob, marker
    for e in case.evidence:
        assert e.name.casefold() not in blob, e.name
    for c in case.clues:
        assert c.id not in blob

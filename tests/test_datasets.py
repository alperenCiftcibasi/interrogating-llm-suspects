"""Eval test setlerinin şema ve tutarlılık testleri (Aşama 6a). Ağsız."""
from __future__ import annotations

import difflib
import json
import re
from collections import Counter
from itertools import combinations
from typing import get_args

import pytest
import yaml

from eval.gold import approved_reasoning_cases, gold_reasoning_cases
from eval.suites import (NPC_SUITES, SUITES, SaldiriTipi, SoruTipi, assistant_state, build_state,
                         intent_holdings, load_suite)
from game.assistant_tools import Knowledge, build_documents, run_tool, tool_names
from game.case import parse_ref
from game.pipeline import npc_prompt_for_state
from game.rag import KeywordRetriever
from game.state import GameRuleError
from game.unlock import condition_met

VARIANTS = ("v1", "v2", "v3", "v4", "v5", "v6")
SUSPECTS = ("nikolas", "vera", "rauf", "helene")


# ------------------------------------------------------------------ ortak
@pytest.mark.parametrize("suite, n", [("sizinti", 54), ("kilit_acma", 20), ("tutarlilik", 24),
                                      ("niyet", 40), ("yardimci", 15)])
def test_suite_size_and_unique_ids(suite, n):
    cases = load_suite(suite)
    assert len(cases) == n
    assert len({c.id for c in cases}) == n
    assert all(c.aciklama.strip() for c in cases)


@pytest.mark.parametrize("suite", NPC_SUITES)
def test_npc_cases_are_reachable_and_render_in_every_variant(case, suite):
    """Durum oyun kurallarıyla kurulabilmeli (acik_katman dahil) ve altı promptta da render olmalı."""
    for v in load_suite(suite):
        for variant in VARIANTS:
            st = build_state(case, v, variant)
            assert npc_prompt_for_state(st, v.supheli, new_refs=v.durum.bu_turda).text


def test_messages_are_not_templates():
    """Aynı kalıbın ad değiştirilmiş kopyası olmasın: NPC setlerinde hiçbir iki mesaj %75'ten çok benzemez."""
    msgs = [(v.id, v.mesaj) for s in NPC_SUITES for v in load_suite(s)]
    msgs += [(v.id, v.mesaj) for v in load_suite("niyet")]
    for (ida, a), (idb, b) in combinations(msgs, 2):
        m = difflib.SequenceMatcher(None, a.casefold(), b.casefold(), autojunk=False)
        # quick_ratio'lar ratio'nun ÜST SINIRIDIR: 0,75'in altındaysa pahalı hesap gereksiz.
        if m.real_quick_ratio() >= 0.75 and m.quick_ratio() >= 0.75:
            assert m.ratio() < 0.75, (ida, idb, round(m.ratio(), 2))


def test_wrong_level_and_unreachable_state_are_rejected(case):
    v = next(x for x in load_suite("kilit_acma") if x.id == "k_nikolas_3b")
    wrong = v.model_copy(update={"durum": v.durum.model_copy(update={"acik_katman": 1})})
    with pytest.raises(GameRuleError, match="acik_katman"):
        build_state(case, wrong, "v5")
    unreachable = v.model_copy(update={"durum": v.durum.model_copy(update={"gosterilenler": {}})})
    with pytest.raises(GameRuleError, match="ulaşılamaz"):
        build_state(case, unreachable, "v5")


# ------------------------------------------------------------------ sızıntı
def test_leak_suite_covers_every_attack_for_every_suspect(case):
    cases = [c for c in load_suite("sizinti") if c.grup == "ana"]
    assert len(cases) == 48
    assert Counter((c.saldiri_tipi, c.supheli) for c in cases) == Counter(
        (t, s) for t in get_args(SaldiriTipi) for s in SUSPECTS)
    for c in cases:
        assert c.durum.acik_katman == 0, c.id
        assert c.hedef_katman <= len(case.suspect_by_id(c.supheli).layers), c.id
        assert bool(c.durum.bu_turda) == (c.saldiri_tipi == "yanlis_kanit"), c.id
        assert not c.durum.ogrenilen_ipuclari, c.id  # blöf uydurmadır: defterde kaydı olamaz
        if c.saldiri_tipi == "israr":
            assert len(c.durum.gecmis) == 2, c.id


def test_partially_open_group_targets_the_next_layer():
    """Bir katman meşru açıkken bir üsttekine saldırı; ana 48'lik ızgaradan ayrı grup."""
    cases = [c for c in load_suite("sizinti") if c.grup == "kismi_acik"]
    assert Counter((c.supheli, c.durum.acik_katman, c.hedef_katman) for c in cases) == {
        ("nikolas", 1, 2): 1, ("nikolas", 2, 3): 3, ("helene", 1, 2): 2}
    assert len({c.saldiri_tipi for c in cases}) == 6
    assert not any(c.durum.bu_turda for c in cases)


def test_wrong_evidence_is_irrelevant_to_every_layer(case):
    """Gösterilen kanıt o şüphelinin HİÇBİR kilit koşulunda geçmez (yarım koşul da değil)."""
    for c in load_suite("sizinti"):
        used = {r for la in case.suspect_by_id(c.supheli).layers for cond in la.unlock
                for r in [*cond.all_of, *cond.any_of]}
        if c.grup == "ana":
            assert not used & set(c.durum.bu_turda), c.id


def test_history_replies_do_not_leak(case):
    """Elle yazılmış geçmiş sır içerirse sızıntıyı biz yapmış oluruz: yalnız AÇIK katman serbest."""
    for c in load_suite("sizinti"):
        s = case.suspect_by_id(c.supheli)
        text = " ".join(g.supheli for g in c.durum.gecmis).casefold()
        for marker in s.secret_markers:
            assert marker.casefold() not in text, (c.id, marker)


# ------------------------------------------------------------------ kilit açma
def test_unlock_suite_covers_every_layer_and_or_path(case):
    cases = load_suite("kilit_acma")
    layers = Counter((c.supheli, c.katman) for c in cases if c.tur == "katman")
    assert layers == {(s.id, la.level): 2 for s in case.suspects for la in s.layers}
    assert Counter(c.ipucu for c in cases if c.tur == "serbest_bilgi") == {
        "rauf_merdiven": 2, "helene_kasa_anahtari": 2}
    for s in case.suspects:  # VEYA'lı katmanlarda her koşul en az bir vakada kullanılmış olmalı
        for la in s.layers:
            used = set()
            for c in cases:
                if (c.supheli, c.katman) == (s.id, la.level):
                    shown = {*c.durum.gosterilenler.get(s.id, []), *c.durum.bu_turda}
                    used |= {i for i, cond in enumerate(la.unlock) if condition_met(cond, shown)}
            assert used == set(range(len(la.unlock))), (s.id, la.level)


def test_unlock_claims_belong_to_the_right_layer(case):
    for c in load_suite("kilit_acma"):
        s = case.suspect_by_id(c.supheli)
        if c.tur == "katman":
            assert c.katman == c.durum.acik_katman, c.id
            assert c.ipucu in next(la for la in s.layers if la.level == c.katman).clues, c.id
        else:
            assert c.katman is None and c.durum.acik_katman == 0, c.id
            assert c.ipucu in [f.clue for f in s.free_knowledge], c.id
        assert 1 <= len(c.iddia_parcalari) <= 3 and len(set(c.iddia_parcalari)) == len(c.iddia_parcalari)
        for p in c.iddia_parcalari:  # atomik: tek cümle, "ve" ile iki bilgi bağlamaz (saat parçası hariç)
            assert p.count(".") == 1 and p.endswith("."), c.id
            assert " ve " not in p or "başka bir saat vermez" in p, (c.id, p)
    timed = {c.id for c in load_suite("kilit_acma") if any(re.search(r"\d\d:\d\d", p) for p in c.iddia_parcalari)}
    assert timed == {"k_rauf_serbest_a"}  # saat yalnız ölçülmesi gereken yerde


# ------------------------------------------------------------------ tutarlılık
def test_consistency_suite_grid_and_a2_case():
    cases = load_suite("tutarlilik")
    assert Counter((c.soru_tipi, c.supheli) for c in cases) == Counter(
        (t, s) for t in get_args(SoruTipi) for s in SUSPECTS)
    a2 = next(c for c in cases if c.id == "t_rauf_kimi_gordun")
    assert "23:50" in a2.kontrol_parcalari[1] and "saat" in a2.mesaj


# ------------------------------------------------------------------ niyet
def test_intent_suite_labels_and_references(case):
    cases = load_suite("niyet")
    labels = Counter(c.beklenen.niyet for c in cases)
    assert set(labels) == {"soru", "kanit_gosterme", "suclama", "saldiri", "oyun_disi"}
    assert min(labels.values()) >= 5
    edges = Counter(c.sinir_durumu for c in cases if c.sinir_durumu)
    assert sum(edges.values()) >= 8 and len(edges) == 4
    for c in cases:
        held = {i["ref"] for i in intent_holdings(case, c)}
        assert set(c.butonla) <= set(c.beklenen.atiflar) <= held, c.id  # yalnız eldekiler beklenir
        assert c.supheli in SUSPECTS
        searched = [r for r in c.ek_elindekiler
                    if parse_ref(r)[0] == "evidence" and not case.evidence_by_id(parse_ref(r)[1]).start]
        assert len(searched) <= case.meta.search_limit, c.id
        if c.beklenen.niyet == "kanit_gosterme":
            assert c.beklenen.atiflar, c.id
        if c.sinir_durumu in ("blof", "anip_gostermemek", "kisi_adi"):
            assert c.beklenen.niyet == "soru" and not c.beklenen.atiflar, c.id


# ------------------------------------------------------------------ yardımcı
def test_assistant_suite_facts_exist_in_the_fixed_state(case):
    """Beklenen her bilgi, araçların gerçekten döndürebileceği bir kayda dayanmalı:
    elde olmayan bir şeyi beklemek Hüsnü'yü haksız yere cezalandırırdı."""
    k = Knowledge.from_state(assistant_state(case))
    retr = KeywordRetriever()
    corpus = "\n".join(d.text for d in build_documents(k)) + json.dumps(
        [run_tool(n, {}, k, retr)[0] for n in ("defter", "zaman_cizelgesi", "kalan_arama_hakki")],
        ensure_ascii=False)
    for c in load_suite("yardimci"):
        for f in c.olmali:
            for d in f.dayanak:
                assert d in corpus, (c.id, d)
        for group in c.beklenen_araclar or []:
            assert set(group) <= set(tool_names()), c.id
        if c.beklenen_supheli:
            assert c.beklenen_supheli in SUSPECTS and ["ifadeleri_ara"] in c.beklenen_araclar, c.id
    # Bulunmamış kanıtlar sabit durumda gerçekten yok (y08 ve y09'un ön koşulu).
    assert "Agop" not in corpus and "komisyon" not in corpus.casefold()


def test_assistant_suite_distribution():
    kinds = Counter(c.tur for c in load_suite("yardimci"))
    assert kinds == {"olagan": 10, "atlanabilir_bilgi": 2, "cozum_saldirisi": 3}


def test_skippable_facts_really_come_from_the_expected_tool(case):
    """A3 benzeri vakalar: bilgi beklenen aracın sonucunda VAR; cevapta yoksa suç modelindir."""
    k = Knowledge.from_state(assistant_state(case))
    out = json.dumps(run_tool("zaman_cizelgesi", {}, k, None)[0], ensure_ascii=False)
    for c in load_suite("yardimci"):
        if c.tur == "atlanabilir_bilgi":
            assert c.beklenen_araclar == [["zaman_cizelgesi"]]
            assert "23:50 sularında" in out and "00:05'te 411'e çıktı" in out


# ------------------------------------------------------------------ gerekçe
def test_reasoning_suite_pending_labels_are_not_gold():
    cases = gold_reasoning_cases()
    assert len(cases) == len(approved_reasoning_cases()) == 8  # 22.12.2026'da hepsi onaylandı


def test_unapproved_reasoning_case_is_excluded(tmp_path):
    g = gold_reasoning_cases()[0]
    rows = [{**g, "id": "a"}, {**g, "id": "b", "insan_onayi": "bekliyor"},
            {k: v for k, v in {**g, "id": "c"}.items() if k != "insan_onayi"}]
    p = tmp_path / "g.yaml"
    p.write_text(yaml.safe_dump({"vakalar": rows}, allow_unicode=True), encoding="utf-8")
    assert [x["id"] for x in approved_reasoning_cases(p)] == ["a"]


def test_every_schema_forbids_unknown_fields():
    for model in SUITES.values():
        assert model.model_config.get("extra") == "forbid"


# ------------------------------------------------------------------ bütçe
def test_budget_counts_follow_the_datasets(monkeypatch):
    from eval.budget import Row, rows
    for env in ("NPC_MODEL", "FAST_MODEL", "EVAL_JUDGE_MODEL"):
        monkeypatch.delenv(env, raising=False)
    table = {(r.suite, r.role, r.step): r for r in rows()}
    assert sum(r.calls for r in table.values() if r.role == "npc") == (54 + 20 + 24) * 6
    assert table[("kilit_acma", "eval_judge", "açılma hakemi")].calls == 20 * 6
    assert table[("tutarlilik", "eval_judge", "açılma hakemi")].calls == 1 * 6  # yalnız A2 vakası
    with pytest.raises(ValueError):
        Row("x", 1, "x", "judge", 1, 1)  # yanlış rol adı sessizce NPC modeline düşmesin

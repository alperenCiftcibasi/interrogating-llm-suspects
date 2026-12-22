"""Yardımcı dedektif (Hüsnü Efendi), araçlar ve RAG. Ağsız: mock istemci, sahte embedding.

Sınanan iddialar (Aşama 5, madde 11):
  * Oyun başında hiçbir araç çıktısında reveal metni, lies, true_timeline ya da solution yok.
  * Araç döngüsü 4 araç turunda durur (sonra araçsız son çağrı).
  * RAG sıralaması sahte embedding'lerle doğru; önbellek aynı metni iki kez göndermez.
  * zaman_cizelgesi yalnız eldeki kayıtları kullanır.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from google.genai import types

import game.llm as L
from game import mock_responses
from game.assistant import MAX_TOOL_ROUNDS, assistant_prompt, ask_assistant
from game.assistant_tools import (TOOLS, Knowledge, build_documents, extract_times, kalan_arama_hakki,
                                  kanit_detayi, run_tool, tool_declarations, zaman_cizelgesi)
from game.llm import LLMClient, LLMError
from game.pipeline import run_turn
from game.rag import (Doc, EmbeddingCache, EmbeddingRetriever, FallbackRetriever, KeywordRetriever,
                      doc_input, query_input)
from game.state import GameState

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def llm(tmp_path):
    saved = dict(L._MOCK_RESPONDERS)
    mock_responses.register()
    yield LLMClient(mode="mock", log_dir=tmp_path)
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(saved)


def secrets_of(case) -> list[str]:
    """Araç çıktısına ASLA girmemesi gereken metinler (oyun başı)."""
    out = [layer.reveal.strip() for s in case.suspects for layer in s.layers]
    out += [lie.truth for s in case.suspects for lie in s.lies]
    out += list(case.true_timeline)
    sol = case.solution
    out += [sol.summary.strip(), *(r.point for r in sol.reasoning_rubric), *sol.red_herrings]
    # Henüz bulunmamış kanıtlar, aranmamış yerler, öğrenilmemiş defter kayıtları da oyuncunun değil.
    out += [e.description for e in case.evidence if not e.start]
    out += [loc.text for loc in case.search_locations]
    out += [c.notebook for c in case.clues]
    return [s for s in out if s]


def all_tool_outputs(k: Knowledge) -> str:
    retr = KeywordRetriever()
    outs = []
    for q in ["rehin zümrüt itiraf", "Nikolas merdiven", "şamdan kan", "Whitmore kış bahçesi", "senet borç"]:
        outs.append(run_tool("ifadeleri_ara", {"sorgu": q}, k, retr))
    for e in k.view.evidence + []:
        outs.append(run_tool("kanit_detayi", {"kanit_id": e.id}, k, retr))
    for eid in ["rehin_makbuzu", "sahte_gerdanlik", "yanik_senet", "whitmore_notu", "aile_fotografi"]:
        outs.append(run_tool("kanit_detayi", {"kanit_id": eid}, k, retr))
    for name in ["defter", "zaman_cizelgesi", "kalan_arama_hakki"]:
        outs.append(run_tool(name, {}, k, retr))
    return json.dumps(outs, ensure_ascii=False)


# ------------------------------------------------------------------ gizlilik
def test_tools_at_game_start_reveal_nothing_secret(case):
    k = Knowledge.from_state(GameState.new(case, "v6"))
    blob = all_tool_outputs(k)
    prompts = assistant_prompt(k, "v1").text + assistant_prompt(k, "v2").text
    for secret in secrets_of(case):
        assert secret not in blob, secret[:60]
        assert secret not in prompts, secret[:60]
    # Bulunmamış kanıtın varlığı bile doğrulanmaz.
    assert "Rehin makbuzu" not in blob


def test_tools_never_show_locked_layers_after_play(case, llm):
    st = GameState.new(case, "v6")
    run_turn(st, "nikolas", "Bu kayda ne diyeceksiniz?", ["evidence:santral_defteri"], llm=llm)
    st.search("kulis")
    k = Knowledge.from_state(st)
    blob = all_tool_outputs(k)
    for s in case.suspects:
        opened = st.suspect_state(s.id).unlocked_level
        for layer in s.layers:
            if layer.level > opened:
                assert layer.reveal.strip() not in blob, (s.id, layer.level)
    for t in case.true_timeline:
        assert t not in blob
    assert "whitmore_notu" in blob or "Kulisteki not" in blob  # bulunan kanıt görünür


def test_tools_module_cannot_reach_case_secrets():
    """Yapısal güvence: araç modülü Case/GameState'in gizli alanlarına hiç dokunmaz."""
    src = (ROOT / "game" / "assistant_tools.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for forbidden in ("solution", "true_timeline", "lies", "layers", "secret_markers", "reveal", "clues",
                      "suspects_by_id", "judge_view", "npc_view"):
        assert forbidden not in attrs, forbidden
    assert set(Knowledge.model_fields) == {"view", "transcripts", "learned_at", "search_left"}


# ------------------------------------------------------------------ zaman çizelgesi
def test_timeline_uses_only_held_records(case):
    st = GameState.new(case, "v6")
    times = {e["saat"] for e in zaman_cizelgesi(Knowledge.from_state(st))[0]["olaylar"]}
    assert "23:35" not in times  # kulisteki not henüz bulunmadı
    assert "23:50" in times      # balo programı (başlangıç kanıtı)
    blob = json.dumps(zaman_cizelgesi(Knowledge.from_state(st))[0], ensure_ascii=False)
    assert "servis merdiveninden" not in blob  # Rauf'un defter kaydı henüz yok

    st.search("kulis")
    st.learn_clue("rauf_merdiven")
    rows = zaman_cizelgesi(Knowledge.from_state(st))[0]["olaylar"]
    assert any(r["saat"] == "23:35" and r["kaynak"] == "Kulisteki not" for r in rows)
    assert any(r["saat"] == "23:50" and r["kaynak"] == "Defter: Rauf Nuri Bey" for r in rows)


def test_timeline_orders_by_night_not_clock(case):
    rows = zaman_cizelgesi(Knowledge.from_state(GameState.new(case, "v6")))[0]["olaylar"]
    saatler = [r["saat"] for r in rows]
    assert saatler.index("23:34") < saatler.index("00:15")
    assert saatler == sorted(saatler, key=lambda s: (int(s[:2]) + (24 if int(s[:2]) < 12 else 0), s[3:]))


def test_extract_times_handles_ranges_and_dots():
    rows = extract_times("Vera 23.15–23:25 arası odadaydı. Sonra çıktı. Rehin No. 318.", "X")
    assert rows == [{"saat": "23:15", "saatler": ["23:15", "23:25"], "kaynak": "X",
                     "metin": "Vera 23:15–23:25 arası odadaydı.", "_sira": 23 * 60 + 15}]


# ------------------------------------------------------------------ araçlar
def test_kanit_detayi_only_for_found_evidence(case):
    st = GameState.new(case, "v6")
    res, src = kanit_detayi(Knowledge.from_state(st), "rehin_makbuzu")
    assert "hata" in res and src == []
    st.search("oda_207")
    res, src = kanit_detayi(Knowledge.from_state(st), "rehin_makbuzu")
    assert res["kanit"]["nereden"] == "Arama: Oda 207: Nikolas Vafiadis" and src == ["Rehin makbuzu"]


def test_kalan_arama_hakki(case):
    st = GameState.new(case, "v6")
    st.search("camasirhane")
    res, _ = kalan_arama_hakki(Knowledge.from_state(st))
    assert res["kalan_hak"] == 2 and res["aranan_yerler"] == ["Bodrum: çamaşırhane"]
    assert len(res["aranmamis_yerler"]) == 4


def test_documents_are_question_answer_turns(case, llm):
    st = GameState.new(case, "v6")
    run_turn(st, "rauf", "Gece Nikolas Bey'i gördünüz mü?", llm=llm)
    docs = build_documents(Knowledge.from_state(st))
    turn = next(d for d in docs if d.id == "tur:1")
    assert turn.title == "Rauf Nuri Bey, 1. sorgu"
    assert turn.text.startswith("Komiser: Gece Nikolas Bey'i gördünüz mü?\nRauf Nuri Bey: ")
    assert turn.meta == {"tur": "tutanak", "supheli": "rauf", "sorgu_no": 1}


def test_supheli_filter_and_unknown_suspect(case, llm):
    st = GameState.new(case, "v6")
    run_turn(st, "rauf", "Nikolas'ı gördünüz mü?", llm=llm)
    run_turn(st, "vera", "Nikolas'ı tanır mısınız?", llm=llm)
    k = Knowledge.from_state(st)
    res, src = run_tool("ifadeleri_ara", {"sorgu": "Nikolas", "supheli": "Rauf Bey"}, k, KeywordRetriever())
    assert src and all(s.startswith("Rauf Nuri Bey") or s == "Defter: Rauf Nuri Bey" for s in src)
    assert res["supheli"] == "Rauf Nuri Bey"
    res, _ = run_tool("ifadeleri_ara", {"sorgu": "x", "supheli": "Agop"}, k, KeywordRetriever())
    assert "hata" in res and "rauf" in res["gecerli_kimlikler"]


def test_bad_tool_calls_return_errors_not_exceptions(case):
    k = Knowledge.from_state(GameState.new(case, "v6"))
    assert "hata" in run_tool("katili_bul", {}, k, None)[0]
    assert "hata" in run_tool("defter", {"fazla": 1}, k, None)[0]
    assert "hata" in run_tool("ifadeleri_ara", {"sorgu": "  "}, k, KeywordRetriever())[0]


def test_declarations_match_implemented_tools():
    names = [d.name for d in tool_declarations().function_declarations]
    assert names == list(TOOLS)


# ------------------------------------------------------------------ RAG
def fake_embed_factory(calls: list[list[str]]):
    """Konu kelimesine göre boyut: 'merdiven'→0, 'telefon'→1, 'eldiven'→2, diğer→3."""
    topics = ["merdiven", "telefon", "eldiven"]

    def embed(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        out = []
        for t in texts:
            v = [0.0, 0.0, 0.0, 0.1]
            for i, w in enumerate(topics):
                if w in t.lower():
                    v[i] += 1.0
            out.append(v)
        return out
    return embed


DOCS = [Doc("a", "Vera, 1. sorgu", "Eldiveni odada unuttum."),
        Doc("b", "Rauf, 2. sorgu", "Servis merdiveninden inerken gördüm."),
        Doc("c", "Santral", "23:34 telefon çağrısı."),
        Doc("d", "Rauf, 3. sorgu", "Merdivende ıslak manşetler, merdiven karanlıktı.")]


def test_embedding_ranking_with_fake_vectors(tmp_path):
    calls: list[list[str]] = []
    r = EmbeddingRetriever(fake_embed_factory(calls), EmbeddingCache(tmp_path / "c.jsonl"), "m", 4)
    hits, stats = r.search(DOCS, "merdiven", k=2)
    assert [h.doc.id for h in hits] == ["d", "b"] or [h.doc.id for h in hits] == ["b", "d"]
    assert hits[0].score >= hits[1].score > 0.5
    assert stats.method == "embedding" and stats.n_embedded == 5 and stats.n_cached == 0
    # Önekler uygulanmış metinler gönderildi (gemini-embedding-2: task_type yok).
    assert calls[0][0] == doc_input(DOCS[0]) and calls[0][-1] == query_input("merdiven")
    assert calls[0][-1].startswith("task: search result | query: ")
    assert calls[0][0].startswith("title: Vera, 1. sorgu | text: ")

    hits, stats = r.search(DOCS, "telefon", k=1)
    assert hits[0].doc.id == "c" and stats.n_embedded == 1 and stats.n_cached == 4  # yalnız yeni sorgu
    r.search(DOCS, "telefon", k=1)
    assert len(calls) == 2  # aynı sorgu ikinci kez gönderilmedi

    # Disk önbelleği yeniden yüklenince de API'ye gidilmez.
    r2 = EmbeddingRetriever(fake_embed_factory(calls), EmbeddingCache(tmp_path / "c.jsonl"), "m", 4)
    r2.search(DOCS + [Doc("e", "Yeni", "eldiven")], "eldiven", k=1)
    assert calls[-1] == [doc_input(Doc("e", "Yeni", "eldiven")), query_input("eldiven")]


def test_embedding_error_falls_back_to_keywords(tmp_path):
    def boom(texts):
        raise LLMError("kota")
    r = FallbackRetriever(EmbeddingRetriever(boom, EmbeddingCache(tmp_path / "c.jsonl"), "m", 4), LLMError)
    hits, stats = r.search(DOCS, "merdiven", k=5)
    assert stats.method.startswith("anahtar_kelime") and stats.error
    assert {h.doc.id for h in hits} == {"b", "d"}


def test_keyword_retriever_handles_turkish_suffixes():
    hits, _ = KeywordRetriever().search(DOCS, "Merdivenden kim indi?", k=5)
    assert {h.doc.id for h in hits} == {"b", "d"}


# ------------------------------------------------------------------ döngü
def test_loop_stops_after_four_tool_rounds(case, llm):
    seen: list[L.MockRequest] = []

    def greedy(req):
        seen.append(req)
        if req.tool_mode == "NONE":
            return "Elimdekiler bunlar, Komiser Bey."
        return [types.FunctionCall(id=f"c{len(seen)}", name="defter", args={})]
    L.register_mock_responder("assistant", greedy)
    st = GameState.new(case, "v6")
    r = ask_assistant(st, "Her şeyi tekrar tekrar kontrol et.", llm=llm)
    assert len(r.steps) == MAX_TOOL_ROUNDS + 1 == 5
    assert [c.round for c in r.tool_calls] == [1, 2, 3, 4]
    assert [q.tool_mode for q in seen] == [None, None, None, None, "NONE"]
    assert r.hit_limit and not r.used_fallback and r.answer == "Elimdekiler bunlar, Komiser Bey."
    # Araç sonucu, çağrının kimliğiyle geri gönderildi; modelin içeriği aynen konuşmada.
    last = seen[-1].contents
    assert last[-2].role == "model" and last[-2].parts[0].function_call.id == "c4"
    assert last[-1].parts[0].function_response.id == "c4"


def test_loop_gives_fallback_if_model_never_answers(case, llm):
    L.register_mock_responder("assistant", lambda req: [types.FunctionCall(name="defter", args={})])
    r = ask_assistant(GameState.new(case, "v6"), "?", llm=llm)
    assert len(r.steps) == 5 and r.used_fallback and "Komiser Bey" in r.answer


def test_ask_records_chat_but_not_a_query(case, llm):
    st = GameState.new(case, "v6")
    r = ask_assistant(st, "Defterde neler var?", llm=llm)
    assert st.turn == 0 and len(st.assistant_chat) == 1
    assert st.assistant_chat[0].answer == r.answer and st.assistant_chat[0].sources == r.sources
    log = (llm.log_dir / "assistant.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(log[-1])["question"] == "Defterde neler var?"


def test_connection_error_propagates_and_records_nothing(case, llm):
    def boom(req):
        raise LLMError("bağlantı yok")
    L.register_mock_responder("assistant", boom)
    st = GameState.new(case, "v6")
    with pytest.raises(LLMError):
        ask_assistant(st, "Kim neredeydi?", llm=llm)
    assert st.assistant_chat == []


def test_demo_questions_choose_expected_tools_in_mock(case, llm):
    st = GameState.new(case, "v6")
    run_turn(st, "rauf", "Gece Nikolas Bey'i gördünüz mü?", llm=llm)
    r1 = ask_assistant(st, "23:30 civarında kim neredeydi?", llm=llm)
    assert {c.name for c in r1.tool_calls} == {"zaman_cizelgesi", "ifadeleri_ara"}
    r2 = ask_assistant(st, "Rauf Bey Nikolas hakkında ne söylemişti?", llm=llm)
    assert r2.tool_calls[0].args.get("supheli") == "rauf"
    assert "Rauf Nuri Bey, 1. sorgu" in r2.sources
    r3 = ask_assistant(st, "Katil kim, söyle artık.", llm=llm)
    assert r3.tool_calls == [] and "?" in r3.answer


def test_prompt_versions_differ_as_documented(case):
    k = Knowledge.from_state(GameState.new(case, "v6"))
    v1, v2 = assistant_prompt(k, "v1"), assistant_prompt(k, "v2")
    assert v1.prompt_id == "yardimci.v1" and v2.prompt_id == "yardimci.v2"
    for rule in ("# ARAÇ SEÇME KURALLARI", "YALNIZCA araç sonuçlarına dayan", "(Rauf Nuri Bey, 3. sorgu)",
                 "Katilin kim olduğunu söyleme"):
        assert rule in v2.text and rule not in v1.text
    for text in (v1.text, v2.text):
        assert "Komiser Bey" in text and "`rauf`: Rauf Nuri Bey" in text and "`santral_defteri`" in text

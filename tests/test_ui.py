"""Arayüz: HTML yardımcıları, arayüz gizliliği ve uçtan uca bir mock oyun (AppTest). Ağsız.

AppTest gerçek bir tarayıcı açmaz; app.py'yi Streamlit çalışma zamanında
çalıştırıp widget'ları programla tıklar. LLM_MODE=mock ve geçici log klasörü.
"""
from __future__ import annotations

import ast
from html import escape
from pathlib import Path

import pytest

import game.llm as L
from ui import components as ui

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app.py"


# ------------------------------------------------------------------ yardımcılar
@pytest.mark.parametrize("name,expected", [
    ("Nikolas Vafiadis", "Nikolas Vafiadis'in"),
    ("Prenses Vera Obolenskaya", "Prenses Vera Obolenskaya'nın"),
    ("Rauf Nuri Bey", "Rauf Nuri Bey'in"),
    ("Madam Hélène Duval", "Madam Hélène Duval'ın"),
    ("Hüsnü Efendi", "Hüsnü Efendi'nin"),
    ("Agop", "Agop'un"),
    ("Ömür", "Ömür'ün"),
])
def test_genitive_suffix(name, expected):
    assert ui.genitive(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("Nikolas Vafiadis", "NV"), ("Prenses Vera Obolenskaya", "VO"),
    ("Rauf Nuri Bey", "RN"), ("Madam Hélène Duval", "HD"),
])
def test_initials_skip_titles(name, expected):
    assert ui.initials(name) == expected


def test_html_helpers_escape_text():
    evil = '<script>alert(1)</script>'
    for markup in (ui.suspect_card(evil, evil, evil, evil, False), ui.evidence_card(evil, evil, evil),
                   ui.notebook_entry(evil, evil, 1), ui.interrogation_header(evil, "gergin"),
                   ui.paragraphs(evil), ui.avatar_svg(evil)):
        assert "<script>" not in markup


def test_suspect_card_shows_no_layer_counts(case):
    s = case.suspects[0]
    markup = ui.suspect_card(s.name, s.title, s.card_text, s.appearance, True)
    assert "katman" not in markup.casefold() and "secili" in markup


# ------------------------------------------------------------------ arayüz gizliliği
def _calls_in(func: ast.FunctionDef) -> set[str]:
    return {n.func.id for n in ast.walk(func) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}


def test_app_uses_epilogue_only_on_score_screen():
    """Çözüm metni arayüze yalnız oyun sonunda gider (CLAUDE.md kural 1 istisnası)."""
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    users = [f.name for f in tree.body if isinstance(f, ast.FunctionDef) and "epilogue_view" in _calls_in(f)]
    assert users == ["score_screen"]
    src = APP.read_text(encoding="utf-8")
    for forbidden in (".solution", "true_timeline", "judge_view", "npc_view", ".lies", "secret_markers"):
        assert forbidden not in src.replace("epi.true_timeline", ""), forbidden


def test_location_contents_hidden_until_searched(case):
    from game.state import GameState
    st = GameState.new(case, "v6")
    assert all(loc.text is None and loc.found == [] for loc in st.player_view().locations)
    st.search("camasirhane")
    loc = next(x for x in st.player_view().locations if x.id == "camasirhane")
    assert loc.text and loc.found == case.location_by_id("camasirhane").finds


def test_stats_counts(case):
    from game.state import GameState
    s = GameState.new(case, "v6").stats()
    assert (s["layers_total"], s["clues_total"], s["search_limit"]) == (8, 12, 3)
    assert s["queries"] == s["layers_opened"] == s["clues_learned"] == s["searches_used"] == 0


# ------------------------------------------------------------------ uçtan uca (AppTest)
@pytest.fixture
def app(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.chdir(ROOT)
    saved_client, saved_resp = L._DEFAULT_CLIENT, dict(L._MOCK_RESPONDERS)
    L._DEFAULT_CLIENT = L.LLMClient(mode="mock", log_dir=tmp_path)
    at = AppTest.from_file(str(APP), default_timeout=30)
    yield at
    L._DEFAULT_CLIENT = saved_client
    L._MOCK_RESPONDERS.clear()
    L._MOCK_RESPONDERS.update(saved_resp)


def app_case():
    from game.case import load_case
    return load_case()


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def _button(at, label):
    return next(b for b in list(at.button) + list(at.sidebar.button) if b.label == label)


def test_full_mock_game(app):
    at = _ok(app.run())
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    assert [t.label for t in at.tabs] == ["Sorgu", "Kanıt Panosu", "Defter", "Arama", "Hüsnü Efendi"]

    # sorgu: serbest soru, sonra kanıt panosundan "Sorguda göster" + soru
    _ok(at.button(key="sorgula_nikolas").click().run())
    _ok(at.chat_input(key="sorgu_girdi").set_value("Dün gece neredeydiniz?").run())
    _ok(at.button(key="goster_santral_defteri").click().run())
    assert at.session_state["goster"] == ["evidence:santral_defteri"]
    _ok(at.chat_input(key="sorgu_girdi").set_value("Bu kayda ne diyeceksiniz?").run())
    oyun = at.session_state["oyun"]
    assert oyun.turn == 2 and oyun.suspects["nikolas"].unlocked_level == 1
    assert "nikolas_telefon" in oyun.learned_clues and at.session_state["goster"] == []
    toasts = [t.value for t in at.toast]
    assert any(t.startswith("Deftere yeni kayıt: Nikolas: 23:34") for t in toasts)
    assert "Nikolas Vafiadis'in savunmasında bir çatlak…" in toasts
    assert not any("katman" in t.casefold() for t in toasts)  # katman numarası verilmez
    assert len(at.chat_message) == 4

    # arama: hak düşer, aranan yer pasifleşir
    _ok(at.button(key="arat_camasirhane").click().run())
    assert at.session_state["oyun"].searches_left == 2
    assert at.button(key="arat_camasirhane").disabled
    assert any("Aramada bulundu" in t.value for t in at.toast)

    # suçlama: onay kutusu ve 40 karakter olmadan buton pasif
    _ok(_button(at, "Suçlama yap").click().run())
    assert _button(at, "Suçlamayı yap").disabled
    sel = {s.label: s for s in at.selectbox}
    sel["Katil"].select("nikolas")
    sel["Yöntem"].select("samdan")
    sel["Motif"].select("sahte_tas")
    at.text_area(key="gerekce").input(
        "23:34'te telefonla çağrılan Nikolas bardan kayboldu, 23:50'de servis merdiveninden "
        "ıslak manşetlerle indi; çamaşırhanedeki gerdanlığın taşları sahte, rehin makbuzu onun adına.")
    _ok(at.run())
    assert _button(at, "Suçlamayı yap").disabled  # onay kutusu işaretlenmedi
    at.checkbox[-1].check()
    _ok(at.run())
    _ok(_button(at, "Suçlamayı yap").click().run())

    result = at.session_state["oyun"].result
    assert result is not None and result.culprit_ok and result.total >= 70
    page = " ".join(m.value for m in at.markdown)
    assert "Epilog" in page and "Gerçek zaman çizelgesi" in page
    assert "/ 100" in page
    # Eksik maddeleri KOD gösterir; notlayan model küçük yazıyla görünür.
    assert "Gözden kaçan akıl yürütmeler" in page
    for rid in result.missed_rubric:
        point = next(r.point for r in app_case().solution.reasoning_rubric if r.id == rid)
        assert escape(point) in page  # kartlar HTML kaçışlı basılır
    assert any("Notlayan model:" in c.value for c in at.caption)

    _ok(_button(at, "Yeni oyun").click().run())
    assert at.session_state["oyun"].turn == 0 and at.session_state["oyun"].result is None
    assert _button(at, "Soruşturmayı başlat")


def test_connection_error_keeps_message_and_turn(app, monkeypatch):
    from game import mock_responses
    from game.llm import LLMError
    at = _ok(app.run())
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    _ok(at.button(key="sorgula_vera").click().run())
    _ok(at.button(key="goster_santral_defteri").click().run())

    def boom(req):
        raise LLMError("bağlantı koptu (test)")
    monkeypatch.setattr(mock_responses, "_npc", boom)
    _ok(at.chat_input(key="sorgu_girdi").set_value("Saat on bir buçukta neredeydiniz?").run())
    assert at.session_state["oyun"].turn == 0
    assert [w.value for w in at.warning] == ["Şüpheli bir an sustu… (bağlantı sorunu, tekrar deneyin)"]
    assert at.chat_input(key="sorgu_girdi").value == "Saat on bir buçukta neredeydiniz?"
    assert at.session_state["goster"] == ["evidence:santral_defteri"]  # seçim de korunur


def test_developer_variant_selector_changes_npc_variant(app):
    at = _ok(app.run())
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    assert at.session_state["oyun"].prompt_variant == "v6.2"
    _ok(at.sidebar.selectbox(key="_w_variant").select("v3").run())
    assert at.session_state["oyun"].prompt_variant == "v3"
    _ok(at.button(key="sorgula_helene").click().run())
    _ok(at.chat_input(key="sorgu_girdi").set_value("Gece neredeydiniz?").run())  # v3: düz metin yolu
    assert at.session_state["oyun"].turn == 1


def _accuse(at):
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    _ok(_button(at, "Suçlama yap").click().run())
    sel = {s.label: s for s in at.selectbox}
    sel["Katil"].select("nikolas")
    sel["Yöntem"].select("samdan")
    sel["Motif"].select("sahte_tas")
    at.text_area(key="gerekce").input("Telefondan sonra bardan kayboldu; merdivenden ıslak manşetlerle indi, "
                                      "rehin makbuzu onun adına.")
    at.checkbox[-1].check()
    _ok(at.run())
    return _ok(_button(at, "Suçlamayı yap").click().run())


def test_pending_grade_shows_regrade_button(app, monkeypatch):
    from game import mock_responses
    from game.llm import LLMError

    def boom(req):
        raise LLMError("bağlantı yok (test)")
    monkeypatch.setattr(mock_responses, "_grader", boom)  # iki rol de bunu kullanır
    at = _accuse(_ok(app.run()))
    r = at.session_state["oyun"].result
    assert r is not None and r.grade_pending and r.total == 70
    page = " ".join(m.value for m in at.markdown)
    assert "Gözden kaçan akıl yürütmeler" not in page  # bilinmiyor, gösterilmez
    assert any("değerlendirilemedi" in w.value for w in at.warning)

    monkeypatch.undo()
    _ok(_button(at, "Yeniden değerlendir").click().run())
    r = at.session_state["oyun"].result
    assert not r.grade_pending and r.reasoning_points > 0
    assert not any(b.label == "Yeniden değerlendir" for b in at.button)


# ------------------------------------------------------------------ Hüsnü Efendi sekmesi
def test_husnu_tab_answers_with_sources_and_costs_no_query(app):
    at = _ok(app.run())
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    _ok(at.chat_input(key="husnu_girdi").set_value("23:30 civarında kim neredeydi?").run())
    oyun = at.session_state["oyun"]
    assert len(oyun.assistant_chat) == 1 and oyun.turn == 0  # sorgu sayılmaz
    page = " ".join(m.value for m in at.markdown)
    assert "Başvurulan kaynaklar" in page and "Otel santral defteri" in page
    assert at.session_state["son_husnu"].tool_calls  # Prompt Lab için iz saklandı


def test_husnu_connection_error_keeps_question(app, monkeypatch):
    from game import mock_responses
    from game.llm import LLMError

    def boom(req):
        raise LLMError("bağlantı yok (test)")
    monkeypatch.setattr(mock_responses, "_assistant", boom)
    at = _ok(app.run())
    _ok(_button(at, "Soruşturmayı başlat").click().run())
    _ok(at.chat_input(key="husnu_girdi").set_value("Defterde ne var?").run())
    assert at.session_state["oyun"].assistant_chat == []
    assert any("Hüsnü Efendi bir an dalıp gitti" in w.value for w in at.warning)
    assert at.chat_input(key="husnu_girdi").value == "Defterde ne var?"


# ------------------------------------------------------------------ web'de yayın: soru sınırı ve kota
def _start_with(at, sid="nikolas"):
    _ok(_button(_ok(at.run()), "Soruşturmayı başlat").click().run())
    return _ok(at.button(key=f"sorgula_{sid}").click().run())


def test_no_question_limit_locally(app, monkeypatch):
    monkeypatch.delenv("OTURUM_SORU_SINIRI", raising=False)
    at = _start_with(app)
    assert not any("Kalan soru hakkı" in m.value for m in at.sidebar.markdown)


def test_question_limit_is_shared_and_survives_new_game(app, monkeypatch):
    """Hak bitince model çağrılmaz, mesaj kaybolmaz; "Yeni oyun" hakkı geri vermez."""
    monkeypatch.setenv("OTURUM_SORU_SINIRI", "2")
    at = _start_with(app)
    _ok(at.chat_input(key="sorgu_girdi").set_value("Dün gece neredeydiniz?").run())
    _ok(at.chat_input(key="husnu_girdi").set_value("23:30 civarında kim neredeydi?").run())
    assert at.session_state["oyun"].turn == 1 and len(at.session_state["oyun"].assistant_chat) == 1
    _ok(at.chat_input(key="sorgu_girdi").set_value("Bir daha anlatın.").run())
    assert at.session_state["oyun"].turn == 1
    assert any("soru hakkınız doldu" in w.value for w in at.warning)
    assert at.chat_input(key="sorgu_girdi").value == "Bir daha anlatın."
    _ok(at.button(key="yeni_oyun_onay").click().run())
    assert at.session_state["sorulan"] == 2


def test_quota_message_does_not_say_try_again(app, monkeypatch):
    def full(*a, **k):
        raise L.QuotaExceededError("doldu")
    at = _start_with(app)
    monkeypatch.setattr(L._DEFAULT_CLIENT, "generate", full)
    monkeypatch.setattr(L._DEFAULT_CLIENT, "generate_structured", full)
    _ok(at.chat_input(key="sorgu_girdi").set_value("Neredeydiniz?").run())
    assert any("Günlük sorgu hakkı doldu" in w.value for w in at.warning)
    assert not any("tekrar deneyin" in w.value for w in at.warning)
    assert at.session_state["oyun"].turn == 0


@pytest.mark.parametrize("raw", ["0", "-3", "kirk"])
def test_bad_limit_is_not_ignored(monkeypatch, raw):
    from ui.shared import question_limit
    monkeypatch.setenv("OTURUM_SORU_SINIRI", raw)
    with pytest.raises(ValueError):
        question_limit()


def test_secrets_file_is_ignored_and_example_has_no_key():
    assert ".streamlit/secrets.toml" in (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    import tomllib
    example = tomllib.loads((ROOT / ".streamlit" / "secrets.example.toml").read_text(encoding="utf-8"))
    assert example["GEMINI_API_KEY"] == "ANAHTARINIZ" and int(example["OTURUM_SORU_SINIRI"]) > 0

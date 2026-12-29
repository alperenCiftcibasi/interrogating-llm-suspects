"""Pera 1924 · Sirius Oteli Cinayeti: Streamlit oyun arayüzü.

    streamlit run app.py          (LLM_MODE .env'den; geliştirme için mock)

İnce katman: oyun kuralları game/ altında (state, pipeline, scoring). Burada
yalnızca çizim ve oturum durumu var. Oyunun tüm durumu st.session_state'te
TEK bir GameState nesnesi ("oyun"); geri kalan anahtarlar yalnız arayüz
tercihleri (seçili şüpheli, göster seçimi, bekleyen bildirimler).

Gizlilik: oyun ekranı yalnız player_view() / state.held_items() okur. Çözüm
ve gerçek zaman çizelgesi (epilogue_view) yalnız suçlamadan SONRA, skor
ekranında çağrılır (CLAUDE.md kural 1'in tek istisnası).
"""
from __future__ import annotations

import streamlit as st

from game import mock_responses
from game.assistant import ask_assistant
from game.case import describe_ref, epilogue_view, load_case
from game.llm import LLMError, QuotaExceededError, get_llm
from game.pipeline import TurnAborted, regrade, run_accusation, run_turn
from game.scoring import MIN_REASONING_CHARS, PlayerAccusation
from game.state import GameRuleError, GameState
from ui import components as ui
from ui.shared import DEFAULT_VARIANT, dev_selectors, html, question_limit, theme

st.set_page_config(page_title="Pera 1924 · Sirius Oteli", page_icon="🕵", layout="wide",
                   initial_sidebar_state="expanded")

TABS = ["Sorgu", "Kanıt Panosu", "Defter", "Arama", "Hüsnü Efendi"]
CONNECTION_WARNING = "Şüpheli bir an sustu… (bağlantı sorunu, tekrar deneyin)"
HUSNU_WARNING = "Hüsnü Efendi bir an dalıp gitti… (bağlantı sorunu, tekrar deneyin)"
QUOTA_WARNING = ("Günlük sorgu hakkı doldu; şüpheliler saat 11.00'e dek konuşmayacak. "
                 "Elinizdekilerle suçlama yapabilir ya da sonra yeniden gelebilirsiniz.")
LIMIT_WARNING = "Bu ziyaretteki soru hakkınız doldu. Elinizdekilerle suçlama yapabilirsiniz."
LIVE_NOTICE = ("Cevapları yapay zekâ üretir; yazdıklarınız Google Gemini'ye gider ve ürün geliştirmede "
               "kullanılabilir. Gerçek kişisel bilgi yazmayın.")
# Yeni oyunda silinmeyen anahtarlar: geliştirici tercihleri ve harcanan soru hakkı (ui/shared.py).
KEEP_ON_NEW_GAME = ("variant", "husnu_variant", "sorulan")

ss = st.session_state
case = load_case()
llm = get_llm()
if llm.mode == "mock":
    mock_responses.register()  # anlamlı Türkçe örnek cevaplar; ağ yok


# ------------------------------------------------------------------ yardımcılar
def ref_label(ref: str) -> str:
    name, text = describe_ref(case, ref)
    if ref.startswith("clue:"):
        short = " ".join(text.split())
        return f"Defter: {short[:70]}…" if len(short) > 70 else f"Defter: {short}"
    return name


def toast_later(text: str, icon: str | None = None) -> None:
    """st.rerun() sonrası gösterilecek bildirim (rerun anında basılan toast kaybolabilir)."""
    ss.setdefault("toasts", []).append((text, icon))


def flush_toasts() -> None:
    for text, icon in ss.pop("toasts", []):
        st.toast(text, icon=icon)


def new_game() -> None:
    variant = ss.get("variant", DEFAULT_VARIANT)
    for key in list(ss.keys()):
        if key not in KEEP_ON_NEW_GAME:
            del ss[key]
    ss.oyun = GameState.new(case, prompt_variant=variant)
    ss.started = False


def game() -> GameState:
    if "oyun" not in ss:
        new_game()
    return ss.oyun


def spend_question() -> bool:
    """Soru hakkından düşer; hak bittiyse False. Şüpheli ve Hüsnü soruları ortak sayılır, çünkü kota ortaktır."""
    limit = question_limit()
    if limit is not None and ss.get("sorulan", 0) >= limit:
        return False
    ss.sorulan = ss.get("sorulan", 0) + 1
    return True


def warning_for(exc: Exception, default: str) -> str:
    """Kota bittiyse "tekrar deneyin" demek yanıltır: o gün hiçbir deneme sonuç vermez."""
    quota = isinstance(exc, QuotaExceededError) or isinstance(exc.__cause__, QuotaExceededError)
    return QUOTA_WARNING if quota else default


# ------------------------------------------------------------------ geri çağrılar
def select_suspect(sid: str) -> None:
    ss.secili = sid
    ss.sekme = "Sorgu"


def add_to_show(ref: str) -> None:
    current = list(ss.get("goster", []))
    if ref not in current:
        current.append(ref)
    ss.goster = current
    ss.sekme = "Sorgu"
    toast_later(f"Göstermek üzere ayrıldı: {ref_label(ref)}", "📎")


def do_search(location_id: str) -> None:
    state = game()
    try:
        found = state.search(location_id)
    except GameRuleError as exc:
        toast_later(str(exc), "⚠️")
        return
    for eid in found:
        toast_later(f"Aramada bulundu: {case.evidence_by_id(eid).name}", "🔎")
    if not found:
        toast_later(f"{case.location_by_id(location_id).name}: kayda değer bir şey yok.", "🔎")


# ------------------------------------------------------------------ açılış
def opening_screen() -> None:
    view = game().player_view()
    html('<div class="acilis-ust">PERA · 31 KÂNUNUEVVEL 1340</div>'
         f'<div class="acilis-baslik">{ui.escape(view.title)}</div>'
         f'<div class="acilis-alt">{ui.escape(view.place.upper())}</div>')
    html(ui.rule(emerald=True))
    _, mid, _ = st.columns([1, 3, 1])
    with mid:
        html(ui.deco_card(f'<div class="brifing">{ui.paragraphs(view.briefing)}</div>'
                          f'<p class="gosterilen">Göreviniz: {ui.escape(view.player_role)}</p>'))
        if llm.mode == "live":
            st.caption(LIVE_NOTICE)
        if st.button("Soruşturmayı başlat", type="primary", width="stretch"):
            ss.started = True
            st.rerun()


# ------------------------------------------------------------------ kenar çubuğu
def sidebar(state: GameState) -> None:
    with st.sidebar:
        html('<div class="yan-baslik">Pera 1924<br>Sirius Oteli</div><div class="yan-alt">CİNAYET SORUŞTURMASI</div>')
        html(ui.rule())
        html('<div class="sayac">Kalan arama hakkı</div>'
             + ui.search_dots(state.searches_left, case.meta.search_limit))
        html(f'<div class="sayac">Sorgu sayısı: <b>{state.turn}</b></div>')
        if (limit := question_limit()) is not None:
            html(f'<div class="sayac">Kalan soru hakkı: <b>{max(0, limit - ss.get("sorulan", 0))}</b></div>')
        html(ui.rule())
        if state.result is None and ss.get("started"):
            if st.button("Suçlama yap", type="primary", width="stretch"):
                accusation_dialog()
        with st.popover("Yeni oyun", width="stretch"):
            st.write("Bu soruşturma silinir. Emin misiniz?")
            if st.button("Evet, yeni oyun başlat", key="yeni_oyun_onay"):
                new_game()
                st.rerun()
        st.write("")
        with st.expander("Geliştirici", expanded=False):
            dev_selectors(llm.mode)
            st.page_link("pages/1_Prompt_Lab.py", label="Prompt Lab", icon="🔬")


# ------------------------------------------------------------------ şüpheli kartları
def suspect_cards(state: GameState) -> None:
    view = state.player_view()
    cols = st.columns(4)
    for col, s in zip(cols, view.suspects):
        with col:
            html(ui.suspect_card(s.name, s.title, s.card_text, s.appearance, ss.get("secili") == s.id))
            st.button("Sorgula", key=f"sorgula_{s.id}", on_click=select_suspect, args=(s.id,),
                      width="stretch", type="primary" if ss.get("secili") == s.id else "secondary")


# ------------------------------------------------------------------ sekmeler
def interrogation_tab(state: GameState) -> None:
    sid = ss.get("secili")
    if not sid:
        html('<p class="bos">Yukarıdan bir şüpheli seçip «Sorgula»ya basın.</p>')
        return
    suspect = case.suspect_by_id(sid)
    lines = [ln for ln in state.transcripts if ln.suspect_id == sid]
    last_mood = next((ln.duygu for ln in reversed(lines) if ln.speaker == "supheli"), None)
    html(ui.interrogation_header(suspect.name, last_mood))

    with st.container(height=430, border=False):
        if not lines:
            html(f'<p class="bos">{ui.escape(suspect.name)} karşınızda oturuyor. İlk sorunuzu sorun.</p>')
        for ln in lines:
            if ln.speaker == "oyuncu":
                with st.chat_message("Komiser", avatar=ui.avatar_svg("Komiser", emerald=True)):
                    if ln.shown:
                        html('<span class="gosterilen">Gösterilen: '
                             + ui.escape(", ".join(ref_label(r) for r in ln.shown)) + "</span>")
                    st.markdown(ln.text)
            else:
                with st.chat_message(suspect.name, avatar=ui.avatar_svg(suspect.name)):
                    st.markdown(ln.text)

    held = state.held_refs()
    # Widget anahtarı ancak widget çizilmeden ÖNCE değiştirilebilir: başarılı turdan
    # sonra seçimi temizleme isteği bir bayrakla bir sonraki çizime taşınır.
    keep = [] if ss.pop("goster_temizle", False) else ss.get("goster", [])
    ss.goster = [r for r in keep if r in held]  # elde olmayan seçili kalmasın
    st.multiselect("Göster", held, key="goster", format_func=ref_label,
                   placeholder="Göstermek istediğiniz kanıt ya da defter kaydı (isteğe bağlı)")
    if warning := ss.pop("baglanti_uyarisi", None):
        st.warning(warning)
    if restore := ss.pop("geri_yukle", None):
        ss.sorgu_girdi = restore  # tur harcanmadı: mesaj kutuya geri döner
    message = st.chat_input(f"{suspect.name} adlı şüpheliye sorunuz…", key="sorgu_girdi")
    if message and message.strip():
        ask(state, sid, message.strip(), list(ss.get("goster", [])))


def ask(state: GameState, sid: str, message: str, attached: list[str]) -> None:
    name = case.suspect_by_id(sid).name
    if not spend_question():
        ss.geri_yukle, ss.baglanti_uyarisi = message, LIMIT_WARNING
        st.rerun()
    try:
        with st.spinner(f"{name} düşünüyor…"):
            turn = run_turn(state, sid, message, attached, llm=llm)
    except (TurnAborted, LLMError) as exc:
        if isinstance(exc, TurnAborted):
            ss.son_tur = exc.turn  # Prompt Lab yarım kalan zinciri de gösterir
        # Tur harcanmaz: pipeline durumu turun başına geri aldı. Mesaj ve seçim kalır.
        ss.geri_yukle = message
        ss.baglanti_uyarisi = warning_for(exc, CONNECTION_WARNING)
        ss.son_hata = f"{type(exc).__name__}: {str(exc)[:200]}"
        st.rerun()
    ss.goster_temizle = True
    ss.son_tur = turn  # Prompt Lab: son turun zinciri
    ss.pop("son_hata", None)
    for cid in turn.clues_learned:
        toast_later(f"Deftere yeni kayıt: {case.clue_by_id(cid).notebook}", "📓")
    if turn.new_layers:
        # Katman numarası BİLEREK yok: kaç katman olduğu oyunun yapısını ele verir.
        toast_later(f"{ui.genitive(name)} savunmasında bir çatlak…", "💎")
    st.rerun()


def evidence_tab(state: GameState) -> None:
    view = state.player_view()
    cols = st.columns(3)
    for i, ev in enumerate(view.evidence):
        with cols[i % 3]:
            html(ui.evidence_card(ev.name, ev.description, "Aramada bulundu" if ev.from_search else "",
                                  "bulunan" if ev.from_search else ""))
            ref = f"evidence:{ev.id}"
            st.button("Sorguda göster", key=f"goster_{ev.id}", on_click=add_to_show, args=(ref,),
                      width="stretch", disabled=ref in ss.get("goster", []))


def notebook_tab(state: GameState) -> None:
    view = state.player_view()
    if not view.notebook:
        html('<p class="bos">Defter boş. Şüphelilerin ağzından kaçan önemli sözler buraya yazılır.</p>')
        return
    for entry in view.notebook:
        html(ui.notebook_entry(entry.source_name, entry.text, state.learned_at.get(entry.clue_id)))
        st.button("Sorguda göster", key=f"goster_{entry.clue_id}", on_click=add_to_show,
                  args=(f"clue:{entry.clue_id}",), disabled=f"clue:{entry.clue_id}" in ss.get("goster", []))


def search_tab(state: GameState) -> None:
    view = state.player_view()
    html(f'<p>Kalan arama hakkınız: <b>{state.searches_left}</b>. Her yer bir kez aranabilir; '
         "hakkı dikkatli kullanın.</p>")
    for loc in view.locations:
        card, button = st.columns([5, 1], vertical_alignment="center")
        with card:
            if loc.searched:
                html(ui.evidence_card(loc.name, loc.text or "", "Arandı", "aranmis"))
                for eid in loc.found:
                    ev = case.evidence_by_id(eid)
                    html(ui.evidence_card(ev.name, ev.description, "Bulundu", "bulunan"))
            else:
                html(ui.evidence_card(loc.name, "Henüz aranmadı.", "", "yer"))
        with button:
            st.button("Arat", key=f"arat_{loc.id}", on_click=do_search, args=(loc.id,),
                      disabled=loc.searched or state.searches_left == 0, width="stretch")


def husnu_tab(state: GameState) -> None:
    html(ui.deco_card("<h3>Hüsnü Efendi</h3><p>Merkezin sivil polisi. Tutanakları, kanıtları ve defterinizi "
                      "karıştırıp size kayıtları getirir. Hükmü sizin yerinize vermez. Onunla konuşmak "
                      "sorgu sayılmaz.</p>", "zumrut"))
    with st.container(height=430, border=False):
        if not state.assistant_chat:
            html('<p class="bos">Bir soru sorun: «23:30 civarında kim neredeydi?», '
                 "«Rauf Bey Nikolas hakkında ne söylemişti?»</p>")
        for line in state.assistant_chat:
            with st.chat_message("Komiser", avatar=ui.avatar_svg("Komiser", emerald=True)):
                st.markdown(line.question)
            with st.chat_message("Hüsnü Efendi", avatar=ui.avatar_svg("Hüsnü Efendi", emerald=True)):
                st.markdown(line.answer)
                if line.sources:
                    # Kaynak etiketlerini KOD üretir (araç sonuçlarından), model değil.
                    html(ui.sources_list(line.sources))
    if warning := ss.pop("husnu_uyarisi", None):
        st.warning(warning)
    if restore := ss.pop("husnu_geri_yukle", None):
        ss.husnu_girdi = restore
    question = st.chat_input("Hüsnü Efendi'ye sorunuz…", key="husnu_girdi")
    if question and question.strip():
        ask_husnu(state, question.strip())


def ask_husnu(state: GameState, question: str) -> None:
    if not spend_question():
        ss.husnu_geri_yukle, ss.husnu_uyarisi = question, LIMIT_WARNING
        st.rerun()
    try:
        with st.spinner("Hüsnü Efendi tutanakları karıştırıyor…"):
            result = ask_assistant(state, question, llm=llm, variant=ss.get("husnu_variant", "v2"))
    except LLMError as exc:  # soru kaydedilmedi; kutuya geri döner
        ss.husnu_geri_yukle = question
        ss.husnu_uyarisi = warning_for(exc, HUSNU_WARNING)
        ss.son_hata = f"{type(exc).__name__}: {str(exc)[:200]}"
        st.rerun()
    ss.son_husnu = result  # Prompt Lab: araç izi
    ss.pop("son_hata", None)
    st.rerun()


# ------------------------------------------------------------------ suçlama
@st.dialog("Suçlama", width="large")
def accusation_dialog() -> None:
    state = game()
    view = state.player_view()
    names = {s.id: s.name for s in view.suspects}
    st.markdown("Katili, yöntemi ve motifi seçin; neden bu sonuca vardığınızı yazın.")
    culprit = st.selectbox("Katil", list(names), format_func=names.get, index=None, placeholder="Seçin")
    method = st.selectbox("Yöntem", [o.id for o in view.methods], index=None, placeholder="Seçin",
                          format_func={o.id: o.text for o in view.methods}.get)
    motive = st.selectbox("Motif", [o.id for o in view.motives], index=None, placeholder="Seçin",
                          format_func={o.id: o.text for o in view.motives}.get)
    reasoning = st.text_area("Gerekçeniz", height=180, key="gerekce",
                             placeholder="Hangi kanıt ve ifadeler sizi bu sonuca götürdü? Saatleri, "
                                         "çelişkileri ve diğerlerini neden elediğinizi yazın.")
    n = len(" ".join(reasoning.split()))
    st.caption(f"{n} karakter" + ("" if n >= MIN_REASONING_CHARS else f" (en az {MIN_REASONING_CHARS})"))
    sure = st.checkbox("Suçlama geri alınamaz; soruşturma burada biter. Eminim.")
    ready = all([culprit, method, motive, sure]) and n >= MIN_REASONING_CHARS
    if st.button("Suçlamayı yap", type="primary", disabled=not ready):
        acc = PlayerAccusation(culprit=culprit, method=method, motive=motive, reasoning=reasoning)
        # Değerlendirme alınamasa da suçlama kaydedilir; gerekçe puanı "bekliyor"
        # olur ve skor ekranında "Yeniden değerlendir" çıkar (pipeline.run_accusation).
        with st.spinner("Gerekçeniz değerlendiriliyor…"):
            run_accusation(state, acc, llm=llm)
        st.rerun()


# ------------------------------------------------------------------ skor ve epilog
def score_screen(state: GameState) -> None:
    r = state.result
    assert r is not None
    view = state.player_view()
    sc = case.accusation.scoring
    names = {s.id: s.name for s in view.suspects}
    methods = {o.id: o.text for o in view.methods}
    motives = {o.id: o.text for o in view.motives}

    html('<div class="acilis-ust">SORUŞTURMA KAPANDI</div>')
    html(f'<div class="skor-toplam">{r.total}<small> / {r.max_total}</small></div>')
    if r.grade_pending:
        html('<p class="gosterilen" style="text-align:center">Gerekçe puanı henüz eklenmedi.</p>')
    html(ui.rule(emerald=True))
    left, right = st.columns([3, 2])
    with left:
        st.markdown("### Puan dağılımı")
        reasoning_row = (ui.stat_row("Gerekçe", "değerlendirilmeyi bekliyor") if r.grade_pending else
                         ui.score_row("Gerekçe", r.reasoning_points, sc.reasoning, None,
                                      f"({len(r.matched_rubric)}/{r.rubric_size} akıl yürütme adımı)"))
        html(ui.score_row(f"Katil: {names[r.accusation.culprit]}", r.culprit_points, sc.culprit, r.culprit_ok)
             + ui.score_row(f"Yöntem: {methods[r.accusation.method]}", r.method_points, sc.method, r.method_ok)
             + ui.score_row(f"Motif: {motives[r.accusation.motive]}", r.motive_points, sc.motive, r.motive_ok)
             + reasoning_row)
        st.markdown("### Değerlendiricinin notu")
        if r.grade_pending:
            st.warning("Gerekçeniz şu an değerlendirilemedi. Puanınız eksik değil, bekliyor.")
            if st.button("Yeniden değerlendir", type="primary"):
                with st.spinner("Gerekçeniz yeniden değerlendiriliyor…"):
                    regrade(state, llm=llm)
                st.rerun()
        else:
            html(ui.deco_card(f"<p>{ui.escape(r.feedback or '')}</p>"))
            st.caption(f"Notlayan model: {r.grader_model}")
    with right:
        st.markdown("### İstatistikler")
        s = state.stats()
        html(ui.stat_row("Sorgu sayısı", str(s["queries"]))
             + ui.stat_row("Açılan katman", f'{s["layers_opened"]} / {s["layers_total"]}')
             + ui.stat_row("Defter kaydı", f'{s["clues_learned"]} / {s["clues_total"]}')
             + ui.stat_row("Kullanılan arama", f'{s["searches_used"]} / {s["search_limit"]}'))

    # EPİLOG: çözüm yalnız burada, oyun bittikten sonra (CLAUDE.md kural 1 istisnası).
    epi = epilogue_view(case)
    html(ui.rule())
    st.markdown("## Epilog: o gece gerçekte ne oldu?")
    html(ui.deco_card(f"<h3>{ui.escape(epi.culprit_name)}</h3>"
                      f'<p class="gosterilen">{ui.escape(epi.method)} · {ui.escape(epi.motive)}</p>'
                      + ui.paragraphs(epi.summary), "zumrut"))
    # Eksik maddeleri model değil KOD gösterir: deterministik, modelin üslubundan bağımsız.
    if not r.grade_pending and r.missed_rubric:
        st.markdown("### Gözden kaçan akıl yürütmeler")
        points = {item.id: item.point for item in epi.rubric}
        html('<div class="cizelge">' + "".join(f"<div>{ui.escape(points[m])}</div>" for m in r.missed_rubric)
             + "</div>")
    st.markdown("### Gerçek zaman çizelgesi")
    html('<div class="cizelge">' + "".join(f"<div>{ui.escape(t)}</div>" for t in epi.true_timeline) + "</div>")
    st.write("")
    if st.button("Yeni oyun", type="primary"):
        new_game()
        st.rerun()


# ------------------------------------------------------------------ ana akış
def main() -> None:
    theme()
    state = game()
    flush_toasts()
    if not ss.get("started"):
        opening_screen()
        return
    sidebar(state)
    if state.result is not None:
        score_screen(state)
        return
    suspect_cards(state)
    html(ui.rule())
    ss.setdefault("sekme", TABS[0])
    tabs = st.tabs(TABS, key="sekme", on_change="rerun")
    with tabs[0]:
        interrogation_tab(state)
    with tabs[1]:
        evidence_tab(state)
    with tabs[2]:
        notebook_tab(state)
    with tabs[3]:
        search_tab(state)
    with tabs[4]:
        husnu_tab(state)


main()

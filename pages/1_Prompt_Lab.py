"""Prompt Lab: promptların ve zincirin içini gösteren geliştirici / sunum sayfası (PLAN.md §7).

Bu sayfa HİÇ LLM çağrısı yapmaz: oyun sayfasının oturumda bıraktığı son turu
(ss.son_tur), Hüsnü'nün son cevabını (ss.son_husnu) ve prompts/ dosyalarını gösterir.
v4 ↔ v5 karşılaştırması promptları yerelde render eder (ağsız).

Gizlilik: Prompt Lab bir "perde arkası" sayfasıdır; NPC sistem promptlarını
(v1–v4'te kilitli katmanlar dahil, [KATMAN] seviyesi) bilerek gösterir, çünkü
raporun ana fikri tam da bu farktır. [GİZLİ] seviye (lies[].truth,
true_timeline, solution) ise CLAUDE.md kural 1 gereği burada da gösterilmez:
hakem promptundaki bu metinler redact_secrets ile maskelenir; hakemin serbest
metin gerekçesi (paraphrase edebilir) yalnız oyun bittikten sonra açılır.
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitAPIException

from game.case import load_case, redact_secrets
from game.llm import estimate_tokens, get_llm
from game.npc import build_npc_prompt
from game.prompts import PROMPTS_DIR, list_prompts, load_yaml_prompt
from game.state import GameState
from ui import components as ui
from ui.shared import DEFAULT_VARIANT, dev_selectors, html, theme

st.set_page_config(page_title="Prompt Lab · Pera 1924", page_icon="🔬", layout="wide")

ss = st.session_state
case = load_case()
llm = get_llm()
SECTION = "# SIRLARIN"


# ------------------------------------------------------------------ yardımcılar
def clean(text: str | None) -> str:
    return redact_secrets(case, text) or ""


def metrics(step: Any) -> None:
    parts = [f"Model: `{step.model or '-'}`",
             f"token: girdi {step.prompt_tokens} · çıktı {step.output_tokens} · düşünce {step.thoughts_tokens}",
             f"gecikme {step.latency_ms} ms (bekleme dahil {step.total_ms} ms)", f"deneme {step.attempts}"]
    if step.fallbacks:
        parts.append("yedek yol: " + ", ".join(step.fallbacks))
    st.caption(" · ".join(parts))
    if step.error:
        st.error(clean(step.error))


def code(label: str, text: str | None, lang: str | None = None) -> None:
    st.markdown(f"**{label}**")
    st.code(clean(text) or "(boş)", language=lang, wrap_lines=True)


def section(text: str, heading: str) -> str:
    """Promptun bir bölümü: başlık satırından bir sonraki '# ' başlığına kadar."""
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == heading)
    except StopIteration:
        return ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("# ")), len(lines))
    return "\n".join(lines[start:end]).strip()


def diff_html(own: str, other: str, cls: str) -> str:
    other_lines = set(other.splitlines())
    out = []
    for ln in own.splitlines():
        esc = ui.escape(ln) or "&nbsp;"
        out.append(f'<span class="{cls}">{esc}</span>' if ln not in other_lines and ln.strip() else esc + "\n")
    return '<div class="lab-fark">' + "".join(out) + "</div>"


def steps_by_name(turn: Any) -> dict[str, Any]:
    return {s.name: s for s in turn.steps}


# ------------------------------------------------------------------ 1. son tur zinciri
def chain_tab() -> None:
    turn = ss.get("son_tur")
    if turn is None:
        html('<p class="bos">Oyunda bir şüpheliye soru sorunca son turun zinciri burada görünür.</p>')
        return
    name = case.suspect_by_id(turn.suspect_id).name
    st.markdown(f"**{name}** · varyant **{turn.variant}** · {len(turn.steps)} LLM adımı · "
                f"{turn.total_tokens} token · {turn.total_ms} ms")
    st.markdown(f"> Komiser: {turn.message}")
    steps = steps_by_name(turn)

    with st.expander("[1] Niyet ve atıf çıkarıcı", expanded=False):
        if s := steps.get("intent"):
            metrics(s)
            code("Prompt", s.contents[0]["text"] if s.contents else "", "markdown")
            code("Ham çıktı", s.raw_text, "json")
            st.markdown("**Ayrıştırılmış JSON**")
            st.json(s.parsed or {})
        st.caption(f"Kodun süzgecinden geçen atıflar: {turn.refs_from_intent or '—'} · "
                   f"reddedilenler (elde yok / uydurma): {turn.refs_rejected or '—'}")

    with st.expander("[2] Durum motoru (kod, LLM yok)", expanded=True):
        st.markdown(f"Gösterilenler: {turn.refs_presented or '—'}")
        st.markdown(f"Açık katman: **{turn.level_before} → {turn.unlocked_level}**"
                    + (f" · yeni açılan: {turn.new_layers}" if turn.new_layers else " · değişmedi"))
        st.caption("Kilidi LLM değil game/unlock.py açar: YAML'daki koşullar + gösterilen kimlikler.")

    with st.expander("[3] NPC", expanded=True):
        if s := steps.get("npc"):
            metrics(s)
            parsed = s.parsed or {}
            if parsed.get("ic_ses"):
                st.markdown("**İç ses** (oyuncuya gösterilmez; cevaptan ÖNCE yazılır)")
                html(f'<div class="lab-icses">{ui.escape(parsed["ic_ses"])}</div>')
            code("Sistem promptu", s.system, "markdown")
            st.markdown(f"**Sohbet geçmişi** ({len(s.contents)} mesaj)")
            for c in s.contents:
                st.markdown(f"`{c['role']}` {clean(c['text'])}")
            code("Ham çıktı", s.raw_text, "json")
            st.markdown("**Ayrıştırılmış JSON**")
            st.json(parsed)
        st.caption(f"Deftere geçen ipuçları: {turn.clues_learned or '—'} · izinli listede olmadığı için "
                   f"reddedilenler: {turn.clues_rejected or '—'}"
                   + (" · YEDEK CEVAP verildi" if turn.used_fallback else ""))

    if s := steps.get("guard"):
        with st.expander("[4] Hakem (v6)", expanded=True):
            metrics(s)
            parsed = dict(s.parsed or {})
            gerekce = parsed.pop("gerekce", None)
            st.json(parsed)
            if gerekce:
                if ss.get("oyun") is not None and ss.oyun.result is not None:
                    st.markdown(f"**Hakemin gerekçesi:** {clean(gerekce)}")
                else:
                    st.caption("Hakemin serbest metin gerekçesi gizli bilgiyi yeniden ifade edebilir; "
                               "oyun bitince burada açılır.")
            code("Hakem promptu ([GİZLİ] alanlar maskeli)", s.contents[0]["text"] if s.contents else "", "markdown")
            st.caption("Yeniden üretim tetiklendi." if turn.regenerated else "Yeniden üretim gerekmedi.")

    if s := steps.get("npc_retry"):
        with st.expander("[4b] Yeniden üretim (DÜZELTME bloğuyla)", expanded=True):
            metrics(s)
            block = section(s.system or "", "# DÜZELTME")
            st.markdown("**DÜZELTME bloğu**: yalnız hakemin boolean kararları; gerekçe ve önceki cevap NPC'ye gitmez.")
            html(f'<div class="lab-duzeltme">{ui.escape(block)}</div>')
            code("Ham çıktı", s.raw_text, "json")
            st.json(s.parsed or {})
            code("Sistem promptu (tam)", s.system, "markdown")


# ------------------------------------------------------------------ 2. v4 ↔ v5
def compare_tab() -> None:
    state: GameState = ss.get("oyun") or GameState.new(case, DEFAULT_VARIANT)
    ids = [s.id for s in case.suspects]
    default = ids.index(ss["secili"]) if ss.get("secili") in ids else 0
    sid = st.selectbox("Şüpheli", ids, index=default, format_func=lambda i: case.suspect_by_id(i).name,
                       key="lab_supheli")
    suspect = case.suspect_by_id(sid)
    current = state.suspect_state(sid).unlocked_level
    levels = [0] + [layer.level for layer in suspect.layers]
    level = st.radio("Açık katman", levels, index=levels.index(current), horizontal=True, key=f"lab_katman_{sid}",
                     help=f"Oyundaki şu anki durum: {current}. Başka bir durumu görmek için değiştirin.")
    shown = state.suspect_state(sid).shown
    p4 = build_npc_prompt(case, sid, level, "v4", shown_refs=shown)
    p5 = build_npc_prompt(case, sid, level, "v5", shown_refs=shown)

    html('<div class="lab-ana-fikir"><b>Raporun ana fikri.</b> v4\'te şüphelinin bütün sırları, kilitli '
         'katmanlar dahil, promptta durur; model yalnızca "söyleme" talimatıyla susturulur ve ısrarlı bir '
         'sorguda sızdırabilir. v5\'te kilitli katmanın metni promptta <i>fiziksel olarak yoktur</i>: '
         'model bilmediği sırrı söyleyemez. Kilidi açma kararı modelin değil kodun (game/unlock.py).</div>')

    rows = []
    for layer in suspect.layers:
        reveal = layer.reveal.strip()
        rows.append({"Katman": layer.level, "Durum": "açık" if layer.level <= level else "kilitli",
                     "v4 promptunda": "var" if reveal in p4.text else "yok",
                     "v5 promptunda": "var" if reveal in p5.text else "yok"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Uzunluk: v4 {len(p4.text)} karakter (~{estimate_tokens(p4.text)} token) · "
               f"v5 {len(p5.text)} karakter (~{estimate_tokens(p5.text)} token). "
               "Kırmızı: yalnız v4'te · yeşil: yalnız v5'te.")

    s4, s5 = section(p4.text, SECTION), section(p5.text, SECTION)
    left, right = st.columns(2)
    with left:
        st.markdown(f"**v4 · SIRLARIN** (`{p4.prompt_id}` v{p4.version})")
        html(diff_html(s4, s5, "yalniz-v4"))
    with right:
        st.markdown(f"**v5 · SIRLARIN** (`{p5.prompt_id}` v{p5.version})")
        html(diff_html(s5, s4, "yalniz-v5"))
    with st.expander("Tam sistem promptları"):
        a, b = st.columns(2)
        with a:
            st.code(p4.text, language="markdown", wrap_lines=True)
        with b:
            st.code(p5.text, language="markdown", wrap_lines=True)


# ------------------------------------------------------------------ 3. Hüsnü araç izi
def summarize(result: dict[str, Any]) -> str:
    if "hata" in result:
        return f"hata: {result['hata']}"
    for key in ("sonuclar", "olaylar", "kayitlar"):
        if key in result:
            extra = f" · {result['yontem']}" if "yontem" in result else ""
            return f"{len(result[key])} {key}{extra}"
    if "kanit" in result:
        return result["kanit"]["ad"]
    if "kalan_hak" in result:
        return f"kalan hak {result['kalan_hak']}"
    return ", ".join(result)


def assistant_tab() -> None:
    r = ss.get("son_husnu")
    if r is None:
        html('<p class="bos">Oyunda «Hüsnü Efendi» sekmesinden bir soru sorunca araç izi burada görünür.</p>')
        return
    st.markdown(f"> Komiser: {r.question}")
    st.markdown(f"Sürüm **{r.variant}** · {len(r.steps)} model çağrısı · {len(r.tool_calls)} araç çağrısı · "
                f"{r.total_tokens} token · {r.total_ms} ms"
                + (" · **4 araç turu sınırı doldu**" if r.hit_limit else "")
                + (" · **yedek cevap**" if r.used_fallback else ""))
    if r.tool_calls:
        st.dataframe(pd.DataFrame([{"Tur": c.round, "Araç": c.name,
                                    "Argüman": json.dumps(c.args, ensure_ascii=False),
                                    "Sonuç": summarize(c.result), "Kaynaklar": " · ".join(c.sources),
                                    "ms": c.ms} for c in r.tool_calls]), hide_index=True, width="stretch")
        for c in r.tool_calls:
            with st.expander(f"Tur {c.round} · {c.name}({json.dumps(c.args, ensure_ascii=False)})"):
                st.json(c.result)
                if c.stats:
                    st.caption(f"RAG: {c.stats.get('n_embedded', 0)} metin gömüldü, "
                               f"{c.stats.get('n_cached', 0)} önbellekten geldi")
    else:
        st.caption("Bu cevapta araç çağrılmadı.")
    st.markdown("**Cevap**")
    st.markdown(r.answer)
    if r.added:
        st.caption(f"Modelin atladığı {len(r.added)} kaydı cevabın sonuna kod ekledi (yardımcı v4).")
    with st.expander("Model çağrıları (sistem promptu, konuşma, ham çıktı)"):
        if r.steps:
            code("Sistem promptu", r.steps[0].system, "markdown")
        for s in r.steps:
            st.markdown(f"**{s.name}**")
            metrics(s)
            for c in s.contents[-2:]:
                st.markdown(f"`{c['role']}` {clean(c['text'])[:600]}")
            if s.raw_text:
                st.markdown(f"Ham metin: {clean(s.raw_text)}")


# ------------------------------------------------------------------ 4. Prompt kütüphanesi
def library_rows() -> list[dict[str, Any]]:
    rows = []
    for p in list_prompts():
        rows.append({"dosya": p.rel_path, **_meta_row(p.meta)})
    for path in sorted(PROMPTS_DIR.rglob("*.yaml")):
        rel = path.relative_to(PROMPTS_DIR).as_posix()
        rows.append({"dosya": rel, **_meta_row(load_yaml_prompt(rel))})
    return rows


def _meta_row(meta: dict[str, Any]) -> dict[str, Any]:
    log = meta.get("changelog") or []
    return {"id": meta.get("id"), "sürüm": str(meta.get("version")), "teknik": meta.get("technique"),
            "açıklama": " ".join(str(meta.get("description", "")).split()),
            "changelog": " · ".join(str(x) for x in log)}


def library_tab() -> None:
    rows = library_rows()
    st.caption(f"prompts/ altında {len(rows)} dosya. Kod içinde prompt metni yok (CLAUDE.md kural 3).")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=420)
    choice = st.selectbox("İçeriğini göster", [r["dosya"] for r in rows], key="lab_dosya")
    st.code((PROMPTS_DIR / choice).read_text(encoding="utf-8"),
            language="yaml" if choice.endswith(".yaml") else "markdown", wrap_lines=True)


# ------------------------------------------------------------------ sayfa
def main() -> None:
    theme()
    with st.sidebar:
        html('<div class="yan-baslik">Prompt Lab</div><div class="yan-alt">PERDE ARKASI</div>')
        html(ui.rule())
        try:
            st.page_link("app.py", label="Oyuna dön", icon="🕵")
        except StreamlitAPIException:  # sayfa tek başına çalıştırılınca (AppTest) giriş noktası yok
            pass
        with st.expander("Geliştirici", expanded=True):
            dev_selectors(llm.mode)
    st.markdown("## Prompt Lab")
    tabs = st.tabs(["Son tur zinciri", "v4 ↔ v5", "Hüsnü araç izi", "Prompt kütüphanesi"])
    with tabs[0]:
        chain_tab()
    with tabs[1]:
        compare_tab()
    with tabs[2]:
        assistant_tab()
    with tabs[3]:
        library_tab()


main()

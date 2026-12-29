"""Oyun sayfası ile Prompt Lab'in ORTAK Streamlit parçaları (tema, geliştirici seçicileri).

Varyant seçimi neden iki anahtarla tutulur? Streamlit çok sayfalı uygulamada
bir widget'ın durumunu, o widget'ın çizilmediği sayfaya geçince siler. Seçimin
sayfalar arasında kalıcı olması için asıl değer widget OLMAYAN bir anahtarda
("variant", "husnu_variant") durur; widget ("_w_variant") her çizimde ondan
doldurulur ve değişince geri yazar. Böylece iki sayfadaki seçici aynı değeri gösterir.
"""
from __future__ import annotations

import os

import streamlit as st

from game.assistant import ASSISTANT_VARIANTS, DEFAULT_ASSISTANT_VARIANT
from game.npc import DEFAULT_VARIANT
from ui import components as ui

VARIANTS = ["v1", "v2", "v3", "v4", "v5", "v6", "v6.1", "v6.2"]
VARIANT_HELP = ("v1 sıfır atış … v4 JSON · v5 bilgi kilitleme · v6 + hakem korumalı. Ablasyon için. "
                "v6.1 ve v6.2: optimizasyon döngüleri; oyun v6.2 ile oynanır.")
ASSISTANT_HELP = "v1: rol + araç listesi · v2: + araç seçme kuralları, dayanak, kaynak, çözüm sınırı."


LIMIT_ENV = "OTURUM_SORU_SINIRI"


def question_limit() -> int | None:
    """Web'de bir ziyaretçinin (tarayıcı oturumunun) sorabileceği en çok soru. Yerelde ayarlanmaz: sınır yok.

    Neden var? Herkese açık sayfada bütün ziyaretçiler TEK API anahtarının günlük kotasını paylaşır; bir kişi
    hepsini bitirebilirdi. Bu bir adil paylaşım ayarıdır, güvenlik duvarı değildir: sayfayı yenileyen yeni oturum
    alır. Asıl tavan LIMIT_<MODEL> ve Google'ın kendi kotasıdır. Hatalı değer sessizce yutulmaz, sayfa hata verir."""
    raw = os.getenv(LIMIT_ENV, "").strip()
    if not raw:
        return None
    if not raw.isdigit() or int(raw) == 0:
        raise ValueError(f"{LIMIT_ENV} pozitif bir tam sayı olmalı, {raw!r} verildi.")
    return int(raw)


def theme() -> None:
    st.markdown(f"<style>{ui.THEME_CSS.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


def html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def _sync_variant() -> None:
    ss = st.session_state
    ss.variant = ss._w_variant
    if "oyun" in ss:
        ss.oyun.prompt_variant = ss.variant


def _sync_assistant() -> None:
    st.session_state.husnu_variant = st.session_state._w_husnu


def dev_selectors(llm_mode: str) -> None:
    """Kenar çubuğundaki "Geliştirici" bölümü; iki sayfada da aynı."""
    ss = st.session_state
    if "variant" not in ss:
        ss.variant = ss.oyun.prompt_variant if "oyun" in ss else DEFAULT_VARIANT
    ss.setdefault("husnu_variant", DEFAULT_ASSISTANT_VARIANT)
    ss._w_variant, ss._w_husnu = ss.variant, ss.husnu_variant
    st.selectbox("NPC prompt varyantı", VARIANTS, key="_w_variant", on_change=_sync_variant, help=VARIANT_HELP)
    st.selectbox("Hüsnü Efendi prompt sürümü", ASSISTANT_VARIANTS, key="_w_husnu", on_change=_sync_assistant,
                 help=ASSISTANT_HELP)
    st.caption(f"LLM_MODE: **{llm_mode}**" + (" (ağsız örnek cevaplar)" if llm_mode == "mock" else ""))
    if err := ss.get("son_hata"):
        st.caption(f"Son hata: {err}")

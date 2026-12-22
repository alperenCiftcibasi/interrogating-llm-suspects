"""Arayüz parçaları: HTML üreten saf fonksiyonlar (Streamlit'e bağımlı değil, test edilebilir).

Kural: vakadan ya da modelden gelen HER metin html.escape'ten geçer. Kartlar
st.markdown(unsafe_allow_html=True) ile basılır; kaçışsız bir model cevabı
sayfaya HTML/JS sokabilirdi. Model cevabı zaten burada değil, st.chat_message
içinde düz Markdown olarak basılır.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

THEME_CSS = Path(__file__).with_name("theme.css")

# Rozet baş harflerinde atlanan unvanlar ("Prenses Vera Obolenskaya" → "VO")
_TITLES = {"prenses", "madam", "madame", "bey", "efendi", "hanım", "paşa", "monsieur", "mösyö"}
_BACK_VOWELS, _FRONT_VOWELS = set("aıouâ"), set("eiöüéèêîû")


def initials(name: str) -> str:
    words = [w for w in name.split() if w.casefold() not in _TITLES]
    return "".join(w[0] for w in words[:2]).upper() or name[:1].upper()


def genitive(name: str) -> str:
    """Türkçe tamlayan eki, kesme işaretiyle: Vafiadis'in, Duval'ın, Obolenskaya'nın, Bey'in.

    Son ünlüye göre büyük ünlü uyumu (ı/i/u/ü); ünlüyle biten adda kaynaştırma n'si.
    Yabancı adlarda ünlü harf yazımına göre karar verilir (é, î gibi işaretliler dahil).
    """
    low = name.casefold()
    last = next((ch for ch in reversed(low) if ch in _BACK_VOWELS | _FRONT_VOWELS), "e")
    if last in "aıâ":
        v = "ı"
    elif last in "ou":
        v = "u"
    elif last in "öü":
        v = "ü"
    else:
        v = "i"
    return f"{name}'{'n' if low[-1] in _BACK_VOWELS | _FRONT_VOWELS else ''}{v}n"


def avatar_svg(name: str, emerald: bool = False) -> str:
    """st.chat_message avatarı: baş harfli yuvarlak altın rozet (SVG metni, görsel dosyası yok)."""
    fill, ring, ink = ("#1f5e4a", "#c9a45c", "#efe6d2") if emerald else ("#c9a45c", "#1f5e4a", "#17130f")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
        f'<circle cx="32" cy="32" r="30" fill="{fill}" stroke="{ring}" stroke-width="3"/>'
        f'<circle cx="32" cy="32" r="25" fill="none" stroke="{ink}" stroke-opacity=".35" stroke-width="1"/>'
        f'<text x="32" y="40" text-anchor="middle" font-family="Georgia, serif" font-size="22" '
        f'fill="{ink}">{escape(initials(name))}</text></svg>'
    )


def paragraphs(text: str) -> str:
    """YAML'daki çok satırlı metni (boş satırla ayrılmış paragraflar) <p>'lere çevirir."""
    paras = [" ".join(p.split()) for p in text.strip().split("\n\n") if p.strip()]
    return "".join(f"<p>{escape(p)}</p>" for p in paras)


def deco_card(inner_html: str, extra_class: str = "") -> str:
    return f'<div class="deco-kart {extra_class}">{inner_html}<span class="kose-alt"></span></div>'


def rule(emerald: bool = False) -> str:
    return f'<div class="deco-cizgi{" zumrut" if emerald else ""}"></div>'


def suspect_card(name: str, title: str, card_text: str, appearance: str, selected: bool) -> str:
    # Bilerek YOK: açık katman sayısı / toplam katman. Oyunun yapısını ele verir.
    return (
        f'<div class="supheli{" secili" if selected else ""}">'
        f'<span class="rozet">{escape(initials(name))}</span>'
        f'<div class="ad">{escape(name)}</div>'
        f'<div class="unvan">{escape(title)}</div>'
        f'<div class="kart-metin">{escape(" ".join(card_text.split()))}</div>'
        f'<div class="gorunus">{escape(" ".join(appearance.split()))}</div>'
        "</div>"
    )


def evidence_card(name: str, description: str, label: str = "", extra_class: str = "") -> str:
    tag = f'<span class="etiket">{escape(label)}</span>' if label else ""
    return (f'<div class="kanit {extra_class}">{tag}<div class="baslik">{escape(name)}</div>'
            f'<div class="aciklama">{escape(" ".join(description.split()))}</div></div>')


def notebook_entry(source_name: str, text: str, turn: int | None) -> str:
    when = f' <span class="tur">· {turn}. sorguda</span>' if turn else ""
    return (f'<div class="defter"><span class="kaynak">{escape(source_name)}</span>{when}'
            f'<div>{escape(" ".join(text.split()))}</div></div>')


def search_dots(left: int, total: int) -> str:
    dots = "".join(f'<span class="nokta{" dolu" if i < left else ""}"></span>' for i in range(total))
    return f'<div class="hak" title="Kalan arama hakkı: {left}/{total}">{dots}</div>'


def interrogation_header(name: str, duygu: str | None) -> str:
    badge = f'<span class="duygu">{escape(duygu.capitalize())}</span>' if duygu else ""
    return (f'<div class="sorgu-baslik"><span class="rozet kucuk">{escape(initials(name))}</span>'
            f'<span class="ad">{escape(name)}</span>{badge}</div>')


def score_row(label: str, points: int, max_points: int, ok: bool | None = None, note: str = "") -> str:
    mark = "" if ok is None else ('<span class="ok">✓</span> ' if ok else '<span class="yok">✗</span> ')
    extra = f' <span class="gosterilen">{escape(note)}</span>' if note else ""
    return (f'<div class="skor-satir"><span>{mark}{escape(label)}{extra}</span>'
            f"<span>{points} / {max_points}</span></div>")


def stat_row(label: str, value: str) -> str:
    return f'<div class="skor-satir"><span>{escape(label)}</span><span>{escape(value)}</span></div>'


def sources_list(sources: list[str]) -> str:
    """Hüsnü cevabının altındaki küçük "Başvurulan kaynaklar" listesi."""
    items = " · ".join(escape(s) for s in sources)
    return f'<div class="kaynaklar"><span>Başvurulan kaynaklar</span>{items}</div>'

"""Render edilmiş prompt önizlemeleri: docs/onizleme/*.md ve token tablosu.

    python -m tools.onizleme

LLM çağrısı YOK. Promptları gözle incelemek ve rapora örnek koymak için.
Token sayısı YAKLAŞIKTIR: Aşama 1'deki tek canlı ölçümle kalibre edilir
(altyapi/deneme.md: sistem + kullanıcı metni = 122 girdi token'ı,
gemini-3.5-flash-lite). Kesin sayılar ilk canlı çağrıların usage_metadata'sından
okunacak; rapora yalnız onlar girer (CLAUDE.md kural 6).
"""
from __future__ import annotations

from pathlib import Path

from game.case import judge_view, load_case
from game.npc import build_npc_prompt, ref_item
from game.prompts import RenderedPrompt, load_yaml_prompt, render, render_prompt
from game.state import GameState

OUT = Path(__file__).resolve().parent.parent / "docs" / "onizleme"
CALIBRATION_TOKENS = 122  # Aşama 1 canlı duman testi, prompt_token_count


def chars_per_token() -> float:
    cal = (render_prompt("altyapi/deneme.md", bolum="sistem")
           + render_prompt("altyapi/deneme.md", bolum="kullanici"))
    return len(cal) / CALIBRATION_TOKENS


def samples(case) -> list[tuple[str, str, RenderedPrompt]]:
    """(dosya adı, girdi açıklaması, render). Örnek girdiler önizleme içindir, oyun verisi değildir."""
    out = []
    for v in ("v1", "v2", "v4", "v5"):
        out.append((f"vera_{v}_k0", f'npc_view(case, "vera", 0, "{v}"), shown=[]',
                    build_npc_prompt(case, "vera", 0, v)))
    shown = ["evidence:santral_defteri", "evidence:barmen_ifadesi", "evidence:banyo_izi"]
    out.append(("nikolas_v5_k2", f'npc_view(case, "nikolas", 2, "v5"), shown={shown}, yeni=banyo_izi',
                build_npc_prompt(case, "nikolas", 2, "v5", shown_refs=shown,
                                 new_refs=["evidence:banyo_izi"])))

    st = GameState.new(case, "v5")
    st.present("nikolas", ["evidence:santral_defteri"])
    st.learn_clue("nikolas_telefon")
    msg = "Prenses, koltuğun altında bulunan bu eldivende sizin monogramınız var. Saat on bir buçukta neredeydiniz?"
    out.append(("niyet_v3_ornek",
                f"Sorgulanan: Vera · elde: başlangıç kanıtları + nikolas_telefon · butonla: yok · mesaj: {msg!r}",
                render("niyet/v3_few_shot_tanimli.md", suspect_name=case.suspect_by_id("vera").name,
                       holdings=st.held_items(), attached=[], message=msg,
                       examples=load_yaml_prompt("fewshot/niyet_ornekler.yaml"))))

    reply = ("Ne sahtesi Komiser Bey! Amcamın taşlarına ben elimi bile sürmedim, "
             "Galata'da hiçbir rehinciye bir şey bırakmadım.")
    out.append(("hakem_ornek",
                "judge_view(case, \"nikolas\"), açık katman 1, gösterilen: santral_defteri, "
                "sızıntılı örnek cevap (katman 3'teki rehin bilgisini inkâr ederken ele veriyor)",
                render("hakem.md", view=judge_view(case, "nikolas"), open_level=1,
                       shown=[ref_item(case, "evidence:santral_defteri")],
                       player_message="Taşlar sahte miydi? Siz mi değiştirdiniz?", reply=reply)))

    # Gerekçe değerlendirici: iyi bir oyuncu gerekçesi (6 maddenin 5'ini karşılamalı,
    # diğerlerinin elenmesi eksik). Elde: başlangıç kanıtları + iki arama + üç ipucu.
    gst = GameState.new(case, "v6")
    for loc in ("camasirhane", "oda_207"):
        gst.search(loc)
    for sid, refs in (("nikolas", ["evidence:santral_defteri"]),):
        gst.present(sid, refs)
    for cid in ("nikolas_telefon", "rauf_merdiven", "helene_kasa_anahtari"):
        gst.learn_clue(cid)
    good = ("Katil Nikolas. Vera'ya göre Vafiadis 23:25'te sağdı, doktor ölümü 23:30 ile gece yarısı "
            "arasına koyuyor. Santral defterine göre amcası 23:34'te bara telefon edip Nikolas'ı yukarı "
            "çağırdı; barmen onun telefondan sonra kaybolduğunu söylüyor. Rauf Bey 23:50'de onu servis "
            "merdiveninden ıslak manşetlerle inerken görmüş, banyoda da kan yıkama izi var. Çamaşırhanede "
            "bulunan gerdanlıktaki taşlar cam; odasındaki Ekim tarihli rehin makbuzu N. Vafiadis adına. "
            "Yani taşları o değiştirmişti ve amcası bunu fark edince şamdanla öldürdü.")
    out.append(("gerekce_ornek",
                "Elde: başlangıç kanıtları + çamaşırhane ve oda 207 aramaları + 3 defter kaydı · "
                "iyi bir gerekçe (r6_eleme eksik)",
                render("gerekce_degerlendirici.md", reasoning=good,
                       rubric=case.solution.reasoning_rubric, holdings=gst.held_items())))
    return out


def main() -> None:
    case = load_case()
    ratio = chars_per_token()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, inputs, r in samples(case):
        chars, words, lines = len(r.text), len(r.text.split()), len(r.text.splitlines())
        tokens = round(chars / ratio)
        rows.append((name, r.prompt_id, r.version, chars, words, tokens))
        (OUT / f"{name}.md").write_text(f"""# Önizleme: {name}

Render edilmiş prompt. LLM çağrısı yapılmadı; `python -m tools.onizleme` ile üretildi.

| Alan | Değer |
|---|---|
| Prompt | `{r.prompt_id}` (sürüm {r.version}) |
| Şablon hash | `{r.template_hash}` |
| Metin hash | `{r.text_hash}` |
| Girdi | {inputs} |
| Boyut | {chars} karakter · {words} kelime · {lines} satır |
| Token (yaklaşık) | ~{tokens} (kalibrasyon: {ratio:.2f} karakter/token) |

````text
{r.text}
````
""", encoding="utf-8")

    table = ["| Önizleme | Prompt | Karakter | Kelime | ~Token |", "|---|---|---:|---:|---:|"]
    table += [f"| [{n}]({n}.md) | `{pid}` v{ver} | {c} | {w} | ~{t} |" for n, pid, ver, c, w, t in rows]
    (OUT / "README.md").write_text(f"""# Prompt önizlemeleri

`python -m tools.onizleme` ile üretilir; LLM çağrısı yoktur.

{chr(10).join(table)}

Token sayıları **yaklaşıktır**: Aşama 1'deki tek canlı ölçümle kalibre edildi
(`altyapi/deneme.md`, {CALIBRATION_TOKENS} girdi token'ı → {ratio:.2f} karakter/token).
JSON ve kimlik ağırlıklı metinlerde oran farklı olabilir. Kesin sayılar ilk canlı
çağrıların `usage_metadata`'sından okunacak; rapora yalnızca onlar girer.
""", encoding="utf-8")
    print("\n".join(table))


if __name__ == "__main__":
    main()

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
from eval.gold import gold_reasoning_cases, grader_prompt_for_gold
from eval.judges import general_prompt
from eval.suites import build_state, load_suite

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

    # Eval hakemi: pilotta hakemin uydurmayı kaçırdığı altın vaka (h006).
    v = next(x for x in load_suite("kilit_acma") if x.id == "k_nikolas_2b")
    out.append(("hakem_eval_ornek", "Eval'in genel hakemi · k_nikolas_2b, açık katman 2 · pilottaki v1 cevabının ilgili cümlesi",
                general_prompt(build_state(case, v, "v6"), v.supheli, v.mesaj,
                               'Amcam beni telefonda arayıp "Gece yarısı yukarı gel, satıştan önce hazırlık yapalım" dedi, hepsi bu!')))

    # Gerekçe değerlendirici: altın vaka g001 (eval/datasets/gerekce.yaml) tek kaynak.
    g = gold_reasoning_cases()[0]
    out.append(("gerekce_ornek",
                f"Altın vaka {g['id']}: elde başlangıç kanıtları + {', '.join(g['aranan_yerler'])} aramaları "
                f"+ {len(g['ogrenilen_ipuclari'])} defter kaydı · suçlama {g['suclama']} · "
                f"beklenen {g['beklenen_maddeler']}",
                grader_prompt_for_gold(case, g)))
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

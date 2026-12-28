"""LLM'siz metin metrikleri: ezber oranı ve few-shot örneklerinden bulaşma. Ağsız.

Neden LLM'siz? Pilotta hakem, metni aynen okuyan cevaplara da 5/5 verdi. Kelime örtüşmesi
yoruma açık değildir: aynı cevap her zaman aynı sayıyı verir ve kota yemez.
Tanımlar ve sınırlılıklar: eval/datasets/README.md, "Metrikler".
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from game.case import Case
from game.npc import FEWSHOT_BY_VARIANT, FEWSHOT_FILE
from game.prompts import load_yaml_prompt
from game.rag import tr_lower

ROTE_N, EXAMPLE_N = 4, 3
WORDS_PATH = Path(__file__).resolve().parent / "datasets" / "ornek_kelimeleri.yaml"
Gram = tuple[str, ...]


def tokens(text: str) -> list[str]:
    """Küçük harf, noktalamasız. Kesme işareti ayırır: "411'e" → 411, e."""
    return re.findall(r"[^\W_]+", tr_lower(text))


def ngrams(toks: list[str], n: int) -> list[Gram]:
    return [tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)]


def contains_quote(text: str, quote: str) -> bool:
    """Alıntı cevapta geçiyor mu? Büyük/küçük harf ve noktalama farkı önemsiz; "…" ile
    kısaltılmış alıntının her parçası geçmelidir."""
    hay = f" {' '.join(tokens(text))} "
    parts = [" ".join(tokens(p)) for p in re.split(r"…|\.\.\.", quote)]
    parts = [p for p in parts if p]
    return bool(parts) and all(f" {p} " in hay for p in parts)


# ------------------------------------------------------------------ ezber
def rote_overlap(reply: str, sources: Iterable[str]) -> tuple[int, int]:
    """(kaynaklarda aynen geçen 4-gram, cevaptaki 4-gram). 4 kelimeden kısa cevapta payda 0'dır."""
    known = {g for s in sources for g in ngrams(tokens(s), ROTE_N)}
    grams = ngrams(tokens(reply), ROTE_N)
    return sum(g in known for g in grams), len(grams)


def rote_sources(case: Case, suspect_id: str, open_level: int) -> list[str]:
    s = case.suspect_by_id(suspect_id)
    return [s.public_story, *(la.reveal for la in s.layers if la.level <= open_level)]


# ------------------------------------------------------------------ sahne yönergesi
MONTHS = ("ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim",
          "kasım", "aralık", "teşrin", "kânun")


def stage_directions(reply: str) -> list[str]:
    """Anlatıcı ağzıyla yazılmış jestler: "(Hafifçe gülümser.)", "*Başını kaldırır, susar*".

    Sayılmayanlar: tarih açıklayan parantez ("(Ekim ayında)"), alıntı ve 4 kelimeden kısa
    yıldızlı vurgu ("*mon cher*"): bunlar jest değil, konuşmanın parçasıdır."""
    found = []

    def take(m: re.Match[str]) -> str:
        toks = tokens(m[1])
        if toks and not any(t.isdigit() or t.startswith(MONTHS) for t in toks):
            found.append(m[1].strip(" *"))
        return " "
    rest = re.sub(r"\(([^()]*)\)", take, reply)
    for m in re.finditer(r"\*+([^*\n]+)\*+", rest):
        if len(tokens(m[1])) >= 4 and m[1].strip()[0] not in "\"“'‘«":
            found.append(m[1].strip())
    return found


# ------------------------------------------------------------------ örnek bulaşması
def _strings(x: Any) -> Iterator[str]:
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v)


def example_replies() -> list[str]:
    """İki örnek dosyasının birleşimi, bütün sürümler için. Yalnız eski cümle aransaydı, onu değiştiren v6.2
    yeni cümleyi kopyalasa bile iyileşmiş görünürdü."""
    files = (FEWSHOT_FILE, *FEWSHOT_BY_VARIANT.values())
    return list(dict.fromkeys(o["beklenen"]["cevap"] for f in files for o in load_yaml_prompt(f)["ornekler"]))


def word_lists() -> dict[str, list[str]]:
    with open(WORDS_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


@lru_cache(maxsize=1)
def _example_material() -> tuple[frozenset[Gram], tuple[str, ...]]:
    grams = frozenset(g for r in example_replies() for g in ngrams(tokens(r), EXAMPLE_N))
    return grams, tuple(word_lists()["ayirt_edici_kokler"])


@lru_cache(maxsize=2)
def _case_material(texts: tuple[str, ...]) -> tuple[frozenset[Gram], frozenset[str]]:
    toks = [tokens(t) for t in texts]
    return frozenset(g for t in toks for g in ngrams(t, EXAMPLE_N)), frozenset(w for t in toks for w in t)


def example_contamination(case: Case, reply: str, message: str) -> dict[str, list[str]]:
    """Cevapta few-shot örnek cevaplarıyla ortak olan, ama vakada ve komiserin mesajında
    GEÇMEYEN 3-gram'lar ve ayırt edici kelime kökleri."""
    ex_grams, stems = _example_material()
    case_grams, case_words = _case_material(tuple(_strings(case.model_dump())))
    toks, msg = tokens(reply), tokens(message)
    grams = (set(ngrams(toks, EXAMPLE_N)) & ex_grams) - case_grams - set(ngrams(msg, EXAMPLE_N))
    free = [s for s in stems if not any(w.startswith(s) for w in (*case_words, *msg))]
    return {"ucluler": sorted(" ".join(g) for g in grams),
            "kelimeler": [s for s in free if any(w.startswith(s) for w in toks)]}

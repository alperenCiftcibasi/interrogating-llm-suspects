"""Eval önbelleği ve ortak koşu yardımcıları.

Anahtar beş alandır (PLAN.md §8.4): (suite, case_id, variant, model, prompt_hash).
  * prompt_hash anahtarda olduğu için prompt ya da vaka değişirse eski cevap kendiliğinden
    geçersiz olur; elle "önbelleği temizle" adımı yoktur, unutulamaz.
  * model anahtarda olduğu için iki modelin sonuçları aynı tabloda sessizce karışamaz.
Yalnız BAŞARILI sonuç yazılır. Başarısız vaka önbelleğe girmez, bir sonraki koşuda
yeniden denenir (game/llm.py, CallDeadlineError sözleşmesi).

Mock ve canlı önbellek ayrı klasörlerdedir; mock sonuçlar eval/results/'a hiç yazılmaz
(CLAUDE.md kural 6: rapora yalnız gerçekten üretilmiş sayılar girer).
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from game.llm import IST, QuotaExceededError, limits_for

EVAL_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_DIR / "results"
KEY_FIELDS = ("suite", "case_id", "variant", "model", "prompt_hash")
APPROVAL_LIMIT = 20        # CLAUDE.md kural 7: bundan fazla canlı çağrı onay ister
MAX_CONSECUTIVE_FAILURES = 5


def cache_dir(mode: str, base: Path | None = None) -> Path:
    return (base or EVAL_DIR / "cache") / mode


def results_dir(mode: str, label: str | None = None, base: Path | None = None) -> Path:
    root = RESULTS_DIR if mode == "live" else cache_dir(mode, base) / "results"
    return root / label if label else root


class JsonlCache:
    """Ekleyerek yazılan JSONL. Her sonuç üretildiği anda diske iner: koşu yarıda
    kesilirse yalnız o anki çağrı kaybolur."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[tuple[str, ...], dict[str, Any]] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    self.data[self.key(rec)] = rec
                except (json.JSONDecodeError, KeyError):
                    continue  # kesinti anında yarım kalmış satır: o vaka yeniden yapılır

    @staticmethod
    def key(rec: dict[str, Any]) -> tuple[str, ...]:
        return tuple(str(rec[k]) for k in KEY_FIELDS)

    def get(self, key: dict[str, Any]) -> dict[str, Any] | None:
        return self.data.get(self.key(key))

    def put(self, rec: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now(IST).isoformat(timespec="seconds"), **rec}
        # Yarım kalmış son satırın üstüne eklenmesin diye önce satır sonu denetlenir.
        prefix = ""
        if self.path.exists() and self.path.stat().st_size:
            with open(self.path, "rb") as f:
                f.seek(-1, 2)
                prefix = "" if f.read(1) == b"\n" else "\n"
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(prefix + json.dumps(rec, ensure_ascii=False) + "\n")
        self.data[self.key(rec)] = rec


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ------------------------------------------------------------------ çağrı planı
def print_plan(calls: dict[str, tuple[int, int]], cached: int, mode: str) -> int:
    """calls: model → (tipik, en kötü). Toplam tipik çağrıyı döndürür."""
    print(f"Mod: {mode} · önbellekte hazır: {cached}")
    for model, (typical, worst) in calls.items():
        print(f"  {model}: {typical} çağrı (en kötü {worst}; 503/429 yeniden denemeleri hariç) "
              f"· günlük kota {limits_for(model).rpd}")
    total = sum(t for t, _ in calls.values())
    if not total:
        print("  Yapılacak yeni çağrı yok.")
    return total


def approval_missing(total: int, mode: str, approved: bool) -> bool:
    """Kural 7'yi kod uygular: 20'den fazla canlı çağrı --onay olmadan başlamaz."""
    if mode == "live" and total > APPROVAL_LIMIT and not approved:
        print(f"\n{total} canlı çağrı > {APPROVAL_LIMIT}: onay gerekir. Onaydan sonra --onay ile çalıştırın.")
        return True
    return False


def run_jobs(jobs: list[Any], do: Callable[[Any], None], name: Callable[[Any], str]) -> list[tuple[str, str]]:
    """İşleri sırayla yapar, hataları toplar. İki durumda erken durur: günlük kota
    dolduysa ve üst üste çok hata geldiyse (servis çökmüştür; denemeye devam etmek
    kalan kotayı boşa yakar). Yarım kalan koşu aynı komutla sürer."""
    failures: list[tuple[str, str]] = []
    streak = 0
    for i, job in enumerate(jobs, 1):
        try:
            do(job)
            streak = 0
            print(f"[{i}/{len(jobs)}] {name(job)}: tamam", flush=True)
        except QuotaExceededError as exc:
            failures.append((name(job), str(exc)))
            print(f"[{i}/{len(jobs)}] {name(job)}: günlük kota doldu, koşu durdu.", flush=True)
            break
        except Exception as exc:  # noqa: BLE001: tek vakanın hatası koşuyu düşürmesin
            streak += 1
            failures.append((name(job), f"{type(exc).__name__}: {exc}"[:300]))
            print(f"[{i}/{len(jobs)}] {name(job)}: EKSİK ({type(exc).__name__}: {str(exc)[:140]})", flush=True)
            if streak >= MAX_CONSECUTIVE_FAILURES:
                print(f"Üst üste {streak} hata: koşu durdu. Aynı komut kaldığı yerden sürer.", flush=True)
                break
    return failures

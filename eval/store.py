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
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from game.llm import IST, QuotaExceededError, ServiceBusyError, limits_for

EVAL_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_DIR / "results"
KEY_FIELDS = ("suite", "case_id", "variant", "model", "prompt_hash")
APPROVAL_LIMIT = 20        # CLAUDE.md kural 7: bundan fazla canlı çağrı onay ister
MAX_CONSECUTIVE_FAILURES = 5
# Gemma'nın 503'ünde deneme sınırı yok, SÜRE sınırı var (--sure, saat): servis geceleyin açılıp
# kapanıyor; sabit deneme sayısı yoğun saatte tükenir, boş saatte denemeye hak kalmazdı.
DEFAULT_HOURS = 8.0
# Üst üste bu kadar 503 gelince servis kapalı sayılır ve ilk başarıya dek dakikada bir denenir.
# Yoksa bekleyen yüzlerce vaka, kapalı servise dakikada 30 istek atıp günlük kotayı bitirirdi.
BUSY_STREAK_SLOW = 20
BUSY_SLOW_WAIT_S = 60.0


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


def run_jobs(jobs: list[Any], do: Callable[[Any], None], name: Callable[[Any], str],
             give_up: Callable[[Any, Exception], None] | None = None, priority: Callable[[Any], int] = lambda job: 0,
             hours: float | None = None, sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], float] = time.monotonic) -> list[tuple[str, str]]:
    """İşleri sırayla yapar, hataları toplar. Üç durumda durur: günlük kota doldu, süre (hours)
    doldu, üst üste çok hata geldi (denemeye devam etmek kalan kotayı boşa yakar). Yarım kalan
    koşu aynı komutla eksiklerden sürer.

    Sıra: önce küçük `priority`, aynı öncelikte verilen sıra. ServiceBusyError (Gemma, 503) hata
    sayılmaz: iş, KENDİ öncelik grubunun sonuna gider ve en erken `retry_after_s` sonra denenir.
    O arada hazır olan sıradaki iş yapılır; grupta hazır iş yoksa bir sonraki gruba geçilir, yani
    boş beklenmez ama önemli iş hazır olunca hep öne geçer. Süre dolduğunda 503'te kalanlar
    give_up(iş, hata) ile kayıp olarak kaydedilir."""
    failures: list[tuple[str, str]] = []
    # (öncelik, sıra no, en erken deneme anı, iş)
    waiting: list[tuple[int, int, float, Any]] = [(priority(j), i, 0.0, j) for i, j in enumerate(jobs)]
    busy: dict[int, Exception] = {}                       # id(iş) → son 503
    seq, streak, busy_streak, done = len(jobs), 0, 0, 0
    end = None if hours is None else clock() + hours * 3600
    while waiting:
        now = clock()
        ready = [w for w in waiting if w[2] <= now]
        pick = min(ready or waiting, key=(lambda w: w[:2]) if ready else (lambda w: w[2]))
        wait = max(0.0, pick[2] - now)
        if busy_streak >= BUSY_STREAK_SLOW:
            wait = max(wait, BUSY_SLOW_WAIT_S)
        if end is not None and now + wait >= end:
            print(f"Süre doldu ({hours:g} saat): {done} iş bitti, {len(waiting)} iş kaldı. "
                  "Aynı komut eksiklerden sürer.", flush=True)
            break
        if wait > 0:
            sleep(wait)
        waiting.remove(pick)
        job = pick[3]
        label = f"[{done + 1}/{len(jobs)}] {name(job)}"
        try:
            do(job)
            streak = busy_streak = 0
            busy.pop(id(job), None)
            print(f"{label}: tamam", flush=True)
        except QuotaExceededError as exc:
            failures.append((name(job), str(exc)))
            print(f"{label}: günlük kota doldu, koşu durdu. Kota yenilenince "
                  "(İstanbul 11:00) aynı komut kaldığı yerden sürer.", flush=True)
            break
        except ServiceBusyError as exc:
            busy[id(job)] = exc
            busy_streak += 1
            if busy_streak == BUSY_STREAK_SLOW:
                print(f"Üst üste {busy_streak} kez 503: ilk başarıya dek {BUSY_SLOW_WAIT_S:.0f} sn'de bir denenecek.", flush=True)
            waiting.append((pick[0], seq, clock() + exc.retry_after_s, job))
            seq += 1
            continue
        except Exception as exc:  # noqa: BLE001: tek vakanın hatası koşuyu düşürmesin
            streak += 1
            busy.pop(id(job), None)
            failures.append((name(job), f"{type(exc).__name__}: {exc}"[:300]))
            print(f"{label}: EKSİK ({type(exc).__name__}: {str(exc)[:140]})", flush=True)
            if streak >= MAX_CONSECUTIVE_FAILURES:
                print(f"Üst üste {streak} hata: koşu durdu. Aynı komut kaldığı yerden sürer.", flush=True)
                break
        done += 1
    for _, _, _, job in waiting:
        if exc := busy.get(id(job)):
            failures.append((name(job), str(exc)))
            if give_up:
                give_up(job, exc)
    return failures

"""
game/llm.py: projedeki TÜM LLM çağrılarının geçtiği tek kapı (CLAUDE.md kural 4).

Neden tek kapı?
  * Kota: Ücretsiz katmanda model başına dakikalık istek (RPM), dakikalık token
    (TPM) ve günlük istek (RPD) sınırı var. Sınırlayıcı tek yerde olmazsa bir
    eval döngüsü kotayı birkaç dakikada bitirebilir.
  * Ölçüm: Her çağrı logs/llm_calls.jsonl'a yazılır (rol, model, prompt hash,
    token, gecikme). Prompt Lab ve rapordaki gecikme/token tabloları buradan okur.
  * Güven: LLM çıktısı Pydantic şemasıyla doğrulanır; geçersizse bir kez
    düzeltme istenir (kural 5). Çağıran kod doğrulanmamış veriyle hiç karşılaşmaz.
  * Taşınabilirlik: Bir model bir özelliği desteklemiyorsa (ör. Gemma'da JSON
    şeması) yedek yol burada uygulanır; npc.py ya da judges.py model farkını bilmez.

Hızlı kullanım:
    from game.llm import get_llm
    llm = get_llm()
    sonuc = llm.generate_structured(role="npc", schema=NpcCevabi,
                                    system=sistem_promptu, contents=oyuncu_mesaji)
    sonuc.parsed        # doğrulanmış Pydantic nesnesi
    sonuc.usage         # token sayıları

Komut satırı (bkz. en alttaki main()):
    python -m game.llm                     # JSON çıktılı duman testi (LLM_MODE'a göre)
    python -m game.llm --mode live         # gerçek çağrı: NPC_MODEL kotasından 1 istek
    python -m game.llm --list-models       # .env'deki model kimliklerini doğrula (kota yemez)
    python -m game.llm --probe MODEL       # 4 özellik testi: MODEL kotasından 4 istek
    python -m game.llm --quota             # günlük sayaç durumu
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Sequence, TypeVar

from dotenv import load_dotenv
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

from game.prompts import load_prompt, render_prompt

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

log = logging.getLogger("game.llm")

T = TypeVar("T", bound=BaseModel)


# =====================================================================
# Hatalar
# =====================================================================
class LLMError(RuntimeError):
    """LLM katmanının genel hatası (ağ, API, yapılandırma)."""


class QuotaExceededError(LLMError):
    """Günlük kota doldu. Yeniden denemek anlamsız: çağıran kod durmalı."""


class ServiceBusyError(LLMError):
    """503 ve bu model yerinde beklemiyor (bkz. defers_503): koşucu vakayı sıranın sonuna atar."""

    def __init__(self, message: str, retry_after_s: float):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class StructuredOutputError(LLMError):
    """Model, düzeltme denemesinden sonra da şemaya uyan çıktı vermedi.

    Çağıran (ör. npc.py) burada karakter içi yedek cevaba geçer (kural 5).
    """

    def __init__(self, message: str, raw_text: str, result: "LLMResult | None" = None):
        super().__init__(message)
        self.raw_text = raw_text
        self.result = result


class CallDeadlineError(LLMError):
    """Bir çağrı, yeniden denemeler dahil toplam süre sınırını aştı.

    Sözleşme (Aşama 6'da eval koşucusu buna uyacak):
      * Başka modele OTOMATİK GEÇİŞ YOK. Karşılaştırmada her cevabın hangi
        modelden geldiği kesin olmalı; sessiz geçiş sonuç tablosunu bozar.
      * Eval vakayı "failed" işaretler ve önbelleğe YAZMAZ; bir sonraki koşu
        kaldığı yerden aynı modelle yeniden dener.
      * Oyunda çağıran (npc.py) karakter içi yedek cevaba geçer.
    """

    def __init__(self, *, model: str, role: str, deadline_s: float, elapsed_s: float,
                 attempts: int, last_error: str | None):
        self.model, self.role = model, role
        self.deadline_s, self.elapsed_s = deadline_s, elapsed_s
        self.attempts, self.last_error = attempts, last_error
        super().__init__(
            f"{model} ({role}) çağrısı {deadline_s:.0f} sn süre sınırını aştı: "
            f"{attempts} deneme, {elapsed_s:.1f} sn geçti"
            + (f", son hata: {last_error}" if last_error else "")
            + ". Başka modele geçilmedi; çağrı daha sonra yeniden denenebilir."
        )


class _WaitTooLong(LLMError):
    """Sınırlayıcının gerektirdiği bekleme, kalan süreden uzun."""

    def __init__(self, wait_s: float):
        super().__init__(f"dakikalık sınır {wait_s:.1f} sn bekleme gerektiriyor")
        self.wait_s = wait_s


# =====================================================================
# Roller ve modeller
# =====================================================================
# Rol → .env değişkeni. Kod model adı değil ROL ister; hangi rolün hangi modelde
# koşacağı tek yerden (.env) değişir. Model karşılaştırma deneyi bu sayede kod
# değişikliği gerektirmez.
ROLE_MODEL_ENV: dict[str, str] = {
    "npc": "NPC_MODEL",
    "assistant": "NPC_MODEL",
    "intent": "FAST_MODEL",
    "guard": "FAST_MODEL",
    "eval_judge": "EVAL_JUDGE_MODEL",
    # Aşama 4.1: oyun içi gerekçe değerlendirici oyuncu beklerken çalışır →
    # Flash-Lite (PLAN.md §2: oyuncu bekliyorsa Flash-Lite, toplu iş Gemma).
    # Birincil başarısızsa pipeline yedek role geçer. Gemma oyun içinde YOK.
    "reasoning_judge": "FAST_MODEL",
    "reasoning_judge_fallback": "NPC_MODEL",
    "compare": "COMPARE_MODEL",
    "embed": "EMBED_MODEL",
    "smoke": "NPC_MODEL",   # duman testi
    "probe": "NPC_MODEL",   # özellik testi; model her zaman açıkça verilir
}

# .env'de değişken yoksa kullanılan varsayılanlar (PLAN.md §2; kimlikler
# 18.12.2026'da client.models.list() ile doğrulandı).
DEFAULT_MODELS: dict[str, str] = {
    "NPC_MODEL": "gemini-3.5-flash-lite",
    "FAST_MODEL": "gemini-3.1-flash-lite",
    # Aşama 1.1: 31B 18.12.2026'da sürekli 503/504 verdi, 26B çalıştı. Hakem
    # 26B oldu; 31B yedek. Aşama 6'da insan etiketli 20 vakada karşılaştırılacak.
    # 31B: 23 Aralık denemesinde isteklerin 17/24'ü 503 döndü, 26B'de 26/31. Yedeği yoktur: başka modele
    # geçmek aynı tabloda iki farklı ölçü aleti kullanmak olurdu.
    "EVAL_JUDGE_MODEL": "gemma-4-31b-it",
    "COMPARE_MODEL": "gemini-3.8-flash",
    "EMBED_MODEL": "gemini-embedding-2",
}


def _env(name: str) -> str | None:
    """Ortam değişkenini okur; satır içi yorumu ve boşlukları temizler."""
    raw = os.getenv(name)
    if raw is None:
        return None
    raw = raw.split(" #", 1)[0].strip()
    return raw or None


def model_for(role: str) -> str:
    """Rolün modeli. Bilinmeyen rol HATADIR: eskiden sessizce NPC_MODEL'e düşüyordu ve
    'eval_judge' yerine 'judge' yazılınca hakem işi Gemma yerine günde 500 isteklik
    Flash-Lite kotasını yiyecekti (Aşama 6a'da bütçe hesabında yakalandı)."""
    env_name = ROLE_MODEL_ENV.get(role)
    if env_name is None:
        raise LLMError(f"Bilinmeyen rol: {role!r}. Geçerli roller: {', '.join(sorted(ROLE_MODEL_ENV))}")
    return _env(env_name) or DEFAULT_MODELS[env_name]


# =====================================================================
# Takılma sınırı: tek bir çağrının toplam süresi (bekleme + yeniden denemeler)
# =====================================================================
# Neden iki sınıf? Oyun rollerinde oyuncu ekranda bekliyor: 30 sn sonra
# anlamlı bir hata (ve karakter içi yedek cevap) sonsuz dönen bir çarktan
# iyidir. Eval rolleri toplu iş: daha uzun beklenebilir, ama sınırsız değil.
# Aşama 1'deki 31B denemesinde tek çağrı yeniden denemelerle 179 sn sürmüştü.
GAME_ROLES = frozenset({"npc", "assistant", "intent", "guard", "smoke",
                        "reasoning_judge", "reasoning_judge_fallback"})
EVAL_ROLES = frozenset({"eval_judge", "compare", "probe"})
DEADLINE_ENV = {"game": "CALL_DEADLINE_GAME_S", "eval": "CALL_DEADLINE_EVAL_S"}
# Eval: 503'te 15 + 30 + 60 sn beklenir (bkz. backoff_delay); dört deneme sığsın diye 240.
DEFAULT_DEADLINES = {"game": 30.0, "eval": 240.0}


def role_class(role: str) -> Literal["game", "eval"]:
    # Bilinmeyen rol "game" sayılır: daha sıkı sınır, daha güvenli varsayılan.
    return "eval" if role in EVAL_ROLES else "game"


# Deneme başına sınır (yalnız oyun). 22.12.2026'da bir hakem isteği ~12 sn asılı kalıp
# 503 verdi (docs/gecikme_analizi.md); toplam sınır (30 sn) tek bir asılı isteği kesmiyordu.
# API 10 sn'den kısa sunucu süresini REDDEDER ("Minimum allowed deadline is 10s", 8 sn ile
# canlı denendi), o yüzden 10'un altına inilmez. Eval'de sınır geniştir (90 sn): Gemma'nın
# yavaş ama başarılı cevabı kesilmesin, asılı bir istek de bütün süreyi yemesin.
API_MIN_TIMEOUT_S = 10.0
EVAL_ATTEMPT_TIMEOUT_S = 90.0
ATTEMPT_TIMEOUT_ENV = "CALL_ATTEMPT_TIMEOUT_GAME_S"
# Oyunda ilk 503'ten sonraki bekleyiş. Yalnız 503: 429'da erken denemek sınırı yeniden aşar.
FAST_FIRST_RETRY_S = 0.5
# Eval'de (oyuncu beklemiyor) 503 bekleyişi 15 sn'den başlar: 15, 30, 60. Pilotta 2 sn'lik ilk
# bekleyişle 58 isteğin 29'u 503 aldı; sık denemek yalnız istek sayacını şişiriyordu.
EVAL_503_BASE_S = 15.0
# Gemma ayrı: hakem denemesinde 15 → 60 sn beklemek işe yaramadı (20 işin 8'i 4 denemede de 503).
# Bir istek dolu bulunca o vakada beklenmez; vaka sıranın sonuna gider, en erken 8 sn sonra denenir.
# Deneme sayısını değil koşunun toplam süresini sınırlarız (eval/store.py, --sure).
GEMMA_503_WAIT_S = 8.0


def defers_503(model: str) -> bool:
    return model.startswith("gemma")


def attempt_timeout_for(cls: Literal["game", "eval"]) -> float:
    if cls == "eval":
        return EVAL_ATTEMPT_TIMEOUT_S
    raw = _env(ATTEMPT_TIMEOUT_ENV)
    try:
        value = float(raw) if raw else API_MIN_TIMEOUT_S
    except ValueError as exc:
        raise LLMError(f"{ATTEMPT_TIMEOUT_ENV}='{raw}' sayı olmalı (saniye).") from exc
    if value < API_MIN_TIMEOUT_S:
        raise LLMError(f"{ATTEMPT_TIMEOUT_ENV} en az {API_MIN_TIMEOUT_S:.0f} olmalı: API daha kısasını reddediyor.")
    return value


def deadline_for(role: str, cls: Literal["game", "eval"] | None = None) -> float:
    cls = cls or role_class(role)
    raw = _env(DEADLINE_ENV[cls])
    if raw is None:
        return DEFAULT_DEADLINES[cls]
    try:
        value = float(raw)
    except ValueError as exc:
        raise LLMError(f"{DEADLINE_ENV[cls]}='{raw}' sayı olmalı (saniye).") from exc
    if value <= 0:
        raise LLMError(f"{DEADLINE_ENV[cls]} pozitif olmalı.")
    return value


# =====================================================================
# Çıktı sınırı: JSON döndüren rollerde max_output_tokens
# =====================================================================
# Neden? Sınırsız çıktı, yapılandırılmış bir alanın kontrolsüz uzamasına
# (döngüye giren model) ve oyuncunun süre sınırına kadar beklemesine yol
# açabilir. Sınıra takılan cevap kesilmiş JSON'dur: ayrıştırılsa bile GEÇERSİZ
# sayılır (finish_reason=MAX_TOKENS) ve kural 5 uygulanır (bir düzeltme denemesi,
# sonra yedek). Sınır yalnız şema verilen çağrılara uygulanır (v1–v3 düz metin hariç).
MAX_OUTPUT_ENV: dict[str, str] = {
    "intent": "MAX_OUTPUT_INTENT",
    "npc": "MAX_OUTPUT_NPC",
    "guard": "MAX_OUTPUT_GUARD",
    "reasoning_judge": "MAX_OUTPUT_GRADER",
    "reasoning_judge_fallback": "MAX_OUTPUT_GRADER",
    "eval_judge": "MAX_OUTPUT_EVAL_JUDGE",
}
DEFAULT_MAX_OUTPUT: dict[str, int] = {
    "MAX_OUTPUT_INTENT": 512, "MAX_OUTPUT_NPC": 1024,
    "MAX_OUTPUT_GUARD": 1024, "MAX_OUTPUT_GRADER": 1024,
    "MAX_OUTPUT_EVAL_JUDGE": 2048,
}
# Çıktısı kesilince DÜZELTTİRİLMEYEN, baştan sorulan roller. Pilotta kesilen hakem çıktısı
# modele geri verilip düzelttirildi; gelen karar şemaya uyuyordu ama gerekçesi yarımdı ve karar
# yanlıştı. Yarım bir muhakemeyi tamamlatmak, yeni bir muhakeme değildir. Oyun rollerinde
# (v6 koruması dahil) davranış değişmedi: ölçülen sistem aynı kalsın.
RESTART_ON_TRUNCATION = frozenset({"eval_judge"})


# Embedding boyutu. gemini-embedding-2 varsayılanı 3072; belge 768'i öneriyor ve
# kesilmiş boyutları kendisi yeniden normalize ediyor. Birkaç yüz kısa tutanak
# parçası için 768 yeterli; disk önbelleği 4 kat küçük kalır.
DEFAULT_EMBED_DIMS = 768


def embed_dims() -> int:
    raw = _env("EMBED_DIMS")
    try:
        n = int(raw) if raw else DEFAULT_EMBED_DIMS
    except ValueError as exc:
        raise LLMError(f"EMBED_DIMS bir tam sayı olmalı, '{raw}' verildi.") from exc
    if not 128 <= n <= 3072:
        raise LLMError(f"EMBED_DIMS 128–3072 arasında olmalı, {n} verildi.")
    return n


def max_output_for(role: str) -> int | None:
    env_name = MAX_OUTPUT_ENV.get(role)
    if env_name is None:
        return None
    raw = _env(env_name)
    if raw is None:
        return DEFAULT_MAX_OUTPUT[env_name]
    try:
        value = int(raw)
    except ValueError as exc:
        raise LLMError(f"{env_name}='{raw}' tam sayı olmalı (token).") from exc
    if value <= 0:
        raise LLMError(f"{env_name} pozitif olmalı.")
    return value


# =====================================================================
# Limitler (PLAN.md §2 tablosu; .env'deki LIMIT_<MODEL>=RPM,TPM,RPD ezer)
# =====================================================================
@dataclass(frozen=True)
class ModelLimits:
    rpm: int  # dakikadaki istek
    tpm: int  # dakikadaki token (girdi + çıktı)
    rpd: int  # günlük istek


BUILTIN_LIMITS: dict[str, ModelLimits] = {
    "gemini-3.8-flash": ModelLimits(5, 250_000, 20),
    "gemini-3.6-flash": ModelLimits(5, 250_000, 20),
    "gemini-3.5-flash-lite": ModelLimits(15, 250_000, 500),
    "gemini-3.1-flash-lite": ModelLimits(15, 250_000, 500),
    "gemini-2.5-flash-lite": ModelLimits(10, 250_000, 20),
    "gemma-4-31b-it": ModelLimits(30, 16_000, 14_400),
    "gemma-4-26b-a4b-it": ModelLimits(30, 16_000, 14_400),
    "gemini-embedding-2": ModelLimits(100, 30_000, 1_000),
}


# Tabloda olmayan bir model için en temkinli değerler (Flash: günde 20).
# İyimser bir varsayılan, bilinmeyen modelde kotayı fark etmeden bitirebilirdi.
CONSERVATIVE_LIMITS = ModelLimits(5, 250_000, 20)


def limits_env_name(model: str) -> str:
    return "LIMIT_" + re.sub(r"[^A-Za-z0-9]", "_", model).upper()


def limits_for(model: str) -> ModelLimits:
    raw = _env(limits_env_name(model))
    if raw:
        try:
            rpm, tpm, rpd = (int(x.strip()) for x in raw.split(","))
            return ModelLimits(rpm, tpm, rpd)
        except ValueError as exc:
            raise LLMError(
                f"{limits_env_name(model)}='{raw}' okunamadı; biçim RPM,TPM,RPD olmalı."
            ) from exc
    return BUILTIN_LIMITS.get(model, CONSERVATIVE_LIMITS)


# =====================================================================
# Model yetenekleri ve yedek yollar
# =====================================================================
THINKING_ORDER = ("minimal", "low", "medium", "high")


@dataclass(frozen=True)
class ModelCapabilities:
    system_instruction: bool = True
    json_schema: bool = True  # response_json_schema ile kısıtlı çıktı
    function_calling: bool = True
    # Desteklenen thinking_level değerleri. Boş: thinking_config hiç gönderilmez.
    thinking_levels: tuple[str, ...] = THINKING_ORDER


# Önek eşleşmesi: en uzun önek kazanır. Değerler belgeden (aistudio.google.com/docs/thinking,
# gemma.ai/deployment/gemini-api) ve `--probe` testlerinden (18.12.2026) gelir.
CAPABILITIES: dict[str, ModelCapabilities] = {
    "gemini-3": ModelCapabilities(),
    # 3.8 Flash'ta "minimal" yok; en düşük seviye "low" (belge).
    "gemini-3.8-flash": ModelCapabilities(thinking_levels=("low", "medium", "high")),
    # 2.5 Flash-Lite'ta düşünme varsayılan olarak kapalı; config göndermiyoruz.
    "gemini-2.5": ModelCapabilities(thinking_levels=()),
    # Gemma 4: düşünme yalnız açık/kapalı; "minimal" = kapalı, "high" = açık (belge).
    # `--probe gemma-4-31b-it` (18.12.2026): system_instruction, response_json_schema
    # ve function calling üçü de destekleniyor, yedek yola gerek yok. Yedek yollar
    # yine de kodda duruyor: bir yetenek bayrağını False yapmak yeterli.
    "gemma-4": ModelCapabilities(thinking_levels=("minimal", "high")),
}
ALL_FEATURES_ON = ModelCapabilities()


def capabilities_for(model: str) -> ModelCapabilities:
    matches = [p for p in CAPABILITIES if model.startswith(p)]
    if not matches:
        return ModelCapabilities()
    return CAPABILITIES[max(matches, key=len)]


def resolve_thinking_level(model: str, requested: str | None) -> str | None:
    """İstenen düşünme seviyesini modelin desteklediği en yakın seviyeye çeker.

    Neden: NPC turu < 3 sn hedefli, bu yüzden varsayılan "minimal". Ama
    gemini-3.8-flash minimal'i reddeder; o zaman bir üst seviye (low) seçilir.
    Seçilen gerçek seviye loga yazılır; bu bir deney değişkenidir (PLAN.md §2).
    """
    supported = capabilities_for(model).thinking_levels
    if not supported or requested in (None, "default"):
        return None
    if requested in supported:
        return requested
    if requested not in THINKING_ORDER:
        raise LLMError(f"Bilinmeyen THINKING_LEVEL: {requested}")
    req_i = THINKING_ORDER.index(requested)
    higher = [lv for lv in supported if THINKING_ORDER.index(lv) >= req_i]
    return higher[0] if higher else supported[-1]


# =====================================================================
# Dakikalık sınırlayıcı: RPM + TPM (kayan 60 saniyelik pencere)
# =====================================================================
class RateLimiter:
    """Model başına son 60 saniyedeki istekleri ve token'ları sayar.

    Kayan pencere neden? Sabit "dakika başı" sayacı, dakika sınırında iki kat
    patlamaya izin verir (59. ve 61. saniyede tam kota). Kayan pencere Google'ın
    sınırına daha yakın davranır.

    TPM için çağrıdan ÖNCE token sayısı tahmin edilir (karakter/3), çağrıdan
    sonra gerçek sayı (usage_metadata) ile düzeltilir. Gemma'nın 16K TPM'i,
    2–3K token'lık promptlarla dakikada ~5 çağrı demektir; RPM (30) burada
    asıl sınır değildir, TPM'dir.

    503 dönen istek: sunucu promptu işlemedi, o yüzden token'ı dakikalık bütçeden düşülmez
    (istek sayısı düşülür). Bu bir VARSAYIMDIR; Google belgelemiyor. Gemma'da isteklerin çoğu 503
    döndüğü için eski davranış bütçenin yarıdan fazlasını hiç işlenmemiş promptlara harcıyordu.
    Varsayım yanlışsa 429 gelir: model eski davranışa döner, penceredeki iadeler de geri alınır.

    Not: Sayaç süreç içidir. Oyun ve eval aynı anda aynı modeli kullanırsa
    birbirini görmez; 429 gelirse backoff devreye girer.
    """

    WINDOW = 60.0

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._events: dict[str, deque[list[float]]] = {}
        self._strict: set[str] = set()  # 429 görülen modeller: 503'ün token'ı yine sayılır

    def acquire(self, model: str, limits: ModelLimits, est_tokens: int,
                max_wait: float | None = None) -> list[float]:
        """Yer açılana kadar bekler. max_wait verilirse ve gereken bekleme
        bundan uzunsa beklemeden _WaitTooLong fırlatır (süre sınırı için)."""
        if est_tokens > limits.tpm:
            raise LLMError(
                f"Tahmini {est_tokens} token, {model} için dakikalık sınırı "
                f"({limits.tpm} TPM) tek başına aşıyor. Promptu kısaltın."
            )
        while True:
            with self._lock:
                now = self._clock()
                q = self._events.setdefault(model, deque())
                while q and q[0][0] <= now - self.WINDOW:
                    q.popleft()
                wait = 0.0
                if len(q) >= limits.rpm:
                    wait = q[0][0] + self.WINDOW - now
                else:
                    used = sum(ev[1] for ev in q)
                    if used + est_tokens > limits.tpm:
                        # En eski olaylar pencereden düştükçe yer açılır:
                        # yeterli token'ın boşalacağı ana kadar bekle.
                        need = used + est_tokens - limits.tpm
                        freed = 0.0
                        for ts, toks in q:
                            freed += toks
                            if freed >= need:
                                wait = ts + self.WINDOW - now
                                break
                if wait <= 0:
                    event = [now, float(est_tokens)]
                    q.append(event)
                    return event
            if max_wait is not None and wait > max_wait:
                raise _WaitTooLong(wait)
            if max_wait is not None:
                max_wait -= wait
            log.info("%s: dakikalık sınır, %.1f sn bekleniyor", model, wait)
            self._sleep(wait + 0.05)

    def refund_503(self, model: str, event: list[float]) -> None:
        """503 dönen isteğin token'ını geri verir; 429 görülmüş modelde vermez."""
        with self._lock:
            if model not in self._strict:
                event.append(event[1])   # iade edilen miktar: varsayım bozulursa geri yazılır
                event[1] = 0.0

    def on_429(self, model: str) -> bool:
        """Dakikalık sınır aşıldı: iadeler kapanır. İlk seferinde True (loglamak için)."""
        with self._lock:
            if model in self._strict:
                return False
            self._strict.add(model)
            for ev in self._events.get(model, ()):
                if len(ev) > 2:
                    ev[1] = ev.pop()
            return True

    def settle(self, event: list[float], actual_tokens: int) -> None:
        """Tahmini token sayısını gerçek sayıyla değiştirir."""
        with self._lock:
            event[1] = float(actual_tokens)


# =====================================================================
# Günlük sayaç: logs/quota.json (İstanbul 11:00'de sıfırlanır)
# =====================================================================
# Google günlük kotayı Pasifik saatiyle gece yarısı sıfırlar. Kışın (PST, UTC-8)
# bu 08:00 UTC = İstanbul 11:00'dir (İstanbul 2016'dan beri sabit UTC+3).
# Yazın (PDT) 10:00 olur; proje Aralık'ta bittiği için sabit 11:00 kullanıyoruz
# ve tzdata bağımlılığı eklemiyoruz.
IST = timezone(timedelta(hours=3), "TRT")
RESET_HOUR_IST = 11


def quota_window_start(now: datetime | None = None) -> datetime:
    now = (now or datetime.now(IST)).astimezone(IST)
    start = now.replace(hour=RESET_HOUR_IST, minute=0, second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    return start


class DailyQuota:
    """Model başına günlük istek sayacı. Dosyada durur ki süreçler arası
    (oyun, eval, CLI) ve yeniden başlatmalarda korunsun.

    Sayım, isteği GÖNDERMEDEN önce yapılır: kota bittiyse istek hiç gitmez.
    Başarısız denemeler de sayılır; Google'ın sayımı belirsiz olduğu için
    temkinli tarafta kalıyoruz.
    """

    WARN_RATIO = 0.8

    def __init__(self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(IST)):
        self.path = path
        self._now = now
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        window = quota_window_start(self._now()).isoformat()
        data: dict[str, Any] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                log.warning("%s bozuk, sıfırdan başlanıyor", self.path)
        if data.get("window_start") != window:
            data = {"window_start": window, "counts": {}}
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomik: yarım yazılmış dosya kalmaz

    def next_reset(self) -> datetime:
        return quota_window_start(self._now()) + timedelta(days=1)

    def consume(self, model: str, rpd: int) -> int:
        with self._lock:
            data = self._load()
            used = int(data["counts"].get(model, 0))
            if used >= rpd:
                raise QuotaExceededError(
                    f"{model} günlük kotası doldu ({used}/{rpd}). Kota İstanbul saatiyle "
                    f"{self.next_reset():%d.%m %H:%M}'de yenilenir. Bu arada .env'de rol "
                    f"modelini değiştirebilir ya da LLM_MODE=mock ile çalışabilirsiniz."
                )
            data["counts"][model] = used + 1
            self._save(data)
        if used + 1 >= rpd * self.WARN_RATIO > used:
            log.warning("%s günlük kotanın %%%d'ine ulaştı (%d/%d)",
                        model, int(self.WARN_RATIO * 100), used + 1, rpd)
        return used + 1

    def mark_exhausted(self, model: str, rpd: int) -> None:
        """Google 'günlük kota bitti' dediğinde yerel sayacı da doldurur."""
        with self._lock:
            data = self._load()
            data["counts"][model] = max(rpd, int(data["counts"].get(model, 0)))
            self._save(data)

    def status(self) -> dict[str, Any]:
        with self._lock:
            data = self._load()
        return {
            "window_start": data["window_start"],
            "next_reset": self.next_reset().isoformat(),
            "counts": {m: {"used": n, "rpd": limits_for(m).rpd}
                       for m, n in sorted(data["counts"].items())},
        }


def request_totals(calls_path: Path, since: datetime | None = None,
                   until: datetime | None = None) -> dict[str, dict[str, int]]:
    """Çağrı kaydından model başına giden ve başarılı HTTP isteği (varsayılan: bu kota günü).
    Günlük sayaç ikisini ayırmaz; Google'ın 503'leri sayıp saymadığı bilinmediği için ayrı gösterilir."""
    since = since or quota_window_start()
    out: dict[str, dict[str, int]] = {}
    if not calls_path.exists():
        return out
    for line in calls_path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        ts = datetime.fromisoformat(r["ts"])
        if r.get("mode") != "live" or ts < since or (until and ts > until):
            continue
        # Embedding kayıtlarında attempt_log yok: deneme sayısı ve sonuçtan hesaplanır.
        tries = r.get("attempt_log") or [{"ok": r["status"] == "ok" and i == r["attempts"]}
                                         for i in range(1, r.get("attempts", 0) + 1)]
        c = out.setdefault(r["model"], {"giden": 0, "basarili": 0})
        c["giden"] += len(tries)
        c["basarili"] += sum(bool(t["ok"]) for t in tries)
    return out


# =====================================================================
# Sonuç nesneleri
# =====================================================================
@dataclass
class Usage:
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LLMResult:
    text: str
    model: str
    role: str
    prompt_hash: str
    usage: Usage
    latency_ms: int
    total_ms: int
    attempts: int
    mode: str
    thinking_level: str | None
    fallbacks: list[str] = field(default_factory=list)
    parsed: BaseModel | None = None
    parse_error: str | None = None
    finish_reason: str | None = None
    function_calls: list[types.FunctionCall] = field(default_factory=list)
    # Modelin cevabı, API'den geldiği hâliyle (araç çağrısı parçaları dahil).
    # Araç döngüsünde konuşmaya BU nesne eklenir, yeniden kurulmuş bir kopyası
    # değil: Gemini 3 araç çağrısı parçalarına "thought_signature" koyar ve bir
    # sonraki istekte aynen geri ister (game/assistant.py).
    model_content: types.Content | None = None
    # Her denemenin kaydı: {n, ms, ok, code, error, backoff_ms, limiter_ms}.
    attempt_log: list[dict[str, Any]] = field(default_factory=list)
    # Modele gerçekten giden istek (yedek yollar uygulanmış hâli). Prompt Lab
    # "bu turda modelin gördüğü prompt"u buradan gösterir.
    sent_system: str | None = None
    sent_contents: list[types.Content] = field(default_factory=list)


@dataclass
class _RawResponse:
    text: str
    usage: Usage
    function_calls: list[types.FunctionCall]
    finish_reason: str | None = None  # "MAX_TOKENS" → çıktı sınırda kesildi
    model_content: types.Content | None = None


@dataclass
class MockRequest:
    """Mock yanıt üreticilerine verilen istek özeti."""
    role: str
    model: str
    system: str | None
    contents: list[types.Content]
    schema: type[BaseModel] | None
    tools: list[types.Tool] | None
    tool_mode: str | None = None  # "NONE" → araç çağırması yasak (döngünün son çağrısı)


# =====================================================================
# Yardımcılar
# =====================================================================
Contents = str | Sequence[types.Content]


def user_turn(text: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=text)])


def model_turn(text: str) -> types.Content:
    return types.Content(role="model", parts=[types.Part(text=text)])


def _normalize_contents(contents: Contents) -> list[types.Content]:
    if isinstance(contents, str):
        return [user_turn(contents)]
    return [c.model_copy(deep=True) for c in contents]


def _contents_text(contents: Sequence[types.Content]) -> str:
    out = []
    for c in contents:
        for p in c.parts or []:
            if p.text:
                out.append(p.text)
            elif p.function_call:
                out.append(json.dumps(p.function_call.model_dump(mode="json"), ensure_ascii=False))
            elif p.function_response:
                out.append(json.dumps(p.function_response.model_dump(mode="json"), ensure_ascii=False))
    return "\n".join(out)


def compute_prompt_hash(system: str | None, contents: Sequence[types.Content],
                        schema: type[BaseModel] | None,
                        tools: Sequence[types.Tool] | None) -> str:
    """İsteğin model-bağımsız parmak izi. Eval önbelleği anahtarının parçası.

    Yedek yollar uygulanmadan ÖNCEKİ istek hash'lenir: aynı prompt tasarımı
    farklı modellerde aynı hash'i alır, model ayrı alan olarak tutulur.
    """
    payload = {
        "system": system,
        "contents": [c.model_dump(mode="json", exclude_none=True) for c in contents],
        "schema": schema.model_json_schema() if schema else None,
        "tools": [t.model_dump(mode="json", exclude_none=True) for t in tools] if tools else None,
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def estimate_tokens(text: str) -> int:
    # Türkçe metinde Gemini tokenizer'ı kabaca 3 karakter/token verir.
    # Tahmin yalnız TPM sınırlayıcı için; gerçek sayı yanıttan alınır.
    return max(1, len(text) // 3)


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_structured(schema: type[T], text: str) -> T:
    """Model metnini şemaya göre doğrular.

    Gemini'nin kısıtlı JSON çıktısı bile koddan doğrulanır: API'nin "şemaya
    uydum" demesine değil Pydantic'e güveniyoruz (kural 5). Yedek yolda model
    metni ```json bloğuna sarabilir ya da öncesine cümle ekleyebilir; bunlar
    temizlenir.
    """
    cleaned = _FENCE_RE.sub("", text.strip())
    try:
        return schema.model_validate_json(cleaned)
    except ValidationError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        return schema.model_validate_json(cleaned[start:end + 1])


def _example_from_json_schema(node: dict[str, Any], defs: dict[str, Any], key: str = "") -> Any:
    """JSON şemasından geçerli bir örnek değer üretir (mock modu için)."""
    if "$ref" in node:
        return _example_from_json_schema(defs[node["$ref"].split("/")[-1]], defs, key)
    if "const" in node:
        return node["const"]
    if "enum" in node:
        return node["enum"][0]
    if "default" in node:
        return node["default"]
    for alt in ("anyOf", "oneOf"):
        if alt in node:
            options = [o for o in node[alt] if o.get("type") != "null"] or node[alt]
            return _example_from_json_schema(options[0], defs, key)
    typ = node.get("type")
    if isinstance(typ, list):
        typ = next((t for t in typ if t != "null"), "null")
    if typ == "object":
        return {k: _example_from_json_schema(v, defs, k)
                for k, v in node.get("properties", {}).items()}
    if typ == "array":
        return [_example_from_json_schema(node.get("items", {}), defs, key)
                for _ in range(node.get("minItems", 0))]
    if typ == "string":
        return f"(mock) {key}" if key else "(mock)"
    if typ == "integer":
        return int(node.get("minimum", 0))
    if typ == "number":
        return float(node.get("minimum", 0))
    if typ == "boolean":
        return False
    return None


def mock_example(schema: type[BaseModel]) -> BaseModel:
    js = schema.model_json_schema()
    data = _example_from_json_schema(js, js.get("$defs", {}))
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise LLMError(
            f"{schema.__name__} için otomatik mock örneği üretilemedi ({exc.error_count()} hata). "
            f"register_mock_responder() ile bu rol için mock yanıt tanımlayın."
        ) from exc


# Rol → mock yanıt üreticisi. Sonraki aşamalar (ör. NPC) daha gerçekçi mock
# yanıtlar kaydedebilir; kayıt yoksa şemadan otomatik örnek üretilir.
MockResponder = Callable[[MockRequest], "str | BaseModel | dict[str, Any]"]
_MOCK_RESPONDERS: dict[str, MockResponder] = {}


def register_mock_responder(role: str, fn: MockResponder) -> None:
    _MOCK_RESPONDERS[role] = fn


# =====================================================================
# Arka uçlar: gerçek (live) ve sahte (mock)
# =====================================================================
class _LiveBackend:
    def __init__(self) -> None:
        from google import genai  # yalnız live modda yüklenir

        key = _env("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY tanımlı değil (.env). Mock için LLM_MODE=mock.")
        # SDK'nın İÇ yeniden denemesi KAPALI (attempts=1). SDK varsayılanda her
        # çağrıyı 5 kez dener; bizim 4 denememizle çarpılınca tek çağrı 20 gerçek
        # isteğe dönüşür, üstelik bu istekler günlük sayacımıza yansımaz.
        # Aşama 1'de canlı testte bulundu: 4 denemelik 503 zinciri 179 sn sürdü.
        # Backoff tek katmanda, bizde: sayılır, loglanır, test edilir.
        # timeout (ms): asılı kalan bir istek oyuncuyu sonsuza dek bekletmesin.
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1), timeout=90_000))

    def generate(self, model: str, contents: list[types.Content],
                 config: types.GenerateContentConfig, req: MockRequest) -> _RawResponse:
        resp = self.client.models.generate_content(model=model, contents=contents, config=config)
        parts: list[types.Part] = []
        if resp.candidates and resp.candidates[0].content and resp.candidates[0].content.parts:
            parts = resp.candidates[0].content.parts
        # Düşünce (thought) parçaları cevaba karışmasın: yalnız asıl metin.
        text = "".join(p.text for p in parts if p.text and not p.thought)
        um = resp.usage_metadata
        usage = Usage(
            prompt_tokens=(um.prompt_token_count or 0) if um else 0,
            output_tokens=(um.candidates_token_count or 0) if um else 0,
            thoughts_tokens=(um.thoughts_token_count or 0) if um else 0,
            total_tokens=(um.total_token_count or 0) if um else 0,
        )
        finish = None
        if resp.candidates and resp.candidates[0].finish_reason is not None:
            fr = resp.candidates[0].finish_reason
            finish = getattr(fr, "name", None) or str(fr)
        content = resp.candidates[0].content if resp.candidates else None
        return _RawResponse(text=text, usage=usage, function_calls=list(resp.function_calls or []),
                            finish_reason=finish, model_content=content)

    def embed(self, model: str, texts: list[str], dims: int | None = None) -> list[list[float]]:
        # Her metin AYRI bir Content: gemini-embedding-2 tek Content içindeki
        # birden çok parçayı TEK bir vektörde birleştirir (belge, 19.12.2026).
        contents = [types.Content(parts=[types.Part(text=t)]) for t in texts]
        cfg = types.EmbedContentConfig(output_dimensionality=dims) if dims else None
        resp = self.client.models.embed_content(model=model, contents=contents, config=cfg)
        return [list(e.values or []) for e in resp.embeddings or []]

    def list_models(self) -> list[types.Model]:
        return list(self.client.models.list())


class _MockBackend:
    """Ağa çıkmayan sahte istemci. Arayüz ve durum motoru bu modda geliştirilir."""

    def generate(self, model: str, contents: list[types.Content],
                 config: types.GenerateContentConfig, req: MockRequest) -> _RawResponse:
        responder = _MOCK_RESPONDERS.get(req.role)
        out: Any
        if responder:
            out = responder(req)
        elif req.schema is not None:
            out = mock_example(req.schema)
        else:
            out = f"(mock) {req.role} cevabı."
        if isinstance(out, list) and out and all(isinstance(x, types.FunctionCall) for x in out):
            # Mock araç çağrısı: canlı API'nin döndürdüğü biçimde (model turu + çağrılar).
            p_tok = estimate_tokens((req.system or "") + _contents_text(contents))
            content = types.Content(role="model", parts=[types.Part(function_call=fc) for fc in out])
            return _RawResponse(text="", usage=Usage(p_tok, 10, 0, p_tok + 10), function_calls=list(out),
                                finish_reason="STOP", model_content=content)
        if isinstance(out, BaseModel):
            text = out.model_dump_json()
        elif isinstance(out, dict):
            text = json.dumps(out, ensure_ascii=False)
        else:
            text = str(out)
        p_tok = estimate_tokens((req.system or "") + _contents_text(contents))
        o_tok = estimate_tokens(text)
        return _RawResponse(text=text, usage=Usage(p_tok, o_tok, 0, p_tok + o_tok), function_calls=[],
                            finish_reason="STOP", model_content=model_turn(text))

    def embed(self, model: str, texts: list[str], dims: int | None = None) -> list[list[float]]:
        # Deterministik sahte vektörler: aynı metin hep aynı vektörü alır,
        # böylece RAG kodu mock modda da tutarlı sonuç verir.
        vecs = []
        for t in texts:
            rng = random.Random(hashlib.sha256(t.encode("utf-8")).digest())
            v = [rng.gauss(0, 1) for _ in range(64)]
            n = sum(x * x for x in v) ** 0.5
            vecs.append([x / n for x in v])
        return vecs


# =====================================================================
# Hata sınıflandırma ve backoff
# =====================================================================
RETRYABLE_CODES = {429, 500, 502, 503, 504}
_RETRY_DELAY_RE = re.compile(r"retry(?:Delay)?['\"]?\s*[:=]?\s*['\"]?(?:in\s+)?(\d+(?:\.\d+)?)s", re.I)


def _is_daily_quota_error(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 429 and "PerDay" in str(exc)


def _transport_error_types() -> tuple[type[BaseException], ...]:
    """Ağ/zaman aşımı hata sınıfları. google-genai 3.x `httpx2` kullanıyor
    (httpx'in ayrı ad alanlı çatalı; sınıfları birbirinin örneği DEĞİL).
    Aşama 1.1'de bulundu: yalnız `httpx`e bakan eski kod bu hataları hiç
    yeniden denemiyordu, çünkü ortamda httpx kurulu bile değil."""
    found: list[type[BaseException]] = []
    for name in ("httpx", "httpx2"):
        try:
            mod = __import__(name)
        except ImportError:
            continue
        found.append(mod.TransportError)  # TimeoutException da bunun alt sınıfı
    return tuple(found)


_TRANSPORT_ERRORS = _transport_error_types()


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, genai_errors.APIError):
        return exc.code in RETRYABLE_CODES
    return bool(_TRANSPORT_ERRORS) and isinstance(exc, _TRANSPORT_ERRORS)


def backoff_delay(attempt: int, exc: Exception | None = None,
                  base: float = 2.0, cap: float = 60.0, fast_first: bool = False,
                  patient: bool = False) -> float:
    """Üstel geri çekilme: 2, 4, 8, ... sn (+%0–25 rastgele sapma), en fazla 60 sn.

    Sapma (jitter) neden? Aynı anda 429 alan istekler aynı anda tekrar
    denemesin. Google yanıtında retryDelay verdiyse ondan kısa beklenmez.
    fast_first (oyun rolleri): ilk 503'ten sonra 0,5 sn. Sonraki denemeler aynı üstel seri.
    patient (eval): 503'te 15, 30, 60 sn. 429 ve ötekiler olağan seriyi izler.
    """
    if patient and getattr(exc, "code", None) == 503:
        base = EVAL_503_BASE_S
    delay = min(cap, base * (2 ** (attempt - 1)))
    if fast_first and attempt == 1 and getattr(exc, "code", None) == 503:
        delay = FAST_FIRST_RETRY_S
    if exc is not None:
        m = _RETRY_DELAY_RE.search(str(exc))
        if m:
            delay = max(delay, min(cap, float(m.group(1))))
    return delay * (1 + random.uniform(0, 0.25))


# =====================================================================
# İstemci
# =====================================================================
class LLMClient:
    def __init__(self, mode: Literal["live", "mock"] | None = None,
                 log_dir: Path | None = None, max_attempts: int = 4,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 batch: bool = False):
        """batch=True: eval koşucusu. Model ve prompt aynı kalır, yalnız BEKLEME politikası
        değişir: her rol eval süre sınırını ve uzun 503 bekleyişini alır, hızlı ilk deneme yoktur
        (oyuncu beklemiyor; sabırlı olmak vakanın eksik kalmasından iyidir)."""
        self.batch = batch
        self.mode = (mode or _env("LLM_MODE") or "mock").lower()
        if self.mode not in ("live", "mock"):
            raise LLMError(f"LLM_MODE 'live' ya da 'mock' olmalı, '{self.mode}' verildi.")
        self.log_dir = log_dir or ROOT / "logs"
        self.calls_path = self.log_dir / "llm_calls.jsonl"
        self.quota = DailyQuota(self.log_dir / "quota.json")
        self.limiter = RateLimiter(clock=clock, sleep=sleep)
        self.max_attempts = max_attempts
        self._sleep = sleep
        self._clock = clock  # süre sınırı için; testlerde sahte saat verilir
        self._backend: _LiveBackend | _MockBackend | None = None
        self._log_lock = threading.Lock()

    @property
    def backend(self) -> _LiveBackend | _MockBackend:
        if self._backend is None:
            self._backend = _LiveBackend() if self.mode == "live" else _MockBackend()
        return self._backend

    def _settle_failed(self, model: str, event: list[float], est: int, exc: Exception) -> str | None:
        """Başarısız isteğin token hesabı. Döndürdüğü not çağrı kaydına (attempt_log) girer."""
        code = getattr(exc, "code", None)
        if code == 503:
            self.limiter.refund_503(model, event)
            return None
        self.limiter.settle(event, est)
        if code == 429 and self.limiter.on_429(model):
            note = "429 geldi: 503 dönen isteklerin token'ı bu koşuda yeniden sayılıyor"
            log.warning("%s: %s", model, note)
            return note
        return None

    def _cls(self, role: str) -> Literal["game", "eval"]:
        return "eval" if self.batch else role_class(role)

    # ---------------------------------------------------------------- log
    def _write_log(self, record: dict[str, Any]) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with self._log_lock, open(self.calls_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------ istek kur
    def _build_request(self, *, model: str, caps: ModelCapabilities, system: str | None,
                       contents: list[types.Content], schema: type[BaseModel] | None,
                       tools: list[types.Tool] | None, temperature: float | None,
                       max_output_tokens: int | None, thinking_level: str | None,
                       tool_mode: str | None = None,
                       ) -> tuple[str | None, list[types.Content], types.GenerateContentConfig, list[str]]:
        """Modelin yeteneklerine göre isteği kurar; gerekirse yedek yolları uygular."""
        fallbacks: list[str] = []
        sys_text = system
        contents = [c.model_copy(deep=True) for c in contents]

        # Yedek 1: JSON şeması desteklenmiyorsa şemayı metin olarak sisteme ekle.
        if schema is not None and not caps.json_schema:
            instr = render_prompt(
                "altyapi/json_yedek.md",
                schema_json=json.dumps(schema.model_json_schema(), ensure_ascii=False, indent=2),
            )
            sys_text = f"{sys_text}\n\n{instr}" if sys_text else instr
            fallbacks.append("json_in_prompt")

        # Yedek 2: system_instruction desteklenmiyorsa ilk kullanıcı mesajının başına ekle.
        if sys_text and not caps.system_instruction:
            wrapper = render_prompt("altyapi/sistem_yedek.md", system=sys_text)
            first_user = next((c for c in contents if c.role == "user"), None)
            if first_user is None:
                contents.insert(0, user_turn(wrapper))
            else:
                first_user.parts = [types.Part(text=wrapper)] + list(first_user.parts or [])
            sys_text = None
            fallbacks.append("system_in_user")

        if tools and not caps.function_calling:
            # Aşama 1 testinde kullanılan modellerin hepsi destekliyor; destek
            # olmayan bir modele araç verilirse sessizce yok saymak yerine dur.
            raise LLMError(f"{model} function calling desteklemiyor; bu rolü başka modelde koşturun.")

        cfg: dict[str, Any] = {"system_instruction": sys_text, "temperature": temperature,
                               "max_output_tokens": max_output_tokens}
        if thinking_level:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
        if schema is not None and caps.json_schema:
            # response_json_schema: Pydantic'in ürettiği şema olduğu gibi gider;
            # alan sırası (ör. NPC'de ic_ses → cevap) korunur.
            cfg["response_mime_type"] = "application/json"
            cfg["response_json_schema"] = schema.model_json_schema()
        if tools:
            cfg["tools"] = tools
            if tool_mode:
                # "NONE": araçlar tanımlı kalır (geçmişte araç çağrıları var) ama
                # model bu çağrıda araç ÇAĞIRAMAZ, metinle cevap vermek zorunda.
                cfg["tool_config"] = types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(mode=tool_mode))
        # Otomatik fonksiyon çağırma (AFC) her zaman KAPALI: araç döngüsünü
        # assistant.py elle yürütür ki her adım loglanıp Prompt Lab'de
        # gösterilebilsin (PLAN.md §2). SDK'nın kendi döngüsü bu izi gizlerdi.
        cfg["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
        config = types.GenerateContentConfig(**{k: v for k, v in cfg.items() if v is not None})
        return sys_text, contents, config, fallbacks

    # -------------------------------------------------------------- üretim
    def generate(self, *, role: str, contents: Contents, system: str | None = None,
                 model: str | None = None, schema: type[BaseModel] | None = None,
                 tools: list[types.Tool] | None = None, tool_mode: str | None = None,
                 temperature: float | None = 0.7,
                 max_output_tokens: int | None = None, thinking_level: str | None = None,
                 prompt_id: str | None = None,
                 capabilities_override: ModelCapabilities | None = None,
                 deadline_s: float | None = None, tag: str | None = None,
                 _deadline_at: float | None = None) -> LLMResult:
        """Tek bir LLM çağrısı. schema verilirse sonuç `parsed`/`parse_error` taşır.

        thinking_level: None → .env'deki THINKING_LEVEL (varsayılan minimal);
        "default" → thinking_config hiç gönderilmez (modelin kendi varsayılanı).
        deadline_s: toplam süre sınırı; None → rol sınıfına göre .env
        (CALL_DEADLINE_GAME_S / CALL_DEADLINE_EVAL_S). Aşılırsa CallDeadlineError.
        tag: yalnız loga yazılır (eval'de vaka adı); hangi çağrı hangi vakanındı sorusu için.
        """
        t_start = time.perf_counter()
        wait_cls = self._cls(role)
        budget = deadline_s if deadline_s is not None else deadline_for(role, wait_cls)
        attempt_cap = attempt_timeout_for(wait_cls)
        clock_start = self._clock()
        if _deadline_at is None:  # generate_structured ortak bitiş anını verir
            _deadline_at = clock_start + budget
        model = model or model_for(role)
        if max_output_tokens is None and schema is not None:
            max_output_tokens = max_output_for(role)
        caps = capabilities_override or capabilities_for(model)
        limits = limits_for(model)
        norm = _normalize_contents(contents)
        p_hash = compute_prompt_hash(system, norm, schema, tools)
        requested_level = thinking_level if thinking_level is not None else (_env("THINKING_LEVEL") or "minimal")
        level = resolve_thinking_level(model, requested_level)

        sent_system, sent_contents, config, fallbacks = self._build_request(
            model=model, caps=caps, system=system, contents=norm, schema=schema, tools=tools,
            temperature=temperature, max_output_tokens=max_output_tokens, thinking_level=level,
            tool_mode=tool_mode)
        req = MockRequest(role=role, model=model, system=system, contents=norm, schema=schema, tools=tools,
                          tool_mode=tool_mode)
        est = estimate_tokens((sent_system or "") + _contents_text(sent_contents)) + (max_output_tokens or 512)

        record: dict[str, Any] = {
            "ts": datetime.now(IST).isoformat(timespec="seconds"), "mode": self.mode,
            "role": role, "model": model, "prompt_id": prompt_id, "prompt_hash": p_hash,
            "schema": schema.__name__ if schema else None,
            "tools": [d.name for t in tools or [] for d in t.function_declarations or []] or None,
            "thinking_level": level, "temperature": temperature, "fallbacks": fallbacks,
            "deadline_s": budget, "tool_mode": tool_mode, "tag": tag,
        }
        # Aynı liste nesnesi her log satırına girer: çağrı nasıl biterse bitsin
        # (ok, hata, süre sınırı) o ana kadarki bütün denemeler kayıtta olur.
        tries: list[dict[str, Any]] = record.setdefault("attempt_log", [])

        def deadline_error(attempts: int, last_error: str | None) -> CallDeadlineError:
            err = CallDeadlineError(model=model, role=role, deadline_s=budget,
                                    elapsed_s=self._clock() - clock_start,
                                    attempts=attempts, last_error=last_error)
            self._write_log({**record, "status": "deadline", "attempts": attempts,
                             "total_ms": int((time.perf_counter() - t_start) * 1000),
                             "error": str(err)[:500]})
            return err

        raw: _RawResponse | None = None
        attempt = 0
        last_error: str | None = None
        while raw is None:
            remaining = _deadline_at - self._clock()
            if remaining <= 0:
                raise deadline_error(attempt, last_error)
            attempt += 1
            event = None
            wait_start = self._clock()
            if self.mode == "live":
                try:
                    event = self.limiter.acquire(model, limits, est, max_wait=remaining)
                except _WaitTooLong as exc:
                    raise deadline_error(attempt - 1, str(exc)) from exc
                self.quota.consume(model, limits.rpd)
            # İstek başına HTTP zaman aşımı = kalan süre, oyunda en çok deneme sınırı.
            # Böylece asılı kalan tek bir istek bütün bütçeyi yiyemez. (SDK'nın iç
            # retry'ı burada da kapalı.)
            remaining = max(1.0, _deadline_at - self._clock())
            http_s = min(remaining, attempt_cap)
            # SDK bu süreyi X-Server-Timeout başlığıyla sunucuya da yollar ve API 10 sn'den
            # kısasını 400 ile reddeder. Kısa kalan sürede başlığı elle 10 yapıyoruz:
            # isteği bizim tarafımızda http_s keser, sunucu ise reddetmez.
            headers = {"X-Server-Timeout": f"{API_MIN_TIMEOUT_S:.0f}"} if http_s < API_MIN_TIMEOUT_S else None
            attempt_config = config.model_copy(update={"http_options": types.HttpOptions(
                timeout=int(http_s * 1000), headers=headers,
                retry_options=types.HttpRetryOptions(attempts=1))})
            t0 = time.perf_counter()
            c0 = self._clock()
            entry: dict[str, Any] = {"n": attempt, "limiter_ms": int((c0 - wait_start) * 1000)}
            try:
                raw = self.backend.generate(model, sent_contents, attempt_config, req)
                tries.append({**entry, "ok": True, "ms": int((self._clock() - c0) * 1000)})
            except Exception as exc:  # noqa: BLE001: sınıflandırıp yeniden fırlatıyoruz
                entry.update(ok=False, ms=int((self._clock() - c0) * 1000), code=getattr(exc, "code", None),
                             error=f"{type(exc).__name__}: {str(exc)[:160]}")
                tries.append(entry)
                if event is not None and (note := self._settle_failed(model, event, est, exc)):
                    entry["limiter"] = note
                if _is_daily_quota_error(exc):
                    self.quota.mark_exhausted(model, limits.rpd)
                    self._write_log({**record, "status": "quota", "attempts": attempt,
                                     "error": str(exc)[:500]})
                    raise QuotaExceededError(
                        f"Google {model} için günlük kotanın bittiğini bildirdi. "
                        f"Yenilenme: İstanbul {self.quota.next_reset():%d.%m %H:%M}.") from exc
                if wait_cls == "eval" and defers_503(model) and getattr(exc, "code", None) == 503:
                    self._write_log({**record, "status": "busy", "attempts": attempt,
                                     "total_ms": int((time.perf_counter() - t_start) * 1000), "error": str(exc)[:200]})
                    raise ServiceBusyError(f"{model} dolu (503)", GEMMA_503_WAIT_S) from exc
                if _is_retryable(exc) and attempt < self.max_attempts:
                    last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
                    delay = backoff_delay(attempt, exc, fast_first=wait_cls == "game", patient=wait_cls == "eval")
                    # Bekleme sonrası süre kalmayacaksa beklemenin anlamı yok:
                    # hemen, anlaşılır bir hatayla dur.
                    if self._clock() + delay >= _deadline_at:
                        raise deadline_error(attempt, last_error) from exc
                    log.warning("%s deneme %d başarısız (%s); %.1f sn sonra tekrar",
                                model, attempt, str(exc)[:120], delay)
                    entry["backoff_ms"] = int(delay * 1000)
                    self._sleep(delay)
                    continue
                self._write_log({**record, "status": "error", "attempts": attempt,
                                 "total_ms": int((time.perf_counter() - t_start) * 1000),
                                 "error": f"{type(exc).__name__}: {str(exc)[:500]}"})
                raise LLMError(f"{model} çağrısı başarısız ({attempt} deneme): {exc}") from exc
            if event is not None:
                self.limiter.settle(event, raw.usage.total_tokens or est)
            latency_ms = int((time.perf_counter() - t0) * 1000)
        # İki gecikme: latency_ms = başarılı denemenin model süresi (model
        # karşılaştırması için); total_ms = bekleme + yeniden denemeler dahil,
        # oyuncunun gerçekten beklediği süre.
        total_ms = int((time.perf_counter() - t_start) * 1000)

        result = LLMResult(
            text=raw.text, model=model, role=role, prompt_hash=p_hash, usage=raw.usage,
            latency_ms=latency_ms, total_ms=total_ms, attempts=attempt, mode=self.mode,
            thinking_level=level,
            fallbacks=fallbacks, function_calls=raw.function_calls,
            sent_system=sent_system, sent_contents=sent_contents, model_content=raw.model_content,
            attempt_log=tries,
        )
        result.finish_reason = raw.finish_reason
        if schema is not None:
            if raw.finish_reason == "MAX_TOKENS":
                # Kesilmiş JSON tesadüfen ayrışsa bile güvenilmez: geçersiz say.
                result.parse_error = (f"Çıktı {max_output_tokens} token sınırında kesildi; "
                                      "cevabı kısa tut ve JSON'u eksiksiz kapat.")
            else:
                try:
                    result.parsed = parse_structured(schema, raw.text)
                except (ValidationError, ValueError) as exc:
                    result.parse_error = str(exc)[:1000]

        status = "invalid_output" if result.parse_error else "ok"
        self._write_log({**record, "status": status, "attempts": attempt,
                         "latency_ms": latency_ms, "total_ms": total_ms,
                         "prompt_tokens": raw.usage.prompt_tokens, "output_tokens": raw.usage.output_tokens,
                         "thoughts_tokens": raw.usage.thoughts_tokens, "total_tokens": raw.usage.total_tokens,
                         "function_calls": [fc.name for fc in raw.function_calls] or None,
                         "max_output_tokens": max_output_tokens, "finish_reason": raw.finish_reason,
                         "error": result.parse_error,
                         # Geçersiz çıktının sonu: pilotta kesilmenin nedeni bu kayıt olmadığı için bulunamadı.
                         **({"raw_tail": raw.text[-600:]} if result.parse_error else {})})
        return result

    def generate_structured(self, *, schema: type[T], role: str, contents: Contents,
                            retries_on_invalid: int = 1, **kwargs: Any) -> LLMResult:
        """Şemaya uyan, doğrulanmış çıktı döndürür ya da StructuredOutputError fırlatır.

        Geçersiz çıktıda modelin kendi yanıtı ve doğrulama hatası konuşmaya
        eklenip BİR KEZ yeniden istenir (kural 5). Sınırsız döngü yok:
        `retries_on_invalid` ile sınırlı.

        RESTART_ON_TRUNCATION rollerinde token sınırında KESİLEN çıktı düzelttirilmez, aynı
        soru baştan sorulur (fallbacks: "restart"). Biçimi bozuk ama tam çıktı yine düzelttirilir.
        """
        convo = _normalize_contents(contents)
        # Süre sınırı düzeltme denemesini de KAPSAR: oyuncu iki çağrının
        # toplamını bekliyor. Tek bir mutlak bitiş anı iki çağrıya paylaştırılır.
        budget = kwargs.get("deadline_s")
        budget = budget if budget is not None else deadline_for(role, self._cls(role))
        kwargs["deadline_s"] = budget
        kwargs["_deadline_at"] = self._clock() + budget
        result = self.generate(role=role, contents=convo, schema=schema, **kwargs)
        tries = 0
        while result.parsed is None and tries < retries_on_invalid:
            tries += 1
            if result.finish_reason == "MAX_TOKENS" and role in RESTART_ON_TRUNCATION:
                retry = self.generate(role=role, contents=contents, schema=schema, **kwargs)
                retry.fallbacks = retry.fallbacks + ["restart"]
                result = retry
                continue
            convo = convo + [model_turn(result.text or "(boş yanıt)"),
                             user_turn(render_prompt("altyapi/json_duzeltme.md", error=result.parse_error))]
            retry = self.generate(role=role, contents=convo, schema=schema, **kwargs)
            retry.fallbacks = retry.fallbacks + ["json_correction"]
            result = retry
        if result.parsed is None:
            raise StructuredOutputError(
                f"{result.model} şemaya uyan çıktı vermedi ({schema.__name__}): {result.parse_error}",
                raw_text=result.text, result=result)
        return result

    # ------------------------------------------------------------ embedding
    def embed(self, texts: list[str], *, role: str = "embed", model: str | None = None,
              dims: int | None = None) -> list[list[float]]:
        """Metinleri tek istekte (toplu) gömer. 429/5xx'te generate ile aynı
        üstel geri çekilme; her deneme günlük sayaçtan düşer (kural 4).
        Görev öneki (sorgu/belge) çağıranın işidir: game/rag.py."""
        model = model or model_for(role)
        dims = dims if dims is not None else embed_dims()
        limits = limits_for(model)
        est = sum(estimate_tokens(t) for t in texts)
        t0 = time.perf_counter()
        record = {"ts": datetime.now(IST).isoformat(timespec="seconds"), "mode": self.mode,
                  "role": role, "model": model, "n_texts": len(texts), "est_tokens": est, "dims": dims}
        attempt = 0
        while True:
            attempt += 1
            event = None
            if self.mode == "live":
                event = self.limiter.acquire(model, limits, est)
                self.quota.consume(model, limits.rpd)
            try:
                vecs = self.backend.embed(model, texts, dims)
                break
            except Exception as exc:  # noqa: BLE001
                if event is not None:
                    self._settle_failed(model, event, est, exc)
                if _is_daily_quota_error(exc):
                    self.quota.mark_exhausted(model, limits.rpd)
                    self._write_log({**record, "status": "quota", "attempts": attempt, "error": str(exc)[:500]})
                    raise QuotaExceededError(f"Google {model} için günlük kotanın bittiğini bildirdi.") from exc
                if _is_retryable(exc) and attempt < self.max_attempts:
                    self._sleep(backoff_delay(attempt, exc, fast_first=not self.batch, patient=self.batch))
                    continue
                self._write_log({**record, "status": "error", "attempts": attempt,
                                 "error": f"{type(exc).__name__}: {str(exc)[:500]}"})
                raise LLMError(f"{model} embedding çağrısı başarısız ({attempt} deneme): {exc}") from exc
        if len(vecs) != len(texts):
            raise LLMError(f"{model} {len(texts)} metin için {len(vecs)} vektör döndürdü.")
        self._write_log({**record, "status": "ok", "attempts": attempt,
                         "latency_ms": int((time.perf_counter() - t0) * 1000)})
        return vecs

    # ------------------------------------------------------- tanı araçları
    def probe_capabilities(self, model: str) -> list[dict[str, Any]]:
        """Modelde dört özelliği AYRI AYRI sınar (yedek yollar kapalı).

        Her test tek bir özelliği açar, diğerlerini kapalı tutar; böylece bir
        hata hangi özellikten geldiği belli olacak biçimde yakalanır.
        Maliyet: modelin kotasından 4 istek.
        """
        P = "altyapi/yetenek_testi.md"
        rows: list[dict[str, Any]] = []

        def run(feature: str, fn: Callable[[], tuple[str, str]]) -> None:
            try:
                verdict, detail = fn()
            except QuotaExceededError:
                raise
            except LLMError as exc:
                cause = exc.__cause__ or exc
                verdict, detail = "desteklenmiyor", f"{type(cause).__name__}: {str(cause)[:200]}"
            rows.append({"özellik": feature, "sonuç": verdict, "ayrıntı": detail})

        def sys_test() -> tuple[str, str]:
            r = self.generate(role="probe", model=model, thinking_level="default",
                              capabilities_override=ALL_FEATURES_ON,
                              system=render_prompt(P, bolum="sistem_talimat"),
                              contents=render_prompt(P, bolum="sistem_kullanici"))
            applied = "vesselam" in r.text.lower()
            return ("destekleniyor" if applied else "kabul edildi, etkisi görülmedi",
                    f"{r.text.strip()[:120]!r}")

        class _Nufus(BaseModel):
            sehir: str
            nufus_tahmini: int

        def json_test() -> tuple[str, str]:
            r = self.generate(role="probe", model=model, thinking_level="default",
                              capabilities_override=ALL_FEATURES_ON, schema=_Nufus,
                              contents=render_prompt(P, bolum="json_kullanici"))
            if r.parsed is not None:
                return "destekleniyor", r.parsed.model_dump_json()
            return "kabul edildi, çıktı geçersiz", f"{(r.parse_error or '')[:120]} | {r.text[:80]!r}"

        def tool_test() -> tuple[str, str]:
            decl = types.FunctionDeclaration(
                name="saat_sor", description=render_prompt(P, bolum="arac_aciklama"),
                parameters_json_schema={"type": "object",
                                        "properties": {"semt": {"type": "string"}},
                                        "required": ["semt"]})
            r = self.generate(role="probe", model=model, thinking_level="default",
                              capabilities_override=ALL_FEATURES_ON,
                              tools=[types.Tool(function_declarations=[decl])],
                              contents=render_prompt(P, bolum="arac_kullanici"))
            if r.function_calls:
                fc = r.function_calls[0]
                return "destekleniyor", f"{fc.name}({json.dumps(fc.args, ensure_ascii=False)})"
            return "kabul edildi, araç çağrılmadı", f"{r.text.strip()[:120]!r}"

        def thinking_test() -> tuple[str, str]:
            lv = resolve_thinking_level(model, "minimal") or "minimal"
            r = self.generate(role="probe", model=model, thinking_level=lv,
                              capabilities_override=replace(ALL_FEATURES_ON, thinking_levels=(lv,)),
                              contents=render_prompt(P, bolum="dusunme_kullanici"))
            return "destekleniyor", (f"thinking_level={lv}, düşünce token={r.usage.thoughts_tokens}, "
                                     f"cevap={r.text.strip()[:20]!r}, {r.latency_ms} ms")

        run("system_instruction", sys_test)
        run("response_json_schema", json_test)
        run("function calling", tool_test)
        run("thinking_level", thinking_test)
        return rows


# Uygulama genelinde tek istemci: sınırlayıcı süreç içinde ortak olmalı.
_DEFAULT_CLIENT: LLMClient | None = None
_DEFAULT_LOCK = threading.Lock()


def get_llm() -> LLMClient:
    global _DEFAULT_CLIENT
    with _DEFAULT_LOCK:
        if _DEFAULT_CLIENT is None:
            _DEFAULT_CLIENT = LLMClient()
        return _DEFAULT_CLIENT


# =====================================================================
# Komut satırı: duman testi ve tanı
# =====================================================================
class DenemeCevabi(BaseModel):
    """Duman testi şeması: NPC şemasının küçük hâli. `ic_ses` bilinçli olarak
    `cevap`'tan önce: model cevabı yazmadan önce akıl yürütsün (PLAN.md §5.1)."""
    ic_ses: str
    cevap: str
    duygu: Literal["sakin", "gergin", "öfkeli", "üzgün", "alaycı", "çaresiz"]


def _print_table(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    keys = list(rows[0])
    widths = {k: max(len(k), *(len(str(r[k])) for r in rows)) for k in keys}
    print(" | ".join(k.ljust(widths[k]) for k in keys))
    print("-+-".join("-" * widths[k] for k in keys))
    for r in rows:
        print(" | ".join(str(r[k]).ljust(widths[k]) for k in keys))


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows konsolunda Türkçe karakter
    except AttributeError:  # pragma: no cover
        pass
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    ap = argparse.ArgumentParser(prog="python -m game.llm", description="LLM istemcisi duman testi ve tanı")
    ap.add_argument("--mode", choices=["live", "mock"], help="LLM_MODE'u bu çalıştırma için ez")
    ap.add_argument("--model", help="duman testi modeli (varsayılan: NPC_MODEL)")
    ap.add_argument("--list-models", action="store_true", help=".env modellerini models.list() ile doğrula")
    ap.add_argument("--probe", metavar="MODEL", help="MODEL'de 4 özellik testi (4 istek)")
    ap.add_argument("--quota", action="store_true", help="günlük sayaç durumunu göster")
    args = ap.parse_args(argv)

    llm = LLMClient(mode=args.mode)
    try:
        return _run_cli(llm, args)
    except LLMError as exc:
        print(f"\nHATA ({type(exc).__name__}): {exc}")
        print(f"Ayrıntı: {llm.calls_path}")
        return 1


def _run_cli(llm: LLMClient, args: argparse.Namespace) -> int:
    if args.quota:
        print(json.dumps(llm.quota.status(), ensure_ascii=False, indent=2))
        print("Çağrı kaydına göre bu kota gününde (giden / başarılı istek):")
        for m, c in sorted(request_totals(llm.calls_path).items()):
            print(f"  {m}: {c['giden']} / {c['basarili']}")
        return 0

    if args.list_models:
        if llm.mode != "live":
            print("--list-models gerçek API ister: --mode live ekleyin.")
            return 2
        available = {m.name.removeprefix("models/"): m for m in llm.backend.list_models()}
        rows = []
        for env_name, default in DEFAULT_MODELS.items():
            mid = _env(env_name) or default
            ok = mid in available
            rows.append({"değişken": env_name, "model": mid, "durum": "var" if ok else "YOK",
                         "eylemler": ",".join(available[mid].supported_actions or []) if ok else "-"})
        _print_table(rows)
        return 0 if all(r["durum"] == "var" for r in rows) else 1

    if args.probe:
        if llm.mode != "live":
            print("--probe gerçek API ister: --mode live ekleyin.")
            return 2
        print(f"{args.probe} üzerinde 4 özellik testi ({args.probe} kotasından 4 istek)...\n")
        _print_table(llm.probe_capabilities(args.probe))
        return 0

    model = args.model or model_for("npc")
    P = "altyapi/deneme.md"
    if llm.mode == "live":
        print(f"Canlı duman testi: {model} kotasından 1 istek (şema geçersizse +1 düzeltme).")
    res = llm.generate_structured(
        role="smoke", model=model, schema=DenemeCevabi, prompt_id=load_prompt(P).id,
        system=render_prompt(P, bolum="sistem"), contents=render_prompt(P, bolum="kullanici"),
    )
    print(f"\nmod            : {res.mode}")
    print(f"model          : {res.model}  (thinking_level={res.thinking_level})")
    print(f"yedek yollar   : {res.fallbacks or '-'}")
    print(f"prompt hash    : {res.prompt_hash}")
    print(f"token          : girdi={res.usage.prompt_tokens} çıktı={res.usage.output_tokens} "
          f"düşünce={res.usage.thoughts_tokens} toplam={res.usage.total_tokens}")
    print(f"gecikme        : model {res.latency_ms} ms · toplam {res.total_ms} ms "
          f"(deneme sayısı: {res.attempts})")
    print("doğrulanmış JSON:")
    print(res.parsed.model_dump_json(indent=2) if res.parsed else "-")
    if llm.mode == "live":
        used = llm.quota.status()["counts"].get(model, {})
        print(f"\ngünlük sayaç   : {model} {used.get('used')}/{used.get('rpd')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

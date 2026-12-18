"""game/llm.py birim testleri. Ağ YOK (CLAUDE.md kural 8): mock arka uç ve sahte saat."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Literal

import pytest
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from game import llm as L


class NpcLike(BaseModel):
    ic_ses: str
    cevap: str
    duygu: Literal["sakin", "gergin"]
    paylasilan_ipuclari: list[str]
    yalan_mi: bool


@pytest.fixture
def client(tmp_path):
    return L.LLMClient(mode="mock", log_dir=tmp_path, sleep=lambda s: None)


def read_log(client):
    return [json.loads(x) for x in client.calls_path.read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------------------ mock
def test_mock_structured_returns_valid_schema_object(client):
    res = client.generate_structured(role="npc", schema=NpcLike, contents="Merhaba")
    assert isinstance(res.parsed, NpcLike)
    assert res.parsed.duygu == "sakin"  # enum'un ilk değeri
    assert res.mode == "mock" and res.usage.total_tokens > 0


def test_mock_preserves_field_order(client):
    res = client.generate(role="npc", schema=NpcLike, contents="x")
    assert list(json.loads(res.text)) == ["ic_ses", "cevap", "duygu", "paylasilan_ipuclari", "yalan_mi"]


def test_every_call_is_logged(client):
    client.generate(role="intent", contents="soru", prompt_id="niyet.v1")
    rec = read_log(client)[-1]
    for key in ("role", "model", "prompt_hash", "total_tokens", "latency_ms", "status"):
        assert key in rec
    assert rec["role"] == "intent" and rec["prompt_id"] == "niyet.v1" and rec["status"] == "ok"


def test_invalid_output_is_corrected_once_then_raises(client):
    calls = []

    def bad(req):
        calls.append(req)
        return "bu JSON değil"

    L.register_mock_responder("bozuk", bad)
    try:
        with pytest.raises(L.StructuredOutputError):
            client.generate_structured(role="bozuk", schema=NpcLike, contents="x")
        assert len(calls) == 2  # ilk deneme + TEK düzeltme, sonsuz döngü yok
        # Düzeltme isteği modelin kötü yanıtını ve hata mesajını içermeli
        last = calls[-1].contents
        assert last[-2].role == "model" and last[-1].role == "user"
    finally:
        L._MOCK_RESPONDERS.pop("bozuk", None)


def test_correction_succeeds_on_second_try(client):
    answers = iter(["```json\n{eksik}\n```", NpcLike(ic_ses="a", cevap="b", duygu="gergin",
                                                       paylasilan_ipuclari=[], yalan_mi=True)])
    L.register_mock_responder("duzelir", lambda req: next(answers))
    try:
        res = client.generate_structured(role="duzelir", schema=NpcLike, contents="x")
        assert res.parsed.duygu == "gergin" and "json_correction" in res.fallbacks
    finally:
        L._MOCK_RESPONDERS.pop("duzelir", None)


def test_mock_embed_is_deterministic(client):
    a, b = client.embed(["şamdan", "şamdan"])
    assert a == b and abs(sum(x * x for x in a) - 1) < 1e-9


# ------------------------------------------------------- ayrıştırma
def test_parse_structured_handles_fences_and_prose():
    text = 'İşte cevap:\n```json\n{"ic_ses":"i","cevap":"c","duygu":"sakin","paylasilan_ipuclari":[],"yalan_mi":false}\n```'
    assert L.parse_structured(NpcLike, text).cevap == "c"


# ----------------------------------------------------- yedek yollar
def test_fallbacks_move_system_and_schema_into_user_message(client):
    caps = L.ModelCapabilities(system_instruction=False, json_schema=False)
    sys_text, contents, cfg, fb = client._build_request(
        model="gemma-4-31b-it", caps=caps, system="SEN NİKOLAS'SIN", contents=[L.user_turn("soru")],
        schema=NpcLike, tools=None, temperature=0.7, max_output_tokens=None, thinking_level=None)
    assert sys_text is None and cfg.system_instruction is None
    assert cfg.response_json_schema is None
    assert fb == ["json_in_prompt", "system_in_user"]
    first = contents[0].parts[0].text
    assert "SEN NİKOLAS'SIN" in first and "ic_ses" in first
    assert contents[0].parts[-1].text == "soru"


def test_native_features_used_when_supported(client):
    _, _, cfg, fb = client._build_request(
        model="gemini-3.5-flash-lite", caps=L.ModelCapabilities(), system="S",
        contents=[L.user_turn("x")], schema=NpcLike, tools=None, temperature=0.7,
        max_output_tokens=None, thinking_level="minimal")
    assert fb == [] and cfg.system_instruction == "S"
    assert cfg.response_mime_type == "application/json"
    assert list(cfg.response_json_schema["properties"])[0] == "ic_ses"


def test_prompt_hash_is_model_independent_and_content_sensitive():
    c = [L.user_turn("a")]
    h1 = L.compute_prompt_hash("s", c, NpcLike, None)
    assert h1 == L.compute_prompt_hash("s", [L.user_turn("a")], NpcLike, None)
    assert h1 != L.compute_prompt_hash("s", [L.user_turn("b")], NpcLike, None)


# ---------------------------------------------------------- thinking
@pytest.mark.parametrize("model,req,expected", [
    ("gemini-3.5-flash-lite", "minimal", "minimal"),
    ("gemini-3.8-flash", "minimal", "low"),  # 3.8 Flash'ta minimal yok
    ("gemma-4-31b-it", "low", "high"),       # Gemma yalnız minimal/high
    ("gemini-2.5-flash-lite", "minimal", None),
    ("gemini-3.5-flash-lite", "default", None),
])
def test_thinking_level_resolution(model, req, expected):
    assert L.resolve_thinking_level(model, req) == expected


# ------------------------------------------------------------ limitler
def test_limits_builtin_and_env_override(monkeypatch):
    assert L.limits_for("gemma-4-31b-it") == L.ModelLimits(30, 16_000, 14_400)
    monkeypatch.setenv("LIMIT_GEMMA_4_31B_IT", "1,2,3")
    assert L.limits_for("gemma-4-31b-it") == L.ModelLimits(1, 2, 3)
    assert L.limits_for("bilinmeyen-model") == L.CONSERVATIVE_LIMITS


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def test_rate_limiter_waits_on_rpm():
    clk = FakeClock()
    rl = L.RateLimiter(clock=clk, sleep=clk.sleep)
    lim = L.ModelLimits(rpm=2, tpm=10_000, rpd=100)
    rl.acquire("m", lim, 10)
    rl.acquire("m", lim, 10)
    assert clk.sleeps == []
    rl.acquire("m", lim, 10)  # 3. istek: pencere dolu, ~60 sn bekler
    assert len(clk.sleeps) == 1 and 59 < clk.sleeps[0] < 61


def test_rate_limiter_waits_on_tpm_and_uses_actual_tokens():
    clk = FakeClock()
    rl = L.RateLimiter(clock=clk, sleep=clk.sleep)
    lim = L.ModelLimits(rpm=30, tpm=16_000, rpd=100)
    ev = rl.acquire("gemma", lim, 9_000)
    rl.settle(ev, 3_000)  # gerçek kullanım tahminden az
    rl.acquire("gemma", lim, 9_000)  # 3K + 9K <= 16K: beklemez
    assert clk.sleeps == []
    rl.acquire("gemma", lim, 9_000)  # 12K + 9K > 16K: bekler
    assert len(clk.sleeps) == 1


def test_rate_limiter_rejects_single_oversized_request():
    with pytest.raises(L.LLMError):
        L.RateLimiter().acquire("gemma", L.ModelLimits(30, 16_000, 1), 20_000)


# --------------------------------------------------------- günlük kota
def test_quota_window_resets_at_1100_istanbul():
    before = datetime(2026, 12, 18, 10, 59, tzinfo=L.IST)
    after = datetime(2026, 12, 18, 11, 0, tzinfo=L.IST)
    assert L.quota_window_start(before) == datetime(2026, 12, 17, 11, 0, tzinfo=L.IST)
    assert L.quota_window_start(after) == datetime(2026, 12, 18, 11, 0, tzinfo=L.IST)


def test_daily_quota_blocks_then_resets(tmp_path):
    now = [datetime(2026, 12, 18, 12, 0, tzinfo=L.IST)]
    q = L.DailyQuota(tmp_path / "quota.json", now=lambda: now[0])
    q.consume("flash", 2)
    q.consume("flash", 2)
    with pytest.raises(L.QuotaExceededError, match="11:00"):
        q.consume("flash", 2)
    # Dosyada kalıcı: yeni nesne de aynı sayacı görür
    q2 = L.DailyQuota(tmp_path / "quota.json", now=lambda: now[0])
    with pytest.raises(L.QuotaExceededError):
        q2.consume("flash", 2)
    now[0] = datetime(2026, 12, 19, 11, 1, tzinfo=L.IST)  # ertesi gün 11:00 sonrası
    assert q2.consume("flash", 2) == 1


# ---------------------------------------------------------- backoff
class FlakyBackend:
    def __init__(self, failures):
        self.failures = list(failures)
        self.calls = 0

    def generate(self, model, contents, config, req):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return L._RawResponse(text="tamam", usage=L.Usage(1, 1, 0, 2), function_calls=[])


def _api_error(code, msg="hata"):
    body = {"error": {"code": code, "message": msg, "status": "X"}}
    cls = genai_errors.ServerError if code >= 500 else genai_errors.ClientError
    return cls(code, body)


def test_retries_5xx_then_succeeds(client):
    client._backend = FlakyBackend([_api_error(503), _api_error(429)])
    res = client.generate(role="npc", contents="x")
    assert res.text == "tamam" and res.attempts == 3


def test_gives_up_after_max_attempts(client):
    client._backend = FlakyBackend([_api_error(503)] * 10)
    with pytest.raises(L.LLMError):
        client.generate(role="npc", contents="x")
    assert client._backend.calls == client.max_attempts
    assert read_log(client)[-1]["status"] == "error"


def test_does_not_retry_400(client):
    client._backend = FlakyBackend([_api_error(400)])
    with pytest.raises(L.LLMError):
        client.generate(role="npc", contents="x")
    assert client._backend.calls == 1


def test_daily_quota_429_is_not_retried(client):
    client._backend = FlakyBackend([_api_error(429, "GenerateRequestsPerDayPerProjectPerModel-FreeTier")])
    with pytest.raises(L.QuotaExceededError):
        client.generate(role="npc", contents="x")
    assert client._backend.calls == 1


def test_sdk_internal_retry_is_disabled(monkeypatch):
    # SDK varsayılanda 5 kez dener; bizim backoff'umuzla çarpılıp sayaca
    # yansımayan istekler üretir. İstemci kurulumu ağa çıkmaz.
    monkeypatch.setenv("GEMINI_API_KEY", "sahte-anahtar")
    backend = L._LiveBackend()
    assert backend.client._api_client._http_options.retry_options.attempts == 1


def test_backoff_respects_retry_delay_hint():
    exc = _api_error(429, "Please retry in 37s.")
    assert 37 <= L.backoff_delay(1, exc) <= 37 * 1.25
    assert 2 <= L.backoff_delay(1) <= 2.5
    assert L.backoff_delay(10) <= 60 * 1.25


# ------------------------------------------------------ prompt dosyaları
def test_infra_prompts_have_front_matter():
    from game.prompts import load_prompt
    for name in ("sistem_yedek", "json_yedek", "json_duzeltme", "deneme", "yetenek_testi"):
        p = load_prompt(f"altyapi/{name}.md")
        assert p.id == f"altyapi.{name}"

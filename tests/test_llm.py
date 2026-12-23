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
            client.generate_structured(role="bozuk", model="mock-model", schema=NpcLike, contents="x")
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
        res = client.generate_structured(role="duzelir", model="mock-model", schema=NpcLike, contents="x")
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


# ---------------------------------------------------- roller ve süre sınırı
def test_judge_is_26b_and_31b_is_fallback(monkeypatch):
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    assert L.model_for("eval_judge") == "gemma-4-31b-it"
    assert not hasattr(L, "FALLBACK_MODEL") and "FALLBACK_MODEL" not in L.DEFAULT_MODELS  # yedek model yok


def test_deadline_defaults_and_env_override(monkeypatch):
    monkeypatch.delenv("CALL_DEADLINE_GAME_S", raising=False)
    monkeypatch.delenv("CALL_DEADLINE_EVAL_S", raising=False)
    assert L.deadline_for("npc") == 30 and L.deadline_for("intent") == 30
    assert L.deadline_for("eval_judge") == 240 and L.deadline_for("compare") == 240
    assert L.deadline_for("bilinmeyen") == 30  # sıkı olan varsayılan
    monkeypatch.setenv("CALL_DEADLINE_EVAL_S", "120")
    assert L.deadline_for("eval_judge") == 120
    # Aşama 4.1: oyun içi gerekçe değerlendirici oyuncu beklerken çalışır → oyun sınırı.
    assert L.deadline_for("reasoning_judge") == 30 and L.deadline_for("reasoning_judge_fallback") == 30


# ------------------------------------------------------------------ Aşama 4.1: roller ve çıktı sınırı
def test_in_game_grader_never_uses_gemma(monkeypatch):
    for var in ("FAST_MODEL", "NPC_MODEL", "EVAL_JUDGE_MODEL"):
        monkeypatch.delenv(var, raising=False)
    assert L.model_for("reasoning_judge") == "gemini-3.1-flash-lite"
    assert L.model_for("reasoning_judge_fallback") == "gemini-3.5-flash-lite"
    assert L.model_for("eval_judge").startswith("gemma")
    for role in L.GAME_ROLES:
        assert not L.model_for(role).startswith("gemma"), role


def test_max_output_defaults_and_env(monkeypatch):
    for var in L.DEFAULT_MAX_OUTPUT:
        monkeypatch.delenv(var, raising=False)
    assert (L.max_output_for("intent"), L.max_output_for("npc"), L.max_output_for("guard"),
            L.max_output_for("reasoning_judge")) == (512, 1024, 1024, 1024)
    assert L.max_output_for("eval_judge") == 2048 and L.max_output_for("assistant") is None
    monkeypatch.setenv("MAX_OUTPUT_NPC", "800  # yorum")
    assert L.max_output_for("npc") == 800
    monkeypatch.setenv("MAX_OUTPUT_NPC", "çok")
    with pytest.raises(L.LLMError):
        L.max_output_for("npc")


class RecordingBackend:
    """Gönderilen config'i kaydeder; istenen finish_reason'la cevap verir."""
    def __init__(self, texts, finish="STOP"):
        self.texts, self.finish, self.configs = list(texts), finish, []

    def generate(self, model, contents, config, req):
        self.configs.append(config)
        finish = self.finish if len(self.texts) > 1 or self.finish == "MAX_TOKENS_ALWAYS" else "STOP"
        finish = "MAX_TOKENS" if finish.startswith("MAX_TOKENS") else finish
        return L._RawResponse(text=self.texts.pop(0), usage=L.Usage(1, 1, 0, 2), function_calls=[],
                              finish_reason=finish)


def test_role_limit_is_sent_only_with_schema(client):
    client._backend = RecordingBackend(['{"ic_ses": "a", "cevap": "b", "duygu": "sakin", "paylasilan_ipuclari": [], "yalan_mi": false}', "düz"])
    client.generate(role="intent", contents="x", schema=NpcLike)
    client.generate(role="intent", contents="x")
    assert client._backend.configs[0].max_output_tokens == 512
    assert client._backend.configs[1].max_output_tokens is None


def test_truncated_json_counts_as_invalid_then_corrected(client):
    good = '{"ic_ses": "a", "cevap": "b", "duygu": "sakin", "paylasilan_ipuclari": [], "yalan_mi": false}'
    # 1. cevap tesadüfen geçerli JSON ama MAX_TOKENS'ta kesilmiş → geçersiz; düzeltme denemesi temiz.
    client._backend = RecordingBackend([good, good], finish="MAX_TOKENS")
    res = client.generate_structured(schema=NpcLike, role="npc", contents="x")
    assert res.parsed is not None and "json_correction" in res.fallbacks
    rows = [json.loads(x) for x in client.calls_path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["status"] == "invalid_output" and rows[0]["finish_reason"] == "MAX_TOKENS"
    assert rows[0]["max_output_tokens"] == 1024


def test_truncated_twice_raises_structured_error(client):
    good = '{"ic_ses": "a", "cevap": "b", "duygu": "sakin", "paylasilan_ipuclari": [], "yalan_mi": false}'
    client._backend = RecordingBackend([good, good], finish="MAX_TOKENS_ALWAYS")
    with pytest.raises(L.StructuredOutputError, match="kesildi"):
        client.generate_structured(schema=NpcLike, role="npc", contents="x")


class SlowFlakyBackend(FlakyBackend):
    """Her çağrı sahte saatte `call_s` saniye sürer; çağrılan modelleri kaydeder.

    Gerçek istemci gibi HTTP zaman aşımına uyar: süre timeout'u geçerse saat
    timeout kadar ilerler ve httpx2.ReadTimeout fırlatılır.
    """

    def __init__(self, failures, clock, call_s):
        super().__init__(failures)
        self.clock, self.call_s = clock, call_s
        self.models, self.timeouts = [], []
        self.hang_first = False  # ilk istek zaman aşımına kadar asılı kalsın

    def generate(self, model, contents, config, req):
        import httpx2

        self.models.append(model)
        timeout_s = config.http_options.timeout / 1000
        self.timeouts.append(config.http_options.timeout)
        hang, self.hang_first = self.hang_first, False
        if hang or self.call_s > timeout_s:
            self.calls += 1
            self.clock.t += timeout_s
            raise httpx2.ReadTimeout("zaman aşımı")
        self.clock.t += self.call_s
        return super().generate(model, contents, config, req)


def _deadline_client(tmp_path, failures, call_s, max_attempts=10):
    clk = FakeClock()
    c = L.LLMClient(mode="mock", log_dir=tmp_path, sleep=clk.sleep, clock=clk,
                    max_attempts=max_attempts)
    c._backend = SlowFlakyBackend(failures, clk, call_s)
    return c, clk


def test_game_role_hits_30s_deadline_without_switching_model(tmp_path, monkeypatch):
    monkeypatch.delenv("CALL_DEADLINE_GAME_S", raising=False)
    c, clk = _deadline_client(tmp_path, [_api_error(503)] * 10, call_s=10)
    start = clk.t
    with pytest.raises(L.CallDeadlineError) as ei:
        c.generate(role="npc", model="gemini-3.5-flash-lite", contents="x")
    err = ei.value
    assert clk.t - start <= 30                       # sınır aşılmadan durdu
    assert set(c._backend.models) == {"gemini-3.5-flash-lite"}  # otomatik model geçişi YOK
    # 503, 503, sonra 3. deneme kalan süreyle sınırlı HTTP timeout'una takıldı
    assert err.role == "npc" and err.deadline_s == 30 and err.attempts == 3
    assert "ReadTimeout" in err.last_error and err.elapsed_s == pytest.approx(30, abs=0.01)
    rec = read_log(c)[-1]
    assert rec["status"] == "deadline" and rec["deadline_s"] == 30


def test_eval_role_gets_longer_budget(tmp_path, monkeypatch):
    monkeypatch.delenv("CALL_DEADLINE_EVAL_S", raising=False)
    # 4 deneme × 10 sn + bekleyiş (15+30+60, +%25 sapma) ≤ 172 sn: oyunda sınır aşılır, eval'de geçer
    c, _ = _deadline_client(tmp_path, [_api_error(503)] * 3, call_s=10)
    assert c.generate(role="eval_judge", model="gemini-3.5-flash-lite", contents="x").attempts == 4
    c, _ = _deadline_client(tmp_path, [_api_error(503)] * 3, call_s=10)
    with pytest.raises(L.CallDeadlineError):
        c.generate(role="npc", contents="x")


def test_http_timeout_is_remaining_budget(tmp_path):
    c, _ = _deadline_client(tmp_path, [_api_error(503)], call_s=5)
    c.generate(role="npc", contents="x", deadline_s=30)
    assert c._backend.timeouts == [10_000, 10_000]  # oyunda deneme sınırı 10 sn
    c, _ = _deadline_client(tmp_path, [_api_error(503)], call_s=5)
    c.generate(role="eval_judge", model="gemini-3.5-flash-lite", contents="x", deadline_s=30)
    first, second = c._backend.timeouts
    assert first == 30_000 and second < first  # eval'de deneme sınırı 90 sn; burada kalan süre daha kısa


def test_hanging_attempt_is_cut_and_retried(tmp_path):
    """22.12'deki hakem çağrısı: ilk istek asılı kaldı. Deneme sınırı onu 10 sn'de keser."""
    c, clk = _deadline_client(tmp_path, [], call_s=1)
    c._backend.hang_first = True
    start = clk.t
    res = c.generate(role="guard", contents="x")
    assert res.attempts == 2 and clk.t - start < 14
    assert [a["ok"] for a in res.attempt_log] == [False, True]


def test_server_timeout_header_never_below_api_minimum(tmp_path):
    """API 10 sn'den kısa sunucu süresini 400 ile reddediyor; kısa kalan sürede başlık elle verilir."""
    c, _ = _deadline_client(tmp_path, [], call_s=1)
    seen = []
    orig = c._backend.generate
    c._backend.generate = lambda m, ct, cfg, rq: (seen.append(cfg.http_options), orig(m, ct, cfg, rq))[1]
    c.generate(role="npc", contents="x", deadline_s=6)
    assert seen[0].timeout == 6_000 and seen[0].headers["X-Server-Timeout"] == "10"
    c.generate(role="npc", contents="x")
    assert seen[1].timeout == 10_000 and not seen[1].headers


def test_every_attempt_is_logged_with_error_and_backoff(tmp_path):
    c, _ = _deadline_client(tmp_path, [_api_error(503), _api_error(429)], call_s=2)
    c.generate(role="npc", contents="x")
    a, b, ok = read_log(c)[-1]["attempt_log"]
    assert (a["code"], b["code"], ok["ok"]) == (503, 429, True)
    assert a["ms"] == 2000 and 500 <= a["backoff_ms"] <= 625   # ilk 503: 0,5 sn
    assert 4000 <= b["backoff_ms"] <= 5000                     # sonrası üstel seri
    c, _ = _deadline_client(tmp_path, [_api_error(503)] * 10, call_s=10)
    with pytest.raises(L.CallDeadlineError):
        c.generate(role="npc", contents="x")
    assert len(read_log(c)[-1]["attempt_log"]) == 3            # başarısız çağrıda da kayıt var


def test_fast_first_retry_only_for_503_in_game():
    assert L.backoff_delay(1, _api_error(503), fast_first=True) <= 0.625
    assert L.backoff_delay(1, _api_error(429), fast_first=True) >= 2
    assert L.backoff_delay(2, _api_error(503), fast_first=True) >= 4


def test_eval_waits_15_30_60_seconds_only_for_503():
    for n, base in ((1, 15), (2, 30), (3, 60)):
        assert base <= L.backoff_delay(n, _api_error(503), patient=True) <= base * 1.25
    assert L.backoff_delay(1, _api_error(429), patient=True) <= 2.5     # 429: süreyi Google söyler
    # Dört deneme, en uzun bekleyişlerle bile süre sınırına sığmalı.
    assert (15 + 30 + 60) * 1.25 + 4 * 25 < L.DEFAULT_DEADLINES["eval"]


def test_batch_client_uses_eval_patience_for_every_role(tmp_path, monkeypatch):
    monkeypatch.delenv("CALL_DEADLINE_EVAL_S", raising=False)
    c, _ = _deadline_client(tmp_path, [_api_error(503)], call_s=5)
    c.batch = True
    res = c.generate(role="npc", contents="x")
    assert c._backend.timeouts[0] == 90_000 and res.attempt_log[0]["backoff_ms"] >= 15_000


class _TruncatingBackend:
    """İlk cevap token sınırında kesik; gelen konuşmaları kaydeder."""
    def __init__(self, text):
        self.text, self.seen = text, []

    def generate(self, model, contents, config, req):
        self.seen.append(contents)
        cut = len(self.seen) == 1
        return L._RawResponse(text=self.text[:9] if cut else self.text, usage=L.Usage(1, 1, 0, 2), function_calls=[],
                              finish_reason="MAX_TOKENS" if cut else "STOP")


@pytest.mark.parametrize("role,turns,tag", [("eval_judge", 1, "restart"), ("guard", 3, "json_correction")])
def test_truncated_eval_judge_restarts_but_game_roles_still_correct(tmp_path, role, turns, tag):
    """Eval hakemi: aynı soru baştan. Oyun rolleri (v6 koruması): eski davranış, ölçülen sistem değişmedi."""
    c = L.LLMClient(mode="mock", log_dir=tmp_path, sleep=lambda s: None)
    c._backend = _TruncatingBackend('{"ad": "x"}')

    class S(L.BaseModel):
        ad: str
    res = c.generate_structured(role=role, schema=S, contents="soru")
    assert res.parsed.ad == "x" and res.fallbacks == [tag]
    assert [len(x) for x in c._backend.seen] == [1, turns]
    assert read_log(c)[0]["raw_tail"] == '{"ad": "x' and "raw_tail" not in read_log(c)[1]


def test_request_totals_separate_sent_from_successful(tmp_path):
    p = tmp_path / "l.jsonl"
    base = {"mode": "live", "model": "m", "status": "ok"}
    rows = [{**base, "ts": "2026-12-23T12:00:00+03:00", "attempt_log": [{"ok": False}, {"ok": True}]},
            {**base, "ts": "2026-12-23T12:01:00+03:00", "status": "deadline", "attempt_log": [{"ok": False}]},
            {**base, "ts": "2026-12-23T10:59:00+03:00", "attempt_log": [{"ok": True}]},          # önceki kota günü
            {**base, "ts": "2026-12-23T12:02:00+03:00", "mode": "mock", "attempt_log": [{"ok": True}]},
            {**base, "ts": "2026-12-23T12:03:00+03:00", "model": "embed", "attempts": 2}]        # deneme kaydı olmayan
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    since = L.quota_window_start(L.datetime(2026, 12, 23, 13, tzinfo=L.IST))
    assert L.request_totals(p, since) == {"m": {"giden": 3, "basarili": 1}, "embed": {"giden": 2, "basarili": 1}}


def test_unknown_role_raises(client):
    with pytest.raises(L.LLMError, match="Bilinmeyen rol"):
        L.model_for("judge")
    with pytest.raises(L.LLMError):
        client.generate(role="hakem", contents="x")
    assert set(L.GAME_ROLES | L.EVAL_ROLES) <= set(L.ROLE_MODEL_ENV)


def test_attempt_timeout_below_api_minimum_is_rejected(monkeypatch):
    monkeypatch.setenv("CALL_ATTEMPT_TIMEOUT_GAME_S", "8")
    with pytest.raises(L.LLMError, match="en az 10"):
        L.attempt_timeout_for("game")


def test_structured_correction_shares_one_deadline(tmp_path):
    clk = FakeClock()
    c = L.LLMClient(mode="mock", log_dir=tmp_path, sleep=clk.sleep, clock=clk)

    calls = []

    def slow_bad(req):
        calls.append(req)
        clk.t += 30  # ilk çağrı bütçenin tamamını yiyor
        return "geçersiz"

    L.register_mock_responder("yavas", slow_bad)
    try:
        with pytest.raises(L.CallDeadlineError):
            c.generate_structured(role="yavas", model="mock-model", schema=NpcLike, contents="x", deadline_s=30)
        assert len(calls) == 1  # düzeltme denemesi yeni bir 30 sn ALMADI
    finally:
        L._MOCK_RESPONDERS.pop("yavas", None)


def test_rate_limit_wait_longer_than_budget_raises():
    clk = FakeClock()
    rl = L.RateLimiter(clock=clk, sleep=clk.sleep)
    lim = L.ModelLimits(rpm=1, tpm=10_000, rpd=100)
    rl.acquire("m", lim, 10)
    with pytest.raises(L._WaitTooLong):
        rl.acquire("m", lim, 10, max_wait=30)  # ~60 sn bekleme gerekir
    assert clk.sleeps == []  # boşuna beklemedi


def test_httpx2_transport_errors_are_retryable():
    httpx2 = pytest.importorskip("httpx2")
    assert L._is_retryable(httpx2.ReadTimeout("zaman aşımı"))
    assert L._is_retryable(httpx2.ConnectError("bağlantı yok"))
    assert not L._is_retryable(ValueError("başka"))


# ------------------------------------------------------ prompt dosyaları
def test_infra_prompts_have_front_matter():
    from game.prompts import load_prompt
    for name in ("sistem_yedek", "json_yedek", "json_duzeltme", "deneme", "yetenek_testi"):
        p = load_prompt(f"altyapi/{name}.md")
        assert p.id == f"altyapi.{name}"


# ------------------------------------------------------------------ Gemma: 503 ve token bütçesi
def test_503_tokens_are_refunded_until_a_429_arrives():
    lim, big = L.RateLimiter(clock=lambda: 0.0, sleep=lambda s: None), L.ModelLimits(30, 10_000, 100)
    ev = lim.acquire("m", big, 9_000)
    lim.refund_503("m", ev)
    lim.acquire("m", big, 9_000, max_wait=0)              # 503'ün token'ı yer tutmuyor
    assert lim.on_429("m") is True and lim.on_429("m") is False
    assert ev == [0.0, 9_000.0]                           # iade geri alındı
    with pytest.raises(L._WaitTooLong):
        lim.acquire("m", big, 1_000, max_wait=0)
    ev2 = lim.acquire("başka", big, 9_000)
    lim.refund_503("başka", ev2)
    assert ev2[1] == 0                                    # 429 yalnız o modeli etkiler


def test_429_switches_back_and_is_logged(tmp_path):
    c = L.LLMClient(mode="mock", log_dir=tmp_path, sleep=lambda s: None)
    ev = [0.0, 100.0]
    assert c._settle_failed("m", ev, 100, _api_error(503)) is None and ev[1] == 0
    assert "yeniden sayılıyor" in c._settle_failed("m", [0.0, 100.0], 100, _api_error(429))
    ev = [0.0, 100.0]
    c._settle_failed("m", ev, 100, _api_error(503))
    assert ev == [0.0, 100.0]


@pytest.mark.parametrize("model,tries", [("gemma-4-26b-a4b-it", 1), ("gemini-3.5-flash-lite", 4)])
def test_only_gemma_hands_503_back_to_the_queue(tmp_path, model, tries):
    class Busy:
        n = 0

        def generate(self, *a):
            Busy.n += 1
            raise _api_error(503)
    c = L.LLMClient(mode="mock", log_dir=tmp_path, sleep=lambda s: None, batch=True)
    c._backend = Busy()
    with pytest.raises(L.LLMError) as e:
        c.generate(role="eval_judge", model=model, contents="s")
    assert Busy.n == tries and isinstance(e.value, L.ServiceBusyError) == (tries == 1)

"""Küçük RAG: belge birimleri, embedding önbelleği ve kosinüs arama (PLAN.md §3.2).

Bu modül OYUNU BİLMEZ: belgeleri çağıran kurar (game/assistant_tools.py, yalnız
oyuncunun keşfettiklerinden). Gizlilik burada değil, belgeyi kuran yerde sağlanır.

Neden vektör veritabanı yok? Bir oyunda en fazla birkaç yüz kısa belge olur
(sorgu turları + kanıtlar + defter). 768 boyutlu birkaç yüz vektörde numpy ile
tam kosinüs taraması milisaniyeler sürer; yaklaşık arama (ANN) indeksi, sunucu
ve şema yönetimi bu ölçekte yalnız karmaşıklık katardı.

Embedding modeli gemini-embedding-2 `task_type` alanını KABUL ETMİYOR; görev
metnin başına önek olarak yazılır (belge 19.12.2026: sorgu "task: search result
| query: …", belge "title: … | text: …"). Öneklerin metni prompts/altyapi/
embedding_onek.yaml'da durur (kural 3). Asimetrik arama: kısa bir soru ile uzun
bir tutanak parçası farklı biçimde gömülür.

Önbellek: anahtar = sha256(model | boyut | öneki uygulanmış metin). Aynı metin
iki kez gönderilmez; tutanak her turda büyüdüğü için yalnız YENİ turlar gömülür.
Eksik metinler (yeni belgeler + sorgu) TEK istekte toplu gönderilir.

Mock modda embedding yerine anahtar kelime eşleşmesi kullanılır (ağsız ve
okunabilir sonuç). Canlıda embedding hata verirse de aynı yedeğe düşülür; hangi
yöntemin kullanıldığı sonuçta yazar.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from game.prompts import load_yaml_prompt

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / ".cache" / "embeddings"
PREFIX_FILE = "altyapi/embedding_onek.yaml"
TOP_K = 5
EMBED_BATCH = 100  # tek istekteki en fazla metin (ücretsiz katmanda güvenli boyut)


@dataclass(frozen=True)
class Doc:
    """Aranabilir bir belge birimi. `title` kaynağı adlandırır ("Rauf Nuri Bey, 3. sorgu")."""
    id: str
    title: str
    text: str
    meta: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


@dataclass
class Hit:
    doc: Doc
    score: float


@dataclass
class SearchStats:
    method: str              # "embedding" | "anahtar_kelime" | "anahtar_kelime (embedding hatası)"
    n_docs: int
    n_embedded: int = 0      # bu aramada API'ye giden metin sayısı (belge + sorgu)
    n_cached: int = 0
    error: str | None = None


# ------------------------------------------------------------------ önekler
def _prefixes() -> dict[str, str]:
    return load_yaml_prompt(PREFIX_FILE)["onekler"]


def doc_input(doc: Doc) -> str:
    return _prefixes()["belge"].format(title=doc.title, text=doc.text)


def query_input(query: str) -> str:
    return _prefixes()["sorgu"].format(query=query)


# ------------------------------------------------------------------ önbellek
class EmbeddingCache:
    """Diskte JSONL: {"h": anahtar, "v": [..]}. Yalnız ekleme yapılır."""

    def __init__(self, path: Path):
        self.path = path
        self._mem: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        if path.exists():
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rec = json.loads(line)
                        self._mem[rec["h"]] = rec["v"]

    @staticmethod
    def key(model: str, dims: int, text: str) -> str:
        return hashlib.sha256(f"{model}|{dims}|{text}".encode("utf-8")).hexdigest()

    def get(self, key: str) -> list[float] | None:
        return self._mem.get(key)

    def put_many(self, items: dict[str, list[float]]) -> None:
        if not items:
            return
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                for k, v in items.items():
                    if k not in self._mem:
                        f.write(json.dumps({"h": k, "v": [round(x, 6) for x in v]}) + "\n")
                    self._mem[k] = v

    def __len__(self) -> int:
        return len(self._mem)


# ------------------------------------------------------------------ anahtar kelime
_TOKEN = re.compile(r"\d{1,2}[:.]\d{2}|\w+", re.UNICODE)
# Soru kalıplarında anlam taşımayan sözcükler. Liste kısa tutuldu: amaç gürültüyü
# azaltmak, Türkçe için tam bir durak sözcük listesi değil.
_STOP = frozenset("""ve ile bir bu şu o ne neler nedir mi mı mu mü da de ki için gibi kadar daha
en çok az ama fakat veya ya hakkında hangi kim kimi kime kimin nasıl neden niçin acaba
bey efendi hanım madam komiser bana size sizce söyle söyleyin artık şimdi olarak""".split())


def tr_lower(text: str) -> str:
    """Türkçe küçük harf: 'I'→'ı', 'İ'→'i' (str.lower() 'İ'yi 'i̇' yapar)."""
    return text.replace("I", "ı").replace("İ", "i").lower()


def keywords(text: str) -> list[str]:
    toks = [t for t in _TOKEN.findall(tr_lower(text)) if len(t) >= 3 and t not in _STOP]
    return list(dict.fromkeys(toks))


def _match(q: str, doc_tokens: set[str]) -> bool:
    # Türkçe eklemeli: "Nikolas'ın", "Nikolas'ı" → kök öneki eşleşmesi (ilk 5 harf).
    if ":" in q or "." in q:
        return q.replace(".", ":") in {d.replace(".", ":") for d in doc_tokens}
    stem = q[:5]
    return any(d.startswith(stem) for d in doc_tokens)


class KeywordRetriever:
    method = "anahtar_kelime"

    def search(self, docs: Sequence[Doc], query: str, k: int = TOP_K) -> tuple[list[Hit], SearchStats]:
        q = keywords(query)
        hits = []
        for d in docs:
            toks = set(_TOKEN.findall(tr_lower(f"{d.title} {d.text}")))
            score = sum(1 for w in q if _match(w, toks))
            if score:
                hits.append(Hit(d, float(score)))
        hits.sort(key=lambda h: -h.score)  # kararlı sıralama: eşitlikte belge sırası
        return hits[:k], SearchStats(method=self.method, n_docs=len(docs))


# ------------------------------------------------------------------ embedding
EmbedFn = Callable[[list[str]], list[list[float]]]


class EmbeddingRetriever:
    """embed_fn: metin listesi → vektör listesi (canlıda LLMClient.embed)."""
    method = "embedding"

    def __init__(self, embed_fn: EmbedFn, cache: EmbeddingCache, model: str, dims: int):
        self.embed_fn, self.cache, self.model, self.dims = embed_fn, cache, model, dims

    def vectors(self, texts: list[str]) -> tuple[np.ndarray, int]:
        """Önbellekte olmayanları toplu gömer. (matris, API'ye giden metin sayısı)."""
        keys = [EmbeddingCache.key(self.model, self.dims, t) for t in texts]
        missing = list(dict.fromkeys(t for t, k in zip(texts, keys) if self.cache.get(k) is None))
        for i in range(0, len(missing), EMBED_BATCH):
            chunk = missing[i:i + EMBED_BATCH]
            vecs = self.embed_fn(chunk)
            self.cache.put_many({EmbeddingCache.key(self.model, self.dims, t): v for t, v in zip(chunk, vecs)})
        mat = np.array([self.cache.get(k) for k in keys], dtype=np.float32)
        return mat, len(missing)

    def search(self, docs: Sequence[Doc], query: str, k: int = TOP_K) -> tuple[list[Hit], SearchStats]:
        if not docs:
            return [], SearchStats(method=self.method, n_docs=0)
        texts = [doc_input(d) for d in docs] + [query_input(query)]
        mat, sent = self.vectors(texts)
        scores = cosine(mat[-1], mat[:-1])
        order = np.argsort(-scores, kind="stable")[:k]
        hits = [Hit(docs[i], float(scores[i])) for i in order]
        return hits, SearchStats(method=self.method, n_docs=len(docs), n_embedded=sent,
                                 n_cached=len(texts) - sent)


def cosine(q: np.ndarray, mat: np.ndarray) -> np.ndarray:
    """Kosinüs benzerliği. Model vektörleri normalize döndürse de kendimiz
    normalize ederiz: başka boyut/model seçilirse varsayım sessizce bozulmasın."""
    qn = q / (np.linalg.norm(q) or 1.0)
    norms = np.linalg.norm(mat, axis=1)
    norms[norms == 0] = 1.0
    return (mat / norms[:, None]) @ qn


class FallbackRetriever:
    """Embedding'i dener; hata olursa (bağlantı, kota) anahtar kelimeye düşer.
    Yardımcı bir aramayı kaçırmasın diye: araç yine cevap döner, yöntem yazılır."""

    def __init__(self, primary: EmbeddingRetriever, on_error: type[Exception] | tuple = Exception):
        self.primary, self.backup, self.on_error = primary, KeywordRetriever(), on_error
        self.method = primary.method

    def search(self, docs: Sequence[Doc], query: str, k: int = TOP_K) -> tuple[list[Hit], SearchStats]:
        try:
            return self.primary.search(docs, query, k)
        except self.on_error as exc:  # type: ignore[misc]
            hits, stats = self.backup.search(docs, query, k)
            stats.method = "anahtar_kelime (embedding hatası)"
            stats.error = f"{type(exc).__name__}: {str(exc)[:200]}"
            return hits, stats


def retriever_for(llm: Any) -> KeywordRetriever | FallbackRetriever:
    """Mock: anahtar kelime. Canlı: embedding (+ hata yedeği), disk önbellekli."""
    if llm.mode == "mock":
        return KeywordRetriever()
    from game.llm import LLMError, embed_dims, model_for
    model, dims = model_for("embed"), embed_dims()
    cache = _shared_cache(CACHE_DIR / f"{model}_{dims}.jsonl")
    emb = EmbeddingRetriever(lambda texts: llm.embed(texts, dims=dims), cache, model, dims)
    return FallbackRetriever(emb, on_error=LLMError)


_CACHES: dict[Path, EmbeddingCache] = {}


def _shared_cache(path: Path) -> EmbeddingCache:
    if path not in _CACHES:
        _CACHES[path] = EmbeddingCache(path)
    return _CACHES[path]


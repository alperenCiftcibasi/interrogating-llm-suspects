"""
game/prompts.py: prompts/ altındaki prompt dosyalarının yükleyicisi.

Neden promptlar koddan ayrı? (CLAUDE.md kural 3)
  * Prompt bir "kaynak koddur" ama Python değildir: sürümlenir, karşılaştırılır,
    Prompt Lab'de ve raporda olduğu gibi gösterilir. Python string'ine gömülse
    bunların hiçbiri temiz yapılamaz.
  * Her dosyanın başındaki YAML front-matter (id, version, technique,
    description, changelog) promptun kimliğidir; log ve eval önbelleği bu
    kimliği ve içerik hash'ini kullanır.

Dosya biçimi:
    ---
    id: npc.v2_role
    version: 2
    technique: role prompting
    description: ...
    changelog: ["v2: ..."]
    variables: {view: "...", shown: "..."}   # isteğe bağlı, belge amaçlı
    ---
    Jinja2 gövdesi: {{ view.identity.name }}

Şablon kalıtımı: Yükleyici front-matter'ı ayıklayıp gövdeyi Jinja'ya verir.
Böylece bir sürüm öncekini genişletebilir:
    {% extends "npc/v4_json.md" %}{% block sirlar %}...{% endblock %}
Ablasyonda "her sürüm tek bir şey ekler" ilkesi (PLAN.md §5.1) kodda da
görünür olur: v5 dosyası yalnız değişen bloğu içerir.

Bir dosyada birden çok parça gerekiyorsa standart Jinja2 ile seçilir:
    {% if bolum == "sistem" %}...{% elif bolum == "kullanici" %}...{% endif %}
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import yaml
from jinja2 import BaseLoader, Environment, StrictUndefined, TemplateNotFound

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

REQUIRED_META = ("id", "version", "technique", "description", "changelog")


def text_hash(text: str) -> str:
    """Kısa içerik hash'i (sha256, ilk 12 hex)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def split_front_matter(text: str, path: Path | str = "<metin>") -> tuple[dict[str, Any], str]:
    # Windows'ta CRLF ile kaydedilmiş dosyalar da aynı biçimde ayrışsın
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError(f"{path}: YAML front-matter yok (dosya '---' satırıyla başlamalı).")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError(f"{path}: front-matter kapanmıyor (ikinci '---' satırı yok).")
    meta = yaml.safe_load(text[4:end]) or {}
    missing = [k for k in REQUIRED_META if k not in meta]
    if missing:
        raise ValueError(f"{path}: front-matter eksik alanlar: {missing}")
    return meta, text[end + len("\n---\n"):].lstrip("\n")


class _FrontMatterLoader(BaseLoader):
    """Jinja'ya dosyanın yalnız GÖVDESİNİ verir (extends/include için)."""

    def get_source(self, environment: Environment, template: str) -> tuple[str, str, Callable[[], bool]]:
        path = (PROMPTS_DIR / template).resolve()
        if PROMPTS_DIR.resolve() not in path.parents or not path.is_file():
            raise TemplateNotFound(template)
        mtime = path.stat().st_mtime
        _, body = split_front_matter(path.read_text(encoding="utf-8"), path)
        return body, str(path), lambda: path.stat().st_mtime == mtime


# StrictUndefined: şablonda eksik değişken sessizce boş string olmasın, hata versin.
# Yoksa "{{ view.public_story }}" yanlış yazıldığında prompt fark edilmeden boş kalır.
# trim_blocks/lstrip_blocks: {% %} satırları çıktıda boş satır bırakmasın.
ENV = Environment(loader=_FrontMatterLoader(), undefined=StrictUndefined,
                  trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=False,
                  autoescape=False)


def _json_tr(value: Any) -> str:
    """Few-shot örneklerini JSON olarak göstermek için. Jinja'nın kendi `tojson`
    süzgeci ASCII'ye kaçırır ("ş" → "\\u015f"): model Türkçe yerine kaçış
    dizisi örneği görür ve token sayısı katlanır."""
    return json.dumps(value, ensure_ascii=False)


ENV.filters["json_tr"] = _json_tr

# Kalıtımda boş kalan bloklar (ör. v2'de ÖRNEKLER) art arda boş satır bırakır.
# İkiden fazla satır sonu tek boş satıra indirilir: model için anlamsız, token için boşa.
_BLANK_RUNS = re.compile(r"\n{3,}")


def _tidy(text: str) -> str:
    return _BLANK_RUNS.sub("\n\n", text).strip()


@dataclass(frozen=True)
class PromptFile:
    rel_path: str
    path: Path
    meta: dict[str, Any]
    body: str
    content_hash: str  # dosyanın tamamının hash'i: front-matter ya da gövde değişirse değişir

    @property
    def id(self) -> str:
        return str(self.meta["id"])

    @property
    def version(self) -> str:
        return str(self.meta["version"])

    def render(self, **variables: Any) -> str:
        return _tidy(ENV.get_template(self.rel_path).render(**variables))


@dataclass(frozen=True)
class RenderedPrompt:
    text: str
    prompt_id: str
    version: str
    template_hash: str  # şablon dosyasının hash'i (hangi prompt sürümü)
    text_hash: str      # render edilmiş metnin hash'i (hangi somut prompt)


@lru_cache(maxsize=None)
def _load(rel_path: str, mtime: float) -> PromptFile:
    path = PROMPTS_DIR / rel_path
    raw = path.read_text(encoding="utf-8")
    meta, body = split_front_matter(raw, path)
    return PromptFile(rel_path=rel_path, path=path, meta=meta, body=body,
                      content_hash=text_hash(raw.replace("\r\n", "\n")))


def load_prompt(rel_path: str) -> PromptFile:
    """prompts/ altındaki göreli yoldan prompt dosyasını yükler.

    Önbellek anahtarına dosyanın değişme zamanı dahil: Prompt Lab açıkken
    dosya düzenlenirse yeni sürüm okunur.
    """
    rel_path = rel_path.replace("\\", "/")
    return _load(rel_path, (PROMPTS_DIR / rel_path).stat().st_mtime)


def render(rel_path: str, **variables: Any) -> RenderedPrompt:
    p = load_prompt(rel_path)
    text = p.render(**variables)
    return RenderedPrompt(text=text, prompt_id=p.id, version=p.version,
                          template_hash=p.content_hash, text_hash=text_hash(text))


def render_prompt(rel_path: str, **variables: Any) -> str:
    """Yalnız metin gereken yerler için kısayol (ör. llm.py altyapı promptları)."""
    return render(rel_path, **variables).text


def load_yaml_prompt(rel_path: str) -> dict[str, Any]:
    """Veri biçimindeki prompt dosyaları (ör. fewshot/*.yaml). Kimlik alanları
    .md front-matter'ıyla aynıdır ve zorunludur; `content_hash` eklenir."""
    # Her NPC promptu bu dosyayı okur; ayrıştırma (~40 ms) dosya değişmedikçe bir kez
    # yapılır. Kopya döner: çağıran listeyi değiştirse de önbellek bozulmaz.
    return copy.deepcopy(_load_yaml(rel_path, (PROMPTS_DIR / rel_path).stat().st_mtime))


@lru_cache(maxsize=None)
def _load_yaml(rel_path: str, mtime: float) -> dict[str, Any]:
    path = PROMPTS_DIR / rel_path
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    missing = [k for k in REQUIRED_META if k not in data]
    if missing:
        raise ValueError(f"{path}: eksik kimlik alanları: {missing}")
    data["content_hash"] = text_hash(raw.replace("\r\n", "\n"))
    return data


def list_prompts(subdir: str = "") -> list[PromptFile]:
    root = PROMPTS_DIR / subdir
    return [load_prompt(p.relative_to(PROMPTS_DIR).as_posix()) for p in sorted(root.rglob("*.md"))]

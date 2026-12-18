"""
game/prompts.py: prompt dosyası yükleyici (Aşama 1'de asgari sürüm, Aşama 3'te genişler).

Neden promptlar koddan ayrı? (CLAUDE.md kural 3)
  * Prompt bir "kaynak koddur" ama Python değildir: sürümlenir, karşılaştırılır,
    Prompt Lab'de ve raporda olduğu gibi gösterilir. Python string'ine gömülse
    bunların hiçbiri temiz yapılamaz.
  * Her dosyanın başındaki YAML front-matter (id, version, technique, description,
    changelog) promptun kimliğidir; log ve eval önbelleği bu kimliği kullanır.

Dosya biçimi:
    ---
    id: npc.v2_role
    version: 2
    technique: role prompting
    description: ...
    changelog: ["v2: ..."]
    ---
    Jinja2 gövdesi: {{ degisken }}

Bir dosyada birden çok parça gerekiyorsa standart Jinja2 ile seçilir:
    {% if bolum == "sistem" %}...{% elif bolum == "kullanici" %}...{% endif %}
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, StrictUndefined

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# StrictUndefined: şablonda eksik değişken sessizce boş string olmasın, hata versin.
# Yoksa "{{ gizli_bilgi }}" boş geçer ve prompt fark edilmeden bozulur.
_ENV = Environment(undefined=StrictUndefined, keep_trailing_newline=False, autoescape=False)

REQUIRED_META = ("id", "version", "technique", "description", "changelog")


@dataclass(frozen=True)
class PromptFile:
    path: Path
    meta: dict[str, Any]
    body: str
    _template: Any = field(repr=False, compare=False, default=None)

    @property
    def id(self) -> str:
        return str(self.meta["id"])

    @property
    def version(self) -> str:
        return str(self.meta["version"])

    def render(self, **variables: Any) -> str:
        return self._template.render(**variables).strip()


def _split_front_matter(text: str, path: Path) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        raise ValueError(f"{path}: YAML front-matter yok (dosya '---' ile başlamalı).")
    _, fm, body = text.split("---", 2)
    meta = yaml.safe_load(fm) or {}
    missing = [k for k in REQUIRED_META if k not in meta]
    if missing:
        raise ValueError(f"{path}: front-matter eksik alanlar: {missing}")
    return meta, body.lstrip("\n")


@lru_cache(maxsize=None)
def load_prompt(rel_path: str) -> PromptFile:
    """prompts/ altındaki göreli yoldan prompt dosyasını yükler (önbellekli)."""
    path = PROMPTS_DIR / rel_path
    text = path.read_text(encoding="utf-8")
    meta, body = _split_front_matter(text, path)
    return PromptFile(path=path, meta=meta, body=body, _template=_ENV.from_string(body))


def render_prompt(rel_path: str, **variables: Any) -> str:
    return load_prompt(rel_path).render(**variables)

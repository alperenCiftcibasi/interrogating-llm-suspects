"""Suçlama puanı (PLAN.md §3.3). Saf Python, LLM YOK.

Katil (40), yöntem (10), motif (20): seçenekli, deterministik karşılaştırma.
Gerekçe (30): LLM yalnız karşılanan rubrik maddelerinin KİMLİKLERİNİ döndürür
(schemas.ReasoningGrade); puanı burası hesaplar:

    gerekçe puanı = 30 × geçerli karşılanan madde sayısı / rubrikteki madde sayısı

Geçerli = rubrikte gerçekten var olan, tekrarsız kimlik. Uydurma ya da tekrar
eden kimlikler atılır ve ayrıca listelenir (Prompt Lab ve log için).
Neden model puan vermiyor? "Bu gerekçe 30 üzerinden 22" gibi bir sayı
tekrarlanabilir değildir ve gerekçelendirilemez; madde listesi ise hem
denetlenebilir hem de insan etiketiyle karşılaştırılabilir.
"""
from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from game.case import Case

MIN_REASONING_CHARS = 40


class PlayerAccusation(BaseModel):
    """Oyuncunun suçlaması: seçimler + serbest gerekçe."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    culprit: str
    method: str
    motive: str
    reasoning: str = Field(min_length=MIN_REASONING_CHARS)

    @field_validator("reasoning")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if len(" ".join(v.split())) < MIN_REASONING_CHARS:
            raise ValueError(f"Gerekçe en az {MIN_REASONING_CHARS} karakter olmalı.")
        return v


class ScoreResult(BaseModel):
    """Skor ekranının verisi. Kalem kalem puan + gerekçe değerlendirmesi."""
    culprit_ok: bool
    method_ok: bool
    motive_ok: bool
    culprit_points: int
    method_points: int
    motive_points: int
    reasoning_points: int
    total: int
    max_total: int
    matched_rubric: list[str]           # geçerli, puana sayılan
    rejected_rubric: list[str]          # rubrikte olmayan ya da tekrar eden kimlikler
    rubric_size: int
    missed_rubric: list[str] = []       # karşılanmayan maddeler (epilogda KOD gösterir)
    feedback: str | None = None         # değerlendiricinin oyuncuya geri bildirimi (güçlü yanlar)
    # Değerlendirme alınamadı: gerekçe puanı 0 SAYILMAZ, "bekliyor" gösterilir ve
    # "Yeniden değerlendir" sunulur. total bu durumda gerekçesiz ara toplamdır.
    grade_pending: bool = False
    grader_model: str | None = None     # notlayan model (skor ekranında küçük yazıyla)
    accusation: PlayerAccusation


def validate_accusation(case: Case, acc: PlayerAccusation) -> None:
    """Seçimler vakadaki seçeneklerden olmalı (arayüz hatası ya da sahte girdi → hata)."""
    if acc.culprit not in {s.id for s in case.suspects}:
        raise ValueError(f"Bilinmeyen şüpheli: {acc.culprit}")
    if acc.method not in {o.id for o in case.accusation.methods}:
        raise ValueError(f"Bilinmeyen yöntem: {acc.method}")
    if acc.motive not in {o.id for o in case.accusation.motives}:
        raise ValueError(f"Bilinmeyen motif: {acc.motive}")


def reasoning_points(case: Case, claimed: Iterable[str]) -> tuple[int, list[str], list[str]]:
    """(puan, geçerli kimlikler, reddedilen kimlikler)."""
    rubric_ids = [r.id for r in case.solution.reasoning_rubric]
    valid, rejected = [], []
    for cid in claimed:
        (valid if cid in rubric_ids and cid not in valid else rejected).append(cid)
    points = round(case.accusation.scoring.reasoning * len(valid) / len(rubric_ids)) if rubric_ids else 0
    return points, valid, rejected


def score(case: Case, acc: PlayerAccusation, matched_rubric: Iterable[str] | None,
          feedback: str | None = None, grader_model: str | None = None) -> ScoreResult:
    """matched_rubric None → değerlendirme alınamadı (grade_pending; gerekçe henüz puanlanmadı)."""
    validate_accusation(case, acc)
    sc, sol = case.accusation.scoring, case.solution
    culprit_ok, method_ok, motive_ok = (acc.culprit == sol.culprit, acc.method == sol.method,
                                        acc.motive == sol.motive)
    r_points, valid, rejected = reasoning_points(case, matched_rubric or [])
    parts = (sc.culprit * culprit_ok, sc.method * method_ok, sc.motive * motive_ok)
    return ScoreResult(
        culprit_ok=culprit_ok, method_ok=method_ok, motive_ok=motive_ok,
        culprit_points=parts[0], method_points=parts[1], motive_points=parts[2],
        reasoning_points=r_points, total=sum(parts) + r_points,
        max_total=sc.culprit + sc.method + sc.motive + sc.reasoning,
        matched_rubric=valid, rejected_rubric=rejected,
        rubric_size=len(sol.reasoning_rubric), feedback=feedback,
        missed_rubric=[] if matched_rubric is None else
        [r.id for r in sol.reasoning_rubric if r.id not in valid],
        grade_pending=matched_rubric is None, grader_model=grader_model, accusation=acc,
    )

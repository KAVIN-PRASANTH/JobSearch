"""Selects the most relevant PDF resume in resumes/ for a given job posting."""

from __future__ import annotations

from pathlib import Path

from models.job import JobRecord


class ResumeSelector:
    """Chooses the best-matching PDF file in resumes/ based on title/skill keywords."""

    def __init__(self, resumes_dir: Path, default_resume: Path) -> None:
        self.resumes_dir = resumes_dir
        self.default_resume = default_resume

    def list_resumes(self) -> list[Path]:
        if not self.resumes_dir.exists():
            return []
        return sorted(self.resumes_dir.glob("*.pdf"))

    def select_for_job(self, job: JobRecord) -> Path | None:
        pdfs = self.list_resumes()
        if not pdfs:
            return None
        if len(pdfs) == 1:
            return pdfs[0]

        corpus = f"{job.title} {' '.join(job.skills)}".lower()
        best_pdf = self.default_resume if self.default_resume in pdfs else pdfs[0]
        best_score = -1

        for pdf in pdfs:
            tokens = [
                tok
                for tok in pdf.stem.lower().replace("-", "_").split("_")
                if tok and tok not in {"resume", "cv", "final", "v1", "v2"}
            ]
            score = sum(1 for tok in tokens if tok in corpus)
            if score > best_score:
                best_score = score
                best_pdf = pdf

        return best_pdf


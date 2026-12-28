"""docs/rapor.md → docs/rapor.pdf. Ağsız; pandoc ve Microsoft Edge (ya da Chrome) ister.

    python -m tools.rapor_pdf

Tek kaynak rapor.md'dir, PDF elle düzenlenmez: ölçüm sonuçları rapora girince aynı komut PDF'i yeniler.
Yol: pandoc Markdown'ı HTML'e çevirir (görseller içine gömülür), tarayıcı onu A4 olarak basar.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE, TARGET, CSS = ROOT / "docs" / "rapor.md", ROOT / "docs" / "rapor.pdf", Path(__file__).with_name("rapor.css")
BROWSERS = ("msedge", "chrome", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe")
UNFINISHED = "Henüz ölçülmedi"


def find(names: tuple[str, ...], what: str) -> str:
    for name in names:
        if hit := shutil.which(name):
            return hit
    raise SystemExit(f"{what} bulunamadı.")


def main() -> int:
    pandoc, browser = find(("pandoc",), "pandoc"), find(BROWSERS, "Edge ya da Chrome")
    text = SOURCE.read_text(encoding="utf-8")
    title = next(line[2:].strip() for line in text.splitlines() if line.startswith("# "))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page, pdf = Path(tmp) / "rapor.html", Path(tmp) / "rapor.pdf"
        subprocess.run([pandoc, str(SOURCE), "-f", "gfm", "-t", "html5", "-s", "--embed-resources",
                        "--resource-path", str(SOURCE.parent), "--css", str(CSS), "-V", "lang=tr",
                        "--metadata", f"pagetitle={title}", "-o", str(page)], check=True)
        subprocess.run([browser, "--headless=new", "--disable-gpu", f"--user-data-dir={Path(tmp) / 'profil'}",
                        "--no-pdf-header-footer", f"--print-to-pdf={pdf}", page.as_uri()],
                       check=True, timeout=90, capture_output=True)
        if not pdf.exists() or pdf.stat().st_size < 10_000:
            raise SystemExit("Tarayıcı PDF üretemedi.")
        shutil.copyfile(pdf, TARGET)
    print(f"{TARGET}: {TARGET.stat().st_size // 1024} KB")
    if n := text.count(UNFINISHED):
        print(f"DİKKAT: raporda {n} yerde «{UNFINISHED}» yazıyor; ölçüm bitince raporu doldurup yeniden üretin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

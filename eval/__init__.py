"""Değerlendirme: test setleri, koşucu, hakemler, analiz."""
import sys

# Çıktı dosyaya ya da boruya yönlendirilince Windows'ta kodlama cp1254 olur; "≈" gibi bir işaret komutu yarıda
# düşürürdü. .env'deki PYTHONUTF8 bunu çözmez: Python açıldıktan sonra okunur. (Temiz kurulumda bulundu, 28.12.2026.)
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

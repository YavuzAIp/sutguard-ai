import re
from typing import Dict, Optional

# Sayı: 8,2 / 8.2 / 74
_SAYI = r"(\d{1,4}(?:[.,]\d{1,2})?)"
# Etiket ile sayı arasında yalnızca ayraç ve "değeri/sonucu" gibi kelimeler kabul edilir.
_ARA = r"\s*(?:degeri|değeri|sonucu|düzeyi|duzeyi|seviyesi|level)?\s*[:=\-–>]?\s*%?\s*"

# Birleşik transaminaz yazımı: "ALT/AST: 45/40", "AST/ALT: 40/45", "SGPT/SGOT 45/40".
# Tekil desenler bu yazımda ilk sayıyı ikinci etikete atadığı için önce bu desen işlenir.
_TRANSAMINAZ = r"(alt|sgpt|ast|sgot)"
_BIRLESIK_ALT_AST = re.compile(
    r"\b" + _TRANSAMINAZ + r"\s*/\s*" + _TRANSAMINAZ + r"\b" + _ARA + _SAYI + r"\s*/\s*" + _SAYI,
    re.IGNORECASE,
)
_TRANSAMINAZ_ADI = {"alt": "ALT", "sgpt": "ALT", "ast": "AST", "sgot": "AST"}

_DESENLER: Dict[str, re.Pattern] = {
    "HbA1c": re.compile(r"\b(?:hb\s?a1c|a1c)\b" + _ARA + _SAYI, re.IGNORECASE),
    "GFR": re.compile(r"\b(?:e\s?-?\s?gfr|gfr|gfh)\b" + _ARA + _SAYI, re.IGNORECASE),
    "ALT": re.compile(r"\b(?:alt|sgpt)\b" + _ARA + _SAYI, re.IGNORECASE),
    "AST": re.compile(r"\b(?:ast|sgot)\b" + _ARA + _SAYI, re.IGNORECASE),
    "CRP": re.compile(r"\bcrp\b" + _ARA + _SAYI, re.IGNORECASE),
    "Kreatinin": re.compile(r"\b(?:kreatinin|creatinine)\b" + _ARA + _SAYI, re.IGNORECASE),
    # "LDL 160", "LDL-K: 145", "LDL-C 140", "LDL kolesterol 132 mg/dL" (VLDL/HDL eşleşmez)
    "LDL": re.compile(
        r"\bldl(?:\s*-?\s*(?:kolesterol\w*|[kc]\b))?" + _ARA + _SAYI, re.IGNORECASE
    ),
    # KMY T skoru, işaretli: "T skoru -2,5", "T-skoru: -3,1", "T değeri -2", "T score −2.7"
    # ("AST değeri" eşleşmez: T kelime başında olmalı)
    "T skoru": re.compile(
        r"\bt\s*-?\s*(?:skoru|skor|score|değeri|degeri)\s*[:=]?\s*([-−–]?\s*\d{1,2}(?:[.,]\d{1,2})?)",
        re.IGNORECASE,
    ),
}


def _sayiya_cevir(ham: str) -> Optional[float]:
    """'8,2' -> 8.2 (Türkçe ondalık virgülünü destekler); '- 2,5' / '−2,5' -> -2.5."""
    try:
        return float(ham.replace(" ", "").replace("−", "-").replace("–", "-").replace(",", "."))
    except ValueError:
        return None


def klinik_degerleri_cikar(metin: Optional[str]) -> Dict[str, Optional[float]]:
    """
    Serbest metinden klinik laboratuvar değerlerini yakalar.
    Bulunamayan değerler None olarak döner.
    """
    sonuc: Dict[str, Optional[float]] = {ad: None for ad in _DESENLER}
    if not metin:
        return sonuc

    for eslesme in _BIRLESIK_ALT_AST.finditer(metin):
        ad1 = _TRANSAMINAZ_ADI[eslesme.group(1).lower()]
        ad2 = _TRANSAMINAZ_ADI[eslesme.group(2).lower()]
        if ad1 == ad2:  # "ALT/SGPT: 45/45" gibi anlamsız eşleşmeleri atla
            continue
        if sonuc[ad1] is None:
            sonuc[ad1] = _sayiya_cevir(eslesme.group(3))
        if sonuc[ad2] is None:
            sonuc[ad2] = _sayiya_cevir(eslesme.group(4))
        # Aynı bölgenin tekil desenlerce yeniden (yanlış) okunmaması için maskele.
        metin = metin[: eslesme.start()] + " " * (eslesme.end() - eslesme.start()) + metin[eslesme.end():]

    for ad, desen in _DESENLER.items():
        if sonuc[ad] is not None:
            continue
        eslesme = desen.search(metin)
        if eslesme:
            sonuc[ad] = _sayiya_cevir(eslesme.group(1))
    return sonuc


if __name__ == "__main__":
    ornek = "Hastanın HbA1c değeri: 8,2 %, eGFR 74 ml/dk, ALT 31 U/L, AST: 28 U/L."
    print(klinik_degerleri_cikar(ornek))
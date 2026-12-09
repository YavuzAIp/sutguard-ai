from datetime import date
from pathlib import Path

import pytest

import rule_engine
from rule_engine import SutKuralMotoru

PROJE_KLASORU = Path(__file__).resolve().parent.parent
GERCEK_KURAL_YOLU = PROJE_KLASORU / "sut_rules.json"

SABIT_BUGUN = date(2026, 11, 8)

SAHTE_ICD_SATIRLARI = [
    ("E11.6", "Tip 2 diabetes mellitus, diğer belirtilmiş komplikasyonlarla"),
    ("E11", "Tip 2 diabetes mellitus"),
    ("I10", "Esansiyel (primer) hipertansiyon"),
    ("E78", "Lipoprotein metabolizması bozuklukları"),
    ("M06.9", "Romatoid artrit, tanımlanmamış"),
    ("M05", "Seropozitif romatoid artrit"),
]


class _SabitTarih(date):
    """date.today() her zaman _bugun döndürür; diğer davranışlar date ile aynı."""

    _bugun = SABIT_BUGUN

    @classmethod
    def today(cls):
        return cls._bugun


@pytest.fixture(autouse=True)
def sabit_bugun(monkeypatch):
    """rule_engine içindeki date.today() çağrısını sabitler (testler zamana bağımlı olmasın)."""
    monkeypatch.setattr(_SabitTarih, "_bugun", SABIT_BUGUN)
    monkeypatch.setattr(rule_engine, "date", _SabitTarih)
    return SABIT_BUGUN


@pytest.fixture(autouse=True)
def veritabani_ortamini_izole_et(monkeypatch):
    """Geliştiricinin ortamında DATABASE_URL olsa bile testler gerçek veritabanına bağlanmaz."""
    import main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ISTATISTIK_AKTIF", raising=False)
    main.get_hasta_deposu.cache_clear()
    main.get_istatistik_deposu.cache_clear()
    yield
    main.get_hasta_deposu.cache_clear()
    main.get_istatistik_deposu.cache_clear()
    main.app.dependency_overrides.pop(main.get_hasta_deposu, None)
    main.app.dependency_overrides.pop(main.get_istatistik_deposu, None)


@pytest.fixture
def bugunu_ayarla(monkeypatch):
    """Tek bir test içinde 'bugün'ü farklı bir tarihe çekmek için: bugunu_ayarla(date(...))."""

    def _ayarla(yeni: date) -> None:
        monkeypatch.setattr(_SabitTarih, "_bugun", yeni)

    return _ayarla


@pytest.fixture
def sahte_csv(tmp_path) -> Path:
    """Gerçek 15.475 satırlık CSV yerine BOM'lu başlığa sahip küçük bir ICD-10 CSV'si."""
    yol = tmp_path / "icd_sahte.csv"
    satirlar = ["﻿icd_code,description"]
    satirlar += [f'{kod},"{aciklama}"' for kod, aciklama in SAHTE_ICD_SATIRLARI]
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return yol


@pytest.fixture
def motor(sahte_csv, tmp_path) -> SutKuralMotoru:
    """
    Sahte CSV + gerçek sut_rules.json ile kurulan kural motoru, İLAÇ BAZLI KURALLAR KAPALI.
    İlaç bazlı katman tanımsız her ilaca ve tanımlı ilacın boş alanlarına UYARI ürettiği için
    grup kurallarını sınayan testler onunla karışmasın diye ilac_kurallari.json verilmez
    (dosya yoksa ilaç bazlı kontroller devre dışı). İlaç bazlı kurallar için: ilacli_motor.
    """
    return SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=GERCEK_KURAL_YOLU,
                          ilac_yolu=tmp_path / "ilac_kurallari_yok.json")


@pytest.fixture
def ilacli_motor(sahte_csv) -> SutKuralMotoru:
    """Sahte CSV + gerçek sut_rules.json + gerçek ilac_kurallari.json."""
    return SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=GERCEK_KURAL_YOLU,
                          ilac_yolu=GERCEK_KURAL_YOLU.parent / "ilac_kurallari.json")

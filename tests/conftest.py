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

    for ad in ("DATABASE_URL", "ISTATISTIK_AKTIF", "AUTH_AKTIF", "COOKIE_SECURE", "IP_HASH_ANAHTARI",
               "MEDULA_MOD", "ASISTAN_MOD", "ASISTAN_API_ANAHTARI", "ASISTAN_SAGLAYICI_URL",
               "ASISTAN_MODEL", "ORTAM", "TRUSTED_PROXY_IPS"):
        monkeypatch.delenv(ad, raising=False)
    onbellekler = (main.get_hasta_deposu, main.get_istatistik_deposu, main.get_kimlik_deposu,
                   main.get_veri_kaynagi, main.get_asistan, main.get_ortam, main.get_guvenilen_vekiller,
                   main.get_ek4a_deposu)
    for f in onbellekler:
        f.cache_clear()
    yield
    for f in onbellekler:
        f.cache_clear()
        main.app.dependency_overrides.pop(f, None)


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


def aktif_lab_kural_dosyasi(klasor: Path) -> Path:
    """
    Gerçek sut_rules.json'un kopyası; tüm required_lab_tests girişleri aktif (aktif alanı
    silinir, varsayılan true). Gerçek dosyada HbA1c ve CRP 'aktif: false' (eczacı beyanı);
    eşik/geçerlilik mekanizmasını sınayan testler bu kopyayla çalışır.
    """
    import json

    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    for grup in veri["drug_groups"]:
        for test in grup.get("required_lab_tests", []):
            test.pop("aktif", None)
    yol = klasor / "sut_rules_aktif_lab.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    # Tatil dosyası kural dosyasının yanında aranır
    (klasor / "resmi_tatiller.json").write_bytes((PROJE_KLASORU / "resmi_tatiller.json").read_bytes())
    return yol


@pytest.fixture
def lab_motor(sahte_csv, tmp_path) -> SutKuralMotoru:
    """motor ile aynı (ilaç bazlı kurallar kapalı), ancak HbA1c/CRP lab testleri aktif."""
    return SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=aktif_lab_kural_dosyasi(tmp_path),
                          ilac_yolu=tmp_path / "ilac_kurallari_yok.json")


def onceki_ilac_kural_dosyasi(klasor: Path, aktif_lab: bool = False) -> Path:
    """
    Gerçek sut_rules.json'un kopyası; GRUP_B_ROMATOLOJI'de önceki ilaç şartı AÇIK (eski yer
    tutucu: GRUP_A_DIABET, 90 gün). Sürüm 2026.2'de gerçek dosyada bu şart kapatıldı (SUT
    4.2.1.C-1: DMARD aranır, diyabet grubu değil). ONCEKI_ILAC mekanizmasını (gün toplama,
    hasta geçmişi entegrasyonu) sınayan testler bu kopyayla çalışır.
    aktif_lab=True: lab testleri de aktif (test_rule_engine.py'deki motor = lab_motor eşleniği).
    """
    import json

    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    for grup in veri["drug_groups"]:
        if aktif_lab:
            for test in grup.get("required_lab_tests", []):
                test.pop("aktif", None)
        if grup["group_code"] == "GRUP_B_ROMATOLOJI":
            grup.update(previous_medication_required=True, previous_medication_group="GRUP_A_DIABET",
                        previous_medication_days=90)
    yol = klasor / "sut_rules_onceki_ilac.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    (klasor / "resmi_tatiller.json").write_bytes((PROJE_KLASORU / "resmi_tatiller.json").read_bytes())
    return yol


@pytest.fixture
def onceki_ilacli_motor(sahte_csv, tmp_path) -> SutKuralMotoru:
    """motor ile aynı, ancak GRUP_B'de önceki ilaç şartı açık (mekanizma testleri için)."""
    return SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=onceki_ilac_kural_dosyasi(tmp_path),
                          ilac_yolu=tmp_path / "ilac_kurallari_yok.json")


@pytest.fixture
def onceki_ilacli_lab_motor(sahte_csv, tmp_path) -> SutKuralMotoru:
    """onceki_ilacli_motor + HbA1c/CRP lab testleri aktif."""
    return SutKuralMotoru(csv_yolu=sahte_csv,
                          kural_yolu=onceki_ilac_kural_dosyasi(tmp_path, aktif_lab=True),
                          ilac_yolu=tmp_path / "ilac_kurallari_yok.json")


@pytest.fixture
def ilacli_lab_motor(sahte_csv, tmp_path) -> SutKuralMotoru:
    """ilacli_motor ile aynı, ancak HbA1c/CRP lab testleri aktif."""
    return SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=aktif_lab_kural_dosyasi(tmp_path),
                          ilac_yolu=GERCEK_KURAL_YOLU.parent / "ilac_kurallari.json")

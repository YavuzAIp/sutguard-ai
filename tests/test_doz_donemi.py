"""Dönemli doz şeması: 'günde', 'haftada', 'ayda', 'N haftada', 'N günde' (eczacı beyanı,
SUT ile doğrulanmadı). Günlük tablet = dönemdeki tablet / dönemin gün sayısı."""
import pytest

from rule_engine import DOZ_SEMASI_VARSAYIMI, doz_semasindan_gunluk_tablet, gunluk_tablete_cevir
from tests.test_rule_engine import metformin_girdi, tek_kural


@pytest.mark.parametrize("sema, ilac, beklenen", [
    ("günde 2*500 mg", "Metformin 500 mg", 2.0),
    ("günde 2x1", None, 2.0),
    ("GÜNDE 3x1", None, 3.0),
    ("gunde 1*1", None, 1.0),
    ("haftada 1*1", None, 1 / 7),
    ("haftada 1x1", None, 1 / 7),
    ("Haftada 2 x 1", None, 2 / 7),
    ("ayda 1*1", None, 1 / 30),
    ("2 haftada 1x1", None, 1 / 14),
    ("14 günde 1x40 mg", "Nexium 40 mg", 1 / 14),
    ("3*1", None, 3.0),                       # dönemsiz eski yazım değişmedi
    ("2*1000 mg", "Metformin 1000 mg", 2.0),
])
def test_donemli_yazimlar(sema, ilac, beklenen):
    assert doz_semasindan_gunluk_tablet(sema, ilac) == pytest.approx(beklenen)
    # rapor_gunluk_doz aynı çeviriciyi kullanır
    assert gunluk_tablete_cevir(sema, ilac) == pytest.approx(beklenen)


@pytest.mark.parametrize("sema", ["2 ayda 1*1", "0 haftada 1x1", "haftada", "yılda 1*1",
                                  "haftada1*1", "haftada 1*1 sabah", "14 günde 1x40 mg"])
def test_cevrilemeyen_yazimlar(sema):
    # "14 günde 1x40 mg" ilaç adında mg yoksa çevrilemez
    assert doz_semasindan_gunluk_tablet(sema, "Parol") is None


def test_doz_semasi_kartinda_varsayim(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="haftada 1*1", gunluk_doz=None)), "DOZ_SEMASI")
    assert sonuc.durum == "UYGUN"
    assert "günde 0.142857 tablet" in sonuc.mesaj
    assert "Varsayım: 'haftada' = 7 gün; günlük tablet = dönemdeki tablet / 7" in sonuc.mesaj
    assert DOZ_SEMASI_VARSAYIMI in sonuc.mesaj


@pytest.mark.parametrize("sema, notu", [("2 haftada 1x1", "'2 haftada' = 14 gün"), ("ayda 1*1", "'ayda' = 30 gün"),
                                        ("14 günde 1x1", "'14 günde' = 14 gün")])
def test_donem_notlari(motor, sema, notu):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi=sema, gunluk_doz=None)), "DOZ_SEMASI")
    assert notu in sonuc.mesaj


def test_gunluk_yazimda_donem_notu_yok(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="günde 2x1")), "DOZ_SEMASI")
    assert sonuc.durum == "UYGUN" and "Varsayım: 'günde'" not in sonuc.mesaj


def test_cevrilemeyen_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="2 ayda 1*1")), "DOZ_SEMASI")
    assert sonuc.durum == "UYARI" and "çevrilemedi" in sonuc.mesaj


@pytest.mark.parametrize("recete, rapor, beklenen", [
    ("haftada 1*1", "haftada 1*1", "UYGUN"),
    ("günde 1*1", "haftada 1*1", "KESINTI_RISKI"),   # günde 1 > haftada 1 (1/7)
    ("haftada 1*1", "1", "UYGUN"),
    ("2 haftada 1x1", "haftada 1x1", "UYGUN"),
])
def test_rapor_dozu_donemli(motor, recete, rapor, beklenen):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi=recete, gunluk_doz=None,
                                                      rapor_gunluk_doz=rapor)), "RAPOR_DOZ")
    assert sonuc.durum == beklenen
    if rapor.startswith("haftada"):
        assert "Varsayım: 'haftada' = 7 gün" in sonuc.mesaj


def test_rapor_dozu_donemli_cevrilemezse_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(rapor_gunluk_doz="2 ayda 1*1")), "RAPOR_DOZ")
    assert sonuc.durum == "UYARI"

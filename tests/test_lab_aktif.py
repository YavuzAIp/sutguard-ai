"""required_lab_tests[].aktif (varsayılan true). Gerçek dosyada HbA1c ve CRP aktif:false
(eczacı beyanı, SUT ile doğrulanmadı: uygulamada kontrol edilmiyor). LDL aktif."""
import json

import pytest

from rule_engine import SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, metformin_girdi, statin_girdi, tek_kural


def _testler():
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    return {t["test_name"]: t for g in veri["drug_groups"] for t in g.get("required_lab_tests", [])}


def test_gercek_dosyada_hba1c_crp_pasif_ldl_aktif():
    testler = _testler()
    assert testler["HbA1c"]["aktif"] is False
    assert testler["CRP"]["aktif"] is False
    for ad in ("HbA1c", "CRP"):
        assert "eczacı beyanı, SUT ile doğrulanmadı" in testler[ad]["aktif_not"]
    assert testler["LDL"].get("aktif", True) is True


@pytest.mark.parametrize("metin", ["HbA1c: 6,5", "HbA1c: 8,2", None])
def test_hba1c_pasif_kart_yok(motor, metin):
    yanit = motor.analiz_et(metformin_girdi(rapor_metni=metin))
    assert kurallar(yanit, "LAB_HBA1C") == []
    assert kurallar(yanit, "LAB_HBA1C_GECERLILIK") == []
    assert not [s for s in yanit.kural_sonuclari if "HbA1c" in s.mesaj]


def test_hba1c_pasif_tahlil_suresi_dolsa_da_kart_yok(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="HbA1c: 8,2", tahlil_tarihi="2020-01-01"))
    assert kurallar(yanit, "LAB_HBA1C_GECERLILIK") == []
    assert yanit.genel_durum == "UYGUN"


def test_crp_pasif_kart_yok(motor):
    yanit = motor.analiz_et(metformin_girdi(
        ilac_adi="Adalimumab 40 mg", icd_kodu="M05", hekim_brans="Romatoloji",
        rapor_metni="CRP 4 mg/L", gecmis_ilaclar=[{"ilac_adi": "Metformin", "kullanim_gun": 120}]))
    assert yanit.ilac_grubu == "GRUP_B_ROMATOLOJI"
    assert kurallar(yanit, "LAB_CRP") == [] and kurallar(yanit, "LAB_CRP_GECERLILIK") == []


def test_pasif_test_kontrol_kapsamina_girmez(ilacli_motor):
    yanit = ilacli_motor.analiz_et(metformin_girdi(ilac_adi="Glifor 1000 mg", rapor_metni="HbA1c 6,5"))
    kapsam = tek_kural(yanit, "KONTROL_KAPSAMI")
    assert "HbA1c" not in kapsam.mesaj and "lab" not in kapsam.mesaj.lower()


def test_ldl_aktif_kalir(motor):
    yanit = motor.analiz_et(statin_girdi(rapor_metni="Hiperlipidemi. ALT 31 U/L."))
    assert tek_kural(yanit, "LAB_LDL").durum == "KESINTI_RISKI"


def test_aktif_verilmezse_varsayilan_true():
    from tests.test_rule_engine import metformin_girdi as g
    grup = {"required_lab_tests": [{"test_name": "HbA1c", "min_value": 7.0}]}
    assert SutKuralMotoru._kontrol_lab(g(), grup, {"HbA1c": 6.5})[0].durum == "KESINTI_RISKI"
    grup["required_lab_tests"][0]["aktif"] = False
    assert SutKuralMotoru._kontrol_lab(g(), grup, {"HbA1c": 6.5}) == []


@pytest.mark.parametrize("deger", ["hayır", 0, None, "false"])
def test_gecersiz_aktif_acilista_hata(sahte_csv, tmp_path, deger):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri["drug_groups"][0]["required_lab_tests"][0]["aktif"] = deger
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="'aktif' true ya da false"):
        SutKuralMotoru(sahte_csv, yol)


# ------------------------------------------------- NEXIUM_40 rapor_gerekli false
@pytest.mark.parametrize("rapor_var", [False, None, True])
def test_nexium_raporsuz_odenir(ilacli_motor, rapor_var):
    sonuc = tek_kural(ilacli_motor.analiz_et(metformin_girdi(ilac_adi="Nexium 40 mg", rapor_var=rapor_var)),
                      "ILAC_RAPOR")
    assert sonuc.durum == "UYGUN" and "rapor gerekmiyor" in sonuc.mesaj

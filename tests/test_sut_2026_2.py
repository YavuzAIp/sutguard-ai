"""Kural sürümü 2026.2 (SUT metni RG 12/12/2026-33458) güncellemesi.
Tüm değerler eczacı onayı bekliyor; reçeteler ve hasta kodları sentetiktir."""
import json
from pathlib import Path

import pytest

from tests.test_rule_engine import adalimumab_girdi, kurallar, statin_girdi, tek_kural

PROJE = Path(__file__).resolve().parent.parent
SUT = json.loads((PROJE / "sut_rules.json").read_text(encoding="utf-8"))
ILAC = json.loads((PROJE / "ilac_kurallari.json").read_text(encoding="utf-8"))
GRUPLAR = {g["group_code"]: g for g in SUT["drug_groups"]}
ONAY = "eczacı onayı bekliyor"


def bos_gecmis(_kod):
    """Sentetik hasta için kayıtlı geçmiş yok (veritabanı yerine)."""
    return []


# ------------------------------------------------------------ 6) Sürüm
def test_surum_ve_sut_metni():
    assert SUT["sut_rules_version"] == "2026.2"
    assert SUT["sut_metni"] == "SUT metni: RG 12/12/2026-33458 sürümü"
    assert ONAY in SUT["sut_metni_not"].lower()


def test_motor_surumu_okur(motor):
    assert motor.kural_seti["sut_rules_version"] == "2026.2"


# ------------------------------------------------------------ 1) GRUP_B önceki ilaç şartı
def test_grup_b_onceki_ilac_sarti_kapali_ve_notlu():
    b = GRUPLAR["GRUP_B_ROMATOLOJI"]
    assert b["previous_medication_required"] is False
    assert "previous_medication_group" not in b and "previous_medication_days" not in b
    assert ("SUT 4.2.1.C-1: önceden denenmiş DMARD aranır, diyabet grubu değil; DMARD grubu "
            "tanımlanınca bağlanacak") in b["previous_medication_not"]
    assert ONAY in b["previous_medication_not"].lower()


@pytest.mark.parametrize("gecmis", [None, [{"ilac_adi": "Metformin 1000 mg", "kullanim_gun": 30}]])
def test_grup_b_artik_diyabet_gecmisi_aranmaz(motor, gecmis):
    # Sentetik reçete: eskiden geçmişsiz UYARI, 30 gün metforminle KESİNTİ veriyordu
    degisiklik = {"hasta_kodu": "HASTA-0003"}
    if gecmis is not None:
        degisiklik["gecmis_ilaclar"] = gecmis
    yanit = motor.analiz_et(adalimumab_girdi(**degisiklik), gecmis_kaynagi=bos_gecmis)
    assert kurallar(yanit, "ONCEKI_ILAC") == []
    assert yanit.genel_durum == "UYGUN", [(k.kural_kodu, k.durum) for k in yanit.kural_sonuclari]


# ------------------------------------------------------------ 2) Sertolizumab
@pytest.mark.parametrize("ad", ["Certolizumab pegol 200 mg", "SERTOLIZUMAB 200 mg enjektör", "sertolizumab"])
def test_sertolizumab_grup_b(motor, ad):
    yanit = motor.analiz_et(adalimumab_girdi(ilac_adi=ad, hasta_kodu="HASTA-0005"),
                            gecmis_kaynagi=bos_gecmis)
    assert yanit.ilac_grubu == "GRUP_B_ROMATOLOJI"
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"
    assert tek_kural(yanit, "HEKIM_BRANS").durum == "UYGUN"
    assert yanit.genel_durum == "UYGUN"


def test_sertolizumab_yanlis_brans_uyari(motor):
    # Beklenti değişti (motor geliştirmeleri, Aşama 2): GRUP_B icd_branslari ile M06 tanısında
    # branş dışı yazım KESİNTİ değil UYARI (SUT 4.2.1.C-1 rapora dayalı yazım izinleri).
    yanit = motor.analiz_et(adalimumab_girdi(ilac_adi="Certolizumab 200 mg", hekim_brans="Aile Hekimliği"))
    assert tek_kural(yanit, "HEKIM_BRANS").durum == "UYARI"


def test_sertolizumab_anahtar_kelime_notu():
    b = GRUPLAR["GRUP_B_ROMATOLOJI"]
    assert {"certolizumab", "sertolizumab"} <= set(b["drug_keywords"])
    assert "SUT 4.2.1.C-1" in b["drug_keywords_not"] and ONAY in b["drug_keywords_not"].lower()


def test_ilac_kurallarinda_marka_adi_eklenmedi():
    # Yeni etkin madde adları yalnızca sut_rules.json grup anahtar kelimelerinde
    metin = json.dumps(ILAC, ensure_ascii=False).lower()
    for ad in ("certolizumab", "sertolizumab", "cimzia"):
        assert ad not in metin


# ------------------------------------------------------------ 3) ZODINASIL notları
def test_zodinasil_notlari():
    kmy = next(t for t in ILAC["ilaclar"] if t["ilac_kodu"] == "ZODINASIL")["kmy_sarti"]
    assert kmy["t_esik_kiriksiz_yas_esigi_alti"] == -3.0  # değer değişmedi
    assert kmy["t_esik_kiriksiz_yas_esigi_alti_not"].startswith(
        "SUT 4.2.17.A (4)c ile doğrulandı (RG 12/12/2026 metni)")
    assert "-3 değeri doğrulanacak" not in kmy["t_esik_kiriksiz_yas_esigi_alti_not"]
    sekonder = kmy["t_esik_sekonder_osteoporoz_not"]
    assert "antiretroviral kullanan HIV" in sekonder and "RG 12/12/2026-33458" in sekonder
    assert ONAY in sekonder.lower()


def test_zodinasil_hiv_sekonder_osteoporoz_girdisiyle_karsilanir(ilacli_motor):
    # Motor desteği yok; eczacı antiretroviral kullanan HIV'i sekonder_osteoporoz=True girer.
    # Sentetik: 60 yaş, kırık yok, T -1,5 -> sekonder eşik (-1,0) ile UYGUN
    from tests.test_zodinasil import _kmy, YOK

    degisiklik = {**YOK, "sekonder_osteoporoz": True}
    assert _kmy(ilacli_motor, hasta_yasi=60, patolojik_kirik=False, t_skoru=-1.5, **degisiklik).durum == "UYGUN"


# ------------------------------------------------------------ 4) Statin risk faktörü notu
def test_statin_hiv_risk_faktoru_notu():
    notu = GRUPLAR["GRUP_C_STATIN"]["ldl_esikleri"]["risk_faktoru_not"]
    assert "antiretroviral kullanan HIV" in notu and "RG 12/12/2026-33458" in notu
    assert "SUT 4.2.28.A" in notu and "Motor desteği yok" in notu and ONAY in notu.lower()


def test_statin_motoru_eskisi_gibi(motor):
    # Not alanı eklenmesi LDL eşik doğrulamasını ve sonucu değiştirmez (sentetik statin reçetesi)
    yanit = motor.analiz_et(statin_girdi(hasta_kodu="HASTA-0002"), gecmis_kaynagi=bos_gecmis)
    assert yanit.ilac_grubu == "GRUP_C_STATIN" and yanit.genel_durum == "UYGUN"


# ------------------------------------------------------------ 5) max_daily_dose notu
@pytest.mark.parametrize("kod", list(GRUPLAR))
def test_max_daily_dose_dayanaksiz_notu(kod):
    g = GRUPLAR[kod]
    assert "max_daily_dose" in g  # alan yerinde duruyor (motor okumuyor)
    assert "SUT dayanağı yok (eczacı beyanı)" in g["max_daily_dose_not"]
    assert ONAY in g["max_daily_dose_not"].lower()


# ------------------------------------------------------------ Genel ilke
def test_yeni_notlarin_hepsi_atifli_ve_onay_bekliyor():
    yeni = [SUT["sut_metni_not"], GRUPLAR["GRUP_B_ROMATOLOJI"]["previous_medication_not"],
            GRUPLAR["GRUP_B_ROMATOLOJI"]["drug_keywords_not"],
            GRUPLAR["GRUP_C_STATIN"]["ldl_esikleri"]["risk_faktoru_not"]]
    kmy = next(t for t in ILAC["ilaclar"] if t["ilac_kodu"] == "ZODINASIL")["kmy_sarti"]
    yeni += [kmy["t_esik_kiriksiz_yas_esigi_alti_not"], kmy["t_esik_sekonder_osteoporoz_not"]]
    for metin in yeni:
        assert ONAY in metin.lower(), metin
        assert "SUT" in metin or "RG " in metin, metin

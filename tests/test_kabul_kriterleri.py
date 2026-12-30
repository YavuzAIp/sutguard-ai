"""SPEC.md'deki demo kabul kriterleri (KK-1, KK-2, KK-3).

Demoda ekranda gösterilen reçete, gerçek kural dosyaları (sut_rules.json, ilac_kurallari.json)
ve gerçek ICD-10 listesiyle uç noktadan sınanır. Reçete sentetiktir; ağ ve veritabanı yoktur.
"""
import pytest
from fastapi.testclient import TestClient

import main

RECETE = {
    "ilac_adi": "Sitagliptin 100 mg tablet",
    "icd_kodu": "E11.9",
    "hekim_brans": "Aile Hekimliği",
    "rapor_var": False,
    "doz_semasi": "1*1",
    "recete_gun_sayisi": 30,
    "recete_tarihi": "2026-12-30",
    "teslim_tarihi": "2026-12-31",
}
ENDOKRIN_RAPORU = {
    "rapor_var": True,
    "rapor_duzenleyen_brans": "Endokrinoloji",
    "rapor_baslangic_tarihi": "2026-10-01",
    "rapor_bitis_tarihi": "2027-09-30",
}


@pytest.fixture(scope="module")
def istemci():
    return TestClient(main.app)


def analiz(istemci, **degisiklik):
    yanit = istemci.post("/api/v1/recete-analiz", json={**RECETE, **degisiklik},
                         headers={"X-Requested-With": "fetch"})
    assert yanit.status_code == 200
    return yanit.json()


def kart(sonuc, kod):
    kartlar = [k for k in sonuc["kural_sonuclari"] if k["kural_kodu"] == kod]
    assert len(kartlar) == 1, f"{kod}: {len(kartlar)} kart"
    return kartlar[0]


def test_kk1_listede_olmayan_icd_kodu_kesinti_riski(istemci):
    """KK-1: ICD-10 listesinde olmayan kod KESİNTİ RİSKİ verir, kodu ve düzeltmeyi söyler."""
    sonuc = analiz(istemci, icd_kodu="E19.9")
    k = kart(sonuc, "ICD_GECERLILIK")
    assert sonuc["genel_durum"] == "KESINTI_RISKI"
    assert k["durum"] == "KESINTI_RISKI"
    assert "E19.9" in k["mesaj"] and "bulunamadı" in k["mesaj"]
    assert k["onerilen_aksiyon"]


def test_kk2_yetkisiz_brans_raporsuz_kesinti_riski_ve_sut_maddesi(istemci):
    """KK-2: DPP-4 ilacını listede olmayan branş raporsuz yazarsa KESİNTİ RİSKİ + SUT maddesi."""
    sonuc = analiz(istemci)
    k = kart(sonuc, "ILAC_BRANS")
    assert sonuc["genel_durum"] == "KESINTI_RISKI"
    assert k["durum"] == "KESINTI_RISKI"
    assert "SUT 4.2.38" in k["mesaj"] and "Aile Hekimliği" in k["mesaj"]


def test_kk3_uzman_raporuyla_risk_kalkar_eksik_kontrol_gizlenmez(istemci):
    """KK-3: Endokrinoloji raporuyla kesinti riski kalkar; yapılamayan kontroller UYARI olarak yazılır."""
    sonuc = analiz(istemci, **ENDOKRIN_RAPORU)
    assert kart(sonuc, "ILAC_BRANS")["durum"] == "UYGUN"
    assert all(k["durum"] != "KESINTI_RISKI" for k in sonuc["kural_sonuclari"])
    uyarilar = [k["kural_kodu"] for k in sonuc["kural_sonuclari"] if k["durum"] == "UYARI"]
    assert uyarilar == ["KONTROL_KAPSAMI"]
    assert sonuc["genel_durum"] == "UYARI"

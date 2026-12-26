"""Marka -> etkin madde çözümlemesinin aynı reçetedeki diğer ilaçlara ve hasta geçmişine genişletilmesi.
SENTETİK VERİ: SENTEKSEN / SENTENBREL gibi uydurma markalar, 999... barkodlar; gerçek EK-4/A yok, ağ yok."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import main
from ek4a import Ek4aDeposu, Ek4aHatasi
from schemas import GecmisIlac, ReceteGirdi
from tests.conftest import SABIT_BUGUN
from tests.test_etken_madde import aktif_motor, ekle, engine  # noqa: F401  (engine fikstür)
from tests.test_motor_gelistirmeleri import csv_yolu, kopya_motor  # noqa: F401  (fikstür)
from tests.test_rule_engine import TARIHLER, kurallar, tek_kural

ESLEME = {
    "GALVUS 50 MG": ["vildagliptin"],
    "SENTEKSEN 10 MCG": ["eksenatid"],
    "HUMIRA 40 MG": ["adalimumab"],
    "SENTENBREL 50 MG": ["etanersept"],
    "GALVUS MET 50/1000 MG": ["vildagliptin", "metformin"],
}


class Sayac:
    """Sahte toplu çözümleyici: çağrıları sayar; ESLEME dışındaki adlar None."""

    def __init__(self, esleme=ESLEME, onayli=()):
        self.cagrilar = []
        self.esleme, self.onayli = esleme, set(onayli)

    def __call__(self, adlar):
        self.cagrilar.append(list(adlar))
        return {a: ({"etken_madde": self.esleme[a], "onay_bekliyor": a not in self.onayli}
                    if a in self.esleme else None) for a in adlar}


def girdi(**k):
    veri = dict(ilac_adi="GALVUS 50 MG", icd_kodu="E11", hekim_brans="Endokrinoloji",
                gunluk_doz=1, recete_gun_sayisi=30, **TARIHLER)
    veri.update(k)
    return ReceteGirdi(**veri)


def biyolojik(**k):
    veri = dict(ilac_adi="HUMIRA 40 MG", icd_kodu="M06.9", hekim_brans="Romatoloji")
    veri.update(k)
    return girdi(**veri)


def gecmis(ad, gun_once=None):
    t = None if gun_once is None else SABIT_BUGUN - timedelta(days=gun_once)
    return GecmisIlac(ilac_adi=ad, kullanim_gun=30, son_kullanim_tarihi=t)


def kartsiz(y):
    return [s for s in y.kural_sonuclari if s.kural_kodu != "ILAC_COZUMLEME"]


@pytest.fixture
def acik(csv_yolu, tmp_path):
    return aktif_motor(csv_yolu, tmp_path)


@pytest.fixture
def kapali(csv_yolu, tmp_path):
    return aktif_motor(csv_yolu, tmp_path, aktif=False)


# ------------------------------------------------------------------ Kapalıyken aynen eski
def test_kapaliyken_recete_ve_gecmis_aynen_eski(kapali):
    toplu = Sayac()
    for gd in (girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"]),
               biyolojik(gecmis_ilaclar=[gecmis("SENTENBREL 50 MG", 5)])):
        assert kapali.analiz_et(gd, ilac_cozumleyici_toplu=toplu) == kapali.analiz_et(gd)
    assert toplu.cagrilar == []
    # Marka adıyla kural kaçırılıyor (eski davranış): birlikte ödenmez kartı yok
    assert kurallar(kapali.analiz_et(girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"])), "BIRLIKTE_ODENMEZ") == []


# ------------------------------------------------------------------ Açıkken kurallar çalışır
def test_ayni_recetede_dpp4_glp1_markalari_kesinti(acik):
    y = acik.analiz_et(girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"]), ilac_cozumleyici_toplu=Sayac())
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == "KESINTI_RISKI" and k.mesaj.startswith("DPP4_GLP1:")
    assert "[etken: eksenatid]" in k.mesaj and "[etken: vildagliptin]" in k.mesaj


def test_kombinasyon_diger_ilacta_tum_etkin_maddeler_eklenir(acik):
    y = acik.analiz_et(girdi(ilac_adi="Eksenatid 10 mcg", ayni_recetedeki_ilaclar=["GALVUS MET 50/1000 MG"]),
                       ilac_cozumleyici_toplu=Sayac())
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == "KESINTI_RISKI" and "GALVUS MET 50/1000 MG [etken: vildagliptin, metformin]" in k.mesaj


@pytest.mark.parametrize("gun_once, parca", [(10, "son 30 gün içinde"), (None, "tarih bilinmiyor")])
def test_gecmiste_marka_adli_ikinci_anti_tnf_uyari(acik, gun_once, parca):
    y = acik.analiz_et(biyolojik(gecmis_ilaclar=[gecmis("SENTENBREL 50 MG", gun_once)]),
                       ilac_cozumleyici_toplu=Sayac())
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == "UYARI" and k.mesaj.startswith("IKI_BIYOLOJIK:") and parca in k.mesaj


def test_gecmis_31_gun_once_uygun(acik):
    y = acik.analiz_et(biyolojik(gecmis_ilaclar=[gecmis("SENTENBREL 50 MG", 31)]), ilac_cozumleyici_toplu=Sayac())
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "UYGUN"


def test_hasta_kodundan_gelen_gecmis_de_cozulur(acik):
    kaynak = lambda kod: [GecmisIlac(ilac_adi="SENTENBREL 50 MG", kullanim_gun=60)]  # noqa: E731
    toplu = Sayac()
    y = acik.analiz_et(biyolojik(hasta_kodu="HASTA-9001"), gecmis_kaynagi=kaynak, ilac_cozumleyici_toplu=toplu)
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "UYARI"
    assert toplu.cagrilar == [["HUMIRA 40 MG", "SENTENBREL 50 MG"]]


def test_tekli_cozumleyici_de_diger_ilaclari_cozer(acik):
    cagrilar = []

    def tekli(ad):
        cagrilar.append(ad)
        return {"etken_madde": ESLEME[ad], "onay_bekliyor": True} if ad in ESLEME else None

    y = acik.analiz_et(girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG", "SENTEKSEN 10 MCG"]),
                       ilac_cozumleyici=tekli)
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "KESINTI_RISKI"
    assert cagrilar == ["GALVUS 50 MG", "SENTEKSEN 10 MCG"]  # tekrar eden ad bir kez


# ------------------------------------------------------------------ Çözülemeyen / hata
def test_cozulemeyen_diger_ad_sonucu_degistirmez(acik, kapali):
    gd = girdi(ilac_adi="Metformin 1000 mg", ayni_recetedeki_ilaclar=["BILINMEZ 5 MG"],
               gecmis_ilaclar=[gecmis("BASKA BILINMEZ", 3)])
    y = acik.analiz_et(gd, ilac_cozumleyici_toplu=Sayac())
    assert kartsiz(y) == kapali.analiz_et(gd).kural_sonuclari
    k = tek_kural(y, "ILAC_COZUMLEME")
    assert "0 ilaç adı etkin maddesine çözümlendi; 2 ilaç adı çözümlenemedi" in k.mesaj


def test_veritabani_hatasinda_sonuc_eski_ve_bilgi_notu(acik, kapali):
    def hatali(adlar):
        raise Ek4aHatasi("x")

    gd = girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"])
    y = acik.analiz_et(gd, ilac_cozumleyici_toplu=hatali)
    assert kartsiz(y) == kapali.analiz_et(gd).kural_sonuclari
    assert "veritabanına ulaşılamadı" in tek_kural(y, "ILAC_COZUMLEME").mesaj


def test_veritabani_yoksa_eski_bilgi_karti(acik, kapali):
    gd = girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"])
    y = acik.analiz_et(gd)
    assert kartsiz(y) == kapali.analiz_et(gd).kural_sonuclari
    assert "veritabanı yok" in tek_kural(y, "ILAC_COZUMLEME").mesaj


# ------------------------------------------------------------------ Özet not
def test_ozet_notta_diger_ilac_adi_yok(acik):
    diger = ["SENTEKSEN 10 MCG", "GALVUS MET 50/1000 MG", "BILINMEZ 5 MG"]
    y = acik.analiz_et(girdi(ayni_recetedeki_ilaclar=diger[:2], gecmis_ilaclar=[gecmis(diger[2], 1)]),
                       ilac_cozumleyici_toplu=Sayac(onayli={"GALVUS MET 50/1000 MG"}))
    kartlar = kurallar(y, "ILAC_COZUMLEME")
    assert len(kartlar) == 1  # ilaç başına ayrı kart yok
    mesaj = kartlar[0].mesaj
    assert all(ad.lower() not in mesaj.lower() for ad in diger)
    assert ("2 ilaç adı etkin maddesine çözümlendi (1 tanesi eczacı onayı bekliyor); "
            "1 ilaç adı çözümlenemedi.") in mesaj


def test_onayli_cozumlemede_onay_parantezi_yok(acik):
    y = acik.analiz_et(girdi(ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"]),
                       ilac_cozumleyici_toplu=Sayac(onayli=set(ESLEME)))
    assert "1 ilaç adı etkin maddesine çözümlendi; 0 ilaç adı çözümlenemedi." in tek_kural(y, "ILAC_COZUMLEME").mesaj


def test_diger_ilac_yoksa_not_eskisi_gibi(acik):
    y = acik.analiz_et(girdi(), ilac_cozumleyici_toplu=Sayac())
    assert "Diğer ilaçlar" not in tek_kural(y, "ILAC_COZUMLEME").mesaj


def test_ana_ilac_cozulmeyince_digerleri_yine_cozulur(acik):
    y = acik.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=["SENTEKSEN 10 MCG"]),
                       ilac_cozumleyici_toplu=Sayac())
    k = tek_kural(y, "ILAC_COZUMLEME")
    assert "bulunamadı ya da belirsiz" in k.mesaj and "1 ilaç adı etkin maddesine çözümlendi" in k.mesaj
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "KESINTI_RISKI"


# ------------------------------------------------------------------ Toplu sorgu
def test_motor_istek_basina_tek_toplu_cagri(acik):
    toplu = Sayac()
    diger = [f"SENTE{i:02d} 5 MG" for i in range(19)] + ["SENTE00 5 MG"]  # 20 öğe, biri tekrar
    acik.analiz_et(girdi(ayni_recetedeki_ilaclar=diger, gecmis_ilaclar=[gecmis("SENTE01 5 MG", 2)]),
                   ilac_cozumleyici_toplu=toplu)
    assert len(toplu.cagrilar) == 1
    assert toplu.cagrilar[0] == ["GALVUS 50 MG"] + [f"SENTE{i:02d} 5 MG" for i in range(19)]


@pytest.fixture
def depo(engine):
    ekle(engine, [
        ("9990000000601", "GALVUS 50 MG 28 TABLET", "E1", ["vildagliptin"], "capa", "bekliyor"),
        ("9990000000602", "SENTEKSEN 10 MCG 60 DOZ", "E2", ["eksenatid"], "grup", "onayli"),
        ("9990000000603", "SENTE_KACIS 5 MG", None, ["x"], "capa", "onayli"),
    ])
    return Ek4aDeposu(engine)


def _sorgu_sayaci(engine):
    sayac = []
    event.listen(engine, "before_cursor_execute", lambda *a, **k: sayac.append(1))
    return sayac


def test_depo_20_ilacta_tek_sorgu(depo, engine):
    sayac = _sorgu_sayaci(engine)
    adlar = ["GALVUS 50 MG"] + [f"SENTEBILINMEZ{i} 5 MG" for i in range(19)] + ["SENTEKSEN 10 MCG", "GALVUS 50 MG"]
    sonuc = depo.ilac_cozumle_toplu(adlar)
    assert len(sayac) == 1
    assert sonuc["GALVUS 50 MG"] == {"etken_madde": ["vildagliptin"], "onay_bekliyor": True}
    assert sonuc["SENTEKSEN 10 MCG"] == {"etken_madde": ["eksenatid"], "onay_bekliyor": False}
    assert sonuc["SENTEBILINMEZ0 5 MG"] is None and len(sonuc) == 21


def test_depo_toplu_bos_adlar_sorgu_atmaz(depo, engine):
    sayac = _sorgu_sayaci(engine)
    assert depo.ilac_cozumle_toplu(["  ", ""]) == {"  ": None, "": None}
    assert depo.ilac_cozumle_toplu([]) == {}
    assert sayac == []


def test_depo_toplu_like_kacis_ve_tekli_ayni_sonuc(depo):
    # '_' LIKE joker karakteri kaçırılır: SENTEXKACIS önekle eşleşmez
    assert depo.ilac_cozumle_toplu(["SENTEXKACIS 5 MG"])["SENTEXKACIS 5 MG"] is None
    assert depo.ilac_cozumle("SENTE_KACIS 5 MG") == {"etken_madde": ["x"], "onay_bekliyor": False}
    assert depo.ilac_cozumle("GALVUS 50 MG") == depo.ilac_cozumle_toplu(["GALVUS 50 MG"])["GALVUS 50 MG"]


def test_depo_hata_mesajinda_ilac_adi_yok():
    from db import veritabani_motoru

    e = veritabani_motoru("sqlite://")
    try:
        with pytest.raises(Ek4aHatasi) as hata:
            Ek4aDeposu(e).ilac_cozumle_toplu(["SENTEKSEN 10 MCG"])
        assert "SENTEKSEN" not in str(hata.value) and "senteksen" not in str(hata.value)
    finally:
        e.dispose()


def test_uc_nokta_diger_ilaclari_tek_sorguda_cozer(csv_yolu, tmp_path, depo, engine):
    motor = aktif_motor(csv_yolu, tmp_path)
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_ek4a_deposu] = lambda: depo
    sayac = _sorgu_sayaci(engine)
    istek = {"ilac_adi": "GALVUS 50 MG", "icd_kodu": "E11", "hekim_brans": "Endokrinoloji",
             "ayni_recetedeki_ilaclar": ["SENTEKSEN 10 MCG"],
             **{k: v.isoformat() for k, v in TARIHLER.items()}}
    try:
        with TestClient(main.app) as c:
            y = c.post("/api/v1/recete-analiz", json=istek)
    finally:
        main.app.dependency_overrides.clear()
    assert y.status_code == 200 and len(sayac) == 1
    kartlar = {k["kural_kodu"]: k for k in y.json()["kural_sonuclari"]}
    assert kartlar["BIRLIKTE_ODENMEZ"]["durum"] == "KESINTI_RISKI"
    assert "SENTEKSEN" not in kartlar["ILAC_COZUMLEME"]["mesaj"]


# ------------------------------------------------------------------ Önceki ilaç denetimi
def _onceki_ilac_motoru(csv_yolu, tmp_path, aktif):
    """Yalnızca test kopyası: GRUP_B için önceki ilaç şartı (GRUP_A, 90 gün) açılır (conftest'teki
    onceki_ilac fikstürüyle aynı sentetik ayar; gerçek sut_rules.json'da bu şart kapalı)."""
    def sut(s):
        s["ilac_cozumleme"].update(aktif=aktif)
        for grup in s["drug_groups"]:
            if grup["group_code"] == "GRUP_B_ROMATOLOJI":
                grup.update(previous_medication_required=True, previous_medication_group="GRUP_A_DIABET",
                            previous_medication_days=90)
    return kopya_motor(csv_yolu, tmp_path, sut=sut)


ONCEKI_ESLEME = {**ESLEME, "SENTEGLIP 50 MG": ["vildagliptin"]}  # uydurma marka, anahtar kelimede yok


def _onceki_girdi():
    return biyolojik(ilac_adi="Adalimumab 40 mg",
                     gecmis_ilaclar=[GecmisIlac(ilac_adi="SENTEGLIP 50 MG", kullanim_gun=120)])


def test_onceki_ilac_marka_adi_etkin_maddeyle_taninir(csv_yolu, tmp_path):
    motor = _onceki_ilac_motoru(csv_yolu, tmp_path, aktif=True)
    assert motor.ilac_grubu_bul("SENTEGLIP 50 MG") is None  # marka tek başına grupta değil
    y = motor.analiz_et(_onceki_girdi(), ilac_cozumleyici_toplu=Sayac(ONCEKI_ESLEME))
    k = tek_kural(y, "ONCEKI_ILAC")
    assert k.durum == "UYGUN" and "120 gün kullanım var (gereken 90)" in k.mesaj


def test_onceki_ilac_kapaliyken_eski_sonuc(csv_yolu, tmp_path):
    motor = _onceki_ilac_motoru(csv_yolu, tmp_path, aktif=False)
    toplu = Sayac(ONCEKI_ESLEME)
    y = motor.analiz_et(_onceki_girdi(), ilac_cozumleyici_toplu=toplu)
    assert y == motor.analiz_et(_onceki_girdi()) and toplu.cagrilar == []
    k = tek_kural(y, "ONCEKI_ILAC")
    assert k.durum == "KESINTI_RISKI" and "0 gün kullanım var" in k.mesaj


def test_onceki_ilac_cozulemeyen_marka_eski_sonuc(csv_yolu, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "k").mkdir()
    acik_m = _onceki_ilac_motoru(csv_yolu, tmp_path / "a", aktif=True)
    kapali_m = _onceki_ilac_motoru(csv_yolu, tmp_path / "k", aktif=False)
    y = acik_m.analiz_et(_onceki_girdi(), ilac_cozumleyici_toplu=Sayac())  # SENTEGLIP eşlemede yok
    assert tek_kural(y, "ONCEKI_ILAC") == tek_kural(kapali_m.analiz_et(_onceki_girdi()), "ONCEKI_ILAC")


# ------------------------------------------------------------------ 100 ad sınırı
def _govde(**k):
    veri = {"ilac_adi": "GALVUS 50 MG", "icd_kodu": "E11", "hekim_brans": "Endokrinoloji",
            **{a: v.isoformat() for a, v in TARIHLER.items()}}
    veri.update(k)
    return veri


def _analiz_istegi(csv_yolu, tmp_path, govde):
    motor = aktif_motor(csv_yolu, tmp_path)
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    try:
        with TestClient(main.app) as c:
            return c.post("/api/v1/recete-analiz", json=govde)
    finally:
        main.app.dependency_overrides.clear()


def test_gecmis_listesi_100_kayit_siniri_422_ad_yazmaz(csv_yolu, tmp_path):
    gecmis_101 = [{"ilac_adi": f"SENTEGIZLI{i} 5 MG", "kullanim_gun": 1} for i in range(101)]
    y = _analiz_istegi(csv_yolu, tmp_path, _govde(gecmis_ilaclar=gecmis_101))
    assert y.status_code == 422 and "SENTEGIZLI" not in y.text
    hata = y.json()["detail"][0]
    assert hata["loc"] == ["body", "gecmis_ilaclar"] and hata["type"] == "too_long"
    assert "input" not in hata and "ctx" not in hata


def test_benzersiz_ad_sayisi_100_ustu_422_ad_yazmaz(csv_yolu, tmp_path):
    govde = _govde(ayni_recetedeki_ilaclar=[f"SENTEGIZLI{i} 5 MG" for i in range(20)],
                   gecmis_ilaclar=[{"ilac_adi": f"SENTEGECMIS{i} 5 MG", "kullanim_gun": 1} for i in range(80)])
    y = _analiz_istegi(csv_yolu, tmp_path, govde)  # 1 + 20 + 80 = 101 farklı ad
    assert y.status_code == 422 and "SENTEGIZLI" not in y.text and "SENTEGECMIS" not in y.text
    assert "GALVUS" not in y.text
    hata = y.json()["detail"][0]
    assert hata["loc"] == ["body"] and "en fazla 100 farklı ilaç adı" in hata["msg"]
    assert set(hata) == {"type", "loc", "msg"}


def test_tam_100_ad_ve_tekrarlar_kabul_edilir():
    # 1 + 20 + 79 farklı = 100; tekrar eden geçmiş adları sayıya girmez
    gd = girdi(ayni_recetedeki_ilaclar=[f"SENTE{i} 5 MG" for i in range(20)],
               gecmis_ilaclar=[gecmis(f"SENTEG{i % 79} 5 MG") for i in range(100)])
    assert len(gd.gecmis_ilaclar) == 100


def test_diger_422_hatalari_eskisi_gibi(csv_yolu, tmp_path):
    y = _analiz_istegi(csv_yolu, tmp_path, _govde(gunluk_doz=-1))
    assert y.status_code == 422 and "input" in y.json()["detail"][0]  # varsayılan biçim korunur


def test_veritabanindan_gelen_gecmiste_100_ad_siniri(acik):
    kaynak = lambda kod: [GecmisIlac(ilac_adi=f"SENTEDB{i} 5 MG", kullanim_gun=1) for i in range(150)]  # noqa: E731
    toplu = Sayac()
    y = acik.analiz_et(biyolojik(hasta_kodu="HASTA-9002"), gecmis_kaynagi=kaynak, ilac_cozumleyici_toplu=toplu)
    assert len(toplu.cagrilar) == 1 and len(toplu.cagrilar[0]) == 100
    assert toplu.cagrilar[0][0] == "HUMIRA 40 MG"
    mesaj = tek_kural(y, "ILAC_COZUMLEME").mesaj
    assert "150 ilaç adı çözümlenemedi" in mesaj and "En fazla 100 farklı ad çözümlenir" in mesaj
    assert "SENTEDB" not in mesaj


# ------------------------------------------------------------------ Kısa ad önek şartı
@pytest.fixture
def kisa_depo(engine):
    ekle(engine, [
        ("9990000000701", "AB 5 MG 20 TABLET", None, ["sentetik-a"], "capa", "onayli"),
        ("9990000000702", "ABC 5 MG 20 TABLET", None, ["sentetik-b"], "capa", "onayli"),
        ("9990000000703", "XY", None, ["sentetik-c"], "capa", "onayli"),
        ("9990000000704", "XY 10 MG", None, ["sentetik-c"], "capa", "onayli"),
    ])
    return Ek4aDeposu(engine)


def test_kisa_adda_onek_eslesmesi_yapilmaz(kisa_depo):
    s = kisa_depo.ilac_cozumle_toplu(["AB 5 MG", "ABC 5 MG", "AB 5 MG 20 TABLET", "XY", "A"])
    assert s["AB 5 MG"] is None  # 2 harf: önekle eşleşmez, hata yok
    assert s["ABC 5 MG"] == {"etken_madde": ["sentetik-b"], "onay_bekliyor": False}  # 3 harf: önek
    assert s["AB 5 MG 20 TABLET"] == {"etken_madde": ["sentetik-a"], "onay_bekliyor": False}  # tam ad
    assert s["XY"] == {"etken_madde": ["sentetik-c"], "onay_bekliyor": False}  # tam ad (öneksiz)
    assert s["A"] is None
    assert kisa_depo.ilac_cozumle("AB 5 MG") is None


@pytest.mark.parametrize("onek, beklenen", [("ab 5 mg", False), ("abc 5 mg", True), ("a b c", True),
                                            ("xy", False), ("xyz", True), ("5 mg", False)])
def test_onek_kullanilir(onek, beklenen):
    from ek4a import onek_kullanilir
    assert onek_kullanilir(onek) is beklenen

"""ZODINASIL (zoledronik asit 5 mg/100 ml, SUT 4.2.17): ilaç bazlı giriş, KMY_SARTI ve KMY_TARIHI.
Kaynak: eczacı beyanı + SUT 4.2.17 metni, resmi sürümle doğrulanacak."""
import json
from datetime import date

import pytest

from rule_engine import SUT_4217_NOTU, SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, metformin_girdi, tek_kural

GERCEK_ILAC_YOLU = GERCEK_KURAL_YOLU.parent / "ilac_kurallari.json"
RAPOR = date(2026, 10, 1)
# Sekonder osteoporoz ve raporda kalça kırığı açıkça "Yok" (Belirtilmedi artık bilinmiyor sayılır)
YOK = {"sekonder_osteoporoz": False, "patolojik_kalca_kirigi_raporda": False}


def _z(motor, **ek):
    veri = dict(ilac_adi="Zodinasil 5 mg/100 ml", hekim_brans="Endokrinoloji",
                rapor_metni="Postmenopozal osteoporoz.", rapor_var=True,
                rapor_baslangic_tarihi=RAPOR, kmy_tarihi=date(2026, 9, 1))
    veri.update(ek)
    return motor.analiz_et(metformin_girdi(**veri))


def _kmy(motor, **ek):
    return tek_kural(_z(motor, **ek), "KMY_SARTI")


# ------------------------------------------------------------------ Giriş
def test_giris_alanlari(ilacli_motor):
    t = next(t for t in ilacli_motor.ilac_kurallari["ilaclar"] if t["ilac_kodu"] == "ZODINASIL")
    assert t["anahtar_kelimeler"] == ["zodinasil"]
    assert t["rapor_gerekli"] is True
    assert t["izinli_branslar_kimin"] == "rapor_duzenleyen"
    assert t["izinli_branslar"] == [
        "İç Hastalıkları", "Fiziksel Tıp ve Rehabilitasyon", "Ortopedi ve Travmatoloji",
        "Romatoloji", "Tıbbi Ekoloji ve Hidroklimatoloji", "Kadın Hastalıkları ve Doğum",
        "Endokrinoloji"]
    assert t["not"] == SUT_4217_NOTU
    assert "barkod" not in json.dumps(t, ensure_ascii=False).lower()
    k = t["kmy_sarti"]
    assert (k["kmy_aranmayan_yas"], k["yas_esigi"], k["kmy_gecerlilik_yil"]) == (75, 65, 2)
    assert (k["t_esik_patolojik_kirik"], k["t_esik_kiriksiz_yas_esigi_ve_uzeri"],
            k["t_esik_kiriksiz_yas_esigi_alti"], k["t_esik_sekonder_osteoporoz"]) == (-1.0, -2.5, -3.0, -1.0)
    # Beklenti değişti (motor Aşama 4): not artık KMY_SARTI kartına yazılan kaynak metni;
    # 'doğrulanacak' yerine SUT 4.2.17.A (4)c atfı ve onay etiketi aranır.
    assert "SUT 4.2.17.A (4)c" in k["t_esik_kiriksiz_yas_esigi_alti_not"]
    assert "eczacı onayı bekliyor" in k["t_esik_kiriksiz_yas_esigi_alti_not"]


def test_yalniz_zodinasil_kmy_sartli(ilacli_motor):
    # Başka bifosfonat eklenmedi; KMY şartı yalnızca bu girişte
    kmyli = [t["ilac_kodu"] for t in ilacli_motor.ilac_kurallari["ilaclar"] if t.get("kmy_sarti")]
    assert kmyli == ["ZODINASIL"]


@pytest.mark.parametrize("ad, eslesir", [
    ("Zodinasil 5 mg/100 ml", True), ("ZODINASIL", True), ("zodinasil inf. çözelti", True),
    ("Aclasta 5 mg/100 ml", False), ("Zoledronik asit 5 mg", False), ("Fosamax 70 mg", False),
])
def test_eslesme_yalniz_anahtar_kelime(ilacli_motor, ad, eslesir):
    bulunan = [t["ilac_kodu"] for t in ilacli_motor.ilac_tanimi_bul(ad)]
    assert bulunan == (["ZODINASIL"] if eslesir else [])


def test_baska_ilacta_kmy_karti_yok(ilacli_motor):
    yanit = ilacli_motor.analiz_et(metformin_girdi(ilac_adi="Glifor 1000 mg", hasta_yasi=70,
                                                   patolojik_kirik=False, t_skoru=-2.0))
    assert kurallar(yanit, "KMY_SARTI") == [] and kurallar(yanit, "KMY_TARIHI") == []


def test_kontrol_kapsami_tanimsiz_alanlar(ilacli_motor):
    # Beklenti değişti: ZODINASIL hiçbir gruba uymuyor; ayrı ILAC_TANIMSIZ kartı yerine aynı kapsam
    # uyarısı grup kurallarının tanımsız olduğunu da söylüyor (endswith yerine "in").
    yanit = _z(ilacli_motor, hasta_yasi=78)
    kapsam = tek_kural(yanit, "KONTROL_KAPSAMI")
    assert ("ZODINASIL için şu kontroller tanım eksikliğinden yapılamadı: ICD (izinli_icd_onekleri), "
            "doz (max_gunluk_tablet), kutu (kutu_secenekleri). Ayrıca SUT grup kuralları") in kapsam.mesaj
    assert "ZODINASIL için tanımsız" in kapsam.mesaj
    assert kurallar(yanit, "ILAC_TANIMSIZ") == []


def test_tek_uyari_karti(ilacli_motor):
    # Tanımlı kontroller uygun: genel UYARI'nın tek kaynağı kontrol kapsamı uyarısı
    yanit = _z(ilacli_motor, hasta_yasi=78, rapor_bitis_tarihi=date(2027, 9, 30))
    assert [s.kural_kodu for s in yanit.kural_sonuclari if s.durum != "UYGUN"] == ["KONTROL_KAPSAMI"]
    assert yanit.genel_durum == "UYARI"


def test_ilac_bazli_tanimi_olmayan_grupsuz_ilacta_davranis_ayni(ilacli_motor):
    yanit = ilacli_motor.analiz_et(metformin_girdi(ilac_adi="Parol 500 mg"))
    assert tek_kural(yanit, "ILAC_TANIMSIZ").durum == "UYARI"
    kapsam = tek_kural(yanit, "KONTROL_KAPSAMI")
    assert kapsam.mesaj == "İlaç bazlı tanım yok: ICD, branş, rapor, doz ve kutu kontrolleri yapılamadı."


# ------------------------------------------------------ Rapor ve branş
@pytest.mark.parametrize("rapor_var, beklenen", [(True, "UYGUN"), (False, "KESINTI_RISKI"), (None, "UYARI")])
def test_rapor_gerekli(ilacli_motor, rapor_var, beklenen):
    assert tek_kural(_z(ilacli_motor, rapor_var=rapor_var), "ILAC_RAPOR").durum == beklenen


@pytest.mark.parametrize("brans", ["Endokrinoloji", "İç Hastalıkları", "fiziksel tıp ve rehabilitasyon",
                                   "Ortopedi ve Travmatoloji", "Kadın Hastalıkları ve Doğum"])
def test_brans_rapor_duzenleyen_listede(ilacli_motor, brans):
    sonuc = tek_kural(_z(ilacli_motor, hekim_brans=brans), "ILAC_BRANS")
    assert sonuc.durum == "UYGUN"
    assert "raporu düzenleyen uzman" in sonuc.mesaj and "reçeteyi yazan hekim değil" in sonuc.mesaj
    assert SUT_4217_NOTU in sonuc.mesaj


@pytest.mark.parametrize("brans", ["Aile Hekimliği", "Kardiyoloji"])
def test_brans_listede_degilse_kesinti_degil_uyari(ilacli_motor, brans):
    # hekim_brans reçeteyi yazan hekimdir; raporu başka uzman düzenlemiş olabilir
    sonuc = tek_kural(_z(ilacli_motor, hekim_brans=brans), "ILAC_BRANS")
    assert sonuc.durum == "UYARI"
    assert "reçeteyi yazan hekim" in sonuc.mesaj


def test_diger_girislerde_brans_davranisi_degismedi(sahte_csv, tmp_path):
    # izinli_branslar_kimin verilmeyen girişte uyuşmazlık eskisi gibi KESINTI_RISKI
    yol = tmp_path / "ilac.json"
    yol.write_text(json.dumps({"ilaclar": [{
        "ilac_kodu": "T", "anahtar_kelimeler": ["testilac"], "izinli_branslar": ["Dahiliye"]}]}),
        encoding="utf-8")
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, ilac_yolu=yol)
    yanit = m.analiz_et(metformin_girdi(ilac_adi="Testilac", hekim_brans="Kardiyoloji"))
    assert tek_kural(yanit, "ILAC_BRANS").durum == "KESINTI_RISKI"


# ------------------------------------------------------------- KMY şartı
@pytest.mark.parametrize("ek, beklenen", [
    ({"hasta_yasi": 78}, "UYGUN"),                                             # 75+: T yok
    ({"hasta_yasi": 75}, "UYGUN"),
    ({"hasta_yasi": 70, "patolojik_kirik": False, "t_skoru": -2.6}, "UYGUN"),
    ({"hasta_yasi": 70, "patolojik_kirik": False, "t_skoru": -2.5}, "UYGUN"),  # sınır dahil (<=)
    # Beklenti değişti: KESINTI_RISKI satırlarına sekonder/kalça "Yok" (YOK) eklendi. Artık
    # "Belirtilmedi" bilinmiyor sayılıyor; ikisinden biri Var olsaydı sonuç değişebileceği için
    # bu alanlar boşken sonuç UYARI olurdu.
    ({"hasta_yasi": 70, "patolojik_kirik": False, "t_skoru": -2.0, **YOK}, "KESINTI_RISKI"),
    ({"hasta_yasi": 65, "patolojik_kirik": False, "t_skoru": -2.6}, "UYGUN"),  # 65 yaş ve üzeri
    ({"hasta_yasi": 60, "patolojik_kirik": False, "t_skoru": -3.2}, "UYGUN"),
    ({"hasta_yasi": 60, "patolojik_kirik": False, "t_skoru": -3.0}, "UYGUN"),
    ({"hasta_yasi": 60, "patolojik_kirik": False, "t_skoru": -2.8, **YOK}, "KESINTI_RISKI"),
    ({"hasta_yasi": 60, "patolojik_kirik": True, "t_skoru": -1.1}, "UYGUN"),   # patolojik kırık
    ({"hasta_yasi": 70, "patolojik_kirik": True, "t_skoru": -0.5, **YOK}, "KESINTI_RISKI"),
    ({"hasta_yasi": 60, "patolojik_kirik": False, "sekonder_osteoporoz": True, "t_skoru": -1.2}, "UYGUN"),
    ({"hasta_yasi": 60, "patolojik_kirik": False, "sekonder_osteoporoz": True, "t_skoru": -0.8,
      "patolojik_kalca_kirigi_raporda": False}, "KESINTI_RISKI"),
    ({"hasta_yasi": 60, "patolojik_kalca_kirigi_raporda": True}, "UYGUN"),    # kalça kırığı: KMY aranmaz
    ({}, "UYARI"),                                                            # bilgi yok
])
def test_kmy_sarti_senaryolari(ilacli_motor, ek, beklenen):
    sonuc = _kmy(ilacli_motor, **ek)
    assert sonuc.durum == beklenen
    assert SUT_4217_NOTU in sonuc.mesaj


def test_75_yas_uzeri_kmy_aranmaz_mesaji(ilacli_motor):
    yanit = _z(ilacli_motor, hasta_yasi=78)
    assert "KMY şartı aranmaz" in tek_kural(yanit, "KMY_SARTI").mesaj
    assert kurallar(yanit, "KMY_TARIHI") == []  # KMY aranmıyorsa tarih de aranmaz


def test_kalca_kirigi_kmy_aranmaz(ilacli_motor):
    yanit = _z(ilacli_motor, patolojik_kalca_kirigi_raporda=True, kmy_tarihi=None)
    assert "patolojik kalça kırığı" in tek_kural(yanit, "KMY_SARTI").mesaj
    assert kurallar(yanit, "KMY_TARIHI") == []


def test_65_alti_esik_dogrulanacak_notu(ilacli_motor):
    # Beklenti değişti: -2,8 KESINTI mesajı için sekonder/kalça "Yok" verilmeli (yoksa UYARI olur)
    # Beklenti değişti (motor Aşama 4): sabit "değeri doğrulanacak" metni yerine JSON'daki
    # t_esik_kiriksiz_yas_esigi_alti_not yazılır; not boşsa eski metin (test_motor_gelistirmeleri).
    for t in (-3.2, -2.8):
        mesaj = _kmy(ilacli_motor, hasta_yasi=60, patolojik_kirik=False, t_skoru=t, **YOK).mesaj
        assert "-3 değeri: SUT 4.2.17.A (4)c ile doğrulandı" in mesaj
        assert "-3 değeri doğrulanacak" not in mesaj


def test_bilgi_yok_mesaji(ilacli_motor):
    # Beklenti değişti: bilinmeyen kalça kırığı da sonucu değiştirebildiği için (Var -> KMY
    # aranmaz) listeye eklendi; sekonder osteoporoz T yokken sonucu değiştirmediği için listelenmez.
    mesaj = _kmy(ilacli_motor).mesaj
    assert ("KMY şartı kontrol edilemedi: eksik bilgi (yaş, kırık durumu, T skoru, "
            "raporda patolojik kalça kırığı)") in mesaj


# ------------------------------- Belirtilmedi = bilinmiyor (sekonder osteoporoz, kalça kırığı)
@pytest.mark.parametrize("ek, beklenen, eksik", [
    # yaş 70, T -1,5, kırık Yok: sekonder Var olsaydı uygun olurdu
    ({"hasta_yasi": 70, "t_skoru": -1.5, "patolojik_kirik": False, "patolojik_kalca_kirigi_raporda": False},
     "UYARI", "sekonder osteoporoz"),
    ({"hasta_yasi": 70, "t_skoru": -1.5, "patolojik_kirik": False, **YOK}, "KESINTI_RISKI", None),
    # yaş 70, T -2,6: sekonder ne olursa olsun uygun
    ({"hasta_yasi": 70, "t_skoru": -2.6, "patolojik_kirik": False}, "UYGUN", None),
    # Beklenti değişti (UYARI -> KESINTI_RISKI): yaş 60, T -2,8, kırık Yok, kalça Belirtilmedi.
    # Kalça kırığı patolojik kırığın bir türü sayıldığından kırık Yok iken kalça da Yok çıkarılır.
    ({"hasta_yasi": 60, "t_skoru": -2.8, "patolojik_kirik": False, "sekonder_osteoporoz": False},
     "KESINTI_RISKI", None),
    # Kırık da Belirtilmedi ise kalça kırığı bilinmiyor kalır ve sonucu değiştirebilir
    ({"hasta_yasi": 60, "t_skoru": -2.8, "sekonder_osteoporoz": False},
     "UYARI", "raporda patolojik kalça kırığı"),
    ({"hasta_yasi": 60, "t_skoru": -2.8, "patolojik_kirik": False, **YOK}, "KESINTI_RISKI", None),
    # yaş 60, T -3,2, ikisi de Belirtilmedi: her durumda uygun
    ({"hasta_yasi": 60, "t_skoru": -3.2, "patolojik_kirik": False}, "UYGUN", None),
])
def test_belirtilmedi_bilinmiyor_sayilir(ilacli_motor, ek, beklenen, eksik):
    sonuc = _kmy(ilacli_motor, **ek)
    assert sonuc.durum == beklenen
    if eksik:
        assert "KMY şartı kontrol edilemedi: eksik bilgi" in sonuc.mesaj and eksik in sonuc.mesaj


def test_ikisi_de_belirtilmediyse_kesinti_cikmaz(ilacli_motor):
    # Yaş 70, kırık Yok, T -1,5: sekonder Var olsaydı uygun -> UYARI.
    # Beklenti değişti: kalça kırığı artık eksik listesinde değil; kırık Yok olduğu için Yok
    # çıkarıldı (mesajda çıkarım notu var).
    sonuc = _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-1.5)
    assert sonuc.durum == "UYARI"
    assert "eksik bilgi (sekonder osteoporoz)" in sonuc.mesaj
    assert "kalça kırığı, patolojik kırık Yok olduğu için Yok sayıldı" in sonuc.mesaj


# ------------------- Çıkarım: kalça kırığı patolojik kırığın bir türü (doğrulanacak)
CIKARIM_KALCA_YOK = "kalça kırığı, patolojik kırık Yok olduğu için Yok sayıldı"
CIKARIM_KIRIK_VAR = "patolojik kırık, kalça kırığı Var olduğu için Var sayıldı"


def test_kirik_yok_kalca_yok_sayilir(ilacli_motor):
    sonuc = _kmy(ilacli_motor, hasta_yasi=60, t_skoru=-2.8, patolojik_kirik=False, sekonder_osteoporoz=False)
    assert sonuc.durum == "KESINTI_RISKI"
    assert CIKARIM_KALCA_YOK in sonuc.mesaj
    assert "kalça kırığı patolojik kırığın bir türü; doğrulanacak" in sonuc.mesaj


def test_kalca_var_kirik_var_sayilir(ilacli_motor):
    yanit = _z(ilacli_motor, hasta_yasi=60, t_skoru=-1.2, patolojik_kalca_kirigi_raporda=True)
    sonuc = tek_kural(yanit, "KMY_SARTI")
    assert sonuc.durum == "UYGUN"
    assert "KMY şartı aranmaz" in sonuc.mesaj and CIKARIM_KIRIK_VAR in sonuc.mesaj
    assert kurallar(yanit, "KMY_TARIHI") == []


@pytest.mark.parametrize("ek", [{"hasta_yasi": 60, "t_skoru": -1.2}, {}, {"hasta_yasi": 80}])
def test_kirik_yok_kalca_var_celiski_uyari(ilacli_motor, ek):
    # 422 değil: istek kabul edilir, KMY_SARTI'nda UYARI (yaş 80 olsa da çelişki önce bildirilir)
    yanit = _z(ilacli_motor, patolojik_kirik=False, patolojik_kalca_kirigi_raporda=True, **ek)
    sonuc = tek_kural(yanit, "KMY_SARTI")
    assert sonuc.durum == "UYARI"
    assert "bilgiler çelişiyor: patolojik kırık Yok ama kalça kırığı Var" in sonuc.mesaj
    assert SUT_4217_NOTU in sonuc.mesaj
    # KMY gerekebileceği için tarih kartı yine üretilir
    assert tek_kural(yanit, "KMY_TARIHI").durum == "UYGUN"


def test_celiski_api_422_vermez(ilacli_motor):
    from fastapi.testclient import TestClient
    import main
    main.app.dependency_overrides[main.get_motor] = lambda: ilacli_motor
    try:
        with TestClient(main.app) as istemci:
            yanit = istemci.post("/api/v1/recete-analiz", json={
                "ilac_adi": "Zodinasil 5 mg/100 ml", "icd_kodu": "E11.6", "hekim_brans": "Endokrinoloji",
                "patolojik_kirik": False, "patolojik_kalca_kirigi_raporda": True})
    finally:
        main.app.dependency_overrides.clear()
    assert yanit.status_code == 200
    durumlar = {k["kural_kodu"]: k["durum"] for k in yanit.json()["kural_sonuclari"]}
    assert durumlar["KMY_SARTI"] == "UYARI"


@pytest.mark.parametrize("ek", [
    {"patolojik_kirik": True, "patolojik_kalca_kirigi_raporda": None},   # kırık Var: kalça bilinemez
    {"patolojik_kirik": True, "patolojik_kalca_kirigi_raporda": False},
    {"patolojik_kirik": False, "patolojik_kalca_kirigi_raporda": False},  # zaten Yok: çıkarım yok
])
def test_cikarim_gerekmiyorsa_not_yok(ilacli_motor, ek):
    mesaj = _kmy(ilacli_motor, hasta_yasi=60, t_skoru=-3.5, **ek).mesaj
    assert "Çıkarım:" not in mesaj


def test_kirik_var_kalca_bilinmiyorsa_kalca_belirsiz_kalir(ilacli_motor):
    # Kırık Var ama kalça Belirtilmedi: kırık başka bir yerde olabilir, kalça çıkarılmaz.
    # T -0,5 kırık eşiğini (-1) sağlamıyor; kalça Var olsaydı KMY aranmazdı -> UYARI
    sonuc = _kmy(ilacli_motor, hasta_yasi=60, t_skoru=-0.5, patolojik_kirik=True, sekonder_osteoporoz=False)
    assert sonuc.durum == "UYARI" and "raporda patolojik kalça kırığı" in sonuc.mesaj


def test_sonucu_degistirmeyen_alan_listelenmez(ilacli_motor):
    # T yokken sekonder Var/Yok sonucu değiştirmez (iki durumda da T gerekir)
    mesaj = _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, patolojik_kalca_kirigi_raporda=False).mesaj
    assert "eksik bilgi (T skoru)" in mesaj


def test_uygun_mesajinda_en_siki_esik(ilacli_motor):
    # Sekonder bilinmiyor: uygunluk mesajı gevşek (-1) değil sıkı (-2,5) eşiği gösterir
    mesaj = _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.6).mesaj
    assert "gereken ≤ -2.5" in mesaj


@pytest.mark.parametrize("ek, beklenen", [
    ({"patolojik_kirik": False, "t_skoru": -2.0}, "UYARI"),       # yaş yok: 75+ olabilir
    ({"patolojik_kirik": False, "t_skoru": -3.5}, "UYGUN"),       # her yaşta şart sağlanır
    ({"hasta_yasi": 70, "t_skoru": -2.6}, "UYGUN"),               # kırık olsa da olmasa da yeter
    ({"hasta_yasi": 70, "t_skoru": -2.0}, "UYARI"),               # kırık varsa yeter, yoksa yetmez
    # Beklenti değişti: kalça kırığı "Yok" eklendi (bilinmiyorsa Var olabileceği için UYARI olurdu)
    ({"hasta_yasi": 70, "t_skoru": -0.5, "patolojik_kalca_kirigi_raporda": False}, "KESINTI_RISKI"),
    ({"hasta_yasi": 70, "patolojik_kirik": False}, "UYARI"),      # T yok
])
def test_kismi_bilgi(ilacli_motor, ek, beklenen):
    sonuc = _kmy(ilacli_motor, **ek)
    assert sonuc.durum == beklenen
    if beklenen == "UYARI":
        assert "eksik bilgi" in sonuc.mesaj


def test_t_skoru_rapor_metninden(ilacli_motor):
    sonuc = _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False,
                 rapor_metni="Lomber KMY: T skoru -2,6.")
    assert sonuc.durum == "UYGUN" and "rapor metninden" in sonuc.mesaj


def test_girilen_t_skoru_rapor_metnine_ustun(ilacli_motor):
    # Beklenti değişti: KESINTI için sekonder/kalça "Yok" verilmeli
    sonuc = _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.0,
                 rapor_metni="T skoru -2,6", **YOK)
    assert sonuc.durum == "KESINTI_RISKI" and "(girilen)" in sonuc.mesaj


def test_sekonder_belirtilmedi_artik_yok_sayilmaz(ilacli_motor):
    # Beklenti değişti (eski test: "boş ise beyan yok sayılır" -> KESINTI_RISKI). Artık
    # Belirtilmedi bilinmiyor: sekonder Var olsaydı -2,0 yeterdi, bu yüzden UYARI.
    assert _kmy(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.0,
                sekonder_osteoporoz=None, patolojik_kalca_kirigi_raporda=False).durum == "UYARI"


def test_kmy_kesinti_genel_durum(ilacli_motor):
    # Beklenti değişti: KESINTI için sekonder/kalça "Yok" verilmeli
    yanit = _z(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.0, **YOK)
    assert yanit.genel_durum == "KESINTI_RISKI"


# ------------------------------------------------------------ KMY tarihi
@pytest.mark.parametrize("kmy, beklenen", [
    (date(2023, 10, 1), "KESINTI_RISKI"),   # 3 yıl önce
    (date(2024, 9, 30), "KESINTI_RISKI"),   # 2 yıldan bir gün eski
    (date(2024, 10, 1), "UYGUN"),           # tam 2 yıl: dahil
    (date(2025, 10, 1), "UYGUN"),
    (RAPOR, "UYGUN"),                       # rapor günü
    (date(2026, 10, 2), "KESINTI_RISKI"),   # rapordan sonra
])
def test_kmy_tarihi(ilacli_motor, kmy, beklenen):
    sonuc = tek_kural(_z(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.6, kmy_tarihi=kmy),
                      "KMY_TARIHI")
    assert sonuc.durum == beklenen and SUT_4217_NOTU in sonuc.mesaj


def test_kmy_3_yil_once_mesaji(ilacli_motor):
    yanit = _z(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.6, kmy_tarihi=date(2023, 10, 1))
    sonuc = tek_kural(yanit, "KMY_TARIHI")
    assert "2 yıldan eski" in sonuc.mesaj and "2024-10-01" in sonuc.mesaj
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("ek, eksik", [
    ({"kmy_tarihi": None}, "KMY tarihi"),
    ({"rapor_baslangic_tarihi": None}, "rapor başlangıç tarihi"),
])
def test_kmy_tarihi_eksikse_uyari(ilacli_motor, ek, eksik):
    sonuc = tek_kural(_z(ilacli_motor, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.6, **ek), "KMY_TARIHI")
    assert sonuc.durum == "UYARI" and eksik in sonuc.mesaj


def test_rapor_suresi_kurali_degismedi(ilacli_motor):
    # Rapor süresi için ek kontrol yok: mevcut RAPOR_SURESI kuralı çalışır
    yanit = _z(ilacli_motor, hasta_yasi=78, rapor_bitis_tarihi=date(2028, 9, 30))
    assert len(kurallar(yanit, "RAPOR_SURESI")) == 1


# --------------------------------------------------------- Yükleyici
def _ilac_json(tmp_path, **alanlar):
    veri = json.loads(GERCEK_ILAC_YOLU.read_text(encoding="utf-8"))
    z = next(t for t in veri["ilaclar"] if t["ilac_kodu"] == "ZODINASIL")
    for anahtar, deger in alanlar.items():
        if anahtar.startswith("kmy__"):
            z["kmy_sarti"][anahtar[5:]] = deger
        else:
            z[anahtar] = deger
    yol = tmp_path / "ilac.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    return yol


@pytest.mark.parametrize("alanlar, eslesme", [
    ({"izinli_branslar_kimin": "hekim"}, "izinli_branslar_kimin"),
    ({"kmy_sarti": [75]}, "kmy_sarti"),
    ({"kmy__t_esik_patolojik_kirik": "-1"}, "t_esik_patolojik_kirik"),
    ({"kmy__t_esik_sekonder_osteoporoz": True}, "t_esik_sekonder_osteoporoz"),
    ({"kmy__kmy_aranmayan_yas": 0}, "kmy_aranmayan_yas"),
    ({"kmy__yas_esigi": 65.5}, "yas_esigi"),
    ({"kmy__kmy_gecerlilik_yil": None}, "kmy_gecerlilik_yil"),
])
def test_bozuk_giris_acilista_hata(sahte_csv, tmp_path, alanlar, eslesme):
    with pytest.raises(ValueError, match=eslesme):
        SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, ilac_yolu=_ilac_json(tmp_path, **alanlar))

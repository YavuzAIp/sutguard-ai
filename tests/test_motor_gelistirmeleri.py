"""Kural motoru geliştirmeleri (SUT 4.2, Adım 2 ve 3). Tüm yeni kurallar eczacı onayı bekliyor.
SENTETİK VERİ: hasta kodları HASTA-9xxx, ağ yok."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from rule_engine import SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU, PROJE_KLASORU
from tests.test_rule_engine import TARIHLER, kurallar, tek_kural
from schemas import ReceteGirdi

ILAC_YOLU = PROJE_KLASORU / "ilac_kurallari.json"
ICD_SATIRLARI = [
    ("E11", "Tip 2 diabetes mellitus"), ("E11.6", "Tip 2 DM, komplikasyonlu"),
    ("I10", "Esansiyel hipertansiyon"), ("I50.0", "Konjestif kalp yetmezliği"),
    ("N18.3", "Kronik böbrek hastalığı, evre 3"), ("E78", "Lipoprotein metabolizması bozuklukları"),
    ("M06.9", "Romatoid artrit"), ("M45", "Ankilozan spondilit"), ("L40.0", "Psoriasis vulgaris"),
    ("L40.5", "Artropatik psoriasis"), ("K50.0", "Crohn hastalığı"), ("K51.9", "Ülseratif kolit"),
    ("Z00.0", "Genel tıbbi muayene"), ("J45", "Astım"),
    ("L40.1", "Generalize püstüler psoriasis"), ("L40.2", "Akrodermatitis kontinua"),
    ("L40.3", "Palmoplantar püstülozis"), ("L40.4", "Guttat psoriasis"), ("L40.8", "Diğer psoriasis"),
]


@pytest.fixture
def csv_yolu(tmp_path) -> Path:
    yol = tmp_path / "icd_gelistirme.csv"
    yol.write_text("icd_code,description\n" + "".join(f'{k},"{a}"\n' for k, a in ICD_SATIRLARI),
                   encoding="utf-8")
    return yol


@pytest.fixture
def gm(csv_yolu) -> SutKuralMotoru:
    """Gerçek sut_rules.json + gerçek ilac_kurallari.json + geniş sahte ICD listesi."""
    return SutKuralMotoru(csv_yolu=csv_yolu, kural_yolu=GERCEK_KURAL_YOLU, ilac_yolu=ILAC_YOLU)


@pytest.fixture
def ilacsiz(csv_yolu, tmp_path) -> SutKuralMotoru:
    """İlaç bazlı kurallar KAPALI (dosya yok): eski davranış."""
    return SutKuralMotoru(csv_yolu=csv_yolu, kural_yolu=GERCEK_KURAL_YOLU,
                          ilac_yolu=tmp_path / "yok.json")


def kopya_motor(csv_yolu, tmp_path, sut=None, ilac=None) -> SutKuralMotoru:
    """Kural dosyalarının değiştirilmiş kopyasıyla motor (sut/ilac: veri üzerinde değişiklik)."""
    s = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    i = json.loads(ILAC_YOLU.read_text(encoding="utf-8"))
    if sut:
        sut(s)
    if ilac:
        ilac(i)
    (tmp_path / "s.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "i.json").write_text(json.dumps(i, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "resmi_tatiller.json").write_bytes((PROJE_KLASORU / "resmi_tatiller.json").read_bytes())
    return SutKuralMotoru(csv_yolu=csv_yolu, kural_yolu=tmp_path / "s.json", ilac_yolu=tmp_path / "i.json")


def girdi(**k) -> ReceteGirdi:
    veri = dict(ilac_adi="Dapagliflozin 10 mg", icd_kodu="E11", hekim_brans="Endokrinoloji",
                gunluk_doz=1, recete_gun_sayisi=30, **TARIHLER)
    veri.update(k)
    return ReceteGirdi(**veri)


def tanim(kod) -> dict:
    return next(t for t in json.loads(ILAC_YOLU.read_text(encoding="utf-8"))["ilaclar"] if t["ilac_kodu"] == kod)


# =================================================================== AŞAMA 1
def test_sglt2_e11_eski_davranis(gm):
    y = gm.analiz_et(girdi())
    k = tek_kural(y, "ILAC_TANI_UYUMU")
    assert k.durum == "UYGUN" and "istisna" not in k.mesaj
    assert kurallar(y, "ILAC_ISTISNA_RAPOR") == []


@pytest.mark.parametrize("ilac, icd, brans", [
    ("Dapagliflozin 10 mg", "I50.0", "Kardiyoloji"),
    ("Empagliflozin 10 mg", "I50.0", "Kardiyoloji"),
    ("Dapagliflozin 10 mg", "N18.3", "Nefroloji"),
    ("EMPAGLİFLOZİN 25 mg", "N18.3", "Nefroloji"),
])
def test_sglt2_istisna_raporlu_uygun(gm, ilac, icd, brans):
    y = gm.analiz_et(girdi(ilac_adi=ilac, icd_kodu=icd, hekim_brans=brans, rapor_var=True,
                           rapor_duzenleyen_brans=brans, hasta_kodu="HASTA-9001"), gecmis_kaynagi=lambda _: [])
    t = tek_kural(y, "ILAC_TANI_UYUMU")
    assert t.durum == "UYGUN" and "istisna" in t.mesaj and "SUT 4.2.74" in t.mesaj
    assert "eczacı onayı bekliyor" in t.mesaj
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYGUN"


@pytest.mark.parametrize("rapor_var, duzenleyen, beklenen", [
    (False, None, "KESINTI_RISKI"),
    (None, None, "UYARI"),
    (True, None, "UYARI"),          # rapor var ama düzenleyen branş bilinmiyor
    (True, "Nefroloji", "UYARI"),   # I50 için Kardiyoloji olmalı
    (True, "Kardiyoloji", "UYGUN"),
])
def test_sglt2_i50_rapor_ve_brans(gm, rapor_var, duzenleyen, beklenen):
    y = gm.analiz_et(girdi(icd_kodu="I50.0", rapor_var=rapor_var, rapor_duzenleyen_brans=duzenleyen))
    k = tek_kural(y, "ILAC_ISTISNA_RAPOR")
    assert k.durum == beklenen
    if beklenen == "KESINTI_RISKI":
        assert y.genel_durum == "KESINTI_RISKI"


def test_sglt2_n18_yanlis_rapor_bransi(gm):
    y = gm.analiz_et(girdi(icd_kodu="N18.3", rapor_var=True, rapor_duzenleyen_brans="Kardiyoloji"))
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYARI"


def test_istisna_ek_tani_ile(gm):
    y = gm.analiz_et(girdi(icd_kodu="I10", ek_tani_kodlari=["I50.0"], rapor_var=True,
                           rapor_duzenleyen_brans="Kardiyoloji"))
    assert "istisna (I50)" in tek_kural(y, "ILAC_TANI_UYUMU").mesaj
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYGUN"


def test_grup_tanisi_varsa_istisna_devreye_girmez(gm):
    y = gm.analiz_et(girdi(icd_kodu="E11", ek_tani_kodlari=["I50.0"]))
    assert "istisna" not in tek_kural(y, "ILAC_TANI_UYUMU").mesaj
    assert kurallar(y, "ILAC_ISTISNA_RAPOR") == []


def test_diger_ilac_ve_grup_degismez(gm):
    # Metformin (aynı grup) I50'de eskisi gibi tanı uyumsuz
    y = gm.analiz_et(girdi(ilac_adi="Metformin 1000 mg", icd_kodu="I50.0"))
    assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"
    assert gm.gruplar["GRUP_A_DIABET"]["allowed_icd_prefixes"] == ["E10", "E11", "E12", "E13", "E14"]


def test_ilac_kurallari_yoksa_eski_sonuc(ilacsiz):
    y = ilacsiz.analiz_et(girdi(icd_kodu="I50.0", rapor_var=True))
    assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"
    assert kurallar(y, "ILAC_ISTISNA_RAPOR") == []


def test_marka_adi_istisna_almaz(gm):
    # Marka adları ilac_kurallari.json'a eklenmedi: marka adıyla yazılan reçete tanımla eşleşmez
    y = gm.analiz_et(girdi(ilac_adi="Forxiga 10 mg", icd_kodu="I50.0", rapor_var=True))
    assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"


def test_gecersiz_icd_istisna_uretmez(gm):
    y = gm.analiz_et(girdi(icd_kodu="I50.9"))  # sahte listede yok
    assert tek_kural(y, "ICD_GECERLILIK").durum == "KESINTI_RISKI"
    assert kurallar(y, "ILAC_TANI_UYUMU") == [] and kurallar(y, "ILAC_ISTISNA_RAPOR") == []


def test_z00_kurali_etkilenmez(gm):
    y = gm.analiz_et(girdi(icd_kodu="Z00.0"))
    assert tek_kural(y, "RUTIN_KONTROL_TANISI").durum == "KESINTI_RISKI"
    assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"


def test_sglt2_tanimi_atifli_ve_marka_yok():
    t = tanim("SGLT2")
    assert t["anahtar_kelimeler"] == ["dapagliflozin", "empagliflozin"]
    assert t["grup_icd_istisnasi"] == ["I50", "N18"]
    assert t["istisna_rapor_branslari"] == {"I50": ["Kardiyoloji"], "N18": ["Nefroloji"]}
    assert "SUT 4.2.74, RG 8/4/2026-33218" in t["grup_icd_istisnasi_atif"]
    assert "onay" in t["not"].lower()


def test_istisna_brans_listesi_bicimi(csv_yolu, tmp_path):
    # istisna_rapor_branslari düz liste de olabilir (tüm istisna önekleri için)
    def degistir(i):
        tanim_ = next(t for t in i["ilaclar"] if t["ilac_kodu"] == "SGLT2")
        tanim_["istisna_rapor_branslari"] = ["Kardiyoloji", "Nefroloji"]
    m = kopya_motor(csv_yolu, tmp_path, ilac=degistir)
    y = m.analiz_et(girdi(icd_kodu="N18.3", rapor_var=True, rapor_duzenleyen_brans="Kardiyoloji"))
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYGUN"


def test_istisna_rapor_gerekli_degilse_kart_yok_ve_branssiz(csv_yolu, tmp_path):
    def degistir(i):
        t = next(t for t in i["ilaclar"] if t["ilac_kodu"] == "SGLT2")
        t["istisna_rapor_gerekli"] = False
    m = kopya_motor(csv_yolu, tmp_path, ilac=degistir)
    assert kurallar(m.analiz_et(girdi(icd_kodu="I50.0")), "ILAC_ISTISNA_RAPOR") == []

    def branssiz(i):
        t = next(t for t in i["ilaclar"] if t["ilac_kodu"] == "SGLT2")
        t.pop("istisna_rapor_branslari")
    m2 = kopya_motor(csv_yolu, tmp_path, ilac=branssiz)
    assert tek_kural(m2.analiz_et(girdi(icd_kodu="I50.0", rapor_var=True)), "ILAC_ISTISNA_RAPOR").durum == "UYGUN"


def test_grup_tani_listesi_bossa_istisna_yok(csv_yolu, tmp_path):
    def degistir(s):
        s["drug_groups"][0]["allowed_icd_prefixes"] = []
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    y = m.analiz_et(girdi(icd_kodu="I50.0"))
    assert "istisna" not in tek_kural(y, "ILAC_TANI_UYUMU").mesaj


@pytest.mark.parametrize("degisiklik, hata", [
    ({"grup_icd_istisnasi": "I50"}, "grup_icd_istisnasi"),
    ({"grup_icd_istisnasi": []}, "grup_icd_istisnasi"),
    ({"grup_icd_istisnasi_atif": ""}, "atfı"),
    ({"grup_icd_istisnasi_atif": None}, "atfı"),
    ({"istisna_rapor_gerekli": "evet"}, "istisna_rapor_gerekli"),
    ({"istisna_rapor_branslari": {"J45": ["X"]}}, "anahtarları"),
    ({"istisna_rapor_branslari": {"I50": []}}, "istisna_rapor_branslari"),
    ({"istisna_rapor_branslari": "Kardiyoloji"}, "istisna_rapor_branslari"),
    ({"grup_icd_istisnasi": None}, "yalnızca"),
])
def test_istisna_dogrulama(csv_yolu, tmp_path, degisiklik, hata):
    def degistir(i):
        next(t for t in i["ilaclar"] if t["ilac_kodu"] == "SGLT2").update(degisiklik)
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, ilac=degistir)


# =================================================================== AŞAMA 2
def b_girdi(**k):
    veri = dict(ilac_adi="Adalimumab 40 mg", icd_kodu="M06.9", hekim_brans="Romatoloji")
    veri.update(k)
    return girdi(**veri)


@pytest.mark.parametrize("icd, brans, beklenen", [
    ("M06.9", "Romatoloji", "UYGUN"),
    ("M06.9", "Fiziksel Tıp ve Rehabilitasyon", "UYGUN"),
    ("M45", "Fiziksel Tıp ve Rehabilitasyon", "UYGUN"),
    ("M06.9", "Kardiyoloji", "UYARI"),          # branş dışı: KESİNTİ değil UYARI
    ("L40.0", "Dermatoloji", "UYGUN"),
    ("L40.0", "Romatoloji", "UYARI"),
    # Beklenti değişti: L40.5 (psöriyatik artrit) için ayrı kayıt eklendi (SUT 4.2.1.C-1 (5), (6));
    # önceden ayrı kayıt olmadığı için L40'a düşüp UYARI veriyordu.
    ("L40.5", "Romatoloji", "UYGUN"),
    ("K50.0", "Gastroenteroloji", "UYGUN"),
    ("K51.9", "Genel Cerrahi", "UYGUN"),
    ("K50.0", "Dermatoloji", "UYARI"),
])
def test_grup_b_icd_brans_eslemesi(gm, icd, brans, beklenen):
    k = tek_kural(gm.analiz_et(b_girdi(icd_kodu=icd, hekim_brans=brans)), "HEKIM_BRANS")
    assert k.durum == beklenen
    assert "SUT 4.2.1.C-1" in k.mesaj and "eczacı onayı bekliyor" in k.mesaj


@pytest.mark.parametrize("rapor_var, beklenen", [(True, "UYGUN"), (False, "UYARI"), (None, "UYARI")])
@pytest.mark.parametrize("brans", ["İç Hastalıkları", "Dahiliye", "Çocuk Sağlığı ve Hastalıkları"])
def test_grup_b_rapora_dayali_branslar(gm, brans, rapor_var, beklenen):
    k = tek_kural(gm.analiz_et(b_girdi(hekim_brans=brans, rapor_var=rapor_var)), "HEKIM_BRANS")
    assert k.durum == beklenen and "raporuna dayanarak" in k.mesaj


def test_rapora_dayali_brans_kesinti_secenegi(csv_yolu, tmp_path):
    def degistir(s):
        s["drug_groups"][1]["icd_branslari"][0]["brans_disi_sonuc"] = "KESINTI_RISKI"
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    assert tek_kural(m.analiz_et(b_girdi(hekim_brans="Dahiliye", rapor_var=False)), "HEKIM_BRANS").durum == "KESINTI_RISKI"
    k = tek_kural(m.analiz_et(b_girdi(hekim_brans="Kardiyoloji")), "HEKIM_BRANS")
    assert k.durum == "KESINTI_RISKI" and k.onerilen_aksiyon.startswith("Yetkili branşlar")


def test_icd_branslari_tanimsizken_eski_sonuc(csv_yolu, tmp_path):
    def degistir(s):
        s["drug_groups"][1].pop("icd_branslari")
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    k = tek_kural(m.analiz_et(b_girdi(hekim_brans="Kardiyoloji")), "HEKIM_BRANS")
    assert (k.durum, k.mesaj) == ("KESINTI_RISKI", "'Kardiyoloji' branşı bu ilacı yazmaya yetkili değil.")
    assert tek_kural(m.analiz_et(b_girdi()), "HEKIM_BRANS").mesaj == "'Romatoloji' branşı bu ilaç için yetkili."


def test_en_uzun_onek_kazanir(csv_yolu, tmp_path):
    def degistir(s):
        s["drug_groups"][1]["icd_branslari"].append(
            {"icd_onekleri": ["L40.5"], "branslar": ["Romatoloji"], "atif": "SENTETIK TEST ATFI"})
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    assert tek_kural(m.analiz_et(b_girdi(icd_kodu="L40.5")), "HEKIM_BRANS").durum == "UYGUN"
    assert tek_kural(m.analiz_et(b_girdi(icd_kodu="L40.0")), "HEKIM_BRANS").durum == "UYARI"


@pytest.mark.parametrize("brans, rapor_var, duzenleyen, beklenen", [
    ("Romatoloji", None, None, "UYGUN"),
    ("Kardiyoloji", True, "Romatoloji", "UYGUN"),
    ("Kardiyoloji", True, None, "UYARI"),
    ("Kardiyoloji", True, "Dermatoloji", "UYARI"),
    ("Kardiyoloji", False, None, "KESINTI_RISKI"),
    ("Kardiyoloji", None, None, "UYARI"),
])
def test_grup_duzeyi_brans_veya_rapor(csv_yolu, tmp_path, brans, rapor_var, duzenleyen, beklenen):
    def degistir(s):
        g = s["drug_groups"][1]
        g.pop("icd_branslari")
        g.update(brans_veya_rapor=True, brans_atif="SENTETIK TEST ATFI",
                 rapor_duzenleyen_branslari=["Romatoloji"])
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    y = m.analiz_et(b_girdi(hekim_brans=brans, rapor_var=rapor_var, rapor_duzenleyen_brans=duzenleyen))
    k = tek_kural(y, "HEKIM_BRANS")
    assert k.durum == beklenen and "SENTETIK TEST ATFI" in k.mesaj


def test_grup_duzeyi_brans_veya_rapor_icd_kaydiyla_ve_rapor_listesiz(csv_yolu, tmp_path):
    def degistir(s):
        s["drug_groups"][1].update(brans_veya_rapor=True, brans_atif="GRUP ATFI")
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    k = tek_kural(m.analiz_et(b_girdi(hekim_brans="Kardiyoloji", rapor_var=True)), "HEKIM_BRANS")
    assert k.durum == "UYGUN" and "SUT 4.2.1.C-1" in k.mesaj  # kaydın atfı kullanılır


@pytest.mark.parametrize("ilac", ["Sitagliptin 100 mg", "Vildagliptin 50 mg", "Saksagliptin 5 mg",
                                  "Linagliptin 5 mg", "Alogliptin 25 mg", "Dapagliflozin 10 mg",
                                  "Empagliflozin 25 mg", "İnsülin glargin 100 IU/ml", "Pioglitazon 30 mg"])
@pytest.mark.parametrize("brans, rapor_var, duzenleyen, beklenen", [
    ("Endokrinoloji", None, None, "UYGUN"),
    ("İç Hastalıkları", None, None, "UYGUN"),
    ("Dahiliye", None, None, "UYGUN"),
    ("Aile Hekimliği", False, None, "KESINTI_RISKI"),
    ("Aile Hekimliği", None, None, "UYARI"),
    ("Aile Hekimliği", True, "Endokrinoloji", "UYGUN"),
    ("Aile Hekimliği", True, None, "UYARI"),
    ("Aile Hekimliği", True, "Genel Cerrahi", "UYARI"),
])
def test_ilac_duzeyi_brans_veya_rapor(gm, ilac, brans, rapor_var, duzenleyen, beklenen):
    y = gm.analiz_et(girdi(ilac_adi=ilac, hekim_brans=brans, rapor_var=rapor_var,
                           rapor_duzenleyen_brans=duzenleyen))
    k = tek_kural(y, "ILAC_BRANS")
    assert k.durum == beklenen
    assert "SUT 4.2.38" in k.mesaj and "eczacı onayı bekliyor" in k.mesaj


@pytest.mark.parametrize("ilac, brans, beklenen", [
    ("İnsülin glargin 100 IU/ml", "Kardiyoloji", "UYGUN"),
    ("Pioglitazon 30 mg", "Çocuk Sağlığı ve Hastalıkları", "UYGUN"),
    ("Sitagliptin 100 mg", "Kardiyoloji", "KESINTI_RISKI"),          # DPP-4 listesinde kardiyoloji yok
    ("Dapagliflozin 10 mg", "Çocuk Sağlığı ve Hastalıkları", "KESINTI_RISKI"),
])
def test_ek_branslar_yalnizca_insulin_ve_pioglitazonda(gm, ilac, brans, beklenen):
    assert tek_kural(gm.analiz_et(girdi(ilac_adi=ilac, hekim_brans=brans, rapor_var=False)), "ILAC_BRANS").durum == beklenen


def test_aile_hekimligi_hicbir_listede_yok():
    for kod in ("DPP4", "SGLT2", "ANALOG_INSULIN_GLARGIN", "PIOGLITAZON"):
        t = tanim(kod)
        assert t["brans_veya_rapor"] is True and "SUT 4.2.38" in t["brans_atif"]
        assert not any("aile" in b.lower() for b in t["izinli_branslar"] + t["rapor_duzenleyen_branslari"])


def test_sglt2_istisna_taninda_ilac_brans_karti_yok(gm):
    y = gm.analiz_et(girdi(icd_kodu="I50.0", hekim_brans="Aile Hekimliği", rapor_var=True,
                           rapor_duzenleyen_brans="Kardiyoloji"))
    assert kurallar(y, "ILAC_BRANS") == []
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYGUN"


def test_sglt2_e11_tani_uyumu_degismez_brans_eklendi(gm):
    y = gm.analiz_et(girdi(hekim_brans="Aile Hekimliği", rapor_var=False))
    assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "UYGUN"
    assert tek_kural(y, "ILAC_BRANS").durum == "KESINTI_RISKI"


def test_metformin_degismez(gm):
    k = tek_kural(gm.analiz_et(girdi(ilac_adi="Metformin 1000 mg", hekim_brans="Aile Hekimliği")), "ILAC_BRANS")
    assert k.durum == "UYGUN" and "tüm hekimlerce" in k.mesaj


@pytest.mark.parametrize("degisiklik, hata", [
    ({"icd_branslari": {}}, "boş olmayan liste"),
    ({"icd_branslari": []}, "boş olmayan liste"),
    ({"icd_branslari": ["x"]}, "nesne olmalı"),
    ({"icd_branslari": [{"icd_onekleri": ["M05"], "branslar": ["R"], "atif": "A", "yeni": 1}]}, "bilinmeyen alan"),
    ({"icd_branslari": [{"icd_onekleri": ["M05"], "atif": "A"}]}, "branslar"),
    ({"icd_branslari": [{"icd_onekleri": [], "branslar": ["R"], "atif": "A"}]}, "icd_onekleri"),
    ({"icd_branslari": [{"icd_onekleri": ["M05"], "branslar": ["R"], "atif": "A", "rapor_ile_branslar": []}]},
     "rapor_ile_branslar"),
    ({"icd_branslari": [{"icd_onekleri": ["M05"], "branslar": ["R"], "atif": " "}]}, "atif"),
    ({"icd_branslari": [{"icd_onekleri": ["M05"], "branslar": ["R"], "atif": "A", "brans_disi_sonuc": "X"}]},
     "brans_disi_sonuc"),
    ({"brans_veya_rapor": "evet"}, "brans_veya_rapor"),
    ({"brans_veya_rapor": True}, "brans_atif"),
    ({"rapor_duzenleyen_branslari": "Romatoloji"}, "rapor_duzenleyen_branslari"),
])
def test_grup_brans_dogrulama(csv_yolu, tmp_path, degisiklik, hata):
    def degistir(s):
        s["drug_groups"][1].update(degisiklik)
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, sut=degistir)


@pytest.mark.parametrize("degisiklik, hata", [
    ({"izinli_branslar": "TUM_HEKIMLER"}, "reçeteyi yazan"),
    ({"izinli_branslar_kimin": "rapor_duzenleyen"}, "reçeteyi yazan"),
    ({"brans_atif": None}, "brans_atif"),
    ({"rapor_duzenleyen_branslari": []}, "rapor_duzenleyen_branslari"),
])
def test_ilac_brans_veya_rapor_dogrulama(csv_yolu, tmp_path, degisiklik, hata):
    def degistir(i):
        next(t for t in i["ilaclar"] if t["ilac_kodu"] == "DPP4").update(degisiklik)
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, ilac=degistir)

# =================================================================== AŞAMA 3
def s_girdi(**k):
    veri = dict(ilac_adi="Atorvastatin 40 mg", icd_kodu="E78", hekim_brans="Aile Hekimliği", rapor_var=True)
    veri.update(k)
    return girdi(**veri)


@pytest.mark.parametrize("ilac, eslesir", [
    ("Rosuvastatin 19 mg", False), ("Rosuvastatin 20 mg", True), ("Rosuvastatin 40 mg", True),
    ("Rosuvastatin 10 mg", False), ("Rosuvastatin 19,9 mg", False),
    ("Atorvastatin 39 mg", False), ("Atorvastatin 40 mg", True), ("Atorvastatin 80 mg", True),
    ("Atorvastatin 20 mg", False), ("Simvastatin 40 mg", True), ("Simvastatin 39 mg", False),
    ("Pravastatin 40 mg", True), ("Pravastatin 20 mg", False),
    ("Atorvastatin", False),                 # mg yok
    ("Atorvastatin 40 mg / 80 mg", False),   # birden fazla farklı mg: eşleşmez
])
def test_guc_mg_en_az_sinirlari(gm, ilac, eslesir):
    kodlar = [t["ilac_kodu"] for t in gm.ilac_tanimi_bul(ilac)]
    assert bool(kodlar) == eslesir, kodlar
    assert len(kodlar) <= 1


def test_alt_dozlar_eskisi_gibi(gm, ilacsiz):
    for ilac in ("Atorvastatin 20 mg", "Rosuvastatin 10 mg"):
        y = gm.analiz_et(s_girdi(ilac_adi=ilac))
        assert kurallar(y, "ILAC_BRANS") == [] and kurallar(y, "ILAC_BAZLI_TANIM") == []
        assert tek_kural(y, "KONTROL_KAPSAMI").mesaj.startswith("İlaç bazlı tanım yok")


@pytest.mark.parametrize("duzenleyen, hekim, beklenen", [
    ("Kardiyoloji", "Aile Hekimliği", "UYGUN"),
    ("Kalp ve Damar Cerrahisi", "Aile Hekimliği", "UYGUN"),
    ("Nöroloji", "Aile Hekimliği", "UYGUN"),
    ("Geriatri", "Aile Hekimliği", "UYGUN"),
    ("Aile Hekimliği", "Aile Hekimliği", "UYARI"),   # devam raporu durumu kodlanmadı: UYARI
    ("Genel Cerrahi", "Kardiyoloji", "UYARI"),
    (None, "Kardiyoloji", "UYGUN"),                  # girilmediyse eski yol: hekim_brans
    (None, "Aile Hekimliği", "UYARI"),
])
def test_yuksek_doz_statin_rapor_duzenleyen_brans(gm, duzenleyen, hekim, beklenen):
    y = gm.analiz_et(s_girdi(rapor_duzenleyen_brans=duzenleyen, hekim_brans=hekim))
    k = tek_kural(y, "ILAC_BRANS")
    assert k.durum == beklenen and "SUT 4.2.28.A-1 (4), RG 25/3/2025-32852" in k.mesaj
    assert tek_kural(y, "RAPOR_GEREKLI").durum == "UYGUN"  # raporun varlığı grupta


def test_yuksek_doz_statin_rapor_yoksa_grup_kesintisi(gm):
    y = gm.analiz_et(s_girdi(ilac_adi="Rosuvastatin 20 mg", rapor_var=False, rapor_duzenleyen_brans="Kardiyoloji"))
    assert tek_kural(y, "RAPOR_GEREKLI").durum == "KESINTI_RISKI"


def test_statin_kayitlari_ve_eklenmeyenler():
    r, d = tanim("STATIN_ROSUVASTATIN_YUKSEK_DOZ"), tanim("STATIN_YUKSEK_DOZ_40")
    assert (r["guc_mg_en_az"], d["guc_mg_en_az"]) == (20, 40)
    assert r["izinli_branslar_kimin"] == d["izinli_branslar_kimin"] == "rapor_duzenleyen"
    assert "aile hekimliği" in d["izinli_branslar_not"].lower() and "24 ay" in d["izinli_branslar_not"]
    tum = json.dumps(json.loads(ILAC_YOLU.read_text(encoding="utf-8"))["ilaclar"], ensure_ascii=False).lower()
    for yok in ("fluvastatin", "ezetimib", "fenofibrat", "gemfibrozil"):
        assert f'"{yok}"' not in tum


def test_zodinasil_rapor_duzenleyen_brans(gm):
    from tests.test_zodinasil import RAPOR
    temel = dict(ilac_adi="Zodinasil 5 mg/100 ml", icd_kodu="E11", hekim_brans="Aile Hekimliği",
                 rapor_var=True, rapor_baslangic_tarihi=RAPOR)
    assert tek_kural(gm.analiz_et(girdi(**temel)), "ILAC_BRANS").durum == "UYARI"  # eski yol
    assert tek_kural(gm.analiz_et(girdi(**temel, rapor_duzenleyen_brans="Endokrinoloji")), "ILAC_BRANS").durum == "UYGUN"


@pytest.mark.parametrize("degisiklik, hata", [
    ({"guc_mg_en_az": 0}, "guc_mg_en_az"),
    ({"guc_mg_en_az": "40"}, "guc_mg_en_az"),
    ({"guc_mg_en_az": True}, "guc_mg_en_az"),
    ({"guc_mg": 40}, "birlikte kullanılamaz"),
])
def test_guc_mg_en_az_dogrulama(csv_yolu, tmp_path, degisiklik, hata):
    def degistir(i):
        next(t for t in i["ilaclar"] if t["ilac_kodu"] == "STATIN_YUKSEK_DOZ_40").update(degisiklik)
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, ilac=degistir)


def test_guc_mg_tam_esitlik_degismedi(gm):
    assert [t["ilac_kodu"] for t in gm.ilac_tanimi_bul("Metformin 1000 mg")] == ["METFORMIN_1000"]
    assert gm.ilac_tanimi_bul("Metformin 1001 mg") == []

# =================================================================== AŞAMA 4
def _zodinasil_notu(deger):
    def degistir(i):
        k = next(t for t in i["ilaclar"] if t["ilac_kodu"] == "ZODINASIL")["kmy_sarti"]
        if deger is None:
            k.pop("t_esik_kiriksiz_yas_esigi_alti_not")
        else:
            k["t_esik_kiriksiz_yas_esigi_alti_not"] = deger
    return degistir


def test_zodinasil_esik_notu_jsondan(gm):
    from tests.test_zodinasil import YOK, _kmy
    k = _kmy(gm, hasta_yasi=60, patolojik_kirik=False, t_skoru=-3.2, **YOK)
    assert k.durum == "UYGUN"
    assert "65 yaş altı; -3 değeri: SUT 4.2.17.A (4)c ile doğrulandı" in k.mesaj
    assert "değeri doğrulanacak" not in k.mesaj


@pytest.mark.parametrize("deger", [None, "", "   "])
def test_zodinasil_esik_notu_bossa_eski_metin(csv_yolu, tmp_path, deger):
    from tests.test_zodinasil import YOK, _kmy
    m = kopya_motor(csv_yolu, tmp_path, ilac=_zodinasil_notu(deger))
    k = _kmy(m, hasta_yasi=60, patolojik_kirik=False, t_skoru=-3.2, **YOK)
    assert "kırık yok, 65 yaş altı; -3 değeri doğrulanacak" in k.mesaj


def test_zodinasil_ozel_not_karta_yazilir(csv_yolu, tmp_path):
    from tests.test_zodinasil import YOK, _kmy
    m = kopya_motor(csv_yolu, tmp_path, ilac=_zodinasil_notu("SENTETIK KAYNAK NOTU"))
    k = _kmy(m, hasta_yasi=60, patolojik_kirik=False, t_skoru=-2.8, **YOK)
    assert k.durum == "KESINTI_RISKI" and "-3 değeri: SENTETIK KAYNAK NOTU" in k.mesaj


def test_zodinasil_diger_esikler_degismez(gm):
    from tests.test_zodinasil import YOK, _kmy
    k = _kmy(gm, hasta_yasi=70, patolojik_kirik=False, t_skoru=-2.6, **YOK)
    assert "kırık yok, 65 yaş ve üzeri" in k.mesaj and "SUT 4.2.17.A (4)c ile" not in k.mesaj

# =================================================================== AŞAMA 5
from schemas import GecmisIlac  # noqa: E402
from tests.conftest import SABIT_BUGUN  # noqa: E402


def gi(ad, gun_once=None):
    t = None if gun_once is None else SABIT_BUGUN - timedelta(days=gun_once)
    return GecmisIlac(ilac_adi=ad, kullanim_gun=30, son_kullanim_tarihi=t)


def bo(y):
    return kurallar(y, "BIRLIKTE_ODENMEZ")


@pytest.mark.parametrize("ilac, diger", [
    ("Sitagliptin 100 mg", "Eksenatid 10 mcg"),
    ("Vildagliptin 50 mg", "Liksisenatid 20 mcg"),
    ("Eksenatid 10 mcg", "Saksagliptin 5 mg"),        # ters yön
    ("Alogliptin 25 mg", "Eksenatid 2 mg"),
])
def test_dpp4_glp1_ayni_recete_kesinti(gm, ilac, diger):
    k = tek_kural(gm.analiz_et(girdi(ilac_adi=ilac, ayni_recetedeki_ilaclar=[diger])), "BIRLIKTE_ODENMEZ")
    assert k.durum == "KESINTI_RISKI"
    assert "DPP4_GLP1" in k.mesaj and "SUT 4.2.38 (4), (5)ç, (7)" in k.mesaj and "eczacı onayı bekliyor" in k.mesaj


@pytest.mark.parametrize("diger", ["Liraglutid 6 mg/ml", "Semaglutid 1 mg", "Dulaglutid 1,5 mg"])
def test_eklenmeyen_glp1_ler_eslesmez(gm, diger):
    k = tek_kural(gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=[diger])),
                  "BIRLIKTE_ODENMEZ")
    assert k.durum == "UYGUN"


@pytest.mark.parametrize("gun_once, beklenen", [(0, "UYARI"), (30, "UYARI"), (31, None), (None, "UYARI")])
def test_gecmis_30_gun_yalniz_uyari(gm, gun_once, beklenen):
    y = gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", gecmis_ilaclar=[gi("Eksenatid 10 mcg", gun_once)]))
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    if beklenen is None:
        assert k.durum == "UYGUN"
    else:
        assert k.durum == beklenen and "birlikte kullanım olabilir, doğrulayın" in k.mesaj
        assert "30 günlük pencere" in k.mesaj
        if gun_once is None:
            assert "tarih bilinmiyor" in k.mesaj
        else:
            assert "son 30 gün içinde" in k.mesaj


def test_gecmis_referansi_recete_tarihi_yoksa_bugun(gm):
    y = gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", recete_tarihi=None,
                           gecmis_ilaclar=[gi("Eksenatid 10 mcg", 10)]))
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "UYARI"


def test_ayni_recete_gecmisten_once_gelir(gm):
    y = gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=["Eksenatid 10 mcg"],
                           gecmis_ilaclar=[gi("Liksisenatid 20 mcg", 5)]))
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "KESINTI_RISKI"


def test_tarihli_ve_tarihsiz_gecmis_birlikte(gm):
    y = gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg",
                           gecmis_ilaclar=[gi("Eksenatid 10 mcg", 3), gi("Liksisenatid 20 mcg")]))
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == "UYARI" and "son 30 gün içinde" in k.mesaj and "tarih bilinmiyor" in k.mesaj


@pytest.mark.parametrize("ilac, diger, beklenen", [
    ("Adalimumab 40 mg", "Etanersept 50 mg", "KESINTI_RISKI"),
    ("Adalimumab 40 mg", "Etanercept 50 mg", "KESINTI_RISKI"),   # yazım eşi
    ("Infliximab 100 mg", "Golimumab 50 mg", "KESINTI_RISKI"),
    ("Certolizumab 200 mg", "Infliksimab 100 mg", "KESINTI_RISKI"),
    ("Adalimumab 40 mg", "Adalimumab 40 mg/0,4 ml", "UYGUN"),     # aynı etkin madde: farklı biyolojik değil
    ("Adalimumab 40 mg", "Adalimumab 40 mg", "UYGUN"),           # aynı ilaç tekrar
    ("Etanersept 50 mg", "Metotreksat 10 mg", "UYGUN"),
])
def test_iki_biyolojik(gm, ilac, diger, beklenen):
    y = gm.analiz_et(b_girdi(ilac_adi=ilac, ayni_recetedeki_ilaclar=[diger]))
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == beklenen and "IKI_BIYOLOJIK" in k.mesaj and "SUT 4.2.1.C (3)" in k.mesaj


@pytest.mark.parametrize("diger, beklenen", [
    ("Sitagliptin 100 mg", "KESINTI_RISKI"),
    ("Dapagliflozin 10 mg", "KESINTI_RISKI"),
    ("Empagliflozin 10 mg", "KESINTI_RISKI"),
    ("Eksenatid 10 mcg", "KESINTI_RISKI"),
    ("Metformin 1000 mg", "UYGUN"),
])
def test_empagliflozin_linagliptin_kombine(gm, diger, beklenen):
    y = gm.analiz_et(girdi(ilac_adi="Empagliflozin/Linagliptin 25/5 mg", ayni_recetedeki_ilaclar=[diger]))
    kartlar = {k.mesaj.split(":")[0]: k.durum for k in bo(y)}
    if beklenen == "UYGUN":
        assert kartlar == {"DPP4_GLP1, EMPAGLIFLOZIN_LINAGLIPTIN_KOMBINE": "UYGUN"}
    else:
        assert kartlar["EMPAGLIFLOZIN_LINAGLIPTIN_KOMBINE"] == beklenen


def test_kombine_ters_yon_ve_tek_madde_kombine_sayilmaz(gm):
    y = gm.analiz_et(girdi(ilac_adi="Dapagliflozin 10 mg", ayni_recetedeki_ilaclar=["Empagliflozin/Linagliptin 25/5 mg"]))
    assert {k.mesaj.split(":")[0]: k.durum for k in bo(y)} == {"EMPAGLIFLOZIN_LINAGLIPTIN_KOMBINE": "KESINTI_RISKI"}
    # Tek etkin madde (yalnız linagliptin + dapagliflozin) kombine kaydını tetiklemez: tek UYGUN kartı
    y = gm.analiz_et(girdi(ilac_adi="Linagliptin 5 mg", ayni_recetedeki_ilaclar=["Dapagliflozin 10 mg"]))
    k = tek_kural(y, "BIRLIKTE_ODENMEZ")
    assert k.durum == "UYGUN" and k.mesaj.startswith("DPP4_GLP1, EMPAGLIFLOZIN_LINAGLIPTIN_KOMBINE:")
    assert "eczacı onayı bekliyor" in k.mesaj


def test_bilgi_yoksa_kart_yok_ve_eslesmeyen_ilacta_kart_yok(gm):
    assert bo(gm.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg"))) == []
    assert bo(gm.analiz_et(girdi(ilac_adi="Metformin 1000 mg", ayni_recetedeki_ilaclar=["Eksenatid 10 mcg"]))) == []


def test_bos_satirlar_atilir(gm):
    girdi_ = girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=["   ", "Eksenatid 10 mcg"])
    assert tek_kural(gm.analiz_et(girdi_), "BIRLIKTE_ODENMEZ").durum == "KESINTI_RISKI"


def test_bolum_tanimsizken_eski_sonuc(csv_yolu, tmp_path, gm):
    m = kopya_motor(csv_yolu, tmp_path, sut=lambda s: s.pop("birlikte_odenmez"))
    g = girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=["Eksenatid 10 mcg"],
              gecmis_ilaclar=[gi("Liksisenatid 20 mcg", 1)])
    eski, yeni = m.analiz_et(g), gm.analiz_et(g)
    assert bo(eski) == []
    assert ([s for s in yeni.kural_sonuclari if s.kural_kodu != "BIRLIKTE_ODENMEZ"] == eski.kural_sonuclari)


def test_kayit_sonucu_uyari_olabilir(csv_yolu, tmp_path):
    def degistir(s):
        s["birlikte_odenmez"]["kayitlar"][0]["sonuc"] = "UYARI"
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    y = m.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", ayni_recetedeki_ilaclar=["Eksenatid 10 mcg"]))
    assert tek_kural(y, "BIRLIKTE_ODENMEZ").durum == "UYARI"


def test_gecmis_gun_ayarlanabilir(csv_yolu, tmp_path):
    def degistir(s):
        s["birlikte_odenmez"]["gecmis_gun"] = 7
    m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
    assert tek_kural(m.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", gecmis_ilaclar=[gi("Eksenatid", 8)])),
                     "BIRLIKTE_ODENMEZ").durum == "UYGUN"
    k = tek_kural(m.analiz_et(girdi(ilac_adi="Sitagliptin 100 mg", gecmis_ilaclar=[gi("Eksenatid", 7)])),
                  "BIRLIKTE_ODENMEZ")
    assert k.durum == "UYARI" and "son 7 gün" in k.mesaj


def test_veri_icerigi():
    b = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))["birlikte_odenmez"]
    assert b["gecmis_gun"] == 30 and "onay" in b["gecmis_gun_onay_notu"]
    assert [k["id"] for k in b["kayitlar"]] == ["DPP4_GLP1", "EMPAGLIFLOZIN_LINAGLIPTIN_KOMBINE", "IKI_BIYOLOJIK"]
    metin = json.dumps(b["kayitlar"], ensure_ascii=False).lower()
    for yok in ("liraglutid", "semaglutid", "dulaglutid"):
        assert yok not in metin
    for k in b["kayitlar"]:
        assert k["atif"].startswith("SUT ") and "eczacı onayı bekliyor" in k["onay_notu"]


def test_sema_sinirlari():
    from pydantic import ValidationError
    temel = dict(ilac_adi="Sitagliptin", icd_kodu="E11", hekim_brans="Endokrinoloji")
    ReceteGirdi(**temel, ayni_recetedeki_ilaclar=["x" * 120] * 20)
    for kotu in (["x" * 121], ["ab"] * 21, ["a"]):
        with pytest.raises(ValidationError):
            ReceteGirdi(**temel, ayni_recetedeki_ilaclar=kotu)
    assert ReceteGirdi(**temel).ayni_recetedeki_ilaclar == []
    assert GecmisIlac(ilac_adi="Eksenatid", kullanim_gun=1).son_kullanim_tarihi is None


def _kayit(**k):
    v = {"id": "X", "taraf_a": ["a"], "taraf_b": ["b"], "atif": "SENTETIK", "sonuc": "UYARI", "onay_notu": "onay"}
    v.update(k)
    return v


@pytest.mark.parametrize("bolum, hata", [
    ([], "nesne olmalı"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit()], "yeni": 1}, "bilinmeyen alan"),
    ({"gecmis_gun": 0, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit()]}, "gecmis_gun"),
    ({"gecmis_gun": True, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit()]}, "gecmis_gun"),
    ({"gecmis_gun": 30, "kayitlar": [_kayit()]}, "gecmis_gun_onay_notu"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": []}, "kayitlar"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": ["x"]}, "nesne olmalı"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(yeni=1)]}, "bilinmeyen alan"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(atif="")]}, "'atif' gerekli"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(id=None)]}, "'id' gerekli"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(onay_notu=" ")]}, "'onay_notu' gerekli"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(), _kayit()]}, "tekrar"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(taraf_a=[])]}, "'taraf_a' boş olamaz"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(taraf_b=None)]}, "'taraf_b' boş olamaz"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(taraf_a=["a|"])]}, "'taraf_a' boş olamaz"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(taraf_b=["a+ "])]}, "'taraf_b' boş olamaz"),
    ({"gecmis_gun": 30, "gecmis_gun_onay_notu": "n", "kayitlar": [_kayit(sonuc="KESİNTİ")]}, "'sonuc'"),
])
def test_bolum_dogrulama(csv_yolu, tmp_path, bolum, hata):
    def degistir(s):
        s["birlikte_odenmez"] = bolum
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, sut=degistir)


def test_bos_bolum_kontrolu_calistirmaz(csv_yolu, tmp_path):
    # Bölüm var ama boş nesne: doğrulamada gecmis_gun hatası verir (sessizce yok sayılmaz)
    with pytest.raises(ValueError, match="gecmis_gun"):
        kopya_motor(csv_yolu, tmp_path, sut=lambda s: s.update(birlikte_odenmez={}))

# ============================================ L40.5 kaydı ve GRUP_A DPP-4 anahtar kelimeleri
@pytest.mark.parametrize("brans, beklenen", [
    ("Romatoloji", "UYGUN"),
    ("Fiziksel Tıp ve Rehabilitasyon", "UYGUN"),
    ("Dermatoloji", "UYARI"),     # L40.5 kaydı L40'a üstün gelir: Dermatoloji artık listede değil
    ("Kardiyoloji", "UYARI"),
])
@pytest.mark.parametrize("icd", ["L40.5", "L405"])
def test_l40_5_psoriyatik_artrit(gm, icd, brans, beklenen):
    k = tek_kural(gm.analiz_et(b_girdi(icd_kodu=icd, hekim_brans=brans)), "HEKIM_BRANS")
    assert k.durum == beklenen
    assert "SUT 4.2.1.C-1 (5), (6)" in k.mesaj and "eczacı onayı bekliyor" in k.mesaj


@pytest.mark.parametrize("icd", ["L40.0", "L40.1", "L40.2", "L40.3", "L40.4", "L40.8"])
def test_diger_l40_kodlari_dermatolojide(gm, icd):
    assert tek_kural(gm.analiz_et(b_girdi(icd_kodu=icd, hekim_brans="Dermatoloji")), "HEKIM_BRANS").durum == "UYGUN"
    k = tek_kural(gm.analiz_et(b_girdi(icd_kodu=icd, hekim_brans="Romatoloji")), "HEKIM_BRANS")
    assert k.durum == "UYARI" and "SUT 4.2.1.C-1 (6), (9), (10), (11)" in k.mesaj


def test_l40_5_kayit_sirasindan_bagimsiz(csv_yolu, tmp_path):
    # En uzun önek seçilir: L40.5 kaydı listede L40'tan önce de sonra da olsa sonuç aynı
    for sira in (lambda l: l, lambda l: list(reversed(l))):
        def degistir(s, sira=sira):
            g = s["drug_groups"][1]
            g["icd_branslari"] = sira(g["icd_branslari"])
        m = kopya_motor(csv_yolu, tmp_path, sut=degistir)
        assert tek_kural(m.analiz_et(b_girdi(icd_kodu="L40.5", hekim_brans="Romatoloji")), "HEKIM_BRANS").durum == "UYGUN"
        assert tek_kural(m.analiz_et(b_girdi(icd_kodu="L40.0", hekim_brans="Dermatoloji")), "HEKIM_BRANS").durum == "UYGUN"


def test_l40_5_kaydi_icerigi():
    g = next(g for g in json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))["drug_groups"]
             if g["group_code"] == "GRUP_B_ROMATOLOJI")
    kayit = next(k for k in g["icd_branslari"] if k["icd_onekleri"] == ["L40.5"])
    assert kayit["branslar"] == ["Romatoloji", "Fiziksel Tıp ve Rehabilitasyon"]
    assert kayit["atif"].startswith("SUT 4.2.1.C-1 (5), (6)") and "onayı bekliyor" in kayit["not"].lower()
    assert next(k for k in g["icd_branslari"] if k["icd_onekleri"] == ["L40"])["branslar"] == ["Dermatoloji"]


@pytest.mark.parametrize("ilac", ["Saksagliptin 5 mg", "Saksagliptin 2,5 mg", "Alogliptin 25 mg", "Alogliptin 12,5 mg"])
def test_saksagliptin_alogliptin_grup_a(gm, ilacsiz, ilac):
    for m in (gm, ilacsiz):
        assert m.ilac_grubu_bul(ilac) == "GRUP_A_DIABET"
        y = m.analiz_et(girdi(ilac_adi=ilac))
        assert kurallar(y, "ILAC_TANIMSIZ") == []
        assert tek_kural(y, "ILAC_TANI_UYUMU").durum == "UYGUN"
        assert tek_kural(m.analiz_et(girdi(ilac_adi=ilac, icd_kodu="I10")), "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"


def test_saksagliptin_alogliptin_doz_kisiti_kodlanmadi(gm):
    # 2,5 mg / 12,5 mg kısıtı yalnızca not: farklı güçler aynı kartları üretir
    for a, b in (("Saksagliptin 5 mg", "Saksagliptin 2,5 mg"), ("Alogliptin 25 mg", "Alogliptin 12,5 mg")):
        durum = lambda ad: [(s.kural_kodu, s.durum) for s in gm.analiz_et(girdi(ilac_adi=ad)).kural_sonuclari]
        assert durum(a) == durum(b)
    g = next(g for g in json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))["drug_groups"]
             if g["group_code"] == "GRUP_A_DIABET")
    assert {"saksagliptin", "alogliptin"} <= set(g["drug_keywords"])
    assert "SUT 4.2.38 (4)" in g["drug_keywords_not"] and "2,5 mg" in g["drug_keywords_not"]
    assert "12,5 mg" in g["drug_keywords_not"] and "kodlanmadı" in g["drug_keywords_not"]
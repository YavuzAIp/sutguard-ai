"""İlaç bazlı kurallar (ilac_kurallari.json): yükleyici, eşleştirme ve kontroller."""
import json
import logging

import pytest

from rule_engine import ECZACI_BEYANI, SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, metformin_girdi, tek_kural

GERCEK_ILAC_YOLU = GERCEK_KURAL_YOLU.parent / "ilac_kurallari.json"


def _ilac_dosyasi(tmp_path, ilaclar, yasakli=None, ad="ilac.json"):
    yol = tmp_path / ad
    yol.write_text(json.dumps({"yasakli_icd_onekleri": yasakli or [], "ilaclar": ilaclar},
                              ensure_ascii=False), encoding="utf-8")
    return yol


def _tanim(**alanlar):
    t = {"ilac_kodu": "TEST_1000", "anahtar_kelimeler": ["testilac"], "guc_mg": 1000,
         "max_gunluk_tablet": None, "kutu_secenekleri": None, "izinli_icd_onekleri": None,
         "izinli_branslar": None, "rapor_gerekli": None}
    t.update(alanlar)
    return t


def _motor(sahte_csv, yol):
    return SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, ilac_yolu=yol)


def _analiz(motor, **ek):
    return motor.analiz_et(metformin_girdi(**ek))


# ---------------------------------------------------------------- Dosya ve yükleyici
def test_gercek_dosya_yalnizca_verilen_uc_giris(ilacli_motor):
    veri = ilacli_motor.ilac_kurallari
    assert veri["yasakli_icd_onekleri"] == []
    tanimlar = {t["ilac_kodu"]: t for t in veri["ilaclar"]}
    assert set(tanimlar) == {"METFORMIN_1000", "METFORMIN_500", "NEXIUM_40"}
    assert (tanimlar["METFORMIN_1000"]["guc_mg"], tanimlar["METFORMIN_1000"]["max_gunluk_tablet"]) == (1000, 3)
    assert (tanimlar["METFORMIN_500"]["guc_mg"], tanimlar["METFORMIN_500"]["max_gunluk_tablet"]) == (500, 4)
    assert tanimlar["NEXIUM_40"]["kutu_secenekleri"] == [14, 28]
    assert {"glifor", "diaformin"} <= set(tanimlar["METFORMIN_1000"]["anahtar_kelimeler"])
    assert "matofin" in tanimlar["METFORMIN_500"]["anahtar_kelimeler"]
    for t in tanimlar.values():
        assert t["not"] == ECZACI_BEYANI
        # Verilmeyen değerler uydurulmadı: ICD ve rapor alanları tanımsız (null)
        assert t["izinli_icd_onekleri"] is None
        assert t["rapor_gerekli"] is None
    # Branş: metforminler "TUM_HEKIMLER" (SUT 4.2.38, doğrulanacak), Nexium hâlâ tanımsız
    assert tanimlar["METFORMIN_1000"]["izinli_branslar"] == "TUM_HEKIMLER"
    assert tanimlar["METFORMIN_500"]["izinli_branslar"] == "TUM_HEKIMLER"
    assert tanimlar["NEXIUM_40"]["izinli_branslar"] is None
    assert tanimlar["NEXIUM_40"]["max_gunluk_tablet"] is None
    assert tanimlar["METFORMIN_1000"]["kutu_secenekleri"] is None


def test_dosya_yoksa_ilac_bazli_kurallar_kapali(sahte_csv, tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="rule_engine"):
        m = _motor(sahte_csv, tmp_path / "yok.json")
    assert m.ilac_kurallari is None
    assert "ilaç bazlı kurallar devre dışı" in caplog.text
    assert m.ilac_tanimi_bul("Glifor 1000 mg") == []
    yanit = _analiz(m, ilac_adi="Glifor 1000 mg")
    assert not [s for s in yanit.kural_sonuclari
                if s.kural_kodu in ("ILAC_BAZLI_TANIM", "MAX_GUNLUK_DOZ", "KUTU_ADEDI", "YASAKLI_ICD")]


@pytest.mark.parametrize("veri", [
    [], {"ilaclar": {}}, {"ilaclar": [{"anahtar_kelimeler": ["x"]}]},
    {"ilaclar": [_tanim(), _tanim()]},                                  # aynı ilac_kodu iki kez
    {"ilaclar": [_tanim(anahtar_kelimeler=[])]},
    {"ilaclar": [_tanim(guc_mg=0)]}, {"ilaclar": [_tanim(max_gunluk_tablet="3")]},
    {"ilaclar": [_tanim(max_gunluk_tablet=True)]},
    {"ilaclar": [_tanim(kutu_secenekleri=[])]}, {"ilaclar": [_tanim(kutu_secenekleri=[14, 0])]},
    {"ilaclar": [_tanim(kutu_secenekleri=[14.5])]}, {"ilaclar": [_tanim(izinli_icd_onekleri="E11")]},
    {"ilaclar": [_tanim(izinli_branslar=[""])]}, {"ilaclar": [_tanim(rapor_gerekli="evet")]},
    {"ilaclar": [], "yasakli_icd_onekleri": "Z00"}, {"ilaclar": [], "yasakli_icd_onekleri": [""]},
])
def test_bozuk_dosya_acilista_hata(sahte_csv, tmp_path, veri):
    yol = tmp_path / "bozuk.json"
    yol.write_text(json.dumps(veri), encoding="utf-8")
    with pytest.raises(ValueError):
        _motor(sahte_csv, yol)


# --------------------------------------------------------------------- Eşleştirme
@pytest.mark.parametrize("ilac_adi, beklenen", [
    ("Glifor 1000 mg film tablet", "METFORMIN_1000"),
    ("DIAFORMIN 1000 MG", "METFORMIN_1000"),
    ("Metformin 1000mg", "METFORMIN_1000"),
    ("Matofin 500 mg", "METFORMIN_500"),
    ("Metformin HCl 500 mg tablet", "METFORMIN_500"),
    ("Nexium 40 mg 28 tablet", "NEXIUM_40"),
    ("Glifor 850 mg", None),           # tanımlı olmayan güç
    ("Glifor", None),                  # güç yazılmamış: hangi tanım olduğu bilinemez
    ("Nexium 20 mg", None),
    ("Janumet 50 mg/1000 mg", None),   # anahtar kelime yok
    ("Glifor 500 mg / 1000 mg", None),  # birden fazla farklı güç
])
def test_ilac_tanimi_eslesmesi(ilacli_motor, ilac_adi, beklenen):
    bulunan = [t["ilac_kodu"] for t in ilacli_motor.ilac_tanimi_bul(ilac_adi)]
    assert bulunan == ([beklenen] if beklenen else [])


def test_birden_fazla_tanim_eslesirse_uyari(sahte_csv, tmp_path):
    yol = _ilac_dosyasi(tmp_path, [_tanim(ilac_kodu="A"), _tanim(ilac_kodu="B")])
    sonuc = tek_kural(_analiz(_motor(sahte_csv, yol), ilac_adi="Testilac 1000 mg"), "ILAC_BAZLI_TANIM")
    assert sonuc.durum == "UYARI" and "A, B" in sonuc.mesaj


# ------------------------------------------------ GRUP_A_DIABET marka adları (eczacı beyanı)
@pytest.mark.parametrize("ilac_adi", [
    "Forxiga 10 mg film tablet", "JARDIANCE 25 mg", "Galvus 50 mg", "Galvus Met 50/1000 mg",
    "Janumet 50 mg/1000 mg", "Diamicron MR 60 mg", "Glifor 850 mg", "Matofin 850 mg",
])
def test_marka_adlari_antidiyabetik_grubunda(ilacli_motor, ilac_adi):
    assert ilacli_motor.ilac_grubu_bul(ilac_adi) == "GRUP_A_DIABET"
    # İlaç bazlı tanımları yok (metformin tanımlarına eklenmedi; Glifor/Matofin 850 mg
    # tanımlı güç değil): grup kuralları çalışır + "ilaç bazlı tanım yok" UYARI
    assert ilacli_motor.ilac_tanimi_bul(ilac_adi) == []
    assert tek_kural(_analiz(ilacli_motor, ilac_adi=ilac_adi), "ILAC_BAZLI_TANIM").durum == "UYARI"


@pytest.mark.parametrize("ilac_adi, tanim", [("Glifor 1000 mg", "METFORMIN_1000"),
                                             ("Diaformin 1000 mg", "METFORMIN_1000"),
                                             ("Matofin 500 mg", "METFORMIN_500")])
def test_metformin_markalari_hem_grupta_hem_ilac_tanimda(ilacli_motor, ilac_adi, tanim):
    assert ilacli_motor.ilac_grubu_bul(ilac_adi) == "GRUP_A_DIABET"
    assert [t["ilac_kodu"] for t in ilacli_motor.ilac_tanimi_bul(ilac_adi)] == [tanim]


def test_marka_adlari_kaynak_notu(ilacli_motor):
    grup = ilacli_motor.gruplar["GRUP_A_DIABET"]
    for marka in ("forxiga", "jardiance", "galvus", "janumet", "diamicron", "glifor", "matofin", "diaformin"):
        assert marka in grup["drug_keywords"]
    assert "eczacı beyanı / doğrulanmadı" in grup["drug_keywords_not"]


# --------------------------------------------------------- Tanımsız ilaç: grup devam
def test_tanimsiz_ilac_grup_kurallari_devam_eder_ve_uyari(ilacli_motor):
    yanit = _analiz(ilacli_motor, ilac_adi="Metformin 850 mg film tablet")
    sonuc = tek_kural(yanit, "ILAC_BAZLI_TANIM")
    assert sonuc.durum == "UYARI" and sonuc.mesaj.startswith("İlaç bazlı tanım yok")
    # Grup kuralları (GRUP_A_DIABET) yine çalışıyor
    assert yanit.ilac_grubu == "GRUP_A_DIABET"
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"
    assert tek_kural(yanit, "LAB_HBA1C").durum == "UYGUN"
    assert kurallar(yanit, "MAX_GUNLUK_DOZ") == []
    assert yanit.genel_durum == "UYARI"


def test_grupsuz_ve_ilac_bazli_tanimsiz_ilac(ilacli_motor):
    yanit = _analiz(ilacli_motor, ilac_adi="Parol 500 mg")
    assert tek_kural(yanit, "ILAC_TANIMSIZ").durum == "UYARI"
    assert tek_kural(yanit, "ILAC_BAZLI_TANIM").durum == "UYARI"


def test_tanimli_ilac_bilgi_satiri(ilacli_motor):
    sonuc = tek_kural(_analiz(ilacli_motor, ilac_adi="Glifor 1000 mg"), "ILAC_BAZLI_TANIM")
    assert sonuc.durum == "UYGUN" and "METFORMIN_1000" in sonuc.mesaj and ECZACI_BEYANI in sonuc.mesaj


# ------------------------------------------------------------ Maksimum günlük doz
@pytest.mark.parametrize("ilac_adi, ek, beklenen", [
    ("Glifor 1000 mg", {"doz_semasi": "3*1", "gunluk_doz": None}, "UYGUN"),         # sınır: 3
    ("Glifor 1000 mg", {"doz_semasi": "4*1", "gunluk_doz": None}, "KESINTI_RISKI"),
    ("Glifor 1000 mg", {"doz_semasi": "3*1000 mg", "gunluk_doz": None}, "UYGUN"),
    ("Glifor 1000 mg", {"doz_semasi": "2*2000 mg", "gunluk_doz": None}, "KESINTI_RISKI"),  # 4 tablet
    ("Diaformin 1000 mg", {"doz_semasi": None, "gunluk_doz": 4}, "KESINTI_RISKI"),  # gunluk_doz yedek
    ("Diaformin 1000 mg", {"doz_semasi": None, "gunluk_doz": 2}, "UYGUN"),
    ("Matofin 500 mg", {"doz_semasi": "4*1", "gunluk_doz": None}, "UYGUN"),         # sınır: 4
    ("Matofin 500 mg", {"doz_semasi": "5*1", "gunluk_doz": None}, "KESINTI_RISKI"),
    ("Matofin 500 mg", {"doz_semasi": "2*1000 mg", "gunluk_doz": None}, "UYGUN"),   # 4 tablet
    ("Glifor 1000 mg", {"doz_semasi": None, "gunluk_doz": None}, "UYARI"),          # doz bilinmiyor
    ("Glifor 1000 mg", {"doz_semasi": "sabah", "gunluk_doz": None}, "UYARI"),       # çevrilemedi
    ("Nexium 40 mg", {"doz_semasi": "1*1", "gunluk_doz": None}, "UYARI"),           # sınır tanımsız
])
def test_ilac_bazli_max_gunluk_doz(ilacli_motor, ilac_adi, ek, beklenen):
    sonuc = tek_kural(_analiz(ilacli_motor, ilac_adi=ilac_adi, **ek), "MAX_GUNLUK_DOZ")
    assert sonuc.durum == beklenen
    if beklenen != "UYARI":
        assert ECZACI_BEYANI in sonuc.mesaj


def test_doz_asimi_genel_kesinti(ilacli_motor):
    yanit = _analiz(ilacli_motor, ilac_adi="Glifor 1000 mg", doz_semasi="4*1", gunluk_doz=None)
    assert yanit.genel_durum == "KESINTI_RISKI"


# -------------------------------------------------------------------- Kutu adedi
@pytest.mark.parametrize("kutu, beklenen", [(14, "UYGUN"), (28, "UYGUN"), (30, "KESINTI_RISKI"),
                                            (7, "KESINTI_RISKI"), (None, "UYARI")])
def test_nexium_kutu_adedi(ilacli_motor, kutu, beklenen):
    sonuc = tek_kural(_analiz(ilacli_motor, ilac_adi="Nexium 40 mg", kutu_adedi=kutu), "KUTU_ADEDI")
    assert sonuc.durum == beklenen
    assert "14, 28" in sonuc.mesaj and ECZACI_BEYANI in sonuc.mesaj


def test_kutu_secenegi_tanimsiz_uyari(ilacli_motor):
    sonuc = tek_kural(_analiz(ilacli_motor, ilac_adi="Glifor 1000 mg", kutu_adedi=30), "KUTU_ADEDI")
    assert sonuc.durum == "UYARI" and "'kutu_secenekleri' tanımlı değil" in sonuc.mesaj


# ------------------------------------------- Tanımsız ICD/branş/rapor alanları (gerçek)
# Glifor için izinli_branslar artık "TUM_HEKIMLER" (bu yüzden ILAC_BRANS listeden çıktı,
# aşağıda ayrı test var); boş branş alanı örneği olarak Nexium kullanılıyor.
@pytest.mark.parametrize("ilac, kural, alan", [("Glifor 1000 mg", "ILAC_ICD", "izinli_icd_onekleri"),
                                               ("Nexium 40 mg", "ILAC_BRANS", "izinli_branslar"),
                                               ("Glifor 1000 mg", "ILAC_RAPOR", "rapor_gerekli")])
def test_gercek_tanimlarda_bos_alanlar_uyari(ilacli_motor, ilac, kural, alan):
    sonuc = tek_kural(_analiz(ilacli_motor, ilac_adi=ilac), kural)
    assert sonuc.durum == "UYARI" and f"'{alan}' tanımlı değil" in sonuc.mesaj


@pytest.mark.parametrize("ilac_adi", ["Glifor 1000 mg", "Metformin 1000 mg", "Matofin 500 mg"])
@pytest.mark.parametrize("brans", ["Aile Hekimliği", "Kardiyoloji", "Dahiliye"])
def test_metformin_tum_hekimler(ilacli_motor, ilac_adi, brans):
    yanit = _analiz(ilacli_motor, ilac_adi=ilac_adi, hekim_brans=brans)
    sonuc = tek_kural(yanit, "ILAC_BRANS")
    assert sonuc.durum == "UYGUN"
    assert "bu ilaç tüm hekimlerce reçete edilebilir (SUT 4.2.38, doğrulanacak)" in sonuc.mesaj
    # Grup branş kuralı da yok (GRUP_A_DIABET listesi boş): branş kaynaklı kesinti yok
    assert kurallar(yanit, "HEKIM_BRANS") == []


def test_aile_hekimi_metformin_1000(ilacli_motor):
    """İstenen senaryo: aile hekimi + metformin 1000 mg -> branş açısından uygun.
    HEKIM_BRANS (grup) üretilmiyor; uygunluk ilaç bazlı ILAC_BRANS ile gösteriliyor."""
    yanit = _analiz(ilacli_motor, ilac_adi="Metformin 1000 mg tablet", hekim_brans="Aile Hekimliği")
    assert kurallar(yanit, "HEKIM_BRANS") == []
    assert tek_kural(yanit, "ILAC_BRANS").durum == "UYGUN"
    assert not [s for s in yanit.kural_sonuclari if "BRANS" in s.kural_kodu and s.durum != "UYGUN"]


@pytest.mark.parametrize("deger", ["TUM", "tum_hekimler", ["TUM_HEKIMLER"], ["Dahiliye", "TUM_HEKIMLER"]])
def test_tum_hekimler_degeri_dogrulanir(sahte_csv, tmp_path, deger):
    yol = _ilac_dosyasi(tmp_path, [_tanim(izinli_branslar=deger)])
    with pytest.raises(ValueError, match="izinli_branslar|TUM_HEKIMLER"):
        _motor(sahte_csv, yol)


# ------------------------------------- Tanımlı ICD/branş/rapor (sahte tanım dosyasıyla)
@pytest.fixture
def tam_tanimli_motor(sahte_csv, tmp_path):
    yol = _ilac_dosyasi(tmp_path, [_tanim(
        max_gunluk_tablet=2, kutu_secenekleri=[30], izinli_icd_onekleri=["E11"],
        izinli_branslar=["Dahiliye", "Endokrinoloji"], rapor_gerekli=True)])
    return _motor(sahte_csv, yol)


def _tam(motor, **ek):
    veri = dict(ilac_adi="Testilac 1000 mg", doz_semasi="2*1", gunluk_doz=None, kutu_adedi=30, rapor_var=True)
    veri.update(ek)
    return _analiz(motor, **veri)


def test_tam_tanimli_ilac_hepsi_uygun(tam_tanimli_motor):
    yanit = _tam(tam_tanimli_motor)
    for kod in ("ILAC_BAZLI_TANIM", "MAX_GUNLUK_DOZ", "KUTU_ADEDI", "ILAC_ICD", "ILAC_BRANS", "ILAC_RAPOR"):
        assert tek_kural(yanit, kod).durum == "UYGUN", kod
    assert yanit.genel_durum == "UYARI"  # Testilac grupsuz: ILAC_TANIMSIZ (grup) UYARI


@pytest.mark.parametrize("ek, kural, beklenen", [
    ({"icd_kodu": "I10"}, "ILAC_ICD", "KESINTI_RISKI"),
    ({"icd_kodu": "E11"}, "ILAC_ICD", "UYGUN"),
    ({"hekim_brans": "Kardiyoloji"}, "ILAC_BRANS", "KESINTI_RISKI"),
    ({"hekim_brans": "endokrinoloji"}, "ILAC_BRANS", "UYGUN"),
    ({"rapor_var": False}, "ILAC_RAPOR", "KESINTI_RISKI"),
    ({"rapor_var": None}, "ILAC_RAPOR", "UYARI"),
])
def test_tanimli_icd_brans_rapor(tam_tanimli_motor, ek, kural, beklenen):
    assert tek_kural(_tam(tam_tanimli_motor, **ek), kural).durum == beklenen


def test_gecersiz_icd_kodunda_ilac_icd_kurali_uretilmez(tam_tanimli_motor):
    yanit = _tam(tam_tanimli_motor, icd_kodu="X99.9")
    assert tek_kural(yanit, "ICD_GECERLILIK").durum == "KESINTI_RISKI"
    assert kurallar(yanit, "ILAC_ICD") == []


def test_rapor_gerekmiyorsa_uygun(sahte_csv, tmp_path):
    m = _motor(sahte_csv, _ilac_dosyasi(tmp_path, [_tanim(rapor_gerekli=False)]))
    sonuc = tek_kural(_analiz(m, ilac_adi="Testilac 1000 mg", rapor_var=False), "ILAC_RAPOR")
    assert sonuc.durum == "UYGUN" and "rapor gerekmiyor" in sonuc.mesaj


def test_guc_tanimsiz_tanim_her_gucle_eslesir(sahte_csv, tmp_path):
    m = _motor(sahte_csv, _ilac_dosyasi(tmp_path, [_tanim(guc_mg=None)]))
    assert [t["ilac_kodu"] for t in m.ilac_tanimi_bul("Testilac")] == ["TEST_1000"]
    assert [t["ilac_kodu"] for t in m.ilac_tanimi_bul("Testilac 250 mg")] == ["TEST_1000"]


# ------------------------------------------------------------------ Yasaklı ICD
def test_yasakli_liste_bosken_kural_yok(ilacli_motor):
    assert kurallar(_analiz(ilacli_motor, icd_kodu="E11.6"), "YASAKLI_ICD") == []


@pytest.mark.parametrize("icd, beklenen", [("Z00.0", "KESINTI_RISKI"), ("z000", "KESINTI_RISKI"),
                                           ("Z01", "KESINTI_RISKI"), ("E11.6", "UYGUN")])
def test_yasakli_icd_listesi_doluysa(sahte_csv, tmp_path, icd, beklenen):
    m = _motor(sahte_csv, _ilac_dosyasi(tmp_path, [], yasakli=["Z00", "Z01"]))
    sonuc = tek_kural(_analiz(m, icd_kodu=icd, ilac_adi="Parol 500 mg"), "YASAKLI_ICD")
    assert sonuc.durum == beklenen
    if beklenen == "KESINTI_RISKI":
        assert ECZACI_BEYANI in sonuc.mesaj


# ------------------------------------------------------- Arayüz örneği (gerçek dosya)
def test_uygun_ornek_ilac_bazli_tanimla_uyari_olur(ilacli_motor):
    """Arayüzdeki 'Uygun örnek' (Metformin 850 mg) ilaç bazlı tanımı olmadığı için artık
    genel UYARI verir; tek nedeni ILAC_BAZLI_TANIM uyarısıdır."""
    yanit = _analiz(ilacli_motor, ilac_adi="Metformin 850 mg film tablet", doz_semasi="2*1")
    uyarilar = {s.kural_kodu for s in yanit.kural_sonuclari if s.durum != "UYGUN"}
    assert uyarilar == {"ILAC_BAZLI_TANIM"}
    assert yanit.genel_durum == "UYARI"

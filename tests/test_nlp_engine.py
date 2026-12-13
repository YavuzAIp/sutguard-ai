import pytest

from nlp_engine import klinik_degerleri_cikar

# Beklenti değişti: KMY T skoru yakalama eklendiği için "T skoru" anahtarı da döner
ANAHTARLAR = {"HbA1c", "GFR", "ALT", "AST", "CRP", "Kreatinin", "LDL", "T skoru"}


@pytest.mark.parametrize("metin", ["HbA1c: 8,2", "HbA1c 8.2", "HbA1c: 8.2", "HbA1c 8,2"])
def test_hba1c_virgullu_ve_noktali_ondalik(metin):
    assert klinik_degerleri_cikar(metin)["HbA1c"] == pytest.approx(8.2)


@pytest.mark.parametrize(
    "metin, anahtar, beklenen",
    [
        ("eGFR 74 ml/dk", "GFR", 74.0),
        ("GFR: 74", "GFR", 74.0),
        ("SGPT 31", "ALT", 31.0),
        ("SGOT 28", "AST", 28.0),
        ("ALT 31 U/L", "ALT", 31.0),
        ("AST: 28 U/L", "AST", 28.0),
        ("CRP 18 mg/L", "CRP", 18.0),
        ("Kreatinin: 1,1 mg/dL", "Kreatinin", 1.1),
    ],
)
def test_analit_eslesmeleri(metin, anahtar, beklenen):
    assert klinik_degerleri_cikar(metin)[anahtar] == pytest.approx(beklenen)


def test_yuzde_isareti_ve_ara_kelime():
    assert klinik_degerleri_cikar("HbA1c değeri: 8,2 %")["HbA1c"] == pytest.approx(8.2)


def test_tam_rapor_metni():
    metin = "Tip 2 DM tanılı hasta. HbA1c: 8,2 %, eGFR 74 ml/dk, ALT 31 U/L, AST 28 U/L."
    sonuc = klinik_degerleri_cikar(metin)
    assert sonuc == {
        "HbA1c": pytest.approx(8.2),
        "GFR": 74.0,
        "ALT": 31.0,
        "AST": 28.0,
        "CRP": None,
        "Kreatinin": None,
        "LDL": None,  # LDL yakalama eklendiği için çıktıda yeni anahtar
        "T skoru": None,  # Beklenti değişti: T skoru yakalama eklendi
    }


@pytest.mark.parametrize("metin", [None, "", "Hasta kontrole geldi, şikayeti yok."])
def test_bos_none_ve_degersiz_metin(metin):
    sonuc = klinik_degerleri_cikar(metin)
    assert set(sonuc) == ANAHTARLAR
    assert all(v is None for v in sonuc.values())


def test_buyuk_kucuk_harf_duyarsiz():
    sonuc = klinik_degerleri_cikar("hba1c 8,2 EGFR 74 alt 31 Ast 28 crp 12 KREATININ 0.9")
    assert sonuc["HbA1c"] == pytest.approx(8.2)
    assert sonuc["GFR"] == 74.0
    assert sonuc["ALT"] == 31.0
    assert sonuc["AST"] == 28.0
    assert sonuc["CRP"] == 12.0
    assert sonuc["Kreatinin"] == pytest.approx(0.9)


# ------------------------------------------------------------------------ LDL
@pytest.mark.parametrize(
    "metin, beklenen",
    [
        ("LDL 160", 160.0),
        ("LDL-K: 145", 145.0),
        ("LDL kolesterol 132 mg/dL", 132.0),
        ("LDL-C 140 mg/dL", 140.0),
        ("ldl-kolesterol: 120", 120.0),
        ("LDL değeri: 128,5", 128.5),
        ("Total kolesterol 220, LDL: 150, HDL 40", 150.0),
    ],
)
def test_ldl_yakalanir(metin, beklenen):
    assert klinik_degerleri_cikar(metin)["LDL"] == pytest.approx(beklenen)


@pytest.mark.parametrize("metin", ["HDL 45 mg/dL", "VLDL 30", "Total kolesterol 220", "LDL bakılmadı"])
def test_ldl_yanlis_eslesmez(metin):
    assert klinik_degerleri_cikar(metin)["LDL"] is None


# -------------------------------------------------------------------- T skoru
@pytest.mark.parametrize(
    "metin, beklenen",
    [
        ("T skoru -2,5", -2.5),
        ("T-skoru: -3,1", -3.1),
        ("T değeri -2", -2.0),
        ("T degeri: -2.7", -2.7),
        ("t skoru: - 2,8", -2.8),
        ("T SKORU −3,0", -3.0),          # Unicode eksi işareti
        ("T skor -1.1", -1.1),
        ("T score -2.6", -2.6),
        ("T skoru 0,5", 0.5),             # işaretsiz pozitif değer
        ("Lomber KMY: T skoru -2,9, femur boynu Z skoru -1,0", -2.9),
    ],
)
def test_t_skoru_yakalanir(metin, beklenen):
    assert klinik_degerleri_cikar(metin)["T skoru"] == pytest.approx(beklenen)


@pytest.mark.parametrize("metin", ["Z skoru -1,5", "AST değeri 28", "KMY yapılmadı", "ALT 31, AST 28"])
def test_t_skoru_yanlis_eslesmez(metin):
    assert klinik_degerleri_cikar(metin)["T skoru"] is None


def test_t_skoru_diger_degerleri_bozmaz():
    sonuc = klinik_degerleri_cikar("AST değeri: 28, T değeri -2,4, LDL 150")
    assert sonuc["AST"] == 28.0 and sonuc["LDL"] == 150.0
    assert sonuc["T skoru"] == pytest.approx(-2.4)


# ---------------------------------------------------------------- Zor vaka
@pytest.mark.parametrize(
    "metin",
    [
        "ALT/AST: 45/40",
        "AST/ALT: 40/45",
        "alt / ast 45 / 40 U/L",
        "SGPT/SGOT: 45/40",
    ],
)
def test_birlesik_alt_ast_formati(metin):
    sonuc = klinik_degerleri_cikar(metin)
    assert sonuc["ALT"] == 45.0
    assert sonuc["AST"] == 40.0


def test_birlesik_format_diger_degerleri_bozmaz():
    sonuc = klinik_degerleri_cikar("HbA1c: 8,2 %, ALT/AST: 45/40, eGFR 74 ml/dk")
    assert sonuc["HbA1c"] == pytest.approx(8.2)
    assert sonuc["GFR"] == 74.0
    assert sonuc["ALT"] == 45.0
    assert sonuc["AST"] == 40.0

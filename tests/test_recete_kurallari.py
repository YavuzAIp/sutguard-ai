"""
Reçete ve rapor kuralları: RECETE_GECERLILIK, DOZ_SEMASI, RAPOR_DOZ, RAPOR_SURESI,
RAPOR_GEREKLI ve statin LDL varlık kontrolü.

Takvim (2026 Kasım): 6 Cuma · 7 Cumartesi · 8 Pazar · 9 Pazartesi · 10 Salı · 11 Çarşamba ·
12 Perşembe · 13 Cuma · 16 Pazartesi.
"""
import json
from datetime import date

import pytest

from rule_engine import (
    ECZACI_BEYANI,
    SutKuralMotoru,
    doz_semasindan_gunluk_tablet,
    gunluk_tablete_cevir,
    is_gunu_ekle,
)
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, metformin_girdi, statin_girdi, tek_kural

CUMA, CUMARTESI, PAZAR = date(2026, 11, 6), date(2026, 11, 7), date(2026, 11, 8)
PAZARTESI, SALI, CARSAMBA, PERSEMBE = date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12)
SONRAKI_CUMA, SONRAKI_PAZARTESI = date(2026, 11, 13), date(2026, 11, 16)


def _recete(motor, recete, teslim, **diger):
    yanit = motor.analiz_et(metformin_girdi(recete_tarihi=recete, teslim_tarihi=teslim, **diger))
    return tek_kural(yanit, "RECETE_GECERLILIK"), yanit


def _kural_dosyasi(tmp_path, **degisiklik):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri.update(degisiklik)
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    return yol


def _tatil_dosyasi(tmp_path, icerik):
    yol = tmp_path / "tatiller.json"
    yol.write_text(json.dumps(icerik), encoding="utf-8")
    return yol


# ---------------------------------------------------------- İş günü hesabı
@pytest.mark.parametrize(
    "baslangic, n, ayni_gun, tatiller, beklenen",
    [
        (CUMA, 4, False, set(), PERSEMBE),              # Cmt-Paz atlanır: Pzt Sal Çar Per
        (CUMARTESI, 4, False, set(), PERSEMBE),         # Hafta sonu reçetesi: Pzt'den sayılır
        (PAZARTESI, 4, False, set(), SONRAKI_CUMA),     # Reçete günü sayılmaz: Sal..Cum
        (PAZARTESI, 4, True, set(), PERSEMBE),          # Reçete günü sayılırsa: Pzt..Per
        (CUMARTESI, 1, True, set(), PAZARTESI),         # Aynı gün sayımı hafta sonunu saymaz
        (CUMA, 4, False, {SALI}, SONRAKI_CUMA),         # Salı tatil: Pzt Çar Per Cum
        (CUMA, 1, False, {PAZARTESI, SALI}, CARSAMBA),
    ],
)
def test_is_gunu_ekle(baslangic, n, ayni_gun, tatiller, beklenen):
    assert is_gunu_ekle(baslangic, n, frozenset(tatiller), ayni_gun) == beklenen


# ----------------------------------------------------- RECETE_GECERLILIK
def test_recete_4_is_gunu_son_gun_dahil(motor):
    sonuc, yanit = _recete(motor, CUMA, PERSEMBE)
    assert sonuc.durum == "UYGUN"
    assert "son geçerli teslim günü 2026-11-12 (Perşembe)" in sonuc.mesaj
    assert ECZACI_BEYANI in sonuc.mesaj
    assert "reçeteden sonraki günden başlar" in sonuc.mesaj
    assert yanit.genel_durum == "UYGUN"


def test_recete_5_is_gunu_kesinti(motor):
    sonuc, yanit = _recete(motor, CUMA, SONRAKI_CUMA)
    assert sonuc.durum == "KESINTI_RISKI"
    assert sonuc.mesaj.startswith("Reçetenin süresi dolmuş.")
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("teslim", [CUMA, CUMARTESI, PAZAR, PAZARTESI])
def test_recete_hafta_sonu_ve_ayni_gun_teslim_uygun(motor, teslim):
    assert _recete(motor, CUMA, teslim)[0].durum == "UYGUN"


def test_recete_gunu_sayilmaz_pazartesi_receteyi_cuma_biter(motor):
    assert _recete(motor, PAZARTESI, SONRAKI_CUMA)[0].durum == "UYGUN"
    assert _recete(motor, PAZARTESI, SONRAKI_PAZARTESI)[0].durum == "KESINTI_RISKI"


def test_tarih_hatasi_teslim_receteden_once(motor):
    sonuc, yanit = _recete(motor, PERSEMBE, CUMA)
    assert sonuc.durum == "KESINTI_RISKI"
    assert sonuc.mesaj.startswith("Tarih hatası")
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("recete, teslim", [(None, None), (CUMA, None), (None, CUMA)])
def test_recete_tarihleri_yoksa_uyari(motor, recete, teslim):
    sonuc, yanit = _recete(motor, recete, teslim)
    assert sonuc.durum == "UYARI"
    assert "kontrol edilemedi" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"


def test_tatil_listesi_bosken_not(motor):
    assert motor.tatiller == frozenset()
    sonuc, _ = _recete(motor, CUMA, PERSEMBE)
    assert "resmi tatil listesi tanımlı değil, yalnızca hafta sonu hariç tutuldu" in sonuc.mesaj.lower()


def test_tatil_gunu_atlanir(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, ["2026-11-10"]))
    uygun, _ = _recete(m, CUMA, SONRAKI_CUMA)          # Salı tatil: son gün Cuma'ya kayar
    assert uygun.durum == "UYGUN"
    assert "son geçerli teslim günü 2026-11-13 (Cuma)" in uygun.mesaj
    assert "tatil listesi tanımlı değil" not in uygun.mesaj
    assert _recete(m, CUMA, SONRAKI_PAZARTESI)[0].durum == "KESINTI_RISKI"


def test_tatil_dosyasi_yoksa_bos(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=tmp_path / "yok.json")
    assert m.tatiller == frozenset()


@pytest.mark.parametrize("icerik", [{"tatiller": []}, ["29-10-2026"]])
def test_tatil_dosyasi_bozuksa_hata(sahte_csv, tmp_path, icerik):
    with pytest.raises(ValueError):
        SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, icerik))


def test_ayni_gun_sayimi_parametresi(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, gun_sayimi_baslangici="ayni_gun"))
    sonuc, _ = _recete(m, PAZARTESI, PERSEMBE)
    assert sonuc.durum == "UYGUN" and "reçete gününden başlar" in sonuc.mesaj
    assert _recete(m, PAZARTESI, SONRAKI_CUMA)[0].durum == "KESINTI_RISKI"


@pytest.mark.parametrize("degisiklik", [
    {"recete_gecerlilik_is_gunu": 0}, {"recete_gecerlilik_is_gunu": "4"},
    {"recete_gecerlilik_is_gunu": True}, {"recete_gecerlilik_is_gunu": None},
    {"gun_sayimi_baslangici": "bilinmiyor"},
])
def test_recete_kurali_tanimsizsa_uyari(sahte_csv, tmp_path, degisiklik):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, **degisiklik))
    sonuc, _ = _recete(m, CUMA, PERSEMBE)
    assert sonuc.durum == "UYARI" and "tanımlı değil veya geçersiz" in sonuc.mesaj


def test_recete_kurali_tanimsiz_ilacta_da_calisir(motor):
    yanit = motor.analiz_et(metformin_girdi(ilac_adi="Parol 500 mg", recete_tarihi=CUMA,
                                            teslim_tarihi=SONRAKI_CUMA))
    assert tek_kural(yanit, "RECETE_GECERLILIK").durum == "KESINTI_RISKI"


# ------------------------------------------------------------ Doz şeması
@pytest.mark.parametrize(
    "sema, ilac, beklenen",
    [
        ("3*1", "Metformin 850 mg", 3), ("3x1", "x", 3), ("3 x 1", "x", 3), ("3X1", "x", 3),
        ("3×1", "x", 3), (" 2 * 1 ", "x", 2), ("2*0,5", "x", 1), ("2*0.5", "x", 1), ("1*2", "x", 2),
        ("2*1000 mg", "Metformin 1000 mg film tablet", 2),
        ("2*500 mg", "Metformin 1000 mg", 1),
        ("3*850mg", "Glifor 850 mg", 3),
        ("1*20 MG", "Atorvastatin 20mg", 1),
        ("2*1000 mg", "Metformin 1000 mg / 1000 mg", 2),   # aynı mg tekrar: tek güç
    ],
)
def test_doz_semasi_cevrilir(sema, ilac, beklenen):
    assert doz_semasindan_gunluk_tablet(sema, ilac) == pytest.approx(beklenen)


@pytest.mark.parametrize(
    "sema, ilac",
    [
        (None, "x"), ("", "x"), ("günde 3 kez", "x"), ("3*", "x"), ("*1", "x"), ("1*2*3", "x"),
        ("0*1", "x"), ("3*0", "x"), ("3/1", "x"),
        ("2*1000 mg", "Metformin"),                                   # ilaç adında mg yok
        ("2*1000 mg", "Janumet 50 mg/1000 mg"),                       # birden fazla farklı güç
        ("2*1000 mg", None),
    ],
)
def test_doz_semasi_cevrilemez(sema, ilac):
    assert doz_semasindan_gunluk_tablet(sema, ilac) is None


def test_doz_semasi_kurali_uygun(motor):
    yanit = motor.analiz_et(metformin_girdi(doz_semasi="2*1", gunluk_doz=2))
    sonuc = tek_kural(yanit, "DOZ_SEMASI")
    assert sonuc.durum == "UYGUN" and "günde 2 tablet" in sonuc.mesaj and "Varsayım" in sonuc.mesaj


def test_doz_semasi_cevrilemezse_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="sabah akşam")), "DOZ_SEMASI")
    assert sonuc.durum == "UYARI" and "çevrilemedi" in sonuc.mesaj


def test_doz_semasi_gunluk_dozla_tutarsizsa_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="3*1", gunluk_doz=2)), "DOZ_SEMASI")
    assert sonuc.durum == "UYARI" and "günde 3 tablet" in sonuc.mesaj and "2 yazıyor" in sonuc.mesaj


def test_doz_semasi_yoksa_kural_yok_gunluk_doz_eskisi_gibi(motor):
    yanit = motor.analiz_et(metformin_girdi(gunluk_doz=2))
    assert kurallar(yanit, "DOZ_SEMASI") == [] and kurallar(yanit, "RAPOR_DOZ") == []
    assert yanit.genel_durum == "UYGUN"


# ------------------------------------------------------- Rapor kuralları
@pytest.mark.parametrize(
    "degisiklik, beklenen",
    [
        ({"doz_semasi": "3*1", "gunluk_doz": None}, "KESINTI_RISKI"),   # 3 > 2
        ({"doz_semasi": "2*1"}, "UYGUN"),                                # sınır: eşit
        ({"doz_semasi": "1*1", "gunluk_doz": None}, "UYGUN"),
        ({"doz_semasi": None, "gunluk_doz": 3}, "KESINTI_RISKI"),       # gunluk_doz yedek
        ({"doz_semasi": None, "gunluk_doz": 2}, "UYGUN"),
        ({"doz_semasi": "2*1700 mg", "gunluk_doz": None, "ilac_adi": "Metformin 850 mg"}, "KESINTI_RISKI"),
    ],
)
def test_rapor_dozu(motor, degisiklik, beklenen):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, **degisiklik))
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == beklenen
    if beklenen == "KESINTI_RISKI":
        assert "rapora göre olmayan doz" in sonuc.mesaj


@pytest.mark.parametrize(
    "deger, ilac, beklenen",
    [
        ("2", "x", 2), ("1,5", "x", 1.5), (" 1.5 ", "x", 1.5),          # düz sayı = tablet
        ("3*1", "x", 3), ("2 x 0,5", "x", 1),                            # doz şeması biçimi
        ("2*1000 mg", "Metformin 1000 mg", 2), ("1*500 mg", "Metformin 1000 mg", 0.5),
    ],
)
def test_gunluk_tablete_cevir(deger, ilac, beklenen):
    assert gunluk_tablete_cevir(deger, ilac) == pytest.approx(beklenen)


@pytest.mark.parametrize("deger, ilac", [(None, "x"), ("0", "x"), ("abc", "x"), ("2*1000 mg", "Metformin"), ("3*", "x")])
def test_gunluk_tablete_cevrilemez(deger, ilac):
    assert gunluk_tablete_cevir(deger, ilac) is None


@pytest.mark.parametrize(
    "rapor_doz, beklenen",
    [
        ("3*1", "UYGUN"),                 # reçete 2 tablet (gunluk_doz=2) <= rapor 3
        ("1*1", "KESINTI_RISKI"),         # 2 > 1
        ("2*850 mg", "UYGUN"),            # Metformin 850 mg: 2 tablet = 2 tablet (sınır)
        ("1*850 mg", "KESINTI_RISKI"),    # 1 tablet < 2
        ("2", "UYGUN"), ("1,5", "KESINTI_RISKI"),
    ],
)
def test_rapor_dozu_sema_bicimleri(motor, rapor_doz, beklenen):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(rapor_gunluk_doz=rapor_doz)), "RAPOR_DOZ")
    assert sonuc.durum == beklenen


def test_rapor_dozu_sema_cevrisi_mesajda(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(rapor_gunluk_doz="1*850 mg")), "RAPOR_DOZ")
    assert "'1*850 mg' = 1 tablet" in sonuc.mesaj


@pytest.mark.parametrize("rapor_doz", ["sabah 1", "2*1000 mg", "1*2*3"])
def test_rapor_dozu_cevrilemezse_uyari(motor, rapor_doz):
    # "2*1000 mg": ilaç adında 1000 mg değil 850 mg var -> 2*1000/850 çevrilir; bu yüzden
    # mg'siz bir ilaç adıyla deneniyor.
    yanit = motor.analiz_et(metformin_girdi(ilac_adi="Metformin film tablet", rapor_gunluk_doz=rapor_doz))
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == "UYARI" and "çevrilemedi" in sonuc.mesaj


def test_rapor_dozu_recete_dozu_bilinmiyorsa_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, gunluk_doz=None))
    assert tek_kural(yanit, "RAPOR_DOZ").durum == "UYARI"


def test_rapor_dozu_sema_cevrilemezse_gunluk_doza_duser(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, doz_semasi="?", gunluk_doz=2))
    assert tek_kural(yanit, "DOZ_SEMASI").durum == "UYARI"
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == "UYGUN" and "günlük doz alanı" in sonuc.mesaj


@pytest.mark.parametrize(
    "bas, bit, beklenen",
    [
        (date(2026, 1, 1), date(2026, 12, 31), "UYGUN"),
        (PAZAR, date(2026, 12, 31), "UYGUN"),           # başlangıç = reçete günü (dahil)
        (date(2026, 1, 1), PAZAR, "UYGUN"),             # bitiş = reçete günü (dahil)
        (PAZARTESI, date(2026, 12, 31), "KESINTI_RISKI"),  # rapor reçeteden sonra başlıyor
        (date(2026, 1, 1), CUMARTESI, "KESINTI_RISKI"),    # rapor reçeteden önce bitmiş
    ],
)
def test_rapor_suresi(motor, bas, bit, beklenen):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=bas, rapor_bitis_tarihi=bit))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == beklenen


@pytest.mark.parametrize("bas, bit", [(date(2026, 1, 1), None), (None, date(2026, 12, 31))])
def test_rapor_suresi_tek_tarih_uyari(motor, bas, bit):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=bas, rapor_bitis_tarihi=bit))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == "UYARI"


def test_rapor_suresi_recete_tarihi_yoksa_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(recete_tarihi=None, rapor_baslangic_tarihi=date(2026, 1, 1),
                                            rapor_bitis_tarihi=date(2026, 12, 31)))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == "UYARI"


def test_rapor_suresi_ters_tarih_hatasi(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=date(2026, 12, 31),
                                            rapor_bitis_tarihi=date(2026, 1, 1)))
    sonuc = tek_kural(yanit, "RAPOR_SURESI")
    assert sonuc.durum == "KESINTI_RISKI" and sonuc.mesaj.startswith("Tarih hatası")


def test_rapor_tarihi_yoksa_kural_yok(motor):
    assert kurallar(motor.analiz_et(metformin_girdi()), "RAPOR_SURESI") == []


@pytest.mark.parametrize("rapor_var, beklenen", [(True, "UYGUN"), (False, "KESINTI_RISKI"), (None, "UYARI")])
def test_statin_rapor_gerekli(motor, rapor_var, beklenen):
    yanit = motor.analiz_et(statin_girdi(rapor_var=rapor_var))
    sonuc = tek_kural(yanit, "RAPOR_GEREKLI")
    assert sonuc.durum == beklenen
    assert ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == beklenen


def test_rapor_gerekli_olmayan_grupta_kural_yok(motor):
    assert kurallar(motor.analiz_et(metformin_girdi(rapor_var=False)), "RAPOR_GEREKLI") == []


# ------------------------------------------------------------------ LDL
@pytest.mark.parametrize("metin", ["LDL 160 mg/dL", "LDL-K: 45", "LDL kolesterol 300"])
def test_statin_ldl_varsa_uygun_esik_yok(motor, metin):
    sonuc = tek_kural(motor.analiz_et(statin_girdi(rapor_metni=metin)), "LAB_LDL")
    assert sonuc.durum == "UYGUN" and "eşik uygulanmıyor" in sonuc.mesaj


def test_statin_raporda_ldl_yoksa_kesinti(motor):
    yanit = motor.analiz_et(statin_girdi(rapor_metni="Hiperlipidemi. ALT 31 U/L."))
    sonuc = tek_kural(yanit, "LAB_LDL")
    assert sonuc.durum == "KESINTI_RISKI" and ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("metin", [None, "", "   "])
def test_statin_rapor_metni_yoksa_uyari(motor, metin):
    sonuc = tek_kural(motor.analiz_et(statin_girdi(rapor_metni=metin)), "LAB_LDL")
    assert sonuc.durum == "UYARI"


def test_statin_ldl_gecerlilik_kurali_yok(motor):
    # JSON'a validity eklenmedi: LDL için tahlil geçerlilik kuralı üretilmez
    assert kurallar(motor.analiz_et(statin_girdi()), "LAB_LDL_GECERLILIK") == []


# ------------------------------------------------------ Uçtan uca senaryo
def test_tum_yeni_alanlarla_uygun_statin(motor):
    yanit = motor.analiz_et(statin_girdi(
        recete_tarihi=CUMA, teslim_tarihi=PERSEMBE, doz_semasi="1*20 mg", gunluk_doz=None,
        rapor_baslangic_tarihi=date(2026, 6, 1), rapor_bitis_tarihi=date(2027, 5, 31),
        rapor_gunluk_doz=1,
    ))
    durumlar = {s.kural_kodu: s.durum for s in yanit.kural_sonuclari}
    assert durumlar == {
        "ICD_GECERLILIK": "UYGUN", "RECETE_GECERLILIK": "UYGUN", "RAPOR_SURESI": "UYGUN",
        "DOZ_SEMASI": "UYGUN", "RAPOR_DOZ": "UYGUN", "ILAC_TANI_UYUMU": "UYGUN",
        "RAPOR_GEREKLI": "UYGUN", "LAB_LDL": "UYGUN",
    }
    assert yanit.genel_durum == "UYGUN"
    assert yanit.cikarilan_klinik_degerler["LDL"] == 160

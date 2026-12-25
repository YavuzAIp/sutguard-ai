from datetime import date

import pytest

from rule_engine import SutKuralMotoru, _ay_ekle
from schemas import ReceteGirdi, SutKuralSonuc
from tests.conftest import GERCEK_KURAL_YOLU, SABIT_BUGUN

# Bugün conftest'te 2026-11-08 (Pazar) olarak sabitlendi.
# Yardımcılar reçete ve teslim tarihini bugüne koyar: RECETE_GECERLILIK kuralı tarihler
# yoksa UYARI ürettiği için "tümü uygun" senaryolarının tarih içermesi gerekir. Reçete tarihi
# aynı zamanda tahlil geçerliliğinin referans tarihidir (bugünle aynı gün).
TARIHLER = dict(recete_tarihi=SABIT_BUGUN, teslim_tarihi=SABIT_BUGUN)


@pytest.fixture
def motor(lab_motor):
    """
    Bu dosyada motor = lab_motor (HbA1c/CRP lab testleri aktif).
    Beklenti değişti: gerçek sut_rules.json'da HbA1c ve CRP artık 'aktif: false' (eczacı:
    uygulamada kontrol edilmiyor). Buradaki testler eşik, tahlil geçerliliği ve referans tarihi
    MEKANİZMASINI sınadığı için aktif tanımlı kopyayla çalışır; gerçek dosyadaki pasif davranış
    tests/test_lab_aktif.py'de sınanır.
    """
    return lab_motor


# ------------------------------------------------------------------ Yardımcılar
def metformin_girdi(**degisiklikler) -> ReceteGirdi:
    """Tüm kurallardan geçen temel Grup A (Metformin) reçetesi."""
    veri = dict(
        ilac_adi="Metformin 850 mg film tablet",
        icd_kodu="E11.6",
        hekim_brans="Dahiliye",
        rapor_metni="Tip 2 DM. HbA1c: 8,2 %, eGFR 74 ml/dk, ALT 31 U/L, AST 28 U/L.",
        tahlil_tarihi=date(2026, 9, 15),
        gunluk_doz=2,
        recete_gun_sayisi=90,
        **TARIHLER,
    )
    veri.update(degisiklikler)
    return ReceteGirdi(**veri)


def adalimumab_girdi(**degisiklikler) -> ReceteGirdi:
    """Grup B (biyolojik) reçetesi; CRP 18 ve 3 aylık geçerlilik içinde tahlil."""
    veri = dict(
        ilac_adi="Humira (Adalimumab) 40 mg",
        icd_kodu="M06.9",
        hekim_brans="Romatoloji",
        rapor_metni="Romatoid artrit. CRP 18 mg/L.",
        tahlil_tarihi=date(2026, 10, 1),
        gunluk_doz=1,
        recete_gun_sayisi=30,
        **TARIHLER,
    )
    veri.update(degisiklikler)
    return ReceteGirdi(**veri)


def statin_girdi(**degisiklikler) -> ReceteGirdi:
    """Statin reçetesi: rapor gerekli (rapor_var=True) ve raporda LDL var.
    yuksek_risk_durumu=True sonradan eklendi: LDL_ESIK kuralı risk bilgisi olmadan LDL 160'ta
    UYARI verir; uygun statin örneğinin uygun kalması için yüksek risk yolu (LDL > 70) kullanılır."""
    veri = dict(
        ilac_adi="Atorvastatin 20 mg",
        icd_kodu="E78",
        hekim_brans="Kardiyoloji",
        rapor_metni="LDL 160 mg/dL, ALT 31 U/L, AST 28 U/L.",
        gunluk_doz=1,
        recete_gun_sayisi=30,
        rapor_var=True,
        yuksek_risk_durumu=True,
        **TARIHLER,
    )
    veri.update(degisiklikler)
    return ReceteGirdi(**veri)


def kurallar(yanit, kod):
    return [s for s in yanit.kural_sonuclari if s.kural_kodu == kod]


def tek_kural(yanit, kod):
    bulunan = kurallar(yanit, kod)
    assert len(bulunan) == 1, f"{kod} için 1 sonuç beklendi, bulunan: {bulunan}"
    return bulunan[0]


# ---------------------------------------------------------------- UYGUN senaryo
def test_tum_kurallar_uygun(motor):
    yanit = motor.analiz_et(metformin_girdi())

    assert yanit.genel_durum == "UYGUN"
    assert yanit.risk_seviyesi == "DUSUK"
    assert yanit.ilac_grubu == "GRUP_A_DIABET"
    assert yanit.cikarilan_klinik_degerler["HbA1c"] == pytest.approx(8.2)
    # MAX_GUNLUK_DOZ ve MAX_RECETE_SURESI artık üretilmiyor (grup düzeyi kontroller devre
    # dışı); yerine reçete düzeyindeki RECETE_GECERLILIK geldi. HEKIM_BRANS da artık yok:
    # GRUP_A_DIABET'in branş listesi boş (SUT 4.2.38: metformin vb. tüm hekimlerce yazılır).
    beklenen = {
        "ICD_GECERLILIK", "RECETE_GECERLILIK", "ILAC_TANI_UYUMU",
        "LAB_HBA1C", "LAB_HBA1C_GECERLILIK",
    }
    assert {s.kural_kodu for s in yanit.kural_sonuclari} == beklenen
    assert all(s.durum == "UYGUN" for s in yanit.kural_sonuclari)


# ------------------------------------------------------------ ICD / tanı / branş
def test_gecersiz_icd_kodu(motor):
    yanit = motor.analiz_et(metformin_girdi(icd_kodu="X99.9"))

    assert tek_kural(yanit, "ICD_GECERLILIK").durum == "KESINTI_RISKI"
    # Mevcut davranış: ICD geçersizse ilaç-tanı uyumu kontrolü hiç çalışmaz.
    assert kurallar(yanit, "ILAC_TANI_UYUMU") == []
    assert yanit.genel_durum == "KESINTI_RISKI"
    assert yanit.risk_seviyesi == "YUKSEK"


def test_ilac_tani_uyumsuzlugu(motor):
    yanit = motor.analiz_et(metformin_girdi(icd_kodu="I10"))

    assert tek_kural(yanit, "ICD_GECERLILIK").durum == "UYGUN"
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"
    assert yanit.genel_durum == "KESINTI_RISKI"
    assert yanit.risk_seviyesi == "YUKSEK"


# Branş testleri eskiden metformin (GRUP_A_DIABET) ile yapılıyordu. Bu grubun branş listesi
# boşaltıldığı için (SUT 4.2.38) grup branş kuralı artık yalnız GRUP_B_ROMATOLOJI'de var.
def test_yanlis_hekim_bransi(motor):
    # Beklenti değişti: GRUP_B'ye tanıya göre branş eşlemesi (icd_branslari) eklendi; M06 tanısında
    # branş dışı yazım SUT 4.2.1.C-1 (6), (9), (10), (11) rapora dayalı yazım izinleri nedeniyle
    # KESİNTİ değil UYARI (eczacı onayı bekliyor). Eşleme dışındaki tanıda eski KESİNTİ yolu
    # aşağıdaki test_yanlis_hekim_bransi_eslesmeyen_tanida_kesinti'de sınanır.
    yanit = motor.analiz_et(adalimumab_girdi(hekim_brans="Kardiyoloji"))

    assert tek_kural(yanit, "HEKIM_BRANS").durum == "UYARI"
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


def test_yanlis_hekim_bransi_eslesmeyen_tanida_kesinti(motor):
    # icd_branslari kaydıyla eşleşmeyen ana tanıda required_doctor_specialties (eski davranış)
    yanit = motor.analiz_et(adalimumab_girdi(hekim_brans="Kardiyoloji", icd_kodu="E11"))
    k = tek_kural(yanit, "HEKIM_BRANS")
    assert (k.durum, k.mesaj) == ("KESINTI_RISKI", "'Kardiyoloji' branşı bu ilacı yazmaya yetkili değil.")
    assert yanit.genel_durum == "KESINTI_RISKI" and yanit.risk_seviyesi == "YUKSEK"


def test_brans_turkce_karakter_ve_harf_duyarsiz(motor):
    yanit = motor.analiz_et(adalimumab_girdi(hekim_brans="fiziksel tip ve rehabilitasyon"))
    assert tek_kural(yanit, "HEKIM_BRANS").durum == "UYGUN"


@pytest.mark.parametrize("brans", ["Aile Hekimliği", "Kardiyoloji", "Genel Cerrahi"])
def test_antidiyabetik_grubunda_brans_kisiti_yok(motor, brans):
    # GRUP_A_DIABET.required_doctor_specialties boş: grup branş kuralı hiç üretilmez
    yanit = motor.analiz_et(metformin_girdi(hekim_brans=brans))
    assert kurallar(yanit, "HEKIM_BRANS") == []
    assert yanit.genel_durum == "UYGUN"


def test_antidiyabetik_brans_notu(motor):
    grup = motor.gruplar["GRUP_A_DIABET"]
    assert grup["required_doctor_specialties"] == []
    assert grup["required_doctor_specialties_not"] == (
        "SUT 4.2.38 (1), doğrulanacak; analog insülin ve pioglitazon için branş kısıtı "
        "ilaç bazlı tanımlanacak")


def test_brans_kisiti_olmayan_grup_brans_kurali_uretmez(motor):
    yanit = motor.analiz_et(statin_girdi())
    assert kurallar(yanit, "HEKIM_BRANS") == []
    assert yanit.genel_durum == "UYGUN"


# ------------------------------------------------------------------- HbA1c
def test_hba1c_esik_altinda(motor):
    # Eskiden KESINTI_RISKI'ydi. HbA1c girişinde ihlal_durumu "UYARI": eşik SUT metninde yok.
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="HbA1c: 6,5 %"))

    sonuc = tek_kural(yanit, "LAB_HBA1C")
    assert sonuc.durum == "UYARI"
    assert "Bu eşik SUT metninde doğrulanmadı." in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


@pytest.mark.parametrize("metin", ["CRP 4 mg/L", "CRP: 9,9"])
def test_crp_esik_altinda_uyari(motor, metin):
    # CRP girişinde de ihlal_durumu "UYARI"
    yanit = motor.analiz_et(adalimumab_girdi(
        rapor_metni=metin, gecmis_ilaclar=[{"ilac_adi": "Metformin 1000 mg", "kullanim_gun": 120}]))
    sonuc = tek_kural(yanit, "LAB_CRP")
    assert sonuc.durum == "UYARI" and "Bu eşik SUT metninde doğrulanmadı." in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"


def test_ihlal_durumu_yoksa_varsayilan_kesinti():
    # ihlal_durumu verilmemiş eşik testi eskisi gibi KESINTI_RISKI üretir
    grup = {"required_lab_tests": [{"test_name": "HbA1c", "min_value": 7.0}]}
    sonuc = SutKuralMotoru._kontrol_lab(metformin_girdi(), grup, {"HbA1c": 6.5})[0]
    assert sonuc.durum == "KESINTI_RISKI" and "doğrulanmadı" not in sonuc.mesaj


@pytest.mark.parametrize("deger", ["BILGI", "kesinti", None, 1])
def test_ihlal_durumu_gecersizse_acilista_hata(sahte_csv, tmp_path, deger):
    import json
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri["drug_groups"][0]["required_lab_tests"][0]["ihlal_durumu"] = deger
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="ihlal_durumu"):
        SutKuralMotoru(sahte_csv, yol)


@pytest.mark.parametrize("deger", ["hayır", 0, None])
def test_deger_zorunlu_gecersizse_acilista_hata(sahte_csv, tmp_path, deger):
    import json
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri["drug_groups"][0]["required_lab_tests"][0]["deger_zorunlu"] = deger
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="deger_zorunlu"):
        SutKuralMotoru(sahte_csv, yol)


def test_deger_zorunlu_verilmezse_eski_davranis():
    # Alan verilmeyen eşik testi (örn. CRP) değer yokken eskisi gibi UYARI üretir
    grup = {"required_lab_tests": [{"test_name": "CRP", "min_value": 10.0}]}
    sonuc = SutKuralMotoru._kontrol_lab(metformin_girdi(), grup, {"CRP": None})[0]
    assert sonuc.durum == "UYARI" and "bulunamadı" in sonuc.mesaj


def test_gercek_dosyada_yalniz_hba1c_deger_zorunlu_degil():
    import json
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    zorunsuz = [t["test_name"] for g in veri["drug_groups"] for t in g.get("required_lab_tests", [])
                if t.get("deger_zorunlu") is False]
    assert zorunsuz == ["HbA1c"]


def test_hba1c_metinde_yok(motor):
    # Beklenti değişti: SUT 4.2.38'e göre metformin için HbA1c şartı yok (deger_zorunlu: false).
    # Değer raporda yoksa LAB_HBA1C kartı üretilmez (eskiden UYARI'ydı).
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="eGFR 74 ml/dk"))

    assert kurallar(yanit, "LAB_HBA1C") == []
    # Değer yoksa geçerlilik süresi kontrolü de atlanır.
    assert kurallar(yanit, "LAB_HBA1C_GECERLILIK") == []
    assert yanit.genel_durum == "UYGUN"
    assert yanit.risk_seviyesi == "DUSUK"


def test_hba1c_rapor_metni_none(motor):
    # Beklenti değişti: rapor metni yokken de HbA1c kartı yok (eskiden UYARI), genel UYGUN.
    yanit = motor.analiz_et(metformin_girdi(rapor_metni=None))
    assert kurallar(yanit, "LAB_HBA1C") == []
    assert yanit.genel_durum == "UYGUN"


@pytest.mark.parametrize("metin", ["HbA1c: 7,0", "HbA1c 7"])
def test_hba1c_tam_sinir_degeri_uygun(motor, metin):
    yanit = motor.analiz_et(metformin_girdi(rapor_metni=metin))

    assert tek_kural(yanit, "LAB_HBA1C").durum == "UYGUN"
    assert yanit.genel_durum == "UYGUN"
    assert yanit.risk_seviyesi == "DUSUK"


# ------------------------------------------------------- Tahlil geçerlilik süresi
# Süre aşımı eskiden KESINTI_RISKI veriyordu. validity_months değerleri örnek ve doğrulanmamış
# olduğu için (SUT'ta tahlil geçerliliği genelde rapor tarihine göre aranır) aşım artık UYARI.
# Aşağıdaki testlerde "süre dolmuş" beklentileri bu nedenle KESINTI_RISKI -> UYARI oldu.
SURE_NOTU = "SUT'ta tahlil geçerliliği genelde rapor tarihine göre aranır; bu süre doğrulanmadı."
ASIM = "UYARI"


def test_tahlil_6_aydan_eski(motor):
    yanit = motor.analiz_et(metformin_girdi(tahlil_tarihi=date(2026, 4, 8)))  # 7 ay

    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == ASIM
    assert SURE_NOTU in sonuc.mesaj and "süre dolmuş" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


def test_tahlil_tam_6_ay_uygun_son_gun_dahil(motor):
    # 2026-05-08 + 6 ay = 2026-11-08 = bugün -> son gün dahil, UYGUN
    yanit = motor.analiz_et(metformin_girdi(tahlil_tarihi=date(2026, 5, 8)))

    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == "UYGUN"
    assert "Tahlil geçerlilik sonu: 2026-11-08" in sonuc.mesaj
    assert yanit.genel_durum == "UYGUN"
    assert yanit.risk_seviyesi == "DUSUK"


def test_tahlil_6_ay_1_gun_eski_uyari(motor):
    """
    Takvim tarihi karşılaştırılıyor: son geçerlilik 2026-11-07 < referans (2026-11-08) ->
    süre dolmuş. (Önce tam ay sayımı UYGUN veriyordu, sonra KESINTI_RISKI oldu; süre
    doğrulanmadığı için artık UYARI.)
    """
    yanit = motor.analiz_et(metformin_girdi(tahlil_tarihi=date(2026, 5, 7)))

    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == ASIM
    assert "Tahlil geçerlilik sonu: 2026-11-07" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"


@pytest.mark.parametrize(
    "bugun, beklenen",
    [(date(2026, 2, 28), "UYGUN"), (date(2026, 3, 1), ASIM)],
)
def test_tahlil_ay_sonu_tasmasi(motor, bugun, beklenen):
    # 2025-08-31 + 6 ay -> Şubat'ta 31 yok, 2026-02-28'e sabitlenir (2026 artık yıl değil).
    # Referans tarih artık reçete tarihi: eskiden bugunu_ayarla ile "bugün" değiştiriliyordu.
    yanit = motor.analiz_et(metformin_girdi(
        tahlil_tarihi=date(2025, 8, 31), recete_tarihi=bugun, teslim_tarihi=bugun))

    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == beklenen
    assert "Tahlil geçerlilik sonu: 2026-02-28" in sonuc.mesaj


@pytest.mark.parametrize(
    "tahlil, son_gun, bugun, beklenen",
    [
        # 31 Ağustos + 6 ay, artık yıla taşma -> 29 Şubat
        (date(2027, 8, 31), "2028-02-29", date(2028, 2, 29), "UYGUN"),
        (date(2027, 8, 31), "2028-02-29", date(2028, 3, 1), ASIM),
        # 29 Şubat'tan başlayan tahlil
        (date(2028, 2, 29), "2028-08-29", date(2028, 8, 29), "UYGUN"),
        (date(2028, 2, 29), "2028-08-29", date(2028, 8, 30), ASIM),
    ],
)
def test_tahlil_artik_yil(motor, tahlil, son_gun, bugun, beklenen):
    yanit = motor.analiz_et(metformin_girdi(tahlil_tarihi=tahlil, recete_tarihi=bugun, teslim_tarihi=bugun))

    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == beklenen
    assert f"Tahlil geçerlilik sonu: {son_gun}" in sonuc.mesaj


@pytest.mark.parametrize(
    "tahlil, son_gun, bugun, beklenen",
    [
        # 3 aylık CRP geçerliliği, bugün 2026-11-08
        (date(2026, 8, 8), "2026-11-08", date(2026, 11, 8), "UYGUN"),
        (date(2026, 8, 7), "2026-11-07", date(2026, 11, 8), ASIM),
        # Ay sonu taşması ve yıl geçişi: 30 Kasım + 3 ay -> 28 Şubat 2027
        (date(2026, 11, 30), "2027-02-28", date(2027, 2, 28), "UYGUN"),
        (date(2026, 11, 30), "2027-02-28", date(2027, 3, 1), ASIM),
        # Artık yıl: 30 Kasım 2027 + 3 ay -> 29 Şubat 2028
        (date(2027, 11, 30), "2028-02-29", date(2028, 2, 29), "UYGUN"),
        (date(2027, 11, 30), "2028-02-29", date(2028, 3, 1), ASIM),
    ],
)
def test_grup_b_crp_3_ay_gecerlilik(motor, tahlil, son_gun, bugun, beklenen):
    yanit = motor.analiz_et(adalimumab_girdi(tahlil_tarihi=tahlil, recete_tarihi=bugun, teslim_tarihi=bugun))

    sonuc = tek_kural(yanit, "LAB_CRP_GECERLILIK")
    assert sonuc.durum == beklenen
    assert f"Tahlil geçerlilik sonu: {son_gun}" in sonuc.mesaj


@pytest.mark.parametrize(
    "baslangic, ay, beklenen",
    [
        (date(2026, 5, 8), 6, date(2026, 11, 8)),
        (date(2025, 8, 31), 6, date(2026, 2, 28)),
        (date(2027, 8, 31), 6, date(2028, 2, 29)),
        (date(2028, 2, 29), 12, date(2029, 2, 28)),
        (date(2026, 12, 15), 3, date(2027, 3, 15)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2026, 3, 31), 1, date(2026, 4, 30)),
        (date(2026, 7, 31), 0, date(2026, 7, 31)),
    ],
)
def test_ay_ekle(baslangic, ay, beklenen):
    assert _ay_ekle(baslangic, ay) == beklenen


def test_tahlil_tarihi_yok(motor):
    yanit = motor.analiz_et(metformin_girdi(tahlil_tarihi=None))

    assert tek_kural(yanit, "LAB_HBA1C_GECERLILIK").durum == "UYARI"
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


@pytest.mark.parametrize("bugun, beklenen", [(date(2026, 2, 28), "UYGUN"), (date(2026, 3, 1), ASIM)])
def test_tahlil_referansi_recete_yoksa_bugun(motor, bugunu_ayarla, bugun, beklenen):
    # Rapor başlangıç ve reçete tarihi verilmezse tahlil geçerliliği bugüne göre hesaplanır.
    bugunu_ayarla(bugun)
    yanit = motor.analiz_et(metformin_girdi(
        tahlil_tarihi=date(2025, 8, 31), recete_tarihi=None, teslim_tarihi=None))
    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == beklenen
    assert f"referans: bugün {bugun.isoformat()}" in sonuc.mesaj


def test_tahlil_referansi_recete_tarihi(motor):
    # Tahlil 2026-05-08, 6 ay -> son gün 2026-11-08. Bugün (11-08) geçerli olurdu, ama
    # referans reçete tarihi 2026-11-09 olduğu için süre dolmuş sayılır.
    yanit = motor.analiz_et(metformin_girdi(
        tahlil_tarihi=date(2026, 5, 8), recete_tarihi=date(2026, 11, 9), teslim_tarihi=date(2026, 11, 9)))
    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == ASIM
    assert "referans: reçete tarihi 2026-11-09" in sonuc.mesaj


def test_tahlil_referansi_rapor_baslangic_tarihi_oncelikli(motor):
    # Tahlil 2026-05-07 -> son gün 2026-11-07. Reçete 2026-11-08'e göre süre dolmuş olurdu,
    # ama rapor başlangıcı 2026-11-01 referans alındığı için UYGUN.
    yanit = motor.analiz_et(metformin_girdi(
        tahlil_tarihi=date(2026, 5, 7), rapor_baslangic_tarihi=date(2026, 11, 1),
        rapor_bitis_tarihi=date(2027, 10, 31)))
    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == "UYGUN"
    assert "referans: rapor başlangıç tarihi 2026-11-01" in sonuc.mesaj


def test_tahlil_referansi_rapor_baslangicina_gore_dolmus(motor):
    # Rapor 2026-11-08'de başlıyor, tahlil 2026-05-07 (son gün 11-07) -> süre dolmuş: UYARI
    yanit = motor.analiz_et(metformin_girdi(
        tahlil_tarihi=date(2026, 5, 7), recete_tarihi=date(2026, 11, 8),
        rapor_baslangic_tarihi=date(2026, 11, 8), rapor_bitis_tarihi=date(2027, 11, 7)))
    sonuc = tek_kural(yanit, "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == "UYARI"
    assert "referans: rapor başlangıç tarihi 2026-11-08" in sonuc.mesaj
    assert SURE_NOTU in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"  # artık kesinti değil


def test_tahlil_uygunsa_not_yok(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi()), "LAB_HBA1C_GECERLILIK")
    assert sonuc.durum == "UYGUN" and SURE_NOTU not in sonuc.mesaj


def test_validity_months_ornek_notu(motor):
    for grup_kodu in ("GRUP_A_DIABET", "GRUP_B_ROMATOLOJI"):
        for test in motor.gruplar[grup_kodu]["required_lab_tests"]:
            assert test["validity_not"] == "validity_months örnek, doğrulanmadı"


@pytest.mark.parametrize(
    "gun_sayisi, tahlil, beklenen",
    [(30, date(2026, 10, 9), "UYGUN"), (30, date(2026, 10, 8), "UYGUN"), (30, date(2026, 10, 7), ASIM)],
)
def test_tahlil_validity_days_gun_bazli(gun_sayisi, tahlil, beklenen):
    # validity_days varsa gün bazlı: tahlil + 30 gün >= reçete tarihi (2026-11-07 son gün dahil)
    grup = {"required_lab_tests": [{"test_name": "HbA1c", "min_value": 7.0,
                                    "validity_days": gun_sayisi, "validity_months": 6}]}
    girdi = metformin_girdi(tahlil_tarihi=tahlil, recete_tarihi=date(2026, 11, 7))
    sonuc = [s for s in SutKuralMotoru._kontrol_lab(girdi, grup, {"HbA1c": 8.2})
             if s.kural_kodu == "LAB_HBA1C_GECERLILIK"][0]
    assert sonuc.durum == beklenen
    assert f"geçerlilik süresi {gun_sayisi} gün" in sonuc.mesaj  # validity_months'a öncelikli


def test_tahlil_validity_days_tahlil_tarihi_yok():
    grup = {"required_lab_tests": [{"test_name": "HbA1c", "min_value": 7.0, "validity_days": 30}]}
    sonuc = SutKuralMotoru._kontrol_lab(metformin_girdi(tahlil_tarihi=None), grup, {"HbA1c": 8.2})
    assert sonuc[-1].durum == "UYARI" and "30 gün geçerliliği" in sonuc[-1].mesaj


# ----------------------------------------------------- Doz ve reçete süresi (eski)
# Eskiden grup düzeyindeki max_daily_dose / max_prescription_days aşımı MAX_GUNLUK_DOZ /
# MAX_RECETE_SURESI ile KESINTI_RISKI üretiyordu. Eczacıya göre doz ilacın gücüne göre
# değiştiği ve reçete süresi iş günüyle sınırlı olduğu için bu kontroller devre dışı;
# JSON alanları duruyor ama okunmuyor. Testler artık bu kuralların ÇALIŞMADIĞINI doğrular.
@pytest.mark.parametrize("degisiklik", [{"gunluk_doz": 3}, {"recete_gun_sayisi": 91}, {"gunluk_doz": 99, "recete_gun_sayisi": 365}])
def test_grup_doz_ve_sure_kontrolleri_devre_disi(motor, degisiklik):
    yanit = motor.analiz_et(metformin_girdi(**degisiklik))
    assert kurallar(yanit, "MAX_GUNLUK_DOZ") == []
    assert kurallar(yanit, "MAX_RECETE_SURESI") == []
    assert yanit.genel_durum == "UYGUN"


def test_grup_doz_alanlari_json_da_duruyor(motor):
    grup = motor.gruplar["GRUP_A_DIABET"]
    assert "max_daily_dose" in grup and "max_prescription_days" in grup


# ------------------------------------------------- Grup B: önceki ilaç şartı
# DEĞİŞİKLİK GEREKÇESİ (sürüm 2026.2): gerçek sut_rules.json'da GRUP_B önceki ilaç şartı
# kapatıldı (SUT 4.2.1.C-1: DMARD aranır, diyabet grubu değil). Bu testler ONCEKI_ILAC
# MEKANİZMASINI sınadığı için artık şartı açık kopya kural dosyasıyla (onceki_ilacli_lab_motor)
# çalışır; beklentiler aynı. Gerçek dosyadaki yeni davranış tests/test_sut_2026_2.py'de.
def test_grup_b_gecmis_ilac_bos(onceki_ilacli_lab_motor):
    motor = onceki_ilacli_lab_motor
    yanit = motor.analiz_et(adalimumab_girdi())

    assert yanit.ilac_grubu == "GRUP_B_ROMATOLOJI"
    assert tek_kural(yanit, "LAB_CRP").durum == "UYGUN"
    assert tek_kural(yanit, "ONCEKI_ILAC").durum == "UYARI"
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


def test_grup_b_120_gun_metformin_uygun(onceki_ilacli_lab_motor):
    yanit = onceki_ilacli_lab_motor.analiz_et(adalimumab_girdi(
        gecmis_ilaclar=[{"ilac_adi": "Metformin 1000 mg", "kullanim_gun": 120}]
    ))

    assert tek_kural(yanit, "ONCEKI_ILAC").durum == "UYGUN"
    assert yanit.genel_durum == "UYGUN"
    assert yanit.risk_seviyesi == "DUSUK"


def test_grup_b_30_gun_metformin_yetersiz(onceki_ilacli_lab_motor):
    yanit = onceki_ilacli_lab_motor.analiz_et(adalimumab_girdi(
        gecmis_ilaclar=[{"ilac_adi": "Metformin 1000 mg", "kullanim_gun": 30}]
    ))

    assert tek_kural(yanit, "ONCEKI_ILAC").durum == "KESINTI_RISKI"
    assert yanit.genel_durum == "KESINTI_RISKI"
    assert yanit.risk_seviyesi == "YUKSEK"


def test_grup_b_farkli_gruptan_ilac_sayilmaz(onceki_ilacli_lab_motor):
    yanit = onceki_ilacli_lab_motor.analiz_et(adalimumab_girdi(
        gecmis_ilaclar=[
            {"ilac_adi": "Parol 500 mg", "kullanim_gun": 200},
            {"ilac_adi": "Gliklazid 60 mg", "kullanim_gun": 60},
            {"ilac_adi": "Metformin 850 mg", "kullanim_gun": 30},
        ]
    ))
    # Sadece Grup A ilaçlar toplanır: 60 + 30 = 90 gün -> eşik (90) sağlanır.
    sonuc = tek_kural(yanit, "ONCEKI_ILAC")
    assert sonuc.durum == "UYGUN"
    assert "90 gün" in sonuc.mesaj


# ------------------------------------------------------------ Klinik uyarılar
def test_klinik_gfr_25_yalniz_en_agir_uyari(motor):
    """
    Eskiden "<30" ve "<45" ayrı ayrı dönüyordu (bu test 2 uyarı bekliyordu).
    Artık aynı test için yalnızca en sıkı eşik (<30) döner.
    """
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="HbA1c 8,2, eGFR 25 ml/dk"))

    gfr = tek_kural(yanit, "KLINIK_GFR")
    assert gfr.durum == "UYARI"
    assert "GFR < 30" in gfr.mesaj
    assert "GFR < 45" not in gfr.mesaj
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


def test_klinik_gfr_40_tek_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="HbA1c 8,2, eGFR 40 ml/dk"))

    gfr = tek_kural(yanit, "KLINIK_GFR")
    assert gfr.durum == "UYARI"
    assert "GFR < 45" in gfr.mesaj
    assert yanit.genel_durum == "UYARI"


@pytest.mark.parametrize("metin", ["HbA1c 8,2, eGFR 60 ml/dk", "HbA1c 8,2, eGFR 74 ml/dk"])
def test_klinik_gfr_normal_uyari_yok(motor, metin):
    yanit = motor.analiz_et(metformin_girdi(rapor_metni=metin))
    assert kurallar(yanit, "KLINIK_GFR") == []
    assert yanit.genel_durum == "UYGUN"


def test_klinik_statin_alt_yuksek(motor):
    # Rapora LDL eklendi: statin raporunda LDL yoksa artık KESINTI_RISKI (LAB_LDL) olurdu.
    yanit = motor.analiz_et(statin_girdi(rapor_metni="LDL 160, ALT 150 U/L, AST 40 U/L"))

    assert yanit.ilac_grubu == "GRUP_C_STATIN"
    assert tek_kural(yanit, "KLINIK_ALT").durum == "UYARI"
    assert kurallar(yanit, "KLINIK_AST") == []
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


def test_klinik_farkli_testler_ayri_uyari(motor):
    # ALT ve AST farklı test_name -> her biri kendi uyarısını üretir
    yanit = motor.analiz_et(statin_girdi(rapor_metni="LDL 160, ALT 150 U/L, AST 150 U/L"))
    assert tek_kural(yanit, "KLINIK_ALT").durum == "UYARI"
    assert tek_kural(yanit, "KLINIK_AST").durum == "UYARI"


def _uyari(test, op, deger, mesaj):
    return {"test_name": test, "operator": op, "value": deger, "message": mesaj}


@pytest.mark.parametrize(
    "uyarilar, degerler, beklenen_mesaj",
    [
        # "<" : en küçük eşik en ağır — JSON sırası ters de olsa
        ([_uyari("GFR", "<", 45, "U45"), _uyari("GFR", "<", 30, "U30")], {"GFR": 25}, "U30"),
        ([_uyari("GFR", "<", 30, "U30"), _uyari("GFR", "<", 45, "U45")], {"GFR": 25}, "U30"),
        # "<=" ile karışık
        ([_uyari("GFR", "<=", 45, "U45"), _uyari("GFR", "<=", 30, "U30")], {"GFR": 30}, "U30"),
        # ">" : en büyük eşik en ağır
        ([_uyari("ALT", ">", 120, "A120"), _uyari("ALT", ">", 300, "A300")], {"ALT": 350}, "A300"),
        ([_uyari("ALT", ">", 300, "A300"), _uyari("ALT", ">=", 120, "A120")], {"ALT": 350}, "A300"),
        # Yalnız biri tetiklenirse o döner
        ([_uyari("ALT", ">", 300, "A300"), _uyari("ALT", ">", 120, "A120")], {"ALT": 150}, "A120"),
        # Eşit eşik: katı operatör daha ağır
        ([_uyari("GFR", "<=", 30, "LE30"), _uyari("GFR", "<", 30, "LT30")], {"GFR": 25}, "LT30"),
    ],
)
def test_klinik_en_agir_esik_secimi_siradan_bagimsiz(uyarilar, degerler, beklenen_mesaj):
    sonuc = SutKuralMotoru._kontrol_klinik_uyarilar({"clinical_warnings": uyarilar}, degerler)
    assert len(sonuc) == 1
    assert sonuc[0].mesaj.endswith(beklenen_mesaj)


# --------------------------------------------------------------- Tanımsız ilaç
def test_tanimsiz_ilac(motor):
    yanit = motor.analiz_et(metformin_girdi(ilac_adi="Parol 500 mg"))

    assert yanit.ilac_grubu is None
    assert tek_kural(yanit, "ILAC_TANIMSIZ").durum == "UYARI"
    # Reçete düzeyindeki RECETE_GECERLILIK ilaç grubundan bağımsız, tanımsız ilaçta da çalışır.
    assert {s.kural_kodu for s in yanit.kural_sonuclari} == {
        "ICD_GECERLILIK", "RECETE_GECERLILIK", "ILAC_TANIMSIZ"}
    assert yanit.genel_durum == "UYARI"
    assert yanit.risk_seviyesi == "ORTA"


# -------------------------------------------------------- Genel durum önceliği
def _s(durum):
    return SutKuralSonuc(kural_kodu="X", kural_adi="X", durum=durum, mesaj="-")


@pytest.mark.parametrize(
    "durumlar, genel, risk",
    [
        (["UYGUN", "UYARI", "KESINTI_RISKI"], "KESINTI_RISKI", "YUKSEK"),
        (["KESINTI_RISKI"], "KESINTI_RISKI", "YUKSEK"),
        (["UYGUN", "UYARI", "UYARI"], "UYARI", "ORTA"),
        (["UYGUN", "UYGUN"], "UYGUN", "DUSUK"),
        ([], "UYGUN", "DUSUK"),
    ],
)
def test_genel_durum_onceligi(durumlar, genel, risk):
    yanit = SutKuralMotoru._yanit_olustur(None, {}, [_s(d) for d in durumlar])
    assert yanit.genel_durum == genel
    assert yanit.risk_seviyesi == risk


def test_kesinti_uyariyi_bastirir_uctan_uca(motor):
    # Yanlış tanı (KESINTI_RISKI) + HbA1c eşik altı (UYARI). Eskiden kesintiyi metformine yanlış
    # branş veriyordu; antidiyabetik grubunda branş kısıtı kalmadığı için tanı uyumsuzluğu kullanıldı.
    # Beklenti değişti: UYARI kaynağı eskiden "HbA1c yok"tu; HbA1c yokken artık kart üretilmediği
    # için eşik altı değer (6,5) kullanılıyor.
    yanit = motor.analiz_et(metformin_girdi(icd_kodu="I10", rapor_metni="HbA1c: 6,5"))
    assert tek_kural(yanit, "LAB_HBA1C").durum == "UYARI"
    assert {s.durum for s in yanit.kural_sonuclari} >= {"KESINTI_RISKI", "UYARI"}
    assert yanit.genel_durum == "KESINTI_RISKI"
    assert yanit.risk_seviyesi == "YUKSEK"


# --------------------------------------------------------- ICD normalizasyonu
def test_icd_normalizasyonu(motor):
    beklenen = motor.icd_sorgula("E11.6")
    assert beklenen is not None and beklenen[0] == "E11.6"
    assert motor.icd_sorgula("e11.6") == beklenen
    assert motor.icd_sorgula(" E116 ") == beklenen


def test_icd_normalizasyonu_analizde(motor):
    yanit = motor.analiz_et(metformin_girdi(icd_kodu=" e116 "))
    assert tek_kural(yanit, "ICD_GECERLILIK").durum == "UYGUN"
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"


# --------------------------------------------------------------- CSV yükleyici
def test_csv_bom_baslik(motor):
    # conftest'teki sahte CSV BOM'lu başlıkla yazıldı.
    assert len(motor.icd_sozlugu) == 6
    assert motor.icd_sorgula("M06.9")[1] == "Romatoid artrit, tanımlanmamış"


def test_csv_noktali_virgul_ayrac(tmp_path):
    yol = tmp_path / "icd_nv.csv"
    yol.write_text(
        "﻿icd_code;description\n"
        "E11.6;Tip 2 DM, komplikasyonlu\n"
        "I10;Hipertansiyon\n",
        encoding="utf-8",
    )
    m = SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)

    assert len(m.icd_sozlugu) == 2
    assert m.icd_sorgula("E11.6") == ("E11.6", "Tip 2 DM, komplikasyonlu")


# ------------------------------------------- ICD çakışmaları ve atlanan kayıtlar
CAKISMA_SATIRLARI = [
    ("M80.0", "Postmenapozal Osteoporoz, Patolojik Kırık İle"),
    ("M800", "Neoplazmlar Bşt"),                 # morfoloji grup başlığı
    ("M91.0", "Pelvisin Juvenil Osteokondrozu"),
    ("M910", "Trofoblastik Neoplazmlar"),        # morfoloji grup başlığı
    ("M8140/3", "Adenokarsinom Bşt"),            # morfoloji, davranış ekli
    ("M91-M94", "Kondropatiler"),                # aralık
    ("E10-E14", "Diyabetes Mellitüs"),           # aralık
    ("F95.1", "Kronik Motor Veya Vokal Tik Bozuklukları"),
    ("F95.l", "Kronik motor veya vokal tik şeklindeki bozukluklar"),  # l/1 hatası
    ("I10", "Esansiyel (primer) hipertansiyon"),
    ("M07.1*", "Mutilan artrit"),                # yıldızlı kayıt korunur
]


def _csv_yaz(yol, satirlar):
    icerik = ["﻿icd_code,description"] + [f'{k},"{a}"' for k, a in satirlar]
    yol.write_text("\n".join(icerik) + "\n", encoding="utf-8")
    return yol


@pytest.fixture(params=["normal", "ters"], ids=["csv_sirasi", "ters_sira"])
def cakisma_motoru(request, tmp_path):
    """Sonuç CSV sırasına bağlı olmamalı: aynı satırlar düz ve ters sırada denenir."""
    satirlar = CAKISMA_SATIRLARI if request.param == "normal" else CAKISMA_SATIRLARI[::-1]
    yol = _csv_yaz(tmp_path / "cakisma.csv", satirlar)
    return SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)


def test_cakisma_noktali_kod_dogru_aciklama(cakisma_motoru):
    assert cakisma_motoru.icd_sorgula("M80.0") == (
        "M80.0", "Postmenapozal Osteoporoz, Patolojik Kırık İle"
    )


def test_cakisma_noktasiz_yazim_icd10_kaydini_bulur(cakisma_motoru):
    # "M800" morfoloji kaydı değil, yedek eşleşmeyle M80.0 bulunmalı
    assert cakisma_motoru.icd_sorgula("M800") == cakisma_motoru.icd_sorgula("M80.0")
    assert cakisma_motoru.icd_sorgula(" m800 ")[0] == "M80.0"


def test_cakisma_m910_ve_m91_0_ayni_kayit(cakisma_motoru):
    beklenen = ("M91.0", "Pelvisin Juvenil Osteokondrozu")
    assert cakisma_motoru.icd_sorgula("M91.0") == beklenen
    assert cakisma_motoru.icd_sorgula("M910") == beklenen


def test_cakisma_i10_etkilenmez(cakisma_motoru):
    assert cakisma_motoru.icd_sorgula("I10") == ("I10", "Esansiyel (primer) hipertansiyon")
    assert cakisma_motoru.icd_sorgula("i10") == ("I10", "Esansiyel (primer) hipertansiyon")


def test_atlanan_kayitlar_raporlanir(cakisma_motoru):
    assert cakisma_motoru.atlanan_kayitlar == {"morfoloji": 3, "aralik": 2, "ocr_l1_hatasi": 1}
    assert cakisma_motoru.atlanan_kayit_sayisi == 6
    assert set(cakisma_motoru.icd_sozlugu) == {"M80.0", "M91.0", "F95.1", "I10", "M07.1*"}
    assert len(cakisma_motoru.icd_sozlugu) + cakisma_motoru.atlanan_kayit_sayisi == len(
        CAKISMA_SATIRLARI
    )


@pytest.mark.parametrize("kod", ["M8140/3", "M91-M94", "E10-E14", "F95.l", "F95.L"])
def test_atlanan_kayitlar_sorgulanamaz(cakisma_motoru, kod):
    assert cakisma_motoru.icd_sorgula(kod) is None


def test_atlanan_morfoloji_kodu_yedek_eslesmeyle_de_gelmez(cakisma_motoru):
    # "M8140/3" atlandı; noktasız yedek indeks yalnızca ICD-10 kodlarından kurulur
    assert all("/" not in k for k in cakisma_motoru._noktasiz_indeks)


def test_yildizli_kayit_tam_yazimla_bulunur(cakisma_motoru):
    assert cakisma_motoru.icd_sorgula("M07.1*") == ("M07.1*", "Mutilan artrit")


def test_belirsiz_noktasiz_yedek_tahmin_edilmez(tmp_path):
    # İki farklı ICD-10 kodu aynı noktasız biçime düşüyorsa yedek eşleşme yapılmaz
    yol = _csv_yaz(tmp_path / "belirsiz.csv", [("A01.23", "Birinci"), ("A012.3", "İkinci")])
    m = SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)
    assert m.icd_sorgula("A01.23") == ("A01.23", "Birinci")
    assert m.icd_sorgula("A012.3") == ("A012.3", "İkinci")
    assert m.icd_sorgula("A0123") is None


# ------------------------------------------------------------- Yıldız yedeği
YILDIZ_SATIRLARI = [
    ("M09.1*", "Juvenil artrit, Crohn hastalığında"),   # yalnızca yıldızlı kayıt var
    ("M07.1", "Artritis Mutilans"),                      # yıldızsız kopya da var
    ("M07.1*", "Artritis mutilans (L40.5)"),
    ("A01.23*", "Belirsiz-1"),                            # aynı noktasız biçime düşen
    ("A012.3*", "Belirsiz-2"),                            # iki yıldızlı kayıt
    ("I10", "Esansiyel (primer) hipertansiyon"),
]


@pytest.fixture
def yildiz_motoru(tmp_path):
    yol = _csv_yaz(tmp_path / "yildiz.csv", YILDIZ_SATIRLARI)
    return SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)


def _icd_kurali(motor, kod):
    yanit = motor.analiz_et(metformin_girdi(icd_kodu=kod, ilac_adi="Parol 500 mg"))
    return tek_kural(yanit, "ICD_GECERLILIK"), yanit


@pytest.mark.parametrize("kod", ["M09.1", "m09.1", " M091 "])
def test_yildiz_yedegi_yalniz_yildizli_kayit_varken(yildiz_motoru, kod):
    kayit = yildiz_motoru.icd_sorgula(kod)
    assert kayit == ("M09.1*", "Juvenil artrit, Crohn hastalığında")
    assert SutKuralMotoru.yildizli_kod_mu(kayit)

    # Eskiden yıldızlı kayıtla eşleşme UYARI veriyordu. Eczacıya göre hekimler yalnızca kodu
    # girer ve yıldız sembolünün kesinti açısından önemi yoktur: artık UYGUN, yıldız bilgi olarak.
    sonuc, yanit = _icd_kurali(yildiz_motoru, kod)
    assert sonuc.durum == "UYGUN"
    assert sonuc.mesaj == (
        "M09.1* - Juvenil artrit, Crohn hastalığında "
        "(bilgi: eşleşen kayıt yıldızlı belirti kodudur)."
    )
    assert yanit.genel_durum == "UYARI"  # Parol tanımsız ilaç: ILAC_TANIMSIZ UYARI


def test_yildizsiz_kopyasi_olan_kod_degismez(yildiz_motoru):
    assert yildiz_motoru.icd_sorgula("M07.1") == ("M07.1", "Artritis Mutilans")
    assert not SutKuralMotoru.yildizli_kod_mu(yildiz_motoru.icd_sorgula("M07.1"))

    sonuc, _ = _icd_kurali(yildiz_motoru, "M07.1")
    assert sonuc.durum == "UYGUN"
    assert sonuc.mesaj == "M07.1 - Artritis Mutilans"


def test_yildizli_kod_birebir_yazilinca_bulunur(yildiz_motoru):
    assert yildiz_motoru.icd_sorgula("M07.1*") == ("M07.1*", "Artritis mutilans (L40.5)")
    # Yıldızlı kayıt birebir yazılınca da UYGUN (eskiden UYARI; yukarıdaki nedenle değişti)
    sonuc, _ = _icd_kurali(yildiz_motoru, "M07.1*")
    assert sonuc.durum == "UYGUN"
    assert "yıldızlı belirti kodudur" in sonuc.mesaj


@pytest.mark.parametrize("kod", ["X99.9", "X99.9*", "M09.2"])
def test_olmayan_kod_hala_kesinti(yildiz_motoru, kod):
    assert yildiz_motoru.icd_sorgula(kod) is None
    sonuc, yanit = _icd_kurali(yildiz_motoru, kod)
    assert sonuc.durum == "KESINTI_RISKI"
    assert yanit.genel_durum == "KESINTI_RISKI"


def test_yildiz_yedegi_tek_kayda_gitmiyorsa_bulunmaz(yildiz_motoru):
    # "A0123*" iki farklı yıldızlı kayda düşüyor -> tahmin edilmez
    assert yildiz_motoru.icd_sorgula("A0123") is None
    assert yildiz_motoru.icd_sorgula("A01.23") == ("A01.23*", "Belirsiz-1")
    assert yildiz_motoru.icd_sorgula("A012.3") == ("A012.3*", "Belirsiz-2")


def test_yildiz_yedegi_ilac_tani_uyumunu_bozmaz(yildiz_motoru):
    # M07.1* romatoloji öneklerinde (M07) -> ilaç-tanı uyumu yine UYGUN
    yanit = yildiz_motoru.analiz_et(adalimumab_girdi(icd_kodu="M07.1*"))
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"
    assert tek_kural(yanit, "ICD_GECERLILIK").durum == "UYGUN"


def test_yildizli_kod_mu_none():
    assert SutKuralMotoru.yildizli_kod_mu(None) is False


def test_bos_kodlu_satir_yok_sayilir(tmp_path):
    # Boş kod geçerli bir kayıt değildir; atlanan kategorilerinden birine de sayılmaz.
    yol = _csv_yaz(tmp_path / "bos.csv", [("", "Kodsuz satır"), ("I10", "Hipertansiyon")])
    m = SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)
    assert set(m.icd_sozlugu) == {"I10"}
    assert m.atlanan_kayit_sayisi == 0


def test_sahte_csv_hicbir_kayit_atlanmaz(motor):
    assert motor.atlanan_kayit_sayisi == 0


def test_csv_dosyasi_yok(tmp_path):
    with pytest.raises(FileNotFoundError):
        SutKuralMotoru(csv_yolu=tmp_path / "yok.csv", kural_yolu=GERCEK_KURAL_YOLU)


def test_kural_dosyasi_yok(sahte_csv, tmp_path):
    with pytest.raises(FileNotFoundError):
        SutKuralMotoru(csv_yolu=sahte_csv, kural_yolu=tmp_path / "yok.json")

"""demo_senaryolari.py: 10 sentetik DEMO hastasının beklenen sonuçları GERÇEK kural dosyalarıyla
doğrulanır (kopya/değiştirilmiş kural yok). SENTETİK VERİ, ağ yok, bellek içi SQLite."""
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import demo_senaryolari as demo
import main
import seed_sentetik
from db import HastaDeposu, Patient, Prescription, tablolari_olustur, veritabani_motoru
from rule_engine import SutKuralMotoru
from schemas import HASTA_KODU_DESENI, ReceteGirdi
from veri_kaynagi import SahteMedulaKaynagi

SENARYOLAR = {s["kod"]: s for s in demo.SENARYOLAR}


@pytest.fixture
def engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


@pytest.fixture(scope="module")
def gercek_motor():
    return SutKuralMotoru(csv_yolu=main.CSV_YOLU, kural_yolu=main.KURAL_YOLU)


def _sayilar(engine):
    with Session(engine) as o:
        return (o.scalar(select(func.count()).select_from(Patient)),
                o.scalar(select(func.count()).select_from(Prescription)))


def _analiz(motor, engine, kod):
    return motor.analiz_et(ReceteGirdi(**SENARYOLAR[kod]["recete"]),
                           gecmis_kaynagi=HastaDeposu(engine).ilac_gecmisi)


def _kart(yanit, kod):
    kartlar = [s for s in yanit.kural_sonuclari if s.kural_kodu == kod]
    assert len(kartlar) == 1, f"{kod} kartı yok/çok"
    return kartlar[0]


# ------------------------------------------------------------------ Beklenen sonuçlar
@pytest.mark.parametrize("kod", demo.DEMO_KODLARI)
def test_senaryo_beklenen_sonucu_verir(gercek_motor, engine, kod):
    demo.yukle(engine)
    s = SENARYOLAR[kod]
    y = _analiz(gercek_motor, engine, kod)
    assert y.genel_durum == s["beklenen"]
    kart_kodu, kart_durumu = s["kart"]
    assert _kart(y, kart_kodu).durum == kart_durumu
    gecmis = _kart(y, "HASTA_GECMIS")  # geçmiş veritabanından okundu
    assert gecmis.durum == "UYGUN" and f"{len(s['gecmis'])} ilaç kaydı alındı" in gecmis.mesaj


@pytest.mark.parametrize("kod", ["DEMO-03", "DEMO-04", "DEMO-05", "DEMO-06"])
def test_istenen_kesinti_senaryolari_kesinti(gercek_motor, engine, kod):
    demo.yukle(engine)
    assert _analiz(gercek_motor, engine, kod).genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("kod", ["DEMO-01", "DEMO-09"])
def test_uygun_senaryoda_tek_uyari_kontrol_kapsami(gercek_motor, engine, kod):
    # Genel UYGUN çıkmıyor: tek UYARI tanım eksikliğinden (KONTROL_KAPSAMI); diğer her kart UYGUN
    demo.yukle(engine)
    y = _analiz(gercek_motor, engine, kod)
    assert [s.kural_kodu for s in y.kural_sonuclari if s.durum != "UYGUN"] == ["KONTROL_KAPSAMI"]


def test_kural_kapali_senaryolar_bildirilen_sonucu_verir(gercek_motor, engine):
    """7 ve 8 istenen sonucu VERMEZ (kural kapalı, kural değiştirilmedi): bu test o durumu belgeler."""
    demo.yukle(engine)
    y7 = _analiz(gercek_motor, engine, "DEMO-07")
    assert not [s for s in y7.kural_sonuclari if s.kural_kodu == "ONCEKI_ILAC"]
    y8 = _analiz(gercek_motor, engine, "DEMO-08")
    assert not [s for s in y8.kural_sonuclari if s.kural_kodu == "ILAC_COZUMLEME"]
    assert gercek_motor.kural_seti["ilac_cozumleme"]["aktif"] is False
    assert not any(g.get("previous_medication_required") for g in gercek_motor.kural_seti["drug_groups"])


def test_uc_noktadan_json_ile_ayni_sonuc(engine):
    demo.yukle(engine)
    depo = HastaDeposu(engine)
    main.app.dependency_overrides.update({
        main.get_hasta_deposu: lambda: depo, main.get_veri_kaynagi: lambda: None,
        main.get_ek4a_deposu: lambda: None, main.get_istatistik_deposu: lambda: None})
    try:
        with TestClient(main.app) as c:
            for s in demo.SENARYOLAR:
                y = c.post("/api/v1/recete-analiz", json=s["recete"])
                assert y.status_code == 200, s["kod"]
                assert y.json()["genel_durum"] == s["beklenen"], s["kod"]
    finally:
        main.app.dependency_overrides.clear()


def test_medula_sahte_modda_demo_gecmisi_yok():
    # Belgelenen kısıt: MEDULA_MOD=sahte iken geçmiş sahte kaynaktan gelir, DEMO hastaları orada yok
    assert SahteMedulaKaynagi().gecmis_kaynagi()("DEMO-01") is None


# ------------------------------------------------------------------ Veri güvenliği
def test_demo_verisi_sentetik_ve_desene_uygun():
    for sira, s in enumerate(demo.SENARYOLAR, start=1):
        satir = demo._hasta_satiri(sira)
        assert satir["patient_code"] == s["kod"] and re.fullmatch(HASTA_KODU_DESENI, s["kod"])
        assert satir["tc_no_masked"].startswith("0") and len(satir["tc_no_masked"]) == 11
        assert satir["is_synthetic"] is True
        g = ReceteGirdi(**s["recete"])
        assert g.hasta_kodu == s["kod"] and g.gecmis_ilaclar == []  # geçmiş veritabanından gelir
    assert len(set(demo.DEMO_KODLARI)) == 10


# ------------------------------------------------------------------ Yükleme
def test_tekrar_yukleme_cift_kayit_olusturmaz(engine):
    ilk = demo.yukle(engine)
    assert ilk == {"eklenen_hasta": 10, "atlanan_hasta": 0, "recete": 10}
    sayilar = _sayilar(engine)
    assert demo.yukle(engine) == {"eklenen_hasta": 0, "atlanan_hasta": 10, "recete": 0}
    assert _sayilar(engine) == sayilar == (10, 10)


def test_eksik_demo_hastasi_tamamlanir(engine):
    demo.yukle(engine)
    with Session(engine) as o, o.begin():
        hid = o.scalar(select(Patient.patient_id).where(Patient.patient_code == "DEMO-04"))
        o.query(Prescription).filter(Prescription.patient_id == hid).delete()
        o.query(Patient).filter(Patient.patient_id == hid).delete()
    assert demo.yukle(engine)["eklenen_hasta"] == 1 and _sayilar(engine) == (10, 10)


def test_sifirla_yalnizca_demo_hastalarini_siler(engine):
    seed = seed_sentetik.yukle(engine)
    demo.yukle(engine)
    with Session(engine) as o:
        seed_receteleri = sorted(o.execute(select(Prescription.ilac_adi, Prescription.prescription_days)
                                           .join(Patient).where(Patient.patient_code.like("HASTA-%"))).all())
    # Bir DEMO geçmişini boz: sıfırlama onu baştan yazmalı (SQLite silinen id'yi yeniden kullanır,
    # bu yüzden id yerine içerikle doğrulanır)
    with Session(engine) as o, o.begin():
        o.query(Prescription).filter(Prescription.patient_id.in_(_demo_idleri(engine))).update(
            {"prescription_days": 999}, synchronize_session=False)
    assert demo.yukle(engine, sifirla=True) == {"eklenen_hasta": 10, "atlanan_hasta": 0, "recete": 10}
    assert HastaDeposu(engine).ilac_gecmisi("DEMO-07")[0].kullanim_gun == 28
    assert _sayilar(engine) == (seed["hasta"] + 10, seed["recete"] + 10)
    with Session(engine) as o:
        assert sorted(o.execute(select(Prescription.ilac_adi, Prescription.prescription_days)
                                .join(Patient).where(Patient.patient_code.like("HASTA-%"))).all()) == seed_receteleri


def _demo_idleri(engine):
    with Session(engine) as o:
        return set(o.scalars(select(Patient.patient_id).where(Patient.patient_code.in_(demo.DEMO_KODLARI))))


def test_sifirla_bos_veritabaninda_yukler(engine):
    assert demo.yukle(engine, sifirla=True)["eklenen_hasta"] == 10


def test_ayni_kodla_sentetik_olmayan_kayit_varsa_dokunmaz(engine):
    with Session(engine) as o, o.begin():
        o.add(Patient(patient_code="DEMO-02", tc_no_masked="00000000099", is_synthetic=False))
    for sifirla in (False, True):
        with pytest.raises(RuntimeError, match="sentetik olmayan"):
            demo.yukle(engine, sifirla=sifirla)
    assert _sayilar(engine) == (1, 0)


# ------------------------------------------------------------------ Komut satırı ve MD
def test_md_dosyasi_guncel():
    assert demo.MD_YOLU.read_text(encoding="utf-8") == demo.md_uret() + "\n"


def test_md_tablosu_tum_senaryolari_icerir():
    md = demo.md_uret()
    for s in demo.SENARYOLAR:
        assert f"`{s['kod']}`" in md
    assert "SENTETİK VERİ" in md and "tamamen yapaydır" in md
    assert md.count("```json") == 10


def test_main_database_url_yoksa_1(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert demo.main([]) == 1
    assert "DATABASE_URL tanımlı değil" in capsys.readouterr().err


def test_main_yukler_ve_adresi_yazmaz(monkeypatch, tmp_path, capsys):
    yol = tmp_path / "demo.db"
    url = f"sqlite:///{yol.as_posix()}"
    e = veritabani_motoru(url)
    tablolari_olustur(e)
    e.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    assert demo.main([]) == 0
    assert demo.main([]) == 0
    assert demo.main(["--sifirla"]) == 0
    cikti = capsys.readouterr()
    assert "10 hasta eklendi" in cikti.out and "0 hasta eklendi, 10 zaten vardı" in cikti.out
    assert str(yol) not in cikti.out + cikti.err and "sqlite" not in cikti.out + cikti.err


def test_main_cakismada_2(monkeypatch, tmp_path, capsys):
    url = f"sqlite:///{(tmp_path / 'c.db').as_posix()}"
    e = veritabani_motoru(url)
    tablolari_olustur(e)
    with Session(e) as o, o.begin():
        o.add(Patient(patient_code="DEMO-01", tc_no_masked="00000000077", is_synthetic=False))
    e.dispose()
    monkeypatch.setenv("DATABASE_URL", url)
    assert demo.main([]) == 2
    assert "sentetik olmayan" in capsys.readouterr().err


def test_main_md_yazar(monkeypatch, tmp_path):
    hedef = tmp_path / "DEMO.md"
    monkeypatch.setattr(demo, "MD_YOLU", hedef)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert demo.main(["--md"]) == 0
    assert hedef.read_bytes() == (demo.md_uret() + "\n").encode("utf-8")

"""Medula veri kaynağı soyutlaması ve sahte kaynak. YALNIZCA SENTETİK VERİ; gerçek bağlantı yok."""
import ast
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import main
import seed_sentetik
import veri_kaynagi as vk
from db import AuditLog, HastaDeposu, tablolari_olustur, veritabani_motoru
from rule_engine import GecmisKaynagiHatasi
from schemas import GecmisIlac, ReceteGirdi
from tests.test_api import GECERLI_ISTEK
from tests.test_rule_engine import adalimumab_girdi, kurallar, metformin_girdi, tek_kural

PROJE = Path(__file__).resolve().parent.parent
RECETE_URL = "/api/v1/medula/recete"


def recete(c, no):
    # Numara gövdede (URL'de değil: erişim günlüğüne düşmesin). CSRF başlığı AUTH açıkken POST için zorunlu.
    return c.post(RECETE_URL, json={"recete_no": no}, headers={"X-Requested-With": "test"})


@pytest.fixture
def sahte():
    return vk.SahteMedulaKaynagi()


class BozukKaynak(vk.VeriKaynagi):
    ad = "bozuk"

    def hasta_gecmisi(self, hasta_kodu):
        raise vk.VeriKaynagiHatasi("Kaynağa ulaşılamadı.")

    def recete_getir(self, recete_no):
        raise vk.VeriKaynagiHatasi("Kaynağa ulaşılamadı.")


def _istemci(motor, kaynak):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    if kaynak is not None:
        main.app.dependency_overrides[main.get_veri_kaynagi] = lambda: kaynak
    return TestClient(main.app)


@pytest.fixture
def kapali_c(motor):
    with _istemci(motor, None) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def sahte_c(motor, sahte):
    with _istemci(motor, sahte) as c:
        yield c
    main.app.dependency_overrides.clear()


# ------------------------------------------------------------------ Soyut sınıf
def test_soyut_sinif_dogrudan_olusturulamaz():
    with pytest.raises(TypeError):
        vk.VeriKaynagi()

    class Eksik(vk.VeriKaynagi):
        def hasta_gecmisi(self, hasta_kodu):
            return []

    with pytest.raises(TypeError):  # recete_getir tanımlı değil
        Eksik()


def test_hata_turu_kural_motorunun_beklentisine_uyar():
    assert issubclass(vk.VeriKaynagiHatasi, GecmisKaynagiHatasi)


# -------------------------------------------------------------------- MEDULA_MOD
@pytest.mark.parametrize("deger", [None, "", "kapali", " KAPALI "])
def test_mod_kapali_varsayilan(monkeypatch, deger):
    if deger is not None:
        monkeypatch.setenv("MEDULA_MOD", deger)
    assert vk.veri_kaynagi_ortamdan() is None
    assert main.get_veri_kaynagi() is None


def test_mod_sahte(monkeypatch):
    monkeypatch.setenv("MEDULA_MOD", "sahte")
    assert isinstance(main.get_veri_kaynagi(), vk.SahteMedulaKaynagi)


@pytest.mark.parametrize("deger", ["gercek", "canli", "medula", "sgk"])
def test_gecersiz_mod_acilista_hata(monkeypatch, motor, deger):
    monkeypatch.setenv("MEDULA_MOD", deger)
    with pytest.raises(RuntimeError, match="Gerçek Medula/SGK bağlantısı bu sürümde yoktur"):
        vk.veri_kaynagi_ortamdan()
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with pytest.raises(RuntimeError, match="MEDULA_MOD"):
        with TestClient(main.app):
            pass
    main.app.dependency_overrides.clear()


# ------------------------------------------------------------------ Sahte kaynak
def test_sahte_gecmis_veritabani_deposuyla_ayni():
    # Sahte kaynak seed_sentetik ile aynı veriyi verir: DB'ye yüklenmiş halinden okunanla eşit
    e = veritabani_motoru("sqlite://")
    try:
        tablolari_olustur(e)
        seed_sentetik.yukle(e)
        depo, sahte = HastaDeposu(e), vk.SahteMedulaKaynagi()
        for h in seed_sentetik.sentetik_veri_uret():
            kod = h["patient_code"]
            assert sahte.gecmis_kaynagi()(kod) == depo.ilac_gecmisi(kod), kod
    finally:
        e.dispose()


def test_sahte_gecmis_kayitlari(sahte):
    kayitlar = sahte.hasta_gecmisi(" hasta-0001 ")
    assert kayitlar and all(isinstance(k, vk.GecmisKayit) for k in kayitlar)
    assert kayitlar[0].gecmis_ilac() == GecmisIlac(ilac_adi=kayitlar[0].ilac_adi, kullanim_gun=kayitlar[0].kullanim_gun)


@pytest.mark.parametrize("kod", ["HASTA-9999", "HASTA-0000", "12345678901"])
def test_sahte_bilinmeyen_hasta(sahte, kod):
    with pytest.raises(vk.KayitBulunamadi) as hata:
        sahte.hasta_gecmisi(kod)
    assert kod not in str(hata.value)
    assert sahte.gecmis_kaynagi()(kod) is None  # kural motoru sözleşmesi: yoksa None


def test_sahte_recete(sahte):
    r = sahte.recete_getir(" snt-0001 ")
    assert (r.recete_no, r.hasta_kodu, r.ilac_adi, r.icd_kodu, r.sentetik) == (
        "SNT-0001", "HASTA-0001", "Metformin 1000 mg tablet", "E11.6", True)
    assert "Metformin" not in repr(r) and "HASTA" not in repr(r)
    assert sahte.recete_getir("SNT-0005").ek_tani_kodlari == ("E11.6",)


@pytest.mark.parametrize("no", ["SNT-9999", "SNT-1", "1234567890", "snt-0001x", "' OR 1=1 --"])
def test_sahte_bilinmeyen_recete(sahte, no):
    with pytest.raises(vk.KayitBulunamadi) as hata:
        sahte.recete_getir(no)
    assert no.strip() not in str(hata.value)


def test_sahte_veri_yalnizca_sentetik(sahte):
    for r in sahte._receteler.values():
        assert re.fullmatch(r"SNT-\d{4}", r.recete_no) and re.fullmatch(r"HASTA-\d{4}", r.hasta_kodu)
        assert r.sentetik is True
    assert all(re.fullmatch(r"HASTA-\d{4}", k) for k in sahte._gecmis)


# ------------------------------------------------------------ Kural motoru ile
def test_motor_sahte_kaynakla_degismeden_calisir(motor, sahte):
    yanit = motor.analiz_et(adalimumab_girdi(hasta_kodu="HASTA-0001"), gecmis_kaynagi=sahte.gecmis_kaynagi())
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYGUN"


def test_motor_kaynak_hatasinda_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(hasta_kodu="HASTA-0001"), gecmis_kaynagi=BozukKaynak().gecmis_kaynagi())
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYARI"
    assert "alınamadı" in tek_kural(yanit, "HASTA_GECMIS").mesaj


def test_sahte_receteden_analiz(motor, sahte):
    r = sahte.recete_getir("SNT-0001")
    girdi = ReceteGirdi(ilac_adi=r.ilac_adi, icd_kodu=r.icd_kodu, hekim_brans=r.hekim_brans,
                        doz_semasi=r.doz_semasi, kutu_adedi=r.kutu_adedi, recete_tarihi=r.recete_tarihi,
                        teslim_tarihi=r.recete_tarihi, hasta_kodu=r.hasta_kodu)
    yanit = motor.analiz_et(girdi, gecmis_kaynagi=sahte.gecmis_kaynagi())
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYGUN"


# ------------------------------------------------------------------------- API
def test_api_kapaliyken_eski_davranis(kapali_c):
    y = recete(kapali_c, "SNT-0001")
    assert y.status_code == 404 and y.json() == {"detail": "Medula veri kaynağı kapalı."}
    govde = kapali_c.post("/api/v1/recete-analiz", json={**GECERLI_ISTEK, "hasta_kodu": "HASTA-0001"}).json()
    hasta = [k for k in govde["kural_sonuclari"] if k["kural_kodu"] == "HASTA_GECMIS"][0]
    assert hasta["durum"] == "UYARI" and "yapılandırılmadığı" in hasta["mesaj"]


def test_api_sahte_recete(sahte_c):
    y = recete(sahte_c, "snt-0002")
    assert y.status_code == 200
    assert y.json() == {
        "kaynak": "sahte", "sentetik": True, "recete_no": "SNT-0002", "hasta_kodu": "HASTA-0002",
        "ilac_adi": "Atorvastatin 20 mg tablet", "icd_kodu": "E78", "ek_tani_kodlari": [],
        "hekim_brans": "Kardiyoloji", "recete_tarihi": "2026-11-02", "doz_semasi": "1*1", "kutu_adedi": 1,
    }


def test_api_sahte_bulunamayan_recete_kodu_geri_yazmaz(sahte_c):
    y = recete(sahte_c, "SNT-7777")
    assert y.status_code == 404 and y.json() == {"detail": "Reçete bulunamadı."}
    assert "SNT-7777" not in y.text
    uzun = recete(sahte_c, "GIZLINO" + "A" * 40)
    assert uzun.status_code == 422 and "GIZLINO" not in uzun.text  # 422 girilen değeri geri yazmaz
    assert sahte_c.get(RECETE_URL + "/SNT-0001").status_code in (404, 405)  # numara URL'de kabul edilmez


def test_api_sahte_analizde_gecmis_kaynagi(sahte_c):
    govde = sahte_c.post("/api/v1/recete-analiz", json={**GECERLI_ISTEK, "hasta_kodu": "HASTA-0001"}).json()
    hasta = [k for k in govde["kural_sonuclari"] if k["kural_kodu"] == "HASTA_GECMIS"][0]
    assert hasta["durum"] == "UYGUN"


def test_api_kaynak_hatasi_503(motor):
    with _istemci(motor, BozukKaynak()) as c:
        y = recete(c, "SNT-0001")
        assert y.status_code == 503 and y.json() == {"detail": "Veri kaynağına ulaşılamadı."}
    main.app.dependency_overrides.clear()


def test_api_auth_aciksa_korumali(motor, sahte):
    from tests.test_auth import Saat, hizli_hasher
    from auth import KimlikDeposu

    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    depo = KimlikDeposu(e, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"t")
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: depo
    try:
        with _istemci(motor, sahte) as c:
            y = recete(c, "SNT-0001")
            assert y.status_code == 401 and y.json() == {"detail": "Oturum gerekli."}
    finally:
        main.app.dependency_overrides.clear()
        e.dispose()


# ------------------------------------------------------------------- Gizlilik
GIZLI_DEGERLER = ["HASTA-0001", "HASTA-0002", "SNT-0001", "SNT-0002", "Metformin", "Atorvastatin", "E11.6", "E78"]


def test_log_ve_auditte_hasta_recete_ilac_tani_yok(motor, sahte, caplog, monkeypatch):
    from tests.test_auth import CSRF, ECZANE, EMAIL, SIFRE, Saat, hizli_hasher
    from auth import KimlikDeposu

    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("MEDULA_MOD", "sahte")
    vk.veri_kaynagi_ortamdan()  # açılış logu
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    depo = KimlikDeposu(e, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"t")
    depo.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: depo
    try:
        main.app.dependency_overrides[main.get_motor] = lambda: motor
        main.app.dependency_overrides[main.get_veri_kaynagi] = lambda: sahte
        with TestClient(main.app, base_url="https://testserver") as c:
            c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": SIFRE}, headers=CSRF)
            assert recete(c, "SNT-0001").status_code == 200
            assert recete(c, "SNT-0002").status_code == 200
            assert recete(c, "SNT-0003").status_code == 200
            c.post("/api/v1/recete-analiz", headers=CSRF,
                   json={**GECERLI_ISTEK, "hasta_kodu": "HASTA-0001"})
        for gizli in GIZLI_DEGERLER:
            assert gizli not in caplog.text, gizli
        with e.connect() as b:
            satirlar = repr(b.execute(select(AuditLog)).all())
        for gizli in GIZLI_DEGERLER:
            assert gizli not in satirlar, gizli
    finally:
        main.app.dependency_overrides.clear()
        e.dispose()


def test_audit_log_semasi_degismedi():
    assert set(AuditLog.__table__.columns.keys()) == {"id", "at", "user_id", "event", "ip_hash"}


# ------------------------------------------------------ Güvenlik sınırları
YASAK_MODULLER = {"requests", "httpx", "urllib", "urllib3", "http", "socket", "aiohttp", "selenium",
                  "playwright", "pyppeteer", "pyautogui", "pytesseract", "PIL", "cv2", "mss", "zeep",
                  "suds", "getpass", "subprocess", "ftplib", "smtplib", "telnetlib"}


def test_veri_kaynagi_baglanti_kazima_ocr_kodu_icermez():
    kaynak = (PROJE / "veri_kaynagi.py").read_text(encoding="utf-8")
    agac = ast.parse(kaynak)
    moduller = set()
    for dugum in ast.walk(agac):
        if isinstance(dugum, ast.Import):
            moduller |= {a.name.split(".")[0] for a in dugum.names}
        elif isinstance(dugum, ast.ImportFrom) and dugum.module:
            moduller.add(dugum.module.split(".")[0])
    assert not (moduller & YASAK_MODULLER), moduller & YASAK_MODULLER
    kod = re.sub(r'""".*?"""|#.*', "", kaynak, flags=re.S)  # açıklamalar hariç
    for yasak in ("http://", "https://", "password", "sifre", "şifre", "kullanici_adi", "input(", "token"):
        assert yasak not in kod.lower(), yasak


def test_medula_kimlik_bilgisi_alani_yok():
    from schemas import ReceteKaydiYaniti

    alanlar = set(ReceteKaydiYaniti.model_fields) | {f for f in vk.ReceteKaydi.__dataclass_fields__}
    assert not any(re.search(r"sifre|password|kullanici|tc|kimlik", a) for a in alanlar)

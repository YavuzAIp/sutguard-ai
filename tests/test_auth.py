"""
Kimlik doğrulama testleri — YALNIZCA SENTETİK VERİ (ornek.test alan adı, uydurma eczane).
PostgreSQL gerekmez: SQLite bellek içi. Saat elle ilerletilir; argon2id düşük maliyetle çalışır.
"""
import hashlib
import inspect as pyinspect
import logging
import re
from datetime import datetime, timedelta

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

import kullanici_olustur
import main
from auth import (
    CEREZ_ADI,
    HATALI_GIRIS_MESAJI,
    KimlikDeposu,
    KimlikHatasi,
    belirtec_ozeti,
    kimlik_deposu_ortamdan,
)
from db import AuditLog, AuthSession, Base, User, tablolari_olustur, veritabani_motoru
from tests.test_api import GECERLI_ISTEK

SIFRE = "sentetik-test-sifresi-1"
YENI_SIFRE = "yeni-sentetik-sifre-22"
YANLIS = "yanlis-sentetik-sifre-3"
EMAIL = "eczaci@ornek.test"
ECZANE = {"ad": "Sentetik Test Eczanesi", "eczaci_adi": "Sentetik Eczacı",
          "il_ilce": "Test / Deneme", "telefon": "0000000000"}
CSRF = {"X-Requested-With": "test"}


def hizli_hasher(**ek) -> PasswordHasher:
    # Varsayılan tür argon2id; testler yavaşlamasın diye düşük maliyet
    return PasswordHasher(**{"time_cost": 1, "memory_cost": 1024, "parallelism": 1, **ek})


class Saat:
    def __init__(self):
        self.t = datetime(2026, 11, 8, 9, 0, 0)

    def __call__(self):
        return self.t

    def ilerle(self, **sure):
        self.t += timedelta(**sure)


@pytest.fixture
def saat():
    return Saat()


@pytest.fixture
def kimlik_engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


@pytest.fixture
def kimlik(kimlik_engine, saat):
    depo = KimlikDeposu(kimlik_engine, hasher=hizli_hasher(), saat=saat, ip_anahtari=b"test-anahtari")
    depo.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    return depo


def _istemci(motor, kimlik):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: kimlik
    # https: Secure çerezler httpx çerez kavanozunda saklansın
    return TestClient(main.app, base_url="https://testserver")


@pytest.fixture
def ac(motor, kimlik):
    """AUTH açık istemci."""
    with _istemci(motor, kimlik) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def kapali(motor):
    """AUTH_AKTIF=0 (varsayılan) istemci."""
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def giris(c, email=EMAIL, sifre=SIFRE):
    return c.post("/api/v1/auth/giris", json={"email": email, "sifre": sifre}, headers=CSRF)


def olaylar(engine):
    with engine.connect() as b:
        return [r.event for r in b.execute(select(AuditLog.event).order_by(AuditLog.id))]


# ------------------------------------------------------------------- Giriş
def test_basarili_giris_ve_ben(ac):
    y = giris(ac)
    assert y.status_code == 200 and y.json() == {"mesaj": "Giriş başarılı."}
    ben = ac.get("/api/v1/auth/ben")
    assert ben.status_code == 200
    assert ben.json() == {"eczane_adi": "Sentetik Test Eczanesi", "email": EMAIL}


def test_email_harf_ve_bosluk_duyarsiz(ac):
    assert giris(ac, email="  Eczaci@ORNEK.test ").status_code == 200


def test_cerez_bayraklari(ac):
    cerez = giris(ac).headers["set-cookie"]
    parcalar = [p.strip().lower() for p in cerez.split(";")]
    assert parcalar[0].startswith(CEREZ_ADI + "=")
    assert len(parcalar[0].split("=", 1)[1]) >= 43  # token_urlsafe(32)
    for bayrak in ("httponly", "secure", "samesite=lax", "path=/", "max-age=43200"):
        assert bayrak in parcalar, bayrak


def test_cookie_secure_0_yerel_http(ac, monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "0")
    parcalar = [p.strip().lower() for p in giris(ac).headers["set-cookie"].split(";")]
    assert "secure" not in parcalar and "httponly" in parcalar and "samesite=lax" in parcalar


def test_hatali_sifre_ve_olmayan_email_ayni_yanit(ac):
    a = giris(ac, sifre=YANLIS)
    b = giris(ac, email="olmayan@ornek.test")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() == {"detail": HATALI_GIRIS_MESAJI}
    assert "set-cookie" not in a.headers and "set-cookie" not in b.headers


def test_olmayan_emailde_de_sifre_ozeti_dogrulanir(kimlik_engine, saat):
    class SayanHasher(PasswordHasher):
        sayac = 0

        def verify(self, ozet, sifre):
            SayanHasher.sayac += 1
            return super().verify(ozet, sifre)

    depo = KimlikDeposu(kimlik_engine, hasher=SayanHasher(time_cost=1, memory_cost=1024, parallelism=1), saat=saat)
    depo.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    assert depo.giris("olmayan@ornek.test", SIFRE, "1.2.3.4") is None
    assert SayanHasher.sayac == 1  # var olmayan e-postada da bir argon2 doğrulaması
    assert depo.giris(EMAIL, YANLIS, "1.2.3.4") is None
    assert SayanHasher.sayac == 2


def test_pasif_kullanici_ayni_yanit(ac, kimlik_engine):
    with kimlik_engine.begin() as b:
        b.execute(update(User).values(is_active=False))
    y = giris(ac)
    assert y.status_code == 401 and y.json() == {"detail": HATALI_GIRIS_MESAJI}


def test_oturum_kullanici_pasif_olunca_gecersiz(ac, kimlik_engine):
    giris(ac)
    with kimlik_engine.begin() as b:
        b.execute(update(User).values(is_active=False))
    assert ac.get("/api/v1/auth/ben").status_code == 401


# ------------------------------------------------------------ Kaba kuvvet
def test_bes_hatadan_sonra_kilit_ve_sure_bitince_acilir(ac, saat, kimlik_engine):
    for _ in range(5):
        assert giris(ac, sifre=YANLIS).status_code == 401
    # Kilitliyken doğru şifre de aynı yanıtı alır (kilit dışarıya ayırt edilmez)
    y = giris(ac)
    assert y.status_code == 401 and y.json() == {"detail": HATALI_GIRIS_MESAJI}
    assert "hesap_kilitlendi" in olaylar(kimlik_engine)
    assert "giris_kilitli_hesap" in olaylar(kimlik_engine)

    saat.ilerle(minutes=14, seconds=59)
    assert giris(ac).status_code == 401
    saat.ilerle(seconds=2)  # 15 dk doldu
    assert giris(ac).status_code == 200
    with kimlik_engine.connect() as b:
        k = b.execute(select(User.failed_attempts, User.locked_until, User.last_login_at)).one()
    assert k.failed_attempts == 0 and k.locked_until is None and k.last_login_at == saat()


def test_basarili_giris_hata_sayacini_sifirlar(ac, saat):
    for _ in range(4):
        giris(ac, sifre=YANLIS)
    assert giris(ac).status_code == 200
    saat.ilerle(minutes=2)  # IP penceresi dolsun
    for _ in range(4):
        giris(ac, sifre=YANLIS)
    assert giris(ac).status_code == 200  # 4 + 4 ardışık değil: kilit yok


def test_ip_basina_dakikada_10_deneme(ac, saat, kimlik_engine):
    for i in range(10):
        assert giris(ac, email=f"yok{i}@ornek.test").status_code == 401
    y = giris(ac)  # doğru şifre bile
    assert y.status_code == 429 and "Bir dakika sonra" in y.json()["detail"]
    assert "giris_ip_siniri" in olaylar(kimlik_engine)
    saat.ilerle(seconds=61)
    assert giris(ac).status_code == 200


# ---------------------------------------------------------------- Oturum
def test_bosta_kalma_30_dk(ac, saat):
    giris(ac)
    saat.ilerle(minutes=29)
    assert ac.get("/api/v1/auth/ben").status_code == 200
    saat.ilerle(minutes=29)  # etkinlik süreyi uzatır
    assert ac.get("/api/v1/auth/ben").status_code == 200
    saat.ilerle(minutes=31)
    assert ac.get("/api/v1/auth/ben").status_code == 401
    saat.ilerle(minutes=1)  # iptal edildi, bir daha geçerli olmaz
    assert ac.get("/api/v1/auth/ben").status_code == 401


def test_mutlak_sure_12_saat(ac, saat):
    giris(ac)
    for _ in range(24):  # 24 x 29 dk = 11 sa 36 dk, hep etkin
        saat.ilerle(minutes=29)
        assert ac.get("/api/v1/auth/ben").status_code == 200
    saat.ilerle(minutes=23)  # 11 sa 59 dk
    assert ac.get("/api/v1/auth/ben").status_code == 200
    saat.ilerle(minutes=2)  # 12 sa 1 dk: boşta değil ama mutlak süre doldu
    assert ac.get("/api/v1/auth/ben").status_code == 401


def test_cikistan_sonra_eski_belirtecle_401(ac):
    giris(ac)
    belirtec = ac.cookies.get(CEREZ_ADI)
    y = ac.post("/api/v1/auth/cikis", headers=CSRF)
    assert y.status_code == 200 and y.json() == {"mesaj": "Çıkış yapıldı."}
    assert 'max-age=0' in y.headers["set-cookie"].lower()
    assert ac.get("/api/v1/auth/ben").status_code == 401
    eski = ac.get("/api/v1/auth/ben", headers={"Cookie": f"{CEREZ_ADI}={belirtec}"})
    assert eski.status_code == 401 and eski.json() == {"detail": "Oturum gerekli."}


def test_cikis_oturumsuz_da_200(ac):
    assert ac.post("/api/v1/auth/cikis", headers=CSRF).status_code == 200
    assert ac.post("/api/v1/auth/cikis", headers={**CSRF, "Cookie": f"{CEREZ_ADI}=uydurma"}).status_code == 200


def test_sifre_degisiminde_diger_oturum_iptal(motor, kimlik):
    with _istemci(motor, kimlik) as a, _istemci(motor, kimlik) as b:
        assert giris(a).status_code == 200 and giris(b).status_code == 200
        y = a.post("/api/v1/auth/sifre-degistir", headers=CSRF,
                   json={"mevcut_sifre": SIFRE, "yeni_sifre": YENI_SIFRE})
        assert y.status_code == 200 and "Diğer cihazlardaki oturumlar kapatıldı" in y.json()["mesaj"]
        assert b.get("/api/v1/auth/ben").status_code == 401  # diğer oturum iptal
        assert a.get("/api/v1/auth/ben").status_code == 200  # değiştiren oturum sürer
    with _istemci(motor, kimlik) as c:
        assert giris(c, sifre=SIFRE).status_code == 401
        assert giris(c, sifre=YENI_SIFRE).status_code == 200
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize("govde, mesaj", [
    ({"mevcut_sifre": YANLIS, "yeni_sifre": YENI_SIFRE}, "Mevcut şifre hatalı."),
    ({"mevcut_sifre": SIFRE, "yeni_sifre": "kisa-sifre"}, "Şifre en az 12 karakter olmalı."),
])
def test_sifre_degistir_hatalari(ac, govde, mesaj):
    giris(ac)
    y = ac.post("/api/v1/auth/sifre-degistir", headers=CSRF, json=govde)
    assert y.status_code == 400 and y.json() == {"detail": mesaj}
    assert ac.get("/api/v1/auth/ben").status_code == 200  # oturum bozulmadı


def test_sifre_degistir_oturumsuz_401_ve_ip_siniri(ac, saat):
    govde = {"mevcut_sifre": SIFRE, "yeni_sifre": YENI_SIFRE}
    assert ac.post("/api/v1/auth/sifre-degistir", headers=CSRF, json=govde).status_code == 401
    giris(ac)
    yanlis = {"mevcut_sifre": YANLIS, "yeni_sifre": YENI_SIFRE}
    for _ in range(9):  # girişle birlikte 10 deneme
        assert ac.post("/api/v1/auth/sifre-degistir", headers=CSRF, json=yanlis).status_code == 400
    assert ac.post("/api/v1/auth/sifre-degistir", headers=CSRF, json=govde).status_code == 429


def test_sifre_degisiminde_ozet_yenilenir(kimlik_engine, saat):
    # Parametreler değişirse (ör. daha yüksek maliyet) başarılı girişte özet yeniden hesaplanır
    eski = KimlikDeposu(kimlik_engine, hasher=hizli_hasher(), saat=saat)
    eski.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    yeni = KimlikDeposu(kimlik_engine, hasher=hizli_hasher(time_cost=2), saat=saat)
    assert yeni.giris(EMAIL, SIFRE, None) is not None
    with kimlik_engine.connect() as b:
        assert "t=2" in b.execute(select(User.password_hash)).scalar_one()


# ------------------------------------------------------------------ CSRF
def test_auth_kapaliyken_de_auth_uc_noktasi_csrf_basligi_ister(kapali):
    y = kapali.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": SIFRE})
    assert y.status_code == 403 and "X-Requested-With" in y.json()["detail"]


def test_auth_uc_noktalari_csrf_basligi_ister(ac):
    y = ac.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": SIFRE})
    assert y.status_code == 403 and "X-Requested-With" in y.json()["detail"]
    giris(ac)
    assert ac.post(main.AUTH_ONEKI + "cikis").status_code == 403
    assert ac.post("/api/v1/recete-analiz", json=GECERLI_ISTEK).status_code == 403  # AUTH açık


# ----------------------------------------------------- AUTH_AKTIF ve koruma
def test_auth_kapaliyken_eski_davranis(kapali):
    assert main.get_kimlik_deposu() is None
    assert kapali.post("/api/v1/recete-analiz", json=GECERLI_ISTEK).status_code == 200  # başlıksız da
    assert kapali.get("/api/v1/icd/E11").status_code == 200
    for yol in ("/arayuz", "/hesap", "/giris"):
        assert kapali.get(yol).status_code == 200
    y = giris(kapali)
    assert y.status_code == 404 and y.json() == {"detail": "Giriş şu an kullanılamıyor."}
    assert kapali.get("/api/v1/auth/ben").status_code == 404
    assert kapali.get("/").json()["durum"] == "calisiyor"


# DEĞİŞİKLİK GEREKÇESİ: GET /api/v1/hasta/{kod}/gecmis kaldırıldı (hasta kodu URL'de
# erişim günlüğüne düşüyordu); koruma artık POST /api/v1/hasta/gecmis için sınanır.
# Yeni GET /api/v1/kaynak/durum da diğer API'ler gibi oturum ister.
KORUMALI_API = [
    ("POST", "/api/v1/recete-analiz"),
    ("GET", "/api/v1/icd/E11"),
    ("GET", "/api/v1/istatistik/ozet"),
    ("POST", "/api/v1/hasta/gecmis"),
    ("GET", "/api/v1/kaynak/durum"),
]


def test_auth_aciksa_korumali_uc_noktalar_401(ac):
    for yontem, yol in KORUMALI_API:
        y = ac.request(yontem, yol, headers=CSRF, json=GECERLI_ISTEK if yontem == "POST" else None)
        assert y.status_code == 401 and y.json() == {"detail": "Oturum gerekli."}, yol
    for sayfa in ("/arayuz", "/hesap"):
        y = ac.get(sayfa, follow_redirects=False)
        assert y.status_code == 303 and y.headers["location"] == "/giris", sayfa
    assert ac.get("/api/v1/auth/ben").status_code == 401
    # Korumasız: giriş sayfası ve sağlık kontrolü
    assert ac.get("/giris").status_code == 200
    assert ac.get("/").status_code == 200


def test_auth_aciksa_oturumla_erisilir(ac):
    giris(ac)
    assert ac.post("/api/v1/recete-analiz", json=GECERLI_ISTEK, headers=CSRF).status_code == 200
    assert ac.get("/api/v1/icd/E11").status_code == 200
    assert ac.get("/arayuz").status_code == 200
    assert ac.get("/hesap").status_code == 200


def test_auth_aktif_veritabanisiz_acilmaz(motor, monkeypatch):
    monkeypatch.setenv("AUTH_AKTIF", "1")
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with pytest.raises(RuntimeError, match="AUTH_AKTIF=1 ama DATABASE_URL tanımlı değil"):
        with TestClient(main.app):
            pass
    main.app.dependency_overrides.clear()


def test_kimlik_deposu_ortamdan(monkeypatch, tmp_path):
    assert kimlik_deposu_ortamdan() is None
    monkeypatch.setenv("AUTH_AKTIF", "0")
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    assert kimlik_deposu_ortamdan() is None
    monkeypatch.setenv("AUTH_AKTIF", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'k.db').as_posix()}")
    depo = main.get_kimlik_deposu()
    assert isinstance(depo, KimlikDeposu)
    depo._engine.dispose()


def test_veritabani_hatasinda_503(ac, kimlik_engine):
    giris(ac)
    with kimlik_engine.begin() as b:
        b.execute(text("DROP TABLE auth_sessions"))
    assert ac.get("/api/v1/icd/E11").status_code == 503       # ara katman
    assert ac.get("/api/v1/auth/ben").status_code == 503      # auth uç noktası
    assert ac.post("/api/v1/auth/cikis", headers=CSRF).status_code == 503
    with kimlik_engine.begin() as b:
        b.execute(text("DROP TABLE users"))
    y = giris(ac)
    assert y.status_code == 503 and y.json() == {"detail": "Kimlik doğrulama servisine ulaşılamadı."}


def test_depo_veritabani_hatalari_sarmalanir(kimlik, kimlik_engine):
    from auth import Oturum

    oturum = Oturum(1, 1, 1)
    with kimlik_engine.begin() as b:
        b.execute(text("DROP TABLE audit_log"))
    for islem in (lambda: kimlik.kullanici_olustur(ECZANE, "iki@ornek.test", SIFRE),
                  lambda: kimlik.sifre_degistir(oturum, SIFRE, YENI_SIFRE, None)):
        with pytest.raises(KimlikHatasi):
            islem()
    with kimlik_engine.begin() as b:
        b.execute(text("DROP TABLE users"))
    with pytest.raises(KimlikHatasi):
        kimlik.ben(oturum)
    for _ in range(10):
        try:
            kimlik.giris(EMAIL, SIFRE, "9.9.9.9")
        except KimlikHatasi:
            pass
    with pytest.raises(KimlikHatasi):  # IP sınırı aşıldı ama denetim kaydı yazılamadı
        kimlik.giris(EMAIL, SIFRE, "9.9.9.9")


def test_genel_kayit_uc_noktasi_yok(ac):
    yollar = {r.path for r in main.app.routes}
    assert not any(re.search(r"kayit|signup|register", y) for y in yollar)
    assert ac.post("/api/v1/auth/kayit", headers=CSRF, json={}).status_code in (404, 405)


# --------------------------------------------- Gizlilik: şifre ve belirteç
def test_sifre_ve_belirtec_log_ve_auditte_yok(ac, kimlik_engine, caplog):
    caplog.set_level(logging.DEBUG)
    giris(ac, sifre=YANLIS)
    giris(ac, email="olmayan@ornek.test", sifre=YANLIS)
    giris(ac)
    belirtec = ac.cookies.get(CEREZ_ADI)
    ac.get("/api/v1/auth/ben")
    ac.post("/api/v1/auth/sifre-degistir", headers=CSRF, json={"mevcut_sifre": SIFRE, "yeni_sifre": YENI_SIFRE})
    ac.post("/api/v1/auth/cikis", headers=CSRF)

    for gizli in (SIFRE, YENI_SIFRE, YANLIS, belirtec):
        assert gizli not in caplog.text

    with kimlik_engine.connect() as b:
        sutunlar = set(AuditLog.__table__.columns.keys())
        satirlar = b.execute(select(AuditLog)).all()
        ozetler = b.execute(select(User.password_hash)).scalars().all()
        oturumlar = b.execute(select(AuthSession.token_hash)).scalars().all()
    assert sutunlar == {"id", "at", "user_id", "event", "ip_hash"}
    tum = repr(satirlar)
    for gizli in (SIFRE, YENI_SIFRE, YANLIS, belirtec, EMAIL, "ornek.test", "testclient"):
        assert gizli not in tum, gizli
    assert {s.event for s in satirlar} >= {"giris_basarisiz", "giris_basarili", "sifre_degisti", "cikis"}
    assert all(s.ip_hash is None or re.fullmatch(r"[0-9a-f]{64}", s.ip_hash) for s in satirlar)
    # Veritabanında yalnızca özetler
    assert all(o.startswith("$argon2id$") and SIFRE not in o and YENI_SIFRE not in o for o in ozetler)
    assert belirtec not in oturumlar and belirtec_ozeti(belirtec) in oturumlar
    assert hashlib.sha256(belirtec.encode()).hexdigest() == belirtec_ozeti(belirtec)


def test_dogrulama_hatasi_sifreyi_geri_yazmaz(ac):
    uzun = "GIZLI-" + "x" * 300
    y = ac.post("/api/v1/auth/giris", headers=CSRF, json={"email": EMAIL, "sifre": uzun})
    assert y.status_code == 422 and "GIZLI" not in y.text
    assert y.json()["detail"][0]["loc"] == ["body", "sifre"]


def test_diger_uc_noktalarda_422_bicimi_degismedi(kapali):
    # input alanı eskisi gibi durur (arayüz ve eski istemciler bozulmasın)
    eski = kapali.post("/api/v1/recete-analiz", json={**GECERLI_ISTEK, "gunluk_doz": 0})
    assert eski.status_code == 422 and "input" in eski.json()["detail"][0]


def test_giris_sonucu_repr_belirteci_icermez(kimlik):
    sonuc = kimlik.giris(EMAIL, SIFRE, None)
    assert sonuc.belirtec not in repr(sonuc)
    from schemas import GirisIstegi, SifreDegistirIstegi
    assert SIFRE not in repr(GirisIstegi(email=EMAIL, sifre=SIFRE))
    assert SIFRE not in str(SifreDegistirIstegi(mevcut_sifre=SIFRE, yeni_sifre=YENI_SIFRE))


def test_medula_alani_yok():
    sutunlar = [c for t in Base.metadata.tables.values() for c in t.columns.keys()]
    assert not any("medula" in c.lower() for c in sutunlar)
    # Beklenti değişti: tasarımdaki sayfalar "Medula şifrenizi girmeyin" uyarısını METİN olarak
    # içerir; denetlenen şey Medula için form alanı (input/select/textarea, id/name) olmaması.
    for sayfa in ("giris.html", "hesap.html", "arayuz.html", "tanitim.html"):
        metin = (main.STATIK / sayfa).read_text(encoding="utf-8")
        assert not re.search(r"<(input|select|textarea)[^>]*medula", metin, re.I), sayfa
        assert not re.search(r"""(id|name|for)=["'][^"']*medula""", metin, re.I), sayfa


# ------------------------------------------------------- Güvenlik başlıkları
@pytest.mark.parametrize("yol", ["/", "/arayuz", "/giris", "/hesap", "/api/v1/icd/X99.9"])
def test_guvenlik_basliklari(kapali, yol):
    b = kapali.get(yol).headers
    assert b["content-security-policy"].startswith("default-src 'self'")
    assert "frame-ancestors 'none'" in b["content-security-policy"]
    assert b["x-content-type-options"] == "nosniff"
    assert b["x-frame-options"] == "DENY"
    assert b["referrer-policy"] == "no-referrer"


def test_docs_csp_disi_ama_diger_basliklar_var(kapali):
    b = kapali.get("/docs").headers
    assert "content-security-policy" not in b and b["x-frame-options"] == "DENY"


# Beklenti değişti: satır içi betik/stil hiçbir sayfada kalmadı; CSP'deki SHA-256 özetleri
# kaldırıldı. CSP artık yalnızca 'self' (özet ya da unsafe-inline yok).
@pytest.mark.parametrize("yol", ["/arayuz", "/giris", "/hesap", "/tanitim"])
def test_csp_ozetsiz_ve_satir_ici_blok_yok(kapali, yol):
    y = kapali.get(yol)
    csp = y.headers["content-security-policy"]
    assert csp.startswith("default-src 'self'")
    assert "sha256-" not in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert not re.search(r"<script>|<script\s+(?!src=|type=\"application/json\")", y.text)
    assert "<style" not in y.text


# ---------------------------------------------------------------- Sayfalar
DIS_KAYNAK = re.compile(r"""(?:src|href|action)\s*=\s*["']?\s*(?:https?:)?//""", re.I)


@pytest.mark.parametrize("yol", ["/giris", "/hesap", "/arayuz"])
def test_sayfalar_200_dis_kaynaksiz_depolamasiz(kapali, yol):
    y = kapali.get(yol)
    assert y.status_code == 200 and y.headers["content-type"].startswith("text/html")
    assert not DIS_KAYNAK.search(y.text)
    for yasak in ("localStorage", "sessionStorage", "document.cookie", "indexedDB", "console."):
        assert yasak not in y.text, yasak


# Beklenti değişti: sayfalar tasarim/ klasöründeki yapıya geçti; alan kimlikleri tasarımdaki
# gibi (mail, sifre, giris-btn; s0/s1/s2) ve betikler /js/giris.js, /js/hesap.js dosyalarında.
def test_giris_sayfasi(kapali):
    t = kapali.get("/giris").text
    assert '<input id="mail" name="mail" type="email"' in t and '<input id="sifre" name="sifre" type="password"' in t
    assert 'id="giris-btn" disabled>Giriş yap</button>' in t
    assert '<script src="/js/giris.js"></script>' in t
    js = kapali.get("/js/giris.js").text
    assert 'btn.disabled = gonderiliyor || mail.value.trim() === "" || sifre.value === "";' in js
    assert 'fetch("/api/v1/auth/giris"' in js and '"X-Requested-With": "fetch"' in js
    assert 'hataGoster("Giriş şu an kullanılamıyor")' in js
    assert "govde.detail" in js  # sunucunun mesajı gösterilir


def test_hesap_sayfasi(kapali):
    t = kapali.get("/hesap").text
    assert "Eczane bilgileri" in t and "Giriş bilgileri" in t and "Şifreyi değiştir" in t
    assert 'id="iki-adim" aria-pressed="false" disabled>Yakında</button>' in t
    assert 'placeholder="[AD SOYAD]"' in t  # gerçek veri yerine yer tutucu
    assert "Örnek Eczanesi" not in t and "eczane@ornek.com" not in t
    js = kapali.get("/js/hesap.js").text
    for uc in ("/api/v1/auth/ben", "/api/v1/auth/sifre-degistir", "/api/v1/auth/cikis"):
        assert uc in js
    assert "sunucuMesaji(govde, yanit)" in js


def test_arayuz_csrf_basligi_ve_401_yonlendirme(kapali):
    # Beklenti değişti: arayüz betiği /js/arayuz.js'e taşındı (satır içi betik yok)
    assert '<script src="/js/arayuz.js"></script>' in kapali.get("/arayuz").text
    t = kapali.get("/js/arayuz.js").text
    assert '"X-Requested-With": "fetch"' in t
    assert 'if (yanit.status === 401) window.location.href = "/giris";' in t


# ------------------------------------------------------ kullanici_olustur.py
def _sifreler(*degerler):
    it = iter(degerler)
    return lambda istem: next(it)


ARGS = ["--eczane-adi", "Sentetik Deneme Eczanesi", "--email", "yeni@ornek.test"]


def test_betik_database_url_yoksa_hata(capsys):
    assert kullanici_olustur.main(ARGS, sifre_iste=_sifreler(SIFRE, SIFRE)) == 1
    assert "DATABASE_URL" in capsys.readouterr().err


def test_betik_kullanici_olusturur_ve_sifreyi_yazmaz(monkeypatch, tmp_path, capsys):
    yol = tmp_path / "kullanici.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{yol.as_posix()}")
    assert kullanici_olustur.main(ARGS, sifre_iste=_sifreler(SIFRE, SIFRE)) == 0
    cikti = capsys.readouterr()
    assert "Kullanıcı oluşturuldu" in cikti.out
    assert SIFRE not in cikti.out + cikti.err and str(yol) not in cikti.out
    e = veritabani_motoru(f"sqlite:///{yol.as_posix()}")
    try:
        assert KimlikDeposu(e).giris("YENI@ornek.test", SIFRE, None) is not None
    finally:
        e.dispose()
    # Aynı e-posta ikinci kez
    assert kullanici_olustur.main(ARGS, sifre_iste=_sifreler(SIFRE, SIFRE)) == 1
    assert "kayıtlı kullanıcı var" in capsys.readouterr().err


@pytest.mark.parametrize("s1, s2, mesaj", [
    (SIFRE, YENI_SIFRE, "eşleşmiyor"),
    ("kisa", "kisa", "en az 12 karakter"),
])
def test_betik_sifre_hatalari(monkeypatch, tmp_path, capsys, s1, s2, mesaj):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'b.db').as_posix()}")
    assert kullanici_olustur.main(ARGS, sifre_iste=_sifreler(s1, s2)) == 1
    hata = capsys.readouterr().err
    assert mesaj in hata and s1 not in hata.replace(mesaj, "")


def test_betik_veritabani_hatasi(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "sqlite:////olmayan/klasor/yok.db")
    assert kullanici_olustur.main(ARGS, sifre_iste=_sifreler(SIFRE, SIFRE)) == 1
    assert "Veritabanına ulaşılamadı" in capsys.readouterr().err


def test_betik_sifreyi_argumandan_almaz():
    import getpass

    with pytest.raises(SystemExit):
        kullanici_olustur.main(ARGS + ["--sifre", SIFRE], sifre_iste=_sifreler(SIFRE, SIFRE))
    assert pyinspect.signature(kullanici_olustur.main).parameters["sifre_iste"].default is getpass.getpass

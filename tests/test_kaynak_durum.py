"""Kaynak durumu uç noktası, panel rozeti ve hasta kodu/reçete no'nun URL'de taşınmaması.
YALNIZCA SENTETİK VERİ."""
import logging
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import main
import veri_kaynagi as vk
from db import tablolari_olustur, veritabani_motoru

DURUM_URL = "/api/v1/kaynak/durum"
HASTA_URL = "/api/v1/hasta/gecmis"
CSRF = {"X-Requested-With": "test"}


def _istemci(motor, kaynak):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_veri_kaynagi] = lambda: kaynak
    return TestClient(main.app)


@pytest.fixture
def kapali_c(motor):
    with _istemci(motor, None) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def sahte_c(motor):
    with _istemci(motor, vk.SahteMedulaKaynagi()) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def auth_c(motor):
    from auth import KimlikDeposu
    from tests.test_auth import Saat, hizli_hasher

    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    depo = KimlikDeposu(e, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"t")
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: depo
    try:
        with _istemci(motor, None) as c:
            yield c
    finally:
        main.app.dependency_overrides.clear()
        e.dispose()


# ------------------------------------------------------------ GET /kaynak/durum
def test_durum_kapali(kapali_c):
    y = kapali_c.get(DURUM_URL)
    assert y.status_code == 200
    assert y.json() == {"mod": "kapali"}  # başka alan yok


def test_durum_sahte(sahte_c):
    assert sahte_c.get(DURUM_URL).json() == {"mod": "sahte"}


def test_durum_varsayilan_ortamdan_kapali(motor, monkeypatch):
    # Override olmadan: MEDULA_MOD tanımsız -> kapali; sahte -> sahte
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    try:
        with TestClient(main.app) as c:
            assert c.get(DURUM_URL).json() == {"mod": "kapali"}
        monkeypatch.setenv("MEDULA_MOD", "sahte")
        main.get_veri_kaynagi.cache_clear()
        with TestClient(main.app) as c:
            assert c.get(DURUM_URL).json() == {"mod": "sahte"}
    finally:
        main.get_veri_kaynagi.cache_clear()
        main.app.dependency_overrides.clear()


def test_durum_auth_aciksa_401(auth_c):
    y = auth_c.get(DURUM_URL)
    assert y.status_code == 401 and y.json() == {"detail": "Oturum gerekli."}


# ------------------------------------------------------------ Panel rozeti
def test_panel_rozeti_ve_sentetik_uyari(kapali_c):
    html = kapali_c.get("/arayuz").text
    # Varsayılan metin (JS çalışmazsa ya da kapalıysa) eskisi gibi
    assert '<span class="ust-rozet" id="kaynak-rozet">Medula: bağlantı yok</span>' in html
    assert ('<p class="sentetik-uyari" id="sentetik-uyari" role="note" hidden>'
            "Bu ekrandaki veriler sentetiktir, gerçek hasta verisi değildir.</p>") in html
    js = kapali_c.get("/js/arayuz.js").text
    assert 'zamanAsimliFetch("/api/v1/kaynak/durum"' in js
    assert 'kapali: "Medula: bağlantı yok"' in js and 'sahte: "Medula: sentetik veri"' in js
    assert 'document.getElementById("sentetik-uyari").hidden = govde.mod !== "sahte"' in js
    css = kapali_c.get("/arayuz.css").text
    assert ".sentetik-uyari[hidden] { display: none; }" in css


def test_panel_satir_ici_betik_stil_yok_csp_korunur(kapali_c):
    y = kapali_c.get("/arayuz")
    assert y.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert "'unsafe-inline'" not in y.headers["Content-Security-Policy"]
    html = y.text
    assert " style=" not in html and "<style" not in html
    # Tek <script src> + çalıştırılmayan JSON veri bloğu; satır içi çalıştırılabilir betik yok
    for etiket in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in etiket or 'type="application/json"' in etiket, etiket
    assert not re.search(r"\son[a-z]+=", html)  # satır içi olay işleyici yok


# ------------------------------------------------------------ POST /hasta/gecmis
def test_panel_hasta_gecmisini_post_ile_ister(kapali_c):
    js = kapali_c.get("/js/arayuz.js").text
    assert 'var API_HASTA = "/api/v1/hasta/gecmis";' in js
    assert "body: JSON.stringify({ hasta_kodu: kod })" in js
    assert 'API_HASTA + encodeURIComponent' not in js


def test_hasta_gecmis_auth_kapaliyken_basliksiz_calisir(kapali_c):
    # Diğer POST'lar gibi: AUTH_AKTIF=0 iken X-Requested-With zorunlu değil (veritabanı yok -> 503)
    assert kapali_c.post(HASTA_URL, json={"hasta_kodu": "HASTA-0001"}).status_code == 503


def test_hasta_gecmis_auth_aciksa_csrf_ve_oturum(auth_c):
    y = auth_c.post(HASTA_URL, json={"hasta_kodu": "HASTA-0001"})
    assert y.status_code == 403  # X-Requested-With yok
    y = auth_c.post(HASTA_URL, json={"hasta_kodu": "HASTA-0001"}, headers=CSRF)
    assert y.status_code == 401 and y.json() == {"detail": "Oturum gerekli."}


@pytest.mark.parametrize("deger", ["12345678901", "Ahmet Yilmaz", "GIZLI_DEGER_X"])
def test_hasta_gecmis_422_girileni_yazmaz(kapali_c, deger):
    y = kapali_c.post(HASTA_URL, json={"hasta_kodu": deger}, headers=CSRF)
    assert y.status_code == 422
    assert deger not in y.text
    assert y.json()["detail"][0]["loc"] == ["body", "hasta_kodu"]


def test_hasta_gecmis_sorgu_repr_kodu_gizler():
    from schemas import HastaGecmisSorgu

    s = HastaGecmisSorgu(hasta_kodu="HASTA-0001")
    assert "HASTA-0001" not in repr(s) and "HASTA-0001" not in str(s)


def test_hasta_gecmis_eksik_alan_422(kapali_c):
    assert kapali_c.post(HASTA_URL, json={}, headers=CSRF).status_code == 422


def test_hasta_kodu_istek_gunlugune_dusmez(kapali_c, caplog):
    with caplog.at_level(logging.DEBUG):
        kapali_c.post(HASTA_URL, json={"hasta_kodu": "HASTA-0001"}, headers=CSRF)
    assert "HASTA-0001" not in caplog.text
    assert HASTA_URL in caplog.text  # istek satırı günlüğe yazıldı, ama kodsuz


# ------------------------------------------------------------ Route tablosu
HASSAS_AD = re.compile(r"hasta|recete|tc|kimlik|tckn", re.IGNORECASE)


def _api_rotalari():
    return [r for r in main.app.routes if isinstance(r, APIRoute)]


def test_hicbir_uc_noktada_hasta_kodu_recete_no_yol_veya_sorguda_yok():
    rotalar = _api_rotalari()
    assert rotalar, "rota tablosu boş olmamalı"
    for r in rotalar:
        yol_parametreleri = [p.name for p in r.dependant.path_params]
        sorgu_parametreleri = [p.name for p in r.dependant.query_params]
        for ad in yol_parametreleri + sorgu_parametreleri:
            assert not HASSAS_AD.search(ad), f"{r.path}: '{ad}' yol/sorgu parametresi olamaz"
        # Yol şablonundaki {…} parçaları da denetlenir (ör. /hasta/{kod}/...)
        for parca in re.findall(r"\{([^}]*)\}", r.path):
            assert not HASSAS_AD.search(parca), r.path
        if HASSAS_AD.search(r.path):
            # Yolunda hasta/reçete geçen uç nokta parametre almaz; veri gövdededir
            assert not yol_parametreleri and not sorgu_parametreleri, r.path


def test_hasta_ve_recete_yalnizca_govdeden_alinir():
    govde_alanlari = {}
    for r in _api_rotalari():
        for p in r.dependant.body_params:
            alanlar = getattr(p.field_info.annotation, "model_fields", {})
            for ad in alanlar:
                govde_alanlari.setdefault(ad, set()).update(r.methods)
    assert "hasta_kodu" in govde_alanlari and "recete_no" in govde_alanlari
    assert govde_alanlari["hasta_kodu"] <= {"POST"} and govde_alanlari["recete_no"] <= {"POST"}


def test_eski_hasta_get_yolu_rota_tablosunda_yok():
    yollar = {r.path for r in _api_rotalari()}
    assert "/api/v1/hasta/{kod}/gecmis" not in yollar
    assert {HASTA_URL, DURUM_URL, "/api/v1/medula/recete"} <= yollar

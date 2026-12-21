"""Gerçek kullanım sıkılaştırması: ORTAM kontrolleri, dokümantasyon kapatma, vekil sunucu IP'si, HSTS.
Tüm değerler sentetiktir; testlerdeki anahtar/adresler gerçek değildir."""
import ipaddress
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import main
import uretim as u
from db import AuditLog
from tests.test_auth import CSRF, ECZANE, EMAIL, SIFRE, YANLIS, Saat, giris, hizli_hasher

PROJE = Path(__file__).resolve().parent.parent
DOKUMANTASYON = ["/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"]
GIZLI_ANAHTAR = "G" * 40  # sentetik, 32 karakterden uzun
GIZLI_DB = "postgresql://kullanici:GIZLISIFRE123@sunucu.test:5432/vt"

GECERLI_URETIM = {
    "ORTAM": "uretim",
    "AUTH_AKTIF": "1",
    "IP_HASH_ANAHTARI": GIZLI_ANAHTAR,
    "DATABASE_URL": GIZLI_DB,
}


@pytest.fixture
def kimlik_engine():
    from db import tablolari_olustur, veritabani_motoru

    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


@pytest.fixture
def kimlik(kimlik_engine):
    from auth import KimlikDeposu

    depo = KimlikDeposu(kimlik_engine, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"test-anahtari")
    depo.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    return depo


def _baslat(motor, kimlik=None, istemci=("testclient", 50000)):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_hasta_deposu] = lambda: None
    if kimlik is not None:
        main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: kimlik
    return TestClient(main.app, base_url="https://testserver", client=istemci)


@pytest.fixture(autouse=True)
def _temizle():
    yield
    main.app.dependency_overrides.clear()


def _ortam_ayarla(monkeypatch, degerler):
    for ad, deger in degerler.items():
        monkeypatch.setenv(ad, deger)
    main.get_ortam.cache_clear()
    main.get_guvenilen_vekiller.cache_clear()


# ===================================================================== ORTAM
@pytest.mark.parametrize("deger,beklenen", [(None, "gelistirme"), ("", "gelistirme"),
                                            ("gelistirme", "gelistirme"), (" URETIM ", "uretim")])
def test_ortam_degeri(deger, beklenen):
    ortam = {} if deger is None else {"ORTAM": deger}
    if beklenen == "uretim":
        ortam = {**GECERLI_URETIM, **ortam}
    assert u.acilis_kontrolu(ortam) == beklenen


@pytest.mark.parametrize("deger", ["prod", "production", "test", "1"])
def test_tanimsiz_ortam_acilis_hatasi(motor, monkeypatch, deger):
    with pytest.raises(RuntimeError, match="gelistirme ya da uretim") as h:
        u.acilis_kontrolu({"ORTAM": deger})
    assert deger not in str(h.value).replace("uretim", "").replace("gelistirme", "")
    _ortam_ayarla(monkeypatch, {"ORTAM": deger})
    with pytest.raises(RuntimeError):
        with _baslat(motor):
            pass


def test_gelistirme_varsayilan_kontrol_yok():
    # Geliştirmede hiçbir üretim ayarı aranmaz (eski davranış)
    assert u.acilis_kontrolu({"COOKIE_SECURE": "0"}) == "gelistirme"


@pytest.mark.parametrize("degisiklik,ayar", [
    ({"AUTH_AKTIF": None}, "AUTH_AKTIF"),
    ({"AUTH_AKTIF": "0"}, "AUTH_AKTIF"),
    ({"COOKIE_SECURE": "0"}, "COOKIE_SECURE"),
    ({"IP_HASH_ANAHTARI": None}, "IP_HASH_ANAHTARI"),
    ({"IP_HASH_ANAHTARI": "kisa-GIZLI-anahtar-31-karakter!"}, "IP_HASH_ANAHTARI"),
    ({"DATABASE_URL": None}, "DATABASE_URL"),
    ({"DATABASE_URL": "   "}, "DATABASE_URL"),
])
def test_uretim_her_kontrol(degisiklik, ayar):
    ortam = {**GECERLI_URETIM, **degisiklik}
    ortam = {k: v for k, v in ortam.items() if v is not None}
    with pytest.raises(RuntimeError) as h:
        u.acilis_kontrolu(ortam)
    mesaj = str(h.value)
    assert ayar in mesaj
    # Hata mesajında hiçbir değer yok
    for deger in (GIZLI_ANAHTAR, GIZLI_DB, "GIZLISIFRE123", "kisa-GIZLI-anahtar"):
        assert deger not in mesaj


@pytest.mark.parametrize("ad", ["MEDULA_MOD", "ASISTAN_MOD"])
@pytest.mark.parametrize("deger", ["sahte", " SAHTE ", "Sahte"])
def test_uretimde_sahte_mod_olamaz(ad, deger):
    with pytest.raises(RuntimeError) as h:
        u.acilis_kontrolu({**GECERLI_URETIM, ad: deger})
    mesaj = str(h.value)
    assert mesaj.startswith("ORTAM=uretim için eksik/yanlış ayar: ") and ad in mesaj
    for gizli in (GIZLI_ANAHTAR, GIZLI_DB, "GIZLISIFRE123"):
        assert gizli not in mesaj
    # Girilen değer olduğu gibi yazılmaz; mesajdaki "sahte modda olamaz" sabit metindir
    if deger.strip() != "sahte":
        assert deger.strip() not in mesaj


def test_uretimde_sahte_modlar_diger_eksiklerle_tek_mesajda():
    with pytest.raises(RuntimeError) as h:
        u.acilis_kontrolu({"ORTAM": "uretim", "MEDULA_MOD": "sahte", "ASISTAN_MOD": "sahte"})
    mesaj = str(h.value)
    assert mesaj.count("ORTAM=uretim") == 1
    for ad in ("AUTH_AKTIF", "DATABASE_URL", "MEDULA_MOD", "ASISTAN_MOD"):
        assert ad in mesaj


@pytest.mark.parametrize("degerler", [{"MEDULA_MOD": "kapali"}, {"ASISTAN_MOD": "kapali"},
                                      {"ASISTAN_MOD": "llm"}, {}])
def test_uretimde_sahte_olmayan_modlar_kabul(degerler):
    assert u.acilis_kontrolu({**GECERLI_URETIM, **degerler}) == "uretim"


@pytest.mark.parametrize("ad", ["MEDULA_MOD", "ASISTAN_MOD"])
def test_uretimde_sahte_modla_servis_baslamaz(motor, monkeypatch, ad):
    _ortam_ayarla(monkeypatch, {**GECERLI_URETIM, ad: "sahte"})
    with pytest.raises(RuntimeError, match=ad) as h:
        with _baslat(motor):
            pass
    assert GIZLI_ANAHTAR not in str(h.value) and "GIZLISIFRE123" not in str(h.value)


@pytest.mark.parametrize("ad", ["MEDULA_MOD", "ASISTAN_MOD"])
def test_gelistirmede_sahte_mod_serbest(ad):
    assert u.acilis_kontrolu({ad: "sahte"}) == "gelistirme"


def test_readme_uretim_orneklerinde_no_server_header():
    readme = (PROJE / "README.md").read_text(encoding="utf-8")
    uretim_satirlari = [s for s in readme.splitlines() if "uvicorn main:app" in s and "--no-access-log" in s]
    assert len(uretim_satirlari) >= 2
    assert all("--no-server-header" in s for s in uretim_satirlari)


def test_ip_anahtari_tam_32_karakter_kabul():
    assert u.acilis_kontrolu({**GECERLI_URETIM, "IP_HASH_ANAHTARI": "a" * 32}) == "uretim"
    assert u.acilis_kontrolu({**GECERLI_URETIM, "COOKIE_SECURE": "1"}) == "uretim"


def test_uretim_birden_fazla_eksik_birlikte_bildirilir():
    with pytest.raises(RuntimeError) as h:
        u.acilis_kontrolu({"ORTAM": "uretim"})
    for ayar in ("AUTH_AKTIF", "IP_HASH_ANAHTARI", "DATABASE_URL"):
        assert ayar in str(h.value)


def test_uretim_eksik_ayarla_servis_baslamaz(motor, monkeypatch):
    _ortam_ayarla(monkeypatch, {**GECERLI_URETIM, "COOKIE_SECURE": "0"})
    with pytest.raises(RuntimeError, match="COOKIE_SECURE") as h:
        with _baslat(motor):
            pass
    assert GIZLI_ANAHTAR not in str(h.value) and "GIZLISIFRE123" not in str(h.value)


def test_uretim_llm_icin_auth_kurali_korunur():
    import asistan

    with pytest.raises(RuntimeError, match="AUTH_AKTIF=1"):
        asistan.asistan_ortamdan({"ASISTAN_MOD": "llm"})


# ===================================================================== Dokümantasyon
def test_gelistirmede_auth_kapaliyken_dokumantasyon_acik(motor):
    with _baslat(motor) as c:
        for yol in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(yol).status_code == 200, yol
        # CDN kullanan sayfalarda CSP istisnası (eskisi gibi); openapi.json'da CSP var
        assert "Content-Security-Policy" not in c.get("/docs").headers
        assert "Content-Security-Policy" not in c.get("/redoc").headers
        assert "Content-Security-Policy" in c.get("/openapi.json").headers


def test_auth_aciksa_dokumantasyon_404(motor, kimlik):
    with _baslat(motor, kimlik) as c:
        giris(c)  # oturum açıkken bile kapalı
        for yol in DOKUMANTASYON:
            y = c.get(yol)
            assert y.status_code == 404 and y.json() == {"detail": "Not Found"}, yol
            assert y.headers["Content-Security-Policy"].startswith("default-src 'self'"), yol
            assert "swagger" not in y.text.lower()


def test_uretimde_dokumantasyon_404(motor, kimlik, monkeypatch):
    _ortam_ayarla(monkeypatch, {**GECERLI_URETIM, "DATABASE_URL": "sqlite://"})
    with _baslat(motor, kimlik) as c:
        for yol in DOKUMANTASYON:
            assert c.get(yol).status_code == 404, yol
        assert c.get("/").status_code == 200


def test_uretim_tek_basina_dokumantasyonu_kapatir(monkeypatch):
    # Auth kapalı (depo None) olsa bile ORTAM=uretim ise kapalı
    _ortam_ayarla(monkeypatch, GECERLI_URETIM)
    assert main._dokumantasyon_acik(None) is False
    monkeypatch.setenv("ORTAM", "gelistirme")
    main.get_ortam.cache_clear()
    assert main._dokumantasyon_acik(None) is True


# ===================================================================== Vekil sunucu
def _kume(*adresler):
    return frozenset(ipaddress.ip_address(a) for a in adresler)


VEKIL = "10.0.0.5"


@pytest.mark.parametrize("dogrudan,xff,guvenilen,beklenen", [
    # Liste boş: X-Forwarded-For yok sayılır
    ("203.0.113.7", ["1.1.1.1"], (), "203.0.113.7"),
    # Güvenilmeyen istemci başlık gönderse bile dikkate alınmaz
    ("203.0.113.7", ["1.1.1.1"], (VEKIL,), "203.0.113.7"),
    # Güvenilen vekil: sağdan ilk güvenilmeyen
    (VEKIL, ["198.51.100.9"], (VEKIL,), "198.51.100.9"),
    # Sahte zincir: istemcinin uydurduğu soldaki adres atlanır
    (VEKIL, ["9.9.9.9, 198.51.100.9"], (VEKIL,), "198.51.100.9"),
    (VEKIL, ["9.9.9.9, 8.8.8.8, 198.51.100.9, 10.0.0.6"], (VEKIL, "10.0.0.6"), "198.51.100.9"),
    # Birden fazla başlık satırı tek zincir
    (VEKIL, ["9.9.9.9", "198.51.100.9"], (VEKIL,), "198.51.100.9"),
    # Geçersiz biçim: doğrudan bağlantı IP'si (400 değil)
    (VEKIL, ["abc"], (VEKIL,), VEKIL),
    (VEKIL, ["198.51.100.9:443"], (VEKIL,), VEKIL),
    (VEKIL, ["198.51.100.9, "], (VEKIL,), VEKIL),
    (VEKIL, ["1.2.3.4, <script>"], (VEKIL,), VEKIL),
    # Başlık yok
    (VEKIL, [], (VEKIL,), VEKIL),
    # Zincirdeki herkes güvenilen vekil: en soldaki
    (VEKIL, ["10.0.0.6"], (VEKIL, "10.0.0.6"), "10.0.0.6"),
    # IPv6 ve biçim normalizasyonu
    ("::1", ["2001:db8:0:0::1"], ("0:0:0:0:0:0:0:1",), "2001:db8::1"),
    # IP olmayan doğrudan adres ve adressiz bağlantı
    ("testclient", ["1.1.1.1"], (VEKIL,), "testclient"),
    (None, ["1.1.1.1"], (VEKIL,), None),
])
def test_istemci_ip(dogrudan, xff, guvenilen, beklenen):
    assert u.istemci_ip(dogrudan, xff, _kume(*guvenilen)) == beklenen


def test_guvenilen_vekiller_ayristirma():
    assert u.guvenilen_vekiller({}) == frozenset()
    assert u.guvenilen_vekiller({"TRUSTED_PROXY_IPS": " , "}) == frozenset()
    assert u.guvenilen_vekiller({"TRUSTED_PROXY_IPS": "10.0.0.5, ::1"}) == _kume("10.0.0.5", "::1")


def test_gecersiz_vekil_listesi_acilis_hatasi(motor, monkeypatch):
    with pytest.raises(RuntimeError) as h:
        u.guvenilen_vekiller({"TRUSTED_PROXY_IPS": "10.0.0.5, vekil-GIZLI.test"})
    assert "vekil-GIZLI" not in str(h.value)
    _ortam_ayarla(monkeypatch, {"TRUSTED_PROXY_IPS": "10.0.0.999"})
    with pytest.raises(RuntimeError, match="TRUSTED_PROXY_IPS"):
        with _baslat(motor):
            pass


def _son_ip_ozeti(engine):
    with engine.connect() as b:
        return b.execute(select(AuditLog.ip_hash).order_by(AuditLog.id.desc())).scalars().first()


def test_guvenilen_vekilde_audit_dogru_ip(motor, kimlik, kimlik_engine, monkeypatch):
    _ortam_ayarla(monkeypatch, {"TRUSTED_PROXY_IPS": VEKIL})
    with _baslat(motor, kimlik, istemci=(VEKIL, 40000)) as c:
        c.headers["X-Forwarded-For"] = "9.9.9.9, 198.51.100.9"
        assert giris(c).status_code == 200
    assert _son_ip_ozeti(kimlik_engine) == kimlik.ip_ozeti("198.51.100.9")


def test_guvenilmeyen_istemcide_xff_yok_sayilir_audit(motor, kimlik, kimlik_engine, monkeypatch):
    _ortam_ayarla(monkeypatch, {"TRUSTED_PROXY_IPS": VEKIL})
    with _baslat(motor, kimlik, istemci=("203.0.113.7", 40000)) as c:
        c.headers["X-Forwarded-For"] = "198.51.100.9"
        assert giris(c).status_code == 200
    assert _son_ip_ozeti(kimlik_engine) == kimlik.ip_ozeti("203.0.113.7")


def test_liste_bosken_xff_yok_sayilir_audit(motor, kimlik, kimlik_engine):
    with _baslat(motor, kimlik, istemci=(VEKIL, 40000)) as c:
        c.headers["X-Forwarded-For"] = "198.51.100.9"
        assert giris(c).status_code == 200
    assert _son_ip_ozeti(kimlik_engine) == kimlik.ip_ozeti(VEKIL)


def test_sahte_xff_ile_ip_siniri_asilamaz(motor, kimlik):
    # Güvenilmeyen istemci her denemede farklı X-Forwarded-For gönderse de aynı IP sayılır
    with _baslat(motor, kimlik, istemci=("203.0.113.7", 40000)) as c:
        for i in range(10):
            y = c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": YANLIS},
                       headers={**CSRF, "X-Forwarded-For": f"198.51.100.{i}"})
            assert y.status_code == 401
        y = c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": SIFRE},
                   headers={**CSRF, "X-Forwarded-For": "198.51.100.200"})
        assert y.status_code == 429


def test_vekil_arkasinda_farkli_istemciler_ayri_sayilir(motor, kimlik, monkeypatch):
    # Vekil arkasında asistan/giriş sınırları gerçek istemci IP'sine göre işler
    _ortam_ayarla(monkeypatch, {"TRUSTED_PROXY_IPS": VEKIL})
    with _baslat(motor, kimlik, istemci=(VEKIL, 40000)) as c:
        for _ in range(10):
            c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": YANLIS},
                   headers={**CSRF, "X-Forwarded-For": "198.51.100.1"})
        engelli = c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": YANLIS},
                         headers={**CSRF, "X-Forwarded-For": "198.51.100.1"})
        baska = c.post("/api/v1/auth/giris", json={"email": EMAIL, "sifre": YANLIS},
                       headers={**CSRF, "X-Forwarded-For": "198.51.100.2"})
    assert engelli.status_code == 429 and baska.status_code == 401


def test_asistan_siniri_vekil_ip_sini_kullanir(motor, monkeypatch):
    import asistan as a

    yakalanan = []

    class KayitliSinirlayici(a.KullanimSinirlayici):
        def say(self, anahtar):
            yakalanan.append(anahtar)

    _ortam_ayarla(monkeypatch, {"TRUSTED_PROXY_IPS": VEKIL})
    asistan = a.EczaciAsistani(a.MOD_SAHTE, a.kurallari_yukle(), sinirlayici=KayitliSinirlayici())
    main.app.dependency_overrides[main.get_asistan] = lambda: asistan
    with _baslat(motor, istemci=(VEKIL, 40000)) as c:
        c.post("/api/v1/asistan/soru", json={"sikayet": "öksürük", "yas_grubu": "yetiskin",
                                             "gebelik_emzirme": "hayir"},
               headers={**CSRF, "X-Forwarded-For": "198.51.100.9"})
    assert yakalanan == [a.KullanimSinirlayici.anahtar(None, "198.51.100.9")]


# ===================================================================== HSTS
def test_hsts_varsayilan_var(motor):
    with _baslat(motor) as c:
        for yol in ("/", "/arayuz", "/yok-boyle-bir-yol", "/docs"):
            assert c.get(yol).headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"


def test_hsts_cookie_secure_0_yok(motor, monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "0")
    with _baslat(motor) as c:
        for yol in ("/", "/arayuz"):
            assert "Strict-Transport-Security" not in c.get(yol).headers


# ===================================================================== README
def test_readme_kontrol_listesi_ve_erisim_logu():
    readme = (PROJE / "README.md").read_text(encoding="utf-8")
    assert "## Gerçek kullanım kontrol listesi" in readme
    assert "--no-access-log" in readme and "--no-proxy-headers" in readme
    for parca in ("ORTAM=uretim", "TRUSTED_PROXY_IPS", "HTTPS", "Caddy", "reverse_proxy", "Yedekleme",
                  "hukuki veya KVKK danışmanlığı değildir"):
        assert parca in readme, parca

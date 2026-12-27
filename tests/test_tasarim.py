"""Tasarımın (tasarim/) static/ altına aktarımı: tanıtım, giriş, hesap sayfaları ve panel görünümü.
Stil ve betikler dış dosyadadır: /stil.css (ortak), /arayuz.css (panel), /js/*.js."""
import re

import pytest
from fastapi.testclient import TestClient

import main
from tests.test_auth import CSRF, ECZANE, EMAIL, SIFRE, KimlikDeposu, giris, hizli_hasher  # noqa: F401

SAYFALAR = ["/tanitim", "/giris", "/hesap", "/arayuz"]
DIS_DOSYALAR = [("/stil.css", "text/css"), ("/arayuz.css", "text/css"), ("/js/giris.js", "javascript"),
                ("/js/hesap.js", "javascript"), ("/js/arayuz.js", "javascript")]
# http:// ya da https:// (veya protokolsüz //) ile başlayan src/href/action
DIS_URL = re.compile(r"""(?:src|href|action)\s*=\s*["']?\s*(?:https?:)?//""", re.I)


@pytest.fixture
def c(motor):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with TestClient(main.app) as istemci:
        yield istemci
    main.app.dependency_overrides.clear()


@pytest.fixture
def auth_c(motor, kimlik_engine):
    from tests.test_auth import Saat

    depo = KimlikDeposu(kimlik_engine, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"t")
    depo.kullanici_olustur(ECZANE, EMAIL, SIFRE)
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: depo
    with TestClient(main.app, base_url="https://testserver") as istemci:
        yield istemci
    main.app.dependency_overrides.clear()


@pytest.fixture
def kimlik_engine():
    from db import tablolari_olustur, veritabani_motoru

    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


# ---------------------------------------------------------- 200 ve dış kaynak
@pytest.mark.parametrize("yol", SAYFALAR)
def test_sayfalar_200_ve_dis_url_yok(c, yol):
    y = c.get(yol)
    assert y.status_code == 200 and y.headers["content-type"].startswith("text/html")
    assert not DIS_URL.search(y.text), yol
    assert "http://" not in y.text and "https://" not in y.text
    assert "@import" not in y.text and "fonts.googleapis" not in y.text


@pytest.mark.parametrize("yol, tur", DIS_DOSYALAR)
def test_dis_dosyalar_sunulur_dis_kaynaksiz(c, yol, tur):
    y = c.get(yol)
    assert y.status_code == 200 and tur in y.headers["content-type"]
    assert "http://" not in y.text and "https://" not in y.text and "@import" not in y.text
    assert "url(" not in y.text and "@font-face" not in y.text  # dış yazı tipi/görsel yok
    for yasak in ("localStorage", "sessionStorage", "document.cookie", "indexedDB", "console."):
        assert yasak not in y.text, yasak


def test_yazi_tipi_sistem_yigini(c):
    assert 'font-family:"Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif' in c.get("/stil.css").text
    assert '"Segoe UI", system-ui, -apple-system' in c.get("/arayuz.css").text


@pytest.mark.parametrize("yol", ["/js/../arayuz.html", "/js/%2e%2e/hesap.html", "/js/yok.js",
                                 "/static/arayuz.html", "/arayuz.html", "/varliklar/stil.css"])
def test_yalnizca_izinli_dosyalar_sunulur(c, yol):
    assert c.get(yol).status_code == 404


# ------------------------------------------------- Satır içi stil/betik yok
@pytest.mark.parametrize("yol", SAYFALAR)
def test_satir_ici_stil_ve_betik_yok(c, yol):
    t = c.get(yol).text
    assert "<style" not in t and 'style="' not in t
    assert not re.search(r"\son[a-z]+\s*=", t)  # onclick= vb. yok
    # Yalnızca src'li betik ya da çalıştırılmayan JSON veri bloğu (arayüz örnekleri)
    for etiket in re.findall(r"<script[^>]*>", t):
        assert re.fullmatch(r'<script src="/js/[a-z]+\.js">|<script type="application/json" id="ornek-verileri">',
                            etiket), etiket
    assert 'href="javascript:' not in t


@pytest.mark.parametrize("yol, css, js", [
    ("/tanitim", "/stil.css", None), ("/giris", "/stil.css", "/js/giris.js"),
    ("/hesap", "/stil.css", "/js/hesap.js"), ("/arayuz", "/arayuz.css", "/js/arayuz.js"),
])
def test_sayfalar_dis_dosyadan_yukler(c, yol, css, js):
    t = c.get(yol).text
    assert f'<link rel="stylesheet" href="{css}">' in t
    if js:
        assert f'<script src="{js}"></script>' in t
    # Tasarım prototipindeki göreli .html bağlantıları uygulama yollarına çevrildi
    assert not re.search(r"""href=["'][a-z]+\.html""", t)


def test_arayuz_sayfa_ici_csp_unsafe_inline_yok(c):
    t = c.get("/arayuz").text
    assert "script-src 'self'; style-src 'self'" in t and "unsafe-inline" not in t


def test_docs_csp_disi(c):
    assert "content-security-policy" not in c.get("/docs").headers
    assert c.get("/tanitim").headers["content-security-policy"].startswith("default-src 'self'")


def test_eski_yollar_ayni(c):
    assert c.get("/").json()["servis"] == "SUTGuard AI"
    assert c.get("/arayuz").headers["content-type"].startswith("text/html")


# ------------------------------------------------------- AUTH yönlendirmeleri
def test_auth_kapali_tum_sayfalar_acik(c):
    for yol in SAYFALAR + [d for d, _ in DIS_DOSYALAR]:
        assert c.get(yol, follow_redirects=False).status_code == 200, yol


def test_auth_acik_tanitim_giris_ve_dosyalar_oturumsuz_acik(auth_c):
    for yol in ["/tanitim", "/giris"] + [d for d, _ in DIS_DOSYALAR]:
        assert auth_c.get(yol, follow_redirects=False).status_code == 200, yol


def test_auth_acik_panel_ve_hesap_giris_yonlendirir(auth_c):
    for yol in ("/arayuz", "/hesap"):
        y = auth_c.get(yol, follow_redirects=False)
        assert y.status_code == 303 and y.headers["location"] == "/giris", yol
    assert giris(auth_c).status_code == 200
    for yol in ("/arayuz", "/hesap"):
        assert auth_c.get(yol, follow_redirects=False).status_code == 200, yol


# ------------------------------------------------------------------ Tanıtım
def test_tanitim_bagantilari_ve_sentetik_not(c):
    t = c.get("/tanitim").text
    assert '<a class="btn btn-ana btn-kucuk" href="/giris">Giriş yap</a>' in t
    assert t.count('href="/giris">Eczane girişi</a>') == 2
    assert "Şu an yalnızca sentetik demo verisiyle çalışır." in t
    assert "Örnek çıktı · sentetik demo verisi, gerçek reçete değil" in t
    assert "Glifor 1000 mg · 2*1 · Z00.0, ek tanı yok" in t and "Genel risk: YÜKSEK" in t


def test_ornek_kart_motorla_tutarli(tmp_path):
    from datetime import date

    from rule_engine import SutKuralMotoru
    from schemas import ReceteGirdi
    from tests.conftest import GERCEK_KURAL_YOLU, SAHTE_ICD_SATIRLARI

    yol = tmp_path / "icd_z.csv"
    satirlar = ["icd_code,description"] + [f'{k},"{a}"' for k, a in SAHTE_ICD_SATIRLARI + [("Z00.0", "Genel tıbbi muayene")]]
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    motor = SutKuralMotoru(yol, GERCEK_KURAL_YOLU, ilac_yolu=GERCEK_KURAL_YOLU.parent / "ilac_kurallari.json")
    yanit = motor.analiz_et(ReceteGirdi(
        ilac_adi="Glifor 1000 mg", icd_kodu="Z00.0", hekim_brans="Dahiliye", doz_semasi="2*1",
        kutu_adedi=1, recete_adet_belirtildi=True, recete_tarihi=date(2026, 11, 6), teslim_tarihi=date(2026, 11, 6)))
    durumlar = {s.kural_kodu: s.durum for s in yanit.kural_sonuclari}
    assert durumlar["RUTIN_KONTROL_TANISI"] == "KESINTI_RISKI"
    assert durumlar["ILAC_TANI_UYUMU"] == "KESINTI_RISKI"
    assert durumlar["MAX_GUNLUK_DOZ"] == "UYGUN"
    assert durumlar["KONTROL_KAPSAMI"] == "UYARI"
    assert yanit.risk_seviyesi == "YUKSEK"


def test_uydurma_icerik_yok(c):
    for yol in SAYFALAR:
        t = c.get(yol).text
        assert "Örnek Eczanesi" not in t and "eczane@ornek.com" not in t, yol
        for yasak in ("₺", " TL ", "fiyat", "Fiyat", "abonelik", "müşteri yorum", "★", "kullanıcı sayısı",
                      "eczane kullanıyor", "memnun"):
            assert yasak not in t, (yol, yasak)
    t = c.get("/tanitim").text
    assert "iki adımlı doğrulama açılabilir" not in t and "başvurusunu kullanın" not in t
    assert "İki adımlı doğrulama yakında eklenecek." in t and "Genel kayıt yoktur." in t


# ----------------------------------------------------------------- Giriş / hesap
def test_giris_prototip_davranisi_yok(c):
    t = c.get("/giris").text
    assert "Şifremi unuttum" not in t and "Eczane hesabı başvurusu" not in t
    assert "Medula veya SGK şifrenizi bu sitede hiçbir yerde girmeyin." in t
    js = c.get("/js/giris.js").text
    assert "panel.html" not in js  # prototipteki "her e-postayla panele git" yok
    assert 'window.location.href = "/arayuz"' in js and 'fetch("/api/v1/auth/giris"' in js


def test_hesap_yer_tutucu_ve_pasif_iki_adim(c):
    t = c.get("/hesap").text
    for yer in ("[ECZANE ADI]", "[AD SOYAD]", "[İL / İLÇE]", "[TELEFON]", "[E-POSTA]"):
        assert f'placeholder="{yer}"' in t
    assert 'value="' not in t  # gerçek görünen hazır değer yok
    assert 'id="iki-adim" aria-pressed="false" disabled>Yakında</button>' in t
    js = c.get("/js/hesap.js").text
    assert "aria-pressed" not in js  # prototipteki aç/kapa davranışı kaldırıldı
    assert 'if (yanit.status === 401) { window.location.href = "/giris"; return; }' in js


# ------------------------------------------------------------------- Panel
def test_panel_gorunumu(c):
    t = c.get("/arayuz").text
    assert '<header class="uyg-ust">' in t and '<nav class="yan" aria-label="Ana menü">' in t
    assert '<a href="/arayuz" class="aktif" aria-current="page">Reçete analizi</a>' in t
    assert '<a href="/hesap" class="hesap">Hesabım</a>' in t
    assert '<span class="ust-rozet">Veri: sentetik (demo)</span>' in t
    assert "Örnek Eczanesi" not in t
    css = c.get("/arayuz.css").text
    # Kart renkleri tasarımla aynı
    for renk in ("--vurgu: #0F6B5C;", "--uygun-zemin: #E3F4EA;", "--uyari-zemin: #FFF1D6;", "--kesinti-zemin: #FDE7E5;"):
        assert renk in css, renk
    for hedef in ("gecmis-alani", "istatistik-kap", "icd_kodu"):  # menü bağlantılarının hedefleri
        assert f'id="{hedef}"' in t


def test_panel_oturum_bilgisi_yalnizca_oturum_varsa(c):
    t = c.get("/arayuz").text
    assert '<span id="ust-eczane" hidden></span>' in t
    assert '<button type="button" class="ust-cikis" id="ust-cikis" hidden>Çıkış</button>' in t
    js = c.get("/js/arayuz.js").text
    assert 'zamanAsimliFetch("/api/v1/auth/ben"' in js and '"/api/v1/auth/cikis"' in js


def test_panel_mevcut_davranislar_korundu(c):
    t = c.get("/arayuz").text
    for parca in ('id="recete-formu"', 'id="analiz-dugmesi"', 'id="temizle"', 'id="ornek-verileri"',
                  'data-ornek="UYGUN"', 'data-ornek="UYARI"', 'data-ornek="KESINTI_RISKI"',
                  'id="gecmis-ekle"', 'id="sonuc-bolumu"', 'id="istatistik-bolumu"', 'id="icd-bilgi"',
                  'id="hasta_kodu"', "sabit-uyari"):
        assert parca in t, parca
    js = c.get("/js/arayuz.js").text
    for parca in ("function icdSorgula()", "function istatistikYukle()", "function sonucuCiz(",
                  "API_HASTA", 'document.getElementById("ornek-verileri")'):
        assert parca in js, parca


def _fonksiyon_govdesi(js, imza):
    """2 boşluk girintili bir fonksiyonun gövdesi (imzadan ilk '\\n  }\\n' satırına kadar)."""
    bas = js.index(imza)
    return js[bas:js.index("\n  }\n", bas)]


KAYDIRAN = re.compile(r"scrollIntoView|scrollTo|scrollBy|\.focus\(|requestSubmit|\.submit\(|\.click\(")


def test_ornek_yukleme_sayfayi_kaydirmaz_ve_analiz_calistirmaz(c):
    js = c.get("/js/arayuz.js").text
    govde = _fonksiyon_govdesi(js, "function ornekYukle(")
    assert not KAYDIRAN.search(govde), KAYDIRAN.search(govde).group(0)
    assert "zamanAsimliFetch(API_ANALIZ" not in govde
    # formuSifirla da örnek yüklerken çağrılır: o da kaydırmamalı
    assert not KAYDIRAN.search(_fonksiyon_govdesi(js, "function formuSifirla("))
    isleyici = re.search(r'querySelectorAll\("\[data-ornek\]"\)\.forEach\(function \(b\) \{\n(.*?)\n  \}\);', js, re.S)
    assert isleyici and not KAYDIRAN.search(isleyici.group(1))
    t = c.get("/arayuz").text
    dugmeler = re.findall(r"<[^>]*data-ornek=[^>]*>", t)
    assert len(dugmeler) == 3 and all(d.startswith('<button type="button"') for d in dugmeler)


def test_sonuc_yalnizca_analizden_sonra_kaydirmadan_odaklanir(c):
    js = c.get("/js/arayuz.js").text
    govde = _fonksiyon_govdesi(js, "function sonucuGoster(")
    assert "sonucBaslik.focus({ preventScroll: true })" in govde
    assert "getBoundingClientRect" in govde and 'behavior: az ? "auto" : "smooth"' in govde
    # yalnızca başarılı analiz yanıtında çağrılır
    assert js.count("sonucuGoster();") == 1
    assert "sonucuCiz(govde);\n          sonucuGoster();" in js
    assert not re.search(r"\.focus\(\)", govde)

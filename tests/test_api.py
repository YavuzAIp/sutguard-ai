import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import main
from rule_engine import SutKuralMotoru
from schemas import AnalizYaniti, IcdSorguYaniti
from tests.conftest import GERCEK_KURAL_YOLU, SABIT_BUGUN

GECERLI_ISTEK = {
    "ilac_adi": "Metformin 850 mg film tablet",
    "icd_kodu": "E11.6",
    "hekim_brans": "Dahiliye",
    "rapor_metni": "Tip 2 DM. HbA1c: 8,2 %, eGFR 74 ml/dk, ALT 31 U/L, AST 28 U/L.",
    "tahlil_tarihi": "2026-09-15",
    "gunluk_doz": 2,
    "recete_gun_sayisi": 90,
    "gecmis_ilaclar": [],
    # RECETE_GECERLILIK tarihler yoksa UYARI ürettiği için "geçerli istek" tarihleri içerir
    "recete_tarihi": "2026-11-06",
    "teslim_tarihi": "2026-11-09",
}

URL = "/api/v1/recete-analiz"


@pytest.fixture
def client(motor):
    """get_motor bağımlılığı sahte CSV'li motorla değiştirilir; gerçek CSV hiç okunmaz."""
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with TestClient(main.app) as c:  # lifespan (başlangıç yüklemesi) de çalışır
        yield c
    main.app.dependency_overrides.clear()


def test_saglik_kontrolu(client):
    yanit = client.get("/")
    assert yanit.status_code == 200
    govde = yanit.json()
    assert govde["yuklenen_icd_sayisi"] == 6  # sahte CSV kullanıldığının kanıtı
    assert govde["atlanan_kayit_sayisi"] == 0
    assert govde["servis"] == "SUTGuard AI" and govde["durum"] == "calisiyor"
    assert govde["ilac_grubu_sayisi"] == 3
    # DEĞİŞİKLİK GEREKÇESİ: kural dosyası SUT RG 12/12/2026-33458 metnine göre 2026.2'ye geçti
    assert govde["kural_versiyonu"] == "2026.2"


def test_gecerli_istek(client):
    yanit = client.post(URL, json=GECERLI_ISTEK)
    assert yanit.status_code == 200
    analiz = AnalizYaniti.model_validate(yanit.json())
    assert analiz.genel_durum == "UYGUN"
    assert analiz.risk_seviyesi == "DUSUK"
    assert analiz.ilac_grubu == "GRUP_A_DIABET"


def test_zorunlu_alan_eksik(client):
    istek = {k: v for k, v in GECERLI_ISTEK.items() if k != "icd_kodu"}
    yanit = client.post(URL, json=istek)
    assert yanit.status_code == 422
    assert any(h["loc"][-1] == "icd_kodu" for h in yanit.json()["detail"])


def test_gecersiz_tarih_formati(client):
    yanit = client.post(URL, json={**GECERLI_ISTEK, "tahlil_tarihi": "15-09-2026"})
    assert yanit.status_code == 422
    assert any(h["loc"][-1] == "tahlil_tarihi" for h in yanit.json()["detail"])


@pytest.mark.parametrize("doz", [0, -1, -0.5])
def test_gunluk_doz_sifir_veya_negatif(client, doz):
    yanit = client.post(URL, json={**GECERLI_ISTEK, "gunluk_doz": doz})
    assert yanit.status_code == 422
    assert any(h["loc"][-1] == "gunluk_doz" for h in yanit.json()["detail"])


@pytest.mark.parametrize("alan, deger", [
    ("rapor_gunluk_doz", 0), ("rapor_gunluk_doz", -1), ("rapor_gunluk_doz", "0"),
    ("rapor_gunluk_doz", "-2"), ("rapor_gunluk_doz", True), ("rapor_gunluk_doz", "3*1" + " " * 60),
    ("doz_semasi", "1*1" + " " * 60),
    ("rapor_var", "belki"), ("recete_tarihi", "06-11-2026"), ("teslim_tarihi", "yarın"),
    ("rapor_baslangic_tarihi", "2026-13-01"), ("rapor_bitis_tarihi", 5.5),
    ("kutu_adedi", 0), ("kutu_adedi", -14), ("kutu_adedi", 14.5), ("kutu_adedi", "yirmi sekiz"),
    ("recete_adet_belirtildi", "belki"), ("recete_adet_belirtildi", 2), ("recete_adet_belirtildi", [True]),
    ("risk_faktoru_sayisi", 4), ("risk_faktoru_sayisi", -1), ("risk_faktoru_sayisi", 1.5),
    ("risk_faktoru_sayisi", "iki"), ("yuksek_risk_durumu", "belki"),
    ("ldl_olcum_tarihleri", ["2026-10-01", "2026-10-04", "2026-10-08"]),
    ("ldl_olcum_tarihleri", "2026-10-01"),
    ("hasta_yasi", -1), ("hasta_yasi", 131), ("hasta_yasi", "yetmiş"), ("hasta_yasi", 70.5),
    ("patolojik_kirik", "belki"), ("patolojik_kalca_kirigi_raporda", 2), ("sekonder_osteoporoz", "evet mi"),
    ("t_skoru", -11), ("t_skoru", "düşük"), ("kmy_tarihi", "2026-13-01"),
])
def test_yeni_alanlar_gecersizse_422(client, alan, deger):
    yanit = client.post(URL, json={**GECERLI_ISTEK, alan: deger})
    assert yanit.status_code == 422
    assert any(h["loc"][-1] == alan for h in yanit.json()["detail"])


def test_yeni_alanlar_isteğe_bagli_eski_istek_200(client):
    # Yeni alanlar olmadan gönderilen eski biçimdeki istek hâlâ kabul edilir (geriye uyumluluk)
    eski = {k: v for k, v in GECERLI_ISTEK.items() if k not in ("recete_tarihi", "teslim_tarihi")}
    yanit = client.post(URL, json=eski)
    assert yanit.status_code == 200
    kurallar = {k["kural_kodu"]: k["durum"] for k in yanit.json()["kural_sonuclari"]}
    assert kurallar["RECETE_GECERLILIK"] == "UYARI"


@pytest.mark.parametrize("deger, beklenen", [
    (2, "UYGUN"), (2.5, "UYGUN"), ("2", "UYGUN"), ("1,5", "KESINTI_RISKI"),
    ("3*1", "UYGUN"), ("2*850 mg", "UYGUN"), ("sabah akşam", "UYARI"),
])
def test_rapor_gunluk_doz_bicimleri_kabul_edilir(client, deger, beklenen):
    # GECERLI_ISTEK: Metformin 850 mg, günlük doz 2 tablet. JSON sayısı da kabul edilir.
    yanit = client.post(URL, json={**GECERLI_ISTEK, "rapor_gunluk_doz": deger})
    assert yanit.status_code == 200
    durumlar = {k["kural_kodu"]: k["durum"] for k in yanit.json()["kural_sonuclari"]}
    assert durumlar["RAPOR_DOZ"] == beklenen


def test_rapor_gunluk_doz_turkce_hata_mesaji(client):
    hata = client.post(URL, json={**GECERLI_ISTEK, "rapor_gunluk_doz": 0}).json()["detail"][0]
    assert hata["type"] == "value_error"
    assert "0'dan büyük olmalıdır" in hata["msg"]


def test_arayuz_yildiz_notu_yok(sayfa):
    # ICD kuralı yıldızlı kaydı artık UYGUN saydığı için (hekimler yalnızca kodu girer)
    # arayüzdeki "birincil tanı kodu ile birlikte kullanılmalı" notu kaldırıldı.
    # API'nin "yildizli" alanı yerinde durur (test_icd_bulunan), arayüz onu kullanmaz.
    assert "birincil tanı kodu ile birlikte kullanılmalı" not in sayfa.text
    assert "yildiz-notu" not in sayfa.text
    assert "govde.yildizli" not in sayfa.text


def test_arayuz_rapor_dozu_metin_girisi(sayfa):
    assert 'id="rapor_gunluk_doz" name="rapor_gunluk_doz" placeholder="örn. 2, 3*1 veya 2*1000 mg"' in sayfa.text
    assert 'id="ipucu-rapor-doz"' in sayfa.text
    # rapor_gunluk_doz sayı alanı değil (metin gider). kutu_adedi ve risk_faktoru_sayisi
    # sonradan sayı alanı olarak eklendi (beklenen liste bu yüzden değişti).
    # hasta_yasi ve t_skoru da (osteoporoz bölümü) sonradan eklendi.
    assert ('var SAYI_ALANLARI = ["gunluk_doz", "recete_gun_sayisi", "kutu_adedi", "risk_faktoru_sayisi", '
            '"hasta_yasi", "t_skoru"];' in sayfa.text)


@pytest.mark.parametrize("deger", [True, False, None])
def test_recete_adet_belirtildi_kabul_edilir(client, deger):
    # İsteğe bağlı alan: true/false/null kabul; alan hiç gönderilmese de 200 (yukarıdaki test)
    assert client.post(URL, json={**GECERLI_ISTEK, "recete_adet_belirtildi": deger}).status_code == 200


def test_arayuz_recete_adet_uc_secenekli(sayfa):
    assert '<label for="recete_adet_belirtildi">Reçetede kutu adedi</label>' in sayfa.text
    assert '<select id="recete_adet_belirtildi"' in sayfa.text
    for secenek in ('<option value="" selected>Bilinmiyor</option>', '<option value="true">Belirtildi</option>',
                    '<option value="false">Belirtilmedi</option>'):
        assert secenek in sayfa.text
    # "Bilinmiyor" ("") gönderilmez; diğerleri bool'a çevrilir (rapor_var ile aynı yol)
    # Beklenen liste değişti: yuksek_risk_durumu ve osteoporoz listeleri de aynı üç seçenekli yoldan gider
    assert ('var EVET_HAYIR_ALANLARI = ["rapor_var", "recete_adet_belirtildi", "yuksek_risk_durumu",\n'
            '    "patolojik_kirik", "patolojik_kalca_kirigi_raporda", "sekonder_osteoporoz"];') in sayfa.text
    assert "EVET_HAYIR_ALANLARI.indexOf(ad) !== -1" in sayfa.text


def test_ldl_olcum_tarihi_gecersizse_422_konumu(client):
    yanit = client.post(URL, json={**GECERLI_ISTEK, "ldl_olcum_tarihleri": ["2026-10-01", "yarın"]})
    assert yanit.status_code == 422
    assert any(h["loc"][-2:] == ["ldl_olcum_tarihleri", 1] for h in yanit.json()["detail"])


@pytest.mark.parametrize("ek", [
    {"risk_faktoru_sayisi": 0}, {"risk_faktoru_sayisi": 3}, {"yuksek_risk_durumu": False},
    {"ldl_olcum_tarihleri": []}, {"ldl_olcum_tarihleri": ["2026-10-01"]},
    {"ldl_olcum_tarihleri": ["2026-10-01", "2026-10-04"]},
])
def test_statin_alanlari_kabul_edilir(client, ek):
    assert client.post(URL, json={**GECERLI_ISTEK, **ek}).status_code == 200


def test_arayuz_statin_alanlari(sayfa):
    t = sayfa.text
    assert '<label for="risk_faktoru_sayisi">Ek risk faktörü sayısı</label>' in t
    for secenek in ('<option value="" selected>Belirtilmedi</option>', '<option value="0">0</option>',
                    '<option value="3">3</option>'):
        assert secenek in t
    assert '<label for="yuksek_risk_durumu">Yüksek riskli durum</label>' in t
    assert '<select id="yuksek_risk_durumu"' in t
    for kutu in ("ldl_olcum_tarihi_1", "ldl_olcum_tarihi_2"):
        assert f'<input type="date" id="{kutu}"' in t
    # İki tarih kutusu tek listeye gider, boşlar atlanır; liste boşsa alan hiç gönderilmez
    assert 'var LDL_TARIH_KUTULARI = ["ldl_olcum_tarihi_1", "ldl_olcum_tarihi_2"];' in t
    assert "if (ldlTarihleri.length) yuk.ldl_olcum_tarihleri = ldlTarihleri;" in t


@pytest.mark.parametrize("ek", [
    {"hasta_yasi": 70}, {"patolojik_kirik": True}, {"patolojik_kalca_kirigi_raporda": False},
    {"sekonder_osteoporoz": None}, {"t_skoru": -2.5}, {"t_skoru": "-2.5"}, {"kmy_tarihi": "2025-01-01"},
])
def test_osteoporoz_alanlari_kabul_edilir(client, ek):
    assert client.post(URL, json={**GECERLI_ISTEK, **ek}).status_code == 200


def test_arayuz_osteoporoz_bolumu(sayfa):
    t = sayfa.text
    assert "<legend>Osteoporoz bilgileri</legend>" in t
    for alan in ("patolojik_kirik", "patolojik_kalca_kirigi_raporda", "sekonder_osteoporoz"):
        assert f'<select id="{alan}"' in t
    assert '<input type="text" id="hasta_yasi"' in t
    assert '<input type="text" id="t_skoru"' in t
    assert '<input type="date" id="kmy_tarihi"' in t


@pytest.mark.parametrize("ek", [{"ek_tani_kodlari": None}, {"ek_tani_kodlari": []},
                                {"ek_tani_kodlari": ["I10"]}, {"ek_tani_kodlari": ["I10", "E78", "E11", "M05", "M06.9"]}])
def test_ek_tani_kodlari_kabul_edilir(client, ek):
    assert client.post(URL, json={**GECERLI_ISTEK, **ek}).status_code == 200


@pytest.mark.parametrize("deger, konum", [
    (["I10", "E78", "E11", "M05", "M06.9", "E11.6"], ["ek_tani_kodlari"]),   # en fazla 5
    (["I10", "E1"], ["ek_tani_kodlari", 1]),                                  # en az 3 karakter
    ("I10", ["ek_tani_kodlari"]),                                             # liste olmalı
])
def test_ek_tani_kodlari_gecersizse_422(client, deger, konum):
    yanit = client.post(URL, json={**GECERLI_ISTEK, "ek_tani_kodlari": deger})
    assert yanit.status_code == 422
    assert any(h["loc"][1:1 + len(konum)] == konum for h in yanit.json()["detail"])


def test_ek_tani_api_kartlari(client):
    yanit = client.post(URL, json={**GECERLI_ISTEK, "ek_tani_kodlari": ["I10", "X99.9"]}).json()
    ek = [s for s in yanit["kural_sonuclari"] if s["kural_adi"] == "ICD-10 Kod Doğrulama (ek tanı)"]
    assert [s["durum"] for s in ek] == ["UYGUN", "KESINTI_RISKI"]


def test_arayuz_ek_tani_alani(sayfa):
    t = sayfa.text
    assert '<label for="ek_tani_kodlari">Ek tanı kodları</label>' in t
    assert '<input type="text" id="ek_tani_kodlari"' in t
    assert 'id="ek-tani-bilgi"' in t and 'id="hata-ek_tani_kodlari"' in t
    # Virgülle ayrılır, boşsa alan gönderilmez; ICD yardımcısı ek tanıları da sorgular
    assert "function ekTanilariAyir(metin)" in t
    assert "if (ekTanilar.length) yuk.ek_tani_kodlari = ekTanilar;" in t
    assert 'ekTaniGirdi.addEventListener("blur", ekTaniSorgula);' in t


def test_arayuz_uygun_ornek_tek_uyari_notu(sayfa):
    assert "✓ Uygun örnek (tek uyarı)" in sayfa.text
    assert "tanımlı kontroller uygun; tanım eksik olanlar tek uyarıda" in sayfa.text


def test_arayuz_rapor_var_uc_secenekli(sayfa):
    assert '<select id="rapor_var"' in sayfa.text
    for secenek in ('<option value="">Belirtilmedi</option>', '<option value="true">Var</option>',
                    '<option value="false">Yok</option>'):
        assert secenek in sayfa.text


def test_gecmis_ilac_hata_konumu_arayuzun_bekledigi_bicimde(client):
    # Arayüz 422 hatasını loc = ["body", "gecmis_ilaclar", <satır>, <alan>] ile satıra eşler.
    istek = {**GECERLI_ISTEK, "gecmis_ilaclar": [
        {"ilac_adi": "Metformin", "kullanim_gun": 30},
        {"ilac_adi": "Gliklazid", "kullanim_gun": "otuz"},
    ]}
    yanit = client.post(URL, json=istek)
    assert yanit.status_code == 422
    assert yanit.json()["detail"][0]["loc"] == ["body", "gecmis_ilaclar", 1, "kullanim_gun"]


# ------------------------------------------------------------- ICD endpoint'i
ICD_SATIRLARI = [
    ("E11.6", "Tip 2 diabetes mellitus, komplikasyonlu"),
    ("I10", "Esansiyel (primer) hipertansiyon"),
    ("M07.1", "Artritis Mutilans"),
    ("M07.1*", "Artritis mutilans (L40.5)"),
    ("M09.1*", "Juvenil artrit, Crohn hastalığında"),
]


@pytest.fixture
def icd_client(tmp_path):
    yol = tmp_path / "icd_api.csv"
    satirlar = ["﻿icd_code,description"] + [f'{k},"{a}"' for k, a in ICD_SATIRLARI]
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    m = SutKuralMotoru(csv_yolu=yol, kural_yolu=GERCEK_KURAL_YOLU)
    main.app.dependency_overrides[main.get_motor] = lambda: m
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "istenen, kod, aciklama, yildizli",
    [
        ("E11.6", "E11.6", "Tip 2 diabetes mellitus, komplikasyonlu", False),   # bulunan
        ("e11.6", "E11.6", "Tip 2 diabetes mellitus, komplikasyonlu", False),   # harf duyarsız
        ("E116", "E11.6", "Tip 2 diabetes mellitus, komplikasyonlu", False),    # noktasız yedek
        ("I10", "I10", "Esansiyel (primer) hipertansiyon", False),
        ("M07.1", "M07.1", "Artritis Mutilans", False),                         # yıldızsız kopya
        ("M07.1*", "M07.1*", "Artritis mutilans (L40.5)", True),               # yıldızlı, birebir
        ("M09.1", "M09.1*", "Juvenil artrit, Crohn hastalığında", True),       # yıldız yedeği
        ("M091", "M09.1*", "Juvenil artrit, Crohn hastalığında", True),        # noktasız + yıldız
    ],
)
def test_icd_bulunan(icd_client, istenen, kod, aciklama, yildizli):
    yanit = icd_client.get(f"/api/v1/icd/{istenen}")
    assert yanit.status_code == 200
    govde = IcdSorguYaniti.model_validate(yanit.json())
    assert (govde.kod, govde.aciklama, govde.yildizli) == (kod, aciklama, yildizli)
    assert set(yanit.json()) == {"kod", "aciklama", "yildizli"}


@pytest.mark.parametrize("istenen", ["X99.9", "M8140%2F3", "M09.2"])
def test_icd_bulunamayan(icd_client, istenen):
    yanit = icd_client.get(f"/api/v1/icd/{istenen}")
    assert yanit.status_code == 404
    assert "bulunamadı" in yanit.json()["detail"]


def test_icd_url_kodlu_yildiz(icd_client):
    # Arayüz encodeURIComponent kullanır; '*' kodlanmaz ama kodlansa da çalışmalı
    assert icd_client.get("/api/v1/icd/M07.1%2A").json()["yildizli"] is True


# ------------------------------------------------------------------ Arayüz
class ArayuzSayfasi:
    """/arayuz yanıtı + bağladığı dış dosyalar.
    Beklenti değişti: CSP gereği satır içi betik/stil kaldırıldı; davranış /js/arayuz.js'te,
    stil /arayuz.css'te. Arayüz testleri sayfayı bu üçünün birleşik metni üzerinden denetler;
    headers yalnızca HTML yanıtınındır.
    Metinler satır sonundan bağımsız denetlenir: \\r\\n (Windows checkout) \\n'e çevrilir."""

    @staticmethod
    def _lf(metin: str) -> str:
        return metin.replace("\r\n", "\n")

    def __init__(self, client):
        yanit = client.get("/arayuz")
        assert yanit.status_code == 200
        self.html = self._lf(yanit.text)
        self.headers = yanit.headers
        ekler = [client.get(y) for y in ("/js/arayuz.js", "/arayuz.css")]
        assert all(e.status_code == 200 for e in ekler)
        self.text = "\n".join([self.html] + [self._lf(e.text) for e in ekler])


@pytest.fixture
def sayfa(client):
    return ArayuzSayfasi(client)


def test_arayuz_html_doner(sayfa):
    assert sayfa.headers["content-type"].startswith("text/html")
    assert "SUTGuard AI" in sayfa.text
    assert "Karar destek aracıdır; nihai SUT yorumu eczacı/SGK mevzuatına aittir" in re.sub(
        r"<[^>]+>|\s+", lambda m: " " if m.group(0).isspace() else "", sayfa.text
    )


def test_arayuz_harici_kaynak_yok(sayfa):
    assert "http://" not in sayfa.text
    assert "https://" not in sayfa.text
    assert "//cdn" not in sayfa.text.lower()


def test_arayuz_hasta_verisi_saklamaz(sayfa):
    for yasak in ("localStorage", "sessionStorage", "document.cookie", "indexedDB", "console."):
        assert yasak not in sayfa.text, yasak


def test_arayuz_form_alanlari_sema_ile_ayni(sayfa):
    from schemas import ReceteGirdi

    for alan in ReceteGirdi.model_fields:
        if alan != "gecmis_ilaclar":
            assert f'id="{alan}"' in sayfa.text, alan
    for brans in ("Dahiliye", "İç Hastalıkları", "Endokrinoloji", "Romatoloji",
                  "Fiziksel Tıp ve Rehabilitasyon", "Kardiyoloji", "Aile Hekimliği", "Genel Cerrahi"):
        assert f'<option value="{brans}">' in sayfa.text, brans


def test_favicon_bos_204(client):
    yanit = client.get("/favicon.ico")
    assert yanit.status_code == 204
    assert yanit.content == b""


def test_swagger_gizli_yollari_gostermez(client):
    yollar = client.get("/openapi.json").json()["paths"]
    assert "/favicon.ico" not in yollar
    assert "/arayuz" not in yollar
    assert {"/", "/api/v1/recete-analiz", "/api/v1/icd/{kod}"} <= set(yollar)


def test_arayuz_get_kok_hala_json(client):
    yanit = client.get("/")
    assert yanit.headers["content-type"].startswith("application/json")


def _ornekler(sayfa_metni):
    blok = re.search(
        r'<script type="application/json" id="ornek-verileri">(.*?)</script>', sayfa_metni, re.S
    )
    assert blok, "örnek veri bloğu bulunamadı"
    return json.loads(blok.group(1))


@pytest.mark.parametrize("beklenen", ["UYGUN", "UYARI", "KESINTI_RISKI"])
def test_arayuz_ornekleri_beklenen_sonucu_verir(client, sayfa, beklenen):
    """Arayüzdeki 'Örnek yükle' verileri, arayüzün yapacağı gibi gönderilir (boş alanlar çıkarılır)."""
    ornek = _ornekler(sayfa.text)[beklenen]
    istek = {k: v for k, v in ornek["girdi"].items() if v not in (None, "", [])}
    # Tarihler bugüne göre: {"tahlil_tarihi": 45, "recete_tarihi": 0, ...} = kaç gün önce
    for alan, gun_once in ornek["tarih_gun_once"].items():
        istek[alan] = (SABIT_BUGUN - timedelta(days=gun_once)).isoformat()

    yanit = client.post(URL, json=istek)
    assert yanit.status_code == 200
    govde = yanit.json()
    assert govde["genel_durum"] == beklenen, [
        (k["kural_kodu"], k["durum"]) for k in govde["kural_sonuclari"] if k["durum"] != "UYGUN"]
    # Örnekler beklenen sonucu yeni kurallar yüzünden değil, kendi senaryolarıyla vermeli
    assert all(k["durum"] == "UYGUN" for k in govde["kural_sonuclari"]
               if k["kural_kodu"] in ("RECETE_GECERLILIK", "RAPOR_GEREKLI", "LAB_LDL"))

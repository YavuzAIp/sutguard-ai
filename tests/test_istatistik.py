"""Anonim kesinti istatistiği testleri (SQLite bellek içi; PostgreSQL gerekmez)."""
import logging
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Date, inspect, select, text

import istatistik
import main
from db import IstatistikKural, IstatistikSonuc, tablolari_olustur, veritabani_motoru
from istatistik import IstatistikDeposu, IstatistikOlayi, maskele
from schemas import AnalizYaniti, SutKuralSonuc

IZINLI_SUTUNLAR = {"tarih", "ilac_grubu", "genel_durum", "kural_kodu", "kural_durumu", "sayi"}
YASAK_SUTUN_PARCALARI = [
    "rapor", "metin", "hasta", "patient", "ilac_adi", "drug_name", "hekim", "brans", "doctor",
    "specialty", "tahlil", "doz", "dose", "gun_sayisi", "hba1c", "gfr", "alt", "ast", "crp",
    "kreatinin", "klinik", "deger", "icd", "ip", "adres", "header", "baslik", "agent",
    "mesaj", "aksiyon", "zaman", "saat", "time", "created", "id",
]

# Ayırt edici "kişisel" değerler: hiçbiri istatistik tablolarına veya loga sızmamalı
GIZLI = {
    "ilac_adi": "Adalimumab GIZLI-ILAC 40 mg",
    "icd_kodu": "M06.9",
    "hekim_brans": "Romatoloji GIZLIBRANS",
    "rapor_metni": "GIZLI-METIN hasta Ayse. CRP 18 mg/L.",
    "tahlil_tarihi": "2026-10-01",
    "gunluk_doz": 1,
    "recete_gun_sayisi": 30,
    "gecmis_ilaclar": [{"ilac_adi": "Metformin GIZLI-GECMIS", "kullanim_gun": 120}],
    "hasta_kodu": "HASTA-4242",
}
URL = "/api/v1/recete-analiz"


@pytest.fixture
def ist_engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


@pytest.fixture
def ist_depo(ist_engine):
    return IstatistikDeposu(ist_engine)


def _client(motor, ist_depo=None):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    if ist_depo is not None:
        main.app.dependency_overrides[main.get_istatistik_deposu] = lambda: ist_depo
    return TestClient(main.app)


@pytest.fixture
def acik_client(motor, ist_depo):
    with _client(motor, ist_depo) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def kapali_client(motor):
    with _client(motor) as c:  # override yok: ortamdan okunur -> kapalı
        yield c
    main.app.dependency_overrides.clear()


def _tum_satirlar(engine):
    with engine.connect() as b:
        return {
            "sonuc": [tuple(r) for r in b.execute(select(IstatistikSonuc.__table__))],
            "kural": [tuple(r) for r in b.execute(select(IstatistikKural.__table__))],
        }


# ------------------------------------------------------------- Şema denetimi
@pytest.mark.parametrize("tablo", [IstatistikSonuc.__table__, IstatistikKural.__table__])
def test_tablo_yalnizca_izinli_sutunlar(tablo):
    sutunlar = set(tablo.columns.keys())
    assert sutunlar <= IZINLI_SUTUNLAR, sutunlar - IZINLI_SUTUNLAR
    for ad in sutunlar:
        for yasak in YASAK_SUTUN_PARCALARI:
            # 'kural_durumu' içindeki 'alt' gibi yanlış pozitifleri önlemek için kelime bazlı
            assert yasak not in ad.split("_"), (ad, yasak)


@pytest.mark.parametrize("tablo", ["stats_daily_outcomes", "stats_daily_rules"])
def test_veritabanindaki_tablo_da_izinli_sutunlarla_sinirli(ist_engine, tablo):
    sutunlar = {s["name"]: s["type"] for s in inspect(ist_engine).get_columns(tablo)}
    assert set(sutunlar) <= IZINLI_SUTUNLAR
    assert isinstance(sutunlar["tarih"], Date)  # gün; saat/zaman damgası değil


def test_istatistik_modulu_girdi_almaz():
    # Kayıt yalnızca IstatistikOlayi alır; onun alanları da izinli listeyle sınırlı
    assert set(IstatistikOlayi.__dataclass_fields__) == {"tarih", "ilac_grubu", "genel_durum", "kurallar"}


# ------------------------------------------------------------ Varsayılan kapalı
@pytest.mark.parametrize("ortam", [
    {},
    {"ISTATISTIK_AKTIF": "1"},                                  # DATABASE_URL yok
    {"DATABASE_URL": "sqlite://"},                              # ISTATISTIK_AKTIF yok
    {"DATABASE_URL": "sqlite://", "ISTATISTIK_AKTIF": "0"},
    {"DATABASE_URL": "sqlite://", "ISTATISTIK_AKTIF": "true"},  # yalnızca "1" açar
])
def test_varsayilan_kapali(monkeypatch, ortam):
    for k, v in ortam.items():
        monkeypatch.setenv(k, v)
    main.get_istatistik_deposu.cache_clear()
    assert main.get_istatistik_deposu() is None


def test_acik_ortam(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("ISTATISTIK_AKTIF", " 1 ")
    main.get_istatistik_deposu.cache_clear()
    depo = main.get_istatistik_deposu()
    assert isinstance(depo, IstatistikDeposu)
    depo._engine.dispose()


def test_kapaliyken_kayit_yok_ve_yanit_degismez(motor, ist_depo, ist_engine):
    istek = {k: v for k, v in GIZLI.items() if k != "hasta_kodu"}
    with _client(motor) as c:
        kapali = c.post(URL, json=istek)
    main.app.dependency_overrides.clear()
    with _client(motor, ist_depo) as c:
        acik = c.post(URL, json=istek)
    main.app.dependency_overrides.clear()

    assert kapali.status_code == acik.status_code == 200
    assert kapali.json() == acik.json()  # istatistik yanıtı hiç değiştirmez
    # Kapalı istemcinin isteği tabloya yazılmadı: yalnızca açık olanın 1 analizi var
    assert sum(r[-1] for r in _tum_satirlar(ist_engine)["sonuc"]) == 1


def test_kapaliyken_ozet_404(kapali_client):
    yanit = kapali_client.get("/api/v1/istatistik/ozet")
    assert yanit.status_code == 404
    assert yanit.json() == {"detail": "İstatistik kapalı."}


# ------------------------------------------------------------------ Kayıt
def test_acikken_analiz_sonrasi_dogru_satirlar(acik_client, ist_engine):
    yanit = acik_client.post(URL, json={k: v for k, v in GIZLI.items() if k != "hasta_kodu"})
    assert yanit.status_code == 200
    analiz = AnalizYaniti.model_validate(yanit.json())
    bugun = date.today()

    satirlar = _tum_satirlar(ist_engine)
    assert satirlar["sonuc"] == [(bugun, analiz.ilac_grubu, analiz.genel_durum, 1)]
    beklenen = sorted((bugun, analiz.ilac_grubu, analiz.genel_durum, k.kural_kodu, k.durum, 1)
                      for k in analiz.kural_sonuclari)
    assert sorted(satirlar["kural"]) == beklenen


def test_kisisel_veri_tablolara_sizmaz(acik_client, ist_engine):
    # hasta_kodu dahil tüm "gizli" alanlarla iki analiz
    acik_client.post(URL, json=GIZLI)
    acik_client.post(URL, json={**GIZLI, "hekim_brans": "Kardiyoloji GIZLIBRANS"})
    with ist_engine.connect() as b:
        dokum = []
        for tablo in ("stats_daily_outcomes", "stats_daily_rules"):
            dokum += [str(v) for satir in b.execute(text(f"SELECT * FROM {tablo}")) for v in satir]
    metin = " | ".join(dokum)
    for gizli in ["GIZLI", "Ayse", "HASTA-4242", "M06.9", "M069", "Romatoloji", "Kardiyoloji",
                  "Adalimumab", "Metformin", "2026-10-01", "18"]:
        assert gizli not in metin, gizli


def test_ayni_gun_sayaclar_artar(acik_client, ist_engine):
    istek = {k: v for k, v in GIZLI.items() if k != "hasta_kodu"}
    for _ in range(3):
        acik_client.post(URL, json=istek)
    satirlar = _tum_satirlar(ist_engine)
    assert len(satirlar["sonuc"]) == 1 and satirlar["sonuc"][0][-1] == 3
    assert all(r[-1] == 3 for r in satirlar["kural"])  # olay başına satır yok


def test_tanimsiz_ilac_grubu_yok_olarak_sayilir(ist_depo, ist_engine):
    yanit = AnalizYaniti(genel_durum="UYARI", risk_seviyesi="ORTA", ilac_grubu=None, ozet="-",
                         kural_sonuclari=[SutKuralSonuc(kural_kodu="ILAC_TANIMSIZ", kural_adi="x",
                                                        durum="UYARI", mesaj="Parol GIZLI")])
    assert ist_depo.kaydet(IstatistikOlayi.yanittan(yanit, tarih=date(2026, 11, 8)))
    assert _tum_satirlar(ist_engine)["kural"] == [(date(2026, 11, 8), "YOK", "UYARI", "ILAC_TANIMSIZ", "UYARI", 1)]


def test_bicimsiz_kod_kaydedilmez():
    yanit = AnalizYaniti(genel_durum="UYGUN", risk_seviyesi="DUSUK", ilac_grubu="grup ad soyad", ozet="-",
                         kural_sonuclari=[SutKuralSonuc(kural_kodu="KOD ile metin", kural_adi="x",
                                                        durum="UYGUN", mesaj="-")])
    olay = IstatistikOlayi.yanittan(yanit)
    assert olay.ilac_grubu == "YOK" and olay.kurallar == ()


def test_ayni_kural_kodu_iki_kez_tek_satirda_toplanir(ist_depo, ist_engine):
    olay = IstatistikOlayi(date(2026, 11, 8), "GRUP_C_STATIN", "UYARI",
                           (("KLINIK_ALT", "UYARI"), ("KLINIK_ALT", "UYARI")))
    assert ist_depo.kaydet(olay)
    assert _tum_satirlar(ist_engine)["kural"] == [(date(2026, 11, 8), "GRUP_C_STATIN", "UYARI", "KLINIK_ALT", "UYARI", 2)]


# ----------------------------------------------------------- Kayıt hatası
def test_kayit_hatasinda_yanit_200_ve_logda_kisisel_veri_yok(acik_client, ist_engine, caplog):
    with ist_engine.begin() as b:
        b.execute(text("DROP TABLE stats_daily_rules"))
    with caplog.at_level(logging.WARNING, logger="istatistik"):
        yanit = acik_client.post(URL, json=GIZLI)
    assert yanit.status_code == 200
    assert yanit.json()["genel_durum"] in ("UYGUN", "UYARI", "KESINTI_RISKI")
    assert "İstatistik kaydı atlandı" in caplog.text
    for gizli in ["GIZLI", "HASTA-4242", "Ayse", "M06.9", "stats_daily_rules", "INSERT"]:
        assert gizli not in caplog.text, gizli
    # İşlem bütün olarak geri alındı: yarım kayıt (sonuç sayacı) kalmadı
    with ist_engine.connect() as b:
        assert b.execute(select(IstatistikSonuc.__table__)).all() == []


def test_beklenmeyen_hata_da_yutulur(acik_client, monkeypatch, caplog):
    def patla(*a, **k):
        raise RuntimeError("GIZLI-METIN içeren beklenmeyen hata")
    monkeypatch.setattr(istatistik, "_artir", patla)
    with caplog.at_level(logging.WARNING, logger="istatistik"):
        yanit = acik_client.post(URL, json=GIZLI)
    assert yanit.status_code == 200
    assert "RuntimeError" in caplog.text and "GIZLI" not in caplog.text


def test_genel_yol_diger_veritabanlari(ist_engine, monkeypatch):
    # ON CONFLICT desteklemeyen lehçeler için UPDATE/INSERT yolu
    from sqlalchemy.engine import Connection
    gercek = istatistik._artir

    def lehceyi_gizle(baglanti: Connection, tablo, anahtar, miktar):
        monkeypatch.setattr(baglanti.dialect, "name", "baska", raising=False)
        try:
            return gercek(baglanti, tablo, anahtar, miktar)
        finally:
            monkeypatch.setattr(baglanti.dialect, "name", "sqlite", raising=False)

    monkeypatch.setattr(istatistik, "_artir", lehceyi_gizle)
    depo = IstatistikDeposu(ist_engine)
    olay = IstatistikOlayi(date(2026, 11, 8), "GRUP_A_DIABET", "UYGUN", (("LAB_HBA1C", "UYGUN"),))
    assert depo.kaydet(olay) and depo.kaydet(olay)
    assert _tum_satirlar(ist_engine)["sonuc"] == [(date(2026, 11, 8), "GRUP_A_DIABET", "UYGUN", 2)]


# ------------------------------------------------------- Özet ve maskeleme
@pytest.mark.parametrize("sayi, beklenen", [(1, "<5"), (4, "<5"), (5, 5), (17, 17)])
def test_maskele(sayi, beklenen):
    assert maskele(sayi) == beklenen


def _olay(gun, genel, kurallar, grup="GRUP_A_DIABET"):
    return IstatistikOlayi(gun, grup, genel, tuple(kurallar))


def test_ozet_maskeleme_ve_gruplama(ist_depo):
    bugun = date(2026, 11, 8)
    for _ in range(6):
        ist_depo.kaydet(_olay(bugun, "UYGUN", [("ICD_GECERLILIK", "UYGUN"), ("LAB_HBA1C", "UYGUN")]))
    for _ in range(3):
        ist_depo.kaydet(_olay(bugun, "KESINTI_RISKI", [("ICD_GECERLILIK", "UYGUN"), ("LAB_HBA1C", "KESINTI_RISKI")]))
    # Farklı ilaç grubu: özet gruplar arası toplar
    for _ in range(2):
        ist_depo.kaydet(_olay(bugun, "UYGUN", [("ICD_GECERLILIK", "UYGUN")], grup="GRUP_C_STATIN"))

    oz = ist_depo.ozet(30, bugun=bugun)
    assert oz["genel_durum_dagilimi"] == [
        {"genel_durum": "KESINTI_RISKI", "sayi": "<5"},
        {"genel_durum": "UYGUN", "sayi": 8},
    ]
    assert oz["kurallar"] == [
        {"kural_kodu": "ICD_GECERLILIK", "durum": "UYGUN", "sayi": 11},
        {"kural_kodu": "LAB_HBA1C", "durum": "KESINTI_RISKI", "sayi": "<5"},
        {"kural_kodu": "LAB_HBA1C", "durum": "UYGUN", "sayi": 6},
    ]
    assert "toplam" not in str(oz)  # toplam verilmez: maskeli hücre çıkarılarak bulunamasın


def test_ozet_tarih_araligi(ist_depo):
    bugun = date(2026, 11, 8)
    for gun_once, adet in [(0, 5), (29, 5), (30, 7)]:  # 30 gün önce: 30 günlük pencere dışında
        for _ in range(adet):
            ist_depo.kaydet(_olay(bugun - timedelta(days=gun_once), "UYGUN", [("ICD_GECERLILIK", "UYGUN")]))
    oz = ist_depo.ozet(30, bugun=bugun)
    assert (oz["baslangic"], oz["bitis"]) == (date(2026, 10, 10), bugun)
    assert oz["genel_durum_dagilimi"] == [{"genel_durum": "UYGUN", "sayi": 10}]
    assert ist_depo.ozet(1, bugun=bugun)["genel_durum_dagilimi"] == [{"genel_durum": "UYGUN", "sayi": 5}]


def test_api_ozet(acik_client, ist_depo):
    bugun = date.today()
    for _ in range(7):
        ist_depo.kaydet(_olay(bugun, "UYARI", [("HASTA_GECMIS", "UYARI")]))
    ist_depo.kaydet(_olay(bugun, "KESINTI_RISKI", [("HEKIM_BRANS", "KESINTI_RISKI")]))

    yanit = acik_client.get("/api/v1/istatistik/ozet?gun=30")
    assert yanit.status_code == 200
    govde = yanit.json()
    assert govde["gun"] == 30 and govde["kucuk_hucre_esigi"] == 5
    assert govde["genel_durum_dagilimi"] == [
        {"genel_durum": "KESINTI_RISKI", "sayi": "<5"}, {"genel_durum": "UYARI", "sayi": 7},
    ]
    assert {"kural_kodu": "HEKIM_BRANS", "durum": "KESINTI_RISKI", "sayi": "<5"} in govde["kurallar"]


# Eskiden gun 1–366 aralığında serbestti ve yalnızca 0, -1, 367, "abc" reddediliyordu.
# Bu, art arda gün değerleriyle (29/30/31) alınan özetlerin farkından tek günün maskeli
# sayılarını çıkarmaya izin veriyordu; artık yalnızca 7, 30 ve 90 kabul ediliyor.
@pytest.mark.parametrize("gun", [7, 30, 90])
def test_api_ozet_izinli_donemler(acik_client, gun):
    yanit = acik_client.get(f"/api/v1/istatistik/ozet?gun={gun}")
    assert yanit.status_code == 200
    assert yanit.json()["gun"] == gun


def test_api_ozet_varsayilan_30(acik_client):
    assert acik_client.get("/api/v1/istatistik/ozet").json()["gun"] == 30


@pytest.mark.parametrize("gun", [0, -1, 1, 6, 8, 29, 31, 89, 91, 366, 367, -30, "abc", "30.5", ""])
def test_api_ozet_gun_dogrulama(acik_client, gun):
    assert acik_client.get(f"/api/v1/istatistik/ozet?gun={gun}").status_code == 422


def test_api_ozet_veritabani_hatasi_503(acik_client, ist_engine):
    with ist_engine.begin() as b:
        b.execute(text("DROP TABLE stats_daily_outcomes"))
    yanit = acik_client.get("/api/v1/istatistik/ozet")
    assert yanit.status_code == 503
    assert yanit.json() == {"detail": "İstatistik veritabanına ulaşılamadı."}


# ------------------------------------------------------------------ Arayüz
def test_arayuz_istatistik_bolumu_varsayilan_gizli(acik_client):
    # Beklenti değişti: arayüz betiği satır içinden /js/arayuz.js'e taşındı (CSP); uç nokta adresi orada.
    sayfa = acik_client.get("/arayuz").text + acik_client.get("/js/arayuz.js").text
    assert 'id="istatistik-kap"' in sayfa
    assert '<section class="kap istatistik-kap" id="istatistik-kap" aria-label="Anonim istatistik" hidden>' in sayfa
    assert "<details" in sayfa and "/api/v1/istatistik/ozet" in sayfa
    assert "http://" not in sayfa and "https://" not in sayfa
    assert "connect-src 'self'" in sayfa

"""EK-4/A marka adı -> etkin madde: çapa listesi, eşdeğer grup yayılımı, çözümleme ve motor bağlantısı.
SENTETİK VERİ: ürün adları/barkodlar uydurmadır (999... barkod; marka önekleri yalnızca çapa listesinden),
gerçek EK-4/A dosyası kullanılmaz, ağ yok."""
import csv
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import etken_madde_turet as tm
import main
from db import EK4A_POSTGRES_GOC, Ek4aIlac, ek4a_sutunlarini_guncelle, tablolari_olustur, veritabani_motoru
from ek4a import Ek4aDeposu, Ek4aHatasi, ad_guc_oneki, ad_normalize, cozumleme_adi
from rule_engine import IlacCozumlemeHatasi
from tests.conftest import GERCEK_KURAL_YOLU, PROJE_KLASORU
from tests.test_motor_gelistirmeleri import csv_yolu, kopya_motor  # noqa: F401  (csv_yolu fikstür)
from tests.test_rule_engine import TARIHLER, kurallar, tek_kural
from schemas import ReceteGirdi

SURUM = "2026-10-02"


@pytest.fixture
def engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


def ekle(engine, satirlar):
    """satirlar: (barkod, ad, esdeger_grup[, etken, kaynak, onay])"""
    kayitlar = []
    for s in satirlar:
        barkod, ad, grup, *ek = s
        etken, kaynak, onay = (ek + [None, None, None])[:3]
        kayitlar.append({
            "barkod": barkod, "ilac_adi": ad, "ilac_adi_normal": ad_normalize(ad), "esdeger_grup": grup,
            "etken_madde": etken, "etken_madde_kaynagi": kaynak, "etken_madde_onay": onay,
            "liste_surumu": SURUM, "yuklenme_zamani": datetime(2026, 10, 2),
        })
    with engine.begin() as b:
        b.execute(Ek4aIlac.__table__.insert(), kayitlar)


def oku(engine):
    t = Ek4aIlac.__table__
    with engine.connect() as b:
        return {s.barkod: (s.etken_madde, s.etken_madde_kaynagi, s.etken_madde_onay)
                for s in b.execute(select(t.c.barkod, t.c.etken_madde, t.c.etken_madde_kaynagi,
                                          t.c.etken_madde_onay))}


CAPALAR = tm.capalari_yukle()

# Sentetik mini liste: yayılım, çatışma, çok kodlu grup, çapasız grup, grupsuz ürün, mg uyuşmazlığı
URUNLER = [
    ("9990000000001", "GALVUS 50 MG 28 TABLET", "E100"),
    ("9990000000002", "SENTEVIL 50 MG 28 TABLET", "E100"),              # grup -> vildagliptin
    ("9990000000003", "GALVUS MET 50/1000 MG 56 TABLET", "E200/ E201"),  # çok kodlu, en uzun önek
    ("9990000000004", "SENTEKOMB 50/1000 MG 56 TABLET", "E201"),         # E201'den yayılır
    ("9990000000005", "JARDIANCE 10 MG 30 TABLET", "E300"),
    ("9990000000006", "SENTEMPA 25 MG 30 TABLET", "E300"),               # yayılır ama mg uyuşmaz
    ("9990000000007", "CRESTOR 20 MG 28 TABLET", "E400"),
    ("9990000000008", "LIPITOR 20 MG 30 TABLET", "E400"),                # çatışma (farklı çapa)
    ("9990000000009", "SENTESTAT 20 MG 30 TABLET", "E400"),              # çatışan grupta: yazılmaz
    ("9990000000010", "CAPASIZ 5 MG 10 TABLET", "E500"),                 # çapasız grup: NULL
    ("9990000000011", "NEXIUM 40 MG 28 TABLET", None),                   # grupsuz çapa
    ("9990000000012", "GRUPSUZ 1 MG", None),                             # grupsuz çapasız: NULL
]


# ------------------------------------------------------------------ Çapa listesi
def test_gercek_capa_listesi():
    onekler = [c["marka_oneki"] for c in CAPALAR]
    # Beklenti değişti: DAPADAP (dapagliflozin) çapası eklendi, 26 -> 27
    assert len(onekler) == 27 and len(set(onekler)) == 27
    assert all("onayı bekliyor" in c["atif"] for c in CAPALAR)
    d = {c["marka_oneki"]: c["etken_madde"] for c in CAPALAR}
    assert d["DAPADAP"] == d["FORXIGA"] == ["dapagliflozin"]
    assert d["GALVUS MET"] == ["vildagliptin", "metformin"] and d["LANTUS"] == ["insulin glargin"]
    assert d["ZODINASIL"] == ["zoledronik asit"] and d["CIMZIA"] == ["sertolizumab"]
    assert "lantus" not in (PROJE_KLASORU / "ilac_kurallari.json").read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("veri, hata", [
    ([], "boş olmayan liste"),
    ({"x": 1}, "boş olmayan liste"),
    (["x"], "nesne olmalı"),
    ([{"marka_oneki": "A", "etken_madde": ["a"]}], "alanlar tam olarak"),
    ([{"marka_oneki": "A", "etken_madde": ["a"], "atif": "x", "yeni": 1}], "alanlar tam olarak"),
    ([{"marka_oneki": " ", "etken_madde": ["a"], "atif": "x"}], "marka_oneki"),
    ([{"marka_oneki": 5, "etken_madde": ["a"], "atif": "x"}], "marka_oneki"),
    ([{"marka_oneki": "A", "etken_madde": [], "atif": "x"}], "etken_madde"),
    ([{"marka_oneki": "A", "etken_madde": ["Metformin"], "atif": "x"}], "etken_madde"),
    ([{"marka_oneki": "A", "etken_madde": ["a", "a"], "atif": "x"}], "etken_madde"),
    ([{"marka_oneki": "A", "etken_madde": ["şeker"], "atif": "x"}], "etken_madde"),
    ([{"marka_oneki": "A", "etken_madde": ["a"], "atif": ""}], "atif"),
    ([{"marka_oneki": "Galvus", "etken_madde": ["a"], "atif": "x"},
      {"marka_oneki": "GALVUS ", "etken_madde": ["b"], "atif": "x"}], "tekrar"),
])
def test_capa_dogrulama(tmp_path, veri, hata):
    yol = tmp_path / "c.json"
    yol.write_text(json.dumps(veri), encoding="utf-8")
    with pytest.raises(ValueError, match=hata):
        tm.capalari_yukle(yol)


@pytest.mark.parametrize("ad, beklenen", [
    ("GALVUS MET 50/1000 MG", "GALVUS MET"),     # en uzun önek
    ("GALVUS 50 MG", "GALVUS"),
    ("galvus  met 50/850 mg", "GALVUS MET"),     # küçük harf + fazla boşluk
    ("GALVUS-MET 50 MG", "GALVUS"),              # tire kelime sınırı: GALVUS MET değil
    ("GALVUSMET 50 MG", None),                   # kelime sınırı yok
    ("JARDİANCE 10 MG", "JARDIANCE"),            # Türkçe İ -> I
    ("LANTUS", "LANTUS"),                        # adın tamamı
    ("SENTETIK JARDIANCE 10 MG", None),          # önek adın başında olmalı
    ("ACTOSPLUS", None),
    (None, None),
])
def test_capa_bul(ad, beklenen):
    c = tm.capa_bul(ad, CAPALAR)
    assert (c["marka_oneki"] if c else None) == beklenen


@pytest.mark.parametrize("hucre, beklenen", [
    ("E954A/ E954C", ["E954A", "E954C"]), ("E100", ["E100"]), (None, []), ("", []),
    (" / ", []), ("E1/E1 / E2", ["E1", "E2"]),
])
def test_grup_kodlari(hucre, beklenen):
    assert tm.grup_kodlari(hucre) == beklenen


def test_mg_degerleri():
    assert tm.mg_degerleri("X 12,5 MG") == {12.5} and tm.mg_degerleri("X 50/1000 MG") == {1000.0}
    assert tm.mg_degerleri("X 100 ML") == frozenset()


# ------------------------------------------------------------------ Türetme (saf)
def urunler(satirlar=URUNLER):
    return [tm.Urun(barkod=b, ilac_adi=a, esdeger_grup=g) for b, a, g in satirlar]


def test_turetme_yayilim_catisma_ve_bos():
    s = tm.turet(urunler(), CAPALAR)
    y = s.yazilacak
    assert y["9990000000001"] == (["vildagliptin"], "capa", "bekliyor")
    assert y["9990000000002"] == (["vildagliptin"], "grup", "bekliyor")
    assert y["9990000000003"] == (["vildagliptin", "metformin"], "capa", "bekliyor")
    assert y["9990000000004"] == (["vildagliptin", "metformin"], "grup", "bekliyor")
    assert y["9990000000006"] == (["empagliflozin"], "grup", "bekliyor")
    # Çatışan grup: çapalılar dahil hiçbir ürüne yazılmaz
    for b in ("9990000000007", "9990000000008", "9990000000009"):
        assert y[b] == (None, None, None)
    assert s.catisan_gruplar == {"E400": [("atorvastatin",), ("rosuvastatin",)]}
    assert y["9990000000010"] == (None, None, None)  # çapasız grup
    assert y["9990000000011"] == (["esomeprazol"], "capa", "bekliyor")
    assert y["9990000000012"] == (None, None, None)
    assert (s.capa_eslesen, s.gruptan_tureyen, s.bos_kalan) == (4, 3, 5)
    assert s.capa_yayilimi["GALVUS"] == ["9990000000001", "9990000000002"]
    assert s.capa_yayilimi["GALVUS MET"] == ["9990000000003", "9990000000004"]
    assert s.capa_yayilimi["CRESTOR"] == []
    assert "FORXIGA" in s.listede_olmayan_capalar and "GALVUS" not in s.listede_olmayan_capalar
    assert "CRESTOR" not in s.listede_olmayan_capalar  # doğrudan eşleşti ama çatışmada yazılmadı
    # mg uyuşmazlığı: uyarı listesine girer, yayılım kararı değişmez
    assert [m[0] for m in s.mg_uyusmazliklari] == ["9990000000006"]
    assert s.mg_uyusmazliklari[0][3:] == ([25.0], [10.0])


def test_cok_kodlu_urunde_gruplar_farkli_deger_verirse_yazilmaz():
    s = tm.turet(urunler([
        ("9990000000101", "JANUVIA 100 MG", "E1"),
        ("9990000000102", "TRAJENTA 5 MG", "E2"),
        ("9990000000103", "SENTEIKI 5 MG", "E1/E2"),
    ]), CAPALAR)
    assert s.yazilacak["9990000000103"] == (None, None, None)
    assert s.urun_catismalari == [("9990000000103", "SENTEIKI 5 MG", [("linagliptin",), ("sitagliptin",)])]
    assert s.catisan_gruplar == {}


def test_cok_kodlu_urunde_ayni_deger_ve_kombinasyon_sirasi_onemsiz(tmp_path):
    yol = tmp_path / "c.json"
    yol.write_text(json.dumps([
        {"marka_oneki": "AAA", "etken_madde": ["x", "y"], "atif": "t"},
        {"marka_oneki": "BBB", "etken_madde": ["y", "x"], "atif": "t"},
    ]), encoding="utf-8")
    s = tm.turet(urunler([("9990000000201", "AAA 1 MG", "G1"), ("9990000000202", "BBB 1 MG", "G1/G2"),
                          ("9990000000203", "CCC 1 MG", "G1"), ("9990000000204", "DDD", "G2")]),
                 tm.capalari_yukle(yol))
    assert s.catisan_gruplar == {}  # aynı küme, farklı sıra: çatışma değil
    assert s.yazilacak["9990000000203"][1:] == ("grup", "bekliyor")
    assert s.yazilacak["9990000000204"][1:] == ("grup", "bekliyor")
    assert s.mg_uyusmazliklari == []  # DDD'de mg yok


def test_onayli_ezilmez_ve_degisen_sayisi():
    u = urunler([("9990000000301", "GALVUS 50 MG", "E1"), ("9990000000302", "SENTE 50 MG", "E1")])
    u[1].etken_madde, u[1].etken_madde_kaynagi, u[1].etken_madde_onay = ["baska"], "grup", "onayli"
    s = tm.turet(u, CAPALAR)
    assert "9990000000302" not in s.yazilacak and s.onayli_atlanan == 1
    assert s.degisen == 1


# ------------------------------------------------------------------ Betik (SQLite)
def _calistir(monkeypatch, tmp_path, yol_db, *ek):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{yol_db.as_posix()}")
    return tm.main(["--rapor-dosyasi", str(tmp_path / "rapor.csv"), *ek])


@pytest.fixture
def dosya_db(tmp_path):
    yol = tmp_path / "etken.db"
    e = veritabani_motoru(f"sqlite:///{yol.as_posix()}")
    tablolari_olustur(e)
    ekle(e, URUNLER + [("9990000000013", "SENTEVIL ONAYLI 50 MG", "E100", ["elle"], "grup", "onayli")])
    yield yol, e
    e.dispose()


def test_betik_yazar_tekrar_calistirma_ayni_sonuc(monkeypatch, tmp_path, dosya_db, capsys):
    yol, e = dosya_db
    assert _calistir(monkeypatch, tmp_path, yol) == 0
    ilk = oku(e)
    cikti = capsys.readouterr().out
    assert ilk["9990000000002"] == (["vildagliptin"], "grup", "bekliyor")
    assert ilk["9990000000009"] == (None, None, None) and ilk["9990000000010"] == (None, None, None)
    assert ilk["9990000000013"] == (["elle"], "grup", "onayli")  # onaylı ezilmedi
    assert "Yazılan satır: 7" in cikti and "Çatışan grup: 1 -> E400" in cikti
    assert "Listede olmayan çapa:" in cikti and "FORXIGA" in cikti
    assert "SENTEVIL" not in cikti and "sqlite" not in cikti  # ilaç adı ve bağlantı adresi yok
    assert _calistir(monkeypatch, tmp_path, yol) == 0
    assert oku(e) == ilk and "Yazılan satır: 0" in capsys.readouterr().out


def test_betik_onceki_turetimi_temizler(monkeypatch, tmp_path, dosya_db):
    yol, e = dosya_db
    assert _calistir(monkeypatch, tmp_path, yol) == 0
    tek = tmp_path / "tek.json"
    tek.write_text(json.dumps([{"marka_oneki": "NEXIUM", "etken_madde": ["esomeprazol"], "atif": "t"}]),
                   encoding="utf-8")
    assert _calistir(monkeypatch, tmp_path, yol, "--capa-dosyasi", str(tek)) == 0
    sonra = oku(e)
    assert sonra["9990000000002"] == (None, None, None)  # GALVUS çapası artık yok
    assert sonra["9990000000011"] == (["esomeprazol"], "capa", "bekliyor")
    assert sonra["9990000000013"] == (["elle"], "grup", "onayli")


def test_kuru_calistirma_yazmaz_ama_raporlar(monkeypatch, tmp_path, dosya_db, capsys):
    yol, e = dosya_db
    once = oku(e)
    assert _calistir(monkeypatch, tmp_path, yol, "--kuru-calistir") == 0
    assert oku(e) == once
    cikti = capsys.readouterr().out
    assert "Kuru çalıştırma: veritabanına yazılmadı (yazılacak 7 satır)." in cikti
    assert (tmp_path / "rapor.csv").is_file()


def test_csv_raporu(monkeypatch, tmp_path, dosya_db):
    yol, _ = dosya_db
    assert _calistir(monkeypatch, tmp_path, yol, "--kuru-calistir") == 0
    with open(tmp_path / "rapor.csv", encoding="utf-8-sig", newline="") as f:
        satirlar = list(csv.DictReader(f))
    ozet = {s["anahtar"]: int(s["sayi"]) for s in satirlar if s["bolum"] == "ozet"}
    assert ozet["toplam_urun"] == 13 and ozet["capa_eslesen"] == 4 and ozet["gruptan_tureyen"] == 3
    assert ozet["catisan_grup"] == 1 and ozet["onayli_dokunulmadi"] == 1 and ozet["mg_uyusmazligi"] == 1
    galvus = next(s for s in satirlar if s["bolum"] == "capa_yayilimi" and s["anahtar"] == "GALVUS")
    assert galvus["sayi"] == "2" and "SENTEVIL 50 MG 28 TABLET" in galvus["ornekler"]
    assert any(s["bolum"] == "listede_olmayan_capa" and s["anahtar"] == "FORXIGA" for s in satirlar)
    catisma = next(s for s in satirlar if s["bolum"] == "catisan_grup")
    assert catisma["anahtar"] == "E400" and catisma["aciklama"] == "atorvastatin / rosuvastatin"
    mg = next(s for s in satirlar if s["bolum"] == "mg_uyusmazligi_eczaciya")
    assert mg["anahtar"] == "9990000000006" and "25.0" in mg["aciklama"] and "10.0" in mg["aciklama"]


def test_rapor_urun_catismasi_satiri(tmp_path):
    s = tm.turet(urunler([("9990000000101", "JANUVIA 100 MG", "E1"), ("9990000000102", "TRAJENTA 5 MG", "E2"),
                          ("9990000000103", "SENTEIKI 5 MG", "E1/E2")]), CAPALAR)
    tm.rapor_yaz(s, {"9990000000101": "a", "9990000000102": "b", "9990000000103": "SENTEIKI 5 MG"}, 3,
                 tmp_path / "alt" / "r.csv")
    metin = (tmp_path / "alt" / "r.csv").read_text(encoding="utf-8-sig")
    assert "urun_catismasi,9990000000103,2,linagliptin / sitagliptin,SENTEIKI 5 MG" in metin


def test_betik_hatalar(monkeypatch, tmp_path, capsys):
    assert tm.main(["--kuru-calistir"]) == 1  # DATABASE_URL yok
    assert "DATABASE_URL" in capsys.readouterr().err
    bozuk = tmp_path / "b.json"
    bozuk.write_text("[]", encoding="utf-8")
    assert tm.main(["--capa-dosyasi", str(bozuk)]) == 2
    assert tm.main(["--capa-dosyasi", str(tmp_path / "yok.json")]) == 2
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'bos.db').as_posix()}")  # tablo yok
    assert tm.main(["--kuru-calistir", "--rapor-dosyasi", str(tmp_path / "r.csv")]) == 1
    assert "Veritabanı hatası" in capsys.readouterr().err


def test_kuru_calistirma_eski_semada_calisir(monkeypatch, tmp_path, capsys):
    # Önceki sürümün tablosu: etken_madde_kaynagi/onay sütunları yok; kuru çalıştırma şemaya dokunmaz
    yol = tmp_path / "eski.db"
    e = veritabani_motoru(f"sqlite:///{yol.as_posix()}")
    with e.begin() as b:
        b.exec_driver_sql("CREATE TABLE ek4a_ilac (id INTEGER PRIMARY KEY, barkod TEXT, ilac_adi TEXT, "
                          "esdeger_grup TEXT, etken_madde TEXT)")
        b.exec_driver_sql("INSERT INTO ek4a_ilac (barkod, ilac_adi, esdeger_grup) "
                          "VALUES ('9990000000001', 'GALVUS 50 MG', 'E1'), ('9990000000002', 'SENTE', 'E1')")
    e.dispose()
    assert _calistir(monkeypatch, tmp_path, yol, "--kuru-calistir") == 0
    assert "Gruptan türeyen: 1" in capsys.readouterr().out


# ------------------------------------------------------------------ Şema göçü ve yükleyici
def test_sqlite_goc_adimi_yok(engine):
    assert ek4a_sutunlarini_guncelle(engine) == []


def test_postgres_goc_adimlari_calistirilir():
    calisan = []

    class Baglanti:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def exec_driver_sql(self, ifade):
            calisan.append(ifade)

    class SahteMotor:
        dialect = type("D", (), {"name": "postgresql"})()

        def begin(self):
            return Baglanti()

    assert ek4a_sutunlarini_guncelle(SahteMotor()) == list(EK4A_POSTGRES_GOC) == calisan
    assert all("IF NOT EXISTS" in s for s in calisan[:2])
    assert "TYPE JSONB USING etken_madde::jsonb" in calisan[2] and "= 'text'" in calisan[2]


def test_yeniden_yukleme_etkin_maddeyi_ezmez(engine, tmp_path):
    import ek4a_yukle
    from tests.test_ek4a import xlsx_yaz

    xlsx = xlsx_yaz(tmp_path / "s.xlsx")
    ek4a_yukle.yukle(engine, ek4a_yukle.dosyayi_oku(xlsx, SURUM), SURUM, xlsx.name)
    with engine.begin() as b:
        t = Ek4aIlac.__table__
        b.execute(t.update().where(t.c.barkod == "9990000000011").values(
            etken_madde=["sentetik"], etken_madde_kaynagi="capa", etken_madde_onay="onayli"))
    ek4a_yukle.yukle(engine, ek4a_yukle.dosyayi_oku(xlsx, "2026-11-01"), "2026-11-01", xlsx.name)
    assert oku(engine)["9990000000011"] == (["sentetik"], "capa", "onayli")


# ------------------------------------------------------------------ Çözümleme
@pytest.fixture
def cozum(engine):
    ekle(engine, [
        ("9990000000501", "JARDIANCE 10 MG 30 FILM TABLET", "E1", ["empagliflozin"], "capa", "bekliyor"),
        ("9990000000502", "JARDIANCE 25 MG 30 FILM TABLET", "E2", ["empagliflozin"], "capa", "onayli"),
        ("9990000000503", "GALVUS 50 MG 28 TABLET", "E3", ["vildagliptin"], "capa", "onayli"),
        ("9990000000504", "GALVUS MET 50/1000 MG 56 TABLET", "E4", ["vildagliptin", "metformin"], "capa", "onayli"),
        ("9990000000505", "TANIMSIZ 5 MG", None),
        ("9990000000506", "YARIM 5 MG A", None, ["x"], "capa", "onayli"),
        ("9990000000507", "YARIM 5 MG B", None),
    ])
    return Ek4aDeposu(engine)


@pytest.mark.parametrize("ad, beklenen", [
    ("JARDIANCE 10 MG 30 FILM TABLET", {"etken_madde": ["empagliflozin"], "onay_bekliyor": True}),  # tam
    ("Jardiance 25 mg 30 film tablet", {"etken_madde": ["empagliflozin"], "onay_bekliyor": False}),
    ("JARDIANCE 10MG FILM KAPLI", {"etken_madde": ["empagliflozin"], "onay_bekliyor": True}),  # ad güç öneki
    ("JARDIANCE", {"etken_madde": ["empagliflozin"], "onay_bekliyor": True}),  # iki ürün, aynı madde
    ("GALVUS 50 MG", {"etken_madde": ["vildagliptin"], "onay_bekliyor": False}),
    ("GALVUS", None),               # GALVUS 50 MG ve GALVUS MET: farklı -> belirsiz
    ("TANIMSIZ 5 MG", None),        # etkin madde NULL
    ("YARIM 5 MG", None),           # biri dolu biri NULL -> belirsiz
    ("BULUNMAZ 5 MG", None),
    ("JARDIANCE 50 MG", None),
    ("   ", None),
])
def test_ilac_cozumle(cozum, ad, beklenen):
    assert cozum.ilac_cozumle(ad) == beklenen


def test_cozumleme_yardimcilari():
    assert cozumleme_adi("JARDİANCE 10MG") == "jardiance 10 mg"
    assert ad_guc_oneki("galvus met 50/1000 mg 56 tablet") == "galvus met 50/1000 mg"
    assert ad_guc_oneki("lantus solostar") == "lantus solostar"


def test_cozumleme_tablo_yoksa_hata():
    e = veritabani_motoru("sqlite://")
    try:
        with pytest.raises(Ek4aHatasi):
            Ek4aDeposu(e).ilac_cozumle("JARDIANCE 10 MG")
        assert issubclass(Ek4aHatasi, IlacCozumlemeHatasi)
    finally:
        e.dispose()


def test_arama_etkin_madde_alanlari(cozum):
    s = cozum.ek4a_ara("jardiance 10")
    assert s[0]["etken_madde"] == ["empagliflozin"] and s[0]["etken_madde_onay"] == "bekliyor"
    assert cozum.ek4a_ara("tanimsiz")[0]["etken_madde"] is None


# ------------------------------------------------------------------ Kural motoru
def aktif_motor(csv_yolu, tmp_path, aktif=True):
    return kopya_motor(csv_yolu, tmp_path, sut=lambda s: s["ilac_cozumleme"].update(aktif=aktif))


def g(**k):
    veri = dict(ilac_adi="JARDIANCE 10 MG", icd_kodu="I50.0", hekim_brans="Kardiyoloji",
                rapor_var=True, rapor_duzenleyen_brans="Kardiyoloji", gunluk_doz=1, recete_gun_sayisi=30,
                **TARIHLER)
    veri.update(k)
    return ReceteGirdi(**veri)


def jardiance(ad):
    return {"etken_madde": ["empagliflozin"], "onay_bekliyor": True}


def test_gercek_kural_dosyasi_kapali():
    b = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))["ilac_cozumleme"]
    assert b["aktif"] is False and "eczacı onayı bekliyor" in b["not"]


def test_kapaliyken_eski_sonuc_ve_cozumleyici_cagrilmaz(csv_yolu, tmp_path):
    kapali = aktif_motor(csv_yolu, tmp_path, aktif=False)

    def cagrilmamali(ad):
        raise AssertionError("çağrılmamalı")

    eski = kapali.analiz_et(g())
    assert kapali.analiz_et(g(), ilac_cozumleyici=cagrilmamali) == eski
    assert kurallar(eski, "ILAC_COZUMLEME") == []
    assert tek_kural(eski, "ILAC_TANI_UYUMU").durum == "KESINTI_RISKI"  # marka adı: istisna yok


def test_bolum_yokken_eski_sonuc(csv_yolu, tmp_path):
    m = kopya_motor(csv_yolu, tmp_path, sut=lambda s: s.pop("ilac_cozumleme"))
    assert kurallar(m.analiz_et(g(), ilac_cozumleyici=jardiance), "ILAC_COZUMLEME") == []


def test_aktifken_marka_adli_recete_sglt2_istisnasini_alir(csv_yolu, tmp_path):
    m = aktif_motor(csv_yolu, tmp_path)
    y = m.analiz_et(g(), ilac_cozumleyici=jardiance)
    k = tek_kural(y, "ILAC_COZUMLEME")
    assert k.durum == "UYGUN" and "empagliflozin" in k.mesaj and "eczacı onayı bekliyor" in k.mesaj
    tani = tek_kural(y, "ILAC_TANI_UYUMU")
    assert tani.durum == "UYGUN" and "ilaç bazlı istisna" in tani.mesaj
    assert tek_kural(y, "ILAC_ISTISNA_RAPOR").durum == "UYGUN"
    assert y.ilac_grubu == "GRUP_A_DIABET"


def test_onayli_cozumlemede_onay_notu_yok(csv_yolu, tmp_path):
    m = aktif_motor(csv_yolu, tmp_path)
    y = m.analiz_et(g(), ilac_cozumleyici=lambda ad: {"etken_madde": ["empagliflozin"], "onay_bekliyor": False})
    assert "onayı bekliyor" not in tek_kural(y, "ILAC_COZUMLEME").mesaj


@pytest.mark.parametrize("cozumleyici, parca", [
    (None, "veritabanı yok"),
    (lambda ad: None, "bulunamadı ya da belirsiz"),
    (lambda ad: {"etken_madde": [], "onay_bekliyor": True}, "bulunamadı ya da belirsiz"),
])
def test_cozulemeyince_bilgi_karti_ve_eski_kurallar(csv_yolu, tmp_path, cozumleyici, parca):
    m = aktif_motor(csv_yolu, tmp_path)
    y = m.analiz_et(g(), ilac_cozumleyici=cozumleyici)
    k = tek_kural(y, "ILAC_COZUMLEME")
    assert k.durum == "UYGUN" and parca in k.mesaj
    eski = aktif_motor(csv_yolu, tmp_path, aktif=False).analiz_et(g())
    assert [s for s in y.kural_sonuclari if s.kural_kodu != "ILAC_COZUMLEME"] == eski.kural_sonuclari


def test_cozumleyici_hatasinda_bilgi_karti(csv_yolu, tmp_path):
    def hatali(ad):
        raise Ek4aHatasi("x")

    y = aktif_motor(csv_yolu, tmp_path).analiz_et(g(), ilac_cozumleyici=hatali)
    assert "veritabanına ulaşılamadı" in tek_kural(y, "ILAC_COZUMLEME").mesaj


def test_kombinasyon_coklu_eslesme_davranisi_korunur(csv_yolu, tmp_path):
    m = aktif_motor(csv_yolu, tmp_path)
    y = m.analiz_et(g(ilac_adi="SENTEKOMBI 25/5 MG", icd_kodu="E11"),
                    ilac_cozumleyici=lambda ad: {"etken_madde": ["empagliflozin", "linagliptin"],
                                                 "onay_bekliyor": True})
    assert kurallar(y, "ILAC_BAZLI_TANIM") == [] and kurallar(y, "ILAC_BRANS") == []
    kapsam = tek_kural(y, "KONTROL_KAPSAMI")
    assert kapsam.durum == "UYARI" and "SGLT2" in kapsam.mesaj and "DPP4" in kapsam.mesaj


@pytest.mark.parametrize("bolum, hata", [
    ([], "nesne olmalı"), ({"aktif": "evet"}, "aktif"), ({}, "aktif"),
    ({"aktif": False, "yeni": 1}, "bilinmeyen alan"),
])
def test_bolum_dogrulama(csv_yolu, tmp_path, bolum, hata):
    with pytest.raises(ValueError, match=hata):
        kopya_motor(csv_yolu, tmp_path, sut=lambda s: s.update(ilac_cozumleme=bolum))


# ------------------------------------------------------------------ Uç nokta
def _istek():
    return {"ilac_adi": "JARDIANCE 10 MG", "icd_kodu": "I50.0", "hekim_brans": "Kardiyoloji",
            "rapor_var": True, "rapor_duzenleyen_brans": "Kardiyoloji",
            **{k: v.isoformat() for k, v in TARIHLER.items()}}


def test_uc_nokta_veritabanindan_cozumler(csv_yolu, tmp_path, cozum):
    motor = aktif_motor(csv_yolu, tmp_path)
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_ek4a_deposu] = lambda: cozum
    try:
        with TestClient(main.app) as c:
            y = c.post("/api/v1/recete-analiz", json=_istek())
    finally:
        main.app.dependency_overrides.clear()
    assert y.status_code == 200
    kartlar = {k["kural_kodu"]: k for k in y.json()["kural_sonuclari"]}
    assert "empagliflozin" in kartlar["ILAC_COZUMLEME"]["mesaj"]
    assert kartlar["ILAC_TANI_UYUMU"]["durum"] == "UYGUN"


def test_uc_nokta_veritabani_yoksa_bilgi_notu(csv_yolu, tmp_path):
    motor = aktif_motor(csv_yolu, tmp_path)
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    try:
        with TestClient(main.app) as c:
            y = c.post("/api/v1/recete-analiz", json=_istek())
    finally:
        main.app.dependency_overrides.clear()
    kartlar = {k["kural_kodu"]: k for k in y.json()["kural_sonuclari"]}
    assert "veritabanı yok" in kartlar["ILAC_COZUMLEME"]["mesaj"]
    assert kartlar["ILAC_TANI_UYUMU"]["durum"] == "KESINTI_RISKI"

"""EK-4/A ilaç ana tablosu: ayrıştırma, yükleyici, arama ve uç nokta.
SENTETİK VERİ: ilaç adları ve barkodlar uydurmadır (999... önekli); gerçek xlsx kullanılmaz, ağ yok."""
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import func, select, text

import ek4a
import ek4a_yukle
import main
from db import Ek4aIlac, Ek4aSurum, tablolari_olustur, veritabani_motoru
from ek4a import (
    Ek4aDeposu,
    Ek4aHatasi,
    ad_normalize,
    barkod_normalize,
    baslik_dogrula,
    eski_barkodlari_ayir,
    fiyat_basliklari,
    tarih_coz,
)

PROJE = Path(__file__).resolve().parent.parent
SURUM = "2026-10-02"
ARA_URL = "/api/v1/ilac/ara"

BASLIK = [
    "Kamu No", "Güncel Barkod", "İlaç Adı", "Eski Barkodlar", "Eşdeğer İlaç Grubu",
    "Terapötik Referans Grubu", "Listeye Giriş Tarihi", "Aktiflenme Tarihi", "Pasiflenme Tarihi",
    "Uygulanan İndirim Oranlarına Esas Durumu",
    "SENTETIK DILIM A (0 - 10,50 TL)", "SENTETIK DILIM B (10,51 - 20,75 TL)",
    "SENTETIK DILIM C (20,76 - 99,99 TL)", "SENTETIK DILIM D (100 TL ve üzeri)",
    "Özel İskonto", "Eczacı İskonto Oranı",
]


def _satir(kamu, barkod, ad, eski=None, giris=None, aktif=None, pasif=None, indirim="FİYAT KORUMALI"):
    return [kamu, barkod, ad, eski, "E000", "TRG-SENTETIK", giris, aktif, pasif, indirim,
            0.41, 0.31, 0.28, 0.11, 0, "%0"]


# 10 sentetik satır: bilinen tuzakların hepsi
SATIRLAR = [
    _satir("S0001", 9990000000011.0, "ÖRNEKOL 500 MG\n20 TABLET", giris=datetime(2020, 4, 1)),
    _satir("S0002", "9990000000028", "ŞURUPİN 100 ML", giris="01.04.2020\n11.05.2023"),
    _satir("S0003", " 9990000000035 ", "ÇALIŞMA   PREPARAT 5 MG", giris="12.03.2021/ 26.05.2023",
           indirim="FİYAT KORUMALI "),
    _satir("S0004", "0012345678905", "IĞDIRİN İLAÇ 10 MG", eski="9990000000400, 9990000000401"),
    _satir("S0005", 9990000000059, "DENEMEİLAÇ 1 G", pasif=datetime(2026, 1, 1)),
    _satir("S0006", "9990000000066", "GELECEKPASİF 2 MG", pasif=datetime(2027, 6, 1)),
    _satir("S0007", None, "BARKODSUZ 1 MG"),
    _satir("S0008", "9990000000028", "ŞURUPİN 100 ML YENİ", giris="geçersiz"),  # yinelenen barkod
    _satir("S0009", "9990000000097", "ZETA KOD 9990000000011 SENTETİK", giris="31.02.2021"),
    _satir("S0010", "9990000000103", "ÖRNEKOL FORT 1000 MG"),
]


def xlsx_yaz(yol: Path, satirlar=SATIRLAR, baslik=BASLIK) -> Path:
    kitap = Workbook()
    sayfa = kitap.active
    sayfa.append(["SGK EK-4/A SENTETİK TEST LİSTESİ"])
    sayfa.append([])
    sayfa.append(baslik)
    for s in satirlar:
        sayfa.append(s)
    sayfa.append([None] * 16)  # tamamen boş satır sayılmaz
    kitap.save(yol)
    return yol


@pytest.fixture
def xlsx(tmp_path):
    return xlsx_yaz(tmp_path / "sentetik_ek4a.xlsx")


@pytest.fixture
def engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


@pytest.fixture
def yuklu(engine, xlsx):
    ek4a_yukle.yukle(engine, ek4a_yukle.dosyayi_oku(xlsx, SURUM), SURUM, xlsx.name)
    return engine


def _say(engine, model=Ek4aIlac):
    with engine.connect() as b:
        return b.scalar(select(func.count()).select_from(model))


# ------------------------------------------------------------ Tarih ayrıştırma
@pytest.mark.parametrize("deger, beklenen", [
    (datetime(2020, 4, 1, 0, 0), (date(2020, 4, 1), date(2020, 4, 1), False)),
    (date(2021, 1, 2), (date(2021, 1, 2), date(2021, 1, 2), False)),
    ("05.06.2022", (date(2022, 6, 5), date(2022, 6, 5), False)),
    ("01.04.2020\n11.05.2023", (date(2020, 4, 1), date(2023, 5, 11), False)),
    ("12.03.2021/ 26.05.2023", (date(2021, 3, 12), date(2023, 5, 26), False)),
    ("2024-02-29", (date(2024, 2, 29), date(2024, 2, 29), False)),
    (None, (None, None, False)),
    ("   ", (None, None, False)),
    ("geçersiz", (None, None, True)),
    ("31.02.2021", (None, None, True)),
    ("31.02.2021 / 01.03.2021", (date(2021, 3, 1), date(2021, 3, 1), False)),
    (44000, (None, None, True)),  # Excel seri no tahmin edilmez
])
def test_tarih_coz(deger, beklenen):
    assert tarih_coz(deger) == beklenen


# ------------------------------------------------------------ Barkod
@pytest.mark.parametrize("deger, beklenen", [
    (9990000000011.0, "9990000000011"),
    (9990000000011, "9990000000011"),
    ("9990000000011", "9990000000011"),
    (" 999 000 000 0011 ", "9990000000011"),
    ("9990000000011\n", "9990000000011"),
    ("0012345678905", "0012345678905"),  # baştaki sıfır korunur
    ("9.990000000011E+12", "9990000000011"),  # Excel bilimsel gösterim
    ("9990000000011.0", "9990000000011"),
    (None, None), ("", None), ("   ", None), ("ABC", None), (12.5, None), (-5, None),
    (0, None), (float("nan"), None), (True, None), ("1,5", None),
])
def test_barkod_normalize(deger, beklenen):
    assert barkod_normalize(deger) == beklenen


def test_eski_barkodlar():
    assert eski_barkodlari_ayir("9990000000400, 9990000000401\n9990000000400") == ["9990000000400", "9990000000401"]
    assert eski_barkodlari_ayir(9990000000400.0) == ["9990000000400"]
    assert eski_barkodlari_ayir(0.5) == []
    assert eski_barkodlari_ayir(None) == []


# ------------------------------------------------------------ Ad normalizasyonu
def test_ad_normalize_turkce():
    assert ad_normalize("İLAÇ ŞURUP ĞÜÖÇ ı i") == "ilac surup guoc i i"
    assert ad_normalize("ılaç") == ad_normalize("İLAÇ") == ad_normalize("ilac") == "ilac"
    assert ad_normalize("  A\nB\t C ") == "a b c"
    assert ad_normalize(None) == "" and ad_normalize("") == ""


# ------------------------------------------------------------ Başlık ve fiyat dilimleri
def test_fiyat_basliklari_olduğu_gibi_ve_esikler_basliktan():
    fb = fiyat_basliklari(BASLIK)
    assert [b["baslik"] for b in fb] == BASLIK[10:14]
    assert fb[0]["esikler"] == [0.0, 10.5] and fb[3]["esikler"] == [100.0]
    # Eşikler kodda sabit değil: başka başlık -> başka eşik
    baska = BASLIK[:10] + ["X (0 - 7,25 TL)", None, "Y", "Z 1.000,50"] + BASLIK[14:]
    fb2 = fiyat_basliklari(baska)
    assert fb2[0]["esikler"] == [0.0, 7.25] and fb2[1] == {"sira": 2, "baslik": "", "esikler": []}
    assert fb2[3]["esikler"] == [1000.5]
    fb3 = fiyat_basliklari(BASLIK[:10] + ["10.5 - 2.500 TL", "151,25", "", ""] + BASLIK[14:])
    assert fb3[0]["esikler"] == [10.5, 2500.0] and fb3[1]["esikler"] == [151.25]


@pytest.mark.parametrize("baslik", [BASLIK[:15], ["A", "X", "Y"] + BASLIK[3:]])
def test_baslik_dogrula_yanlis_dosya(baslik):
    with pytest.raises(ValueError):
        baslik_dogrula(baslik)


# ------------------------------------------------------------ Dosya ayrıştırma
def test_dosya_ayristirma_ozeti(xlsx):
    ozet = ek4a_yukle.dosyayi_oku(xlsx, SURUM)
    assert ozet.satir_sayisi == 10
    assert ozet.bos_barkod == 1 and ozet.yinelenen_barkod == 1
    assert ozet.cozulemeyen_tarih == 2  # "geçersiz" ve "31.02.2021"
    assert len(ozet.gecerli_kayitlar()) == 8


def test_kayit_alanlari(xlsx):
    kayitlar = {k["barkod"]: k for k in ek4a_yukle.dosyayi_oku(xlsx, SURUM).gecerli_kayitlar()}
    a = kayitlar["9990000000011"]
    assert a["ilac_adi"] == "ÖRNEKOL 500 MG 20 TABLET"
    assert a["ilac_adi_ham"] == "ÖRNEKOL 500 MG\n20 TABLET"
    assert a["ilac_adi_normal"] == "ornekol 500 mg 20 tablet"
    assert a["etken_madde"] is None and a["liste_surumu"] == SURUM
    assert a["fiyat_dilimleri"][0] == {"sira": 1, "baslik": BASLIK[10], "esikler": [0.0, 10.5], "deger": 0.41}
    assert a["ozel_iskonto"] == "0" and a["eczaci_iskonto"] == "%0"
    c = kayitlar["9990000000035"]
    assert c["indirim_durumu"] == "FİYAT KORUMALI"  # sondaki boşluk silindi
    assert (c["ilk_giris_tarihi"], c["liste_giris_tarihi"]) == (date(2021, 3, 12), date(2023, 5, 26))
    assert c["tarih_ham"] == {"liste_giris": "12.03.2021/ 26.05.2023"}
    assert kayitlar["0012345678905"]["eski_barkodlar"] == ["9990000000400", "9990000000401"]
    # Yinelenen barkodda dosyadaki SON satır geçerli; çözülemeyen tarih NULL
    b = kayitlar["9990000000028"]
    assert b["ilac_adi"] == "ŞURUPİN 100 ML YENİ" and b["liste_giris_tarihi"] is None
    assert b["tarih_ham"] == {"liste_giris": "geçersiz"}


def test_adsiz_satir_atlanir():
    ozet = ek4a.satirlari_ayristir(BASLIK, [_satir("S1", "9990000000110", None),
                                            _satir("S2", "9990000000127", "   ")], SURUM)
    assert ozet.bos_ad == 2 and ozet.gecerli_kayitlar() == []


def test_tarih_degerli_fiyat_hucresi_json_olur():
    s = _satir("S1", "9990000000110", "X")
    s[10] = datetime(2026, 1, 1)
    s[11] = True
    kayit = ek4a.satirlari_ayristir(BASLIK, [s], SURUM).gecerli_kayitlar()[0]
    json.dumps(kayit["fiyat_dilimleri"])
    assert kayit["fiyat_dilimleri"][0]["deger"] == "2026-01-01T00:00:00"
    assert kayit["fiyat_dilimleri"][1]["deger"] == "True"


# ------------------------------------------------------------ Yükleme (upsert)
def test_yukle_ve_tekrar_calistirinca_satir_sayisi_degismez(engine, xlsx):
    ozet = ek4a_yukle.dosyayi_oku(xlsx, SURUM)
    ilk = ek4a_yukle.yukle(engine, ozet, SURUM, xlsx.name)
    assert ilk == {"yazilan": 8, "yeni": 8, "guncellenen": 0, "toplam": 8, "listede_olmayan_eski": {}}
    ikinci = ek4a_yukle.yukle(engine, ozet, SURUM, xlsx.name)
    assert ikinci["yeni"] == 0 and ikinci["guncellenen"] == 8 and ikinci["toplam"] == 8
    assert _say(engine) == 8 and _say(engine, Ek4aSurum) == 1
    with engine.connect() as b:
        s = b.execute(select(Ek4aSurum)).one()
        k = b.execute(select(Ek4aIlac.__table__).where(Ek4aIlac.barkod == "9990000000011")).one()
    assert s.kaynak_dosya_adi == "sentetik_ek4a.xlsx" and s.satir_sayisi == 8
    assert k.fiyat_dilimleri[3]["baslik"] == BASLIK[13] and k.etken_madde is None


def test_yeni_surum_eski_kayitlara_dokunmaz_ama_raporlar(engine, tmp_path):
    ek4a_yukle.yukle(engine, ek4a_yukle.dosyayi_oku(xlsx_yaz(tmp_path / "a.xlsx"), SURUM), SURUM, "a.xlsx")
    yeni = [list(s) for s in SATIRLAR[:4]]
    yeni[0][2] = "ÖRNEKOL 500 MG 20 TABLET (YENİ AD)"
    dosya = xlsx_yaz(tmp_path / "b.xlsx", satirlar=yeni)
    sonuc = ek4a_yukle.yukle(engine, ek4a_yukle.dosyayi_oku(dosya, "2026-11-01"), "2026-11-01", "b.xlsx")
    assert sonuc["yeni"] == 0 and sonuc["guncellenen"] == 4 and sonuc["toplam"] == 8
    assert sonuc["listede_olmayan_eski"] == {SURUM: 4}
    with engine.connect() as b:
        ad = b.scalar(select(Ek4aIlac.ilac_adi).where(Ek4aIlac.barkod == "9990000000011"))
        eski = b.scalar(select(Ek4aIlac.liste_surumu).where(Ek4aIlac.barkod == "9990000000103"))
    assert ad.endswith("(YENİ AD)") and eski == SURUM
    assert _say(engine, Ek4aSurum) == 2


def test_hata_olursa_hicbir_satir_yazilmaz(engine, xlsx, monkeypatch):
    # İlaç partileri (3'erli) yazıldıktan sonra sürüm kaydında yapay hata
    ozet = ek4a_yukle.dosyayi_oku(xlsx, SURUM)
    monkeypatch.setattr(ek4a_yukle, "PARTI", 3)
    gercek = ek4a_yukle._upsert_ifadesi

    def bozan(e):
        insert = gercek(e)

        def sayac(tablo):
            if tablo is Ek4aSurum.__table__:
                raise RuntimeError("yapay hata")
            return insert(tablo)
        return sayac

    monkeypatch.setattr(ek4a_yukle, "_upsert_ifadesi", bozan)
    with pytest.raises(RuntimeError):
        ek4a_yukle.yukle(engine, ozet, SURUM, xlsx.name)
    assert _say(engine) == 0  # ilk partiler yazılmıştı ama işlem geri alındı


def test_hucre_donusumleri():
    assert ek4a._metin(None) is None and ek4a._metin(12.0) == "12" and ek4a._metin(0.5) == "0.5"
    assert ek4a._metin("  A \n B ") == "A B" and ek4a._metin("   ") is None
    assert ek4a._deger(None) is None and ek4a._deger(" %10 ") == "%10" and ek4a._deger(7) == 7


def test_postgresql_upsert_ifadesi():
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    class Sahte:
        class dialect:
            name = "postgresql"
    assert ek4a_yukle._upsert_ifadesi(Sahte()) is pg_insert
    # PostgreSQL için derlenen ifade ON CONFLICT (barkod) DO UPDATE içerir (bağlantı kurulmaz)
    from sqlalchemy.dialects import postgresql
    t = Ek4aIlac.__table__
    ifade = pg_insert(t).values(barkod="9990000000011")
    ifade = ifade.on_conflict_do_update(index_elements=[t.c.barkod], set_={"ilac_adi": ifade.excluded.ilac_adi})
    assert "ON CONFLICT (barkod) DO UPDATE" in str(ifade.compile(dialect=postgresql.dialect()))


def test_desteklenmeyen_veritabani():
    class Sahte:
        class dialect:
            name = "mysql"
    with pytest.raises(RuntimeError):
        ek4a_yukle._upsert_ifadesi(Sahte())


# ------------------------------------------------------------ Komut satırı
def test_kuru_calistirma_veritabanina_yazmaz(xlsx, tmp_path, monkeypatch, capsys):
    yol = tmp_path / "kuru.db"
    e = veritabani_motoru(f"sqlite:///{yol.as_posix()}")
    tablolari_olustur(e)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{yol.as_posix()}")
    assert ek4a_yukle.main([str(xlsx), "--surum", SURUM, "--kuru-calistir"]) == 0
    cikti = capsys.readouterr().out
    assert _say(e) == 0 and _say(e, Ek4aSurum) == 0
    e.dispose()
    for satir in ("Satır sayısı: 10", "Çözülemeyen tarih hücresi: 2", "Boş/geçersiz barkod: 1",
                  "Yinelenen barkod: 1", "Yüklenecek benzersiz kayıt: 8", "veritabanına yazılmadı"):
        assert satir in cikti
    assert "ÖRNEKOL" not in cikti and "ornekol" not in cikti  # ilaç adları toplu dökülmez


def test_kuru_calistirma_database_url_gerektirmez(xlsx, capsys):
    assert ek4a_yukle.main([str(xlsx), "--surum", SURUM, "--kuru-calistir"]) == 0


def test_database_url_yoksa_acik_hata(xlsx, capsys):
    assert ek4a_yukle.main([str(xlsx), "--surum", SURUM]) == 1
    assert "DATABASE_URL" in capsys.readouterr().err


def test_cli_yukler_ve_adresi_yazdirmaz(xlsx, tmp_path, monkeypatch, capsys):
    yol = tmp_path / "gizli_klasor" / "yukle.db"
    yol.parent.mkdir()
    url = f"sqlite:///{yol.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    assert ek4a_yukle.main([str(xlsx), "--surum", SURUM]) == 0  # tabloları kendisi oluşturur
    assert ek4a_yukle.main([str(xlsx), "--surum", "2026-11-01"]) == 0
    cikti = capsys.readouterr()
    assert "Yazılan: 8 (yeni 8, güncellenen 0)" in cikti.out
    assert "Yazılan: 8 (yeni 0, güncellenen 8)" in cikti.out
    assert "Bu listede olmayan eski kayıt yok." in cikti.out
    assert "gizli_klasor" not in cikti.out + cikti.err and url not in cikti.out + cikti.err
    assert "ÖRNEKOL" not in cikti.out
    e = veritabani_motoru(url)
    with e.connect() as b:
        assert b.scalar(select(Ek4aSurum.kaynak_dosya_adi).where(Ek4aSurum.surum == SURUM)) == "sentetik_ek4a.xlsx"
    e.dispose()


def test_cli_eski_kayit_raporu(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{(tmp_path / 'r.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    ek4a_yukle.main([str(xlsx_yaz(tmp_path / "a.xlsx")), "--surum", SURUM])
    ek4a_yukle.main([str(xlsx_yaz(tmp_path / "b.xlsx", satirlar=SATIRLAR[:2])), "--surum", "2026-11-01"])
    assert f"liste_surumu {SURUM}): 6" in capsys.readouterr().out


def test_cli_veritabani_hatasi_geri_alinir(xlsx, tmp_path, monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError

    def patla(*a, **k):
        raise OperationalError("x", {}, Exception("gizli ayrinti"))

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'h.db').as_posix()}")
    monkeypatch.setattr(ek4a_yukle, "yukle", patla)
    assert ek4a_yukle.main([str(xlsx), "--surum", SURUM]) == 1
    hata = capsys.readouterr().err
    assert "geri alındı" in hata and "gizli ayrinti" not in hata


@pytest.mark.parametrize("surum", ["2026-13-01", "02.10.2026", "2026-10-2"])
def test_cli_gecersiz_surum(xlsx, surum, capsys):
    with pytest.raises(SystemExit) as e:
        ek4a_yukle.main([str(xlsx), "--surum", surum])
    assert e.value.code == 2


def test_cli_dosya_yok(tmp_path, capsys):
    assert ek4a_yukle.main([str(tmp_path / "yok.xlsx"), "--surum", SURUM]) == 2
    assert "bulunamadı" in capsys.readouterr().err


def test_cli_yanlis_bicim(tmp_path, capsys):
    yanlis = xlsx_yaz(tmp_path / "yanlis.xlsx", baslik=["A"] * 16)
    assert ek4a_yukle.main([str(yanlis), "--surum", SURUM]) == 2
    assert "EK-4/A biçiminde değil" in capsys.readouterr().err
    bozuk = tmp_path / "bozuk.xlsx"
    bozuk.write_bytes(b"xlsx degil")
    assert ek4a_yukle.main([str(bozuk), "--surum", SURUM]) == 2
    assert "Dosya okunamadı" in capsys.readouterr().err


def test_bos_sayfa(tmp_path):
    kitap = Workbook()
    kitap.active.append(["yalnızca başlık öncesi"])
    kitap.save(tmp_path / "bos.xlsx")
    with pytest.raises(ValueError):
        ek4a_yukle.dosyayi_oku(tmp_path / "bos.xlsx", SURUM)


# ------------------------------------------------------------ Arama
BUGUN = date(2026, 12, 24)


def _ara(engine, q, limit=10):
    return Ek4aDeposu(engine).ek4a_ara(q, limit, bugun=BUGUN)


@pytest.mark.parametrize("q", ["örnekol", "ORNEKOL", "Örnekol", "ÖRNEKOL", "ornekol"])
def test_arama_turkce_karakter_farki_yok(yuklu, q):
    # ada göre sıralı: "ornekol 500 ..." < "ornekol fort ..."
    assert [r["barkod"] for r in _ara(yuklu, q)] == ["9990000000011", "9990000000103"]


def test_arama_noktasiz_i_ve_sapkasiz(yuklu):
    assert _ara(yuklu, "ığdırin ilaç") == _ara(yuklu, "IGDIRIN ILAC") == _ara(yuklu, "Iğdırin İlaç")
    assert [r["barkod"] for r in _ara(yuklu, "igdirin")] == ["0012345678905"]


def test_arama_tum_kelimeler_aranir(yuklu):
    assert [r["barkod"] for r in _ara(yuklu, "ornekol 1000")] == ["9990000000103"]
    assert _ara(yuklu, "ornekol yok") == []


def test_arama_barkod_tam_eslesme_once(yuklu):
    # 9990000000011 hem bir kaydın barkodu hem de başka bir kaydın ADINDA geçiyor
    sonuc = _ara(yuklu, "9990000000011")
    assert [(r["barkod"], r["eslesme"]) for r in sonuc] == [("9990000000011", "barkod"), ("9990000000097", "ad")]
    assert _ara(yuklu, " 0012345678905 ")[0]["eslesme"] == "barkod"


def test_arama_pasif_isaretli(yuklu):
    assert _ara(yuklu, "denemeilac")[0]["pasif"] is True
    gelecek = _ara(yuklu, "gelecekpasif")[0]
    assert gelecek["pasif"] is False and gelecek["pasiflenme_tarihi"] == date(2027, 6, 1)
    assert _ara(yuklu, "surupin")[0]["pasif"] is False


def test_arama_limit_ve_bos(yuklu):
    assert len(_ara(yuklu, "mg", limit=2)) == 2
    assert len(_ara(yuklu, "mg", limit=999)) <= ek4a.ARAMA_EN_FAZLA
    assert _ara(yuklu, "   ") == []
    assert len(_ara(yuklu, "9990000000011", limit=1)) == 1


def test_arama_like_jokerleri_kacirilir(yuklu):
    assert _ara(yuklu, "%") == [] and _ara(yuklu, "_") == []


def test_arama_varsayilan_bugun(yuklu):
    assert Ek4aDeposu(yuklu).ek4a_ara("denemeilac")[0]["pasif"] is True


def test_arama_tablo_yoksa_hata():
    e = veritabani_motoru("sqlite://")
    try:
        with pytest.raises(Ek4aHatasi):
            Ek4aDeposu(e).ek4a_ara("x")
    finally:
        e.dispose()


def test_depo_ortamdan(monkeypatch):
    assert ek4a.ek4a_deposu_ortamdan() is None
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    d = ek4a.ek4a_deposu_ortamdan()
    assert isinstance(d, Ek4aDeposu)
    d._engine.dispose()


# ------------------------------------------------------------ Uç nokta
@pytest.fixture
def api(yuklu, motor):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_ek4a_deposu] = lambda: Ek4aDeposu(yuklu)
    try:
        with TestClient(main.app) as c:
            yield c
    finally:
        main.app.dependency_overrides.clear()


def test_uc_nokta_arama(api):
    y = api.get(ARA_URL, params={"q": "örnekol", "limit": 1})
    assert y.status_code == 200
    sonuc = y.json()["sonuclar"]
    # Beklenti değişti (etkin madde eşlemesi görevi): sonuçlara etken_madde ve etken_madde_onay
    # eklendi; türetme yapılmamış tabloda ikisi de null döner.
    assert len(sonuc) == 1 and set(sonuc[0]) == {
        "barkod", "ilac_adi", "kamu_no", "esdeger_grup", "indirim_durumu", "pasiflenme_tarihi",
        "pasif", "liste_surumu", "eslesme", "etken_madde", "etken_madde_onay"}
    assert sonuc[0]["etken_madde"] is None and sonuc[0]["etken_madde_onay"] is None
    assert api.get(ARA_URL, params={"q": "9990000000011"}).json()["sonuclar"][0]["eslesme"] == "barkod"


@pytest.mark.parametrize("params", [
    {"q": "a" * 81}, {"q": ""}, {"q": "x", "limit": 0}, {"q": "x", "limit": 51}, {"q": "x", "limit": "çok"}, {},
])
def test_uc_nokta_sinirlar_ve_422_degeri_geri_yazmaz(api, params):
    y = api.get(ARA_URL, params=params)
    assert y.status_code == 422
    assert "input" not in y.json()["detail"][0]
    if params.get("q"):
        assert params["q"] not in y.text
    if "limit" in params:
        assert '"çok"' not in y.text and "\\u00e7ok" not in y.text


def test_uc_nokta_80_karakter_kabul(api):
    assert api.get(ARA_URL, params={"q": "a" * 80}).status_code == 200
    assert api.get(ARA_URL, params={"q": "mg", "limit": 50}).status_code == 200


def test_uc_nokta_veritabani_yoksa_503(motor):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    try:
        with TestClient(main.app) as c:
            y = c.get(ARA_URL, params={"q": "x"})
    finally:
        main.app.dependency_overrides.clear()
    assert y.status_code == 503 and "DATABASE_URL" in y.json()["detail"]


def test_uc_nokta_tablo_okunamazsa_503(motor):
    e = veritabani_motoru("sqlite://")  # tablo yok
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_ek4a_deposu] = lambda: Ek4aDeposu(e)
    try:
        with TestClient(main.app) as c:
            y = c.get(ARA_URL, params={"q": "x"})
    finally:
        main.app.dependency_overrides.clear()
        e.dispose()
    assert y.status_code == 503 and y.json() == {"detail": "EK-4/A tablosuna ulaşılamadı."}


def test_uc_nokta_auth_aktifken_oturumsuz_401(yuklu, motor):
    from auth import KimlikDeposu
    from tests.test_auth import Saat, hizli_hasher

    depo = KimlikDeposu(yuklu, hasher=hizli_hasher(), saat=Saat(), ip_anahtari=b"t")
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_kimlik_deposu] = lambda: depo
    main.app.dependency_overrides[main.get_ek4a_deposu] = lambda: Ek4aDeposu(yuklu)
    try:
        with TestClient(main.app) as c:
            y = c.get(ARA_URL, params={"q": "ornekol"})
    finally:
        main.app.dependency_overrides.clear()
    assert y.status_code == 401 and "ORNEKOL" not in y.text


def test_get_ek4a_deposu_ortamdan(monkeypatch):
    assert main.get_ek4a_deposu() is None


# ------------------------------------------------------------ Şema ve kural motoru
def test_tablolar_ve_indeksler():
    t = Ek4aIlac.__table__
    assert t.c.barkod.unique and t.c.ilac_adi_normal.index and t.c.etken_madde.nullable
    assert {"ek4a_ilac", "ek4a_surum"} <= set(t.metadata.tables)
    sql = (PROJE / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE INDEX ix_ek4a_ilac_ilac_adi_normal ON ek4a_ilac (ilac_adi_normal);" in sql
    assert "barkod                   VARCHAR(20) NOT NULL UNIQUE" in sql


def test_ek4a_tablolarinda_hasta_alani_yok():
    for tablo in (Ek4aIlac.__table__, Ek4aSurum.__table__):
        for sutun in tablo.columns.keys():
            assert not any(s in sutun for s in ("hasta", "patient", "tc", "recete"))


def test_kural_motoru_ek4a_kontrolunu_okumaz(motor):
    kurallar = json.loads((PROJE / "sut_rules.json").read_text(encoding="utf-8"))
    assert kurallar["ek4a_kontrol"]["aktif"] is False
    assert "eczacıyla doğrulanacak" in kurallar["ek4a_kontrol"]["not"]
    assert "ek4a" not in (PROJE / "rule_engine.py").read_text(encoding="utf-8").lower()
    assert motor.kural_seti["ek4a_kontrol"]["aktif"] is False  # yükleniyor, ama kullanılmıyor


def test_sunucu_openpyxl_gerektirmez():
    for dosya in ("ek4a.py", "main.py", "db.py"):
        kaynak = (PROJE / dosya).read_text(encoding="utf-8")
        assert "import openpyxl" not in kaynak and "from openpyxl" not in kaynak


def test_gercek_veri_klasoru_gitignore_icinde():
    assert "veri/" in (PROJE / ".gitignore").read_text(encoding="utf-8").splitlines()

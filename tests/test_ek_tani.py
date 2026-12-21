"""Ek tanı kodları ve RUTIN_KONTROL_TANISI (eczacı beyanı, SUT ile doğrulanmadı).
sut_rules.json rutin_kontrol_onekleri: ["Z00"]."""
import json

import pytest

from rule_engine import ECZACI_BEYANI, SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU, SAHTE_ICD_SATIRLARI
from tests.test_rule_engine import kurallar, metformin_girdi, tek_kural

EK_SATIRLAR = [("Z00.0", "Genel tıbbi muayene"), ("Z00", "Genel muayene ve inceleme"),
               ("Z01", "Diğer özel muayeneler")]


@pytest.fixture
def z_motor(tmp_path):
    """Sahte CSV'ye Z00/Z01 kayıtları eklenmiş motor (ilaç bazlı kurallar kapalı)."""
    yol = tmp_path / "icd_z.csv"
    satirlar = ["icd_code,description"] + [f'{k},"{a}"' for k, a in SAHTE_ICD_SATIRLARI + EK_SATIRLAR]
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return SutKuralMotoru(yol, GERCEK_KURAL_YOLU, ilac_yolu=tmp_path / "yok.json")


def _analiz(m, **ek):
    return m.analiz_et(metformin_girdi(**ek))


def test_json_yalniz_z00():
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    assert veri["rutin_kontrol_onekleri"] == ["Z00"]
    assert "eczacı beyanı, SUT ile doğrulanmadı" in veri["rutin_kontrol_not"]


# ------------------------------------------------------------- RUTIN_KONTROL_TANISI
def test_z00_ek_tani_yoksa_kesinti(z_motor):
    yanit = _analiz(z_motor, icd_kodu="Z00.0")
    sonuc = tek_kural(yanit, "RUTIN_KONTROL_TANISI")
    assert sonuc.durum == "KESINTI_RISKI"
    assert "rutin kontrol muayenesi tek başına ödenmez, ek tanı gerekli" in sonuc.mesaj
    assert "geçerli bir ek tanı yok" in sonuc.mesaj and ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("ana", ["Z00.0", "z000", " Z00 "])
def test_z00_yazimlari(z_motor, ana):
    assert tek_kural(_analiz(z_motor, icd_kodu=ana), "RUTIN_KONTROL_TANISI").durum == "KESINTI_RISKI"


def test_z00_gecerli_ek_tani_ile_uygun(z_motor):
    yanit = _analiz(z_motor, icd_kodu="Z00.0", ek_tani_kodlari=["E11.6"])
    sonuc = tek_kural(yanit, "RUTIN_KONTROL_TANISI")
    assert sonuc.durum == "UYGUN" and "E11.6" in sonuc.mesaj
    # Ana tanı Z00 metformin için uygun değil ama ek tanı E11.6 uygun
    tani = tek_kural(yanit, "ILAC_TANI_UYUMU")
    assert tani.durum == "UYGUN" and "ek tanı E11.6 uygundur" in tani.mesaj
    assert yanit.genel_durum == "UYGUN"


@pytest.mark.parametrize("ekler", [["Z00"], ["Z00.0"], ["Z00", "z00.0"]])
def test_ek_tanida_yalniz_z00_kesinti(z_motor, ekler):
    sonuc = tek_kural(_analiz(z_motor, icd_kodu="Z00.0", ek_tani_kodlari=ekler), "RUTIN_KONTROL_TANISI")
    assert sonuc.durum == "KESINTI_RISKI" and "ek tanılarda yalnızca rutin kontrol kodu var" in sonuc.mesaj


def test_gecersiz_ek_tani_gecerli_sayilmaz(z_motor):
    yanit = _analiz(z_motor, icd_kodu="Z00.0", ek_tani_kodlari=["X99.9"])
    ek_kartlari = [s for s in kurallar(yanit, "ICD_GECERLILIK") if "ek tanı" in s.kural_adi]
    assert len(ek_kartlari) == 1 and ek_kartlari[0].durum == "KESINTI_RISKI"
    assert "Ek tanı 'X99.9' ICD-10 listesinde bulunamadı" in ek_kartlari[0].mesaj
    assert "geçerli bir ek tanı yok" in tek_kural(yanit, "RUTIN_KONTROL_TANISI").mesaj


def test_ek_tani_uyumsuzsa_tani_kesinti(z_motor):
    # Z00 + I10: rutin kontrol kuralı UYGUN (ek tanı var), ama metformin için tanı uyumsuz
    yanit = _analiz(z_motor, icd_kodu="Z00.0", ek_tani_kodlari=["I10"])
    assert tek_kural(yanit, "RUTIN_KONTROL_TANISI").durum == "UYGUN"
    tani = tek_kural(yanit, "ILAC_TANI_UYUMU")
    assert tani.durum == "KESINTI_RISKI" and "ek tanılar: I10" in tani.mesaj


def test_z00_disi_anada_rutin_kart_yok(z_motor):
    assert kurallar(_analiz(z_motor, icd_kodu="E11.6"), "RUTIN_KONTROL_TANISI") == []
    # Başka Z kodu eklenmedi: Z01 rutin kontrol sayılmaz
    assert kurallar(_analiz(z_motor, icd_kodu="Z01"), "RUTIN_KONTROL_TANISI") == []


def test_ek_tani_ana_tanisi_uyumsuz_receteyi_kurtarir(z_motor):
    yanit = _analiz(z_motor, icd_kodu="I10", ek_tani_kodlari=["E11"])
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").durum == "UYGUN"


# ------------------------------------------------------------- ICD_GECERLILIK kartları
def test_her_ek_tani_ayri_kart(z_motor):
    yanit = _analiz(z_motor, ek_tani_kodlari=["E78", "X99.9", "I10"])
    kartlar = kurallar(yanit, "ICD_GECERLILIK")
    assert len(kartlar) == 4  # ana + 3 ek
    ek = [(s.durum, s.mesaj) for s in kartlar if "ek tanı" in s.kural_adi]
    assert ek == [("UYGUN", "Ek tanı: E78 - Lipoprotein metabolizması bozuklukları"),
                  ("KESINTI_RISKI", "Ek tanı 'X99.9' ICD-10 listesinde bulunamadı."),
                  ("UYGUN", "Ek tanı: I10 - Esansiyel (primer) hipertansiyon")]


def test_ek_tani_yoksa_eski_davranis(z_motor):
    yanit = _analiz(z_motor)
    assert len(kurallar(yanit, "ICD_GECERLILIK")) == 1
    assert tek_kural(yanit, "ILAC_TANI_UYUMU").mesaj.endswith("tanısı uygundur.")


def test_ilac_tani_kesinti_mesaji_ek_tanisiz_degismedi(z_motor):
    tani = tek_kural(_analiz(z_motor, icd_kodu="I10"), "ILAC_TANI_UYUMU")
    assert tani.mesaj == "Oral Antidiyabetikler ve İnsülinler için I10 tanısı SUT'a uygun değil."


def test_bosluk_ek_tani_atlanir(z_motor):
    # "   " şemadaki 3 karakter sınırını geçer ama kırpılınca boştur: kart üretilmez
    yanit = _analiz(z_motor, ek_tani_kodlari=["   "])
    assert len(kurallar(yanit, "ICD_GECERLILIK")) == 1


def test_izinli_onek_yoksa_tani_uygun():
    grup = {"group_name": "Test grubu", "allowed_icd_prefixes": []}
    sonuc = SutKuralMotoru._kontrol_ilac_tani(metformin_girdi(icd_kodu="I10"), grup, ["E11"])
    assert sonuc.durum == "UYGUN" and sonuc.mesaj == "Test grubu için I10 tanısı uygundur."


@pytest.mark.parametrize("deger", ["Z00", [""], [1], {"a": 1}])
def test_gecersiz_rutin_onekleri_acilista_hata(sahte_csv, tmp_path, deger):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri["rutin_kontrol_onekleri"] = deger
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="rutin_kontrol_onekleri"):
        SutKuralMotoru(sahte_csv, yol)

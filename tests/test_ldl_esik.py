"""Statin LDL eşiği (LDL_ESIK) ve LDL ölçüm aralığı (LDL_OLCUM_ARALIGI).
Kaynak: eczacı beyanı + SUT 4.2.28 metni, resmi sürümle doğrulanacak. Eşikler sut_rules.json
GRUP_C_STATIN.ldl_esikleri'nde."""
import json
from datetime import date, timedelta

import pytest

from rule_engine import SUT_4228_NOTU, SutKuralMotoru
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, statin_girdi, tek_kural


def _ldl(motor, ldl, risk=None, yuksek=None, **ek):
    # statin_girdi varsayılan olarak yuksek_risk_durumu=True verir; burada açıkça geçilir
    return motor.analiz_et(statin_girdi(
        rapor_metni=f"LDL {ldl} mg/dL, ALT 31 U/L, AST 28 U/L.",
        risk_faktoru_sayisi=risk, yuksek_risk_durumu=yuksek, **ek))


# ------------------------------------------------------- İstenen senaryolar
@pytest.mark.parametrize("ldl, risk, yuksek, beklenen", [
    (200, 0, False, "UYGUN"),            # (a) LDL > 190, risk yok
    (200, None, None, "UYGUN"),          # (a) risk bilgisi gerekmez
    (170, 2, None, "UYGUN"),             # (b) LDL > 160 ve 2 risk
    (170, 1, False, "KESINTI_RISKI"),    # (b) için 1 risk yetmez, yüksek risk yok
    (140, 3, None, "UYGUN"),             # (c) LDL > 130 ve 3 risk
    (100, None, True, "UYGUN"),          # yüksek risk yolu: LDL > 70
    (100, None, False, "KESINTI_RISKI"),  # hiçbir risk sayısı 100'de uygunluk sağlamaz
    (100, 0, False, "KESINTI_RISKI"),
    (60, None, None, "KESINTI_RISKI"),   # 70 ve altı: hiçbir yol yok
    (60, 3, True, "KESINTI_RISKI"),
    (170, None, None, "UYARI"),          # bilgi girilmemiş
])
def test_ldl_esik_senaryolari(motor, ldl, risk, yuksek, beklenen):
    sonuc = tek_kural(_ldl(motor, ldl, risk, yuksek), "LDL_ESIK")
    assert sonuc.durum == beklenen
    assert SUT_4228_NOTU in sonuc.mesaj


def test_bilgi_eksik_mesaji(motor):
    sonuc = tek_kural(_ldl(motor, 170), "LDL_ESIK")
    assert "risk faktörü bilgisi eksik" in sonuc.mesaj
    assert "eşik kontrolü tamamlanamadı" in sonuc.mesaj
    assert "ek risk faktörü sayısı" in sonuc.mesaj and "yüksek riskli durum" in sonuc.mesaj


@pytest.mark.parametrize("ldl, risk, yuksek, eksik_alan", [
    (170, 1, None, "yüksek riskli durum"),        # yüksek risk Var olsaydı uygun olurdu
    (170, None, False, "ek risk faktörü sayısı"),  # 2 risk olsaydı uygun olurdu
    (140, 2, None, "yüksek riskli durum"),
])
def test_tek_alan_eksikse_uyari(motor, ldl, risk, yuksek, eksik_alan):
    sonuc = tek_kural(_ldl(motor, ldl, risk, yuksek), "LDL_ESIK")
    assert sonuc.durum == "UYARI" and eksik_alan in sonuc.mesaj


@pytest.mark.parametrize("ldl, risk, beklenen", [
    (190, None, "UYARI"),   # 190 > 190 değil: (a) sağlanmaz, bilgi eksik
    (191, None, "UYGUN"),
    (160, 2, "UYARI"),      # 160 > 160 değil; yüksek risk bilinmiyor
    (130, 3, "UYARI"),
    (131, 3, "UYGUN"),
])
def test_esik_sinirlari_buyuktur(motor, ldl, risk, beklenen):
    assert tek_kural(_ldl(motor, ldl, risk), "LDL_ESIK").durum == beklenen


def test_ldl_70_yuksek_riskte_kesinti(motor):
    # Yüksek risk yolu LDL > 70 ister; tam 70 uygun değil
    assert tek_kural(_ldl(motor, 70, yuksek=True), "LDL_ESIK").durum == "KESINTI_RISKI"


def test_ldl_esik_kesinti_genel_durum(motor):
    yanit = _ldl(motor, 170, 1, False)
    assert yanit.genel_durum == "KESINTI_RISKI"


# ------------------------------------------- Mevcut LDL varlık kuralı aynen kalır
def test_raporda_ldl_yoksa_esik_karti_yok_varlik_kesinti(motor):
    yanit = motor.analiz_et(statin_girdi(rapor_metni="Hiperlipidemi. ALT 31 U/L.",
                                         risk_faktoru_sayisi=3, yuksek_risk_durumu=True))
    assert kurallar(yanit, "LDL_ESIK") == []
    assert kurallar(yanit, "LDL_OLCUM_ARALIGI") == []
    assert tek_kural(yanit, "LAB_LDL").durum == "KESINTI_RISKI"


def test_rapor_metni_yoksa_esik_karti_yok(motor):
    yanit = motor.analiz_et(statin_girdi(rapor_metni=None))
    assert kurallar(yanit, "LDL_ESIK") == []
    assert tek_kural(yanit, "LAB_LDL").durum == "UYARI"


def test_statin_disi_grupta_kural_yok(motor):
    from tests.test_rule_engine import metformin_girdi
    yanit = motor.analiz_et(metformin_girdi(rapor_metni="HbA1c 8,2, LDL 200", risk_faktoru_sayisi=3))
    assert kurallar(yanit, "LDL_ESIK") == []


# ------------------------------------------------------------- Ölçüm aralığı
D1 = date(2026, 10, 1)


def _tarihler(gun):
    return [D1, D1 + timedelta(days=gun)]


def test_iki_olcum_3_gun_arayla_uyari(motor):
    sonuc = tek_kural(_ldl(motor, 200, ldl_olcum_tarihleri=_tarihler(3)), "LDL_OLCUM_ARALIGI")
    assert sonuc.durum == "UYARI"
    assert "3 gün" in sonuc.mesaj
    assert ("Eczacıya göre devam raporunda da gerekli; SUT yenilemede yeni tetkik istemiyor, "
            "netleşecek") in sonuc.mesaj
    assert SUT_4228_NOTU in sonuc.mesaj


@pytest.mark.parametrize("gun, beklenen", [(0, "UYARI"), (6, "UYARI"), (7, "UYGUN"), (-3, "UYARI"), (30, "UYGUN")])
def test_olcum_araligi_siniri(motor, gun, beklenen):
    # -3: tarihler ters sırada girilse de aralık mutlak değerle hesaplanır
    sonuc = tek_kural(_ldl(motor, 170, risk=2, ldl_olcum_tarihleri=_tarihler(gun)), "LDL_OLCUM_ARALIGI")
    assert sonuc.durum == beklenen and SUT_4228_NOTU in sonuc.mesaj


@pytest.mark.parametrize("tarihler", [None, [], [D1]])
def test_iki_tarih_yoksa_aralik_karti_yok(motor, tarihler):
    yanit = _ldl(motor, 200, ldl_olcum_tarihleri=tarihler)
    assert kurallar(yanit, "LDL_OLCUM_ARALIGI") == []
    assert tek_kural(yanit, "LDL_ESIK").durum == "UYGUN"


def test_yuksek_risk_yolunda_aralik_karti_yok(motor):
    # (a)(b)(c) yolu değil, yüksek risk yolu: ölçüm aralığı kontrol edilmez
    yanit = _ldl(motor, 100, yuksek=True, ldl_olcum_tarihleri=_tarihler(3))
    assert tek_kural(yanit, "LDL_ESIK").durum == "UYGUN"
    assert kurallar(yanit, "LDL_OLCUM_ARALIGI") == []


@pytest.mark.parametrize("ldl, risk, yuksek", [(170, None, None), (170, 1, False), (60, None, None)])
def test_esik_saglanmazsa_aralik_karti_yok(motor, ldl, risk, yuksek):
    yanit = _ldl(motor, ldl, risk, yuksek, ldl_olcum_tarihleri=_tarihler(3))
    assert kurallar(yanit, "LDL_OLCUM_ARALIGI") == []


def test_a_yolu_ve_yuksek_risk_birlikteyse_aralik_kontrol_edilir(motor):
    # LDL 200 hem (a) hem yüksek risk yolundan geçer: (a) yolu olduğu için aralık kontrol edilir
    yanit = _ldl(motor, 200, yuksek=True, ldl_olcum_tarihleri=_tarihler(3))
    assert tek_kural(yanit, "LDL_OLCUM_ARALIGI").durum == "UYARI"


# --------------------------------------------------------- JSON ve yükleyici
def test_gercek_dosyada_esikler_ve_not():
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    statin = next(g for g in veri["drug_groups"] if g["group_code"] == "GRUP_C_STATIN")
    esikler = statin["ldl_esikleri"]
    assert [(y["yol"], y["ldl_buyuktur"], y["min_risk_faktoru"]) for y in esikler["risk_yollari"]] == [
        ("a", 190, 0), ("b", 160, 2), ("c", 130, 3)]
    assert esikler["yuksek_risk_ldl_buyuktur"] == 70
    assert esikler["olcum_araligi_min_gun"] == 7
    assert "doğrulanacak" in esikler["not"]
    # Yalnızca statin grubunda tanımlı
    assert [g["group_code"] for g in veri["drug_groups"] if "ldl_esikleri" in g] == ["GRUP_C_STATIN"]


def _bozuk(tmp_path, degisiklik):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    statin = next(g for g in veri["drug_groups"] if g["group_code"] == "GRUP_C_STATIN")
    degisiklik(statin["ldl_esikleri"]) if callable(degisiklik) else statin.update(ldl_esikleri=degisiklik)
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    return yol


@pytest.mark.parametrize("degisiklik", [
    [], {"risk_yollari": []},
    lambda e: e.update(risk_yollari="a"),
    lambda e: e["risk_yollari"][0].update(ldl_buyuktur="190"),
    lambda e: e["risk_yollari"][0].update(ldl_buyuktur=True),
    lambda e: e["risk_yollari"][0].pop("yol"),
    lambda e: e["risk_yollari"][1].update(min_risk_faktoru=4),
    lambda e: e["risk_yollari"][1].update(min_risk_faktoru=1.5),
    lambda e: e.update(yuksek_risk_ldl_buyuktur=None),
    lambda e: e.update(olcum_araligi_min_gun=0),
    lambda e: e.update(olcum_araligi_min_gun=True),
])
def test_bozuk_ldl_esikleri_acilista_hata(sahte_csv, tmp_path, degisiklik):
    with pytest.raises(ValueError, match="ldl_esikleri"):
        SutKuralMotoru(sahte_csv, _bozuk(tmp_path, degisiklik))

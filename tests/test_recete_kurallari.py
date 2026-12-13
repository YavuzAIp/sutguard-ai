"""
Reçete ve rapor kuralları: RECETE_GECERLILIK, DOZ_SEMASI, RAPOR_DOZ, RAPOR_SURESI,
RAPOR_GEREKLI ve statin LDL varlık kontrolü.

Takvim (2026 Kasım): 6 Cuma · 7 Cumartesi · 8 Pazar · 9 Pazartesi · 10 Salı · 11 Çarşamba ·
12 Perşembe · 13 Cuma · 16 Pazartesi.
"""
import json
from datetime import date

import pytest

from rule_engine import (
    ECZACI_BEYANI,
    SutKuralMotoru,
    doz_semasindan_gunluk_tablet,
    gunluk_tablete_cevir,
    is_gunu_ekle,
)
from tests.conftest import GERCEK_KURAL_YOLU
from tests.test_rule_engine import kurallar, metformin_girdi, statin_girdi, tek_kural

CUMA, CUMARTESI, PAZAR = date(2026, 11, 6), date(2026, 11, 7), date(2026, 11, 8)
PAZARTESI, SALI, CARSAMBA, PERSEMBE = date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11), date(2026, 11, 12)
SONRAKI_CUMA, SONRAKI_PAZARTESI = date(2026, 11, 13), date(2026, 11, 16)


def _recete(motor, recete, teslim, **diger):
    yanit = motor.analiz_et(metformin_girdi(recete_tarihi=recete, teslim_tarihi=teslim, **diger))
    return tek_kural(yanit, "RECETE_GECERLILIK"), yanit


def _kural_dosyasi(tmp_path, **degisiklik):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    veri.update(degisiklik)
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    # Tatil dosyası kural dosyasının yanında aranır: gerçek resmi_tatiller.json'u da kopyala
    gercek_tatil = GERCEK_KURAL_YOLU.parent / "resmi_tatiller.json"
    (tmp_path / "resmi_tatiller.json").write_bytes(gercek_tatil.read_bytes())
    return yol


def _tatil_dosyasi(tmp_path, icerik):
    yol = tmp_path / "tatiller.json"
    yol.write_text(json.dumps(icerik), encoding="utf-8")
    return yol


# ---------------------------------------------------------- İş günü hesabı
@pytest.mark.parametrize(
    "baslangic, n, ayni_gun, tatiller, beklenen",
    [
        (CUMA, 4, False, set(), PERSEMBE),              # Cmt-Paz atlanır: Pzt Sal Çar Per
        (CUMARTESI, 4, False, set(), PERSEMBE),         # Hafta sonu reçetesi: Pzt'den sayılır
        (PAZARTESI, 4, False, set(), SONRAKI_CUMA),     # Reçete günü sayılmaz: Sal..Cum
        (PAZARTESI, 4, True, set(), PERSEMBE),          # Reçete günü sayılırsa: Pzt..Per
        (CUMARTESI, 1, True, set(), PAZARTESI),         # Aynı gün sayımı hafta sonunu saymaz
        (CUMA, 4, False, {SALI}, SONRAKI_CUMA),         # Salı tatil: Pzt Çar Per Cum
        (CUMA, 1, False, {PAZARTESI, SALI}, CARSAMBA),
    ],
)
def test_is_gunu_ekle(baslangic, n, ayni_gun, tatiller, beklenen):
    assert is_gunu_ekle(baslangic, n, frozenset(tatiller), ayni_gun) == beklenen


# ----------------------------------------------------- RECETE_GECERLILIK
# Varsayılan sayım artık "ayni_gun_dahil" (eczacı beyanı): reçete günü 1. iş günü sayılır,
# Cuma yazılan reçetenin son teslim günü Çarşamba. Önceki varsayılan "ikisi" idi ve Perşembe
# teslimi UYARI veriyordu; o davranış aşağıda "ikisi" ayarını açıkça seçen testlerde korunuyor.
B_YONTEMI = "(yöntem: reçete günü dahil)"


@pytest.fixture
def ikisi_motor(sahte_csv, tmp_path):
    """gun_sayimi_baslangici='ikisi' (A ve B birlikte; ayrışırsa UYARI) ile kurulan motor."""
    return SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, gun_sayimi_baslangici="ikisi"))


def test_gercek_ayar_ayni_gun_dahil(motor):
    assert motor.kural_seti["gun_sayimi_baslangici"] == "ayni_gun_dahil"
    assert "eczacı beyanı; ikisi (A/B) UYARI modu artık varsayılan değil" in motor.kural_seti["gun_sayimi_not"]


def test_cuma_recete_carsamba_teslim_uygun(motor):
    sonuc, yanit = _recete(motor, CUMA, CARSAMBA)
    assert sonuc.durum == "UYGUN"
    assert f"son geçerli teslim günü 2026-11-11 (Çarşamba) {B_YONTEMI}" in sonuc.mesaj
    assert ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == "UYGUN"


def test_cuma_recete_persembe_teslim_kesinti(motor):
    # Eskiden ("ikisi") UYARI'ydı; artık yalnız B uygulandığı için Perşembe süre dışı.
    sonuc, yanit = _recete(motor, CUMA, PERSEMBE)
    assert sonuc.durum == "KESINTI_RISKI"
    assert sonuc.mesaj.startswith("Reçetenin süresi dolmuş.")
    assert yanit.genel_durum == "KESINTI_RISKI"


def test_ikisi_modu_cuma_recete_persembe_uyari(ikisi_motor):
    # "ikisi" seçilirse eski davranış: A (Perşembe) ve B (Çarşamba) ayrışır -> UYARI
    sonuc, yanit = _recete(ikisi_motor, CUMA, PERSEMBE)
    assert sonuc.durum == "UYARI"
    assert "Sayım yöntemi eczacıyla doğrulanmalı" in sonuc.mesaj
    assert "A (reçete günü sayılmadan): 2026-11-12 (Perşembe)" in sonuc.mesaj
    assert "B (reçete günü dahil): 2026-11-11 (Çarşamba)" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"
    assert _recete(ikisi_motor, CUMA, CARSAMBA)[0].durum == "UYGUN"


def test_cuma_recete_sonraki_cuma_teslim_kesinti(motor):
    sonuc, yanit = _recete(motor, CUMA, SONRAKI_CUMA)  # Cuma + 7 gün: iki yönteme göre de geçmiş
    assert sonuc.durum == "KESINTI_RISKI"
    assert sonuc.mesaj.startswith("Reçetenin süresi dolmuş.")
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("teslim", [CUMA, CUMARTESI, PAZAR, PAZARTESI, SALI, CARSAMBA])
def test_recete_hafta_sonu_atlanir_teslim_uygun(motor, teslim):
    assert _recete(motor, CUMA, teslim)[0].durum == "UYGUN"


def test_pazartesi_recete_son_gun_persembe(motor):
    # B: Pzt, Sal, Çar, Per -> Perşembe. (Eskiden "ikisi" ile Cuma teslimi UYARI'ydı.)
    sonuc, _ = _recete(motor, PAZARTESI, PERSEMBE)
    assert sonuc.durum == "UYGUN"
    assert f"son geçerli teslim günü 2026-11-12 (Perşembe) {B_YONTEMI}" in sonuc.mesaj
    assert _recete(motor, PAZARTESI, SONRAKI_CUMA)[0].durum == "KESINTI_RISKI"


def test_ikisi_modu_pazartesi_recete(ikisi_motor):
    # A: Sal..Cum -> Cuma; B: Pzt..Per -> Perşembe
    assert _recete(ikisi_motor, PAZARTESI, PERSEMBE)[0].durum == "UYGUN"
    assert _recete(ikisi_motor, PAZARTESI, SONRAKI_CUMA)[0].durum == "UYARI"
    assert _recete(ikisi_motor, PAZARTESI, SONRAKI_PAZARTESI)[0].durum == "KESINTI_RISKI"


@pytest.mark.parametrize("ayar, persembe, cuma", [
    ("ertesi_gun", "UYGUN", "KESINTI_RISKI"),        # yalnız A: son gün Perşembe
    ("ayni_gun_dahil", "KESINTI_RISKI", "KESINTI_RISKI"),  # yalnız B: son gün Çarşamba
    ("ayni_gun", "KESINTI_RISKI", "KESINTI_RISKI"),  # eski ad, ayni_gun_dahil ile aynı
    ("ikisi", "UYARI", "KESINTI_RISKI"),
])
def test_tek_yontem_secilirse_yalnizca_o(sahte_csv, tmp_path, ayar, persembe, cuma):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, gun_sayimi_baslangici=ayar))
    assert _recete(m, CUMA, PERSEMBE)[0].durum == persembe
    assert _recete(m, CUMA, SONRAKI_CUMA)[0].durum == cuma
    if ayar != "ikisi":
        assert "yöntem:" in _recete(m, CUMA, CUMA)[0].mesaj


def test_sayim_ayari_yoksa_varsayilan_ikisi(sahte_csv, tmp_path):
    veri = json.loads(GERCEK_KURAL_YOLU.read_text(encoding="utf-8"))
    del veri["gun_sayimi_baslangici"]
    yol = tmp_path / "kurallar.json"
    yol.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    m = SutKuralMotoru(sahte_csv, yol, tatil_yolu=GERCEK_KURAL_YOLU.parent / "resmi_tatiller.json")
    assert _recete(m, CUMA, PERSEMBE)[0].durum == "UYARI"


def test_tarih_hatasi_teslim_receteden_once(motor):
    sonuc, yanit = _recete(motor, PERSEMBE, CUMA)
    assert sonuc.durum == "KESINTI_RISKI"
    assert sonuc.mesaj.startswith("Tarih hatası")
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("recete, teslim", [(None, None), (CUMA, None), (None, CUMA)])
def test_recete_tarihleri_yoksa_uyari(motor, recete, teslim):
    sonuc, yanit = _recete(motor, recete, teslim)
    assert sonuc.durum == "UYARI"
    assert "kontrol edilemedi" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"


# ------------------------------------------------------------ Resmi tatiller
def test_gercek_tatil_dosyasi_yeni_bicim(motor):
    # 2027 eklendi: 2026 için 14 tam + 3 yarım, 2027 için 13 tam + 3 yarım gün
    assert motor.tatil_yillari == frozenset({2026, 2027})
    assert len([t for t in motor.tatiller if t.year == 2026]) == 14
    assert len([t for t in motor.tatiller if t.year == 2027]) == 13
    assert len(motor.yarim_gunler) == 6
    assert date(2026, 10, 29) in motor.tatiller and date(2026, 10, 28) in motor.yarim_gunler
    # Kaynak notu yıla göre: mesajda yalnız sayım aralığındaki yılın notu görünür
    sonuc, _ = _recete(motor, CUMA, CUMA)
    assert "Tatil listesi kaynağı (2026): doğrulanmadı; Resmi Gazete ilanıyla karşılaştırılacak." in sonuc.mesaj
    assert "(2027)" not in sonuc.mesaj


def test_2027_mayis_19_listede_bir_kez(motor):
    # Kurban Bayramı 4. günü ve Gençlik Bayramı aynı gün: dosyada tek giriş
    ham = json.loads((GERCEK_KURAL_YOLU.parent / "resmi_tatiller.json").read_text(encoding="utf-8"))
    assert ham["tam_gun"].count("2027-05-19") == 1
    assert date(2027, 5, 19) in motor.tatiller


def test_2026_girisleri_degismedi(motor):
    beklenen_tam = {date(2026, 1, 1), date(2026, 3, 20), date(2026, 3, 21), date(2026, 3, 22),
                    date(2026, 4, 23), date(2026, 5, 1), date(2026, 5, 19), date(2026, 5, 27),
                    date(2026, 5, 28), date(2026, 5, 29), date(2026, 5, 30), date(2026, 7, 15),
                    date(2026, 8, 30), date(2026, 10, 29)}
    assert {t for t in motor.tatiller if t.year == 2026} == beklenen_tam
    assert {t for t in motor.yarim_gunler if t.year == 2026} == {
        date(2026, 3, 19), date(2026, 5, 26), date(2026, 10, 28)}


def test_yil_gecisi_28_aralik_2026(motor):
    # Pazartesi reçetesi, B: 28, 29, 30, 31 Ara -> 2026-12-31. Sayım 2026 içinde kalır,
    # bu yüzden mesajda yalnız 2026 kaynağı var. (Eskiden "ikisi" ile 1-4 Ocak teslimi UYARI'ydı.)
    recete = date(2026, 12, 28)
    sonuc, _ = _recete(motor, recete, recete)
    assert sonuc.durum == "UYGUN"
    assert f"son geçerli teslim günü 2026-12-31 (Perşembe) {B_YONTEMI}" in sonuc.mesaj
    assert "Tatil listesi kaynağı (2026)" in sonuc.mesaj and "(2027)" not in sonuc.mesaj
    assert _recete(motor, recete, date(2026, 12, 31))[0].durum == "UYGUN"
    assert _recete(motor, recete, date(2027, 1, 1))[0].durum == "KESINTI_RISKI"
    assert _recete(motor, recete, date(2027, 1, 4))[0].durum == "KESINTI_RISKI"


def test_ikisi_modu_yil_gecisi_28_aralik_2026(ikisi_motor):
    # A: 29, 30, 31 Ara, (1 Oca tatil), 4 Oca -> 2027-01-04;  B: 2026-12-31
    recete = date(2026, 12, 28)
    sonuc, _ = _recete(ikisi_motor, recete, recete)
    assert sonuc.durum == "UYGUN"
    assert "A (reçete günü sayılmadan): 2027-01-04 (Pazartesi)" in sonuc.mesaj
    assert "B (reçete günü dahil): 2026-12-31 (Perşembe)" in sonuc.mesaj
    assert "Tatil listesi kaynağı (2026)" in sonuc.mesaj and "Tatil listesi kaynağı (2027)" in sonuc.mesaj
    assert _recete(ikisi_motor, recete, date(2027, 1, 1))[0].durum == "UYARI"    # A içinde, B geçmiş
    assert _recete(ikisi_motor, recete, date(2027, 1, 4))[0].durum == "UYARI"
    assert _recete(ikisi_motor, recete, date(2027, 1, 5))[0].durum == "KESINTI_RISKI"


@pytest.mark.parametrize("recete", [date(2026, 12, 29), date(2026, 12, 31), date(2027, 1, 5), date(2027, 6, 1)])
def test_2027_artik_uyari_vermez(motor, recete):
    sonuc, _ = _recete(motor, recete, recete)
    assert sonuc.durum == "UYGUN"
    assert "tanımlı değil" not in sonuc.mesaj


def test_ramazan_2027_arife_is_gunu(motor):
    # Reçete 5 Mart 2027 Cuma. 8 Mart arife (iş günü), 9-11 Mart bayram.
    # B: 5, 8, 12, 15 -> 15 Mart Pazartesi. (Eskiden "ikisi": A = 16 Mart da yazılıyordu.)
    recete = date(2027, 3, 5)
    sonuc, _ = _recete(motor, recete, recete)
    assert f"son geçerli teslim günü 2027-03-15 (Pazartesi) {B_YONTEMI}" in sonuc.mesaj
    assert "Yarım gün (arife) 2027-03-08 iş günü sayıldı (doğrulanacak)" in sonuc.mesaj
    assert "Tatil listesi kaynağı (2027): Diyanet dini günler takvimine" in sonuc.mesaj
    assert _recete(motor, recete, date(2027, 3, 15))[0].durum == "UYGUN"
    assert _recete(motor, recete, date(2027, 3, 16))[0].durum == "KESINTI_RISKI"


def test_ramazan_2027_arife_sayilmazsa_atlanir(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, yarim_gun_is_gunu_sayilir=False))
    sonuc, _ = _recete(m, date(2027, 3, 5), date(2027, 3, 5))
    # 8 Mart da tatil: B: 5, 12, 15, 16 -> 16 Mart
    assert f"son geçerli teslim günü 2027-03-16 (Salı) {B_YONTEMI}" in sonuc.mesaj
    assert "Yarım gün (arife) 2027-03-08 tatil sayıldı" in sonuc.mesaj


def test_kurban_2027(motor):
    # Reçete 14 Mayıs 2027 Cuma. 15 Cmt arife (hafta sonu), 16 Paz-19 Çar bayram (19 aynı
    # zamanda Gençlik Bayramı). B: 14, 20, 21, 24 -> 24 Mayıs
    recete = date(2027, 5, 14)
    sonuc, _ = _recete(motor, recete, recete)
    assert f"son geçerli teslim günü 2027-05-24 (Pazartesi) {B_YONTEMI}" in sonuc.mesaj
    assert _recete(motor, recete, date(2027, 5, 24))[0].durum == "UYGUN"
    assert _recete(motor, recete, date(2027, 5, 25))[0].durum == "KESINTI_RISKI"


def test_hafta_sonuna_dusen_tatil_ve_arife_hata_vermez(sahte_csv, tmp_path, motor):
    # Gerçek dosyada: 2027-05-15 arife Cumartesi, 2027-05-01 Cumartesi, 2027-05-16 Pazar
    assert date(2027, 5, 15).weekday() == 5 and date(2027, 5, 15) in motor.yarim_gunler
    assert date(2027, 5, 1).weekday() == 5 and date(2027, 5, 16).weekday() == 6
    icerik = {"kapsanan_yillar": [2027], "tam_gun": ["2027-05-01", "2027-05-16"],
              "yarim_gun": ["2027-05-15"]}
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, icerik))
    # Hafta sonu tatilleri iş günü hesabını değiştirmez: 30 Nisan Cuma -> B: 30, 3, 4, 5 Mayıs
    sonuc, _ = _recete(m, date(2027, 4, 30), date(2027, 4, 30))
    assert f"son geçerli teslim günü 2027-05-05 (Çarşamba) {B_YONTEMI}" in sonuc.mesaj


# 28 Aralık 2027 artık listede değil: B ile 28-31 Aralık içinde biter, 2028'e taşmaz
# (eskiden "ikisi" modunda A yöntemi 3 Ocak 2028'e taşıyordu). Yerine 29 Aralık kullanıldı.
@pytest.mark.parametrize("recete", [date(2027, 12, 29), date(2027, 12, 31), date(2028, 1, 3)])
def test_2028e_tasan_recete_uyari(motor, recete):
    # tahlil_tarihi reçeteyle aynı gün: varsayılan 2026-09-15 tahlili 2027 sonunda süresi
    # dolduğu için genel sonucu KESINTI_RISKI yapardı.
    sonuc, yanit = _recete(motor, recete, recete, tahlil_tarihi=recete)
    assert sonuc.durum == "UYARI"
    assert "Tatil listesi bu yıl için tanımlı değil (2028)" in sonuc.mesaj
    assert yanit.genel_durum == "UYARI"


def test_tek_metin_kaynak_notu_eski_bicim(sahte_csv, tmp_path):
    icerik = {"kapsanan_yillar": [2026], "tam_gun": [], "kaynak": "elle girildi"}
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, icerik))
    assert "Tatil listesi: elle girildi." in _recete(m, CUMA, CUMA)[0].mesaj


def test_ramazan_bayrami_atlanir_arife_is_gunu(motor):
    # Reçete 18 Mart Çarşamba. 19 Mart arife (yarım gün) iş günü sayılır; 20-22 Mart bayram.
    # B: 18, 19, 23, 24 -> 24 Mart Salı. (Eskiden "ikisi": 25 Mart teslimi UYARI'ydı.)
    recete = date(2026, 3, 18)
    sonuc, _ = _recete(motor, recete, recete)
    assert f"son geçerli teslim günü 2026-03-24 (Salı) {B_YONTEMI}" in sonuc.mesaj
    assert "Yarım gün (arife) 2026-03-19 iş günü sayıldı (doğrulanacak)" in sonuc.mesaj
    assert _recete(motor, recete, date(2026, 3, 24))[0].durum == "UYGUN"
    assert _recete(motor, recete, date(2026, 3, 25))[0].durum == "KESINTI_RISKI"


def test_ikisi_modu_bayramlar_iki_yontemde_atlanir(ikisi_motor):
    # Ramazan 2026: A 25 Mart, B 24 Mart; Kurban 2026: A 3 Haziran, B 2 Haziran
    sonuc, _ = _recete(ikisi_motor, date(2026, 3, 18), date(2026, 3, 18))
    assert "A (reçete günü sayılmadan): 2026-03-25 (Çarşamba)" in sonuc.mesaj
    assert "B (reçete günü dahil): 2026-03-24 (Salı)" in sonuc.mesaj
    assert _recete(ikisi_motor, date(2026, 3, 18), date(2026, 3, 25))[0].durum == "UYARI"
    sonuc, _ = _recete(ikisi_motor, date(2026, 5, 25), date(2026, 5, 25))
    assert "2026-06-03 (Çarşamba)" in sonuc.mesaj and "2026-06-02 (Salı)" in sonuc.mesaj


def test_kurban_bayrami_atlanir(motor):
    # Reçete 25 Mayıs Pazartesi; 26 arife, 27-30 bayram, 31 Pazar. B: 25, 26, 1, 2 -> 2 Haziran
    sonuc, _ = _recete(motor, date(2026, 5, 25), date(2026, 5, 25))
    assert f"son geçerli teslim günü 2026-06-02 (Salı) {B_YONTEMI}" in sonuc.mesaj


def test_yarim_gun_is_gunu_sayilmazsa_tatil(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, yarim_gun_is_gunu_sayilir=False))
    sonuc, _ = _recete(m, date(2026, 3, 18), date(2026, 3, 18))
    # 19 Mart da tatil: B: 18, 23, 24, 25 -> 25 Mart
    assert f"son geçerli teslim günü 2026-03-25 (Çarşamba) {B_YONTEMI}" in sonuc.mesaj
    assert "Yarım gün (arife) 2026-03-19 tatil sayıldı" in sonuc.mesaj


def test_kapsanan_yil_icinde_kalan_aralik_recete_uyari_vermez(motor):
    # 22 Aralık 2027 Çarşamba: A ve B 2027 içinde biter (Eskiden 2026-12-22 ile 2027
    # kapsanmazken sınanıyordu; 2027 eklendiği için sınır bir yıl ileri alındı.)
    assert _recete(motor, date(2027, 12, 22), date(2027, 12, 22))[0].durum == "UYGUN"


def test_eski_duz_liste_bicimi_okunur(sahte_csv, tmp_path):
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, ["2026-11-10"]))
    assert m.tatiller == frozenset({SALI}) and m.tatil_yillari == frozenset({2026})
    # Salı tatil: B = Cuma 6, Pzt 9, Çar 11, Per 12 -> Perşembe (tatil olmasa Çarşamba olurdu)
    sonuc = _recete(m, CUMA, PERSEMBE)[0]
    assert sonuc.durum == "UYGUN" and f"2026-11-12 (Perşembe) {B_YONTEMI}" in sonuc.mesaj
    assert _recete(m, CUMA, SONRAKI_CUMA)[0].durum == "KESINTI_RISKI"


@pytest.mark.parametrize("icerik", [[], None])
def test_bos_eski_liste_ya_da_dosya_yoksa_hicbir_yil_kapsanmaz(sahte_csv, tmp_path, icerik):
    yol = _tatil_dosyasi(tmp_path, icerik) if icerik is not None else tmp_path / "yok.json"
    m = SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=yol)
    assert m.tatiller == frozenset() and m.tatil_yillari == frozenset()
    sonuc = _recete(m, CUMA, CUMA)[0]
    assert sonuc.durum == "UYARI" and "Tatil listesi bu yıl için tanımlı değil (2026)" in sonuc.mesaj


@pytest.mark.parametrize("icerik", [
    {"tatiller": []}, ["29-10-2026"], "2026-10-29", {"tam_gun": []},
    {"kapsanan_yillar": []}, {"kapsanan_yillar": ["2026"]}, {"kapsanan_yillar": [True]},
    {"kapsanan_yillar": [2026], "tam_gun": "2026-01-01"},
    {"kapsanan_yillar": [2026], "tam_gun": ["2027-01-01"]},
    {"kapsanan_yillar": [2026], "tam_gun": ["2026-01-01"], "yarim_gun": ["2026-01-01"]},
    {"kapsanan_yillar": [2026], "yarim_gun": ["2026-02-30"]},
    {"kapsanan_yillar": [2026], "kaynak": ["liste"]},
    {"kapsanan_yillar": [2026], "kaynak": {"2026": 5}},
])
def test_tatil_dosyasi_bozuksa_hata(sahte_csv, tmp_path, icerik):
    with pytest.raises(ValueError):
        SutKuralMotoru(sahte_csv, GERCEK_KURAL_YOLU, tatil_yolu=_tatil_dosyasi(tmp_path, icerik))


@pytest.mark.parametrize("degisiklik", [
    {"recete_gecerlilik_is_gunu": 0}, {"recete_gecerlilik_is_gunu": "4"},
    {"recete_gecerlilik_is_gunu": True}, {"recete_gecerlilik_is_gunu": None},
    {"gun_sayimi_baslangici": "bilinmiyor"},
    {"yarim_gun_is_gunu_sayilir": None}, {"yarim_gun_is_gunu_sayilir": "evet"},
])
def test_recete_kurali_tanimsizsa_uyari(sahte_csv, tmp_path, degisiklik):
    m = SutKuralMotoru(sahte_csv, _kural_dosyasi(tmp_path, **degisiklik))
    sonuc, _ = _recete(m, CUMA, PERSEMBE)
    assert sonuc.durum == "UYARI" and "tanımlı değil veya geçersiz" in sonuc.mesaj


def test_recete_kurali_tanimsiz_ilacta_da_calisir(motor):
    yanit = motor.analiz_et(metformin_girdi(ilac_adi="Parol 500 mg", recete_tarihi=CUMA,
                                            teslim_tarihi=SONRAKI_CUMA))
    assert tek_kural(yanit, "RECETE_GECERLILIK").durum == "KESINTI_RISKI"


# ------------------------------------------------------------ Doz şeması
@pytest.mark.parametrize(
    "sema, ilac, beklenen",
    [
        ("3*1", "Metformin 850 mg", 3), ("3x1", "x", 3), ("3 x 1", "x", 3), ("3X1", "x", 3),
        ("3×1", "x", 3), (" 2 * 1 ", "x", 2), ("2*0,5", "x", 1), ("2*0.5", "x", 1), ("1*2", "x", 2),
        ("2*1000 mg", "Metformin 1000 mg film tablet", 2),
        ("2*500 mg", "Metformin 1000 mg", 1),
        ("3*850mg", "Glifor 850 mg", 3),
        ("1*20 MG", "Atorvastatin 20mg", 1),
        ("2*1000 mg", "Metformin 1000 mg / 1000 mg", 2),   # aynı mg tekrar: tek güç
    ],
)
def test_doz_semasi_cevrilir(sema, ilac, beklenen):
    assert doz_semasindan_gunluk_tablet(sema, ilac) == pytest.approx(beklenen)


@pytest.mark.parametrize(
    "sema, ilac",
    [
        (None, "x"), ("", "x"), ("günde 3 kez", "x"), ("3*", "x"), ("*1", "x"), ("1*2*3", "x"),
        ("0*1", "x"), ("3*0", "x"), ("3/1", "x"),
        ("2*1000 mg", "Metformin"),                                   # ilaç adında mg yok
        ("2*1000 mg", "Janumet 50 mg/1000 mg"),                       # birden fazla farklı güç
        ("2*1000 mg", None),
    ],
)
def test_doz_semasi_cevrilemez(sema, ilac):
    assert doz_semasindan_gunluk_tablet(sema, ilac) is None


def test_doz_semasi_kurali_uygun(motor):
    yanit = motor.analiz_et(metformin_girdi(doz_semasi="2*1", gunluk_doz=2))
    sonuc = tek_kural(yanit, "DOZ_SEMASI")
    assert sonuc.durum == "UYGUN" and "günde 2 tablet" in sonuc.mesaj and "Varsayım" in sonuc.mesaj


def test_doz_semasi_cevrilemezse_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="sabah akşam")), "DOZ_SEMASI")
    assert sonuc.durum == "UYARI" and "çevrilemedi" in sonuc.mesaj


def test_doz_semasi_gunluk_dozla_tutarsizsa_uyari(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(doz_semasi="3*1", gunluk_doz=2)), "DOZ_SEMASI")
    assert sonuc.durum == "UYARI" and "günde 3 tablet" in sonuc.mesaj and "2 yazıyor" in sonuc.mesaj


def test_doz_semasi_yoksa_kural_yok_gunluk_doz_eskisi_gibi(motor):
    yanit = motor.analiz_et(metformin_girdi(gunluk_doz=2))
    assert kurallar(yanit, "DOZ_SEMASI") == [] and kurallar(yanit, "RAPOR_DOZ") == []
    assert yanit.genel_durum == "UYGUN"


# ------------------------------------------------------- Rapor kuralları
@pytest.mark.parametrize(
    "degisiklik, beklenen",
    [
        ({"doz_semasi": "3*1", "gunluk_doz": None}, "KESINTI_RISKI"),   # 3 > 2
        ({"doz_semasi": "2*1"}, "UYGUN"),                                # sınır: eşit
        ({"doz_semasi": "1*1", "gunluk_doz": None}, "UYGUN"),
        ({"doz_semasi": None, "gunluk_doz": 3}, "KESINTI_RISKI"),       # gunluk_doz yedek
        ({"doz_semasi": None, "gunluk_doz": 2}, "UYGUN"),
        ({"doz_semasi": "2*1700 mg", "gunluk_doz": None, "ilac_adi": "Metformin 850 mg"}, "KESINTI_RISKI"),
    ],
)
def test_rapor_dozu(motor, degisiklik, beklenen):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, **degisiklik))
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == beklenen
    if beklenen == "KESINTI_RISKI":
        assert "rapora göre olmayan doz" in sonuc.mesaj


@pytest.mark.parametrize(
    "deger, ilac, beklenen",
    [
        ("2", "x", 2), ("1,5", "x", 1.5), (" 1.5 ", "x", 1.5),          # düz sayı = tablet
        ("3*1", "x", 3), ("2 x 0,5", "x", 1),                            # doz şeması biçimi
        ("2*1000 mg", "Metformin 1000 mg", 2), ("1*500 mg", "Metformin 1000 mg", 0.5),
    ],
)
def test_gunluk_tablete_cevir(deger, ilac, beklenen):
    assert gunluk_tablete_cevir(deger, ilac) == pytest.approx(beklenen)


@pytest.mark.parametrize("deger, ilac", [(None, "x"), ("0", "x"), ("abc", "x"), ("2*1000 mg", "Metformin"), ("3*", "x")])
def test_gunluk_tablete_cevrilemez(deger, ilac):
    assert gunluk_tablete_cevir(deger, ilac) is None


@pytest.mark.parametrize(
    "rapor_doz, beklenen",
    [
        ("3*1", "UYGUN"),                 # reçete 2 tablet (gunluk_doz=2) <= rapor 3
        ("1*1", "KESINTI_RISKI"),         # 2 > 1
        ("2*850 mg", "UYGUN"),            # Metformin 850 mg: 2 tablet = 2 tablet (sınır)
        ("1*850 mg", "KESINTI_RISKI"),    # 1 tablet < 2
        ("2", "UYGUN"), ("1,5", "KESINTI_RISKI"),
    ],
)
def test_rapor_dozu_sema_bicimleri(motor, rapor_doz, beklenen):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(rapor_gunluk_doz=rapor_doz)), "RAPOR_DOZ")
    assert sonuc.durum == beklenen


def test_rapor_dozu_sema_cevrisi_mesajda(motor):
    sonuc = tek_kural(motor.analiz_et(metformin_girdi(rapor_gunluk_doz="1*850 mg")), "RAPOR_DOZ")
    assert "'1*850 mg' = 1 tablet" in sonuc.mesaj


@pytest.mark.parametrize("rapor_doz", ["sabah 1", "2*1000 mg", "1*2*3"])
def test_rapor_dozu_cevrilemezse_uyari(motor, rapor_doz):
    # "2*1000 mg": ilaç adında 1000 mg değil 850 mg var -> 2*1000/850 çevrilir; bu yüzden
    # mg'siz bir ilaç adıyla deneniyor.
    yanit = motor.analiz_et(metformin_girdi(ilac_adi="Metformin film tablet", rapor_gunluk_doz=rapor_doz))
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == "UYARI" and "çevrilemedi" in sonuc.mesaj


def test_rapor_dozu_recete_dozu_bilinmiyorsa_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, gunluk_doz=None))
    assert tek_kural(yanit, "RAPOR_DOZ").durum == "UYARI"


def test_rapor_dozu_sema_cevrilemezse_gunluk_doza_duser(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_gunluk_doz=2, doz_semasi="?", gunluk_doz=2))
    assert tek_kural(yanit, "DOZ_SEMASI").durum == "UYARI"
    sonuc = tek_kural(yanit, "RAPOR_DOZ")
    assert sonuc.durum == "UYGUN" and "günlük doz alanı" in sonuc.mesaj


@pytest.mark.parametrize(
    "bas, bit, beklenen",
    [
        (date(2026, 1, 1), date(2026, 12, 31), "UYGUN"),
        (PAZAR, date(2026, 12, 31), "UYGUN"),           # başlangıç = reçete günü (dahil)
        (date(2026, 1, 1), PAZAR, "UYGUN"),             # bitiş = reçete günü (dahil)
        (PAZARTESI, date(2026, 12, 31), "KESINTI_RISKI"),  # rapor reçeteden sonra başlıyor
        (date(2026, 1, 1), CUMARTESI, "KESINTI_RISKI"),    # rapor reçeteden önce bitmiş
    ],
)
def test_rapor_suresi(motor, bas, bit, beklenen):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=bas, rapor_bitis_tarihi=bit))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == beklenen


@pytest.mark.parametrize("bas, bit", [(date(2026, 1, 1), None), (None, date(2026, 12, 31))])
def test_rapor_suresi_tek_tarih_uyari(motor, bas, bit):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=bas, rapor_bitis_tarihi=bit))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == "UYARI"


def test_rapor_suresi_recete_tarihi_yoksa_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(recete_tarihi=None, rapor_baslangic_tarihi=date(2026, 1, 1),
                                            rapor_bitis_tarihi=date(2026, 12, 31)))
    assert tek_kural(yanit, "RAPOR_SURESI").durum == "UYARI"


def test_rapor_suresi_ters_tarih_hatasi(motor):
    yanit = motor.analiz_et(metformin_girdi(rapor_baslangic_tarihi=date(2026, 12, 31),
                                            rapor_bitis_tarihi=date(2026, 1, 1)))
    sonuc = tek_kural(yanit, "RAPOR_SURESI")
    assert sonuc.durum == "KESINTI_RISKI" and sonuc.mesaj.startswith("Tarih hatası")


def test_rapor_tarihi_yoksa_kural_yok(motor):
    assert kurallar(motor.analiz_et(metformin_girdi()), "RAPOR_SURESI") == []


@pytest.mark.parametrize("rapor_var, beklenen", [(True, "UYGUN"), (False, "KESINTI_RISKI"), (None, "UYARI")])
def test_statin_rapor_gerekli(motor, rapor_var, beklenen):
    yanit = motor.analiz_et(statin_girdi(rapor_var=rapor_var))
    sonuc = tek_kural(yanit, "RAPOR_GEREKLI")
    assert sonuc.durum == beklenen
    assert ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == beklenen


def test_rapor_gerekli_olmayan_grupta_kural_yok(motor):
    assert kurallar(motor.analiz_et(metformin_girdi(rapor_var=False)), "RAPOR_GEREKLI") == []


# ------------------------------------------------------------------ LDL
@pytest.mark.parametrize("metin", ["LDL 160 mg/dL", "LDL-K: 45", "LDL kolesterol 300"])
def test_statin_ldl_varsa_uygun_esik_yok(motor, metin):
    sonuc = tek_kural(motor.analiz_et(statin_girdi(rapor_metni=metin)), "LAB_LDL")
    assert sonuc.durum == "UYGUN" and "eşik uygulanmıyor" in sonuc.mesaj


def test_statin_raporda_ldl_yoksa_kesinti(motor):
    yanit = motor.analiz_et(statin_girdi(rapor_metni="Hiperlipidemi. ALT 31 U/L."))
    sonuc = tek_kural(yanit, "LAB_LDL")
    assert sonuc.durum == "KESINTI_RISKI" and ECZACI_BEYANI in sonuc.mesaj
    assert yanit.genel_durum == "KESINTI_RISKI"


@pytest.mark.parametrize("metin", [None, "", "   "])
def test_statin_rapor_metni_yoksa_uyari(motor, metin):
    sonuc = tek_kural(motor.analiz_et(statin_girdi(rapor_metni=metin)), "LAB_LDL")
    assert sonuc.durum == "UYARI"


def test_statin_ldl_gecerlilik_kurali_yok(motor):
    # JSON'a validity eklenmedi: LDL için tahlil geçerlilik kuralı üretilmez
    assert kurallar(motor.analiz_et(statin_girdi()), "LAB_LDL_GECERLILIK") == []


# ------------------------------------------------------ Uçtan uca senaryo
def test_tum_yeni_alanlarla_uygun_statin(motor):
    yanit = motor.analiz_et(statin_girdi(
        # Teslim Çarşamba: iki sayım yöntemine göre de süre içinde (Perşembe artık UYARI olurdu)
        recete_tarihi=CUMA, teslim_tarihi=CARSAMBA, doz_semasi="1*20 mg", gunluk_doz=None,
        rapor_baslangic_tarihi=date(2026, 6, 1), rapor_bitis_tarihi=date(2027, 5, 31),
        rapor_gunluk_doz=1,
    ))
    durumlar = {s.kural_kodu: s.durum for s in yanit.kural_sonuclari}
    assert durumlar == {
        "ICD_GECERLILIK": "UYGUN", "RECETE_GECERLILIK": "UYGUN", "RAPOR_SURESI": "UYGUN",
        "DOZ_SEMASI": "UYGUN", "RAPOR_DOZ": "UYGUN", "ILAC_TANI_UYUMU": "UYGUN",
        "RAPOR_GEREKLI": "UYGUN", "LAB_LDL": "UYGUN",
        # Beklenti değişti: yeni LDL_ESIK kuralı (yüksek risk yolu, statin_girdi'de risk var)
        "LDL_ESIK": "UYGUN",
    }
    assert yanit.genel_durum == "UYGUN"
    assert yanit.cikarilan_klinik_degerler["LDL"] == 160

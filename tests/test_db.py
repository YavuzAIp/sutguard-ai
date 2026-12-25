"""
Veritabanı entegrasyonu testleri — PostgreSQL GEREKTİRMEZ, SQLite bellek içi kullanılır.

SQLite ile PostgreSQL arasındaki, bu testlerin kapsamadığı farklar:
  - SERIAL yerine SQLAlchemy Integer autoincrement kullanılır (SQLite'ta ROWID).
  - BOOLEAN SQLite'ta 0/1 olarak saklanır; sorgular true() ile yazıldığı için iki tarafta da çalışır.
  - SQLite VARCHAR(n) uzunluğunu UYGULAMAZ; PostgreSQL uzun değeri reddeder.
  - SQLite yabancı anahtarları varsayılan olarak denetlemez (PRAGMA foreign_keys kapalı).
  - DATE SQLite'ta metin olarak saklanır.
  - CHECK kısıtı ikisinde de uygulanır (aşağıda test edilir).
"""
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

import db_init
import main
import seed_sentetik
from db import (
    Base,
    HastaDeposu,
    MedicalReport,
    Patient,
    Prescription,
    depo_ortamdan,
    tablolari_olustur,
    veritabani_motoru,
)
from rule_engine import GecmisKaynagiHatasi
from schemas import GecmisIlac, ReceteGirdi
from tests.test_rule_engine import adalimumab_girdi, kurallar, metformin_girdi, tek_kural

PROJE = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ Fixture'lar
@pytest.fixture
def engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    with e.begin() as b:
        b.execute(Patient.__table__.insert(), [
            {"patient_id": 1, "patient_code": "HASTA-0001", "tc_no_masked": "00000000001", "is_synthetic": True},
            {"patient_id": 2, "patient_code": "HASTA-0002", "tc_no_masked": "00000000002", "is_synthetic": True},
            {"patient_id": 3, "patient_code": "HASTA-0099", "tc_no_masked": "00000000099", "is_synthetic": False},
        ])
        b.execute(Prescription.__table__.insert(), [
            {"patient_id": 1, "ilac_adi": "Metformin 1000 mg tablet", "prescription_days": 60},
            {"patient_id": 1, "ilac_adi": "Metformin 1000 mg tablet", "prescription_days": 60},
            {"patient_id": 1, "ilac_adi": "Atorvastatin 20 mg tablet", "prescription_days": 30},
            {"patient_id": 1, "ilac_adi": "Metotreksat 2,5 mg tablet", "prescription_days": None},
            # is_synthetic=false hastanın kaydı asla döndürülmemeli
            {"patient_id": 3, "ilac_adi": "Metformin 1000 mg tablet", "prescription_days": 365},
        ])
    yield e
    e.dispose()


@pytest.fixture
def depo(engine):
    return HastaDeposu(engine)


@pytest.fixture
def db_client(motor, depo):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    main.app.dependency_overrides[main.get_hasta_deposu] = lambda: depo
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def dbsiz_client(motor):
    main.app.dependency_overrides[main.get_motor] = lambda: motor
    with TestClient(main.app) as c:  # get_hasta_deposu override edilmez: DATABASE_URL yok
        yield c
    main.app.dependency_overrides.clear()


HASTA_0001_GECMISI = [
    GecmisIlac(ilac_adi="Atorvastatin 20 mg tablet", kullanim_gun=30),
    GecmisIlac(ilac_adi="Metformin 1000 mg tablet", kullanim_gun=120),
    GecmisIlac(ilac_adi="Metotreksat 2,5 mg tablet", kullanim_gun=0),
]


# ------------------------------------------------------------------ Repository
def test_depo_ilac_gecmisini_ilac_adina_gore_toplar(depo):
    assert depo.ilac_gecmisi("HASTA-0001") == HASTA_0001_GECMISI


def test_depo_hasta_kodu_harf_duyarsiz(depo):
    assert depo.ilac_gecmisi("  hasta-0001 ") == HASTA_0001_GECMISI


def test_depo_kaydi_olmayan_sentetik_hasta_bos_liste(depo):
    assert depo.ilac_gecmisi("HASTA-0002") == []


@pytest.mark.parametrize("kod", ["HASTA-0099", "HASTA-1234"])
def test_depo_sentetik_olmayan_veya_bilinmeyen_none(depo, kod):
    assert depo.ilac_gecmisi(kod) is None


def test_depo_veritabani_hatasini_sarmalar(engine, depo):
    with engine.begin() as b:
        b.execute(text("DROP TABLE prescriptions"))
    with pytest.raises(GecmisKaynagiHatasi) as hata:
        depo.ilac_gecmisi("HASTA-0001")
    assert "HASTA-0001" not in str(hata.value)  # ayrıntı/parametre sızdırılmaz


# ------------------------------------------------------- Kural motoru entegrasyonu
def test_hasta_kodu_ile_gecmis_doldurulur(onceki_ilacli_motor, depo):
    # DEĞİŞİKLİK GEREKÇESİ (sürüm 2026.2): gerçek sut_rules.json'da GRUP_B önceki ilaç şartı
    # kapatıldı (SUT 4.2.1.C-1: DMARD aranır). Bu test geçmişin veritabanından doldurulup
    # ONCEKI_ILAC'a ulaştığını sınadığı için şartı açık kopya kural dosyasıyla çalışır
    # (eski yer tutucu: GRUP_A_DIABET, 90 gün); beklentiler aynı.
    motor = onceki_ilacli_motor
    yanit = motor.analiz_et(adalimumab_girdi(hasta_kodu="HASTA-0001"), gecmis_kaynagi=depo.ilac_gecmisi)

    hasta = tek_kural(yanit, "HASTA_GECMIS")
    assert hasta.durum == "UYGUN"
    assert "3 ilaç kaydı" in hasta.mesaj
    assert tek_kural(yanit, "ONCEKI_ILAC").durum == "UYGUN"
    assert "120 gün" in tek_kural(yanit, "ONCEKI_ILAC").mesaj


def test_elle_gecmis_ilaclar_onceliklidir(onceki_ilacli_motor):
    # DEĞİŞİKLİK GEREKÇESİ: yukarıdakiyle aynı (önceki ilaç şartı açık kopya kural dosyası).
    motor = onceki_ilacli_motor
    cagrilar = []

    def kaynak(kod):
        cagrilar.append(kod)
        return HASTA_0001_GECMISI

    yanit = motor.analiz_et(
        adalimumab_girdi(hasta_kodu="HASTA-0001",
                         gecmis_ilaclar=[{"ilac_adi": "Metformin 1000 mg", "kullanim_gun": 30}]),
        gecmis_kaynagi=kaynak,
    )
    assert cagrilar == []  # veritabanına hiç gidilmedi
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYGUN"
    assert "istekten alındı" in tek_kural(yanit, "HASTA_GECMIS").mesaj
    # Elle gelen 30 gün kullanıldı (DB'deki 120 değil)
    assert tek_kural(yanit, "ONCEKI_ILAC").durum == "KESINTI_RISKI"


@pytest.mark.parametrize("kod", ["HASTA-1234", "HASTA-0099"])
def test_bilinmeyen_veya_sentetik_olmayan_hasta_uyari(motor, depo, kod):
    yanit = motor.analiz_et(metformin_girdi(hasta_kodu=kod), gecmis_kaynagi=depo.ilac_gecmisi)

    hasta = tek_kural(yanit, "HASTA_GECMIS")
    assert hasta.durum == "UYARI"
    assert "Hasta kodu veritabanında bulunamadı" in hasta.mesaj
    assert yanit.genel_durum == "UYARI"  # diğer tüm kurallar UYGUN


def test_veritabani_hatasi_uyari_uretir(motor):
    def bozuk_kaynak(kod):
        raise GecmisKaynagiHatasi("bağlantı yok")

    yanit = motor.analiz_et(metformin_girdi(hasta_kodu="HASTA-0001"), gecmis_kaynagi=bozuk_kaynak)
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYARI"
    assert "alınamadı" in tek_kural(yanit, "HASTA_GECMIS").mesaj


def test_veritabani_yokken_hasta_kodu_uyari(motor):
    yanit = motor.analiz_et(metformin_girdi(hasta_kodu="HASTA-0001"))
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYARI"
    assert "yapılandırılmadığı" in tek_kural(yanit, "HASTA_GECMIS").mesaj


def test_hasta_kodu_yokken_eski_davranis_aynen(motor, depo):
    girdi = metformin_girdi()
    eski = motor.analiz_et(girdi)
    yeni = motor.analiz_et(girdi, gecmis_kaynagi=depo.ilac_gecmisi)
    assert yeni.model_dump() == eski.model_dump()
    assert kurallar(yeni, "HASTA_GECMIS") == []


def test_tanimsiz_ilacta_da_hasta_kurali_gorunur(motor, depo):
    yanit = motor.analiz_et(
        metformin_girdi(ilac_adi="Parol 500 mg", hasta_kodu="HASTA-1234"),
        gecmis_kaynagi=depo.ilac_gecmisi,
    )
    assert tek_kural(yanit, "HASTA_GECMIS").durum == "UYARI"
    assert tek_kural(yanit, "ILAC_TANIMSIZ").durum == "UYARI"


@pytest.mark.parametrize("kod", ["12345678901", "Ahmet Yılmaz", "HASTA0001", "", "HASTA-"])
def test_hasta_kodu_takma_kod_bicimi_zorunlu(kod):
    with pytest.raises(ValueError):
        metformin_girdi(hasta_kodu=kod)


# ------------------------------------------------------------------------ API
# DEĞİŞİKLİK GEREKÇESİ: Eski GET /api/v1/hasta/{kod}/gecmis kaldırıldı; hasta kodu URL'de
# taşındığı için sunucu erişim günlüğüne (istek satırı) düşüyordu. Aşağıdaki testler aynı
# beklentileri (durum kodu ve yanıt gövdesi) yeni POST /api/v1/hasta/gecmis üzerinden sınar.
HASTA_GECMIS_URL = "/api/v1/hasta/gecmis"


def hasta_gecmis(c, kod):
    return c.post(HASTA_GECMIS_URL, json={"hasta_kodu": kod}, headers={"X-Requested-With": "test"})


def test_api_hasta_gecmisi(db_client):
    yanit = hasta_gecmis(db_client, "hasta-0001")
    assert yanit.status_code == 200
    assert yanit.json() == {
        "hasta_kodu": "HASTA-0001",
        "gecmis_ilaclar": [g.model_dump() for g in HASTA_0001_GECMISI],
    }


@pytest.mark.parametrize("kod", ["HASTA-0099", "HASTA-1234"])
def test_api_sentetik_olmayan_ve_bilinmeyen_404(db_client, kod):
    yanit = hasta_gecmis(db_client, kod)
    assert yanit.status_code == 404
    # İki durum ayırt edilemez: gerçek-hasta kaydının varlığı da sızdırılmaz
    assert yanit.json() == {"detail": "Sentetik hasta kaydı bulunamadı."}


def test_api_hasta_kodu_bicimi_422(db_client):
    yanit = hasta_gecmis(db_client, "12345678901")
    assert yanit.status_code == 422
    # Yeni: 422 yanıtı girilen değeri geri yazmaz (TC benzeri değer yanıtta görünmez)
    assert "12345678901" not in yanit.text


def test_api_eski_get_yolu_kaldirildi(db_client):
    # Hasta kodu artık hiçbir yolda URL'de taşınmaz
    assert db_client.get("/api/v1/hasta/HASTA-0001/gecmis").status_code in (404, 405)


def test_api_veritabani_yokken_503(dbsiz_client):
    yanit = hasta_gecmis(dbsiz_client, "HASTA-0001")
    assert yanit.status_code == 503
    assert "DATABASE_URL" in yanit.json()["detail"]


def test_api_veritabani_hatasi_503(db_client, engine):
    with engine.begin() as b:
        b.execute(text("DROP TABLE prescriptions"))
    yanit = hasta_gecmis(db_client, "HASTA-0001")
    assert yanit.status_code == 503
    assert yanit.json() == {"detail": "Veritabanına ulaşılamadı."}


def test_api_analiz_hasta_kodu_ile(db_client):
    istek = {"ilac_adi": "Adalimumab 40 mg", "icd_kodu": "M06.9", "hekim_brans": "Romatoloji",
             "rapor_metni": "CRP 18 mg/L", "tahlil_tarihi": "2026-10-01",
             "gunluk_doz": 1, "recete_gun_sayisi": 30, "hasta_kodu": "HASTA-0001",
             # RECETE_GECERLILIK tarihsiz istekte UYARI üretir; genel UYGUN için tarihler gerekli
             "recete_tarihi": "2026-11-06", "teslim_tarihi": "2026-11-09"}
    govde = db_client.post("/api/v1/recete-analiz", json=istek).json()
    durumlar = {k["kural_kodu"]: k["durum"] for k in govde["kural_sonuclari"]}
    assert durumlar["HASTA_GECMIS"] == "UYGUN"
    # DEĞİŞİKLİK GEREKÇESİ (sürüm 2026.2): GRUP_B önceki ilaç şartı gerçek kural dosyasında
    # kapatıldı (SUT 4.2.1.C-1), bu yüzden ONCEKI_ILAC kartı artık üretilmez (eskiden UYGUN'du).
    assert "ONCEKI_ILAC" not in durumlar
    assert govde["genel_durum"] == "UYGUN"


def test_api_database_url_yokken_eski_davranis(dbsiz_client):
    istek = {"ilac_adi": "Metformin 850 mg", "icd_kodu": "E11.6", "hekim_brans": "Dahiliye",
             "rapor_metni": "HbA1c 8,2", "tahlil_tarihi": "2026-09-15",
             "gunluk_doz": 2, "recete_gun_sayisi": 90,
             "recete_tarihi": "2026-11-06", "teslim_tarihi": "2026-11-09"}
    govde = dbsiz_client.post("/api/v1/recete-analiz", json=istek).json()
    assert govde["genel_durum"] == "UYGUN"
    assert all(k["kural_kodu"] != "HASTA_GECMIS" for k in govde["kural_sonuclari"])
    assert main.get_hasta_deposu() is None


def test_get_hasta_deposu_ortamdan(monkeypatch):
    assert depo_ortamdan() is None
    monkeypatch.setenv("DATABASE_URL", "  ")
    assert depo_ortamdan() is None
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    main.get_hasta_deposu.cache_clear()
    depo = main.get_hasta_deposu()
    assert isinstance(depo, HastaDeposu)
    depo._engine.dispose()


@pytest.mark.parametrize("onek", ["postgres://", "postgresql://"])
def test_postgres_url_psycopg2_surucusune_yonlenir(onek):
    # Bağlantı açılmaz; yalnızca sürücü seçimi doğrulanır. SQLAlchemy 2.1 'postgresql://'
    # için psycopg (v3) arar; requirements.txt psycopg2 kurduğu için açıkça psycopg2 seçilmeli.
    e = veritabani_motoru(onek + "kullanici@localhost:5432/sutguard")
    assert e.dialect.name == "postgresql"
    assert e.url.drivername == "postgresql+psycopg2"
    assert e.hide_parameters is True


def test_acik_surucu_belirtilmisse_korunur():
    e = veritabani_motoru("postgresql+psycopg2://kullanici@localhost/sutguard")
    assert e.url.drivername == "postgresql+psycopg2"


# ------------------------------------------------------------ Şema ve db_init
def test_tablolar_drugs_icd_yok(engine):
    # Hasta tabloları + iki anonim istatistik sayacı (tests/test_istatistik.py). drugs/icd10_codes yok.
    # Beklenti değişti: kimlik doğrulama için pharmacies, users, auth_sessions, audit_log eklendi
    # (tests/test_auth.py). Medula bilgisi için tablo yok.
    # Beklenti değişti: EK-4/A ilaç ana tablosu (ek4a_ilac, ek4a_surum) eklendi (tests/test_ek4a.py).
    # Bu bir başvuru listesidir; hasta/reçete tablolarıyla FK bağı yoktur, eski "drugs" tablosu
    # (prescriptions.barcode -> drugs FK) geri gelmedi.
    tablolar = set(inspect(engine).get_table_names())
    assert tablolar == {
        "patients", "medical_reports", "prescriptions", "stats_daily_outcomes", "stats_daily_rules",
        "pharmacies", "users", "auth_sessions", "audit_log", "ek4a_ilac", "ek4a_surum",
    }
    assert "drugs" not in tablolar and "icd10_codes" not in tablolar


def test_tc_check_kisiti_gercek_tc_bicimini_reddeder(engine):
    with pytest.raises(IntegrityError):
        with engine.begin() as b:
            b.execute(Patient.__table__.insert(),
                      {"patient_code": "HASTA-0500", "tc_no_masked": "12345678901"})


def test_is_synthetic_varsayilani_true(engine):
    with engine.begin() as b:
        b.execute(text("INSERT INTO patients (patient_code, tc_no_masked) VALUES ('HASTA-0600', '00000000600')"))
        deger = b.execute(text("SELECT is_synthetic FROM patients WHERE patient_code='HASTA-0600'")).scalar()
    assert deger in (True, 1)


def _sql_sutunlari(sql: str):
    tablolar = {}
    for ad, govde in re.findall(r"CREATE TABLE (\w+) \((.*?)\);", sql, re.S):
        sutunlar = set()
        for satir in govde.splitlines():
            satir = satir.strip()
            if satir and not satir.startswith(("CONSTRAINT", "PRIMARY", "FOREIGN", "--")):
                sutunlar.add(satir.split()[0])
        tablolar[ad] = sutunlar
    return tablolar


def test_schema_sql_modellerle_ayni():
    sql = (PROJE / "schema.sql").read_text(encoding="utf-8")
    beklenen = {ad: set(t.columns.keys()) for ad, t in Base.metadata.tables.items()}
    assert _sql_sutunlari(sql) == beklenen
    govde = re.sub(r"--.*", "", sql)
    assert "REFERENCES drugs" not in govde and "REFERENCES icd10_codes" not in govde
    assert "full_name" not in govde and "barcode" not in govde


def test_db_init_database_url_yoksa_hata(capsys):
    assert db_init.main() == 1
    assert "DATABASE_URL" in capsys.readouterr().err


def test_db_init_tablolari_olusturur(monkeypatch, tmp_path, capsys):
    yol = tmp_path / "init.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{yol.as_posix()}")
    assert db_init.main() == 0
    cikti = capsys.readouterr().out
    assert "patients" in cikti and str(yol) not in cikti  # adres ekrana yazılmaz


# ---------------------------------------------------------------- Sentetik seed
def test_seed_deterministik_ve_30_hasta():
    a = seed_sentetik.sentetik_veri_uret()
    b = seed_sentetik.sentetik_veri_uret()
    assert a == b
    assert len(a) == 30
    assert [h["patient_code"] for h in a] == [f"HASTA-{i:04d}" for i in range(1, 31)]


def test_seed_yalnizca_sentetik_ve_sahte_tc():
    hastalar = seed_sentetik.sentetik_veri_uret()
    assert all(h["is_synthetic"] is True for h in hastalar)
    assert all(h["tc_no_masked"].startswith("0") and len(h["tc_no_masked"]) == 11 for h in hastalar)
    assert all("full_name" not in h for h in hastalar)


def test_seed_ilac_adlari_saklar_grup_kodu_degil():
    tum_ilaclar = {i for liste in seed_sentetik.ILACLAR.values() for i in liste}
    receteler = [r for h in seed_sentetik.sentetik_veri_uret() for r in h["receteler"]]
    assert receteler and all(r["ilac_adi"] in tum_ilaclar for r in receteler)
    assert not any(r["ilac_adi"].startswith("GRUP_") for r in receteler)


def test_seed_ilac_gecmisi_cesitli():
    hastalar = seed_sentetik.sentetik_veri_uret()
    profiller = {h["profil"] for h in hastalar}
    assert len(profiller) >= 5
    assert any(not h["receteler"] for h in hastalar)  # geçmişi boş hasta da var
    ilaclar = {r["ilac_adi"].split()[0] for h in hastalar for r in h["receteler"]}
    assert {"Metotreksat", "Leflunomid", "Metformin", "Atorvastatin"} <= ilaclar


@pytest.fixture
def bos_engine():
    e = veritabani_motoru("sqlite://")
    tablolari_olustur(e)
    yield e
    e.dispose()


def test_seed_yukle_ve_depodan_oku(bos_engine):
    e = bos_engine
    sayilar = seed_sentetik.yukle(e)
    assert sayilar["hasta"] == 30 and sayilar["rapor"] == 30 and sayilar["recete"] > 0

    with e.connect() as b:
        assert b.scalar(select(func.count()).select_from(Patient)) == 30
        assert b.scalar(select(func.count()).select_from(MedicalReport)) == 30
        assert b.scalar(select(func.count()).select_from(Prescription)) == sayilar["recete"]

    depo = HastaDeposu(e)
    for h in seed_sentetik.sentetik_veri_uret():
        gecmis = depo.ilac_gecmisi(h["patient_code"])
        assert gecmis is not None
        assert sum(g.kullanim_gun for g in gecmis) == sum(r["prescription_days"] for r in h["receteler"])


def test_seed_tekrar_yukleme_korumasi_ve_sifirlama(bos_engine):
    e = bos_engine
    ilk = seed_sentetik.yukle(e)
    with pytest.raises(RuntimeError, match="--sifirla"):
        seed_sentetik.yukle(e)
    assert seed_sentetik.yukle(e, sifirla=True) == ilk
    with e.connect() as b:
        assert b.scalar(select(func.count()).select_from(Patient)) == 30


def test_seed_main(monkeypatch, tmp_path, capsys):
    assert seed_sentetik.main([]) == 1  # DATABASE_URL yok
    yol = tmp_path / "seed.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{yol.as_posix()}")
    assert db_init.main() == 0
    assert seed_sentetik.main([]) == 0
    assert "30 sentetik hasta" in capsys.readouterr().out
    assert seed_sentetik.main([]) == 2  # ikinci kez: koruma
    assert seed_sentetik.main(["--sifirla"]) == 0

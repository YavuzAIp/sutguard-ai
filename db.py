"""
İsteğe bağlı veritabanı katmanı (YALNIZCA SENTETİK VERİ).

- Bağlantı adresi yalnızca DATABASE_URL ortam değişkeninden okunur; kodda şifre yoktur.
- DATABASE_URL tanımlı değilse depo_ortamdan() None döner ve uygulama veritabanısız çalışır.
- Kural motoru veritabanını tanımaz; HastaDeposu.ilac_gecmisi bir "geçmiş kaynağı" olarak
  rule_engine.SutKuralMotoru.analiz_et'e verilir.
- Tablo tanımları schema.sql ile birebir aynıdır.
"""
import os
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    JSON,
    Integer,
    String,
    Text,
    create_engine,
    false,
    func,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import StaticPool

from rule_engine import GecmisKaynagiHatasi
from schemas import GecmisIlac

Base = declarative_base()


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        # Gerçek T.C. kimlik no 0 ile başlamaz -> sütuna yalnızca sahte değer yazılabilir.
        CheckConstraint("tc_no_masked LIKE '0%'", name="ck_patients_tc_sentetik"),
    )

    patient_id = Column(Integer, primary_key=True, autoincrement=True)
    patient_code = Column(String(20), nullable=False, unique=True)
    tc_no_masked = Column(String(11), nullable=False)
    birth_year = Column(Integer)
    gender = Column(String(10))
    is_synthetic = Column(Boolean, nullable=False, default=True, server_default=true())


class MedicalReport(Base):
    __tablename__ = "medical_reports"

    report_id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(Integer, ForeignKey("patients.patient_id"))
    icd10_kodu = Column(String(10))  # serbest metin, FK yok (ICD CSV'den gelir)
    doctor_specialty = Column(String(100))
    report_start_date = Column(Date)
    report_end_date = Column(Date)
    approved_daily_dose = Column(Integer)


class Prescription(Base):
    __tablename__ = "prescriptions"

    prescription_id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(Integer, ForeignKey("patients.patient_id"), index=True)
    ilac_adi = Column(String(255), nullable=False)  # serbest metin, FK yok
    prescribed_daily_dose = Column(Integer)
    dispensed_date = Column(Date)
    prescription_days = Column(Integer)
    is_deduction_risk = Column(Boolean, default=False, server_default=false())
    deduction_reason = Column(Text)


# ----------------------------------------------------------- Anonim istatistik
# Kişisel veri YOK: yalnızca gün, ilaç grubu kodu, genel durum, kural kodu, kural durumu
# ve sayaç. Olay başına satır tutulmaz; aynı günün aynı kombinasyonu tek satırda sayılır,
# böylece tek tek analizler birbirine bağlanamaz. İzinli sütunlar testle denetlenir.
ISTATISTIK_GRUPSUZ = "YOK"  # ilaç grubu eşleşmediğinde (PK'de NULL olamaz)


class IstatistikSonuc(Base):
    """Günlük genel durum sayaçları (analiz başına 1 artış)."""

    __tablename__ = "stats_daily_outcomes"

    tarih = Column(Date, primary_key=True)  # yalnızca gün; saat yok
    ilac_grubu = Column(String(50), primary_key=True)
    genel_durum = Column(String(20), primary_key=True)
    sayi = Column(Integer, nullable=False, default=0)


class IstatistikKural(Base):
    """Günlük kural sonucu sayaçları (analizdeki her kural sonucu için 1 artış)."""

    __tablename__ = "stats_daily_rules"

    tarih = Column(Date, primary_key=True)
    ilac_grubu = Column(String(50), primary_key=True)
    genel_durum = Column(String(20), primary_key=True)
    kural_kodu = Column(String(50), primary_key=True)
    kural_durumu = Column(String(20), primary_key=True)
    sayi = Column(Integer, nullable=False, default=0)


# ------------------------------------------------------------- Kimlik doğrulama
# Zaman damgaları saat dilimsiz UTC'dir. Düz şifre ve düz oturum belirteci hiçbir tabloda
# tutulmaz: users.password_hash argon2id özeti, auth_sessions.token_hash SHA-256 özetidir.
# Medula kullanıcı adı/şifresi ya da başka Medula bilgisi için alan YOKTUR.
class Pharmacy(Base):
    __tablename__ = "pharmacies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ad = Column(String(200), nullable=False)
    eczaci_adi = Column(String(200))
    il_ilce = Column(String(200))
    telefon = Column(String(30))
    created_at = Column(DateTime, nullable=False)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pharmacy_id = Column(Integer, ForeignKey("pharmacies.id"), nullable=False)
    email_lower = Column(String(254), nullable=False, unique=True)
    password_hash = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=true())
    failed_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime)
    last_login_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False, server_default=false())


class AuditLog(Base):
    """Yalnızca olay adı, zaman, kullanıcı no ve IP özeti. Hasta kodu, reçete içeriği,
    şifre ya da e-posta metni YAZILMAZ (sütunu yok)."""

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    event = Column(String(50), nullable=False)
    ip_hash = Column(String(64))


# ------------------------------------------------------------ EK-4/A ilaç ana tablosu
# SGK "Bedeli Ödenecek İlaçlar Listesi". Hasta verisi YOK. ek4a_yukle.py ile doldurulur.
# etken_madde EK-4/A'da bulunmaz; yükleyici yazmaz (NULL). etken_madde_turet.py çapa marka listesinden
# (etken_madde_capalari.json) ve eşdeğer grup yayılımından türetir; addan tahmin yapılmaz.
JSON_SUTUN = JSON().with_variant(JSONB(), "postgresql")
ETKEN_MADDE_KAYNAKLARI = ("capa", "grup")
ETKEN_MADDE_ONAYLARI = ("bekliyor", "onayli")
# Yükleyici upsert'te bu sütunlara dokunmaz (türetilmiş/onaylanmış etkin madde ezilmesin)
ETKEN_MADDE_SUTUNLARI = ("etken_madde", "etken_madde_kaynagi", "etken_madde_onay")


class Ek4aIlac(Base):
    __tablename__ = "ek4a_ilac"
    __table_args__ = (
        CheckConstraint("etken_madde_kaynagi IN ('capa', 'grup')", name="ck_ek4a_etken_madde_kaynagi"),
        CheckConstraint("etken_madde_onay IN ('bekliyor', 'onayli')", name="ck_ek4a_etken_madde_onay"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    kamu_no = Column(String(30))
    barkod = Column(String(20), nullable=False, unique=True)  # metin: baştaki sıfır kaybolmaz
    ilac_adi = Column(Text, nullable=False)  # boşlukları tek boşluğa indirilmiş
    ilac_adi_ham = Column(Text)  # dosyadaki hali (satır sonu dahil)
    ilac_adi_normal = Column(Text, nullable=False, index=True)  # ASCII + küçük harf (arama)
    eski_barkodlar = Column(JSON_SUTUN)  # metin listesi
    esdeger_grup = Column(String(100))
    terapotik_referans_grubu = Column(String(100))
    ilk_giris_tarihi = Column(Date)  # giriş hücresinde birden fazla tarih varsa İLKİ
    liste_giris_tarihi = Column(Date)  # ... ve SONUNCUSU (geçerli tarih)
    aktiflenme_tarihi = Column(Date)
    pasiflenme_tarihi = Column(Date)
    tarih_ham = Column(JSON_SUTUN)  # çok tarihli/çözülemeyen tarih hücrelerinin ham metni
    indirim_durumu = Column(String(100))
    fiyat_dilimleri = Column(JSON_SUTUN)  # başlıklar olduğu gibi + değerler
    ozel_iskonto = Column(String(50))
    eczaci_iskonto = Column(String(50))
    etken_madde = Column(JSON_SUTUN)  # küçük harf ASCII liste: ["vildagliptin", "metformin"]
    etken_madde_kaynagi = Column(String(10))  # "capa" | "grup" | NULL
    etken_madde_onay = Column(String(10))  # "bekliyor" | "onayli" | NULL
    liste_surumu = Column(String(10), nullable=False, index=True)  # ör. 2026-10-02
    yuklenme_zamani = Column(DateTime, nullable=False)


class Ek4aSurum(Base):
    __tablename__ = "ek4a_surum"

    surum = Column(String(10), primary_key=True)
    kaynak_dosya_adi = Column(String(255), nullable=False)  # yalnız dosya adı, yol değil
    yuklenme_zamani = Column(DateTime, nullable=False)
    satir_sayisi = Column(Integer, nullable=False)


def hasta_kodu_normalize(kod: str) -> str:
    return kod.strip().upper()


def veritabani_motoru(url: str) -> Engine:
    """DATABASE_URL'den SQLAlchemy motoru oluşturur (bağlantıyı hemen açmaz)."""
    # Sürücü belirtilmemişse psycopg2 kullan (requirements.txt'deki sürücü). SQLAlchemy 2.1
    # 'postgresql://' için varsayılan olarak psycopg (v3) arar ve kurulu değilse açılışta çöker.
    # 'postgres://' (eski biçim) de aynı şekilde düzeltilir; açık sürücü ('postgresql+psycopg://') korunur.
    for onek in ("postgres://", "postgresql://"):
        if url.startswith(onek):
            url = "postgresql+psycopg2://" + url[len(onek):]
            break
    if url.startswith("sqlite") and (url in ("sqlite://", "sqlite:///:memory:")):
        # Bellek içi SQLite: tüm bağlantılar aynı veritabanını görsün
        return create_engine(
            url, poolclass=StaticPool, connect_args={"check_same_thread": False},
            hide_parameters=True,
        )
    # hide_parameters: hata/log mesajlarına sorgu parametreleri (hasta kodu vb.) yazılmaz
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


# create_all var olan tabloya sütun eklemez. PostgreSQL'de önceki sürümle oluşturulmuş ek4a_ilac
# tablosu bu adımlarla güncellenir (tekrar çalıştırılabilir). etken_madde TEXT -> JSONB dönüşümü
# yalnızca sütun hâlâ TEXT ise yapılır; sütun şimdiye kadar hep NULL'dı (yükleyici yazmıyordu).
# SQLite (testler) tabloyu sıfırdan oluşturur; adım yok.
EK4A_POSTGRES_GOC = (
    "ALTER TABLE ek4a_ilac ADD COLUMN IF NOT EXISTS etken_madde_kaynagi VARCHAR(10) "
    "CONSTRAINT ck_ek4a_etken_madde_kaynagi CHECK (etken_madde_kaynagi IN ('capa', 'grup'))",
    "ALTER TABLE ek4a_ilac ADD COLUMN IF NOT EXISTS etken_madde_onay VARCHAR(10) "
    "CONSTRAINT ck_ek4a_etken_madde_onay CHECK (etken_madde_onay IN ('bekliyor', 'onayli'))",
    "DO $$ BEGIN "
    "IF (SELECT data_type FROM information_schema.columns "
    "WHERE table_name = 'ek4a_ilac' AND column_name = 'etken_madde') = 'text' THEN "
    "ALTER TABLE ek4a_ilac ALTER COLUMN etken_madde TYPE JSONB USING etken_madde::jsonb; "
    "END IF; END $$",
)


def ek4a_sutunlarini_guncelle(engine: Engine) -> List[str]:
    """PostgreSQL'de ek4a_ilac göç adımlarını uygular; çalıştırılan adımları döndürür."""
    if engine.dialect.name != "postgresql":
        return []
    with engine.begin() as b:
        for ifade in EK4A_POSTGRES_GOC:
            b.exec_driver_sql(ifade)
    return list(EK4A_POSTGRES_GOC)


def tablolari_olustur(engine: Engine) -> List[str]:
    Base.metadata.create_all(engine)
    ek4a_sutunlarini_guncelle(engine)
    return sorted(Base.metadata.tables)


class HastaDeposu:
    """Sentetik hastaların ilaç geçmişine ince erişim katmanı."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def ilac_gecmisi(self, hasta_kodu: str) -> Optional[List[GecmisIlac]]:
        """
        Hastanın ilaç geçmişini ilaç adına göre toplanmış kullanım günleriyle döndürür.
        Hasta yoksa VEYA is_synthetic=false ise None döner (ikisi ayırt edilmez).
        Veritabanı hatasında GecmisKaynagiHatasi fırlatır (ayrıntı dışarı sızdırılmaz).
        """
        kod = hasta_kodu_normalize(hasta_kodu)
        try:
            with self._engine.connect() as baglanti:
                hasta_id = baglanti.execute(
                    select(Patient.patient_id).where(
                        Patient.patient_code == kod, Patient.is_synthetic == true()
                    )
                ).scalar_one_or_none()
                if hasta_id is None:
                    return None
                satirlar = baglanti.execute(
                    select(
                        Prescription.ilac_adi,
                        func.coalesce(func.sum(Prescription.prescription_days), 0),
                    )
                    .where(Prescription.patient_id == hasta_id)
                    .group_by(Prescription.ilac_adi)
                    .order_by(Prescription.ilac_adi)
                ).all()
        except SQLAlchemyError as hata:
            raise GecmisKaynagiHatasi("Hasta geçmişi veritabanından okunamadı.") from hata
        return [GecmisIlac(ilac_adi=ad, kullanim_gun=int(gun)) for ad, gun in satirlar]


def depo_ortamdan() -> Optional[HastaDeposu]:
    """DATABASE_URL tanımlıysa HastaDeposu, değilse None (veritabanısız çalışma)."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return None
    return HastaDeposu(veritabani_motoru(url))

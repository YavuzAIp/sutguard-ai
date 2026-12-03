-- =============================================================================
-- SUTGuard AI - PostgreSQL şeması
-- YALNIZCA SENTETİK VERİ. Gerçek hasta verisi bu veritabanına girmemelidir.
--
-- Tablolar normalde `python db_init.py` ile (db.py'deki SQLAlchemy modellerinden)
-- oluşturulur. Bu dosya elle kurulum ve inceleme içindir; db.py ile birebir aynı
-- tutulur ve tests/test_db.py bu eşleşmeyi denetler.
--
-- Kullanıcının verdiği özgün şemaya göre yapılan değişiklikler:
--  1) drugs tablosu kaldırıldı: ilaç grupları sut_rules.json'dan gelir.
--  2) icd10_codes tablosu kaldırıldı: ICD-10 kodları icd10_kodlari.csv'den gelir.
--  3) prescriptions.barcode (FK -> drugs.barcode) kaldırıldı; yerine
--     ilac_adi VARCHAR(255) NOT NULL, serbest metin, FK YOK. İlaç ADI saklanır,
--     grup kodu saklanmaz: kural seti değişince veri geçerli kalır.
--  4) medical_reports.icd10_code (FK -> icd10_codes.icd_code) kaldırıldı; yerine
--     icd10_kodu VARCHAR(10), serbest metin, FK YOK.
--  5) patients.full_name kaldırıldı; yerine patient_code VARCHAR(20) NOT NULL UNIQUE
--     (takma kod, örn. HASTA-0001). Ad-soyad tutulmaz.
--  6) patients.is_synthetic BOOLEAN NOT NULL DEFAULT TRUE eklendi.
--  7) patients.tc_no_masked için CHECK eklendi: değer '0' ile başlamalı. Gerçek T.C.
--     kimlik numarası 0 ile başlayamaz; bu yüzden sütuna yalnızca sahte değer yazılabilir.
--  8) prescriptions.patient_id üzerine indeks eklendi (hasta geçmişi sorgusu için).
--  Diğer sütunlar, tipler ve varsayılanlar özgün şemadaki gibidir.
-- =============================================================================

CREATE TABLE patients (
    patient_id   SERIAL PRIMARY KEY,
    patient_code VARCHAR(20) NOT NULL UNIQUE,
    tc_no_masked VARCHAR(11) NOT NULL,
    birth_year   INT,
    gender       VARCHAR(10),
    is_synthetic BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_patients_tc_sentetik CHECK (tc_no_masked LIKE '0%')
);

CREATE TABLE medical_reports (
    report_id           SERIAL PRIMARY KEY,
    patient_id          INT REFERENCES patients(patient_id),
    icd10_kodu          VARCHAR(10),
    doctor_specialty    VARCHAR(100),
    report_start_date   DATE,
    report_end_date     DATE,
    approved_daily_dose INT
);

CREATE TABLE prescriptions (
    prescription_id       SERIAL PRIMARY KEY,
    patient_id            INT REFERENCES patients(patient_id),
    ilac_adi              VARCHAR(255) NOT NULL,
    prescribed_daily_dose INT,
    dispensed_date        DATE,
    prescription_days     INT,
    is_deduction_risk     BOOLEAN DEFAULT FALSE,
    deduction_reason      TEXT
);

CREATE INDEX ix_prescriptions_patient_id ON prescriptions (patient_id);

-- -----------------------------------------------------------------------------
-- Anonim kesinti istatistiği (varsayılan kapalı; ISTATISTIK_AKTIF=1 ile açılır).
-- KİŞİSEL VERİ YOK: yalnızca gün (saatsiz), ilaç grubu kodu, genel durum, kural kodu,
-- kural durumu ve sayaç. Olay başına satır tutulmaz; analizler birbirine bağlanamaz.
-- -----------------------------------------------------------------------------
CREATE TABLE stats_daily_outcomes (
    tarih       DATE NOT NULL,
    ilac_grubu  VARCHAR(50) NOT NULL,
    genel_durum VARCHAR(20) NOT NULL,
    sayi        INT NOT NULL,
    PRIMARY KEY (tarih, ilac_grubu, genel_durum)
);

CREATE TABLE stats_daily_rules (
    tarih        DATE NOT NULL,
    ilac_grubu   VARCHAR(50) NOT NULL,
    genel_durum  VARCHAR(20) NOT NULL,
    kural_kodu   VARCHAR(50) NOT NULL,
    kural_durumu VARCHAR(20) NOT NULL,
    sayi         INT NOT NULL,
    PRIMARY KEY (tarih, ilac_grubu, genel_durum, kural_kodu, kural_durumu)
);

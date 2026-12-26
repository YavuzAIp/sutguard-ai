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

-- -----------------------------------------------------------------------------
-- Kimlik doğrulama (AUTH_AKTIF=1 iken kullanılır). Zaman damgaları saat dilimsiz UTC.
-- Düz şifre ve düz oturum belirteci SAKLANMAZ: password_hash argon2id özeti,
-- token_hash SHA-256 özetidir. Genel kayıt yoktur; kullanıcılar kullanici_olustur.py
-- ile eklenir. Medula kullanıcı adı/şifresi ya da başka Medula bilgisi için alan YOKTUR.
-- -----------------------------------------------------------------------------
CREATE TABLE pharmacies (
    id         SERIAL PRIMARY KEY,
    ad         VARCHAR(200) NOT NULL,
    eczaci_adi VARCHAR(200),
    il_ilce    VARCHAR(200),
    telefon    VARCHAR(30),
    created_at TIMESTAMP NOT NULL
);

CREATE TABLE users (
    id              SERIAL PRIMARY KEY,
    pharmacy_id     INT NOT NULL REFERENCES pharmacies(id),
    email_lower     VARCHAR(254) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    failed_attempts INT NOT NULL DEFAULT 0,
    locked_until    TIMESTAMP,
    last_login_at   TIMESTAMP,
    created_at      TIMESTAMP NOT NULL
);

CREATE TABLE auth_sessions (
    id           SERIAL PRIMARY KEY,
    user_id      INT NOT NULL REFERENCES users(id),
    token_hash   VARCHAR(64) NOT NULL UNIQUE,
    created_at   TIMESTAMP NOT NULL,
    last_seen_at TIMESTAMP NOT NULL,
    expires_at   TIMESTAMP NOT NULL,
    revoked      BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX ix_auth_sessions_user_id ON auth_sessions (user_id);

-- Hasta kodu, reçete içeriği, şifre ya da e-posta metni YAZILMAZ.
-- ip_hash: IP'nin anahtarlı (HMAC-SHA-256) özeti, düz IP değil.
CREATE TABLE audit_log (
    id      SERIAL PRIMARY KEY,
    at      TIMESTAMP NOT NULL,
    user_id INT REFERENCES users(id),
    event   VARCHAR(50) NOT NULL,
    ip_hash VARCHAR(64)
);

-- -----------------------------------------------------------------------------
-- EK-4/A ilaç ana tablosu (SGK "Bedeli Ödenecek İlaçlar Listesi"). HASTA VERİSİ YOK.
-- ek4a_yukle.py ile doldurulur. barkod metindir (baştaki sıfır / bilimsel gösterim sorunu yok).
-- ilac_adi_normal: Türkçe harfler ASCII'ye çevrilmiş, küçük harf (unaccent gerekmez).
-- etken_madde EK-4/A'da yoktur; yükleyici yazmaz. etken_madde_turet.py çapa marka listesinden
-- (etken_madde_capalari.json) ve eşdeğer grup yayılımından türetir (küçük harf ASCII JSON dizi);
-- tahmin yapılmaz. Türetilenler etken_madde_onay='bekliyor'; 'onayli' satırlar ezilmez.
-- Kural motoru bu tabloyu doğrudan okumaz; sut_rules.json ilac_cozumleme aktifse uygulama
-- çözümlenen etkin maddeyi ilaç adına ekler.
-- Önceki sürümle oluşturulmuş tablo için (db.py EK4A_POSTGRES_GOC, db_init.py çalıştırır):
--   ALTER TABLE ek4a_ilac ADD COLUMN IF NOT EXISTS etken_madde_kaynagi VARCHAR(10) ...;
--   ALTER TABLE ek4a_ilac ADD COLUMN IF NOT EXISTS etken_madde_onay VARCHAR(10) ...;
--   etken_madde TEXT ise: ALTER TABLE ek4a_ilac ALTER COLUMN etken_madde TYPE JSONB USING etken_madde::jsonb;
-- -----------------------------------------------------------------------------
CREATE TABLE ek4a_ilac (
    id                       SERIAL PRIMARY KEY,
    kamu_no                  VARCHAR(30),
    barkod                   VARCHAR(20) NOT NULL UNIQUE,
    ilac_adi                 TEXT NOT NULL,
    ilac_adi_ham             TEXT,
    ilac_adi_normal          TEXT NOT NULL,
    eski_barkodlar           JSONB,
    esdeger_grup             VARCHAR(100),
    terapotik_referans_grubu VARCHAR(100),
    ilk_giris_tarihi         DATE,
    liste_giris_tarihi       DATE,
    aktiflenme_tarihi        DATE,
    pasiflenme_tarihi        DATE,
    tarih_ham                JSONB,
    indirim_durumu           VARCHAR(100),
    fiyat_dilimleri          JSONB,
    ozel_iskonto             VARCHAR(50),
    eczaci_iskonto           VARCHAR(50),
    etken_madde              JSONB,
    etken_madde_kaynagi      VARCHAR(10),
    etken_madde_onay         VARCHAR(10),
    liste_surumu             VARCHAR(10) NOT NULL,
    yuklenme_zamani          TIMESTAMP NOT NULL,
    CONSTRAINT ck_ek4a_etken_madde_kaynagi CHECK (etken_madde_kaynagi IN ('capa', 'grup')),
    CONSTRAINT ck_ek4a_etken_madde_onay CHECK (etken_madde_onay IN ('bekliyor', 'onayli'))
);

CREATE INDEX ix_ek4a_ilac_ilac_adi_normal ON ek4a_ilac (ilac_adi_normal);
CREATE INDEX ix_ek4a_ilac_liste_surumu ON ek4a_ilac (liste_surumu);

CREATE TABLE ek4a_surum (
    surum            VARCHAR(10) PRIMARY KEY,
    kaynak_dosya_adi VARCHAR(255) NOT NULL,
    yuklenme_zamani  TIMESTAMP NOT NULL,
    satir_sayisi     INT NOT NULL
);

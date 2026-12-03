# =============================================================================
# SENTETİK / YER TUTUCU VERİ
# Bu betiğin ürettiği kayıtların hiçbiri gerçek bir kişiye ait değildir:
#   - Hastalar takma kodla tutulur (HASTA-0001 ...), ad-soyad yoktur.
#   - T.C. değerleri '0' ile başlar; gerçek T.C. kimlik no 0 ile başlayamaz.
#   - İlaç geçmişi grup kodu değil ilaç ADI olarak saklanır. sut_rules.json'daki
#     "önceki ilaç şartı" şu an yer tutucudur; kural değiştiğinde veri geçerli kalır.
# Gerçek hasta verisini bu betikle veya bu veritabanıyla KULLANMAYIN.
# =============================================================================
"""
30 sentetik hasta, rapor ve reçete geçmişi üretir (random.seed(42) ile tekrarlanabilir).

Kullanım:
    DATABASE_URL ortam değişkenini ayarlayın, sonra:
        python db_init.py
        python seed_sentetik.py            # tablolar boşsa yükler
        python seed_sentetik.py --sifirla  # önce mevcut sentetik kayıtları siler
"""
import argparse
import os
import random
import sys
from datetime import date, timedelta
from typing import Dict, List

from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from db import MedicalReport, Patient, Prescription, veritabani_motoru

TOHUM = 42
HASTA_SAYISI = 30
# Tarihler bugüne değil sabit bir güne göre üretilir: çıktı her çalıştırmada aynıdır.
REFERANS_TARIHI = date(2026, 11, 1)

ILACLAR = {
    "dmard": ["Metotreksat 2,5 mg tablet", "Leflunomid 20 mg tablet",
              "Sulfasalazin 500 mg tablet", "Hidroksiklorokin 200 mg tablet"],
    "antidiyabetik": ["Metformin 1000 mg tablet", "Gliklazid 60 mg tablet"],
    "statin": ["Atorvastatin 20 mg tablet", "Rosuvastatin 10 mg tablet"],
    "biyolojik": ["Adalimumab 40 mg enjektör"],
    "diger": ["Parasetamol 500 mg tablet"],
}

# Profil: (ilaç havuzları, rapor ICD kodu, rapor branşı)
PROFILLER = {
    "dmard_uzun": (["dmard"], "M06.9", "Romatoloji"),
    "dmard_kisa": (["dmard"], "M05", "Romatoloji"),
    "biyolojik_oncesi": (["dmard", "biyolojik"], "M06.9", "Romatoloji"),
    "antidiyabetik": (["antidiyabetik"], "E11.6", "Dahiliye"),
    "statin": (["statin"], "E78", "Kardiyoloji"),
    "karisik": (["antidiyabetik", "statin", "diger"], "E11.6", "Aile Hekimliği"),
    "bos": ([], "I10", "Aile Hekimliği"),
}


def sentetik_veri_uret(tohum: int = TOHUM) -> List[Dict]:
    """Veritabanından bağımsız, deterministik sentetik hasta listesi."""
    random.seed(tohum)
    profil_adlari = sorted(PROFILLER)
    hastalar: List[Dict] = []
    for i in range(1, HASTA_SAYISI + 1):
        profil = random.choice(profil_adlari)
        havuzlar, icd, brans = PROFILLER[profil]

        receteler = []
        if profil != "bos":
            adet = random.randint(1, 3) if profil == "dmard_kisa" else random.randint(2, 6)
            for _ in range(adet):
                havuz = random.choice(havuzlar)
                receteler.append({
                    "ilac_adi": random.choice(ILACLAR[havuz]),
                    "prescribed_daily_dose": random.choice([1, 1, 2]),
                    "dispensed_date": REFERANS_TARIHI - timedelta(days=random.randint(15, 720)),
                    "prescription_days": 28 if profil == "dmard_kisa" else random.choice([28, 30, 60, 90]),
                    "is_deduction_risk": False,
                    "deduction_reason": None,
                })

        baslangic = REFERANS_TARIHI - timedelta(days=random.randint(30, 300))
        hastalar.append({
            "patient_code": f"HASTA-{i:04d}",
            "tc_no_masked": f"{i:011d}",  # '00000000001' ...: geçerli T.C. olamaz
            "birth_year": random.randint(1940, 2005),
            "gender": random.choice(["Kadın", "Erkek"]),
            "is_synthetic": True,
            "profil": profil,
            "rapor": {
                "icd10_kodu": icd,
                "doctor_specialty": brans,
                "report_start_date": baslangic,
                "report_end_date": baslangic + timedelta(days=365),
                "approved_daily_dose": random.choice([1, 2]),
            },
            "receteler": receteler,
        })
    return hastalar


def yukle(engine: Engine, sifirla: bool = False, tohum: int = TOHUM) -> Dict[str, int]:
    """Sentetik veriyi yükler. Sentetik kayıt varsa sifirla=True verilmedikçe durur."""
    hastalar = sentetik_veri_uret(tohum)
    with Session(engine) as oturum, oturum.begin():
        sentetik_idler = select(Patient.patient_id).where(Patient.is_synthetic.is_(True))
        mevcut = oturum.scalar(select(func.count()).select_from(sentetik_idler.subquery()))
        if mevcut and not sifirla:
            raise RuntimeError(
                f"Veritabanında zaten {mevcut} sentetik hasta var; yeniden yüklemek için --sifirla kullanın."
            )
        if sifirla:
            oturum.execute(delete(Prescription).where(Prescription.patient_id.in_(sentetik_idler)))
            oturum.execute(delete(MedicalReport).where(MedicalReport.patient_id.in_(sentetik_idler)))
            oturum.execute(delete(Patient).where(Patient.is_synthetic.is_(True)))

        recete_sayisi = 0
        for h in hastalar:
            hasta = Patient(
                patient_code=h["patient_code"], tc_no_masked=h["tc_no_masked"],
                birth_year=h["birth_year"], gender=h["gender"], is_synthetic=True,
            )
            oturum.add(hasta)
            oturum.flush()  # patient_id (SERIAL) değerini al
            oturum.add(MedicalReport(patient_id=hasta.patient_id, **h["rapor"]))
            for r in h["receteler"]:
                oturum.add(Prescription(patient_id=hasta.patient_id, **r))
                recete_sayisi += 1
    return {"hasta": len(hastalar), "rapor": len(hastalar), "recete": recete_sayisi}


def main(argv=None) -> int:
    ayr = argparse.ArgumentParser(description="SUTGuard AI sentetik veri yükleyici")
    ayr.add_argument("--sifirla", action="store_true", help="Önce mevcut sentetik kayıtları sil")
    args = ayr.parse_args(argv)

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL tanımlı değil; veri yüklenmedi.", file=sys.stderr)
        return 1
    motor = veritabani_motoru(url)
    try:
        sayilar = yukle(motor, sifirla=args.sifirla)
    except RuntimeError as hata:
        print(str(hata), file=sys.stderr)
        return 2
    finally:
        motor.dispose()
    print(f"Yüklendi: {sayilar['hasta']} sentetik hasta, {sayilar['rapor']} rapor, "
          f"{sayilar['recete']} reçete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

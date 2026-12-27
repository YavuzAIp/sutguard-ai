# =============================================================================
# SENTETİK DEMO VERİSİ
# Bu betiğin ürettiği 10 hasta ve ilaç geçmişinin hiçbiri gerçek bir kişiye ait değildir:
#   - Hasta kodları DEMO-01 ... DEMO-10 (takma kod; ad-soyad yok).
#   - T.C. değerleri '0' ile başlar; gerçek T.C. kimlik no 0 ile başlayamaz.
#   - Reçeteler uydurmadır; gerçek reçete/rapor verisi kullanılmamıştır.
# Gerçek hasta verisini bu betikle veya bu veritabanıyla KULLANMAYIN.
# seed_sentetik.py'nin 30 hastasına (HASTA-0001 ...) ve reçetelerine dokunmaz.
# =============================================================================
"""
Canlı demo için sonucu önceden belli 10 senaryo: hastaları ve ilaç geçmişlerini yükler,
DEMO_SENARYOLARI.md tablosunu üretir. Beklenen sonuçlar gerçek sut_rules.json ve
ilac_kurallari.json ile testte (tests/test_demo_senaryolari.py) doğrulanır.

Kullanım (DATABASE_URL yalnızca ortam değişkeninden okunur):
    python db_init.py
    python demo_senaryolari.py            # eksik DEMO hastalarını ekler; varsa dokunmaz
    python demo_senaryolari.py --sifirla  # yalnızca DEMO-01..10'u silip yeniden yükler
    python demo_senaryolari.py --md       # DEMO_SENARYOLARI.md'yi yeniden yazar (DB gerekmez)
"""
import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from db import MedicalReport, Patient, Prescription, veritabani_motoru

MD_YOLU = Path(__file__).resolve().parent / "DEMO_SENARYOLARI.md"
# Geçmiş reçetelerin teslim tarihleri bu sabit güne göre (çıktı her çalıştırmada aynı).
REFERANS_TARIHI = date(2026, 12, 1)
# Reçeteler Pazartesi yazılmış, Salı (demo günü) teslim: 4 iş günlük geçerlilik içinde.
TARIHLER = {"recete_tarihi": "2026-12-28", "teslim_tarihi": "2026-12-29"}
RAPOR_SURESI = {"rapor_baslangic_tarihi": "2026-10-01", "rapor_bitis_tarihi": "2027-09-30"}

METFORMIN = "Metformin 1000 mg tablet"


def _recete(kod: str, **alanlar) -> Dict:
    return {"hasta_kodu": kod, **alanlar, **TARIHLER}


# gecmis: (ilaç adı, kullanım günü) — veritabanında tek reçete satırı olarak saklanır.
# beklenen: genel_durum; kart: belirleyici kural kartı (kural_kodu, durum).
SENARYOLAR: List[Dict] = [
    {
        "kod": "DEMO-01", "baslik": "UYGUN: doğru branş, uygun ICD-10, doz sınırı içinde",
        "recete": _recete("DEMO-01", ilac_adi=METFORMIN, icd_kodu="E11.9", hekim_brans="Dahiliye",
                          doz_semasi="2*1", recete_gun_sayisi=30),
        "gecmis": [(METFORMIN, 180)],
        "beklenen": "UYARI", "kart": ("MAX_GUNLUK_DOZ", "UYGUN"),
        "not": ("Tüm kurallar UYGUN; genel sonuç yine UYARI çünkü ilaç tanımında ICD/rapor/kutu alanları "
                "boş (KONTROL_KAPSAMI). Mevcut kurallarla genel UYGUN çıkan ilaç yok."),
    },
    {
        "kod": "DEMO-02", "baslik": "UYARI: eczacı kontrolü gereken branş dışı reçete",
        "recete": _recete("DEMO-02", ilac_adi="Adalimumab 40 mg enjektör", icd_kodu="M06.9",
                          hekim_brans="Dahiliye", recete_gun_sayisi=28),
        "gecmis": [("Metotreksat 2,5 mg tablet", 180)],
        "beklenen": "UYARI", "kart": ("HEKIM_BRANS", "UYARI"),
        "not": "M06.9'da yetkili branş Romatoloji/FTR; Dahiliye rapora dayalı yazabilir: KESİNTİ değil UYARI.",
    },
    {
        "kod": "DEMO-03", "baslik": "KESİNTİ RİSKİ: yanlış hekim branşı",
        "recete": _recete("DEMO-03", ilac_adi="Sitagliptin 100 mg tablet", icd_kodu="E11.9",
                          hekim_brans="Aile Hekimliği", rapor_var=False, doz_semasi="1*1",
                          recete_gun_sayisi=30),
        "gecmis": [(METFORMIN, 120)],
        "beklenen": "KESINTI_RISKI", "kart": ("ILAC_BRANS", "KESINTI_RISKI"),
        "not": "DPP-4: Endokrinoloji/İç Hastalıkları ya da onların raporu gerekir; rapor yok.",
    },
    {
        "kod": "DEMO-04", "baslik": "KESİNTİ RİSKİ: uygun olmayan ICD-10 (Z00.0)",
        "recete": _recete("DEMO-04", ilac_adi=METFORMIN, icd_kodu="Z00.0", hekim_brans="Aile Hekimliği",
                          doz_semasi="2*1", recete_gun_sayisi=30),
        "gecmis": [(METFORMIN, 90)],
        "beklenen": "KESINTI_RISKI", "kart": ("RUTIN_KONTROL_TANISI", "KESINTI_RISKI"),
        "not": "Rutin kontrol tanısı tek başına ödenmez, ek tanı yok; ilaç-tanı uyumu da KESİNTİ.",
    },
    {
        "kod": "DEMO-05", "baslik": "KESİNTİ RİSKİ: statin doz aşımı (rapordaki dozun üstü)",
        "recete": _recete("DEMO-05", ilac_adi="Atorvastatin 20 mg tablet", icd_kodu="E78.0",
                          hekim_brans="Kardiyoloji", rapor_var=True, rapor_duzenleyen_brans="Kardiyoloji",
                          rapor_metni="LDL 195 mg/dl", tahlil_tarihi="2026-12-01",
                          doz_semasi="2*1", rapor_gunluk_doz="1*1", recete_gun_sayisi=30, **RAPOR_SURESI),
        "gecmis": [("Atorvastatin 20 mg tablet", 180)],
        "beklenen": "KESINTI_RISKI", "kart": ("RAPOR_DOZ", "KESINTI_RISKI"),
        "not": ("Reçete günde 2 tablet, rapor en fazla 1*1. (Yüksek güç + uygunsuz rapor branşı yalnızca "
                "UYARI verdiği için doz aşımı seçildi.)"),
    },
    {
        "kod": "DEMO-06", "baslik": "KESİNTİ RİSKİ: birlikte ödenmeyen kombinasyon (DPP-4 + GLP-1)",
        "recete": _recete("DEMO-06", ilac_adi="Sitagliptin 100 mg tablet", icd_kodu="E11.9",
                          hekim_brans="Endokrinoloji", doz_semasi="1*1", recete_gun_sayisi=30,
                          ayni_recetedeki_ilaclar=["Eksenatid 10 mcg kalem"]),
        "gecmis": [(METFORMIN, 120)],
        "beklenen": "KESINTI_RISKI", "kart": ("BIRLIKTE_ODENMEZ", "KESINTI_RISKI"),
        "not": "Aynı reçetede sitagliptin + eksenatid (SUT 4.2.38). Geçmişte olsaydı yalnızca UYARI olurdu.",
    },
    {
        "kod": "DEMO-07", "baslik": "Geçmişteki ilaç kullanım süresi yetersiz (önceki ilaç şartı)",
        "recete": _recete("DEMO-07", ilac_adi="Adalimumab 40 mg enjektör", icd_kodu="M06.9",
                          hekim_brans="Romatoloji", recete_gun_sayisi=28),
        "gecmis": [("Metotreksat 2,5 mg tablet", 28)],
        "beklenen": "UYARI", "kart": ("HASTA_GECMIS", "UYGUN"),
        "not": ("İSTENEN KESİNTİ ÇIKMAZ: sut_rules.json 2026.2'de önceki ilaç şartı hiçbir grupta açık değil "
                "(GRUP_B'de kapatıldı, DMARD grubu tanımlanınca bağlanacak). Geçmiş okunur, ONCEKI_ILAC kartı üretilmez."),
    },
    {
        "kod": "DEMO-08", "baslik": "Marka adı (DAPADAP) etkin madde olarak çözülmesi",
        "recete": _recete("DEMO-08", ilac_adi="DAPADAP 10 MG 28 FILM TABLET", icd_kodu="E11.9",
                          hekim_brans="Endokrinoloji", doz_semasi="1*1", recete_gun_sayisi=30),
        "gecmis": [(METFORMIN, 120)],
        "beklenen": "UYARI", "kart": ("ILAC_TANIMSIZ", "UYARI"),
        "not": ("İSTENEN ÇÖZÜMLEME ÇIKMAZ: sut_rules.json'da ilac_cozumleme.aktif=false; ayrıca EK-4/A tablosu "
                "yüklü ve etken_madde_turet.py çalıştırılmış olmalı. Şu an marka hiçbir grupla eşleşmez."),
    },
    {
        "kod": "DEMO-09", "baslik": "Raporlu ilaç, rapor branşı uygun",
        "recete": _recete("DEMO-09", ilac_adi="Dapagliflozin 10 mg tablet", icd_kodu="E11.9",
                          hekim_brans="Aile Hekimliği", rapor_var=True, rapor_duzenleyen_brans="Endokrinoloji",
                          doz_semasi="1*1", recete_gun_sayisi=30, **RAPOR_SURESI),
        "gecmis": [(METFORMIN, 120)],
        "beklenen": "UYARI", "kart": ("ILAC_BRANS", "UYGUN"),
        "not": "Aile hekimi, Endokrinoloji raporuna dayanarak yazabilir: branş UYGUN; genel UYARI yalnızca KONTROL_KAPSAMI.",
    },
    {
        "kod": "DEMO-10", "baslik": "Raporlu ilaç, rapor branşı uygun değil",
        "recete": _recete("DEMO-10", ilac_adi="Dapagliflozin 10 mg tablet", icd_kodu="E11.9",
                          hekim_brans="Aile Hekimliği", rapor_var=True, rapor_duzenleyen_brans="Aile Hekimliği",
                          doz_semasi="1*1", recete_gun_sayisi=30, **RAPOR_SURESI),
        "gecmis": [(METFORMIN, 120)],
        "beklenen": "UYARI", "kart": ("ILAC_BRANS", "UYARI"),
        "not": "Rapor branşı listede değil: mevcut kural UYARI üretir (KESİNTİ değil).",
    },
]
DEMO_KODLARI = [s["kod"] for s in SENARYOLAR]


def _hasta_satiri(sira: int) -> Dict:
    return {"patient_code": f"DEMO-{sira:02d}", "tc_no_masked": f"0999{sira:07d}",  # 0 ile başlar
            "birth_year": 1950 + 3 * sira, "gender": "Kadın" if sira % 2 else "Erkek", "is_synthetic": True}


def yukle(engine: Engine, sifirla: bool = False) -> Dict[str, int]:
    """Eksik DEMO hastalarını ve geçmişlerini ekler; mevcut DEMO hastasına dokunmaz (çift kayıt yok).
    sifirla=True: yalnızca DEMO-01..10 ve onların reçete/raporları silinip yeniden yüklenir.
    Aynı kodla sentetik OLMAYAN kayıt varsa hiçbir şey yapmadan hata verir."""
    with Session(engine) as oturum, oturum.begin():
        mevcut = {kod: sentetik for kod, sentetik in oturum.execute(
            select(Patient.patient_code, Patient.is_synthetic).where(Patient.patient_code.in_(DEMO_KODLARI)))}
        if not all(mevcut.values()):
            raise RuntimeError("DEMO kodlu sentetik olmayan kayıt var; hiçbir değişiklik yapılmadı.")
        if sifirla and mevcut:
            idler = select(Patient.patient_id).where(
                Patient.patient_code.in_(DEMO_KODLARI), Patient.is_synthetic.is_(True))
            oturum.execute(delete(Prescription).where(Prescription.patient_id.in_(idler)))
            oturum.execute(delete(MedicalReport).where(MedicalReport.patient_id.in_(idler)))
            oturum.execute(delete(Patient).where(
                Patient.patient_code.in_(DEMO_KODLARI), Patient.is_synthetic.is_(True)))
            mevcut = {}
        eklenen = recete = 0
        for sira, s in enumerate(SENARYOLAR, start=1):
            if s["kod"] in mevcut:
                continue
            hasta = Patient(**_hasta_satiri(sira))
            oturum.add(hasta)
            oturum.flush()
            for i, (ad, gun) in enumerate(s["gecmis"]):
                oturum.add(Prescription(
                    patient_id=hasta.patient_id, ilac_adi=ad, prescribed_daily_dose=1,
                    dispensed_date=REFERANS_TARIHI - timedelta(days=gun + i), prescription_days=gun,
                    is_deduction_risk=False))
                recete += 1
            eklenen += 1
    return {"eklenen_hasta": eklenen, "atlanan_hasta": len(SENARYOLAR) - eklenen, "recete": recete}


# ------------------------------------------------------------------ Markdown tablo
DURUM_ETIKETI = {"UYGUN": "UYGUN", "UYARI": "UYARI", "KESINTI_RISKI": "KESİNTİ RİSKİ"}


def md_uret() -> str:
    satirlar = [
        "# Demo senaryoları (SENTETİK VERİ)",
        "",
        "> Bu dosyadaki hastalar, reçeteler ve ilaç geçmişleri **tamamen yapaydır**; gerçek kişi, T.C.",
        "> kimlik no veya reçete verisi içermez. `demo_senaryolari.py --md` ile üretilir, elle düzenlemeyin.",
        "> Beklenen sonuçlar gerçek `sut_rules.json` / `ilac_kurallari.json` ile",
        "> `tests/test_demo_senaryolari.py` tarafından doğrulanır.",
        "",
        "## Hazırlık",
        "",
        "```powershell",
        "# DATABASE_URL yalnızca bu terminal oturumunda (değeri dosyaya yazmayın)",
        "python db_init.py",
        "python demo_senaryolari.py            # DEMO-01..10 ekler; tekrar çalıştırmak çift kayıt üretmez",
        "python demo_senaryolari.py --sifirla  # yalnızca DEMO hastalarını silip yeniden yükler",
        "$env:AUTH_AKTIF = \"0\"; $env:ASISTAN_MOD = \"sahte\"",
        "Remove-Item Env:MEDULA_MOD -ErrorAction SilentlyContinue   # MEDULA_MOD=sahte iken DEMO geçmişi okunmaz",
        "python -m uvicorn main:app --reload",
        "```",
        "",
        "- `MEDULA_MOD=sahte` iken analiz hasta geçmişini sahte kaynaktan alır; DEMO hastaları orada yoktur",
        "  (\"Hasta kodu veritabanında bulunamadı\" UYARI). Demo için `MEDULA_MOD`'u tanımlamayın.",
        "- Arayüzde (`/arayuz`) hasta kodunu yazıp geçmişi getirin, diğer alanları tablodaki JSON'dan doldurun;",
        "  ya da JSON'u `/docs` → `POST /api/v1/recete-analiz` → *Try it out* gövdesine yapıştırın.",
        "- Reçete tarihi 2026-12-28 (Pazartesi), teslim 2026-12-29 (Salı); tarihler JSON'da sabit.",
        "- Veritabanındaki geçmiş satırlarında son kullanım tarihi analize taşınmaz; bu yüzden birlikte",
        "  ödenmez senaryosu (6) aynı reçetedeki ilaçla kurulmuştur.",
        "",
        "## Özet",
        "",
        "| # | Hasta kodu | Senaryo | Geçmiş (veritabanı) | Beklenen genel sonuç | Belirleyici kart | Not |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, s in enumerate(SENARYOLAR, start=1):
        gecmis = "; ".join(f"{ad}, {gun} gün" for ad, gun in s["gecmis"])
        kod, durum = s["kart"]
        satirlar.append(f"| {i} | `{s['kod']}` | {s['baslik']} | {gecmis} | **{DURUM_ETIKETI[s['beklenen']]}** | "
                        f"`{kod}`: {DURUM_ETIKETI[durum]} | {s['not']} |")
    satirlar += ["", "## Reçete JSON'ları", ""]
    for i, s in enumerate(SENARYOLAR, start=1):
        satirlar += [f"### {i}. `{s['kod']}`: {s['baslik']}", "",
                     f"Beklenen: **{DURUM_ETIKETI[s['beklenen']]}**", "", "```json",
                     json.dumps(s["recete"], ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(satirlar)


def main(argv=None) -> int:
    ayr = argparse.ArgumentParser(description="SUTGuard AI demo senaryoları (sentetik)")
    ayr.add_argument("--sifirla", action="store_true", help="Yalnızca DEMO-01..10'u silip yeniden yükle")
    ayr.add_argument("--md", action="store_true", help="DEMO_SENARYOLARI.md'yi yeniden yaz (veritabanı gerekmez)")
    args = ayr.parse_args(argv)
    if args.md:
        MD_YOLU.write_text(md_uret() + "\n", encoding="utf-8", newline="\n")
        print(f"Yazıldı: {MD_YOLU.name}")
        return 0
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
    print(f"DEMO: {sayilar['eklenen_hasta']} hasta eklendi, {sayilar['atlanan_hasta']} zaten vardı; "
          f"{sayilar['recete']} geçmiş reçete satırı.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

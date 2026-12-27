# Demo senaryoları (SENTETİK VERİ)

> Bu dosyadaki hastalar, reçeteler ve ilaç geçmişleri **tamamen yapaydır**; gerçek kişi, T.C.
> kimlik no veya reçete verisi içermez. `demo_senaryolari.py --md` ile üretilir, elle düzenlemeyin.
> Beklenen sonuçlar gerçek `sut_rules.json` / `ilac_kurallari.json` ile
> `tests/test_demo_senaryolari.py` tarafından doğrulanır.

## Hazırlık

```powershell
# DATABASE_URL yalnızca bu terminal oturumunda (değeri dosyaya yazmayın)
python db_init.py
python demo_senaryolari.py            # DEMO-01..10 ekler; tekrar çalıştırmak çift kayıt üretmez
python demo_senaryolari.py --sifirla  # yalnızca DEMO hastalarını silip yeniden yükler
$env:AUTH_AKTIF = "0"; $env:ASISTAN_MOD = "sahte"
Remove-Item Env:MEDULA_MOD -ErrorAction SilentlyContinue   # MEDULA_MOD=sahte iken DEMO geçmişi okunmaz
python -m uvicorn main:app --reload
```

- `MEDULA_MOD=sahte` iken analiz hasta geçmişini sahte kaynaktan alır; DEMO hastaları orada yoktur
  ("Hasta kodu veritabanında bulunamadı" UYARI). Demo için `MEDULA_MOD`'u tanımlamayın.
- Arayüzde (`/arayuz`) hasta kodunu yazıp geçmişi getirin, diğer alanları tablodaki JSON'dan doldurun;
  ya da JSON'u `/docs` → `POST /api/v1/recete-analiz` → *Try it out* gövdesine yapıştırın.
- Reçete tarihi 2026-12-28 (Pazartesi), teslim 2026-12-29 (Salı); tarihler JSON'da sabit.
- Veritabanındaki geçmiş satırlarında son kullanım tarihi analize taşınmaz; bu yüzden birlikte
  ödenmez senaryosu (6) aynı reçetedeki ilaçla kurulmuştur.

## Özet

| # | Hasta kodu | Senaryo | Geçmiş (veritabanı) | Beklenen genel sonuç | Belirleyici kart | Not |
|---|---|---|---|---|---|---|
| 1 | `DEMO-01` | UYGUN: doğru branş, uygun ICD-10, doz sınırı içinde | Metformin 1000 mg tablet, 180 gün | **UYARI** | `MAX_GUNLUK_DOZ`: UYGUN | Tüm kurallar UYGUN; genel sonuç yine UYARI çünkü ilaç tanımında ICD/rapor/kutu alanları boş (KONTROL_KAPSAMI). Mevcut kurallarla genel UYGUN çıkan ilaç yok. |
| 2 | `DEMO-02` | UYARI: eczacı kontrolü gereken branş dışı reçete | Metotreksat 2,5 mg tablet, 180 gün | **UYARI** | `HEKIM_BRANS`: UYARI | M06.9'da yetkili branş Romatoloji/FTR; Dahiliye rapora dayalı yazabilir: KESİNTİ değil UYARI. |
| 3 | `DEMO-03` | KESİNTİ RİSKİ: yanlış hekim branşı | Metformin 1000 mg tablet, 120 gün | **KESİNTİ RİSKİ** | `ILAC_BRANS`: KESİNTİ RİSKİ | DPP-4: Endokrinoloji/İç Hastalıkları ya da onların raporu gerekir; rapor yok. |
| 4 | `DEMO-04` | KESİNTİ RİSKİ: uygun olmayan ICD-10 (Z00.0) | Metformin 1000 mg tablet, 90 gün | **KESİNTİ RİSKİ** | `RUTIN_KONTROL_TANISI`: KESİNTİ RİSKİ | Rutin kontrol tanısı tek başına ödenmez, ek tanı yok; ilaç-tanı uyumu da KESİNTİ. |
| 5 | `DEMO-05` | KESİNTİ RİSKİ: statin doz aşımı (rapordaki dozun üstü) | Atorvastatin 20 mg tablet, 180 gün | **KESİNTİ RİSKİ** | `RAPOR_DOZ`: KESİNTİ RİSKİ | Reçete günde 2 tablet, rapor en fazla 1*1. (Yüksek güç + uygunsuz rapor branşı yalnızca UYARI verdiği için doz aşımı seçildi.) |
| 6 | `DEMO-06` | KESİNTİ RİSKİ: birlikte ödenmeyen kombinasyon (DPP-4 + GLP-1) | Metformin 1000 mg tablet, 120 gün | **KESİNTİ RİSKİ** | `BIRLIKTE_ODENMEZ`: KESİNTİ RİSKİ | Aynı reçetede sitagliptin + eksenatid (SUT 4.2.38). Geçmişte olsaydı yalnızca UYARI olurdu. |
| 7 | `DEMO-07` | Geçmişteki ilaç kullanım süresi yetersiz (önceki ilaç şartı) | Metotreksat 2,5 mg tablet, 28 gün | **UYARI** | `HASTA_GECMIS`: UYGUN | İSTENEN KESİNTİ ÇIKMAZ: sut_rules.json 2026.2'de önceki ilaç şartı hiçbir grupta açık değil (GRUP_B'de kapatıldı, DMARD grubu tanımlanınca bağlanacak). Geçmiş okunur, ONCEKI_ILAC kartı üretilmez. |
| 8 | `DEMO-08` | Marka adı (DAPADAP) etkin madde olarak çözülmesi | Metformin 1000 mg tablet, 120 gün | **UYARI** | `ILAC_TANIMSIZ`: UYARI | İSTENEN ÇÖZÜMLEME ÇIKMAZ: sut_rules.json'da ilac_cozumleme.aktif=false; ayrıca EK-4/A tablosu yüklü ve etken_madde_turet.py çalıştırılmış olmalı. Şu an marka hiçbir grupla eşleşmez. |
| 9 | `DEMO-09` | Raporlu ilaç, rapor branşı uygun | Metformin 1000 mg tablet, 120 gün | **UYARI** | `ILAC_BRANS`: UYGUN | Aile hekimi, Endokrinoloji raporuna dayanarak yazabilir: branş UYGUN; genel UYARI yalnızca KONTROL_KAPSAMI. |
| 10 | `DEMO-10` | Raporlu ilaç, rapor branşı uygun değil | Metformin 1000 mg tablet, 120 gün | **UYARI** | `ILAC_BRANS`: UYARI | Rapor branşı listede değil: mevcut kural UYARI üretir (KESİNTİ değil). |

## Reçete JSON'ları

### 1. `DEMO-01`: UYGUN: doğru branş, uygun ICD-10, doz sınırı içinde

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-01",
  "ilac_adi": "Metformin 1000 mg tablet",
  "icd_kodu": "E11.9",
  "hekim_brans": "Dahiliye",
  "doz_semasi": "2*1",
  "recete_gun_sayisi": 30,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 2. `DEMO-02`: UYARI: eczacı kontrolü gereken branş dışı reçete

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-02",
  "ilac_adi": "Adalimumab 40 mg enjektör",
  "icd_kodu": "M06.9",
  "hekim_brans": "Dahiliye",
  "recete_gun_sayisi": 28,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 3. `DEMO-03`: KESİNTİ RİSKİ: yanlış hekim branşı

Beklenen: **KESİNTİ RİSKİ**

```json
{
  "hasta_kodu": "DEMO-03",
  "ilac_adi": "Sitagliptin 100 mg tablet",
  "icd_kodu": "E11.9",
  "hekim_brans": "Aile Hekimliği",
  "rapor_var": false,
  "doz_semasi": "1*1",
  "recete_gun_sayisi": 30,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 4. `DEMO-04`: KESİNTİ RİSKİ: uygun olmayan ICD-10 (Z00.0)

Beklenen: **KESİNTİ RİSKİ**

```json
{
  "hasta_kodu": "DEMO-04",
  "ilac_adi": "Metformin 1000 mg tablet",
  "icd_kodu": "Z00.0",
  "hekim_brans": "Aile Hekimliği",
  "doz_semasi": "2*1",
  "recete_gun_sayisi": 30,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 5. `DEMO-05`: KESİNTİ RİSKİ: statin doz aşımı (rapordaki dozun üstü)

Beklenen: **KESİNTİ RİSKİ**

```json
{
  "hasta_kodu": "DEMO-05",
  "ilac_adi": "Atorvastatin 20 mg tablet",
  "icd_kodu": "E78.0",
  "hekim_brans": "Kardiyoloji",
  "rapor_var": true,
  "rapor_duzenleyen_brans": "Kardiyoloji",
  "rapor_metni": "LDL 195 mg/dl",
  "tahlil_tarihi": "2026-12-01",
  "doz_semasi": "2*1",
  "rapor_gunluk_doz": "1*1",
  "recete_gun_sayisi": 30,
  "rapor_baslangic_tarihi": "2026-10-01",
  "rapor_bitis_tarihi": "2027-09-30",
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 6. `DEMO-06`: KESİNTİ RİSKİ: birlikte ödenmeyen kombinasyon (DPP-4 + GLP-1)

Beklenen: **KESİNTİ RİSKİ**

```json
{
  "hasta_kodu": "DEMO-06",
  "ilac_adi": "Sitagliptin 100 mg tablet",
  "icd_kodu": "E11.9",
  "hekim_brans": "Endokrinoloji",
  "doz_semasi": "1*1",
  "recete_gun_sayisi": 30,
  "ayni_recetedeki_ilaclar": [
    "Eksenatid 10 mcg kalem"
  ],
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 7. `DEMO-07`: Geçmişteki ilaç kullanım süresi yetersiz (önceki ilaç şartı)

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-07",
  "ilac_adi": "Adalimumab 40 mg enjektör",
  "icd_kodu": "M06.9",
  "hekim_brans": "Romatoloji",
  "recete_gun_sayisi": 28,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 8. `DEMO-08`: Marka adı (DAPADAP) etkin madde olarak çözülmesi

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-08",
  "ilac_adi": "DAPADAP 10 MG 28 FILM TABLET",
  "icd_kodu": "E11.9",
  "hekim_brans": "Endokrinoloji",
  "doz_semasi": "1*1",
  "recete_gun_sayisi": 30,
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 9. `DEMO-09`: Raporlu ilaç, rapor branşı uygun

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-09",
  "ilac_adi": "Dapagliflozin 10 mg tablet",
  "icd_kodu": "E11.9",
  "hekim_brans": "Aile Hekimliği",
  "rapor_var": true,
  "rapor_duzenleyen_brans": "Endokrinoloji",
  "doz_semasi": "1*1",
  "recete_gun_sayisi": 30,
  "rapor_baslangic_tarihi": "2026-10-01",
  "rapor_bitis_tarihi": "2027-09-30",
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```

### 10. `DEMO-10`: Raporlu ilaç, rapor branşı uygun değil

Beklenen: **UYARI**

```json
{
  "hasta_kodu": "DEMO-10",
  "ilac_adi": "Dapagliflozin 10 mg tablet",
  "icd_kodu": "E11.9",
  "hekim_brans": "Aile Hekimliği",
  "rapor_var": true,
  "rapor_duzenleyen_brans": "Aile Hekimliği",
  "doz_semasi": "1*1",
  "recete_gun_sayisi": 30,
  "rapor_baslangic_tarihi": "2026-10-01",
  "rapor_bitis_tarihi": "2027-09-30",
  "recete_tarihi": "2026-12-28",
  "teslim_tarihi": "2026-12-29"
}
```


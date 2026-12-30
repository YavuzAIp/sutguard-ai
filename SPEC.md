# SUTGuard AI: Gereksinim Belgesi (SPEC)

Ekip: Yavuz Alp Tarhan (230601060), Metehan Tercanlı (220601073)
Ders: Yazılım Gereksinim Analizi, İzmir Bakırçay Üniversitesi
Kural sürümü: 2026.2 (SUT metni: RG 12/12/2026-33458)

## 1. Amaç

Serbest eczacı, reçeteyi SGK'ya göndermeden önce SUT'a uymayan noktaları gerekçesiyle görür.
Sistem karar destek aracıdır; son karar eczacıya aittir. Kural değerlerinin çoğu eczacı onayı
bekler ve ekranda böyle yazar.

## 2. Kullanıcı ve temel hikâye

**Kullanıcı:** Serbest eczacı ve eczane kalfası.

**Hikâye:** Bir eczacı olarak, reçeteyi teslim etmeden önce tanı, branş ve rapor bilgisini
kontrol etmek istiyorum; böylece SGK kesintisini baştan önlerim.

## 3. Sonuç tanımları

| Sonuç | Anlamı |
|---|---|
| `KESINTI_RISKI` | En az bir kural ihlali var. |
| `UYARI` | İhlal yok, ama eksik bilgi veya yapılamayan kontrol var. |
| `UYGUN` | Çalışan bütün kontroller geçti, eksik kontrol yok. |

Genel sonuç, en ağır karttır.

## 4. Demoda gösterilen kabul kriterleri

Üçü de aynı reçete üzerindedir: Sitagliptin 100 mg, aile hekimi, tip 2 diyabet.

### KK-1: Listede olmayan tanı kodu yakalanır (hata yolu)
- **Verilen:** Reçetede ICD-10 listesinde olmayan `E19.9` kodu var.
- **Eylem:** Eczacı "Analiz et"e basar.
- **Beklenen:** Genel sonuç `KESINTI_RISKI`. `ICD_GECERLILIK` kartı kodu ve düzeltme önerisini gösterir.

### KK-2: Yetkisiz branş, SUT maddesiyle birlikte yakalanır
- **Verilen:** Kod `E11.9` olarak düzeltildi. Reçeteyi aile hekimi yazdı, rapor yok.
- **Eylem:** Eczacı "Analiz et"e basar.
- **Beklenen:** Genel sonuç `KESINTI_RISKI`. `ILAC_BRANS` kartı ihlali ve dayandığı SUT 4.2.38 maddesini yazar.

### KK-3: Uzman raporu riski kaldırır, yapılamayan kontrol gizlenmez
- **Verilen:** Aynı reçeteye, süresi geçerli Endokrinoloji raporu eklendi.
- **Eylem:** Eczacı "Analiz et"e basar.
- **Beklenen:** `ILAC_BRANS` kartı `UYGUN` olur, hiçbir kartta `KESINTI_RISKI` kalmaz. Genel sonuç
  `UYARI` olur ve tek uyarı kartı (`KONTROL_KAPSAMI`) tanımı eksik kontrolleri sayar.

## 5. Diğer kabul kriterleri

| No | Kriter | Beklenen |
|---|---|---|
| KK-4 | Aynı reçetede DPP-4 ve GLP-1 ilacı (ör. sitagliptin + eksenatid) | `KESINTI_RISKI`, SUT 4.2.38 |
| KK-5 | Reçete tarihi, raporun başlangıç ve bitiş tarihleri dışında | `KESINTI_RISKI` |
| KK-6 | Statin raporunda LDL değeri yok | `KESINTI_RISKI` |
| KK-7 | Zorunlu alan eksik | Analiz yapılmaz, HTTP 422 döner |
| KK-8 | Giriş açıkken oturumsuz istek | HTTP 401 |
| KK-9 | Demo hastaları yalnızca sentetik veridir | Gerçek kişi verisi yok |

## 6. Fonksiyonel olmayan gereksinimler

| No | Gereksinim |
|---|---|
| FOG-1 | Kural değerleri kodda değil, sürümlü JSON dosyalarındadır (`sut_rules.json`, `ilac_kurallari.json`). |
| FOG-2 | Onaylanmamış kural, sonuç kartında "eczacı onayı bekliyor" notuyla gösterilir. |
| FOG-3 | Arayüz dış kaynak yüklemez, internetsiz yerelde çalışır. |
| FOG-4 | Test kapsamı %99'un, `rule_engine.py` kapsamı %100'ün altına düşmez. |
| FOG-5 | Medula kullanıcı adı veya şifresi istenmez ve saklanmaz. |

## 7. İzlenebilirlik: kriter, test, demo

| Kriter | Test | Demo adımı |
|---|---|---|
| KK-1 | `tests/test_kabul_kriterleri.py::test_kk1_listede_olmayan_icd_kodu_kesinti_riski` | 1 |
| KK-2 | `tests/test_kabul_kriterleri.py::test_kk2_yetkisiz_brans_raporsuz_kesinti_riski_ve_sut_maddesi` | 2 |
| KK-3 | `tests/test_kabul_kriterleri.py::test_kk3_uzman_raporuyla_risk_kalkar_eksik_kontrol_gizlenmez` | 3 |
| KK-4 | `tests/test_motor_gelistirmeleri.py::test_dpp4_glp1_ayni_recete_kesinti` | yok |
| KK-5 | `tests/test_recete_kurallari.py::test_rapor_suresi` | yok |
| KK-6 | `tests/test_recete_kurallari.py::test_statin_raporda_ldl_yoksa_kesinti` | yok |
| KK-7 | `tests/test_api.py::test_zorunlu_alan_eksik` | yok |
| KK-8 | `tests/test_auth.py::test_auth_aciksa_korumali_uc_noktalar_401` | yok |
| KK-9 | `tests/test_demo_senaryolari.py::test_demo_verisi_sentetik_ve_desene_uygun` | yok |

## 8. Kapsam dışı ve bilinen sınırlar

- Gerçek Medula bağlantısı ve gerçek hasta verisi yoktur.
- Yalnızca diyabet, romatoloji (biyolojik) ve statin grupları ile tek tek tanımlanan ilaçlar denetlenir.
- **Önceki ilaç şartı kapalıdır.** Eski kural romatoloji ilacı için yanlışlıkla diyabet grubunu arıyordu.
  Sürüm 2026.2'de kapatıldı; DMARD ilaç grubu tanımlanınca yeniden açılacak.
- **Marka adıyla yazılan ilaçta ilaç bazlı kurallar çalışmaz** (ör. Galvus). Marka çözümlemesi yazıldı,
  eczacı onayına kadar kapalı. Bu durumda sistem "ilaç bazlı tanım yok" uyarısı verir.

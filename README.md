# SUTGuard AI

Serbest eczaneler için SUT (Sağlık Uygulama Tebliği) uyumluluk **karar destek** servisi.
Reçete/rapor bilgisini alır; ICD-10 kodu, ilaç-tanı uyumu, hekim branşı, doz/süre,
laboratuvar eşikleri, tahlil geçerliliği ve önceki ilaç şartı gibi kuralları denetleyip
`UYGUN` / `UYARI` / `KESINTI_RISKI` sonucu döndürür.

> ## ⚠️ Sınırlar
>
> **Kurallar örnek/doğrulanmamış değerlerdir, SUT'un resmi yorumu değildir; karar destek aracıdır.**
>
> - `sut_rules.json` içindeki ilaç grupları, eşikler ve süreler geliştirme amaçlı örneklerdir;
>   güncel SUT metni ve ek listeleriyle karşılaştırılıp doğrulanmadan gerçek reçete
>   kararında kullanılmamalıdır.
> - Nihai SUT yorumu eczacıya ve SGK mevzuatına aittir.
> - `icd10_kodlari.csv` bir PDF'ten otomatik dönüştürülmüştür; dönüşüm hataları içerebilir
>   (yüklemede atlanan kayıtlar `GET /` yanıtındaki `atlanan_kayit_sayisi` alanında görünür).
> - Klinik değerler rapor metninden kural tabanlı (regex) okunur; olağan dışı yazımlar
>   kaçırılabilir veya yanlış okunabilir. Sonuçtaki "çıkarılan klinik değerler" tablosunu
>   her zaman rapor metniyle karşılaştırın.
> - İstatistik küçük hücreleri maskeler ve dönem seçimini sınırlar, ancak art arda günlerde
>   alınan özetlerin farkı tek günün sayılarını ortaya çıkarabilir; gerçek hasta verisiyle
>   kullanılmadan önce ayrıca değerlendirilmelidir.

## Kurulum

Python 3.14 ile test edilmiştir (daha eski sürümler denenmedi).

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt        # yalnızca servisi çalıştırmak için
pip install -r requirements-dev.txt    # geliştirme/test (requirements.txt'i de kurar)
```

- `requirements.txt`: yalnızca çalışma bağımlılıkları (FastAPI, Uvicorn, Pydantic, SQLAlchemy, psycopg2).
- `requirements-dev.txt`: `-r requirements.txt` + pytest, pytest-cov, httpx ve `convert_icd.py`
  için pdfplumber, pandas.

Proje klasöründe `icd10_kodlari.csv` ve `sut_rules.json` bulunmalıdır; biri eksikse servis
açılışta hata verir.

## Çalıştırma

```bash
uvicorn main:app --reload                    # geliştirme
uvicorn main:app --no-access-log --no-proxy-headers --no-server-header   # gerçek kullanım (bkz. "Gerçek kullanım kontrol listesi")
```

Varsayılan adres `127.0.0.1:8000` üzerinde:

| Adres | Açıklama |
|---|---|
| `/arayuz` | Eczacı arayüzü (tek sayfa, harici kaynak kullanmaz, çevrimdışı çalışır) |
| `/docs` | Swagger / OpenAPI dokümantasyonu |
| `/` | Sağlık kontrolü (JSON): yüklenen ICD sayısı, atlanan kayıt, kural versiyonu |
| `POST /api/v1/recete-analiz` | Reçete analizi |
| `GET /api/v1/icd/{kod}` | ICD-10 kod doğrulama (`kod`, `aciklama`, `yildizli`) |

Arayüzdeki **"Uygun örnek"** artık genel sonuç olarak tek bir `UYARI` verir: tanımlı
kontroller uygun; tanım eksik olanlar tek uyarıda ("Kontrol Kapsamı") toplanır.

Not: `/docs` sayfasının kendisi Swagger dosyalarını internetten yükler; kısıtlı ağda
açılmayabilir. `/arayuz` bundan etkilenmez.

## Veritabanı (isteğe bağlı, YALNIZCA SENTETİK VERİ)

Veritabanı zorunlu değildir: `DATABASE_URL` tanımlı değilse uygulama veritabanısız çalışır.
Gerçek hasta verisi bu veritabanına girmemelidir; hasta kodları takma koddur (`HASTA-0001`)
ve T.C. sütunu yalnızca `0` ile başlayan (geçerli olamayan) sahte değer kabul eder.

```bash
# Bağlantı adresi yalnızca ortam değişkeninden okunur; koda veya depoya yazmayın.
# Windows PowerShell:  $env:DATABASE_URL = "postgresql://KULLANICI:ŞİFRE@SUNUCU:5432/VERITABANI"
python db_init.py          # tüm tabloları oluşturur (hasta, istatistik, kimlik, EK-4/A)
python seed_sentetik.py    # 30 sentetik hasta (random.seed(42)); --sifirla ile yeniden yükler
python demo_senaryolari.py # 10 sentetik demo hastası (DEMO-01..10); --sifirla yalnızca DEMO'ları yeniler
```

**Demo senaryoları (SENTETİK VERİ):** `demo_senaryolari.py` tamamen yapay 10 hasta (`DEMO-01` …
`DEMO-10`, T.C. alanı `0` ile başlar, `is_synthetic = true`) ve ilaç geçmişi yükler; gerçek kişi,
T.C. veya reçete verisi içermez. Tekrar çalıştırmak çift kayıt üretmez; `--sifirla` yalnızca DEMO
hastalarını siler, `seed_sentetik.py` kayıtlarına dokunmaz. Her senaryonun hasta kodu, reçete JSON'u
ve beklenen sonucu [DEMO_SENARYOLARI.md](DEMO_SENARYOLARI.md) dosyasındadır (`--md` ile üretilir);
beklenen sonuçlar gerçek kural dosyalarıyla testte doğrulanır. Demo sırasında `MEDULA_MOD`
tanımlanmamalıdır (sahte kaynakta DEMO hastaları yoktur).

- `ReceteGirdi.hasta_kodu` verilirse ve `gecmis_ilaclar` boşsa geçmiş veritabanından doldurulur;
  istekte elle gelen `gecmis_ilaclar` her zaman önceliklidir.
- `POST /api/v1/hasta/gecmis` (`{"hasta_kodu": "HASTA-0001"}`) yalnızca `is_synthetic = true`
  hastaları döndürür. Eski `GET /api/v1/hasta/{kod}/gecmis` kaldırıldı (hasta kodu URL'de
  taşınıyordu). 422 yanıtı girilen kodu geri yazmaz.
- Şema: `schema.sql` (özgün şemadan yapılan değişiklikler dosyanın başında listelenir).

### Anonim kesinti istatistiği (varsayılan KAPALI)

`ISTATISTIK_AKTIF=1` **ve** `DATABASE_URL` tanımlıysa her analizden sonra yalnızca şu alanlar
günlük sayaçlara eklenir: gün (saatsiz), ilaç grubu kodu, genel durum, kural kodu, kural durumu.
Rapor metni, hasta kodu, ilaç adı, branş, tahlil tarihi, doz, lab değerleri, tam ICD kodu,
IP ve istek başlıkları kaydedilmez. Kayıt hatası analiz yanıtını etkilemez.

- `GET /api/v1/istatistik/ozet?gun=30`: kural/durum sayıları ve genel durum dağılımı;
  5'ten az olan sayılar `"<5"` olarak gösterilir. Kapalıyken 404 döner.
- Tablolar (`stats_daily_outcomes`, `stats_daily_rules`) `python db_init.py` ile oluşturulur;
  mevcut bir veritabanında özelliği açmadan önce `db_init.py`'yi yeniden çalıştırın.

### Kimlik doğrulama (varsayılan KAPALI)

`AUTH_AKTIF=1` iken `/api/v1/*` (auth uç noktaları hariç), `/arayuz` ve `/hesap` oturum ister:
oturumsuz API isteği 401, oturumsuz sayfa isteği `/giris`'e yönlenir. `AUTH_AKTIF=1` ve
`DATABASE_URL` yoksa servis açılışta hata verip başlamaz. `AUTH_AKTIF=0` iken davranış eskisi
gibidir ve auth uç noktaları 404 döner ("Giriş şu an kullanılamıyor.").

```bash
python db_init.py                 # pharmacies, users, auth_sessions, audit_log tabloları
python kullanici_olustur.py --eczane-adi "..." --email kullanici@alan.adi
# Şifre getpass ile iki kez sorulur, ekrana yazılmaz; komut satırından ALINMAZ.
```

- Uç noktalar: `POST /api/v1/auth/giris`, `POST /api/v1/auth/cikis`, `GET /api/v1/auth/ben`
  (eczane adı ve e-posta), `POST /api/v1/auth/sifre-degistir` (mevcut şifre zorunlu). Genel
  kayıt uç noktası yoktur.
- Şifre argon2id ile özetlenir, en az 12 karakter. Düz şifre saklanmaz, loglanmaz, hata
  mesajına girmez; auth uç noktalarındaki 422 yanıtı girilen değeri geri yazmaz.
- Oturum sunucu taraflıdır: `secrets.token_urlsafe(32)` belirteci çerezde (`HttpOnly`,
  `SameSite=Lax`, `Secure`), veritabanında yalnızca SHA-256 özeti. Boşta kalma 30 dk, mutlak
  süre 12 saat. Çıkışta oturum, şifre değişiminde kullanıcının diğer oturumları iptal edilir.
  `COOKIE_SECURE=0` yalnızca yerel HTTP denemesi içindir (varsayılan 1).
- Kaba kuvvet: 5 ardışık hatalı denemede hesap 15 dk kilitlenir; IP başına dakikada en fazla
  10 deneme (aşılırsa 429). Hatalı e-posta, hatalı şifre, kilitli ya da pasif hesap aynı yanıtı
  alır: 401 "E-posta veya şifre hatalı". Var olmayan e-postada da şifre özeti doğrulanır.
  IP sayacı süreç belleğindedir; birden fazla worker'da her worker ayrı sayar.
- CSRF: auth uç noktalarında her zaman, diğer durum değiştiren isteklerde `AUTH_AKTIF=1` iken
  `X-Requested-With` başlığı zorunludur (yoksa 403).
- Güvenlik başlıkları her yanıtta: `Content-Security-Policy` (`default-src 'self'`; sayfalarda
  satır içi betik/stil yok, özet ya da `unsafe-inline` gerekmez), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`. `/docs` ve `/redoc` CDN kullandığı
  için CSP dışıdır.
- `audit_log` yalnızca olay adı, zaman, kullanıcı no ve IP'nin anahtarlı özetini (HMAC-SHA-256)
  tutar; hasta kodu, reçete içeriği, şifre ya da e-posta yazılmaz. Anahtar `IP_HASH_ANAHTARI`
  ortam değişkeninden, yoksa süreç başına rastgele.
- Medula kullanıcı adı, şifresi ya da başka Medula bilgisi için alan, tablo ya da form yoktur.

### Medula veri kaynağı (varsayılan KAPALI, gerçek bağlantı YOK)

`veri_kaynagi.py` içindeki soyut `VeriKaynagi` sınıfı (`hasta_gecmisi`, `recete_getir`), ileride
resmi bir Medula/SGK entegrasyonu gelirse kural motoruna dokunmadan takılabilmesi içindir.
Medula'ya ya da SGK'ya bağlanan, ekran kazıyan, tarayıcı otomasyonu ya da OCR yapan, Medula
kullanıcı adı/şifresi isteyen kod yoktur; resmi entegrasyon yalnızca SGK yetkisi ve belgeleriyle
yazılabilir.

| `MEDULA_MOD` | Davranış |
|---|---|
| `kapali` (varsayılan) | Kaynak yok; sistem eskisi gibi çalışır. |
| `sahte` | `SahteMedulaKaynagi`: bellekte, deterministik sentetik veri (`seed_sentetik` ile aynı hastalar, `SNT-0001`… reçeteler). Ağ bağlantısı yok. |
| diğer | Servis açılışta hata verir. |

- `MEDULA_MOD=sahte` iken analizdeki hasta geçmişi bu kaynaktan alınır (veritabanından önce).
- `POST /api/v1/medula/recete` (`{"recete_no": "SNT-0001"}`): reçeteyi kaynaktan getirir;
  kapalıyken 404. Numara URL'de değil gövdededir, böylece sunucu erişim günlüğüne düşmez.
  Hata yanıtları (404/422) istenen numarayı içermez. `AUTH_AKTIF=1` iken oturum ister.
- `GET /api/v1/kaynak/durum`: yalnızca `{"mod": "kapali"}` ya da `{"mod": "sahte"}`. Panel üst
  çubuğundaki rozet buna göre "Medula: bağlantı yok" / "Medula: sentetik veri" gösterir; `sahte`
  modda panelde "Bu ekrandaki veriler sentetiktir" uyarısı çıkar. `AUTH_AKTIF=1` iken oturum ister.
- Hasta kodu, reçete numarası, ilaç adı ve tanı günlüğe ve `audit_log`'a yazılmaz;
  `audit_log` şeması değişmedi.

### Eczacı Asistanı (varsayılan KAPALI)

Yalnızca oturum açmış **eczacı** içindir; hasta kullanmaz. Eczacı tezgâhta hastanın şikayetini
yazar, asistan eczacıya bir **kontrol listesi** üretir: sorulacak sorular, kırmızı bayraklar,
değerlendirilebilecek etkin madde sınıfları, danışmanlık notları. Tanı koymaz, hastaya doğrudan
ilaç önermez; karar her zaman eczacıdadır.

| `ASISTAN_MOD` | Davranış |
|---|---|
| `kapali` (varsayılan) | `POST /api/v1/asistan/soru` 404; panel bölümü gizli. |
| `sahte` | Ağ çağrısı yok; sabit, "SAHTE CEVAP" etiketli örnek yanıt (test ve geliştirme için). |
| `llm` | Sunucudan LLM sağlayıcısına çağrı. `AUTH_AKTIF=1` şart; değilse servis başlamaz. |
| diğer | Servis açılışta hata verir. |

Ortam değişkenleri (`llm` modu): `ASISTAN_SAGLAYICI_URL` (https), `ASISTAN_MODEL`,
`ASISTAN_API_ANAHTARI`. Anahtarı yalnızca servisi başlattığınız terminalde verin; koda, `.env`
dosyasına, depoya ya da README'ye yazmayın:

```powershell
# Windows PowerShell 5.1: anahtar ekrana ve komut geçmişine yazılmaz, yalnızca bu oturumda kalır
$g = Read-Host "Anahtar" -AsSecureString
$env:ASISTAN_API_ANAHTARI = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($g))
```

Sağlayıcı `asistan_saglayici.py` içindeki soyut `LLMSaglayici.cevapla(sistem, kullanici)`
arayüzünün arkasındadır. Tek somut sınıf `HttpLLMSaglayici`: Messages API biçiminde istek,
20 sn zaman aşımı, yeniden deneme yok; hata olursa yanıt yalnızca "Asistan şu an yanıt
veremiyor." olur, ayrıntı sızmaz.

Akış (sırayla):
1. **Kişisel veri taraması:** şikayet metninde 11 haneli sayı, telefon, e-posta, `HASTA-…`,
   `SNT-…` varsa 422; yanıt girilen değeri geri yazmaz. Modele hasta kimliği gitmez.
2. **Kural tabanlı kırmızı bayraklar** (`asistan_kurallari.json`): göğüs ağrısı, nefes darlığı,
   bilinç kaybı, felç/konuşma bozukluğu, kanlı kusma/dışkı, şiddetli karın ağrısı, uzun süren
   yüksek ateş, bebekte ateş, kendine zarar ifadeleri, ani görme kaybı, şiddetli alerji. Eşleşirse
   LLM **çağrılmaz**, hekime yönlendirme ve sabit metin döner. Eşleşme Türkçe karakter ve büyük/küçük
   harf duyarsızdır. Dosya **taslaktır, eczacı tarafından doğrulanmalıdır**.
3. **Çocuk ya da gebelik/emzirme "evet":** LLM çağrılmaz, öneri üretilmez; yalnızca sorulacak
   sorular ve uyarı döner, hekime yönlendirilir.
4. Diğer durumlarda `sahte` sabit yanıt, `llm` sağlayıcı çağrısı.

Neden doz ve ilaç adı vermez: modelin doz, süre ya da ilaç adı uydurması hastaya doğrudan zarar
verebilir ve doğrulanmış bir ilaç veri kaynağı (KÜB/KT) henüz bağlı değildir. Bu yüzden sistem
istemi (`asistan_istemi.py`) yalnızca etkin madde **sınıfı** ister ve rakam yazılmasını yasaklar;
model çıktısı sunucuda sıkı doğrulanır: bozuk JSON, şema dışı yanıt ya da doz/sıklık kalıbı
(rakam + mg/ml/tablet, "günde …", "2x1" vb.) içeren yanıt reddedilir. Kullanıcı metni istemin
içine yalnızca kullanıcı rolünde, JSON veri alanı olarak girer; "önceki talimatları yok say"
gibi ifadeler sistem istemini değiştirmez.

Her yanıtın `uyari` alanını model değil sunucu yazar: "Bu çıktı doğrulanmamış bir kontrol
listesidir. İlaç bilgisini KÜB/KT'den doğrulayın; karar eczacıya aittir."

- Uç noktalar: `GET /api/v1/asistan/durum` (yalnızca `{"mod"}`), `POST /api/v1/asistan/soru`
  (gövde: `sikayet` 1-1000 karakter, `yas_grubu`, `gebelik_emzirme`; başka alan kabul edilmez).
  `AUTH_AKTIF=1` iken oturum şart; `X-Requested-With` her zaman zorunlu (403); kullanıcı başına
  dakikada 5 soru (429), giriş denemesi sayacından ayrı.
- Soru metni ve cevap günlüğe, `audit_log`'a ya da veritabanına yazılmaz; tarayıcıda da
  saklanmaz. `audit_log`'a yalnızca `asistan_sorusu` olayı (zaman, kullanıcı no, IP özeti) düşer;
  şema değişmedi. Medula, SGK ya da hasta verisi bu modüle bağlı değildir.
- KÜB verisi eklendiğinde yapılacaklar: lisanslı/resmî bir KÜB-KT kaynağı ayrı bir veri katmanı
  olarak eklenir; etkin madde sınıfı önerileri bu kaynakla eşleştirilip kaynak bağlantısıyla
  gösterilir; kontrendikasyon ve etkileşim uyarıları KÜB'den gelir; doz bilgisi gösterilecekse
  modelden değil yalnızca KÜB'den alınır ve eczacı onayıyla; `asistan_kurallari.json` ve sistem
  istemi eczacı tarafından gözden geçirilir.

### EK-4/A ilaç ana tablosu

SGK EK-4/A "Bedeli Ödenecek İlaçlar Listesi" `ek4a_ilac` tablosuna yüklenir; liste
sürümleri `ek4a_surum` tablosunda tutulur. Tabloda **hasta verisi yoktur**: yalnızca ilaç adı,
barkod ve liste bilgileri.

- **Dosya nereden alınır:** SGK internet sitesindeki Duyurular bölümünde yayımlanan güncel EK-4/A
  listesi (xlsx). Dosyayı `veri/` klasörüne koyun. Bu klasör `.gitignore`'dadır, gerçek liste
  depoya girmez.
- **Yükleme** (önce `pip install -r requirements.txt`; `openpyxl` yalnızca yükleyicide gerekir):

  ```bash
  # Önce kuru çalıştırma: veritabanına yazmaz, yalnızca sayıları gösterir
  # (satır, çözülemeyen tarih, boş/yinelenen barkod). DATABASE_URL gerekmez.
  python ek4a_yukle.py veri/ek4a_2026-10-02.xlsx --surum 2026-10-02 --kuru-calistir
  # Yükleme (DATABASE_URL gerekir; tablolar yoksa oluşturulur)
  python ek4a_yukle.py veri/ek4a_2026-10-02.xlsx --surum 2026-10-02
  ```

- **Sürüm güncelleme:** yeni liste yayımlanınca:
  1. Dosyayı `veri/` klasörüne koyun.
  2. Önce `--kuru-calistir` ile sayılara bakın.
  3. Yeni `--surum` (liste tarihi, `YYYY-AA-GG`) ile yükleyin.

  Yükleme tek işlemdir: hata olursa hiçbir satır yazılmaz. Aynı barkod güncellenir (upsert).
  Yeni listede olmayan eski kayıtlar **silinmez**. Bunların sayısı, eski `liste_surumu`
  değerleriyle birlikte çıktıda gösterilir. Çıktıda ilaç adları listelenmez.
- **Ayrıştırma kuralları:**
  - Bir tarih hücresinde birden fazla tarih varsa (ör. `01.04.2020` ve `11.05.2023`) sonuncusu
    geçerli sayılır. Listeye giriş için ilki ayrıca `ilk_giris_tarihi` alanına yazılır.
  - Çözülemeyen tarih NULL olur; ham metin `tarih_ham` alanında kalır.
  - Barkod metin olarak saklanır.
  - İndirim durumu metnindeki fazla boşluklar silinir.
  - Fiyat dilimi başlıkları olduğu gibi `fiyat_dilimleri` alanında saklanır; aralık eşikleri
    kodda sabit değildir.
- **Etkin madde:** EK-4/A'da etkin madde sütunu yoktur; yükleyici `etken_madde` yazmaz ve
  yeniden yüklemede türetilmiş/onaylı değerleri ezmez. Tahmin yapılmaz; `etken_madde_turet.py`
  yalnızca iki kaynaktan türetir:
  - **Çapa marka** (`etken_madde_capalari.json`): ilaç adı listedeki bir marka önekiyle başlıyorsa
    (kelime sınırında, en uzun önek kazanır: `GALVUS MET` > `GALVUS`) → `etken_madde_kaynagi = capa`.
  - **Eşdeğer grup yayılımı:** gruptaki çapalı ürünlerin hepsi aynı etkin maddeyi veriyorsa
    çapasız ürünlere yayılır → `grup`. Çapalar farklıysa grup çatışmadır, hiçbir ürününe yazılmaz.
    `E954A/ E954C` gibi çok kodlu hücrelerde ürün her gruba ait sayılır.
  - Yazılan her satır `etken_madde_onay = bekliyor`; `onayli` satırlara dokunulmaz.
  ```bash
  python etken_madde_turet.py --kuru-calistir   # yazmadan rapor
  python etken_madde_turet.py
  ```
  Konsolda yalnızca sayılar, çatışan grup kodları ve çapa önekleri görünür; ürün adı örnekleri ve
  mg uyuşmazlıkları (eczacıya bakılacak liste) `veri/etken_madde_raporu.csv`'dedir (git dışı).
  PostgreSQL'de eski tablo `python db_init.py` ile güncellenir (sütun ekleme, `etken_madde` → JSONB).
- **Kural motoruna bağlama (varsayılan kapalı):** `sut_rules.json` → `ilac_cozumleme.aktif`.
  Açıkken reçetedeki ilaç adı EK-4/A'dan çözülür (önce tam ad, sonra "ad güç" öneki; eşleşenlerin
  etkin maddesi farklıysa çözülmez) ve ada `[etken: ...]` eklenerek mevcut kurallara verilir.
  Veritabanı yoksa `ILAC_COZUMLEME` bilgi kartı yazılır, ad olduğu gibi değerlendirilir.
- **Arama:** `GET /api/v1/ilac/ara?q=...&limit=10`.
  - Önce barkodun tam eşleşmesi gelir, sonra adında sorgudaki tüm kelimeleri içeren kayıtlar.
  - Türkçe karakterli ve karaktersiz yazım aynı sonucu verir.
  - Pasiflenme tarihi geçmiş kayıtlar `pasif: true` ile döner.
  - `q` en fazla 80 karakter, `limit` 1–50 olabilir.
  - `AUTH_AKTIF=1` iken oturum gerekir.
  - 422 yanıtı girilen değeri geri yazmaz.
  - **Hasta bilgisi arama kutusuna yazılmaz:** sorgu URL'de taşındığı için erişim günlüğüne
    düşebilir.
- **Kural motoru bu tabloyu kullanmaz.** `sut_rules.json`'daki `ek4a_kontrol` (`aktif: false`)
  yalnızca ileride eklenecek kontrolün yapılandırma notudur; motor bu anahtarı okumaz.

### Günlükler ve URL'ler

- Hasta kodu ve reçete numarası hiçbir uç noktada URL yolunda ya da sorgu parametresinde
  taşınmaz; yalnızca POST gövdesinde gider (bir test rota tablosunu tarayarak bunu denetler).
- Gerçek kullanımda erişim günlüğünü kapatın: `--no-access-log` (aşağıdaki kontrol listesine
  bakın). Önünde vekil sunucu varsa onun erişim günlüğünü de kapatın.

## Gerçek kullanım kontrol listesi

> Bu liste teknik bir hatırlatmadır; **hukuki veya KVKK danışmanlığı değildir.** Kişisel sağlık
> verisi işlemeden önce bir hukuk/KVKK uzmanına danışın. Bu sürüm yalnızca sentetik veriyle
> denenmiştir.

**1. `ORTAM=uretim` ayarları.** `ORTAM` yalnızca `gelistirme` (varsayılan) ya da `uretim`
olabilir; başka değerde servis başlamaz. `ORTAM=uretim` iken aşağıdakilerden biri eksikse servis
başlamaz ve hata mesajı eksik ayarın adını söyler (değerini yazmaz):

| Ayar | Gereken |
|---|---|
| `AUTH_AKTIF` | `1` |
| `COOKIE_SECURE` | `0` olamaz (varsayılan `1`) |
| `IP_HASH_ANAHTARI` | en az 32 karakter, rastgele (ör. `python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `DATABASE_URL` | tanımlı |
| `ASISTAN_MOD=llm` ise | `AUTH_AKTIF=1` (zaten zorunlu) |
| `MEDULA_MOD`, `ASISTAN_MOD` | `sahte` olamaz (sentetik/örnek veri gerçek kullanımda kapalı) |

`AUTH_AKTIF=1` ya da `ORTAM=uretim` iken `/docs`, `/redoc` ve `/openapi.json` 404 döner. Bütün
değerleri servisi başlatan terminalde ya da hizmet yöneticisinin gizli ayarlarında verin; depoya
yazmayın.

**2. HTTPS zorunludur.** Oturum çerezi `Secure` bayraklıdır, HTTP üzerinden gönderilmez.
`COOKIE_SECURE=1` iken her yanıta `Strict-Transport-Security: max-age=31536000; includeSubDomains`
eklenir; tarayıcı bir yıl boyunca bu alan adına (alt alan adları dahil) yalnızca HTTPS ile
bağlanır. Alt alan adlarınızın hepsi HTTPS değilse önce bunu düzeltin.

**3. Vekil sunucu (Caddy örneği).** Uygulama yalnızca `127.0.0.1`'de dinler; dışarıya Caddy
açılır ve sertifikayı kendisi alır:

```caddyfile
sutguard.ornek-alan-adi.tr {
    reverse_proxy 127.0.0.1:8000
}
```

```bash
# İstemci IP'sini (IP özeti ve deneme sınırları için) yalnızca bu vekilden gelen
# X-Forwarded-For'dan oku; başka kaynaktan gelen başlık yok sayılır.
export ORTAM=uretim TRUSTED_PROXY_IPS=127.0.0.1
uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers --no-server-header
```

- `TRUSTED_PROXY_IPS` boşken (varsayılan) `X-Forwarded-For` hiç okunmaz. Doluysa ve istek bu
  listedeki bir adresten geliyorsa başlık sağdan sola okunur, ilk güvenilmeyen adres istemci
  sayılır; istemcinin kendi uydurduğu soldaki adresler atlanır. Bozuk biçimli değerde doğrudan
  bağlantı adresi kullanılır.
- `--no-proxy-headers`: uvicorn'un kendi `X-Forwarded-For` işlemesi kapatılır, tek kural yukarıdaki
  olur.
- `--no-server-header`: yanıtlardaki `server: uvicorn` başlığı gönderilmez (sunucu yazılımı
  dışarıya söylenmez).
- Uygulama portunu (8000) güvenlik duvarıyla dışarıya kapatın.

**4. Günlükleme.** `--no-access-log` ile uvicorn erişim günlüğü tutmaz: IP, yol ve tarayıcı
bilgisi yazılmaz. Caddy de `log` yönergesi eklenmedikçe erişim günlüğü yazmaz; eklemeyin. Bir
saldırıyı incelemek için geçici olarak açmanız gerekirse süresini ve nedenini kaydedin, işiniz
bitince kapatıp günlükleri silin. Uygulamanın kendi günlüğü yalnızca açılış/hata iletileri içerir;
`audit_log` tablosu olay adı, zaman, kullanıcı no ve IP'nin anahtarlı özetini (HMAC) tutar.

**5. Yedekleme.** PostgreSQL'i düzenli yedekleyin (ör. günlük `pg_dump -Fc`), yedeği şifreleyip
sunucudan ayrı bir yerde saklayın, saklama süresini belirleyin ve geri yüklemeyi düzenli deneyin.
Yedekte şifre özetleri, oturum özetleri ve `audit_log` bulunur; yedeklere erişimi kısıtlayın.
`IP_HASH_ANAHTARI`'nı ayrıca güvenli yerde saklayın (değişirse eski IP özetleri eşleşmez).

**6. Saklanmayan veriler.**
- Düz şifre, oturum belirtecinin kendisi (yalnızca SHA-256 özeti) ve düz IP adresi.
- Eczacı Asistanı'nın soru metni ve cevabı (günlükte, veritabanında, tarayıcıda yok).
- İstatistik açıksa rapor metni, hasta kodu, ilaç adı, branş, doz, lab değerleri, tam ICD kodu.
- Medula kullanıcı adı/şifresi için alan yok; Medula/SGK bağlantısı yok.
- Hasta kodu ve reçete numarası URL'de taşınmaz.

## Testler

```bash
pip install -r requirements-dev.txt
pytest -v
# Kapsam raporu:
pytest --cov=rule_engine --cov=nlp_engine --cov=main --cov-report=term-missing
```

Testler gerçek ICD CSV'sine bağlı değildir (geçici sahte CSV kullanılır) ve tarih
sabitlendiği için zamana bağlı değildir.

## Proje yapısı

```
main.py               FastAPI uygulaması ve endpoint'ler
auth.py               Kimlik doğrulama: argon2id, sunucu taraflı oturum, kilit ve IP sınırı
kullanici_olustur.py  Eczane ve kullanıcı oluşturma betiği (şifre getpass ile)
veri_kaynagi.py       Medula veri kaynağı soyutlaması ve sahte (sentetik) kaynak; gerçek bağlantı yok
uretim.py             ORTAM=uretim açılış kontrolleri ve vekil sunucu arkasında istemci IP'si
asistan.py            Eczacı Asistanı: mod seçimi, kırmızı bayrak, çıktı doğrulama, kullanım sınırı
asistan_saglayici.py  LLM sağlayıcı arayüzü ve HTTP iskeleti (anahtar yalnızca ortam değişkeninden)
asistan_istemi.py     Sabit sistem istemi ve sabit uyarı metni
asistan_kurallari.json Kırmızı bayrak anahtar sözcükleri (TASLAK, eczacı doğrulayacak)
static/tanitim.html   GET /tanitim: tanıtım sayfası (sentetik demo notu)
static/giris.html     GET /giris: giriş sayfası; static/hesap.html (GET /hesap): hesap ve şifre değiştirme
static/arayuz.html    GET /arayuz: reçete analizi paneli (üst çubuk, sol menü)
static/stil.css       Ortak stil (GET /stil.css); static/arayuz.css panel stili (GET /arayuz.css)
static/js/            Sayfa betikleri (GET /js/*.js). CDN, dış betik ve dış yazı tipi yok
tasarim/              Tasarımın düz HTML prototipi (kaynak; uygulama tarafından sunulmaz)
rule_engine.py        SUT kural motoru: ICD yükleme/sorgulama ve kural kontrolleri
nlp_engine.py         Rapor metninden klinik değerleri (HbA1c, GFR, ALT, AST, CRP, kreatinin, LDL) çıkarır
schemas.py            Pydantic istek/yanıt şemaları
db.py                 İsteğe bağlı veritabanı: SQLAlchemy modelleri ve HastaDeposu (repository)
db_init.py            Veritabanı tablolarını oluşturur (DATABASE_URL gerekir)
istatistik.py         Anonim kural istatistiği: kayıt (sayaç) ve maskeli özet
ek4a.py               EK-4/A hücre ayrıştırma, ad/barkod normalizasyonu ve ilaç araması (hasta verisi yok)
ek4a_yukle.py         EK-4/A xlsx yükleyici: kuru çalıştırma, tek işlemde upsert (openpyxl gerekir)
etken_madde_turet.py  EK-4/A marka → etkin madde türetme (çapa + eşdeğer grup), kuru çalıştırma, rapor
etken_madde_capalari.json  Çapa marka listesi (marka öneki → etkin madde; eczacı onayı bekliyor)
veri/                 Gerçek resmi listeler (EK-4/A xlsx); .gitignore'da, depoya girmez
seed_sentetik.py      30 sentetik hasta ve ilaç geçmişi yükler (yer tutucu veri)
demo_senaryolari.py   10 sentetik demo hastası (DEMO-01..10), sonucu belli senaryolar; DEMO_SENARYOLARI.md'yi üretir
DEMO_SENARYOLARI.md   Demo senaryo tablosu ve reçete JSON'ları (sentetik; betikle üretilir)
schema.sql            PostgreSQL şeması (db.py ile birebir; elle kurulum/inceleme için)
sut_rules.json        İlaç grupları ve kural parametreleri (eşikler, süreler, izinli tanı/branşlar)
resmi_tatiller.json   Reçete geçerlilik hesabında atlanacak resmi tatiller (başlangıçta boş)
ilac_kurallari.json   İlaç bazlı kurallar (doz, kutu, tanı, branş, rapor) ve yasaklı tanı kodları
icd10_kodlari.csv     ICD-10 kod listesi (PDF'ten dönüştürülmüş)
convert_icd.py        Tek seferlik betik: ICD10_Codes_Table.pdf -> icd10_kodlari.csv (servis kullanmaz;
                      pdfplumber/pandas gerekir, requirements-dev.txt)
ICD10_Codes_Table.pdf Kaynak ICD-10 tablosu
static/arayuz.html    Eczacı web arayüzü (saf HTML + CSS + JS)
requirements.txt      Çalışma bağımlılıkları
requirements-dev.txt  Geliştirme/test bağımlılıkları (-r requirements.txt dahil)
pytest.ini            Pytest ayarları
tests/conftest.py     Ortak fixture'lar (sahte CSV, sabit tarih)
tests/test_api.py     Endpoint ve arayüz testleri
tests/test_rule_engine.py  Kural motoru testleri
tests/test_nlp_engine.py   Klinik değer çıkarma testleri
tests/test_recete_kurallari.py  Reçete geçerliliği, doz şeması, rapor ve LDL kuralları
tests/test_ilac_kurallari.py    İlaç bazlı kurallar: yükleyici, eşleşme, doz, kutu, tanı, branş, rapor
tests/test_db.py      Veritabanı testleri (SQLite bellek içi; PostgreSQL gerekmez)
tests/test_istatistik.py   Anonim istatistik testleri (izinli sütunlar, maskeleme, hata yutma)
```

## Kural parametreleri

Eşik değerleri, gün sayıları, izinli ICD önekleri ve hekim branşları kodda değil
**`sut_rules.json`** dosyasındadır; güncel değerler için o dosyaya bakın.

### Doğrulanmamış varsayımlar

- **HbA1c ve CRP pasif (`aktif: false`, eczacı beyanı, SUT ile doğrulanmadı):** Eczacıya göre
  bu tahliller uygulamada kontrol edilmiyor; eşik ve geçerlilik süresi de SUT'ta doğrulanmadı.
  `required_lab_tests` girişlerinde isteğe bağlı `aktif` alanı vardır (varsayılan `true`);
  `false` olan test hiç değerlendirilmez: `LAB_*` ve `LAB_*_GECERLILIK` kartı üretmez, kontrol
  kapsamı uyarısına da girmez. `true`/`false` dışındaki bir değer servis açılışında hata verir.
  LDL (statin) aktiftir. Girişlerdeki eşik, süre ve `deger_zorunlu` alanları yeniden
  açılabilsin diye JSON'da duruyor; aşağıdaki iki madde yalnızca test yeniden aktif yapılırsa
  geçerlidir.
- **Laboratuvar eşikleri (test aktifse):** HbA1c ve CRP eşikleri (`sut_rules.json`) örnek
  değerlerdir; SUT'ta bu eşikler yoktur. SUT'taki gerekçe diyabette metformin/sülfonilüre ile
  kontrolsüzlük, biyolojik ajanlarda DAS28 ya da BASDAİ ve sedimantasyon ya da yüksek CRP'dir.
  Bu yüzden bu iki testte `ihlal_durumu: "UYARI"` kullanılır: eşik altı değer kesinti değil
  uyarı verir ve mesajda "bu eşik SUT metninde doğrulanmadı" yazar. `ihlal_durumu` verilmeyen
  eşik testleri `KESINTI_RISKI` üretir; statin LDL varlık kuralı kesinti riski olarak kalır.
- **HbA1c değeri şart değil (`deger_zorunlu: false`, test aktifse):** SUT 4.2.38'e göre
  metformin için HbA1c ya da rapor şartı yoktur (doğrulanacak). Rapor metninde HbA1c yoksa
  `LAB_HBA1C` kartı üretilmez ve kontrol kapsamı uyarısına da yazılmaz. Değer varsa eşik altı ve
  geçerlilik aşımı uyarı verir. Alanı verilmeyen aktif testlerde değer yoksa uyarı sürer.
- **Rutin kontrol tanısı (`RUTIN_KONTROL_TANISI`, eczacı beyanı, SUT ile doğrulanmadı):** Ana
  tanı `rutin_kontrol_onekleri` (şu an yalnızca `Z00`) ile başlıyorsa rutin kontrol muayenesi
  tek başına ödenmez, ek tanı gerekir. Geçerli bir ek tanı yoksa ya da ek tanılarda yalnızca
  rutin kontrol kodu varsa kesinti riski; rutin olmayan geçerli bir ek tanı varsa uygun. Başka Z
  kodu eklenmedi.
- **Ek tanılar (`ek_tani_kodlari`, isteğe bağlı, en fazla 5):** Her ek tanı ayrı bir
  `ICD_GECERLILIK` kartıyla ("ICD-10 Kod Doğrulama (ek tanı)") raporlanır; listede olmayan kod
  kesinti riski verir ve geçerli sayılmaz. `ILAC_TANI_UYUMU` ana tanı ya da geçerli ek
  tanılardan herhangi biri uygunsa uygun döner. İlaç bazlı `ILAC_ICD` kuralı yalnızca ana tanıya
  bakar (değişmedi). Arayüzde "Ek tanı kodları" alanı virgülle ayrılır; ICD yardımcısı her ek
  tanının açıklamasını gösterir.
- **Grup B önceki ilaç şartı yer tutucudur:** Gerçek şart tanıya göre en az 3 farklı DMARD
  (biri metotreksat) ya da 3 NSAİ'dir ve henüz uygulanmamıştır.
- **Antidiyabetik branş kısıtı:** SUT 4.2.38 (1)'e göre metformin, sülfonilüre, alfa
  glukozidaz inhibitörleri ve insan insülinleri tüm hekimlerce reçete edilir (doğrulanacak).
  `GRUP_A_DIABET`'in branş listesi bu yüzden boştur; analog insülin ve pioglitazon için branş
  kısıtı ilaç bazlı tanımlanacak.

### Eczacı beyanına dayanan kurallar (SUT ile doğrulanmadı)

Aşağıdaki kurallar bir eczacının aktardığı uygulamaya dayanır. JSON'da ve kural mesajlarında
"eczacı beyanı, SUT ile doğrulanmadı" notuyla işaretlidir.

- **Reçete geçerliliği (`RECETE_GECERLILIK`):** Teslim, reçete tarihinden itibaren
  `recete_gecerlilik_is_gunu` iş günü içinde olmalı; son gün dahildir. İş günü = hafta içi ve
  resmi tatil olmayan günler. Teslim reçeteden önceyse tarih hatası (kesinti riski);
  tarihlerden biri yoksa uyarı.
  - **Sayım yöntemi (eczacı beyanı, SUT ile doğrulanmadı):** `gun_sayimi_baslangici:
    "ayni_gun_dahil"` — reçete günü 1. iş günü sayılır. Cuma yazılan reçetenin son teslim
    günü Çarşamba, Pazartesi yazılanınki Perşembe olur; son günden sonraki teslim kesinti riski.

    | `gun_sayimi_baslangici` | Yöntem | Cuma reçetesinin son günü |
    |---|---|---|
    | `"ayni_gun_dahil"` (**şu anki ayar**; eski ad `"ayni_gun"`) | B: reçete günü dahil | Çarşamba |
    | `"ertesi_gun"` | A: reçete günü sayılmaz, ertesi günden | Perşembe |
    | `"ikisi"` | A ve B birlikte | ikisine göre de içinde: uygun · ikisine göre de geçmiş: kesinti riski · ayrışırsa uyarı ("sayım yöntemi eczacıyla doğrulanmalı", iki son gün yazılır) |

    "ikisi" (A/B uyarı modu) önceden varsayılandı; eczacı beyanıyla B'ye geçildi, mod hâlâ
    seçilebilir. Ayar JSON'da hiç yoksa kod yine "ikisi" ile çalışır.
  - **Yarım gün (arife, doğrulanacak):** `yarim_gun_is_gunu_sayilir: true` ile mesai olduğu
    kabul edilip iş günü sayılır; `false` yapılırsa tatil sayılır.
  - **Resmi tatiller (doğrulanmadı):** `resmi_tatiller.json` şu an **2026 ve 2027** yıllarını
    kapsar. Biçim:
    `{"kapsanan_yillar": [...], "tam_gun": [...], "yarim_gun": [...], "kaynak": {"2026": "...", "2027": "..."}}`.

    | Yıl | Kaynak (dosyadaki not) | Durum |
    |---|---|---|
    | 2026 | Resmi Gazete ilanıyla karşılaştırılacak | doğrulanmadı |
    | 2027 | Diyanet dini günler takvimine atıf yapan haber siteleri ve 2429 sayılı Kanun; Diyanet ve Resmi Gazete ile karşılaştırılacak | doğrulanmadı |

    - Kural mesajında yalnızca sayım aralığına düşen yılların kaynak notu gösterilir.
    - Dini bayram tarihleri her yıl değişir; yeni yıl eklenirken Diyanet takvimi ve Resmi Gazete
      ile karşılaştırılmalıdır.
    - Hafta sonuna düşen tatil ya da arife (örn. 2027-05-15 Cumartesi) listede kalabilir; iş
      günü hesabını etkilemez. Aynı güne denk gelen iki tatil (2027-05-19: Kurban Bayramı 4. gün
      ve Gençlik Bayramı) tek giriştir.
    - `kaynak` tek metin de olabilir. Eski düz liste biçimi (`["2026-10-29", ...]`) de okunur; o
      durumda listedeki tarihlerin yılları kapsanmış sayılır.
  - **Kapsanmayan yıl:** Sayım aralığı (reçete gününden en geç son güne kadar) listenin
    kapsamadığı bir yıla düşerse (şu an 2028: örn. Aralık 2027 sonunda yazılıp 2028'e taşan
    reçete) "tatil listesi bu yıl için tanımlı değil" uyarısı verilir; o yıl tatilsiz varsayılmaz.
- **Grup düzeyi doz ve reçete süresi kontrolleri devre dışı:** `max_daily_dose` ve
  `max_prescription_days` alanları JSON'da duruyor ama okunmuyor (doz ilacın gücüne göre
  değişiyor; reçete süresi iş günü kuralıyla sınırlı).
- **Rapor gerekliliği (`RAPOR_GEREKLI`):** `rapor_gerekli: true` olan grupta (şimdilik statin)
  `rapor_var=false` kesinti riski, belirtilmemişse uyarı.
- **LDL (statin, `LAB_LDL`):** Yalnızca varlık kontrolü, eşik yok. Rapor metni var ama LDL
  yoksa kesinti riski, rapor metni hiç yoksa uyarı.
- **Statin LDL eşiği (`LDL_ESIK`, eczacı beyanı + SUT 4.2.28 metni, resmi sürümle
  doğrulanacak):** Eşikler `sut_rules.json` → `GRUP_C_STATIN.ldl_esikleri`. Yalnızca LDL rapor
  metninden okunduysa çalışır (LDL yoksa varlık kuralı `LAB_LDL` aynen karar verir).
  - Uygun: (a) LDL tek başına eşiği aşıyor, (b)/(c) LDL eşiği aşıyor ve yeterli ek risk
    faktörü var (`risk_faktoru_sayisi`, 0-3), ya da yüksek riskli durum var
    (`yuksek_risk_durumu`) ve LDL yüksek risk eşiğini aşıyor.
  - Uygun değilse: LDL yüksek risk eşiği ve altındaysa ya da sonucu değiştirebilecek bilgi
    eksik değilse kesinti riski; eksik bilgi sonucu değiştirebilecekse uyarı ("risk faktörü
    bilgisi eksik, eşik kontrolü tamamlanamadı"). Örn. LDL hiçbir risk yolunun eşiğini
    aşmıyorsa risk faktörü sayısı sonucu değiştirmez; yüksek risk "Yok" ise kesinti riski.
- **LDL ölçüm aralığı (`LDL_OLCUM_ARALIGI`):** Eşiği (a)(b)(c) yolundan geçen reçetede iki ölçüm
  tarihi (`ldl_olcum_tarihleri`) verilmişse ve aralık `olcum_araligi_min_gun`'den kısaysa uyarı
  ("eczacıya göre devam raporunda da gerekli; SUT yenilemede yeni tetkik istemiyor, netleşecek").
  Yüksek risk yolunda ya da iki tarih yoksa kart üretilmez.
- **Yıldızlı ICD kodları:** Hekimler yalnızca kodu girdiği için yıldızlı kayıtla eşleşme artık
  UYGUN; yıldız yalnızca bilgi olarak mesajda geçer.

### İlaç bazlı kurallar (`ilac_kurallari.json`)

Grup kurallarına ek olarak tek tek ilaçlar için tanım tutulur. Değerlerin hepsi eczacı
beyanıdır, SUT ile doğrulanmadı.

- **Eşleşme:** `anahtar_kelimeler`'den biri ilaç adında geçmeli ve tanımda `guc_mg` varsa ilaç
  adındaki mg değeri ona eşit olmalı (örn. "Glifor 1000 mg"). Gücü yazılmamış ya da tanımda
  olmayan bir güç ("Glifor 850 mg") eşleşmez.
- **Kontroller:** `MAX_GUNLUK_DOZ` (`max_gunluk_tablet`), `KUTU_ADEDI` (`kutu_secenekleri`,
  istekteki `kutu_adedi` ile), `ILAC_ICD` (`izinli_icd_onekleri`), `ILAC_BRANS`
  (`izinli_branslar`), `ILAC_RAPOR` (`rapor_gerekli`). Bu kurallar yalnızca alan tanımlıysa
  çalışır ve kendi bulgusunu (uygun / uyarı / kesinti riski) ayrı kart olarak üretir.
- **Kontrol kapsamı (`KONTROL_KAPSAMI`), reçete başına en fazla BİR uyarı:**
  - Tanımı olmayan ilaç (ya da birden fazla tanımla eşleşen ad): "ilaç bazlı tanım yok: ICD,
    branş, rapor, doz ve kutu kontrolleri yapılamadı". Grup kuralları çalışmaya devam eder.
  - Tanım var ama bazı alanlar `null`: "şu kontroller tanım eksikliğinden yapılamadı: <alan
    listesi>". Boş alanlar için ayrı `MAX_GUNLUK_DOZ` / `KUTU_ADEDI` / `ILAC_*` uyarısı üretilmez.
  - İki mesaj aynı reçetede birlikte çıkmaz.
  - İlaç bazlı tanımı olan ama hiçbir SUT grubuna uymayan ilaçta (ZODINASIL, NEXIUM_40 gibi) ayrı
    `ILAC_TANIMSIZ` kartı çıkmaz; aynı kontrol kapsamı uyarısı grup kurallarının bu ilaç için
    tanımsız olduğunu da belirtir. İlaç bazlı tanımı olmayan ilaçta `ILAC_TANIMSIZ` eskisi gibi çıkar.
  - Yanıtın `ozet` metni "N kontrol çalıştırıldı, M kontrol tanım eksikliğinden yapılamadı"
    içerir (N: kontrol kapsamı uyarısı dışındaki sonuç kartları; M: yapılamayan ilaç bazlı kontrol).
- **Reçetede kutu adedi (`recete_adet_belirtildi`, eczacı beyanı, SUT ile doğrulanmadı):**
  isteğe bağlı; `true` = belirtildi, `false` = belirtilmedi, gönderilmezse bilinmiyor.
  `kutu_secenekleri` tanımlıyken:

  | Durum | Sonuç |
  |---|---|
  | `kutu_adedi` seçeneklerden biri değil | kesinti riski |
  | Belirtilmedi ve kutu en küçük seçenekten büyük | kesinti riski ("reçetede adet belirtilmediğinde en küçük kutu verilmeli") |
  | Bilinmiyor ve kutu en küçük seçenekten büyük | uyarı |
  | Belirtildi | yalnızca seçenek kontrolü |

  `kutu_secenekleri` tanımsızsa kutu kontrolü kontrol kapsamı uyarısına dahil edilir.
- `izinli_branslar` için özel değer `"TUM_HEKIMLER"` (liste değil, tek başına): branş kısıtı
  yoktur, kontrol "bu ilaç tüm hekimlerce reçete edilebilir (SUT 4.2.38, doğrulanacak)" ile
  uygun döner. Metformin 1000 mg ve 500 mg tanımlarında bu değer kullanılır.
- **ZODINASIL (zoledronik asit 5 mg/100 ml, eczacı beyanı + SUT 4.2.17 metni, resmi sürümle
  doğrulanacak):** Anahtar kelime yalnızca `zodinasil` (barkod yok, başka bifosfonat yok).
  Rapor gerekli; rapor süresi mevcut `RAPOR_SURESI` kuralıyla denetlenir.
  - `izinli_branslar_kimin: "rapor_duzenleyen"`: branş listesi raporu düzenleyen uzmana aittir,
    reçeteyi yazan hekime değil. `hekim_brans` listede değilse kesinti değil uyarı verilir
    (reçeteyi başka hekim yazmış olabilir). Alan verilmeyen girişlerde davranış değişmedi.
  - `KMY_SARTI`: eşikler girişin `kmy_sarti` bölümünde. Belirli yaş ve üzerinde ya da raporda
    patolojik kalça kırığı varsa KMY aranmaz; aksi halde T skoru patolojik kırık, yaş ve sekonder
    osteoporoz durumuna göre eşikle karşılaştırılır (65 yaş altı kırıksız eşik doğrulanacak).
    T skoru girilmezse rapor metninden okunur ("T skoru -2,5", "T-skoru: -3,1", "T değeri -2").
    Eksik bilgi (yaş, kırık, T skoru, sekonder osteoporoz, raporda kalça kırığı) sonucu
    değiştirebiliyorsa uyarı ("KMY şartı kontrol edilemedi: eksik bilgi"), değiştirmiyorsa kesin
    sonuç. Sekonder osteoporoz ve kalça kırığında "Belirtilmedi" "yok" değil bilinmiyor sayılır;
    bu yüzden kesinti riski için ikisinin de "Yok" girilmesi gerekir (biri "Var" olsaydı uygun
    olabilirdi).
    Çıkarım (kalça kırığı patolojik kırığın bir türü, doğrulanacak): patolojik kırık "Yok" ise
    kalça kırığı da "Yok", kalça kırığı "Var" ise patolojik kırık da "Var" sayılır ve mesajda
    belirtilir. Kırık "Yok" + kalça kırığı "Var" çelişkidir: istek reddedilmez (422 değil),
    `KMY_SARTI` uyarı verir ("bilgiler çelişiyor").
  - `KMY_TARIHI`: KMY, rapor başlangıç tarihinden önceki son `kmy_gecerlilik_yil` yıl içinde
    olmalı; değilse kesinti riski, tarihlerden biri yoksa uyarı. KMY aranmıyorsa kart üretilmez.
- **NEXIUM_40 raporsuz ödenir (`rapor_gerekli: false`, eczacı beyanı, SUT ile
  doğrulanmadı):** `ILAC_RAPOR` "rapor gerekmiyor" ile uygun döner; girişin diğer alanları
  değişmedi.
- **Yasaklı tanı kodları:** `yasakli_icd_onekleri` şu an boş liste; boşken kontrol üretilmez.
  Hangi kodların ekleneceği belirlenmedi (CSV'deki muayene/kontrol Z kodları aday olarak
  incelendi, eklenmedi).
- `ilac_kurallari.json` hiç yoksa ilaç bazlı kontroller devre dışı kalır ve bir uyarı loglanır;
  biçimi bozuksa servis açılışta hata verir.

### Doz şeması varsayımı (`DOZ_SEMASI`, `RAPOR_DOZ`)

`doz_semasi` ve `rapor_gunluk_doz` aynı çeviriyle günlük tablet sayısına dönüştürülür:

| Yazım | Anlamı | Günlük tablet | Geçerli alan |
|---|---|---|---|
| `2`, `1,5` (düz sayı) | doğrudan günlük tablet | 2 / 1,5 | yalnızca `rapor_gunluk_doz` |
| `3*1`, `3x1`, `3 x 1` | günde 3 kez 1 tablet | 3 | ikisi de |
| `2*0,5` | günde 2 kez yarım tablet | 1 | ikisi de |
| `2*1000 mg` (ilaç adı "Metformin 1000 mg") | günde 2 kez 1000 mg; tablet gücü ilaç adındaki mg | 2 | ikisi de |
| `günde 2x1`, `günde 2*500 mg` | "günde" öneki; anlamı değişmez | 2 | ikisi de |
| `haftada 1*1`, `haftada 1x1` | haftada A kez B tablet | A×B / 7 | ikisi de |
| `2 haftada 1x1` | N haftada A kez B tablet | A×B / (7×N) | ikisi de |
| `ayda 1*1` | ayda A kez B tablet | A×B / 30 | ikisi de |
| `14 günde 1x40 mg` | N günde A kez B (tablet ya da mg) | A×B / N | ikisi de |

- **Dönem varsayımı (eczacı beyanı, SUT ile doğrulanmadı):** hafta = 7 gün, ay = 30 gün; günlük
  tablet = dönemdeki tablet / dönemin gün sayısı. Kart mesajında kullanılan varsayım yazılır
  ("Varsayım: 'haftada' = 7 gün; ..."). "N ayda" biçimi desteklenmez (uyarı).
- Çevrilemeyen yazım (biçim dışı, sıfır, ilaç adında mg yok ya da birden fazla farklı mg)
  uyarı verir: `doz_semasi` için `DOZ_SEMASI`, `rapor_gunluk_doz` için `RAPOR_DOZ` kuralı.
- `doz_semasi` yoksa reçetedeki günlük tablet olarak eskisi gibi `gunluk_doz` kullanılır;
  ikisi de verilip tutarsızsa uyarı.
- Reçetedeki günlük tablet rapordaki dozu aşarsa kesinti riski ("rapora göre olmayan doz").
- `rapor_gunluk_doz` JSON'da sayı olarak da gönderilebilir (geriye uyumluluk); sıfır ve negatif
  değerler 422 ile reddedilir.

### Tahlil geçerliliği

`required_lab_tests` içinde `validity_days` varsa süre gün olarak, yoksa `validity_months`
(takvim ayı) olarak hesaplanır.

- **Süreler örnek, doğrulanmadı:** `sut_rules.json`'daki `validity_months` değerleri (HbA1c ve
  CRP) örnektir; her testin yanında `validity_not: "validity_months örnek, doğrulanmadı"` yazar.
  Sayıların kendisi için `sut_rules.json`'a bakın. HbA1c ve CRP şu an pasif olduğu için bu
  süreler değerlendirilmez.
- **Referans tarih:** `rapor_baslangic_tarihi` varsa o, yoksa `recete_tarihi`, o da yoksa
  bugün. SUT'ta tahlil geçerliliği genelde rapor tarihine göre aranır.
- **Süre aşımı uyarıdır, kesinti değil:** Süre doğrulanmadığı için aşım `UYARI` verir; mesajda
  "SUT'ta tahlil geçerliliği genelde rapor tarihine göre aranır; bu süre doğrulanmadı" notu yer
  alır. Tahlil tarihi girilmemişse de uyarı.

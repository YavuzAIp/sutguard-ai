from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Optional

from pydantic import AfterValidator

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from auth import (
    CEREZ_ADI,
    HATALI_GIRIS_MESAJI,
    MUTLAK_OTURUM_SURESI,
    DenemeSiniriHatasi,
    KimlikDeposu,
    KimlikHatasi,
    MevcutSifreHatasi,
    Oturum,
    SifreKuraliHatasi,
    cerez_guvenli_mi,
    kimlik_deposu_ortamdan,
)
from db import HastaDeposu, depo_ortamdan
from ek4a import ARAMA_EN_FAZLA, Ek4aDeposu, Ek4aHatasi, ek4a_deposu_ortamdan
from istatistik import (
    IstatistikDeposu,
    IstatistikHatasi,
    IstatistikOlayi,
    istatistik_deposu_ortamdan,
)
from rule_engine import GecmisKaynagiHatasi, SutKuralMotoru
from schemas import (
    AnalizYaniti,
    AsistanDurumu,
    AsistanSorusu,
    AsistanYaniti,
    BenYaniti,
    Ek4aAramaYaniti,
    GirisIstegi,
    HastaGecmisSorgu,
    HastaGecmisYaniti,
    IcdSorguYaniti,
    IstatistikOzeti,
    KaynakDurumu,
    MesajYaniti,
    ReceteGirdi,
    ReceteKaydiYaniti,
    ReceteSorgu,
    SifreDegistirIstegi,
)
from asistan import (
    GENEL_HATA as ASISTAN_GENEL_HATA,
    AsistanHatasi,
    EczaciAsistani,
    KullanimSinirlayici,
    KullanimSiniriHatasi,
    asistan_ortamdan,
)
from uretim import ORTAM_URETIM, acilis_kontrolu, guvenilen_vekiller, istemci_ip
from veri_kaynagi import (
    MOD_KAPALI,
    KayitBulunamadi,
    VeriKaynagi,
    VeriKaynagiHatasi,
    veri_kaynagi_ortamdan,
)

KLASOR = Path(__file__).resolve().parent
CSV_YOLU = KLASOR / "icd10_kodlari.csv"
KURAL_YOLU = KLASOR / "sut_rules.json"
STATIK = KLASOR / "static"
ARAYUZ_YOLU = STATIK / "arayuz.html"
GIRIS_YOLU = STATIK / "giris.html"
HESAP_YOLU = STATIK / "hesap.html"
TANITIM_YOLU = STATIK / "tanitim.html"
# Stil ve betikler dış dosyadır (satır içi yok). Yalnızca şu dosyalar ve static/js/ sunulur;
# static/*.html sayfaları kendi yollarından (/arayuz, /giris, /hesap, /tanitim) ve oturum
# denetiminden geçer, statik klasör olarak açılmaz.
STIL_DOSYALARI = {"/stil.css": STATIK / "stil.css", "/arayuz.css": STATIK / "arayuz.css"}
JS_KLASORU = STATIK / "js"

AUTH_ONEKI = "/api/v1/auth/"
MEDULA_ONEKI = "/api/v1/medula/"
HASTA_ONEKI = "/api/v1/hasta/"
ASISTAN_ONEKI = "/api/v1/asistan/"
ILAC_ONEKI = "/api/v1/ilac/"
ILAC_ARAMA_EN_UZUN = 80
KORUMALI_SAYFALAR = frozenset({"/arayuz", "/hesap"})
GUVENLI_YONTEMLER = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_BASLIGI = "x-requested-with"
# Swagger/ReDoc arayüzü CDN'den yüklenir; sıkı CSP onları bozar (diğer başlıklar yine eklenir).
# Bu istisna yalnızca dokümantasyon açıkken (geliştirme + auth kapalı) geçerlidir.
CSP_DISI = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})
# AUTH_AKTIF=1 ya da ORTAM=uretim iken bu yollar 404 döner
DOKUMANTASYON_YOLLARI = CSP_DISI | {"/openapi.json"}
HSTS = "max-age=31536000; includeSubDomains"


# Satır içi betik/stil kalmadığı için özet (hash) ya da 'unsafe-inline' yok. arayuz.html'deki
# <script type="application/json"> bir veri bloğudur, çalıştırılmaz; CSP onu engellemez.
CSP = "; ".join([
    "default-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
GUVENLIK_BASLIKLARI = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


@lru_cache(maxsize=1)
def get_motor() -> SutKuralMotoru:
    """Kural motorunu tek sefer oluşturur (testlerde dependency_overrides ile değiştirilir)."""
    return SutKuralMotoru(csv_yolu=CSV_YOLU, kural_yolu=KURAL_YOLU)


@lru_cache(maxsize=1)
def get_hasta_deposu() -> Optional[HastaDeposu]:
    """DATABASE_URL tanımlı değilse None: uygulama eskisi gibi veritabanısız çalışır."""
    return depo_ortamdan()


@lru_cache(maxsize=1)
def get_istatistik_deposu() -> Optional[IstatistikDeposu]:
    """Varsayılan KAPALI: yalnızca ISTATISTIK_AKTIF=1 ve DATABASE_URL tanımlıysa depo döner."""
    return istatistik_deposu_ortamdan()


@lru_cache(maxsize=1)
def get_kimlik_deposu() -> Optional[KimlikDeposu]:
    """Varsayılan KAPALI (AUTH_AKTIF=0): None. AUTH_AKTIF=1 ve DATABASE_URL yoksa RuntimeError."""
    return kimlik_deposu_ortamdan()


@lru_cache(maxsize=1)
def get_veri_kaynagi() -> Optional[VeriKaynagi]:
    """MEDULA_MOD=kapali (varsayılan): None. sahte: sentetik kaynak. Diğer değerler: açılış hatası.
    Gerçek Medula/SGK bağlantısı yoktur."""
    return veri_kaynagi_ortamdan()


@lru_cache(maxsize=1)
def get_asistan() -> Optional[EczaciAsistani]:
    """ASISTAN_MOD=kapali (varsayılan): None. sahte: ağsız sabit yanıt. llm: AUTH_AKTIF=1 ve
    sağlayıcı ortam değişkenleri şart. Tanımsız değer ya da eksik koşul: açılış hatası."""
    return asistan_ortamdan()


@lru_cache(maxsize=1)
def get_ek4a_deposu() -> Optional[Ek4aDeposu]:
    """DATABASE_URL tanımlı değilse None: ilaç araması 503 döner."""
    return ek4a_deposu_ortamdan()


def _kimlik_deposu() -> Optional[KimlikDeposu]:
    return app.dependency_overrides.get(get_kimlik_deposu, get_kimlik_deposu)()


@lru_cache(maxsize=1)
def get_ortam() -> str:
    """ORTAM (gelistirme/uretim). uretim'de zorunlu ayarlar eksikse açılış hatası."""
    return acilis_kontrolu()


@lru_cache(maxsize=1)
def get_guvenilen_vekiller():
    """TRUSTED_PROXY_IPS (varsayılan boş: X-Forwarded-For yok sayılır)."""
    return guvenilen_vekiller()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Önce ORTAM ve üretim kontrolleri; sonra vekil listesi (geçersizse açılış hatası).
    get_ortam()
    get_guvenilen_vekiller()
    # Dosyalar açılışta yüklensin: CSV/JSON eksikse servis ilk istekte değil başlarken hata versin.
    app.dependency_overrides.get(get_motor, get_motor)()
    # AUTH_AKTIF=1 ve DATABASE_URL yoksa burada anlaşılır bir hatayla başlamaz.
    _kimlik_deposu()
    # Geçersiz MEDULA_MOD değeri de açılışta hata verir.
    app.dependency_overrides.get(get_veri_kaynagi, get_veri_kaynagi)()
    # Geçersiz ASISTAN_MOD ya da AUTH_AKTIF=1 olmadan llm: açılış hatası.
    app.dependency_overrides.get(get_asistan, get_asistan)()
    yield


app = FastAPI(
    title="SUTGuard AI",
    description="Serbest eczaneler için SUT uyumluluk karar destek sistemi",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


app.mount("/js", StaticFiles(directory=JS_KLASORU), name="js")


def _korumali_mi(yol: str) -> bool:
    return (yol.startswith("/api/v1/") and not yol.startswith(AUTH_ONEKI)) or yol in KORUMALI_SAYFALAR


def _ip(request: Request) -> Optional[str]:
    """İstemci IP'si: IP özeti (audit) ve kullanım sınırlayıcıları bunu kullanır.
    X-Forwarded-For yalnızca doğrudan bağlantı TRUSTED_PROXY_IPS içindeyse okunur."""
    dogrudan = request.client.host if request.client else None
    return istemci_ip(dogrudan, request.headers.getlist("x-forwarded-for"), get_guvenilen_vekiller())


def _dokumantasyon_acik(depo: Optional[KimlikDeposu]) -> bool:
    """/docs, /redoc, /openapi.json yalnızca geliştirmede ve auth kapalıyken açıktır."""
    return depo is None and get_ortam() != ORTAM_URETIM


@app.middleware("http")
async def guvenlik_katmani(request: Request, call_next):
    yol = request.url.path
    dokumantasyon_acik = False
    try:
        depo = _kimlik_deposu()
        dokumantasyon_acik = _dokumantasyon_acik(depo)
        if yol in DOKUMANTASYON_YOLLARI and not dokumantasyon_acik:
            yanit = JSONResponse(status_code=404, content={"detail": "Not Found"})
        # CSRF: durum değiştiren isteklerde özel başlık zorunlu. Auth uç noktalarında her zaman,
        # diğer uç noktalarda AUTH_AKTIF=1 iken (AUTH_AKTIF=0'da eski istemciler bozulmasın).
        # Asistan uç noktası yeni olduğu için onda da her zaman zorunlu.
        elif (request.method not in GUVENLI_YONTEMLER
                and (yol.startswith((AUTH_ONEKI, ASISTAN_ONEKI)) or depo is not None)
                and not request.headers.get(CSRF_BASLIGI)):
            yanit = JSONResponse(status_code=403,
                                 content={"detail": "İstek reddedildi: X-Requested-With başlığı eksik."})
        elif depo is not None and _korumali_mi(yol):
            oturum = await run_in_threadpool(depo.oturum_dogrula, request.cookies.get(CEREZ_ADI))
            if oturum is None:
                if yol.startswith("/api/"):
                    yanit = JSONResponse(status_code=401, content={"detail": "Oturum gerekli."})
                else:
                    yanit = RedirectResponse("/giris", status_code=303)
            else:
                request.state.oturum = oturum
                yanit = await call_next(request)
        else:
            yanit = await call_next(request)
    except KimlikHatasi:
        yanit = JSONResponse(status_code=503, content={"detail": "Kimlik doğrulama servisine ulaşılamadı."})
    # CSP istisnası yalnızca dokümantasyon sayfaları gerçekten açıkken (kapalıyken 404'e de CSP)
    if not (dokumantasyon_acik and yol in CSP_DISI):
        yanit.headers["Content-Security-Policy"] = CSP
    for ad, deger in GUVENLIK_BASLIKLARI.items():
        yanit.headers[ad] = deger
    if cerez_guvenli_mi():
        # HTTPS üzerinden çalışılıyor varsayımı (COOKIE_SECURE=1); tarayıcı HTTP'de bu başlığı yok sayar
        yanit.headers["Strict-Transport-Security"] = HSTS
    return yanit


@app.exception_handler(RequestValidationError)
async def dogrulama_hatasi(request: Request, hata: RequestValidationError):
    """Auth, Medula, hasta, asistan ve ilaç arama uç noktalarında 422 yanıtı girilen değeri (şifre,
    reçete no, hasta kodu, şikayet metni, arama metni) geri yazmaz."""
    if not request.url.path.startswith((AUTH_ONEKI, MEDULA_ONEKI, HASTA_ONEKI, ASISTAN_ONEKI, ILAC_ONEKI)):
        # Reçete analizinde ilaç adı sınırı hataları (geçmiş listesi / benzersiz ad sayısı) ilaç
        # adlarını geri yazmasın; diğer 422'ler eskisi gibi.
        if not any(h["loc"] == ("body",) or "gecmis_ilaclar" in h["loc"][:2] for h in hata.errors()):
            return await request_validation_exception_handler(request, hata)
    detay = [{k: v for k, v in h.items() if k not in ("input", "ctx", "url")} for h in hata.errors()]
    return JSONResponse(status_code=422, content={"detail": detay})


@app.get("/")
def saglik_kontrolu(kural_motoru: SutKuralMotoru = Depends(get_motor)):
    return {
        "servis": "SUTGuard AI",
        "durum": "calisiyor",
        "yuklenen_icd_sayisi": len(kural_motoru.icd_sozlugu),
        "atlanan_kayit_sayisi": kural_motoru.atlanan_kayit_sayisi,
        "kural_versiyonu": kural_motoru.kural_seti.get("sut_rules_version"),
        "ilac_grubu_sayisi": len(kural_motoru.gruplar),
    }


@app.post("/api/v1/recete-analiz", response_model=AnalizYaniti)
def recete_analiz(
    girdi: ReceteGirdi,
    arka_plan: BackgroundTasks,
    kural_motoru: SutKuralMotoru = Depends(get_motor),
    hasta_deposu: Optional[HastaDeposu] = Depends(get_hasta_deposu),
    istatistik_deposu: Optional[IstatistikDeposu] = Depends(get_istatistik_deposu),
    veri_kaynagi: Optional[VeriKaynagi] = Depends(get_veri_kaynagi),
    ek4a_deposu: Optional[Ek4aDeposu] = Depends(get_ek4a_deposu),
) -> AnalizYaniti:
    # MEDULA_MOD açıksa (şu an yalnızca sahte) geçmiş o kaynaktan, değilse eskisi gibi veritabanından.
    if veri_kaynagi is not None:
        kaynak = veri_kaynagi.gecmis_kaynagi()
    else:
        kaynak = hasta_deposu.ilac_gecmisi if hasta_deposu is not None else None
    # Marka -> etkin madde (EK-4/A tablosu); motor yalnızca sut_rules.json ilac_cozumleme.aktif iken kullanır
    # Toplu: ana ilaç, aynı reçetedeki diğer ilaçlar ve geçmiş ilaçlar istek başına tek sorguda çözülür
    toplu = ek4a_deposu.ilac_cozumle_toplu if ek4a_deposu is not None else None
    try:
        yanit = kural_motoru.analiz_et(girdi, gecmis_kaynagi=kaynak, ilac_cozumleyici_toplu=toplu)
    except Exception as hata:
        raise HTTPException(status_code=500, detail=f"Analiz sırasında hata: {hata}")
    if istatistik_deposu is not None:
        # Yalnızca izinli alanlar kopyalanır; kayıt yanıt gönderildikten sonra yapılır ve
        # hata verse bile yanıtı etkilemez (IstatistikDeposu.kaydet istisna fırlatmaz).
        arka_plan.add_task(istatistik_deposu.kaydet, IstatistikOlayi.yanittan(yanit))
    return yanit


# Yalnızca sabit dönemler: rastgele gün değerleriyle (29/30/31...) alınan özetlerin
# farkından tek bir günün maskelenmiş küçük sayıları çıkarılamasın.
IZINLI_DONEMLER = (7, 30, 90)


def _donem_dogrula(gun: int) -> int:
    if gun not in IZINLI_DONEMLER:
        raise ValueError("gun yalnızca 7, 30 veya 90 olabilir")
    return gun


@app.get("/api/v1/istatistik/ozet", response_model=IstatistikOzeti)
def istatistik_ozeti(
    gun: Annotated[
        int,
        AfterValidator(_donem_dogrula),
        Query(description="Dönem (gün): yalnızca 7, 30 veya 90",
              json_schema_extra={"enum": list(IZINLI_DONEMLER)}),
    ] = 30,
    istatistik_deposu: Optional[IstatistikDeposu] = Depends(get_istatistik_deposu),
) -> IstatistikOzeti:
    """Anonim kural/durum sayıları; 5'ten az olan hücreler '<5' olarak maskelenir."""
    if istatistik_deposu is None:
        raise HTTPException(status_code=404, detail="İstatistik kapalı.")
    try:
        return IstatistikOzeti(**istatistik_deposu.ozet(gun))
    except IstatistikHatasi:
        raise HTTPException(status_code=503, detail="İstatistik veritabanına ulaşılamadı.")


@app.post("/api/v1/hasta/gecmis", response_model=HastaGecmisYaniti)
def hasta_gecmisi(
    istek: HastaGecmisSorgu,
    hasta_deposu: Optional[HastaDeposu] = Depends(get_hasta_deposu),
) -> HastaGecmisYaniti:
    """Yalnızca is_synthetic=true hastaların ilaç geçmişi; diğerleri 404.
    Hasta kodu URL'de değil gövdede: sunucu erişim günlüğüne düşmez (eski GET /hasta/{kod}/gecmis
    kaldırıldı). 422 yanıtı girilen kodu geri yazmaz."""
    kod = istek.hasta_kodu
    if hasta_deposu is None:
        raise HTTPException(status_code=503, detail="Veritabanı yapılandırılmamış (DATABASE_URL tanımlı değil).")
    try:
        gecmis = hasta_deposu.ilac_gecmisi(kod)
    except GecmisKaynagiHatasi:
        raise HTTPException(status_code=503, detail="Veritabanına ulaşılamadı.")
    if gecmis is None:
        raise HTTPException(status_code=404, detail="Sentetik hasta kaydı bulunamadı.")
    return HastaGecmisYaniti(hasta_kodu=kod.strip().upper(), gecmis_ilaclar=gecmis)


@app.get("/api/v1/ilac/ara", response_model=Ek4aAramaYaniti)
def ilac_ara(
    q: Annotated[str, Query(min_length=1, max_length=ILAC_ARAMA_EN_UZUN,
                            description="İlaç adı ya da barkod (hasta bilgisi yazılmaz)")],
    limit: Annotated[int, Query(ge=1, le=ARAMA_EN_FAZLA)] = 10,
    ek4a_deposu: Optional[Ek4aDeposu] = Depends(get_ek4a_deposu),
) -> Ek4aAramaYaniti:
    """EK-4/A ilaç ana tablosunda arama: barkod tam eşleşmesi önce, sonra ad. Pasiflenmiş
    kayıtlar pasif=true ile döner. AUTH_AKTIF=1 iken oturum gerekir (güvenlik katmanı)."""
    if ek4a_deposu is None:
        raise HTTPException(status_code=503, detail="Veritabanı yapılandırılmamış (DATABASE_URL tanımlı değil).")
    try:
        return Ek4aAramaYaniti(sonuclar=ek4a_deposu.ek4a_ara(q, limit))
    except Ek4aHatasi:
        raise HTTPException(status_code=503, detail="EK-4/A tablosuna ulaşılamadı.")


@app.get("/api/v1/kaynak/durum", response_model=KaynakDurumu)
def kaynak_durumu(veri_kaynagi: Optional[VeriKaynagi] = Depends(get_veri_kaynagi)) -> KaynakDurumu:
    """Yalnızca MEDULA_MOD değeri (kapali/sahte); başka bilgi yok. Panel rozeti bunu gösterir."""
    return KaynakDurumu(mod=MOD_KAPALI if veri_kaynagi is None else veri_kaynagi.ad)


@app.post("/api/v1/medula/recete", response_model=ReceteKaydiYaniti)
def medula_recete(
    istek: ReceteSorgu,
    veri_kaynagi: Optional[VeriKaynagi] = Depends(get_veri_kaynagi),
) -> ReceteKaydiYaniti:
    """Reçeteyi veri kaynağından getirir. Şu an yalnızca sahte (sentetik) kaynak; gerçek Medula yok.
    Reçete numarası URL'de değil gövdede: sunucu erişim günlüğüne (istek satırı) düşmez.
    Hata yanıtları istenen reçete numarasını içermez."""
    if veri_kaynagi is None:
        raise HTTPException(status_code=404, detail="Medula veri kaynağı kapalı.")
    try:
        k = veri_kaynagi.recete_getir(istek.recete_no)
    except KayitBulunamadi:
        raise HTTPException(status_code=404, detail="Reçete bulunamadı.")
    except VeriKaynagiHatasi:
        raise HTTPException(status_code=503, detail="Veri kaynağına ulaşılamadı.")
    return ReceteKaydiYaniti(
        kaynak=veri_kaynagi.ad, sentetik=k.sentetik, recete_no=k.recete_no, hasta_kodu=k.hasta_kodu,
        ilac_adi=k.ilac_adi, icd_kodu=k.icd_kodu, ek_tani_kodlari=list(k.ek_tani_kodlari),
        hekim_brans=k.hekim_brans, recete_tarihi=k.recete_tarihi, doz_semasi=k.doz_semasi,
        kutu_adedi=k.kutu_adedi,
    )


# --------------------------------------------------------------- Eczacı Asistanı
# Yalnızca eczacı içindir. Soru metni ve cevap loglanmaz, veritabanına yazılmaz; audit_log'a
# yalnızca "asistan_sorusu" olayı (zaman, kullanıcı no, IP özeti) düşer.
@app.get("/api/v1/asistan/durum", response_model=AsistanDurumu)
def asistan_durumu(asistan: Optional[EczaciAsistani] = Depends(get_asistan)) -> AsistanDurumu:
    """Yalnızca mod bilgisi (kapali/sahte/llm). Panel bölümü buna göre görünür."""
    return AsistanDurumu(mod=MOD_KAPALI if asistan is None else asistan.mod)


def _asistan_hazir(request: Request, asistan: Optional[EczaciAsistani] = Depends(get_asistan)) -> EczaciAsistani:
    """Gövde doğrulamasından ÖNCE çalışır: kapalıysa 404, sınır aşıldıysa 429 (geçersiz/PII içeren
    denemeler de sınıra sayılır)."""
    if asistan is None:
        raise HTTPException(status_code=404, detail="Eczacı asistanı kapalı.")
    oturum = getattr(request.state, "oturum", None)
    anahtar = KullanimSinirlayici.anahtar(oturum.user_id if oturum else None, _ip(request))
    try:
        asistan.sinirlayici.say(anahtar)
    except KullanimSiniriHatasi:
        raise HTTPException(status_code=429, detail="Çok fazla soru. Bir dakika sonra tekrar deneyin.")
    return asistan


@app.post("/api/v1/asistan/soru", response_model=AsistanYaniti)
def asistan_sorusu(soru: AsistanSorusu, request: Request,
                   asistan: EczaciAsistani = Depends(_asistan_hazir)) -> AsistanYaniti:
    depo = _kimlik_deposu()
    if depo is not None:
        oturum = getattr(request.state, "oturum", None)
        try:
            depo.olay_kaydet("asistan_sorusu", oturum.user_id if oturum else None, _ip(request))
        except KimlikHatasi:
            raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")
    try:
        return asistan.cevapla(soru)
    except AsistanHatasi:
        raise HTTPException(status_code=503, detail=ASISTAN_GENEL_HATA)


@app.get("/api/v1/icd/{kod:path}", response_model=IcdSorguYaniti)
def icd_sorgula(kod: str, kural_motoru: SutKuralMotoru = Depends(get_motor)) -> IcdSorguYaniti:
    """ICD-10 kodunu doğrular (noktalı, noktasız ve yıldızlı yedek eşleşme dahil)."""
    kayit = kural_motoru.icd_sorgula(kod)
    if kayit is None:
        raise HTTPException(
            status_code=404, detail=f"'{kod.strip().upper()}' ICD-10 listesinde bulunamadı."
        )
    return IcdSorguYaniti(
        kod=kayit[0], aciklama=kayit[1], yildizli=kural_motoru.yildizli_kod_mu(kayit)
    )


@app.get("/favicon.ico", include_in_schema=False, status_code=204)
def favicon() -> Response:
    """Tarayıcıların otomatik favicon isteği log'larda 404 olarak görünmesin."""
    return Response(status_code=204)


def _sayfa(yol: Path) -> FileResponse:
    return FileResponse(yol, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})


@app.get("/arayuz", include_in_schema=False)
def arayuz() -> FileResponse:
    """Eczacı arayüzü: tek dosyalık, harici kaynak kullanmayan statik sayfa."""
    return _sayfa(ARAYUZ_YOLU)


@app.get("/stil.css", include_in_schema=False)
@app.get("/arayuz.css", include_in_schema=False)
def stil_dosyasi(request: Request) -> FileResponse:
    """Ortak stil (stil.css) ve panel stili (arayuz.css); oturumsuz açıktır (giriş sayfası da kullanır)."""
    return FileResponse(STIL_DOSYALARI[request.url.path], media_type="text/css; charset=utf-8")


@app.get("/tanitim", include_in_schema=False)
def tanitim_sayfasi() -> FileResponse:
    return _sayfa(TANITIM_YOLU)


@app.get("/giris", include_in_schema=False)
def giris_sayfasi() -> FileResponse:
    return _sayfa(GIRIS_YOLU)


@app.get("/hesap", include_in_schema=False)
def hesap_sayfasi() -> FileResponse:
    """AUTH_AKTIF=1 iken oturum ister (oturumsuz istek /giris'e yönlenir)."""
    return _sayfa(HESAP_YOLU)


# --------------------------------------------------------------- Kimlik doğrulama
# Genel kayıt (signup) uç noktası YOKTUR; kullanıcılar kullanici_olustur.py ile eklenir.
def kimlik_gerekli() -> KimlikDeposu:
    depo = _kimlik_deposu()
    if depo is None:
        raise HTTPException(status_code=404, detail="Giriş şu an kullanılamıyor.")
    return depo


def oturum_gerekli(request: Request, depo: KimlikDeposu = Depends(kimlik_gerekli)) -> Oturum:
    try:
        oturum = depo.oturum_dogrula(request.cookies.get(CEREZ_ADI))
    except KimlikHatasi:
        raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")
    if oturum is None:
        raise HTTPException(status_code=401, detail="Oturum gerekli.")
    return oturum


def _cerez_ayarla(response: Response, belirtec: str) -> None:
    response.set_cookie(
        CEREZ_ADI, belirtec, max_age=int(MUTLAK_OTURUM_SURESI.total_seconds()), path="/",
        httponly=True, samesite="lax", secure=cerez_guvenli_mi(),
    )


def _cerez_sil(response: Response) -> None:
    response.delete_cookie(CEREZ_ADI, path="/", httponly=True, samesite="lax", secure=cerez_guvenli_mi())


@app.post("/api/v1/auth/giris", response_model=MesajYaniti)
def auth_giris(
    istek: GirisIstegi, request: Request, response: Response,
    depo: KimlikDeposu = Depends(kimlik_gerekli),
) -> MesajYaniti:
    try:
        sonuc = depo.giris(istek.email, istek.sifre, _ip(request))
    except DenemeSiniriHatasi:
        raise HTTPException(status_code=429, detail="Çok fazla giriş denemesi. Bir dakika sonra tekrar deneyin.")
    except KimlikHatasi:
        raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")
    if sonuc is None:
        # Hatalı e-posta, hatalı şifre, kilitli ya da pasif hesap: hep aynı kod ve mesaj
        raise HTTPException(status_code=401, detail=HATALI_GIRIS_MESAJI)
    _cerez_ayarla(response, sonuc.belirtec)
    return MesajYaniti(mesaj="Giriş başarılı.")


@app.post("/api/v1/auth/cikis", response_model=MesajYaniti)
def auth_cikis(request: Request, response: Response,
               depo: KimlikDeposu = Depends(kimlik_gerekli)) -> MesajYaniti:
    try:
        depo.cikis(request.cookies.get(CEREZ_ADI), _ip(request))
    except KimlikHatasi:
        raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")
    _cerez_sil(response)
    return MesajYaniti(mesaj="Çıkış yapıldı.")


@app.get("/api/v1/auth/ben", response_model=BenYaniti)
def auth_ben(oturum: Oturum = Depends(oturum_gerekli),
             depo: KimlikDeposu = Depends(kimlik_gerekli)) -> BenYaniti:
    try:
        return BenYaniti(**depo.ben(oturum))
    except KimlikHatasi:
        raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")


@app.post("/api/v1/auth/sifre-degistir", response_model=MesajYaniti)
def auth_sifre_degistir(
    istek: SifreDegistirIstegi, request: Request,
    oturum: Oturum = Depends(oturum_gerekli), depo: KimlikDeposu = Depends(kimlik_gerekli),
) -> MesajYaniti:
    try:
        depo.sifre_degistir(oturum, istek.mevcut_sifre, istek.yeni_sifre, _ip(request))
    except SifreKuraliHatasi as hata:
        raise HTTPException(status_code=400, detail=str(hata))
    except MevcutSifreHatasi:
        raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
    except DenemeSiniriHatasi:
        raise HTTPException(status_code=429, detail="Çok fazla deneme. Bir dakika sonra tekrar deneyin.")
    except KimlikHatasi:
        raise HTTPException(status_code=503, detail="Kimlik doğrulama servisine ulaşılamadı.")
    return MesajYaniti(mesaj="Şifre değiştirildi. Diğer cihazlardaki oturumlar kapatıldı.")

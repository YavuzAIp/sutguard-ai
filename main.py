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
    Path as YolParametresi,
    Query,
    Response,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from db import HastaDeposu, depo_ortamdan
from istatistik import (
    IstatistikDeposu,
    IstatistikHatasi,
    IstatistikOlayi,
    istatistik_deposu_ortamdan,
)
from rule_engine import GecmisKaynagiHatasi, SutKuralMotoru
from schemas import (
    HASTA_KODU_DESENI,
    AnalizYaniti,
    HastaGecmisYaniti,
    IcdSorguYaniti,
    IstatistikOzeti,
    ReceteGirdi,
)

KLASOR = Path(__file__).resolve().parent
CSV_YOLU = KLASOR / "icd10_kodlari.csv"
KURAL_YOLU = KLASOR / "sut_rules.json"
ARAYUZ_YOLU = KLASOR / "static" / "arayuz.html"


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Dosyalar açılışta yüklensin: CSV/JSON eksikse servis ilk istekte değil başlarken hata versin.
    app.dependency_overrides.get(get_motor, get_motor)()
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
) -> AnalizYaniti:
    kaynak = hasta_deposu.ilac_gecmisi if hasta_deposu is not None else None
    try:
        yanit = kural_motoru.analiz_et(girdi, gecmis_kaynagi=kaynak)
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


@app.get("/api/v1/hasta/{kod}/gecmis", response_model=HastaGecmisYaniti)
def hasta_gecmisi(
    kod: str = YolParametresi(..., pattern=HASTA_KODU_DESENI),
    hasta_deposu: Optional[HastaDeposu] = Depends(get_hasta_deposu),
) -> HastaGecmisYaniti:
    """Yalnızca is_synthetic=true hastaların ilaç geçmişi; diğerleri 404."""
    if hasta_deposu is None:
        raise HTTPException(status_code=503, detail="Veritabanı yapılandırılmamış (DATABASE_URL tanımlı değil).")
    try:
        gecmis = hasta_deposu.ilac_gecmisi(kod)
    except GecmisKaynagiHatasi:
        raise HTTPException(status_code=503, detail="Veritabanına ulaşılamadı.")
    if gecmis is None:
        raise HTTPException(status_code=404, detail="Sentetik hasta kaydı bulunamadı.")
    return HastaGecmisYaniti(hasta_kodu=kod.strip().upper(), gecmis_ilaclar=gecmis)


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


@app.get("/arayuz", include_in_schema=False)
def arayuz() -> FileResponse:
    """Eczacı arayüzü: tek dosyalık, harici kaynak kullanmayan statik sayfa."""
    return FileResponse(
        ARAYUZ_YOLU,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )

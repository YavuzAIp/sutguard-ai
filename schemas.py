from datetime import date
from typing import Annotated, Dict, List, Literal, Optional, Union

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Düz sayı: "2", "1,5", "1.5" (rapor dozunda tablet/gün olarak okunur)
_DUZ_SAYI = re.compile(r"\s*-?\d+(?:[.,]\d+)?\s*")

Durum = Literal["UYGUN", "UYARI", "KESINTI_RISKI"]
RiskSeviyesi = Literal["DUSUK", "ORTA", "YUKSEK"]

# Takma hasta kodu: harf öneki + tire + rakam (örn. HASTA-0001). Ad-soyad veya
# 11 haneli T.C. kimlik numarası bu desene uymaz; yanlışlıkla gerçek kimlik girilmesini önler.
HASTA_KODU_DESENI = r"^[A-Za-z]{2,10}-\d{1,8}$"


class GecmisIlac(BaseModel):
    """Hastanın geçmişte kullandığı ilaç (önceki ilaç şartı kontrolü için)."""

    ilac_adi: str = Field(..., min_length=2)
    kullanim_gun: int = Field(..., ge=0, description="Toplam kullanım süresi (gün)")


class ReceteGirdi(BaseModel):
    """Eczaneden gelen reçete / rapor bilgisi."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "ilac_adi": "Metformin 850 mg film tablet",
                "icd_kodu": "E11.6",
                "hekim_brans": "Dahiliye",
                "rapor_metni": "Tip 2 DM tanılı hasta. HbA1c: 8,2 %, eGFR 74 ml/dk, ALT 31 U/L, AST 28 U/L.",
                "tahlil_tarihi": "2026-09-15",
                "gunluk_doz": 2,
                "recete_gun_sayisi": 90,
                "gecmis_ilaclar": [],
                "recete_tarihi": "2026-11-06",
                "teslim_tarihi": "2026-11-09",
                "doz_semasi": "2*1",
            }
        }
    )

    ilac_adi: str = Field(..., min_length=2, description="İlaç adı veya etken madde")
    icd_kodu: str = Field(..., min_length=3, description="ICD-10 tanı kodu (örn. E11.6)")
    hekim_brans: str = Field(..., min_length=2, description="Reçeteyi yazan hekimin branşı")
    rapor_metni: Optional[str] = Field(
        default=None, description="İlaç kullanım raporundaki serbest metin"
    )
    tahlil_tarihi: Optional[date] = Field(
        default=None, description="Rapordaki laboratuvar sonuçlarının tarihi (YYYY-MM-DD)"
    )
    gunluk_doz: Optional[float] = Field(default=None, gt=0, description="Reçetedeki günlük doz")
    recete_gun_sayisi: Optional[int] = Field(default=None, gt=0, description="Reçete süresi (gün)")
    gecmis_ilaclar: List[GecmisIlac] = Field(
        default_factory=list, description="Hastanın daha önce kullandığı ilaçlar"
    )
    # --- Reçete ve rapor bilgileri (hepsi isteğe bağlı; eksikse ilgili kural UYARI üretir) ---
    recete_tarihi: Optional[date] = Field(default=None, description="Reçetenin yazıldığı tarih")
    teslim_tarihi: Optional[date] = Field(default=None, description="İlacın eczaneden teslim tarihi")
    rapor_baslangic_tarihi: Optional[date] = Field(default=None, description="İlaç raporunun başlangıç tarihi")
    rapor_bitis_tarihi: Optional[date] = Field(default=None, description="İlaç raporunun bitiş tarihi")
    rapor_var: Optional[bool] = Field(default=None, description="Reçeteye bağlı ilaç raporu var mı")
    rapor_gunluk_doz: Optional[str] = Field(
        default=None, max_length=50,
        description=(
            "Raporda izin verilen günlük doz: düz sayı (tablet/gün, örn. 2) ya da doz şeması "
            "biçimi ('3*1', '2*1000 mg'). JSON sayısı da kabul edilir."
        ),
    )
    doz_semasi: Optional[str] = Field(
        default=None, max_length=50,
        description="Reçetedeki kullanım şeması: '3*1', '3x1', '3 x 1' veya '2*1000 mg'",
    )
    kutu_adedi: Optional[int] = Field(
        default=None, gt=0,
        description="Reçetedeki kutunun tablet adedi (örn. 14'lük veya 28'lik kutu)",
    )
    recete_adet_belirtildi: Optional[bool] = Field(
        default=None,
        description=(
            "Reçetede kutu adedi yazılı mı: true = belirtildi, false = belirtilmedi, "
            "boş = bilinmiyor. Belirtilmediyse en küçük kutu verilmeli (eczacı beyanı)."
        ),
    )
    # --- Statin LDL eşiği (eczacı beyanı + SUT 4.2.28 metni, resmi sürümle doğrulanacak) ---
    risk_faktoru_sayisi: Optional[int] = Field(
        default=None, ge=0, le=3,
        description=(
            "Ek risk faktörü sayısı (0-3): hipertansiyon, ailede erken kardiyovasküler hastalık, "
            "65 yaş ve üzeri. Boş = bilinmiyor."
        ),
    )
    yuksek_risk_durumu: Optional[bool] = Field(
        default=None,
        description=(
            "Yüksek riskli durum var mı: diyabet, akut koroner sendrom, MI, inme, koroner arter "
            "hastalığı, periferik arter hastalığı, abdominal aort anevrizması, karotid arter "
            "hastalığı. true = var, false = yok, boş = bilinmiyor."
        ),
    )
    ldl_olcum_tarihleri: Optional[List[date]] = Field(
        default=None, max_length=2,
        description="LDL ölçüm tarihleri (en fazla 2, YYYY-MM-DD).",
    )
    # --- Osteoporoz / KMY (eczacı beyanı + SUT 4.2.17 metni, resmi sürümle doğrulanacak) ---
    hasta_yasi: Optional[int] = Field(default=None, ge=0, le=130, description="Hastanın yaşı (yıl)")
    patolojik_kirik: Optional[bool] = Field(
        default=None, description="Patolojik (osteoporotik) kırık var mı: true/false, boş = bilinmiyor"
    )
    patolojik_kalca_kirigi_raporda: Optional[bool] = Field(
        default=None, description="Raporda patolojik kalça kırığı belirtilmiş mi: true/false, boş = bilinmiyor"
    )
    sekonder_osteoporoz: Optional[bool] = Field(
        default=None, description="Sekonder osteoporoz var mı: true/false, boş = bilinmiyor"
    )
    t_skoru: Optional[float] = Field(
        default=None, ge=-10, le=10,
        description="KMY T skoru (örn. -2.5). Boşsa rapor metninden okunmaya çalışılır.",
    )
    kmy_tarihi: Optional[date] = Field(default=None, description="Kemik mineral yoğunluğu ölçüm tarihi")
    ek_tani_kodlari: Optional[List[Annotated[str, Field(min_length=3, max_length=10)]]] = Field(
        default=None, max_length=5,
        description="Ek ICD-10 tanı kodları (en fazla 5). Ana tanı rutin kontrol (Z00) ise ek tanı gerekir.",
    )

    @field_validator("rapor_gunluk_doz", mode="before")
    @classmethod
    def _rapor_dozu_metne_cevir(cls, deger):
        """Geriye uyumluluk: JSON sayısı (2, 1.5) metne çevrilir; sıfır/negatif sayı reddedilir."""
        if isinstance(deger, bool):
            raise ValueError("Rapordaki günlük doz sayı veya doz şeması olmalıdır.")
        if isinstance(deger, (int, float)):
            if deger <= 0:
                raise ValueError("Rapordaki günlük doz 0'dan büyük olmalıdır.")
            return f"{deger:g}"
        if isinstance(deger, str) and _DUZ_SAYI.fullmatch(deger) and float(deger.replace(",", ".")) <= 0:
            raise ValueError("Rapordaki günlük doz 0'dan büyük olmalıdır.")
        return deger

    hasta_kodu: Optional[str] = Field(
        default=None,
        pattern=HASTA_KODU_DESENI,
        description=(
            "İsteğe bağlı sentetik hasta takma kodu (örn. HASTA-0001). Veritabanı tanımlıysa "
            "gecmis_ilaclar boş bırakıldığında geçmiş buradan doldurulur. Gerçek ad/TC girmeyin."
        ),
    )


class SutKuralSonuc(BaseModel):
    """Tek bir SUT kuralının denetim sonucu."""

    kural_kodu: str
    kural_adi: str
    durum: Durum
    mesaj: str
    onerilen_aksiyon: Optional[str] = None


class IcdSorguYaniti(BaseModel):
    """GET /api/v1/icd/{kod} yanıtı."""

    kod: str = Field(..., description="CSV'deki kayıtlı kod (yıldızlıysa '*' ile)")
    aciklama: str
    yildizli: bool = Field(
        ..., description="Yıldızlı (belirti/manifestasyon) kod; birincil tanı ile kullanılmalı"
    )


class HastaGecmisYaniti(BaseModel):
    """GET /api/v1/hasta/{kod}/gecmis yanıtı (yalnızca sentetik hastalar)."""

    hasta_kodu: str
    gecmis_ilaclar: List[GecmisIlac] = Field(default_factory=list)


SayiDegeri = Union[int, Literal["<5"]]  # küçük hücre koruması: 5'ten az ise "<5"


class GenelDurumSayisi(BaseModel):
    genel_durum: Durum
    sayi: SayiDegeri


class KuralSayisi(BaseModel):
    kural_kodu: str
    durum: Durum
    sayi: SayiDegeri


class IstatistikOzeti(BaseModel):
    """GET /api/v1/istatistik/ozet yanıtı (anonim, maskeli)."""

    gun: int
    baslangic: date
    bitis: date
    kucuk_hucre_esigi: int
    genel_durum_dagilimi: List[GenelDurumSayisi] = Field(default_factory=list)
    kurallar: List[KuralSayisi] = Field(default_factory=list)


class AnalizYaniti(BaseModel):
    """API'nin döndürdüğü toplam analiz sonucu."""

    genel_durum: Durum
    risk_seviyesi: RiskSeviyesi
    ilac_grubu: Optional[str] = None
    cikarilan_klinik_degerler: Dict[str, Optional[float]] = Field(default_factory=dict)
    kural_sonuclari: List[SutKuralSonuc] = Field(default_factory=list)
    ozet: str


# ------------------------------------------------------------- Kimlik doğrulama
# Şifre uzunluk kuralı (en az 12) uç noktada denetlenir ki Türkçe mesaj dönsün; burada yalnızca
# kaba üst sınırlar var. Auth uç noktalarında 422 yanıtı girilen değeri (şifreyi) geri yazmaz.
class GirisIstegi(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    sifre: str = Field(..., min_length=1, max_length=256)

    def __repr__(self) -> str:  # şifre log/hata çıktısına düşmesin
        return "GirisIstegi(email=***, sifre=***)"

    __str__ = __repr__


class SifreDegistirIstegi(BaseModel):
    mevcut_sifre: str = Field(..., min_length=1, max_length=256)
    yeni_sifre: str = Field(..., min_length=1, max_length=256)

    def __repr__(self) -> str:
        return "SifreDegistirIstegi(mevcut_sifre=***, yeni_sifre=***)"

    __str__ = __repr__


class BenYaniti(BaseModel):
    """GET /api/v1/auth/ben yanıtı."""

    eczane_adi: str
    email: str


class MesajYaniti(BaseModel):
    mesaj: str
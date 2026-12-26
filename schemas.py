from datetime import date
from typing import Annotated, Dict, List, Literal, Optional, Union

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Düz sayı: "2", "1,5", "1.5" (rapor dozunda tablet/gün olarak okunur)
_DUZ_SAYI = re.compile(r"\s*-?\d+(?:[.,]\d+)?\s*")

Durum = Literal["UYGUN", "UYARI", "KESINTI_RISKI"]
RiskSeviyesi = Literal["DUSUK", "ORTA", "YUKSEK"]

# Takma hasta kodu: harf öneki + tire + rakam (örn. HASTA-0001). Ad-soyad veya
# 11 haneli T.C. kimlik numarası bu desene uymaz; yanlışlıkla gerçek kimlik girilmesini önler.
HASTA_KODU_DESENI = r"^[A-Za-z]{2,10}-\d{1,8}$"

# Tek istekte marka→etkin madde çözümlemesine girecek benzersiz ilaç adı üst sınırı (ana ilaç +
# aynı reçetedekiler + geçmiş). Geçmiş listesi de en fazla bu kadar kayıt alır.
ILAC_AD_SINIRI = 100
ILAC_AD_SINIRI_MESAJI = f"Tek istekte en fazla {ILAC_AD_SINIRI} farklı ilaç adı gönderilebilir."


class GecmisIlac(BaseModel):
    """Hastanın geçmişte kullandığı ilaç (önceki ilaç şartı kontrolü için)."""

    ilac_adi: str = Field(..., min_length=2)
    kullanim_gun: int = Field(..., ge=0, description="Toplam kullanım süresi (gün)")
    son_kullanim_tarihi: Optional[date] = Field(
        default=None,
        description=("İlacın son kullanıldığı/alındığı tarih (isteğe bağlı). Birlikte ödenmez kontrolü "
                     "son N gün içindeki kayıtları dikkate alır; boşsa tarih bilinmiyor sayılır."),
    )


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
    rapor_duzenleyen_brans: Optional[str] = Field(
        default=None, min_length=2, max_length=100,
        description=(
            "Raporu düzenleyen uzman hekimin branşı (reçeteyi yazan hekimden farklı olabilir). "
            "Boş = bilinmiyor; rapor düzenleyen branş kuralı olan ilaçlarda UYARI üretir."
        ),
    )
    rapor_metni: Optional[str] = Field(
        default=None, description="İlaç kullanım raporundaki serbest metin"
    )
    tahlil_tarihi: Optional[date] = Field(
        default=None, description="Rapordaki laboratuvar sonuçlarının tarihi (YYYY-MM-DD)"
    )
    gunluk_doz: Optional[float] = Field(default=None, gt=0, description="Reçetedeki günlük doz")
    recete_gun_sayisi: Optional[int] = Field(default=None, gt=0, description="Reçete süresi (gün)")
    gecmis_ilaclar: List[GecmisIlac] = Field(
        default_factory=list, max_length=ILAC_AD_SINIRI,
        description=f"Hastanın daha önce kullandığı ilaçlar (en fazla {ILAC_AD_SINIRI} kayıt)",
    )
    ayni_recetedeki_ilaclar: List[Annotated[str, Field(min_length=2, max_length=120)]] = Field(
        default_factory=list, max_length=20,
        description=("Aynı reçetedeki diğer ilaçların adları (en fazla 20, her biri en fazla 120 karakter). "
                     "Yalnızca ilaç adı yazın; hasta bilgisi girmeyin. Birlikte ödenmez kontrolünde kullanılır."),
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

    @model_validator(mode="after")
    def _benzersiz_ad_siniri(self):
        """Ana ilaç + aynı reçete + geçmiş: benzersiz ad sayısı sınırı aşılırsa 422 (ad yazılmaz)."""
        adlar = {self.ilac_adi, *self.ayni_recetedeki_ilaclar, *(g.ilac_adi for g in self.gecmis_ilaclar)}
        if len(adlar) > ILAC_AD_SINIRI:
            raise ValueError(ILAC_AD_SINIRI_MESAJI)
        return self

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


class HastaGecmisSorgu(BaseModel):
    """POST /api/v1/hasta/gecmis gövdesi. Hasta kodu URL'de taşınmaz (erişim günlüğüne düşmesin)."""

    hasta_kodu: str = Field(..., pattern=HASTA_KODU_DESENI)

    def __repr__(self) -> str:
        return "HastaGecmisSorgu(hasta_kodu=***)"

    __str__ = __repr__


# --------------------------------------------------------------- Eczacı Asistanı
# Şikayet metni modele gitmeden önce bu kalıplar için taranır; bulunursa 422 (değer geri yazılmaz).
KISISEL_VERI_KALIPLARI = (
    re.compile(r"(?<!\d)\d{11}(?!\d)"),                          # 11 haneli sayı (TC kimlik no)
    re.compile(r"(?:\+?\d[\s\-().]{0,2}){10,}"),                 # telefon: 10+ rakam (ayraçlı)
    re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+"),                      # e-posta
    re.compile(r"\bHASTA-\d+", re.IGNORECASE),                    # sentetik hasta kodu
    re.compile(r"\bSNT-\d+", re.IGNORECASE),                      # sentetik reçete no
)
KISISEL_VERI_MESAJI = (
    "Metin kişisel veri içeriyor gibi görünüyor (TC kimlik no, telefon, e-posta, hasta kodu ya da "
    "reçete no). Bunları silip yeniden deneyin."
)


def kisisel_veri_var_mi(metin: str) -> bool:
    return any(k.search(metin) for k in KISISEL_VERI_KALIPLARI)


class AsistanSorusu(BaseModel):
    """POST /api/v1/asistan/soru gövdesi. Hasta kimliği alanı yoktur; başka alan kabul edilmez."""

    model_config = ConfigDict(extra="forbid")

    sikayet: str = Field(..., min_length=1, max_length=1000)
    yas_grubu: Literal["yetiskin", "cocuk", "yasli", "bilinmiyor"]
    gebelik_emzirme: Literal["evet", "hayir", "bilinmiyor"]

    @field_validator("sikayet")
    @classmethod
    def _sikayet_dogrula(cls, deger: str) -> str:
        deger = deger.strip()
        if not deger:
            raise ValueError("Şikayet metni boş olamaz.")
        if kisisel_veri_var_mi(deger):
            raise ValueError(KISISEL_VERI_MESAJI)
        return deger

    def __repr__(self) -> str:  # soru metni log/hata çıktısına düşmesin
        return f"AsistanSorusu(sikayet=***, yas_grubu={self.yas_grubu!r}, gebelik_emzirme={self.gebelik_emzirme!r})"

    __str__ = __repr__


class AsistanYaniti(BaseModel):
    """Sabit yanıt şeması. 'uyari' her zaman sunucunun sabit metnidir."""

    mod: Literal["sahte", "llm"]
    kirmizi_bayrak_var: bool
    hekime_yonlendir: bool
    sorulacak_sorular: List[str] = Field(default_factory=list)
    kirmizi_bayraklar: List[str] = Field(default_factory=list)
    secenek_siniflari: List[str] = Field(default_factory=list)
    danismanlik_notlari: List[str] = Field(default_factory=list)
    uyari: str


class AsistanDurumu(BaseModel):
    """GET /api/v1/asistan/durum yanıtı: yalnızca mod."""

    mod: Literal["kapali", "sahte", "llm"]


class Ek4aAramaKaydi(BaseModel):
    """EK-4/A arama sonucu (yalnızca ilaç bilgisi; hasta verisi yok). etken_madde çapa marka
    listesinden/eşdeğer gruptan türetilmişse dolu, etken_madde_onay ile birlikte."""

    barkod: str
    ilac_adi: str
    kamu_no: Optional[str] = None
    esdeger_grup: Optional[str] = None
    indirim_durumu: Optional[str] = None
    pasiflenme_tarihi: Optional[date] = None
    pasif: bool = Field(description="Pasiflenme tarihi bugün ya da daha önce")
    liste_surumu: str
    eslesme: Literal["barkod", "ad"]
    etken_madde: Optional[List[str]] = Field(
        default=None, description="Türetilmiş etkin madde(ler); yoksa null. Eczacı onayı gerekebilir.")
    etken_madde_onay: Optional[Literal["bekliyor", "onayli"]] = None


class Ek4aAramaYaniti(BaseModel):
    sonuclar: List[Ek4aAramaKaydi]


class KaynakDurumu(BaseModel):
    """GET /api/v1/kaynak/durum yanıtı: yalnızca veri kaynağı modu."""

    mod: Literal["kapali", "sahte"]


class HastaGecmisYaniti(BaseModel):
    """POST /api/v1/hasta/gecmis yanıtı (yalnızca sentetik hastalar)."""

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


class ReceteSorgu(BaseModel):
    """POST /api/v1/medula/recete gövdesi (numara URL'de olmasın, erişim günlüğüne düşmesin)."""

    recete_no: str = Field(..., min_length=1, max_length=32)


class ReceteKaydiYaniti(BaseModel):
    """POST /api/v1/medula/recete yanıtı. Şu an yalnızca sahte kaynak (sentetik)."""

    kaynak: str
    sentetik: bool
    recete_no: str
    hasta_kodu: str
    ilac_adi: str
    icd_kodu: str
    ek_tani_kodlari: List[str] = Field(default_factory=list)
    hekim_brans: str
    recete_tarihi: date
    doz_semasi: Optional[str] = None
    kutu_adedi: Optional[int] = None


class BenYaniti(BaseModel):
    """GET /api/v1/auth/ben yanıtı."""

    eczane_adi: str
    email: str


class MesajYaniti(BaseModel):
    mesaj: str
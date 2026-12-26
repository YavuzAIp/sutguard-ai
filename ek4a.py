"""
EK-4/A "Bedeli Ödenecek İlaçlar Listesi" ana tablosu: hücre ayrıştırma, normalizasyon ve arama.

- Hasta verisi YOKTUR: yalnızca ilaç adı, barkod ve liste bilgileri.
- Etkin madde bu listede yoktur; ilaç adından TAHMİN EDİLMEZ. Yükleyici etken_madde yazmaz;
  etken_madde_turet.py çapa marka listesi + eşdeğer grup yayılımıyla doldurur (onay bekliyor).
- Kural motoru bu tabloyu okumaz (sut_rules.json'daki ek4a_kontrol yalnızca yapılandırma, aktif:false).
  ilac_cozumleme aktifse uygulama Ek4aDeposu.ilac_cozumle'yi motora çözümleyici olarak verir.
- Excel okuma (openpyxl) ek4a_yukle.py'dedir; bu modül sunucuda openpyxl gerektirmez.
"""
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from db import Ek4aIlac, veritabani_motoru
from rule_engine import IlacCozumlemeHatasi

# Ham dosyada başlık 3. satırda, 16 sütun; sütunlar KONUMA göre okunur.
BASLIK_SATIRI = 3
SUTUN_SAYISI = 16
FIYAT_SUTUNLARI = range(10, 14)  # 4 fiyat dilimi sütunu
ARAMA_EN_FAZLA = 50

_TR_ASCII = str.maketrans({
    "İ": "I", "I": "I", "ı": "i", "Ş": "S", "ş": "s", "Ğ": "G", "ğ": "g",
    "Ü": "U", "ü": "u", "Ö": "O", "ö": "o", "Ç": "C", "ç": "c",
    "Â": "A", "â": "a", "Î": "I", "î": "i", "Û": "U", "û": "u",
})
_TARIH = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})|(\d{4})-(\d{2})-(\d{2})")
# Türkçe sayı: binlik '.', ondalık ',' (1.000,50 / 151,25 / 100); binliksiz '10.5' de kabul
_SAYI = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?")
_BINLIKLI = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?")


def _tr_sayi(metin: str) -> float:
    if "," in metin or _BINLIKLI.fullmatch(metin):
        return float(metin.replace(".", "").replace(",", "."))
    return float(metin)


class Ek4aHatasi(IlacCozumlemeHatasi):
    """EK-4/A tablosu okunamadı (ayrıntı dışarı sızdırılmaz)."""


# "ad güç" öneki: ilk güç ifadesine (sayı + birim) kadar olan kısım ("jardiance 10 mg")
_GUC = re.compile(r"\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)* ?(?:mg|mcg|g|ml|iu|ui|u)\b")
_BITISIK_BIRIM = re.compile(r"(\d)(mg|mcg|ml|iu|ui)\b")


def cozumleme_adi(ilac_adi: Optional[str]) -> str:
    """ad_normalize + sayıya bitişik birimi ayırır ('10mg' -> '10 mg')."""
    return _BITISIK_BIRIM.sub(r"\1 \2", ad_normalize(ilac_adi))


def ad_guc_oneki(ad_normal: str) -> str:
    """Normalize addaki ilk güç ifadesine kadar olan önek; güç yoksa adın kendisi."""
    e = _GUC.search(ad_normal)
    return ad_normal[:e.end()] if e else ad_normal


ONEK_EN_AZ_AD = 3


def onek_kullanilir(onek: str) -> bool:
    """Önekte güçten önceki ad kısmı (boşluksuz) en az ONEK_EN_AZ_AD karakter mi."""
    e = _GUC.search(onek)
    return len((onek[:e.start()] if e else onek).replace(" ", "")) >= ONEK_EN_AZ_AD


# ------------------------------------------------------------------ Normalizasyon
def bosluk_indir(metin: Optional[str]) -> Optional[str]:
    """Satır sonu/sekme dahil tüm boşlukları tek boşluğa indirir; boşsa None."""
    if metin is None:
        return None
    temiz = " ".join(str(metin).split())
    return temiz or None


def ad_normalize(metin: Optional[str]) -> str:
    """Türkçe harfleri ASCII'ye çevirir (İ→I, ı→i, Ş→S...), küçük harf, tek boşluk.
    'İ'.lower() Python'da 'i̇' (noktalı) ürettiği için önce çeviri, sonra lower."""
    if not metin:
        return ""
    return " ".join(str(metin).translate(_TR_ASCII).lower().split())


def barkod_normalize(deger: Any) -> Optional[str]:
    """Barkodu metin olarak döndürür. float/int -> int -> metin; metindeki boşluklar silinir;
    Excel bilimsel gösterimi (8.69E+12) ve sondaki '.0' düzeltilir. Rakam dışı ise None."""
    if deger is None or isinstance(deger, bool):
        return None
    if isinstance(deger, float):
        if not deger.is_integer() or deger <= 0:  # NaN, sonsuz, kesirli, negatif
            return None
        return str(int(deger))
    if isinstance(deger, int):
        return str(deger) if deger > 0 else None
    metin = re.sub(r"\s+", "", str(deger))
    if not metin:
        return None
    if metin.isdigit():
        return metin  # baştaki sıfırlar korunur
    try:
        sayi = Decimal(metin.replace(",", "."))
    except InvalidOperation:
        return None
    if sayi <= 0 or sayi != sayi.to_integral_value():
        return None
    return str(int(sayi))


def eski_barkodlari_ayir(deger: Any) -> List[str]:
    """Eski barkod hücresi: tek sayı ya da virgül/satır sonu/boşluk ayrılmış liste."""
    if deger is None:
        return []
    if isinstance(deger, (int, float)):
        tek = barkod_normalize(deger)
        return [tek] if tek else []
    sonuc = []
    for parca in re.split(r"[,;/\s]+", str(deger)):
        b = barkod_normalize(parca)
        if b and b not in sonuc:
            sonuc.append(b)
    return sonuc


def _tarih_olustur(gun: int, ay: int, yil: int) -> Optional[date]:
    try:
        return date(yil, ay, gun)
    except ValueError:
        return None


def tarih_coz(deger: Any) -> Tuple[Optional[date], Optional[date], bool]:
    """
    Tarih hücresini çözer: (ilk_tarih, son_tarih, cozulemedi).
    - datetime/date hücre: tek tarih.
    - Metin ("01.04.2020\\n11.05.2023", "12.03.2021/ 26.05.2023"): bulunan tüm geçerli tarihler;
      birden fazlaysa SONUNCUSU geçerli tarihtir, ilki ayrıca saklanır.
    - Boş hücre: (None, None, False). Dolu ama çözülemeyen: (None, None, True) -> NULL.
    Sayı hücre (Excel seri no) tahmin edilmez: çözülemedi sayılır.
    """
    if deger is None or (isinstance(deger, str) and not deger.strip()):
        return None, None, False
    if isinstance(deger, datetime):
        return deger.date(), deger.date(), False
    if isinstance(deger, date):
        return deger, deger, False
    if not isinstance(deger, str):
        return None, None, True
    tarihler = []
    for e in _TARIH.finditer(deger):
        if e.group(1):
            t = _tarih_olustur(int(e.group(1)), int(e.group(2)), int(e.group(3)))
        else:
            t = _tarih_olustur(int(e.group(6)), int(e.group(5)), int(e.group(4)))
        if t is not None:
            tarihler.append(t)
    if not tarihler:
        return None, None, True
    return tarihler[0], tarihler[-1], False


def _metin(deger: Any) -> Optional[str]:
    """Genel hücre -> metin; float tam sayıysa '.0' olmadan; strip + tek boşluk."""
    if deger is None:
        return None
    if isinstance(deger, float) and deger.is_integer():
        deger = int(deger)
    return bosluk_indir(str(deger))


def _deger(deger: Any) -> Any:
    """Fiyat dilimi/iskonto hücresi: sayı ise sayı, değilse temiz metin."""
    if isinstance(deger, bool) or deger is None:
        return None if deger is None else str(deger)
    if isinstance(deger, (int, float)):
        return deger
    if isinstance(deger, (date, datetime)):
        return deger.isoformat()  # JSON'a yazılabilsin
    return bosluk_indir(str(deger))


def fiyat_basliklari(baslik_satiri: Sequence[Any]) -> List[Dict[str, Any]]:
    """Fiyat dilimi başlıkları OLDUĞU GİBİ saklanır; eşikler başlık metninden ayıklanır
    (ör. '151,25 TL ve üzeri' -> [151.25]). Eşik değerleri kodda sabit değildir."""
    sonuc = []
    for i in FIYAT_SUTUNLARI:
        ham = baslik_satiri[i] if i < len(baslik_satiri) else None
        metin = "" if ham is None else str(ham)
        esikler = [_tr_sayi(s) for s in _SAYI.findall(metin)]
        sonuc.append({"sira": i - FIYAT_SUTUNLARI.start + 1, "baslik": metin, "esikler": esikler})
    return sonuc


def baslik_dogrula(baslik_satiri: Sequence[Any]) -> None:
    """Yanlış dosya yüklenmesin: en az 16 sütun ve 2./3. sütun barkod/ilaç adı olmalı."""
    hucreler = list(baslik_satiri)
    if len([h for h in hucreler if h not in (None, "")]) < SUTUN_SAYISI:
        raise ValueError(f"Başlık satırında {SUTUN_SAYISI} sütun bekleniyordu.")
    if "barkod" not in ad_normalize(str(hucreler[1])) or "ilac" not in ad_normalize(str(hucreler[2])):
        raise ValueError("Başlık satırı EK-4/A biçiminde değil (2. sütun barkod, 3. sütun ilaç adı olmalı).")


# ------------------------------------------------------------------ Satır ayrıştırma
@dataclass
class Ek4aSatiri:
    barkod: Optional[str]
    kayit: Dict[str, Any]
    cozulemeyen_tarih: int = 0


@dataclass
class AyristirmaOzeti:
    satirlar: List[Ek4aSatiri] = field(default_factory=list)
    satir_sayisi: int = 0
    cozulemeyen_tarih: int = 0
    bos_barkod: int = 0
    yinelenen_barkod: int = 0
    bos_ad: int = 0

    def gecerli_kayitlar(self) -> List[Dict[str, Any]]:
        """Boş barkodlu ya da adsız satırlar atlanır; yinelenen barkodda SON satır geçerlidir."""
        sozluk: Dict[str, Dict[str, Any]] = {}
        for s in self.satirlar:
            if s.barkod and s.kayit["ilac_adi"]:
                sozluk[s.barkod] = s.kayit
        return list(sozluk.values())


def satiri_ayristir(hucreler: Sequence[Any], fiyat_baslik: List[Dict[str, Any]], surum: str) -> Ek4aSatiri:
    h = list(hucreler) + [None] * (SUTUN_SAYISI - len(hucreler))
    barkod = barkod_normalize(h[1])
    ham_ad = None if h[2] is None else str(h[2])
    tarih_ham, cozulemeyen, tarihler = {}, 0, {}
    for anahtar, i in (("liste_giris", 6), ("aktiflenme", 7), ("pasiflenme", 8)):
        ilk, son, hatali = tarih_coz(h[i])
        cozulemeyen += int(hatali)
        tarihler[anahtar] = (ilk, son)
        if isinstance(h[i], str) and (hatali or ilk != son):
            tarih_ham[anahtar] = h[i]  # birden fazla tarihli / çözülemeyen ham metin denetim için
    kayit = {
        "kamu_no": _metin(h[0]),
        "barkod": barkod,
        "ilac_adi": bosluk_indir(ham_ad),
        "ilac_adi_ham": ham_ad,
        "ilac_adi_normal": ad_normalize(ham_ad),
        "eski_barkodlar": eski_barkodlari_ayir(h[3]),
        "esdeger_grup": _metin(h[4]),
        "terapotik_referans_grubu": _metin(h[5]),
        "ilk_giris_tarihi": tarihler["liste_giris"][0],
        "liste_giris_tarihi": tarihler["liste_giris"][1],
        "aktiflenme_tarihi": tarihler["aktiflenme"][1],
        "pasiflenme_tarihi": tarihler["pasiflenme"][1],
        "tarih_ham": tarih_ham or None,
        "indirim_durumu": _metin(h[9]),  # "FİYAT KORUMALI " -> "FİYAT KORUMALI"
        "fiyat_dilimleri": [{**b, "deger": _deger(h[i])} for b, i in zip(fiyat_baslik, FIYAT_SUTUNLARI)],
        "ozel_iskonto": _metin(h[14]),
        "eczaci_iskonto": _metin(h[15]),
        "etken_madde": None,  # EK-4/A'da yok; addan tahmin edilmez
        "liste_surumu": surum,
    }
    return Ek4aSatiri(barkod=barkod, kayit=kayit, cozulemeyen_tarih=cozulemeyen)


def satirlari_ayristir(baslik: Sequence[Any], veri_satirlari, surum: str) -> AyristirmaOzeti:
    baslik_dogrula(baslik)
    fb = fiyat_basliklari(baslik)
    ozet = AyristirmaOzeti()
    gorulen = set()
    for hucreler in veri_satirlari:
        if hucreler is None or all(c is None or (isinstance(c, str) and not c.strip()) for c in hucreler):
            continue  # tamamen boş satır sayılmaz
        s = satiri_ayristir(hucreler, fb, surum)
        ozet.satirlar.append(s)
        ozet.satir_sayisi += 1
        ozet.cozulemeyen_tarih += s.cozulemeyen_tarih
        ozet.bos_ad += int(not s.kayit["ilac_adi"])
        if not s.barkod:
            ozet.bos_barkod += 1
        elif s.barkod in gorulen:
            ozet.yinelenen_barkod += 1
        else:
            gorulen.add(s.barkod)
    return ozet


# ------------------------------------------------------------------ Arama
def _like_kacir(metin: str) -> str:
    return metin.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Ek4aDeposu:
    """EK-4/A tablosunda ilaç adı/barkod araması. Hasta verisi almaz, yazmaz."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def ek4a_ara(self, metin: str, limit: int = 10, bugun: Optional[date] = None) -> List[Dict[str, Any]]:
        """
        Barkod TAM eşleşmesi önce gelir; sonra normalize edilmiş adda TÜM kelimeleri içeren
        kayıtlar (ada göre sıralı). Pasiflenme tarihi bugün ya da daha önce olanlar pasif=True.
        """
        limit = max(1, min(int(limit), ARAMA_EN_FAZLA))
        bugun = bugun or date.today()
        kelimeler = ad_normalize(metin).split()
        if not kelimeler:
            return []
        barkod = barkod_normalize(metin) if re.fullmatch(r"[\d\s]+", metin.strip()) else None
        t = Ek4aIlac.__table__
        try:
            with self._engine.connect() as b:
                sonuc = []
                if barkod:
                    sonuc += b.execute(select(t).where(t.c.barkod == barkod)).all()
                kosul = [t.c.ilac_adi_normal.like(f"%{_like_kacir(k)}%", escape="\\") for k in kelimeler]
                sorgu = select(t).where(*kosul)
                if barkod:
                    sorgu = sorgu.where(t.c.barkod != barkod)
                sonuc += b.execute(sorgu.order_by(t.c.ilac_adi_normal, t.c.barkod).limit(limit)).all()
        except SQLAlchemyError as hata:
            raise Ek4aHatasi("EK-4/A tablosu okunamadı.") from hata
        cikti = []
        for k in sonuc[:limit]:
            cikti.append({
                "barkod": k.barkod,
                "ilac_adi": k.ilac_adi,
                "kamu_no": k.kamu_no,
                "esdeger_grup": k.esdeger_grup,
                "indirim_durumu": k.indirim_durumu,
                "pasiflenme_tarihi": k.pasiflenme_tarihi,
                "pasif": k.pasiflenme_tarihi is not None and k.pasiflenme_tarihi <= bugun,
                "liste_surumu": k.liste_surumu,
                "eslesme": "barkod" if barkod and k.barkod == barkod else "ad",
                "etken_madde": k.etken_madde,
                "etken_madde_onay": k.etken_madde_onay,
            })
        return cikti

    def ilac_cozumle(self, ilac_adi: str) -> Optional[Dict[str, Any]]:
        """
        Marka adı -> etkin madde: {"etken_madde": [...], "onay_bekliyor": bool} ya da None.
        Önce normalize adın TAM eşleşmesi, yoksa "ad güç" öneki (kelime sınırında) aranır.
        Birden fazla ürün eşleşirse hepsinin etken_madde'si aynıysa döner; farklıysa, biri
        NULL'sa ya da hiç eşleşme yoksa None (tahmin yok). Okuma hatasında Ek4aHatasi.
        """
        return self.ilac_cozumle_toplu([ilac_adi])[ilac_adi]

    def ilac_cozumle_toplu(self, adlar: Sequence[str]) -> Dict[str, Optional[Dict[str, Any]]]:
        """
        ilac_cozumle'nin toplu hali: tüm adlar için TEK sorgu (tam adlar + "ad güç" önekleri),
        eşleştirme kuralları ilac_cozumle ile aynıdır. Dönüş: {ad: sonuç ya da None}; tekrar eden
        ad bir kez çözülür. Okuma hatasında Ek4aHatasi (ayrıntı ve adlar mesaja yazılmaz).
        """
        normal = {ad: cozumleme_adi(ad) for ad in dict.fromkeys(adlar)}
        tum = {n: ad_guc_oneki(n) for n in set(normal.values()) if n}
        if not tum:
            return {ad: None for ad in normal}
        # Önek eşleşmesi yalnızca güçten önceki ad kısmı en az ONEK_EN_AZ_AD karakterse; daha kısa
        # adlar yalnızca tam adla eşleşir (çok satır dönmesin), yoksa çözümlenmeden kalır.
        onekler = {n: o for n, o in tum.items() if onek_kullanilir(o)}
        t = Ek4aIlac.__table__
        kosul = or_(t.c.ilac_adi_normal.in_(sorted(set(tum) | set(onekler.values()))),
                    *(t.c.ilac_adi_normal.like(f"{_like_kacir(o)} %", escape="\\")
                      for o in sorted(set(onekler.values()))))
        try:
            with self._engine.connect() as b:
                satirlar = b.execute(select(t.c.ilac_adi_normal, t.c.etken_madde, t.c.etken_madde_onay)
                                     .where(kosul)).all()
        except SQLAlchemyError as hata:
            raise Ek4aHatasi("EK-4/A tablosu okunamadı.") from hata

        def coz(n: str) -> Optional[Dict[str, Any]]:
            eslesen = [s for s in satirlar if s.ilac_adi_normal == n]
            if not eslesen and n in onekler:
                o = onekler[n]
                eslesen = [s for s in satirlar if s.ilac_adi_normal == o or s.ilac_adi_normal.startswith(o + " ")]
            degerler = {tuple(s.etken_madde) if s.etken_madde else None for s in eslesen}
            if len(degerler) != 1 or None in degerler:
                return None
            return {
                "etken_madde": list(next(iter(degerler))),
                "onay_bekliyor": any(s.etken_madde_onay != "onayli" for s in eslesen),
            }

        cozulmus = {n: coz(n) for n in tum}
        return {ad: (cozulmus[n] if n else None) for ad, n in normal.items()}


def ek4a_deposu_ortamdan() -> Optional[Ek4aDeposu]:
    """DATABASE_URL tanımlıysa Ek4aDeposu, değilse None (arama 503 döner)."""
    url = os.environ.get("DATABASE_URL", "").strip()
    return Ek4aDeposu(veritabani_motoru(url)) if url else None

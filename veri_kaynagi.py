"""
Medula veri kaynağı soyutlaması (YALNIZCA SENTETİK VERİ).

Amaç: ileride resmi bir Medula/SGK entegrasyonu gelirse kural motoruna dokunmadan yeni bir
VeriKaynagi alt sınıfı olarak takılabilsin. Bu modülde Medula'ya ya da SGK'ya bağlanan, ekran
kazıyan, tarayıcı otomasyonu yapan, ekran okuyan ya da Medula kullanıcı adı/şifresi isteyen
HİÇBİR kod yoktur ve eklenmemelidir. Resmi entegrasyon yalnızca SGK'nın yetki ve belgeleriyle
yazılabilir.

MEDULA_MOD ortam değişkeni:
  kapali (varsayılan) -> kaynak yok; sistem eskisi gibi çalışır.
  sahte               -> SahteMedulaKaynagi: bellekteki deterministik sentetik veri.
  başka her değer      -> açılış hatası (gerçek bağlantı desteklenmez).

Günlüğe (log) hasta kodu, reçete numarası, reçete içeriği, ilaç adı ya da tanı YAZILMAZ;
hata mesajları da bunları içermez.
"""
import abc
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from rule_engine import GecmisKaynagiHatasi
from schemas import GecmisIlac

logger = logging.getLogger(__name__)

MOD_KAPALI = "kapali"
MOD_SAHTE = "sahte"
GECERLI_MODLAR = (MOD_KAPALI, MOD_SAHTE)

# Sahte kaynağın reçete numaraları "SNT-" önekiyle başlar: gerçek bir reçete numarasıyla
# karıştırılamaz ve istek bu biçimde değilse kaynağa hiç sorulmaz.
SENTETIK_RECETE_DESENI = re.compile(r"SNT-\d{4}")


class VeriKaynagiHatasi(GecmisKaynagiHatasi):
    """Kaynağa ulaşılamadı. Kural motoru bunu GecmisKaynagiHatasi olarak yakalar (UYARI üretir)."""


class KayitBulunamadi(LookupError):
    """İstenen hasta ya da reçete kaynakta yok. Mesaj aranan kodu İÇERMEZ."""


@dataclass(frozen=True)
class GecmisKayit:
    """Bir ilacın hastadaki toplam kullanım günü (kural motorundaki GecmisIlac karşılığı)."""

    ilac_adi: str
    kullanim_gun: int

    def gecmis_ilac(self) -> GecmisIlac:
        return GecmisIlac(ilac_adi=self.ilac_adi, kullanim_gun=self.kullanim_gun)


@dataclass(frozen=True)
class ReceteKaydi:
    """Kaynaktan gelen reçete; alanları ReceteGirdi'deki aynı adlı alanlara karşılık gelir."""

    recete_no: str
    hasta_kodu: str
    ilac_adi: str
    icd_kodu: str
    hekim_brans: str
    recete_tarihi: date
    doz_semasi: Optional[str] = None
    kutu_adedi: Optional[int] = None
    ek_tani_kodlari: Tuple[str, ...] = field(default_factory=tuple)
    sentetik: bool = True

    def __repr__(self) -> str:  # reçete içeriği log/hata çıktısına düşmesin
        return "ReceteKaydi(***)"


class VeriKaynagi(abc.ABC):
    """Hasta geçmişi ve reçete sağlayan kaynak. Alt sınıflar ağ/IO hatasını VeriKaynagiHatasi'na çevirir."""

    ad: str = "tanimsiz"

    @abc.abstractmethod
    def hasta_gecmisi(self, hasta_kodu: str) -> List[GecmisKayit]:
        """Hastanın ilaç adına göre toplanmış geçmişi. Hasta yoksa KayitBulunamadi."""

    @abc.abstractmethod
    def recete_getir(self, recete_no: str) -> ReceteKaydi:
        """Reçete numarasına göre reçete. Yoksa KayitBulunamadi."""

    def gecmis_kaynagi(self) -> Callable[[str], Optional[List[GecmisIlac]]]:
        """Kural motorunun beklediği sözleşmeye uyarlayıcı: hasta yoksa None, erişim hatasında
        VeriKaynagiHatasi (GecmisKaynagiHatasi alt sınıfı)."""

        def _kaynak(hasta_kodu: str) -> Optional[List[GecmisIlac]]:
            try:
                return [k.gecmis_ilac() for k in self.hasta_gecmisi(hasta_kodu)]
            except KayitBulunamadi:
                return None

        return _kaynak


# ------------------------------------------------------------------ Sahte kaynak
def _sentetik_receteler() -> Dict[str, ReceteKaydi]:
    """Sabit sentetik reçeteler; hasta kodları seed_sentetik ile aynı takma kod biçiminde."""
    gun = date(2026, 11, 2)
    kayitlar = [
        ReceteKaydi("SNT-0001", "HASTA-0001", "Metformin 1000 mg tablet", "E11.6", "Dahiliye", gun, "2*1", 1),
        ReceteKaydi("SNT-0002", "HASTA-0002", "Atorvastatin 20 mg tablet", "E78", "Kardiyoloji", gun, "1*1", 1),
        ReceteKaydi("SNT-0003", "HASTA-0003", "Adalimumab 40 mg enjektör", "M06.9", "Romatoloji", gun, None, 1),
        # Rutin kontrol tanısı, ek tanı yok: RUTIN_KONTROL_TANISI kesinti riski örneği
        ReceteKaydi("SNT-0004", "HASTA-0004", "Metformin 1000 mg tablet", "Z00.0", "Aile Hekimliği",
                    gun - timedelta(days=3), "2*1", 1),
        ReceteKaydi("SNT-0005", "HASTA-0005", "Metformin 1000 mg tablet", "Z00.0", "Aile Hekimliği",
                    gun, "2*1", 1, ("E11.6",)),
    ]
    return {k.recete_no: k for k in kayitlar}


class SahteMedulaKaynagi(VeriKaynagi):
    """Ağ bağlantısı YOK. Geçmiş seed_sentetik'in deterministik verisinden, reçeteler sabit listeden."""

    ad = "sahte"

    def __init__(self) -> None:
        from seed_sentetik import sentetik_veri_uret  # yalnızca sahte modda yüklenir

        self._gecmis: Dict[str, List[GecmisKayit]] = {}
        for hasta in sentetik_veri_uret():
            toplam: Dict[str, int] = {}
            for r in hasta["receteler"]:
                toplam[r["ilac_adi"]] = toplam.get(r["ilac_adi"], 0) + int(r["prescription_days"] or 0)
            self._gecmis[hasta["patient_code"]] = [GecmisKayit(ad, gun) for ad, gun in sorted(toplam.items())]
        self._receteler = _sentetik_receteler()

    def hasta_gecmisi(self, hasta_kodu: str) -> List[GecmisKayit]:
        kayitlar = self._gecmis.get(hasta_kodu.strip().upper())
        if kayitlar is None:
            raise KayitBulunamadi("Hasta sahte kaynakta bulunamadı.")
        return list(kayitlar)

    def recete_getir(self, recete_no: str) -> ReceteKaydi:
        no = recete_no.strip().upper()
        if not SENTETIK_RECETE_DESENI.fullmatch(no) or no not in self._receteler:
            raise KayitBulunamadi("Reçete sahte kaynakta bulunamadı.")
        return self._receteler[no]


# ----------------------------------------------------------------------- Ortam
def medula_modu() -> str:
    return os.environ.get("MEDULA_MOD", MOD_KAPALI).strip().lower() or MOD_KAPALI


def veri_kaynagi_ortamdan() -> Optional[VeriKaynagi]:
    """kapali: None. sahte: SahteMedulaKaynagi. Diğer değerler: açılış hatası."""
    mod = medula_modu()
    if mod == MOD_KAPALI:
        return None
    if mod == MOD_SAHTE:
        logger.info("Medula veri kaynağı: sahte (sentetik veri, bağlantı yok).")
        return SahteMedulaKaynagi()
    raise RuntimeError(
        f"MEDULA_MOD yalnızca {' ya da '.join(GECERLI_MODLAR)} olabilir. Gerçek Medula/SGK "
        "bağlantısı bu sürümde yoktur; resmi entegrasyon SGK yetkisi ve belgeleriyle eklenir."
    )

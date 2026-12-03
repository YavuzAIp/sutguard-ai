"""
Anonim kesinti istatistiği — "hangi SUT kuralı kaç kez tetiklendi?"

Varsayılan KAPALI. Yalnızca ISTATISTIK_AKTIF=1 ve DATABASE_URL tanımlıysa açılır.

Kaydedilen alanlar (yalnızca bunlar): gün (saatsiz), ilaç grubu kodu, genel durum,
kural kodu, kural durumu ve sayaç. Rapor metni, hasta kodu, ilaç adı, hekim branşı,
tahlil tarihi, doz, laboratuvar değerleri, tam ICD kodu, kural mesajları, IP veya istek
başlıkları bu modüle hiç ULAŞMAZ: analiz yanıtından önce IstatistikOlayi'na yalnızca izinli
alanlar kopyalanır.

Kayıt hatası analiz yanıtını asla bozmaz: hata yutulur ve yalnızca hata türü loglanır.
"""
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from db import ISTATISTIK_GRUPSUZ, IstatistikKural, IstatistikSonuc, veritabani_motoru
from schemas import AnalizYaniti

logger = logging.getLogger(__name__)

KUCUK_HUCRE_ESIGI = 5
DURUM_SIRASI = {"KESINTI_RISKI": 0, "UYARI": 1, "UYGUN": 2}
# Kodlar kural setinden üretilir (kullanıcı girdisi değildir); yine de biçim denetlenir.
_KOD_DESENI = re.compile(r"[A-Z0-9_]{1,50}")


class IstatistikHatasi(Exception):
    """İstatistik veritabanı okunamadı."""


@dataclass(frozen=True)
class IstatistikOlayi:
    """Bir analizden istatistiğe aktarılan TEK veri: izinli alanlar dışında hiçbir şey."""

    tarih: date
    ilac_grubu: str
    genel_durum: str
    kurallar: Tuple[Tuple[str, str], ...]  # (kural_kodu, kural_durumu)

    @classmethod
    def yanittan(cls, yanit: AnalizYaniti, tarih: Optional[date] = None) -> "IstatistikOlayi":
        grup = yanit.ilac_grubu if yanit.ilac_grubu and _KOD_DESENI.fullmatch(yanit.ilac_grubu) else ISTATISTIK_GRUPSUZ
        kurallar = tuple(
            (k.kural_kodu, k.durum) for k in yanit.kural_sonuclari if _KOD_DESENI.fullmatch(k.kural_kodu)
        )
        return cls(tarih=tarih or date.today(), ilac_grubu=grup, genel_durum=yanit.genel_durum, kurallar=kurallar)


def maskele(sayi: int):
    """Küçük hücre koruması: 5'ten az sayılar '<5' olarak döner."""
    return "<5" if sayi < KUCUK_HUCRE_ESIGI else int(sayi)


def _artir(baglanti: Connection, tablo, anahtar: Dict, miktar: int) -> None:
    """Sayaç satırını atomik olarak artırır (yoksa oluşturur)."""
    lehce = baglanti.dialect.name
    if lehce in ("postgresql", "sqlite"):
        if lehce == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        ifade = insert(tablo).values(**anahtar, sayi=miktar)
        ifade = ifade.on_conflict_do_update(
            index_elements=list(anahtar), set_={"sayi": tablo.c.sayi + ifade.excluded.sayi}
        )
        baglanti.execute(ifade)
        return
    # Diğer veritabanları için genel yol (eşzamanlılıkta ON CONFLICT kadar güvenli değildir)
    kosul = [tablo.c[k] == v for k, v in anahtar.items()]
    sonuc = baglanti.execute(update(tablo).where(*kosul).values(sayi=tablo.c.sayi + miktar))
    if sonuc.rowcount == 0:
        baglanti.execute(tablo.insert().values(**anahtar, sayi=miktar))


class IstatistikDeposu:
    def __init__(self, engine: Engine):
        self._engine = engine

    def kaydet(self, olay: IstatistikOlayi) -> bool:
        """Olayı sayaçlara ekler. ASLA istisna fırlatmaz; başarıyı bool olarak döner."""
        try:
            with self._engine.begin() as b:
                _artir(b, IstatistikSonuc.__table__, {
                    "tarih": olay.tarih, "ilac_grubu": olay.ilac_grubu, "genel_durum": olay.genel_durum,
                }, 1)
                for (kod, durum), adet in sorted(Counter(olay.kurallar).items()):
                    _artir(b, IstatistikKural.__table__, {
                        "tarih": olay.tarih, "ilac_grubu": olay.ilac_grubu, "genel_durum": olay.genel_durum,
                        "kural_kodu": kod, "kural_durumu": durum,
                    }, adet)
            return True
        except Exception as hata:  # noqa: BLE001 — kayıt analizi asla bozmamalı
            # Yalnızca hata türü: mesaj/parametreler loga yazılmaz.
            logger.warning("İstatistik kaydı atlandı (%s).", type(hata).__name__)
            return False

    def ozet(self, gun: int, bugun: Optional[date] = None) -> Dict:
        bitis = bugun or date.today()
        baslangic = bitis - timedelta(days=gun - 1)
        S, K = IstatistikSonuc, IstatistikKural
        try:
            with self._engine.connect() as b:
                genel = b.execute(
                    select(S.genel_durum, func.sum(S.sayi))
                    .where(S.tarih >= baslangic, S.tarih <= bitis)
                    .group_by(S.genel_durum)
                ).all()
                kurallar = b.execute(
                    select(K.kural_kodu, K.kural_durumu, func.sum(K.sayi))
                    .where(K.tarih >= baslangic, K.tarih <= bitis)
                    .group_by(K.kural_kodu, K.kural_durumu)
                ).all()
        except SQLAlchemyError as hata:
            raise IstatistikHatasi("İstatistik okunamadı.") from hata

        return {
            "gun": gun,
            "baslangic": baslangic,
            "bitis": bitis,
            "kucuk_hucre_esigi": KUCUK_HUCRE_ESIGI,
            "genel_durum_dagilimi": [
                {"genel_durum": d, "sayi": maskele(int(n))}
                for d, n in sorted(genel, key=lambda r: DURUM_SIRASI.get(r[0], 9))
            ],
            "kurallar": [
                {"kural_kodu": k, "durum": d, "sayi": maskele(int(n))}
                for k, d, n in sorted(kurallar, key=lambda r: (r[0], DURUM_SIRASI.get(r[1], 9)))
            ],
        }


def istatistik_aktif_mi() -> bool:
    return (os.environ.get("ISTATISTIK_AKTIF", "").strip() == "1"
            and bool(os.environ.get("DATABASE_URL", "").strip()))


def istatistik_deposu_ortamdan() -> Optional[IstatistikDeposu]:
    """Varsayılan kapalı: ISTATISTIK_AKTIF=1 ve DATABASE_URL yoksa None."""
    if not istatistik_aktif_mi():
        return None
    return IstatistikDeposu(veritabani_motoru(os.environ["DATABASE_URL"].strip()))

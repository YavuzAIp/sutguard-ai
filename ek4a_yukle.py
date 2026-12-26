"""
EK-4/A ilaç listesini (xlsx) ek4a_ilac tablosuna yükler.

Kullanım:
    python ek4a_yukle.py DOSYA.xlsx --surum 2026-10-02 [--kuru-calistir]

- Bağlantı adresi yalnızca DATABASE_URL'den okunur ve ekrana/loga yazılmaz.
- Tek işlemde (transaction) yüklenir: aynı barkod varsa güncellenir (upsert). Listede olmayan
  eski kayıtlara DOKUNULMAZ; bunların sayısı (liste_surumu farkı) raporda görünür.
- Etkin madde sütunları (etken_madde, etken_madde_kaynagi, etken_madde_onay) güncellemede
  korunur; yeni satırda NULL'dır (etken_madde_turet.py doldurur).
- --kuru-calistir: veritabanına bağlanmaz/yazmaz; yalnızca sayıları yazdırır.
- Çıktıda ilaç adları listelenmez; yalnızca sayılar.
- Gerçek xlsx dosyası depoya konmaz (veri/ klasörü .gitignore'da).
"""
import argparse
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from db import ETKEN_MADDE_SUTUNLARI, Ek4aIlac, Ek4aSurum, ek4a_sutunlarini_guncelle, veritabani_motoru
from ek4a import BASLIK_SATIRI, AyristirmaOzeti, satirlari_ayristir

PARTI = 500


def dosyayi_oku(yol: Path, surum: str) -> AyristirmaOzeti:
    """xlsx'in ilk sayfasını okur; başlık 3. satırda, veriler 4. satırdan itibaren."""
    from openpyxl import load_workbook  # yalnızca yükleyicide gerekli (sunucu bağımlılığı değil)

    kitap = load_workbook(yol, read_only=True, data_only=True)
    try:
        sayfa = kitap.worksheets[0]
        satirlar = sayfa.iter_rows(min_row=BASLIK_SATIRI, values_only=True)
        baslik = next(satirlar, None)
        if baslik is None:
            raise ValueError("Dosyada başlık satırı yok.")
        return satirlari_ayristir(baslik, satirlar, surum)
    finally:
        kitap.close()


def _upsert_ifadesi(engine: Engine):
    ad = engine.dialect.name
    if ad == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif ad == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError(f"Desteklenmeyen veritabanı: {ad}")
    return insert


def yukle(engine: Engine, ozet: AyristirmaOzeti, surum: str, dosya_adi: str,
          simdi: Optional[datetime] = None) -> Dict[str, Any]:
    """Tek işlemde upsert. Hata olursa hiçbir satır yazılmaz (işlem geri alınır)."""
    simdi = simdi or datetime.now(timezone.utc).replace(tzinfo=None)
    kayitlar = [{**k, "yuklenme_zamani": simdi} for k in ozet.gecerli_kayitlar()]
    insert = _upsert_ifadesi(engine)
    t = Ek4aIlac.__table__
    # Etkin madde sütunları (etken_madde_turet.py / eczacı onayı) yeniden yüklemede ezilmez
    guncellenecek = [c.name for c in t.columns if c.name not in ("id", "barkod", *ETKEN_MADDE_SUTUNLARI)]
    with engine.begin() as b:
        once = b.scalar(select(func.count()).select_from(t))
        for i in range(0, len(kayitlar), PARTI):
            ifade = insert(t).values(kayitlar[i:i + PARTI])
            ifade = ifade.on_conflict_do_update(
                index_elements=[t.c.barkod],
                set_={ad: ifade.excluded[ad] for ad in guncellenecek},
            )
            b.execute(ifade)
        s = insert(Ek4aSurum.__table__).values(
            surum=surum, kaynak_dosya_adi=dosya_adi, yuklenme_zamani=simdi, satir_sayisi=len(kayitlar))
        b.execute(s.on_conflict_do_update(
            index_elements=[Ek4aSurum.__table__.c.surum],
            set_={"kaynak_dosya_adi": s.excluded.kaynak_dosya_adi,
                  "yuklenme_zamani": s.excluded.yuklenme_zamani,
                  "satir_sayisi": s.excluded.satir_sayisi}))
        sonra = b.scalar(select(func.count()).select_from(t))
        eski = b.execute(select(t.c.liste_surumu, func.count()).where(t.c.liste_surumu != surum)
                         .group_by(t.c.liste_surumu).order_by(t.c.liste_surumu)).all()
    return {
        "yazilan": len(kayitlar),
        "yeni": sonra - once,
        "guncellenen": len(kayitlar) - (sonra - once),
        "toplam": sonra,
        "listede_olmayan_eski": {s: n for s, n in eski},
    }


def _surum_dogrula(deger: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", deger):
        raise argparse.ArgumentTypeError("--surum YYYY-AA-GG biçiminde olmalı (ör. 2026-10-02)")
    try:
        datetime.strptime(deger, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError("--surum geçerli bir tarih değil")
    return deger


def _ozet_yaz(ozet: AyristirmaOzeti) -> None:
    print(f"Satır sayısı: {ozet.satir_sayisi}")
    print(f"Çözülemeyen tarih hücresi: {ozet.cozulemeyen_tarih}")
    print(f"Boş/geçersiz barkod: {ozet.bos_barkod}")
    print(f"Yinelenen barkod: {ozet.yinelenen_barkod}")
    print(f"İlaç adı boş (atlanır): {ozet.bos_ad}")
    print(f"Yüklenecek benzersiz kayıt: {len(ozet.gecerli_kayitlar())}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="EK-4/A ilaç listesini (xlsx) veritabanına yükler.")
    ap.add_argument("dosya", type=Path, help="EK-4/A xlsx dosyasının yolu")
    ap.add_argument("--surum", required=True, type=_surum_dogrula, help="Liste sürümü, ör. 2026-10-02")
    ap.add_argument("--kuru-calistir", action="store_true", help="Veritabanına yazmadan sayıları göster")
    arg = ap.parse_args(argv)

    if not arg.dosya.is_file():
        print("Dosya bulunamadı.", file=sys.stderr)
        return 2
    try:
        ozet = dosyayi_oku(arg.dosya, arg.surum)
    except Exception as hata:  # openpyxl/biçim hataları: ilaç adı içeren ayrıntı yazdırılmaz
        mesaj = str(hata) if isinstance(hata, ValueError) else type(hata).__name__
        print(f"Dosya okunamadı: {mesaj}", file=sys.stderr)
        return 2
    _ozet_yaz(ozet)
    if arg.kuru_calistir:
        print("Kuru çalıştırma: veritabanına yazılmadı.")
        return 0

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL tanımlı değil; yükleme yapılmadı.", file=sys.stderr)
        return 1
    motor = veritabani_motoru(url)
    try:
        Ek4aIlac.__table__.create(motor, checkfirst=True)
        Ek4aSurum.__table__.create(motor, checkfirst=True)
        ek4a_sutunlarini_guncelle(motor)  # PostgreSQL: eski tabloya etkin madde sütunları
        sonuc = yukle(motor, ozet, arg.surum, arg.dosya.name)
    except SQLAlchemyError:
        print("Veritabanı hatası: yükleme geri alındı, hiçbir satır yazılmadı.", file=sys.stderr)
        return 1
    finally:
        motor.dispose()
    print(f"Yazılan: {sonuc['yazilan']} (yeni {sonuc['yeni']}, güncellenen {sonuc['guncellenen']}); "
          f"tablodaki toplam: {sonuc['toplam']}")
    if sonuc["listede_olmayan_eski"]:
        for s, n in sonuc["listede_olmayan_eski"].items():
            print(f"Bu listede olmayan eski kayıt (liste_surumu {s}): {n} — dokunulmadı")
    else:
        print("Bu listede olmayan eski kayıt yok.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

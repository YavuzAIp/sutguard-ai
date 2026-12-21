"""
Eczane ve kullanıcı oluşturur (genel kayıt uç noktası yoktur; hesaplar bu betikle açılır).

Kullanım:
    DATABASE_URL ortam değişkenini ayarlayın, sonra:
    python kullanici_olustur.py --eczane-adi "..." --email kullanici@alan.adi \
        [--eczaci-adi "..."] [--il-ilce "..."] [--telefon "..."]

- Şifre komut satırı argümanı olarak ALINMAZ (kabuk geçmişine ve süreç listesine düşer);
  getpass ile iki kez sorulur ve ekrana yazılmaz.
- Bağlantı adresi yalnızca DATABASE_URL'den okunur ve ekrana yazılmaz.
- Eksik tablolar oluşturulur (db_init.py ile aynı).
"""
import argparse
import getpass
import os
import sys
from typing import Callable, List, Optional

from sqlalchemy.exc import SQLAlchemyError

from auth import KimlikDeposu, KimlikHatasi, KullaniciVarHatasi, SifreKuraliHatasi, sifre_kurali
from db import tablolari_olustur, veritabani_motoru


def _ayristirici() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SUTGuard AI eczane kullanıcısı oluşturur.")
    p.add_argument("--eczane-adi", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--eczaci-adi")
    p.add_argument("--il-ilce")
    p.add_argument("--telefon")
    return p


def main(argv: Optional[List[str]] = None, sifre_iste: Callable[[str], str] = getpass.getpass) -> int:
    args = _ayristirici().parse_args(argv)
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL tanımlı değil; kullanıcı oluşturulmadı.", file=sys.stderr)
        return 1

    sifre = sifre_iste("Şifre (en az 12 karakter, ekranda görünmez): ")
    tekrar = sifre_iste("Şifre (tekrar): ")
    if sifre != tekrar:
        print("Şifreler eşleşmiyor; kullanıcı oluşturulmadı.", file=sys.stderr)
        return 1
    try:
        sifre_kurali(sifre)
    except SifreKuraliHatasi as hata:
        print(f"{hata} Kullanıcı oluşturulmadı.", file=sys.stderr)
        return 1

    motor = veritabani_motoru(url)
    try:
        tablolari_olustur(motor)
        depo = KimlikDeposu(motor)
        eczane = {"ad": args.eczane_adi, "eczaci_adi": args.eczaci_adi,
                  "il_ilce": args.il_ilce, "telefon": args.telefon}
        user_id = depo.kullanici_olustur(eczane, args.email, sifre)
    except KullaniciVarHatasi as hata:
        print(f"{hata} Kullanıcı oluşturulmadı.", file=sys.stderr)
        return 1
    except (KimlikHatasi, SQLAlchemyError):
        # Ayrıntı yazılmaz: hata metni bağlantı adresini içerebilir
        print("Veritabanına ulaşılamadı; kullanıcı oluşturulmadı.", file=sys.stderr)
        return 1
    finally:
        motor.dispose()
    print(f"Kullanıcı oluşturuldu (kullanıcı no: {user_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

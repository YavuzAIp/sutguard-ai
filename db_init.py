"""
Veritabanı tablolarını oluşturur: patients, medical_reports, prescriptions, anonim istatistik
sayaçları, kimlik doğrulama tabloları (pharmacies, users, auth_sessions, audit_log) ve EK-4/A
ilaç ana tablosu (ek4a_ilac, ek4a_surum; doldurmak için ek4a_yukle.py).

Kullanım:
    DATABASE_URL ortam değişkenini ayarlayın, sonra:  python db_init.py

Bağlantı adresi yalnızca DATABASE_URL'den okunur ve ekrana yazılmaz.
Var olan tablolara dokunulmaz (CREATE IF NOT EXISTS davranışı).
"""
import os
import sys

from db import tablolari_olustur, veritabani_motoru


def main() -> int:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL tanımlı değil; tablo oluşturulmadı.", file=sys.stderr)
        return 1
    motor = veritabani_motoru(url)
    try:
        tablolar = tablolari_olustur(motor)
    finally:
        motor.dispose()
    print("Tablolar hazır: " + ", ".join(tablolar))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
Kimlik doğrulama (varsayılan KAPALI; AUTH_AKTIF=1 ile açılır, DATABASE_URL gerekir).

- Şifre: argon2id özeti, en az 12 karakter. Düz şifre hiçbir yerde saklanmaz, loglanmaz,
  hata mesajına girmez.
- Oturum sunucu taraflıdır: belirteç secrets.token_urlsafe(32) ile üretilir, veritabanına
  yalnızca SHA-256 özeti yazılır; tarayıcıya HttpOnly çerez olarak verilir.
  Boşta kalma süresi 30 dk, mutlak süre 12 saat.
- Kaba kuvvet: 5 ardışık hatalı denemede hesap 15 dk kilitlenir; IP başına dakikada en fazla
  10 deneme. Hatalı e-posta, hatalı şifre, kilitli ya da pasif hesap aynı yanıtı alır; var
  olmayan e-postada da şifre özeti doğrulanır (zamanlama farkı olmasın).
- audit_log'a yalnızca olay adı, zaman, kullanıcı no ve IP'nin anahtarlı özeti yazılır.
- Medula kullanıcı adı/şifresi ya da başka Medula bilgisi tutulmaz.
"""
import hashlib
import hmac
import logging
import os
import secrets
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Deque, Dict, Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from db import AuditLog, AuthSession, Pharmacy, User, veritabani_motoru

logger = logging.getLogger(__name__)

MIN_SIFRE_UZUNLUGU = 12
MAX_SIFRE_UZUNLUGU = 256
BOSTA_KALMA_SURESI = timedelta(minutes=30)
MUTLAK_OTURUM_SURESI = timedelta(hours=12)
KILIT_ESIGI = 5
KILIT_SURESI = timedelta(minutes=15)
IP_DENEME_SINIRI = 10
IP_PENCERESI = timedelta(minutes=1)

CEREZ_ADI = "sutguard_oturum"
HATALI_GIRIS_MESAJI = "E-posta veya şifre hatalı"


class KimlikHatasi(Exception):
    """Kimlik veritabanına ulaşılamadı (ayrıntı dışarı sızdırılmaz)."""


class SifreKuraliHatasi(ValueError):
    """Yeni şifre kurala uymuyor; mesaj kullanıcıya gösterilebilir (şifreyi içermez)."""


class MevcutSifreHatasi(Exception):
    """Şifre değişiminde mevcut şifre yanlış."""


class DenemeSiniriHatasi(Exception):
    """IP başına deneme sınırı aşıldı."""


class KullaniciVarHatasi(ValueError):
    """Bu e-posta ile kayıtlı kullanıcı var."""


def simdi_utc() -> datetime:
    """Saat dilimsiz UTC (tablolardaki zaman damgalarıyla aynı biçim)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def belirtec_ozeti(belirtec: str) -> str:
    return hashlib.sha256(belirtec.encode("utf-8")).hexdigest()


def email_normalize(email: str) -> str:
    return email.strip().lower()


def sifre_kurali(sifre: str) -> None:
    if len(sifre) < MIN_SIFRE_UZUNLUGU:
        raise SifreKuraliHatasi(f"Şifre en az {MIN_SIFRE_UZUNLUGU} karakter olmalı.")
    if len(sifre) > MAX_SIFRE_UZUNLUGU:
        raise SifreKuraliHatasi(f"Şifre en fazla {MAX_SIFRE_UZUNLUGU} karakter olabilir.")


@dataclass(frozen=True)
class Oturum:
    oturum_id: int
    user_id: int
    pharmacy_id: int


@dataclass(frozen=True)
class GirisSonucu:
    belirtec: str  # yalnızca çereze yazılır; veritabanında SHA-256 özeti tutulur
    oturum: Oturum

    def __repr__(self) -> str:  # belirteç log/hata çıktısına düşmesin
        return f"GirisSonucu(oturum={self.oturum!r})"


class KimlikDeposu:
    def __init__(
        self,
        engine: Engine,
        hasher: Optional[PasswordHasher] = None,
        saat: Optional[Callable[[], datetime]] = None,
        ip_anahtari: Optional[bytes] = None,
    ):
        self._engine = engine
        self._ph = hasher or PasswordHasher()  # varsayılan tür argon2id
        self._saat = saat or simdi_utc
        # IP özeti anahtarlıdır (HMAC): IPv4 uzayı küçük, düz SHA-256 geri çevrilebilir.
        # IP_HASH_ANAHTARI yoksa süreç başına rastgele anahtar (özetler yeniden başlatmada değişir).
        ortam = os.environ.get("IP_HASH_ANAHTARI", "").encode("utf-8")
        self._ip_anahtari = ip_anahtari or ortam or secrets.token_bytes(32)
        # Var olmayan e-postada doğrulanacak sahte özet (zamanlama farkı olmasın)
        self._sahte_ozet = self._ph.hash(secrets.token_urlsafe(24))
        # IP deneme sayaçları yalnızca bellekte, IP özetiyle tutulur (tek süreç içindir)
        self._denemeler: Dict[str, Deque[datetime]] = {}
        self._kilit = threading.Lock()

    # ------------------------------------------------------------ yardımcılar
    def ip_ozeti(self, ip: Optional[str]) -> Optional[str]:
        if not ip:
            return None
        return hmac.new(self._ip_anahtari, ip.encode("utf-8"), hashlib.sha256).hexdigest()

    def _deneme_say(self, ip_hash: Optional[str]) -> bool:
        """Denemeyi sayar; dakikadaki sınır aşıldıysa False."""
        anahtar = ip_hash or "-"
        simdi = self._saat()
        with self._kilit:
            kuyruk = self._denemeler.setdefault(anahtar, deque())
            while kuyruk and simdi - kuyruk[0] >= IP_PENCERESI:
                kuyruk.popleft()
            if len(kuyruk) >= IP_DENEME_SINIRI:
                return False
            kuyruk.append(simdi)
            return True

    def _denetim(self, b: Connection, olay: str, user_id: Optional[int], ip_hash: Optional[str]) -> None:
        b.execute(insert(AuditLog).values(at=self._saat(), user_id=user_id, event=olay, ip_hash=ip_hash))

    def _denetim_ayri(self, olay: str, user_id: Optional[int], ip_hash: Optional[str]) -> None:
        try:
            with self._engine.begin() as b:
                self._denetim(b, olay, user_id, ip_hash)
        except SQLAlchemyError as hata:
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata

    def olay_kaydet(self, olay: str, user_id: Optional[int], ip: Optional[str]) -> None:
        """Diğer modüller için audit_log kaydı: yalnızca olay adı, zaman, kullanıcı no, IP özeti."""
        self._denetim_ayri(olay, user_id, self.ip_ozeti(ip))

    def _sifre_dogru(self, ozet: str, sifre: str) -> bool:
        try:
            return self._ph.verify(ozet, sifre)
        except (VerificationError, InvalidHashError):
            return False

    def sifre_ozeti(self, sifre: str) -> str:
        sifre_kurali(sifre)
        return self._ph.hash(sifre)

    # ----------------------------------------------------------------- işlemler
    def kullanici_olustur(self, eczane: Dict[str, Optional[str]], email: str, sifre: str) -> int:
        """Eczane ve kullanıcı oluşturur; kullanıcı no'yu döner. Genel kayıt uç noktası yoktur."""
        ozet = self.sifre_ozeti(sifre)
        simdi = self._saat()
        try:
            with self._engine.begin() as b:
                eczane_id = b.execute(insert(Pharmacy).values(
                    ad=eczane["ad"], eczaci_adi=eczane.get("eczaci_adi"), il_ilce=eczane.get("il_ilce"),
                    telefon=eczane.get("telefon"), created_at=simdi,
                )).inserted_primary_key[0]
                user_id = b.execute(insert(User).values(
                    pharmacy_id=eczane_id, email_lower=email_normalize(email), password_hash=ozet,
                    is_active=True, failed_attempts=0, created_at=simdi,
                )).inserted_primary_key[0]
                self._denetim(b, "kullanici_olusturuldu", user_id, None)
        except IntegrityError as hata:
            raise KullaniciVarHatasi("Bu e-posta ile kayıtlı kullanıcı var.") from hata
        except SQLAlchemyError as hata:
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata
        return int(user_id)

    def giris(self, email: str, sifre: str, ip: Optional[str]) -> Optional[GirisSonucu]:
        """Başarılıysa yeni oturum; aksi halde None (neden dışarıya ayırt edilmez)."""
        ip_hash = self.ip_ozeti(ip)
        if not self._deneme_say(ip_hash):
            self._denetim_ayri("giris_ip_siniri", None, ip_hash)
            raise DenemeSiniriHatasi()
        simdi = self._saat()
        try:
            with self._engine.begin() as b:
                k = b.execute(
                    select(User.id, User.pharmacy_id, User.password_hash, User.is_active,
                           User.failed_attempts, User.locked_until)
                    .where(User.email_lower == email_normalize(email))
                ).first()
                if k is None:
                    self._sifre_dogru(self._sahte_ozet, sifre)  # zamanlama farkı olmasın
                    self._denetim(b, "giris_basarisiz", None, ip_hash)
                    return None
                dogru = self._sifre_dogru(k.password_hash, sifre)
                if k.locked_until is not None and k.locked_until > simdi:
                    self._denetim(b, "giris_kilitli_hesap", k.id, ip_hash)
                    return None
                if not k.is_active:
                    self._denetim(b, "giris_pasif_hesap", k.id, ip_hash)
                    return None
                if not dogru:
                    deneme = (k.failed_attempts or 0) + 1
                    if deneme >= KILIT_ESIGI:
                        b.execute(update(User).where(User.id == k.id)
                                  .values(failed_attempts=0, locked_until=simdi + KILIT_SURESI))
                        self._denetim(b, "hesap_kilitlendi", k.id, ip_hash)
                    else:
                        b.execute(update(User).where(User.id == k.id).values(failed_attempts=deneme))
                        self._denetim(b, "giris_basarisiz", k.id, ip_hash)
                    return None

                degerler = {"failed_attempts": 0, "locked_until": None, "last_login_at": simdi}
                if self._ph.check_needs_rehash(k.password_hash):
                    degerler["password_hash"] = self._ph.hash(sifre)
                b.execute(update(User).where(User.id == k.id).values(**degerler))
                belirtec = secrets.token_urlsafe(32)
                oturum_id = b.execute(insert(AuthSession).values(
                    user_id=k.id, token_hash=belirtec_ozeti(belirtec), created_at=simdi,
                    last_seen_at=simdi, expires_at=simdi + MUTLAK_OTURUM_SURESI, revoked=False,
                )).inserted_primary_key[0]
                self._denetim(b, "giris_basarili", k.id, ip_hash)
                return GirisSonucu(belirtec, Oturum(int(oturum_id), int(k.id), int(k.pharmacy_id)))
        except SQLAlchemyError as hata:
            logger.warning("Giriş veritabanı hatası (%s).", type(hata).__name__)
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata

    def oturum_dogrula(self, belirtec: Optional[str]) -> Optional[Oturum]:
        """Geçerli oturumu döner ve son görülme zamanını günceller; değilse None."""
        if not belirtec:
            return None
        simdi = self._saat()
        try:
            with self._engine.begin() as b:
                s = b.execute(
                    select(AuthSession.id, AuthSession.user_id, AuthSession.last_seen_at,
                           AuthSession.expires_at, AuthSession.revoked, User.is_active, User.pharmacy_id)
                    .join(User, User.id == AuthSession.user_id)
                    .where(AuthSession.token_hash == belirtec_ozeti(belirtec))
                ).first()
                if s is None or s.revoked:
                    return None
                if (not s.is_active or simdi >= s.expires_at
                        or simdi - s.last_seen_at > BOSTA_KALMA_SURESI):
                    b.execute(update(AuthSession).where(AuthSession.id == s.id).values(revoked=True))
                    self._denetim(b, "oturum_suresi_doldu", s.user_id, None)
                    return None
                b.execute(update(AuthSession).where(AuthSession.id == s.id).values(last_seen_at=simdi))
                return Oturum(int(s.id), int(s.user_id), int(s.pharmacy_id))
        except SQLAlchemyError as hata:
            logger.warning("Oturum doğrulama veritabanı hatası (%s).", type(hata).__name__)
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata

    def cikis(self, belirtec: Optional[str], ip: Optional[str]) -> None:
        if not belirtec:
            return
        try:
            with self._engine.begin() as b:
                s = b.execute(select(AuthSession.id, AuthSession.user_id)
                              .where(AuthSession.token_hash == belirtec_ozeti(belirtec))).first()
                if s is None:
                    return
                b.execute(update(AuthSession).where(AuthSession.id == s.id).values(revoked=True))
                self._denetim(b, "cikis", s.user_id, self.ip_ozeti(ip))
        except SQLAlchemyError as hata:
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata

    def ben(self, oturum: Oturum) -> Dict[str, str]:
        try:
            with self._engine.connect() as b:
                satir = b.execute(
                    select(Pharmacy.ad, User.email_lower)
                    .join(Pharmacy, Pharmacy.id == User.pharmacy_id)
                    .where(User.id == oturum.user_id)
                ).one()
        except SQLAlchemyError as hata:
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata
        return {"eczane_adi": satir.ad, "email": satir.email_lower}

    def sifre_degistir(self, oturum: Oturum, mevcut: str, yeni: str, ip: Optional[str]) -> int:
        """Şifreyi değiştirir, kullanıcının DİĞER oturumlarını iptal eder; iptal sayısını döner."""
        ip_hash = self.ip_ozeti(ip)
        if not self._deneme_say(ip_hash):
            self._denetim_ayri("sifre_degistirme_ip_siniri", oturum.user_id, ip_hash)
            raise DenemeSiniriHatasi()
        sifre_kurali(yeni)
        try:
            with self._engine.begin() as b:
                ozet = b.execute(select(User.password_hash).where(User.id == oturum.user_id)).scalar_one()
                if not self._sifre_dogru(ozet, mevcut):
                    self._denetim(b, "sifre_degistirme_basarisiz", oturum.user_id, ip_hash)
                    raise MevcutSifreHatasi()
                b.execute(update(User).where(User.id == oturum.user_id)
                          .values(password_hash=self._ph.hash(yeni)))
                iptal = b.execute(
                    update(AuthSession)
                    .where(AuthSession.user_id == oturum.user_id, AuthSession.id != oturum.oturum_id,
                           AuthSession.revoked == False)  # noqa: E712
                    .values(revoked=True)
                ).rowcount
                self._denetim(b, "sifre_degisti", oturum.user_id, ip_hash)
                return int(iptal)
        except SQLAlchemyError as hata:
            raise KimlikHatasi("Kimlik veritabanına ulaşılamadı.") from hata


def auth_aktif_mi() -> bool:
    return os.environ.get("AUTH_AKTIF", "").strip() == "1"


def cerez_guvenli_mi() -> bool:
    """COOKIE_SECURE varsayılan 1; yalnızca yerel HTTP denemesi için 0."""
    return os.environ.get("COOKIE_SECURE", "1").strip() != "0"


def kimlik_deposu_ortamdan() -> Optional[KimlikDeposu]:
    """AUTH_AKTIF=1 değilse None. AUTH_AKTIF=1 ama DATABASE_URL yoksa açılış hatası."""
    if not auth_aktif_mi():
        return None
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "AUTH_AKTIF=1 ama DATABASE_URL tanımlı değil: kimlik doğrulama veritabanı olmadan "
            "çalışamaz. DATABASE_URL'i ayarlayın ya da AUTH_AKTIF=0 ile başlatın."
        )
    return KimlikDeposu(veritabani_motoru(url))

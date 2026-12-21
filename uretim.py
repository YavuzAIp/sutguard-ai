"""Gerçek kullanım (üretim) ayarları: ORTAM kontrolleri ve vekil sunucu arkasında istemci IP'si.

ORTAM=gelistirme (varsayılan): davranış eskisi gibi.
ORTAM=uretim: açılışta zorunlu ayarlar denetlenir; biri eksikse servis başlamaz. Hata mesajı
yalnızca ayar ADINI söyler, değerini asla yazmaz.

TRUSTED_PROXY_IPS: virgülle ayrılmış vekil sunucu IP'leri (varsayılan boş). Boşken
X-Forwarded-For yok sayılır. Doğrudan bağlanan istemci listedeyse X-Forwarded-For SAĞDAN sola
okunur ve ilk güvenilmeyen adres istemci IP'si sayılır. Liste dışı istemcinin gönderdiği
X-Forwarded-For dikkate alınmaz. Geçersiz biçimli adreste doğrudan bağlantı IP'sine düşülür.
"""
import ipaddress
import os
from typing import FrozenSet, Iterable, List, Mapping, Optional

ORTAM_GELISTIRME = "gelistirme"
ORTAM_URETIM = "uretim"
GECERLI_ORTAMLAR = (ORTAM_GELISTIRME, ORTAM_URETIM)
IP_ANAHTARI_EN_AZ = 32

IPAdresi = ipaddress.IPv4Address | ipaddress.IPv6Address


def ortam_degeri(ortam: Optional[Mapping[str, str]] = None) -> str:
    """ORTAM'ı döndürür; tanımsız değerde RuntimeError (değer mesaja yazılmaz)."""
    ortam = os.environ if ortam is None else ortam
    deger = (ortam.get("ORTAM") or ORTAM_GELISTIRME).strip().lower()
    if deger not in GECERLI_ORTAMLAR:
        raise RuntimeError("ORTAM yalnızca gelistirme ya da uretim olabilir.")
    return deger


def uretim_eksikleri(ortam: Mapping[str, str]) -> List[str]:
    """ORTAM=uretim için sağlanmayan ayarların açıklamaları (değer içermez)."""
    eksik = []
    if (ortam.get("AUTH_AKTIF") or "").strip() != "1":
        eksik.append("AUTH_AKTIF=1 olmalı")
    if (ortam.get("COOKIE_SECURE") or "1").strip() == "0":
        eksik.append("COOKIE_SECURE=0 olamaz")
    if len(ortam.get("IP_HASH_ANAHTARI") or "") < IP_ANAHTARI_EN_AZ:
        eksik.append(f"IP_HASH_ANAHTARI tanımlı ve en az {IP_ANAHTARI_EN_AZ} karakter olmalı")
    if not (ortam.get("DATABASE_URL") or "").strip():
        eksik.append("DATABASE_URL tanımlı olmalı")
    # Sahte (sentetik/örnek) veri kaynakları gerçek kullanımda açık olamaz
    for ad in ("MEDULA_MOD", "ASISTAN_MOD"):
        if (ortam.get(ad) or "").strip().lower() == "sahte":
            eksik.append(f"{ad} sahte modda olamaz")
    return eksik


def acilis_kontrolu(ortam: Optional[Mapping[str, str]] = None) -> str:
    """Açılışta çağrılır. ORTAM'ı döndürür; uretim'de eksik ayar varsa RuntimeError.
    (ASISTAN_MOD=llm için AUTH_AKTIF=1 kuralı asistan.py'de ayrıca korunur.)"""
    ortam = os.environ if ortam is None else ortam
    deger = ortam_degeri(ortam)
    if deger == ORTAM_URETIM:
        eksik = uretim_eksikleri(ortam)
        if eksik:
            raise RuntimeError("ORTAM=uretim için eksik/yanlış ayar: " + "; ".join(eksik) + ".")
    return deger


# ------------------------------------------------------------------ vekil sunucu
def _ip_coz(metin: str) -> Optional[IPAdresi]:
    try:
        return ipaddress.ip_address(metin.strip())
    except ValueError:
        return None


def guvenilen_vekiller(ortam: Optional[Mapping[str, str]] = None) -> FrozenSet[IPAdresi]:
    """TRUSTED_PROXY_IPS'i ayrıştırır. Geçersiz giriş açılış hatasıdır (yanlış yapılandırma
    sessizce yok sayılmasın); mesaj değeri içermez."""
    ortam = os.environ if ortam is None else ortam
    parcalar = [p.strip() for p in (ortam.get("TRUSTED_PROXY_IPS") or "").split(",") if p.strip()]
    adresler = [_ip_coz(p) for p in parcalar]
    if any(a is None for a in adresler):
        raise RuntimeError("TRUSTED_PROXY_IPS yalnızca virgülle ayrılmış IP adresleri içerebilir.")
    return frozenset(adresler)


def istemci_ip(dogrudan: Optional[str], xff_degerleri: Iterable[str],
               guvenilenler: FrozenSet[IPAdresi]) -> Optional[str]:
    """Doğrudan bağlantı güvenilen bir vekilse X-Forwarded-For'u sağdan sola okur ve ilk
    güvenilmeyen adresi döndürür. Aksi halde (ya da biçim bozuksa) doğrudan bağlantı adresi."""
    dogrudan_ip = _ip_coz(dogrudan) if dogrudan else None
    if dogrudan_ip is None or dogrudan_ip not in guvenilenler:
        return dogrudan
    zincir = [p.strip() for d in xff_degerleri for p in d.split(",")]
    if not zincir:
        return dogrudan
    aday = None
    for parca in reversed(zincir):
        ip = _ip_coz(parca)
        if ip is None:
            return dogrudan  # geçersiz biçim: 400 yerine doğrudan bağlantı IP'si
        aday = ip
        if ip not in guvenilenler:
            return str(ip)
    # Zincirdeki herkes güvenilen vekil: en soldaki adres
    return str(aday)

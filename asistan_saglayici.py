"""Eczacı Asistanı: LLM sağlayıcı soyutlaması.

- LLMSaglayici: soyut arayüz, cevapla(sistem, kullanici) -> str (modelin ham metin çıktısı).
- HttpLLMSaglayici: HTTP ile çalışan iskelet (Anthropic Messages API biçimi). Adres ve model
  ASISTAN_SAGLAYICI_URL / ASISTAN_MODEL ortam değişkenlerinden, anahtar ASISTAN_API_ANAHTARI'ndan
  gelir. Zaman aşımı 20 sn, yeniden deneme yok.

Güvenlik: anahtar yalnızca istek başlığına yazılır; repr/str, log ve hata mesajlarında görünmez.
Hata ayrıntısı (HTTP gövdesi, istisna metni) dışarı taşınmaz; yalnızca genel SaglayiciHatasi.
Bu modül hiçbir şey loglamaz.
"""
import abc
import json
import urllib.error
import urllib.request
from typing import Optional

ZAMAN_ASIMI_SN = 20
# Kısa bir JSON kontrol listesi için yeterli üst sınır (20 sn zaman aşımına sığması için)
MAX_TOKENS = 4000
API_SURUMU = "2026-10-21"


class SaglayiciHatasi(Exception):
    """Sağlayıcıya ulaşılamadı ya da yanıt kullanılamaz. Mesaj genel, ayrıntı içermez."""


class LLMSaglayici(abc.ABC):
    @abc.abstractmethod
    def cevapla(self, sistem: str, kullanici: str) -> str:
        """Sistem istemi ve kullanıcı mesajıyla modeli çağırır; modelin metin çıktısını döndürür.
        Hata durumunda SaglayiciHatasi fırlatır."""


class HttpLLMSaglayici(LLMSaglayici):
    def __init__(self, url: str, model: str, anahtar: str, zaman_asimi: float = ZAMAN_ASIMI_SN):
        if not url.startswith("https://"):
            raise ValueError("ASISTAN_SAGLAYICI_URL https:// ile başlamalıdır.")
        self._url = url
        self._model = model
        self.__anahtar = anahtar  # yalnızca başlığa yazılır
        self._zaman_asimi = zaman_asimi

    def __repr__(self) -> str:
        return f"HttpLLMSaglayici(model={self._model!r}, anahtar=***)"

    __str__ = __repr__

    def _istek(self, sistem: str, kullanici: str) -> urllib.request.Request:
        govde = {
            "model": self._model,
            "max_tokens": MAX_TOKENS,
            # Düşük efor: kısa kontrol listesi, 20 sn zaman aşımı
            "output_config": {"effort": "low"},
            "system": sistem,
            "messages": [{"role": "user", "content": kullanici}],
        }
        return urllib.request.Request(
            self._url,
            data=json.dumps(govde, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "content-type": "application/json",
                "x-api-key": self.__anahtar,
                "anthropic-version": API_SURUMU,
            },
        )

    def cevapla(self, sistem: str, kullanici: str) -> str:
        try:
            with urllib.request.urlopen(self._istek(sistem, kullanici), timeout=self._zaman_asimi) as y:
                veri = json.loads(y.read().decode("utf-8"))
        except Exception:
            # Ayrıntı (adres, durum kodu, gövde) bilinçli olarak taşınmaz; zincir de kesilir.
            raise SaglayiciHatasi("Sağlayıcı çağrısı başarısız.") from None
        return _metni_ayikla(veri)


def _metni_ayikla(veri: object) -> str:
    if not isinstance(veri, dict) or veri.get("stop_reason") in ("refusal", "max_tokens"):
        raise SaglayiciHatasi("Sağlayıcı yanıtı kullanılamaz.")
    bloklar = veri.get("content")
    if not isinstance(bloklar, list):
        raise SaglayiciHatasi("Sağlayıcı yanıtı kullanılamaz.")
    metin = "".join(b.get("text", "") for b in bloklar if isinstance(b, dict) and b.get("type") == "text")
    if not metin.strip():
        raise SaglayiciHatasi("Sağlayıcı yanıtı kullanılamaz.")
    return metin


def http_saglayici_ortamdan(ortam: dict) -> Optional[HttpLLMSaglayici]:
    """llm modunda gereken üç değişken: adres, model, anahtar. Eksikse açılış hatası.
    Hata mesajı yalnızca değişken ADLARINI içerir, değerleri asla."""
    url = (ortam.get("ASISTAN_SAGLAYICI_URL") or "").strip()
    model = (ortam.get("ASISTAN_MODEL") or "").strip()
    anahtar = (ortam.get("ASISTAN_API_ANAHTARI") or "").strip()
    eksik = [ad for ad, deger in (("ASISTAN_SAGLAYICI_URL", url), ("ASISTAN_MODEL", model),
                                  ("ASISTAN_API_ANAHTARI", anahtar)) if not deger]
    if eksik:
        raise RuntimeError("ASISTAN_MOD=llm için şu ortam değişkenleri gerekli: " + ", ".join(eksik))
    return HttpLLMSaglayici(url, model, anahtar)

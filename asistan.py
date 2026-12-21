"""Eczacı Asistanı: eczacıya yönelik kontrol listesi üretici. Karar her zaman eczacıdadır.

Akış (sırayla, ilk eşleşen kazanır):
1. Kural tabanlı kırmızı bayrak (asistan_kurallari.json): eşleşirse LLM ÇAĞRILMAZ, hekime
   yönlendirme ve sabit metinler döner.
2. Çocuk ya da gebelik/emzirme "evet": LLM ÇAĞRILMAZ, öneri yok; yalnızca sabit sorular + uyarı.
3. Diğer: sahte modda sabit "SAHTE CEVAP" yanıtı, llm modunda sağlayıcı çağrısı + sıkı doğrulama.

Gizlilik: soru metni ve cevap loglanmaz, veritabanına yazılmaz. Bu modül hiçbir şey loglamaz.
Medula, SGK ya da hasta verisi bu modüle bağlı değildir.
"""
import hashlib
import json
import os
import re
import threading
import unicodedata
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from asistan_istemi import SABIT_UYARI, SISTEM_ISTEMI, kullanici_mesaji
from asistan_saglayici import LLMSaglayici, SaglayiciHatasi, http_saglayici_ortamdan
from schemas import AsistanSorusu, AsistanYaniti

MOD_KAPALI = "kapali"
MOD_SAHTE = "sahte"
MOD_LLM = "llm"
GECERLI_MODLAR = (MOD_KAPALI, MOD_SAHTE, MOD_LLM)

KURAL_YOLU = Path(__file__).resolve().parent / "asistan_kurallari.json"
GENEL_HATA = "Asistan şu an yanıt veremiyor."
SAHTE_ETIKET = "SAHTE CEVAP"

KULLANICI_SINIRI = 5
SINIR_PENCERESI = timedelta(minutes=1)

# Model çıktısında doz/sıklık/miktar kalıbı (Türkçe karakterleri sadeleştirilmiş metin üzerinde)
_BIRIM = (r"mg|mcg|µg|μg|ml|cc|g|gr|gram|iu|ui|unite|tablet|tb|tab|kapsul|kaps|draje|damla|"
          r"olcek|kasik|puf|saset|fitil|ampul|flakon|doz")
DOZ_KALIPLARI = (
    re.compile(r"\d+(?:[.,]\d+)?\s*(?:" + _BIRIM + r")\b"),
    re.compile(r"\d+\s*[x×*]\s*\d+"),
    re.compile(r"\bgunde\s*\d+"),
    re.compile(r"\d+\s*(?:kez|defa|kere)\b"),
    re.compile(r"\d+\s*saatte\s*bir"),
)


class AsistanHatasi(Exception):
    """Yanıt üretilemedi (sağlayıcı hatası ya da çıktı doğrulanamadı). Mesaj her zaman genel."""


class KullanimSiniriHatasi(Exception):
    """Kullanıcı başına dakikalık sınır aşıldı."""


# ------------------------------------------------------------------ metin
_TR = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "â": "a", "î": "i", "û": "u"})


def sadelestir(metin: str) -> str:
    """Türkçe karakter ve büyük/küçük harf duyarsız karşılaştırma için: 'GÖĞÜS Ağrısı' -> 'gogus agrisi'."""
    metin = metin.replace("İ", "i").replace("I", "ı").lower().translate(_TR)
    metin = unicodedata.normalize("NFKD", metin)
    metin = "".join(c for c in metin if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", metin)


# ------------------------------------------------------------------ kurallar
@dataclass(frozen=True)
class KirmiziBayrak:
    kod: str
    desen: "re.Pattern[str]"
    metin: str


@dataclass(frozen=True)
class AsistanKurallari:
    bayraklar: Tuple[KirmiziBayrak, ...]
    ozel_grup_metni: str
    ozel_grup_sorulari: Tuple[str, ...]

    def eslesen_bayraklar(self, sikayet: str) -> List[KirmiziBayrak]:
        sade = sadelestir(sikayet)
        return [b for b in self.bayraklar if b.desen.search(sade)]


def kurallari_yukle(yol: Path = KURAL_YOLU) -> AsistanKurallari:
    veri = json.loads(yol.read_text(encoding="utf-8"))
    bayraklar = []
    for m in veri["kirmizi_bayraklar"]:
        sozcukler = [sadelestir(s) for s in m["anahtar_sozcukler"]]
        if not sozcukler or not m["metin"].strip():
            raise ValueError("Kırmızı bayrak kuralı eksik.")
        # Kelime başından eşleşir; sonrasına ek gelebilir (ağrı -> ağrısı)
        desen = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(s) for s in sozcukler) + ")")
        bayraklar.append(KirmiziBayrak(m["kod"], desen, m["metin"]))
    oz = veri["ozel_grup"]
    return AsistanKurallari(tuple(bayraklar), oz["metin"], tuple(oz["sorulacak_sorular"]))


# ------------------------------------------------------------------ model çıktısı
class _ModelCiktisi(BaseModel):
    """Modelden beklenen şema: başka anahtar yok, tipler sıkı."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sorulacak_sorular: List[str] = Field(max_length=8)
    kirmizi_bayraklar: List[str] = Field(max_length=8)
    secenek_siniflari: List[str] = Field(max_length=8)
    danismanlik_notlari: List[str] = Field(max_length=8)
    hekime_yonlendir: StrictBool


def doz_kalibi_var_mi(metin: str) -> bool:
    sade = sadelestir(metin)
    return any(k.search(sade) for k in DOZ_KALIPLARI)


def model_ciktisini_dogrula(ham: str) -> _ModelCiktisi:
    """Bozuk JSON, şema dışı yanıt ya da doz kalıbı -> AsistanHatasi (genel mesaj)."""
    try:
        cikti = _ModelCiktisi.model_validate(json.loads(ham))
    except (ValueError, ValidationError):  # json.JSONDecodeError ValueError'dır
        raise AsistanHatasi(GENEL_HATA) from None
    maddeler = (cikti.sorulacak_sorular + cikti.kirmizi_bayraklar + cikti.secenek_siniflari
                + cikti.danismanlik_notlari)
    if any(not m.strip() or len(m) > 300 or doz_kalibi_var_mi(m) for m in maddeler):
        raise AsistanHatasi(GENEL_HATA)
    return cikti


# ------------------------------------------------------------------ kullanım sınırı
class KullanimSinirlayici:
    """Kullanıcı başına dakikada en fazla 5 soru. Yalnızca bellekte; giriş IP sınırlayıcısından ayrı.
    Anahtar: kullanıcı no (oturum varsa) ya da istemci adresinin SHA-256 özeti."""

    def __init__(self, sinir: int = KULLANICI_SINIRI, saat: Optional[Callable[[], datetime]] = None):
        self._sinir = sinir
        self._saat = saat or (lambda: datetime.now(timezone.utc))
        self._kayitlar: Dict[str, Deque[datetime]] = {}
        self._kilit = threading.Lock()

    @staticmethod
    def anahtar(user_id: Optional[int], ip: Optional[str]) -> str:
        if user_id is not None:
            return f"u:{user_id}"
        return "ip:" + hashlib.sha256((ip or "-").encode("utf-8")).hexdigest()

    def say(self, anahtar: str) -> None:
        simdi = self._saat()
        with self._kilit:
            kuyruk = self._kayitlar.setdefault(anahtar, deque())
            while kuyruk and simdi - kuyruk[0] >= SINIR_PENCERESI:
                kuyruk.popleft()
            if len(kuyruk) >= self._sinir:
                raise KullanimSiniriHatasi()
            kuyruk.append(simdi)


# ------------------------------------------------------------------ asistan
def _sahte_yanit() -> Dict[str, object]:
    e = SAHTE_ETIKET + ": "
    return {
        "hekime_yonlendir": False,
        "sorulacak_sorular": [e + "Şikayet ne zamandır sürüyor?",
                              e + "Kullandığı başka ilaç ya da bilinen alerjisi var mı?"],
        "kirmizi_bayraklar": [],
        "secenek_siniflari": [e + "Örnek sınıf (gerçek öneri değildir)"],
        "danismanlik_notlari": [e + "Bu yanıt test ve geliştirme içindir; ağ çağrısı yapılmadı."],
    }


class EczaciAsistani:
    def __init__(self, mod: str, kurallar: AsistanKurallari, saglayici: Optional[LLMSaglayici] = None,
                 sinirlayici: Optional[KullanimSinirlayici] = None):
        if mod not in (MOD_SAHTE, MOD_LLM):
            raise ValueError("Geçersiz asistan modu.")
        if mod == MOD_LLM and saglayici is None:
            raise ValueError("llm modu için sağlayıcı gerekli.")
        self.mod = mod
        self.kurallar = kurallar
        self._saglayici = saglayici
        self.sinirlayici = sinirlayici or KullanimSinirlayici()

    def __repr__(self) -> str:
        return f"EczaciAsistani(mod={self.mod!r})"

    def _yanit(self, **alanlar) -> AsistanYaniti:
        kirmizi = list(alanlar.get("kirmizi_bayraklar", []))
        return AsistanYaniti(
            mod=self.mod,
            kirmizi_bayrak_var=bool(kirmizi),
            hekime_yonlendir=bool(alanlar.get("hekime_yonlendir")) or bool(kirmizi),
            sorulacak_sorular=list(alanlar.get("sorulacak_sorular", [])),
            kirmizi_bayraklar=kirmizi,
            # Hekime yönlendirilen durumda seçenek üretilmez
            secenek_siniflari=[] if (alanlar.get("hekime_yonlendir") or kirmizi)
            else list(alanlar.get("secenek_siniflari", [])),
            danismanlik_notlari=list(alanlar.get("danismanlik_notlari", [])),
            uyari=SABIT_UYARI,  # model yazmaz, sunucu sabit metni koyar
        )

    def cevapla(self, soru: AsistanSorusu) -> AsistanYaniti:
        # 1) Kural tabanlı kırmızı bayraklar: LLM çağrılmaz
        eslesen = self.kurallar.eslesen_bayraklar(soru.sikayet)
        if eslesen:
            return self._yanit(hekime_yonlendir=True, kirmizi_bayraklar=[b.metin for b in eslesen])
        # 2) Çocuk / gebelik-emzirme: öneri üretilmez, LLM çağrılmaz
        if soru.yas_grubu == "cocuk" or soru.gebelik_emzirme == "evet":
            return self._yanit(hekime_yonlendir=True,
                               sorulacak_sorular=list(self.kurallar.ozel_grup_sorulari),
                               danismanlik_notlari=[self.kurallar.ozel_grup_metni])
        # 3) Sahte ya da LLM
        if self.mod == MOD_SAHTE:
            return self._yanit(**_sahte_yanit())
        try:
            ham = self._saglayici.cevapla(
                SISTEM_ISTEMI, kullanici_mesaji(soru.sikayet, soru.yas_grubu, soru.gebelik_emzirme))
        except SaglayiciHatasi:
            raise AsistanHatasi(GENEL_HATA) from None
        cikti = model_ciktisini_dogrula(ham)
        return self._yanit(**cikti.model_dump())


# ------------------------------------------------------------------ ortam
def asistan_modu(ortam: Optional[dict] = None) -> str:
    ortam = os.environ if ortam is None else ortam
    return (ortam.get("ASISTAN_MOD") or MOD_KAPALI).strip().lower()


def asistan_ortamdan(ortam: Optional[dict] = None) -> Optional[EczaciAsistani]:
    """ASISTAN_MOD: kapali (varsayılan) -> None; sahte; llm (AUTH_AKTIF=1 ve sağlayıcı değişkenleri
    şart). Tanımsız değer ya da eksik koşul: RuntimeError (servis açılmaz). Mesajlar değer içermez."""
    ortam = os.environ if ortam is None else ortam
    mod = asistan_modu(ortam)
    if mod not in GECERLI_MODLAR:
        raise RuntimeError("ASISTAN_MOD yalnızca kapali, sahte ya da llm olabilir.")
    if mod == MOD_KAPALI:
        return None
    kurallar = kurallari_yukle()
    if mod == MOD_SAHTE:
        return EczaciAsistani(MOD_SAHTE, kurallar)
    if (ortam.get("AUTH_AKTIF") or "").strip() != "1":
        raise RuntimeError("ASISTAN_MOD=llm için AUTH_AKTIF=1 gerekli: kimliksiz LLM uç noktası açılmaz.")
    return EczaciAsistani(MOD_LLM, kurallar, saglayici=http_saglayici_ortamdan(ortam))

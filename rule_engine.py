import calendar
import csv
import json
import logging
import operator
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

from nlp_engine import klinik_degerleri_cikar
from schemas import ILAC_AD_SINIRI, AnalizYaniti, GecmisIlac, ReceteGirdi, SutKuralSonuc


class GecmisKaynagiHatasi(Exception):
    """Hasta ilaç geçmişi kaynağına (örn. veritabanı) erişilemedi."""


# hasta_kodu -> ilaç geçmişi; hasta yoksa None, erişim hatasında GecmisKaynagiHatasi.
GecmisKaynagi = Callable[[str], Optional[List[GecmisIlac]]]


class IlacCozumlemeHatasi(Exception):
    """Marka adı -> etkin madde çözümleme kaynağına (örn. ilaç listesi veritabanı) erişilemedi."""


# İlaç adı -> {"etken_madde": [...], "onay_bekliyor": bool} ya da None (bulunamadı/belirsiz)
IlacCozumleyici = Callable[[str], Optional[dict]]
# Toplu: ad listesi -> {ad: sonuç ya da None}; bir istekteki tüm adlar tek çağrıda (tek sorgu)
IlacCozumleyiciToplu = Callable[[List[str]], Dict[str, Optional[dict]]]
_COZUMLEME_ALANLARI = frozenset({"aktif", "not"})

_OPERATORLER = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
# Eşiğin yönü: "alt" -> değer eşiğin altına inince tetiklenir, "ust" -> üstüne çıkınca.
_YON = {"<": "alt", "<=": "alt", ">": "ust", ">=": "ust"}


def _normalize(metin: str) -> str:
    """Türkçe karakterleri ve büyük/küçük harf farkını ortadan kaldırır."""
    metin = metin.replace("İ", "I").replace("ı", "i")
    metin = unicodedata.normalize("NFKD", metin.lower())
    return "".join(c for c in metin if not unicodedata.combining(c)).strip()


logger = logging.getLogger(__name__)

# ICD-10 tanı kodu olmadığı için sözlüğe alınmayan CSV kayıtları (PDF dönüşümünden gelir).
_ATLAMA_KALIPLARI: Dict[str, re.Pattern] = {
    # ICD-O morfoloji: M8140/3 (davranış ekli) ve M800 (noktasız grup başlığı)
    "morfoloji": re.compile(r"M\d{4}/\d|M\d{3}"),
    # Blok/aralık başlıkları: M91-M94, E10-E14, M959-M971
    "aralik": re.compile(r"[A-Z]\d{2,3}\s*-\s*[A-Z]\d{2,3}"),
    # '1' yerine küçük 'l' okunmuş kodlar: F95.l, F98.l
    "ocr_l1_hatasi": re.compile(r"[A-Z]\d{2}\.[\dl]*l[\dl]*\*?"),
}


def _icd_normalize(kod: str) -> str:
    """'E11.6' -> 'E116' (noktasız, büyük harf)."""
    return kod.strip().upper().replace(".", "")


def _icd_anahtar(kod: str) -> str:
    """' e11.6 ' -> 'E11.6' (nokta korunur, büyük harf)."""
    return kod.strip().upper()


def _atlama_nedeni(kod: str) -> Optional[str]:
    for neden, kalip in _ATLAMA_KALIPLARI.items():
        if kalip.fullmatch(kod):
            return neden
    return None


def _ay_ekle(tarih: date, ay: int) -> date:
    """
    Tarihe takvim ayı ekler. Hedef ayda o gün yoksa ayın son gününe sabitlenir:
    2025-08-31 + 6 ay -> 2026-02-28, 2027-08-31 + 6 ay -> 2028-02-29.
    """
    toplam = tarih.month - 1 + ay
    yil = tarih.year + toplam // 12
    hedef_ay = toplam % 12 + 1
    gun = min(tarih.day, calendar.monthrange(yil, hedef_ay)[1])
    return date(yil, hedef_ay, gun)


ECZACI_BEYANI = "eczacı beyanı, SUT ile doğrulanmadı"
# Statin LDL eşiği ve ölçüm aralığı kurallarının kaynak notu
SUT_4228_NOTU = "eczacı beyanı + SUT 4.2.28 metni, resmi sürümle doğrulanacak"
# Zoledronik asit (ZODINASIL) KMY kurallarının kaynak notu
SUT_4217_NOTU = "eczacı beyanı + SUT 4.2.17 metni, resmi sürümle doğrulanacak"
# ilac_kurallari.json izinli_branslar_kimin: branş listesi kime uygulanır
_BRANS_KIMIN = frozenset({"recete_yazan", "rapor_duzenleyen"})
_KMY_SAYI_ALANLARI = ("t_esik_patolojik_kirik", "t_esik_kiriksiz_yas_esigi_ve_uzeri",
                      "t_esik_kiriksiz_yas_esigi_alti", "t_esik_sekonder_osteoporoz")
_KMY_TAMSAYI_ALANLARI = ("kmy_aranmayan_yas", "yas_esigi", "kmy_gecerlilik_yil")
_GUN_ADLARI = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
# Reçete geçerlilik sayım yöntemleri (eczacıyla doğrulanacak):
#   A = reçete günü sayılmaz, ertesi günden N iş günü;  B = reçete günü dahil N iş günü.
# "ikisi" (varsayılan) iki yöntemi de hesaplar; sonuçlar ayrışırsa UYARI. "ayni_gun" eski ad.
_SAYIM_AYARLARI = {
    "ikisi": ("A", "B"), "ertesi_gun": ("A",), "ayni_gun_dahil": ("B",), "ayni_gun": ("B",),
}
_YONTEM_ADI = {"A": "reçete günü sayılmadan", "B": "reçete günü dahil"}

# ilac_kurallari.json izinli_branslar için özel değer: branş kısıtı yok (SUT 4.2.38, doğrulanacak)
TUM_HEKIMLER = "TUM_HEKIMLER"
# sut_rules.json required_lab_tests[].ihlal_durumu için izinli değerler
_IHLAL_DURUMLARI = frozenset({"KESINTI_RISKI", "UYARI"})
# sut_rules.json birlikte_odenmez bölümü (tanımsızsa kontrol çalışmaz)
_BO_BOLUM_ALANLARI = frozenset({"gecmis_gun", "gecmis_gun_onay_notu", "kayitlar", "not"})
_BO_KAYIT_ALANLARI = frozenset({"id", "taraf_a", "taraf_b", "atif", "sonuc", "onay_notu", "aciklama", "not"})
# required_lab_tests[].aktif: false ise test hiç değerlendirilmez (varsayılan true).
# required_lab_tests[].deger_zorunlu: false ise değer raporda yokken kart üretilmez
# (ne uyarı ne kontrol kapsamı); değer varsa eşik ve geçerlilik kontrolleri yine çalışır.
# İlaç bazlı kontroller: (ilac_kurallari.json alanı, kontrol kapsamı mesajındaki adı)
_KONTROL_ALANLARI = (
    ("izinli_icd_onekleri", "ICD (izinli_icd_onekleri)"),
    ("izinli_branslar", "branş (izinli_branslar)"),
    ("rapor_gerekli", "rapor (rapor_gerekli)"),
    ("max_gunluk_tablet", "doz (max_gunluk_tablet)"),
    ("kutu_secenekleri", "kutu (kutu_secenekleri)"),
)
_KAPSAM_ADI = "Kontrol Kapsamı"


def _ldl_olcum_araligi(girdi: ReceteGirdi, esikler: dict) -> List[SutKuralSonuc]:
    """İki LDL ölçümü arasındaki gün (eczacı beyanı + SUT 4.2.28, doğrulanacak).
    İki tarih verilmemişse kart üretilmez."""
    tarihler = girdi.ldl_olcum_tarihleri or []
    if len(tarihler) != 2:
        return []
    gun = abs((tarihler[1] - tarihler[0]).days)
    en_az = esikler["olcum_araligi_min_gun"]
    ad = "LDL Ölçüm Aralığı"
    if gun < en_az:
        return [_sonuc(
            "LDL_OLCUM_ARALIGI", ad, "UYARI",
            f"İki LDL ölçümü arasında {gun} gün var ({en_az} günden yakın). Eczacıya göre devam "
            f"raporunda da gerekli; SUT yenilemede yeni tetkik istemiyor, netleşecek ({SUT_4228_NOTU}).",
            "LDL ölçüm tarihlerini rapordan kontrol edin.",
        )]
    return [_sonuc("LDL_OLCUM_ARALIGI", ad, "UYGUN",
                   f"İki LDL ölçümü arasında {gun} gün var (en az {en_az} gün) ({SUT_4228_NOTU}).")]


def _kontrol_kmy(
    girdi: ReceteGirdi, kmy: dict, kod: str, degerler: Dict[str, Optional[float]]
) -> List[SutKuralSonuc]:
    """
    KMY_SARTI ve KMY_TARIHI (eczacı beyanı + SUT 4.2.17 metni, resmi sürümle doğrulanacak).
    Eşikler ilac_kurallari.json kmy_sarti'nda.
    Bilinmeyen (None) yaş, kırık, sekonder osteoporoz ve raporda kalça kırığı için olası değerler
    denenir: hepsinde aynı sonuç çıkıyorsa o sonuç, ayrışıyorsa ya da T skoru gerekip yoksa UYARI.
    Sekonder osteoporoz ve kalça kırığı "Belirtilmedi" ise "yok" değil bilinmiyor sayılır.
    Çıkarım (kalça kırığı patolojik kırığın bir türü, doğrulanacak): kırık Yok -> kalça Yok;
    kalça Var -> kırık Var. Kırık Yok + kalça Var çelişkidir: KMY_SARTI UYARI.
    """
    ad = "KMY Şartı"
    yas, kirik = girdi.hasta_yasi, girdi.patolojik_kirik
    sekonder, kalca = girdi.sekonder_osteoporoz, girdi.patolojik_kalca_kirigi_raporda
    muaf_yas, yas_esigi = kmy["kmy_aranmayan_yas"], kmy["yas_esigi"]
    if girdi.t_skoru is not None:
        t, t_kaynak = girdi.t_skoru, "girilen"
    else:
        t, t_kaynak = degerler.get("T skoru"), "rapor metninden"

    if kirik is False and kalca is True:
        return [_sonuc("KMY_SARTI", ad, "UYARI",
                       f"{kod}: KMY şartı kontrol edilemedi: bilgiler çelişiyor: patolojik kırık Yok "
                       f"ama kalça kırığı Var (kalça kırığı patolojik kırığın bir türü; doğrulanacak) "
                       f"({SUT_4217_NOTU}).",
                       "Patolojik kırık ve kalça kırığı bilgilerini rapordan kontrol edin."),
                _kmy_tarihi(girdi, kmy, kod)]

    cikarimlar = []
    if kirik is False and kalca is None:
        kalca = False
        cikarimlar.append("kalça kırığı, patolojik kırık Yok olduğu için Yok sayıldı")
    if kalca is True and kirik is None:
        kirik = True
        cikarimlar.append("patolojik kırık, kalça kırığı Var olduğu için Var sayıldı")
    cikarim_notu = (f" Çıkarım: {'; '.join(cikarimlar)} (kalça kırığı patolojik kırığın bir türü; "
                    "doğrulanacak)." if cikarimlar else "")

    def kart(durum: str, mesaj: str, aksiyon: Optional[str] = None) -> SutKuralSonuc:
        return _sonuc("KMY_SARTI", ad, durum, mesaj + cikarim_notu, aksiyon)

    if kalca is True or (yas is not None and yas >= muaf_yas):
        neden = ("raporda patolojik kalça kırığı var" if kalca is True
                 else f"hasta {yas} yaşında ({muaf_yas} ve üzeri)")
        return [kart("UYGUN", f"{kod}: KMY şartı aranmaz, {neden} ({SUT_4217_NOTU}).")]

    def esik(y: int, k: bool, s: bool) -> Tuple[float, str]:
        """Bu yaş/kırık/sekonder durumunda geçerli en gevşek T eşiği ve nedeni."""
        adaylar = []
        if k:
            adaylar.append((kmy["t_esik_patolojik_kirik"], "patolojik kırık var"))
        elif y >= yas_esigi:
            adaylar.append((kmy["t_esik_kiriksiz_yas_esigi_ve_uzeri"], f"kırık yok, {yas_esigi} yaş ve üzeri"))
        else:
            # Eşiğin kaynak notu JSON'dan (t_esik_kiriksiz_yas_esigi_alti_not); boşsa eski sabit metin
            kaynak = (kmy.get("t_esik_kiriksiz_yas_esigi_alti_not") or "").strip()
            adaylar.append((kmy["t_esik_kiriksiz_yas_esigi_alti"],
                            f"kırık yok, {yas_esigi} yaş altı; {kmy['t_esik_kiriksiz_yas_esigi_alti']:g} "
                            + (f"değeri: {kaynak}" if kaynak else "değeri doğrulanacak")))
        if s:
            adaylar.append((kmy["t_esik_sekonder_osteoporoz"], "sekonder osteoporoz var"))
        return max(adaylar, key=lambda a: a[0])

    def secenekler(deger, bilinmiyorsa):
        return [deger] if deger is not None else bilinmiyorsa

    # (yaş, kırık, sekonder, kalça) olası her durumun sonucu
    durumlar: Dict[Tuple, str] = {}
    esikler = []
    for y in secenekler(yas, [yas_esigi - 1, yas_esigi, muaf_yas]):
        for k in secenekler(kirik, [True, False]):
            for s in secenekler(sekonder, [True, False]):
                for c in secenekler(kalca, [True, False]):
                    if c and not k:
                        continue  # kalça kırığı varken patolojik kırık yok olamaz
                    if c or y >= muaf_yas:
                        durumlar[(y, k, s, c)] = "UYGUN"  # KMY aranmaz
                        continue
                    e = esik(y, k, s)
                    esikler.append(e)
                    durumlar[(y, k, s, c)] = ("EKSIK" if t is None
                                              else ("UYGUN" if t <= e[0] else "KESINTI_RISKI"))
    sonuc_kumesi = set(durumlar.values())

    def sonucu_degistirir(sira: int) -> bool:
        """Bilinmeyen alanın değerine göre olası sonuçlar ayrışıyor mu?"""
        gruplar: Dict[object, set] = {}
        for anahtar, s in durumlar.items():
            gruplar.setdefault(anahtar[sira], set()).add(s)
        return len({frozenset(g) for g in gruplar.values()}) > 1

    # Zorunlu bilgiler (yaş, kırık, T) eksikse her zaman; isteğe bağlı iki alan yalnızca
    # sonucu değiştirebiliyorsa listelenir.
    eksik = [a for a, d in (("yaş", yas), ("kırık durumu", kirik), ("T skoru", t)) if d is None]
    eksik += [a for a, d, sira in (("sekonder osteoporoz", sekonder, 2),
                                   ("raporda patolojik kalça kırığı", kalca, 3))
              if d is None and sonucu_degistirir(sira)]
    t_metni = f"T skoru {t:g} ({t_kaynak})" if t is not None else ""
    if sonuc_kumesi == {"UYGUN"}:
        # Bilinmeyen alanlar varken en sıkı eşik gösterilir (T onu da sağlıyor)
        e = min(esikler, key=lambda a: a[0])
        sart = (f"gereken ≤ {e[0]:g} ({e[1]})" if not eksik
                else f"eksik bilgiye ({', '.join(eksik)}) rağmen olası her durumda sağlanıyor")
        kmy_sonuc = kart("UYGUN", f"{kod}: {t_metni}; {sart} ({SUT_4217_NOTU}).")
    elif sonuc_kumesi == {"KESINTI_RISKI"}:
        e = max(esikler, key=lambda a: a[0])
        kmy_sonuc = kart("KESINTI_RISKI",
                         f"{kod}: {t_metni}; gereken ≤ {e[0]:g} ({e[1]}): KMY şartı sağlanmıyor "
                         f"({SUT_4217_NOTU}).",
                         "Rapordaki KMY sonucunu ve endikasyonu hekimle görüşün.")
    else:
        kmy_sonuc = kart("UYARI",
                         f"{kod}: KMY şartı kontrol edilemedi: eksik bilgi ({', '.join(eksik)}) "
                         f"({SUT_4217_NOTU}).",
                         "Eksik bilgileri girin (yaş, patolojik kırık, T skoru, sekonder "
                         "osteoporoz, raporda kalça kırığı).")
    return [kmy_sonuc, _kmy_tarihi(girdi, kmy, kod)]


def _kmy_tarihi(girdi: ReceteGirdi, kmy: dict, kod: str) -> SutKuralSonuc:
    """KMY tarihi: rapor başlangıç tarihinden önceki son kmy_gecerlilik_yil yıl içinde."""
    t_ad, yil = "KMY Tarihi", kmy["kmy_gecerlilik_yil"]
    rapor, olcum = girdi.rapor_baslangic_tarihi, girdi.kmy_tarihi
    if olcum is None or rapor is None:
        eksik_tarih = [a for a, d in (("KMY tarihi", olcum), ("rapor başlangıç tarihi", rapor)) if d is None]
        tarih_sonuc = _sonuc("KMY_TARIHI", t_ad, "UYARI",
                             f"{kod}: KMY tarihi kontrol edilemedi: {', '.join(eksik_tarih)} girilmedi "
                             f"({SUT_4217_NOTU}).",
                             "KMY tarihini ve rapor başlangıç tarihini girin.")
    else:
        alt = _ay_ekle(rapor, -12 * yil)
        if alt <= olcum <= rapor:
            tarih_sonuc = _sonuc("KMY_TARIHI", t_ad, "UYGUN",
                                 f"{kod}: KMY {olcum.isoformat()}, rapor başlangıcından ({rapor.isoformat()}) "
                                 f"önceki son {yil} yıl içinde ({SUT_4217_NOTU}).")
        else:
            konum = "rapor başlangıç tarihinden sonra" if olcum > rapor else f"{yil} yıldan eski"
            tarih_sonuc = _sonuc("KMY_TARIHI", t_ad, "KESINTI_RISKI",
                                 f"{kod}: KMY {olcum.isoformat()}, {konum}; rapor başlangıcından "
                                 f"({rapor.isoformat()}) önceki son {yil} yıl ({alt.isoformat()} – "
                                 f"{rapor.isoformat()}) içinde olmalı ({SUT_4217_NOTU}).",
                                 "Güncel KMY ölçümü isteyin.")
    return tarih_sonuc


def _tarih_yaz(t: date) -> str:
    return f"{t.isoformat()} ({_GUN_ADLARI[t.weekday()]})"


def is_gunu_ekle(baslangic: date, n: int, tatiller: frozenset, ayni_gun_sayilir: bool) -> date:
    """
    Başlangıçtan itibaren n. iş gününü döndürür. İş günü = hafta içi ve tatil listesinde değil.
    ayni_gun_sayilir=False: başlangıç günü sayılmaz, ertesi günden saymaya başlanır.
    """
    gun = baslangic if ayni_gun_sayilir else baslangic + timedelta(days=1)
    sayac = 0
    while True:
        if gun.weekday() < 5 and gun not in tatiller:
            sayac += 1
            if sayac == n:
                return gun
        gun += timedelta(days=1)


# Doz şeması: "3*1", "3x1", "3 x 1", "2*0,5" (tablet) veya "2*1000 mg" (doz başına mg).
# İsteğe bağlı dönem öneki: "günde 2*500 mg", "haftada 1*1", "ayda 1*1", "2 haftada 1x1",
# "14 günde 1x40 mg". "N ayda" desteklenmez (çevrilemez -> UYARI).
_DOZ_SEMASI = re.compile(
    r"\s*(?:(?:(\d+)\s*)?(günde|gunde|haftada|ayda)\s+)?(\d+)\s*[*xX×]\s*(\d+(?:[.,]\d+)?)\s*(mg)?\s*",
    re.IGNORECASE,
)
_DONEM_GUN = {"günde": 1, "gunde": 1, "haftada": 7, "ayda": 30}
_ILAC_MG = re.compile(r"(\d+(?:[.,]\d+)?)\s*mg\b", re.IGNORECASE)
DOZ_SEMASI_VARSAYIMI = (
    "Varsayım: 'A*B' = günde A kez B tablet; 'A*B mg' = günde A kez B mg, tablet gücü ilaç "
    "adındaki mg değeri. Dönemli yazımda günlük tablet = dönemdeki tablet / dönemin gün sayısı: "
    "'haftada' = 7 gün, 'N haftada' = 7×N gün, 'ayda' = 30 gün, 'N günde' = N gün "
    "(eczacı beyanı, SUT ile doğrulanmadı)."
)


def _sayi(metin: str) -> float:
    return float(metin.replace(",", "."))


def _doz_coz(sema: Optional[str]) -> Optional[Tuple["re.Match", int, str]]:
    """Doz şemasını ayrıştırır: (eşleşme, dönemin gün sayısı, dönem yazımı). Geçersizse None."""
    m = _DOZ_SEMASI.fullmatch(sema or "")
    if not m:
        return None
    donem = (m.group(2) or "").lower()
    if not donem:
        return m, 1, ""
    gun = _DONEM_GUN[donem]
    if m.group(1) is not None:
        n = int(m.group(1))
        if n <= 0 or donem == "ayda":
            return None  # "0 haftada" ya da "2 ayda": desteklenmiyor
        gun *= n
        donem = f"{n} {donem}"
    return m, gun, donem


def doz_donemi_notu(sema: Optional[str]) -> str:
    """Dönemli şema için mesaja eklenecek varsayım ('haftada' = 7 gün...); günlükse boş."""
    coz = _doz_coz((sema or "").strip())
    if not coz or coz[1] == 1:
        return ""
    return (f" Varsayım: '{coz[2]}' = {coz[1]} gün; günlük tablet = dönemdeki tablet / {coz[1]} "
            "(eczacı beyanı, SUT ile doğrulanmadı).")


def doz_semasindan_gunluk_tablet(sema: Optional[str], ilac_adi: Optional[str]) -> Optional[float]:
    """
    Doz şemasını günlük tablet sayısına çevirir (varsayım DOZ_SEMASI_VARSAYIMI'nda):
      '3*1', '3x1', '3 x 1'  -> 3 kez x 1 tablet = 3
      '2*1000 mg' + 'Metformin 1000 mg' -> 2 kez x 1000 mg / 1000 mg = 2 tablet
      'haftada 1*1' -> 1/7; 'ayda 1*1' -> 1/30; '2 haftada 1x1' -> 1/14; '14 günde 1x40 mg' -> /14
    Çevrilemezse None: biçim dışı, sıfır değer, ilaç adında mg yok ya da birden fazla farklı mg var.
    """
    coz = _doz_coz(sema)
    if coz is None:
        return None
    m, gun, _ = coz
    kez, miktar = int(m.group(3)), _sayi(m.group(4))
    if kez <= 0 or miktar <= 0:
        return None
    if not m.group(5):
        return kez * miktar / gun
    guclar = {_sayi(x) for x in _ILAC_MG.findall(ilac_adi or "")}
    if len(guclar) != 1:
        return None
    guc = guclar.pop()
    return kez * miktar / guc / gun if guc > 0 else None


_DUZ_SAYI = re.compile(r"\s*(\d+(?:[.,]\d+)?)\s*")


def gunluk_tablete_cevir(deger: Optional[str], ilac_adi: Optional[str]) -> Optional[float]:
    """
    Düz sayı ("2", "1,5") -> tablet/gün olarak aynen; değilse doz şeması çevirisi
    (doz_semasindan_gunluk_tablet: "3*1", "2*1000 mg"). Çevrilemezse veya sıfırsa None.
    """
    if deger is None:
        return None
    m = _DUZ_SAYI.fullmatch(deger)
    if m:
        sayi = _sayi(m.group(1))
        return sayi if sayi > 0 else None
    return doz_semasindan_gunluk_tablet(deger, ilac_adi)


def _uyari_agirligi(uyari: dict) -> Tuple[float, int]:
    """
    Aynı test ve yöndeki klinik uyarıları sıralamak için anahtar; küçük olan daha ağırdır.
    "<"/"<=" için en küçük eşik, ">"/">=" için en büyük eşik en sıkı (en ağır) olandır.
    Eşik eşitse katı operatör ("<", ">") daha az değeri kapsadığı için daha ağırdır.
    """
    op, deger = uyari["operator"], uyari["value"]
    if _YON[op] == "alt":
        return (deger, 0 if op == "<" else 1)
    return (-deger, 0 if op == ">" else 1)


def _dizgi_listesi_mi(deger) -> bool:
    """Boş olmayan, her öğesi boş olmayan dizgi olan liste mi?"""
    return isinstance(deger, list) and bool(deger) and all(isinstance(x, str) and x.strip() for x in deger)


def _onek_uyar_mi(kod: str, onekler: List[str]) -> bool:
    return any(_icd_normalize(kod).startswith(_icd_normalize(p)) for p in onekler)


# Yeni kuralların (grup ICD istisnası, ICD-branş eşlemesi, branş ya da rapor, birlikte ödenmez) notu
ONAY_BEKLIYOR = "eczacı onayı bekliyor"
# sut_rules.json drug_groups[].icd_branslari[] kayıtlarında izinli alanlar
_ICD_BRANS_ALANLARI = frozenset({"icd_onekleri", "branslar", "rapor_ile_branslar", "atif",
                                 "brans_disi_sonuc", "not"})


def _brans_veya_rapor_dogrula(kural: dict, yer: str) -> None:
    """brans_veya_rapor (bool), brans_atif (atıf, brans_veya_rapor ile zorunlu) ve
    rapor_duzenleyen_branslari (dizgi listesi) alanları; ilaç ve grup kuralında ortak."""
    bvr = kural.get("brans_veya_rapor")
    if bvr is not None and not isinstance(bvr, bool):
        raise ValueError(f"{yer}: 'brans_veya_rapor' true ya da false olmalı.")
    if bvr and (not isinstance(kural.get("brans_atif"), str) or not kural["brans_atif"].strip()):
        raise ValueError(f"{yer}: 'brans_veya_rapor' için 'brans_atif' (SUT/RG atfı) gerekli.")
    rdb = kural.get("rapor_duzenleyen_branslari")
    if rdb is not None and not _dizgi_listesi_mi(rdb):
        raise ValueError(f"{yer}: 'rapor_duzenleyen_branslari' boş olmayan dizgi listesi olmalı.")


def _sonuc(
    kod: str, ad: str, durum: str, mesaj: str, aksiyon: Optional[str] = None
) -> SutKuralSonuc:
    return SutKuralSonuc(
        kural_kodu=kod, kural_adi=ad, durum=durum, mesaj=mesaj, onerilen_aksiyon=aksiyon
    )


class SutKuralMotoru:
    def __init__(
        self,
        csv_yolu: Union[str, Path],
        kural_yolu: Union[str, Path],
        tatil_yolu: Optional[Union[str, Path]] = None,
        ilac_yolu: Optional[Union[str, Path]] = None,
    ):
        self.csv_yolu = Path(csv_yolu)
        self.kural_yolu = Path(kural_yolu)
        # Varsayılan: kural dosyasının yanındaki resmi_tatiller.json (yoksa tatil listesi tanımsız)
        self.tatil_yolu = Path(tatil_yolu) if tatil_yolu else self.kural_yolu.parent / "resmi_tatiller.json"
        # tatiller: tam gün tatiller; yarim_gunler: arifeler; tatil_yillari: listenin kapsadığı yıllar
        self.yarim_gunler: frozenset = frozenset()
        self.tatil_yillari: frozenset = frozenset()
        # Kaynak notu: tek metin ya da yıla göre {"2026": "...", "2027": "..."}
        self.tatil_kaynagi: Optional[Union[str, Dict[str, str]]] = None
        self.tatiller: frozenset = self._tatilleri_yukle()
        # İlaç bazlı kurallar: kural dosyasının yanındaki ilac_kurallari.json. Dosya yoksa
        # ilaç bazlı kontroller devre dışı kalır (None) ve bir uyarı loglanır.
        self.ilac_yolu = Path(ilac_yolu) if ilac_yolu else self.kural_yolu.parent / "ilac_kurallari.json"
        self.ilac_kurallari: Optional[dict] = self._ilac_kurallarini_yukle()
        # Yükleme özeti: {"morfoloji": n, "aralik": n, "ocr_l1_hatasi": n}
        self.atlanan_kayitlar: Dict[str, int] = {neden: 0 for neden in _ATLAMA_KALIPLARI}
        # Noktasız yedek arama: 'E116' -> 'E11.6'. Belirsiz anahtarlar None tutulur.
        self._noktasiz_indeks: Dict[str, Optional[str]] = {}
        self.icd_sozlugu: Dict[str, Tuple[str, str]] = self._icd_yukle()
        self.kural_seti: dict = self._kurallari_yukle()
        self.gruplar: Dict[str, dict] = {
            g["group_code"]: g for g in self.kural_seti.get("drug_groups", [])
        }

    # ------------------------------------------------------------ Yükleyiciler
    def _icd_yukle(self) -> Dict[str, Tuple[str, str]]:
        if not self.csv_yolu.exists():
            raise FileNotFoundError(
                f"ICD-10 dosyası bulunamadı: {self.csv_yolu}. "
                "'icd10_kodlari.csv' dosyasını proje klasörüne koyun."
            )

        sozluk: Dict[str, Tuple[str, str]] = {}
        # utf-8-sig: dosya başındaki BOM karakterini temizler
        with open(self.csv_yolu, "r", encoding="utf-8-sig", newline="") as f:
            ilk_satir = f.readline()
            f.seek(0)
            ayirac = ";" if ilk_satir.count(";") > ilk_satir.count(",") else ","
            okuyucu = csv.DictReader(f, delimiter=ayirac)
            for satir in okuyucu:
                temiz = {
                    (k or "").strip().lstrip("\ufeff"): (v or "").strip()
                    for k, v in satir.items()
                }
                kod = temiz.get("icd_code", "")
                aciklama = temiz.get("description", "")
                if not kod:
                    continue
                neden = _atlama_nedeni(kod)
                if neden is not None:
                    self.atlanan_kayitlar[neden] += 1
                    continue
                sozluk[_icd_anahtar(kod)] = (kod, aciklama)

        # Yedek indeks yalnızca sözlüğe alınmış ICD-10 tanı kodlarından kurulur.
        for anahtar in sozluk:
            noktasiz = _icd_normalize(anahtar)
            if noktasiz in self._noktasiz_indeks and self._noktasiz_indeks[noktasiz] != anahtar:
                self._noktasiz_indeks[noktasiz] = None  # iki farklı kod: tahmin etme
            else:
                self._noktasiz_indeks[noktasiz] = anahtar

        logger.info(
            "ICD-10 yüklendi: %d kod, %d kayıt atlandı %s",
            len(sozluk), self.atlanan_kayit_sayisi, self.atlanan_kayitlar,
        )
        return sozluk

    @property
    def atlanan_kayit_sayisi(self) -> int:
        return sum(self.atlanan_kayitlar.values())

    def _kurallari_yukle(self) -> dict:
        if not self.kural_yolu.exists():
            raise FileNotFoundError(
                f"SUT kural dosyası bulunamadı: {self.kural_yolu}. "
                "'sut_rules.json' dosyasını proje klasörüne koyun."
            )
        with open(self.kural_yolu, "r", encoding="utf-8-sig") as f:
            veri = json.load(f)
        # required_lab_tests[].ihlal_durumu: eşik ihlalinin sonucu (varsayılan KESINTI_RISKI)
        for grup in veri.get("drug_groups", []):
            for test in grup.get("required_lab_tests", []):
                if test.get("ihlal_durumu", "KESINTI_RISKI") not in _IHLAL_DURUMLARI:
                    raise ValueError(
                        f"{self.kural_yolu.name}: {grup.get('group_code')} / {test.get('test_name')} "
                        f"'ihlal_durumu' {sorted(_IHLAL_DURUMLARI)} değerlerinden biri olmalı."
                    )
                for bool_alan in ("deger_zorunlu", "aktif"):
                    if not isinstance(test.get(bool_alan, True), bool):
                        raise ValueError(
                            f"{self.kural_yolu.name}: {grup.get('group_code')} / {test.get('test_name')} "
                            f"'{bool_alan}' true ya da false olmalı."
                        )
            if "ldl_esikleri" in grup:
                self._ldl_esiklerini_dogrula(grup["ldl_esikleri"], grup.get("group_code"))
            self._grup_brans_alanlarini_dogrula(grup)
        if "birlikte_odenmez" in veri:
            self._birlikte_odenmez_dogrula(veri["birlikte_odenmez"])
        if "ilac_cozumleme" in veri:
            bolum = veri["ilac_cozumleme"]
            yer = f"{self.kural_yolu.name}: ilac_cozumleme"
            if not isinstance(bolum, dict) or not isinstance(bolum.get("aktif"), bool):
                raise ValueError(f"{yer} nesne olmalı ve 'aktif' true ya da false olmalı.")
            if set(bolum) - _COZUMLEME_ALANLARI:
                raise ValueError(f"{yer}: bilinmeyen alan {sorted(set(bolum) - _COZUMLEME_ALANLARI)}.")
        rutin = veri.get("rutin_kontrol_onekleri", [])
        if not isinstance(rutin, list) or not all(isinstance(x, str) and x.strip() for x in rutin):
            raise ValueError(f"{self.kural_yolu.name}: 'rutin_kontrol_onekleri' dizgi listesi olmalı.")
        return veri

    def _grup_brans_alanlarini_dogrula(self, grup: dict) -> None:
        """icd_branslari, brans_veya_rapor, rapor_duzenleyen_branslari (tanımsızsa eski davranış)."""
        yer = f"{self.kural_yolu.name}: {grup.get('group_code')}"
        kayitlar = grup.get("icd_branslari")
        if kayitlar is not None:
            if not isinstance(kayitlar, list) or not kayitlar:
                raise ValueError(f"{yer} 'icd_branslari' boş olmayan liste olmalı.")
            for i, k in enumerate(kayitlar):
                kyer = f"{yer} icd_branslari[{i}]"
                if not isinstance(k, dict):
                    raise ValueError(f"{kyer}: nesne olmalı.")
                bilinmeyen = sorted(set(k) - _ICD_BRANS_ALANLARI)
                if bilinmeyen:
                    raise ValueError(f"{kyer}: bilinmeyen alan {bilinmeyen}.")
                for alan in ("icd_onekleri", "branslar"):
                    if not _dizgi_listesi_mi(k.get(alan)):
                        raise ValueError(f"{kyer}: '{alan}' boş olmayan dizgi listesi olmalı.")
                if k.get("rapor_ile_branslar") is not None and not _dizgi_listesi_mi(k["rapor_ile_branslar"]):
                    raise ValueError(f"{kyer}: 'rapor_ile_branslar' boş olmayan dizgi listesi olmalı.")
                if not isinstance(k.get("atif"), str) or not k["atif"].strip():
                    raise ValueError(f"{kyer}: 'atif' (SUT/RG atfı) gerekli.")
                if k.get("brans_disi_sonuc", "KESINTI_RISKI") not in _IHLAL_DURUMLARI:
                    raise ValueError(f"{kyer}: 'brans_disi_sonuc' {sorted(_IHLAL_DURUMLARI)} değerlerinden biri olmalı.")
        _brans_veya_rapor_dogrula(grup, yer)

    def _birlikte_odenmez_dogrula(self, bolum) -> None:
        """birlikte_odenmez bölümü: bilinmeyen alan, boş taraf, atıfsız kayıt açık hatadır."""
        yer = f"{self.kural_yolu.name}: birlikte_odenmez"
        if not isinstance(bolum, dict):
            raise ValueError(f"{yer} nesne olmalı.")
        bilinmeyen = sorted(set(bolum) - _BO_BOLUM_ALANLARI)
        if bilinmeyen:
            raise ValueError(f"{yer}: bilinmeyen alan {bilinmeyen}.")
        gun = bolum.get("gecmis_gun")
        if isinstance(gun, bool) or not isinstance(gun, int) or gun <= 0:
            raise ValueError(f"{yer}: 'gecmis_gun' pozitif tamsayı olmalı.")
        if not isinstance(bolum.get("gecmis_gun_onay_notu"), str) or not bolum["gecmis_gun_onay_notu"].strip():
            raise ValueError(f"{yer}: 'gecmis_gun_onay_notu' gerekli.")
        kayitlar = bolum.get("kayitlar")
        if not isinstance(kayitlar, list) or not kayitlar:
            raise ValueError(f"{yer}: 'kayitlar' boş olmayan liste olmalı.")
        gorulen = set()
        for i, k in enumerate(kayitlar):
            kyer = f"{yer} kayitlar[{i}]"
            if not isinstance(k, dict):
                raise ValueError(f"{kyer}: nesne olmalı.")
            bilinmeyen = sorted(set(k) - _BO_KAYIT_ALANLARI)
            if bilinmeyen:
                raise ValueError(f"{kyer}: bilinmeyen alan {bilinmeyen}.")
            for alan in ("id", "atif", "onay_notu"):
                if not isinstance(k.get(alan), str) or not k[alan].strip():
                    raise ValueError(f"{kyer}: '{alan}' gerekli.")
            if k["id"] in gorulen:
                raise ValueError(f"{kyer}: '{k['id']}' kimliği tekrar ediyor.")
            gorulen.add(k["id"])
            for alan in ("taraf_a", "taraf_b"):
                taraf = k.get(alan)
                if (not _dizgi_listesi_mi(taraf)
                        or any(not p.strip() for oge in taraf for alt in oge.split("|") for p in alt.split("+"))):
                    raise ValueError(f"{kyer}: '{alan}' boş olamaz; boş olmayan etkin madde listesi olmalı.")
            if k.get("sonuc") not in _IHLAL_DURUMLARI:
                raise ValueError(f"{kyer}: 'sonuc' {sorted(_IHLAL_DURUMLARI)} değerlerinden biri olmalı.")

    def _ldl_esiklerini_dogrula(self, esikler, grup_kodu) -> None:
        def sayi_mi(x):
            return isinstance(x, (int, float)) and not isinstance(x, bool)

        def hata(neden):
            raise ValueError(f"{self.kural_yolu.name}: {grup_kodu} 'ldl_esikleri' {neden}.")

        if not isinstance(esikler, dict):
            hata("nesne olmalı")
        yollar = esikler.get("risk_yollari")
        if not isinstance(yollar, list) or not yollar:
            hata("içinde boş olmayan 'risk_yollari' listesi olmalı")
        for y in yollar:
            if not isinstance(y, dict) or not isinstance(y.get("yol"), str) or not sayi_mi(y.get("ldl_buyuktur")):
                hata("her risk yolunda 'yol' (metin) ve 'ldl_buyuktur' (sayı) olmalı")
            m = y.get("min_risk_faktoru")
            if not isinstance(m, int) or isinstance(m, bool) or not 0 <= m <= 3:
                hata("'min_risk_faktoru' 0-3 arası tam sayı olmalı")
        if not sayi_mi(esikler.get("yuksek_risk_ldl_buyuktur")):
            hata("'yuksek_risk_ldl_buyuktur' sayı olmalı")
        g = esikler.get("olcum_araligi_min_gun")
        if not isinstance(g, int) or isinstance(g, bool) or g <= 0:
            hata("'olcum_araligi_min_gun' pozitif tam sayı olmalı")

    def _tatilleri_yukle(self) -> frozenset:
        """
        resmi_tatiller.json iki biçimde okunur:
          yeni: {"kapsanan_yillar": [2026], "tam_gun": [...], "yarim_gun": [...], "kaynak": "..."}
          eski: ["2026-10-29", ...]  -> tam gün listesi; kapsanan yıllar = listedeki tarihlerin yılları
        Tam gün tatilleri döndürür; yarım günleri, kapsanan yılları ve kaynağı nesneye yazar.
        Dosya yoksa hiçbir yıl kapsanmaz.
        """
        if not self.tatil_yolu.exists():
            return frozenset()
        with open(self.tatil_yolu, "r", encoding="utf-8-sig") as f:
            veri = json.load(f)
        ad = self.tatil_yolu.name

        def tarihler(liste, alan: str) -> frozenset:
            if not isinstance(liste, list):
                raise ValueError(f"{ad}: '{alan}' tarih listesi olmalı (örn. [\"2026-10-29\"]).")
            return frozenset(date.fromisoformat(str(t)) for t in liste)

        if isinstance(veri, list):  # eski biçim
            tam = tarihler(veri, "liste")
            self.tatil_yillari = frozenset(t.year for t in tam)
            return tam
        if not isinstance(veri, dict):
            raise ValueError(f"{ad}: nesne ya da tarih listesi olmalı.")
        yillar = veri.get("kapsanan_yillar")
        if (not isinstance(yillar, list) or not yillar
                or not all(isinstance(y, int) and not isinstance(y, bool) for y in yillar)):
            raise ValueError(f"{ad}: 'kapsanan_yillar' boş olmayan tam sayı listesi olmalı.")
        tam = tarihler(veri.get("tam_gun", []), "tam_gun")
        yarim = tarihler(veri.get("yarim_gun", []), "yarim_gun")
        disarida = sorted({t.year for t in tam | yarim} - set(yillar))
        if disarida:
            raise ValueError(f"{ad}: {disarida} yılındaki tarihler 'kapsanan_yillar' içinde değil.")
        if tam & yarim:
            raise ValueError(f"{ad}: aynı tarih hem tam hem yarım gün olamaz.")
        # Hafta sonuna düşen tatil/arife hata değildir: iş günü hesabında zaten etkisizdir.
        kaynak = veri.get("kaynak")
        if kaynak is not None and not isinstance(kaynak, str) and not (
                isinstance(kaynak, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in kaynak.items())):
            raise ValueError(f"{ad}: 'kaynak' metin ya da yıla göre metin nesnesi olmalı.")
        self.yarim_gunler = yarim
        self.tatil_yillari = frozenset(yillar)
        self.tatil_kaynagi = kaynak
        return tam

    def _tatil_kaynak_notu(self, yillar: range) -> str:
        """Sayım aralığındaki yılların kaynak notları (yıl bazlı kaynakta yalnız ilgili yıllar)."""
        if isinstance(self.tatil_kaynagi, dict):
            return "".join(f" Tatil listesi kaynağı ({y}): {self.tatil_kaynagi[str(y)]}."
                           for y in yillar if str(y) in self.tatil_kaynagi)
        return f" Tatil listesi: {self.tatil_kaynagi}." if self.tatil_kaynagi else ""

    def _ilac_kurallarini_yukle(self) -> Optional[dict]:
        """
        ilac_kurallari.json'u yükler ve biçimini denetler (hatalı dosya açılışta ValueError).
        Tanımsız alanlar null olabilir; o alanın kontrolü UYARI üretir.
        """
        if not self.ilac_yolu.exists():
            logger.warning("%s bulunamadı; ilaç bazlı kurallar devre dışı.", self.ilac_yolu.name)
            return None
        with open(self.ilac_yolu, "r", encoding="utf-8-sig") as f:
            veri = json.load(f)
        ad = self.ilac_yolu.name
        if not isinstance(veri, dict) or not isinstance(veri.get("ilaclar"), list):
            raise ValueError(f"{ad}: 'ilaclar' listesi olan bir nesne olmalı.")
        yasakli = veri.get("yasakli_icd_onekleri", [])
        if not isinstance(yasakli, list) or not all(isinstance(x, str) and x.strip() for x in yasakli):
            raise ValueError(f"{ad}: 'yasakli_icd_onekleri' dizgi listesi olmalı.")
        kodlar = set()
        for i, t in enumerate(veri["ilaclar"]):
            yer = f"{ad} ilaclar[{i}]"
            if not isinstance(t, dict) or not t.get("ilac_kodu") or t["ilac_kodu"] in kodlar:
                raise ValueError(f"{yer}: benzersiz 'ilac_kodu' gerekli.")
            kodlar.add(t["ilac_kodu"])
            anahtar = t.get("anahtar_kelimeler")
            if not isinstance(anahtar, list) or not anahtar or not all(isinstance(k, str) and k.strip() for k in anahtar):
                raise ValueError(f"{yer}: 'anahtar_kelimeler' boş olmayan dizgi listesi olmalı.")
            for alan in ("guc_mg", "max_gunluk_tablet", "guc_mg_en_az"):
                d = t.get(alan)
                if d is not None and (isinstance(d, bool) or not isinstance(d, (int, float)) or d <= 0):
                    raise ValueError(f"{yer}: '{alan}' pozitif sayı ya da null olmalı.")
            if t.get("guc_mg") is not None and t.get("guc_mg_en_az") is not None:
                raise ValueError(f"{yer}: 'guc_mg' (tam eşitlik) ve 'guc_mg_en_az' birlikte kullanılamaz.")
            kutu = t.get("kutu_secenekleri")
            if kutu is not None and (not isinstance(kutu, list) or not kutu
                                     or not all(isinstance(k, int) and not isinstance(k, bool) and k > 0 for k in kutu)):
                raise ValueError(f"{yer}: 'kutu_secenekleri' pozitif tam sayı listesi ya da null olmalı.")
            for alan in ("izinli_icd_onekleri", "izinli_branslar"):
                d = t.get(alan)
                if alan == "izinli_branslar" and d == TUM_HEKIMLER:
                    continue  # özel değer: tüm hekimler reçete edebilir
                if d is not None and (not isinstance(d, list) or not all(isinstance(x, str) and x.strip() for x in d)):
                    raise ValueError(f"{yer}: '{alan}' dizgi listesi ya da null olmalı"
                                     + (f" (ya da \"{TUM_HEKIMLER}\")." if alan == "izinli_branslar" else "."))
                if alan == "izinli_branslar" and d is not None and TUM_HEKIMLER in d:
                    raise ValueError(f"{yer}: \"{TUM_HEKIMLER}\" liste içinde değil, tek başına yazılmalı.")
            if t.get("rapor_gerekli") is not None and not isinstance(t.get("rapor_gerekli"), bool):
                raise ValueError(f"{yer}: 'rapor_gerekli' true, false ya da null olmalı.")
            if t.get("izinli_branslar_kimin", "recete_yazan") not in _BRANS_KIMIN:
                raise ValueError(f"{yer}: 'izinli_branslar_kimin' {sorted(_BRANS_KIMIN)} değerlerinden biri olmalı.")
            self._istisna_alanlarini_dogrula(t, yer)
            _brans_veya_rapor_dogrula(t, yer)
            if t.get("brans_veya_rapor") and (not _dizgi_listesi_mi(t.get("izinli_branslar"))
                                              or t.get("izinli_branslar_kimin") == "rapor_duzenleyen"):
                raise ValueError(f"{yer}: 'brans_veya_rapor' için 'izinli_branslar' reçeteyi yazan "
                                 "hekim için branş listesi olmalı.")
            kmy = t.get("kmy_sarti")
            if kmy is not None:
                if not isinstance(kmy, dict):
                    raise ValueError(f"{yer}: 'kmy_sarti' nesne ya da null olmalı.")
                for alan in _KMY_SAYI_ALANLARI:
                    d = kmy.get(alan)
                    if isinstance(d, bool) or not isinstance(d, (int, float)):
                        raise ValueError(f"{yer}: 'kmy_sarti.{alan}' sayı olmalı.")
                for alan in _KMY_TAMSAYI_ALANLARI:
                    d = kmy.get(alan)
                    if isinstance(d, bool) or not isinstance(d, int) or d <= 0:
                        raise ValueError(f"{yer}: 'kmy_sarti.{alan}' pozitif tam sayı olmalı.")
        return veri

    @staticmethod
    def _istisna_alanlarini_dogrula(t: dict, yer: str) -> None:
        """grup_icd_istisnasi ve ilgili alanlar (yoksa hiçbir şey değişmez)."""
        istisna = t.get("grup_icd_istisnasi")
        ilgili = ("istisna_rapor_gerekli", "istisna_rapor_branslari", "grup_icd_istisnasi_atif")
        if istisna is None:
            if any(t.get(a) is not None for a in ilgili):
                raise ValueError(f"{yer}: {', '.join(ilgili)} yalnızca 'grup_icd_istisnasi' ile kullanılır.")
            return
        if not _dizgi_listesi_mi(istisna):
            raise ValueError(f"{yer}: 'grup_icd_istisnasi' boş olmayan dizgi listesi olmalı.")
        if not isinstance(t.get("grup_icd_istisnasi_atif"), str) or not t["grup_icd_istisnasi_atif"].strip():
            raise ValueError(f"{yer}: 'grup_icd_istisnasi_atif' (SUT/RG atfı) gerekli.")
        if not isinstance(t.get("istisna_rapor_gerekli", False), bool):
            raise ValueError(f"{yer}: 'istisna_rapor_gerekli' true ya da false olmalı.")
        branslar = t.get("istisna_rapor_branslari")
        if branslar is None or _dizgi_listesi_mi(branslar):
            return
        if (not isinstance(branslar, dict) or not branslar
                or not all(_dizgi_listesi_mi(v) for v in branslar.values())):
            raise ValueError(f"{yer}: 'istisna_rapor_branslari' dizgi listesi ya da "
                             "{ICD öneki: [branşlar]} nesnesi olmalı.")
        fazla = sorted(set(branslar) - set(istisna))
        if fazla:
            raise ValueError(f"{yer}: 'istisna_rapor_branslari' anahtarları 'grup_icd_istisnasi' içinde "
                             f"olmalı: {fazla}")

    def ilac_tanimi_bul(self, ilac_adi: str) -> List[dict]:
        """
        İlaç adına uyan ilaç bazlı tanımlar. Eşleşme: anahtar kelimelerden biri adda geçmeli ve
        tanımda guc_mg varsa ilaç adındaki TEK mg değeri ona eşit olmalı ('Glifor 1000 mg');
        guc_mg_en_az varsa TEK mg değeri ona eşit ya da büyük olmalı ('Atorvastatin 40 mg' >= 40).
        """
        if not self.ilac_kurallari:
            return []
        ad = _normalize(ilac_adi)
        guclar = {_sayi(x) for x in _ILAC_MG.findall(ilac_adi or "")}
        eslesen = []
        for t in self.ilac_kurallari["ilaclar"]:
            if not any(_normalize(k) in ad for k in t["anahtar_kelimeler"]):
                continue
            if t.get("guc_mg") is not None and guclar != {float(t["guc_mg"])}:
                continue
            en_az = t.get("guc_mg_en_az")
            if en_az is not None and (len(guclar) != 1 or next(iter(guclar)) < float(en_az)):
                continue
            eslesen.append(t)
        return eslesen

    # -------------------------------------------------------------- Yardımcılar
    def icd_sorgula(self, kod: str) -> Optional[Tuple[str, str]]:
        """
        Arama sırası:
          (a) noktalı tam eşleşme ('M80.0'),
          (b) noktasız yedek ('M800' -> 'M80.0'),
          (c) yıldız yedeği: yalnızca yıldızlı kaydı olan kod ('M09.1' -> 'M09.1*').
        (c) ile bulunan kaydın kodu '*' ile biter; çağıran kod bunu yıldız_kodu_mu() ile anlar.
        """
        kayit = self._tam_veya_noktasiz(kod)
        if kayit is not None or kod.strip().endswith("*"):
            return kayit
        return self._tam_veya_noktasiz(kod.strip() + "*")

    def _tam_veya_noktasiz(self, kod: str) -> Optional[Tuple[str, str]]:
        kayit = self.icd_sozlugu.get(_icd_anahtar(kod))
        if kayit is not None:
            return kayit
        hedef = self._noktasiz_indeks.get(_icd_normalize(kod))
        return self.icd_sozlugu.get(hedef) if hedef is not None else None

    @staticmethod
    def yildizli_kod_mu(kayit: Optional[Tuple[str, str]]) -> bool:
        """Kayıt yıldızlı (belirti/manifestasyon) bir ICD-10 koduna mı ait?"""
        return kayit is not None and kayit[0].strip().endswith("*")

    def ilac_grubu_bul(self, ilac_adi: str) -> Optional[str]:
        ad = _normalize(ilac_adi)
        for grup_kodu, grup in self.gruplar.items():
            if any(_normalize(k) in ad for k in grup.get("drug_keywords", [])):
                return grup_kodu
        return None

    # ----------------------------------------------------------------- Analiz
    def analiz_et(
        self, girdi: ReceteGirdi, gecmis_kaynagi: Optional[GecmisKaynagi] = None,
        ilac_cozumleyici: Optional[IlacCozumleyici] = None,
        ilac_cozumleyici_toplu: Optional[IlacCozumleyiciToplu] = None,
    ) -> AnalizYaniti:
        """
        gecmis_kaynagi verilirse ve istekte hasta_kodu varsa, gecmis_ilaclar bu kaynaktan
        doldurulur (istekte elle gelen gecmis_ilaclar her zaman önceliklidir).
        ilac_cozumleyici / ilac_cozumleyici_toplu yalnızca sut_rules.json ilac_cozumleme.aktif true
        iken kullanılır; toplu verilmişse o tercih edilir (istek başına tek çağrı).
        """
        girdi, hasta_sonucu = self._hasta_gecmisini_uygula(girdi, gecmis_kaynagi)
        # sut_rules.json ilac_cozumleme aktifse marka adına çözümlenen etkin maddeler ada eklenir;
        # sonraki tüm eşleşmeler (grup, ilaç bazlı tanım, birlikte ödenmez) mevcut haliyle çalışır.
        girdi, cozumleme_sonucu = self._ilac_adini_cozumle(girdi, ilac_cozumleyici, ilac_cozumleyici_toplu)
        degerler = klinik_degerleri_cikar(girdi.rapor_metni)
        grup_kodu = self.ilac_grubu_bul(girdi.ilac_adi)
        sonuclar: List[SutKuralSonuc] = []

        # Kural 1: ICD-10 geçerliliği
        icd_kaydi = self.icd_sorgula(girdi.icd_kodu)
        if icd_kaydi is None:
            sonuclar.append(_sonuc(
                "ICD_GECERLILIK", "ICD-10 Kod Doğrulama", "KESINTI_RISKI",
                f"'{girdi.icd_kodu.strip().upper()}' ICD-10 listesinde bulunamadı.",
                "Tanı kodunu kontrol edip geçerli bir ICD-10 kodu girin.",
            ))
        elif self.yildizli_kod_mu(icd_kaydi):
            # Hekimler yalnızca kodu girer, yıldız sembolünün kesinti açısından önemi yok
            # (eczacı beyanı): yıldızlı kayıtla eşleşme UYGUN, yıldız yalnızca bilgi.
            sonuclar.append(_sonuc(
                "ICD_GECERLILIK", "ICD-10 Kod Doğrulama", "UYGUN",
                f"{icd_kaydi[0]} - {icd_kaydi[1]} (bilgi: eşleşen kayıt yıldızlı belirti kodudur).",
            ))
        else:
            sonuclar.append(_sonuc(
                "ICD_GECERLILIK", "ICD-10 Kod Doğrulama", "UYGUN",
                f"{icd_kaydi[0]} - {icd_kaydi[1]}",
            ))

        # Ek tanılar: her biri ayrı ICD_GECERLILIK kartında; geçerli olanlar tanı uyumunda kullanılır
        gecerli_ek: List[str] = []
        for ek in (k.strip() for k in (girdi.ek_tani_kodlari or [])):
            if not ek:
                continue
            ek_kayit = self.icd_sorgula(ek)
            if ek_kayit is None:
                sonuclar.append(_sonuc(
                    "ICD_GECERLILIK", "ICD-10 Kod Doğrulama (ek tanı)", "KESINTI_RISKI",
                    f"Ek tanı '{ek.upper()}' ICD-10 listesinde bulunamadı.",
                    "Ek tanı kodunu kontrol edip geçerli bir ICD-10 kodu girin.",
                ))
            else:
                gecerli_ek.append(ek)
                sonuclar.append(_sonuc(
                    "ICD_GECERLILIK", "ICD-10 Kod Doğrulama (ek tanı)", "UYGUN",
                    f"Ek tanı: {ek_kayit[0]} - {ek_kayit[1]}",
                ))
        sonuclar.extend(self._kontrol_rutin_kontrol(girdi, gecerli_ek))

        if hasta_sonucu is not None:
            sonuclar.append(hasta_sonucu)
        if cozumleme_sonucu is not None:
            sonuclar.append(cozumleme_sonucu)

        # Reçete düzeyindeki kurallar: ilaç grubundan bağımsız, her reçeteye uygulanır.
        sonuclar.append(self._kontrol_recete_gecerlilik(girdi))
        sonuclar.extend(self._kontrol_rapor_suresi(girdi))
        sonuclar.extend(self._kontrol_doz(girdi))
        # İlaç bazlı kurallar (ilac_kurallari.json): grup tanımı olsun olmasın uygulanır.
        sonuclar.extend(self._kontrol_yasakli_icd(girdi))
        # Birlikte ödenmez (sut_rules.json birlikte_odenmez): bölüm tanımsızsa hiç çalışmaz.
        sonuclar.extend(self._kontrol_birlikte_odenmez(girdi))
        # İlaç bazlı grup ICD istisnası (ilac_kurallari.json grup_icd_istisnasi): yalnızca tek bir
        # tanımla eşleşen ilaçta ve tanı grubun listesine uymadığında. Tanımsızsa None (eski davranış).
        grup = self.gruplar.get(grup_kodu) if grup_kodu else None
        istisna = (self._istisna_eslesmesi(girdi, grup, gecerli_ek)
                   if icd_kaydi is not None else None)
        ilac_sonuclari, kapsam, eksik_kontrol = self._kontrol_ilac_bazli(girdi, icd_kaydi, degerler, istisna)
        sonuclar.extend(ilac_sonuclari)
        # Tek bir ilaç bazlı tanımla eşleşti mi (ILAC_BAZLI_TANIM bilgi kartı yalnızca o zaman çıkar)
        ilac_tanimli = any(s.kural_kodu == "ILAC_BAZLI_TANIM" for s in ilac_sonuclari)

        if grup_kodu is None and ilac_tanimli:
            # İlaç bazlı tanımı olan ilaçta ayrı ILAC_TANIMSIZ kartı yok: grup kurallarının
            # tanımsızlığı tek kontrol kapsamı uyarısına eklenir.
            kod = self.ilac_tanimi_bul(girdi.ilac_adi)[0]["ilac_kodu"]
            grup_notu = (f"SUT grup kuralları (ilaç-tanı uyumu, laboratuvar, önceki ilaç) {kod} için "
                         "tanımsız: ilaç, kural setindeki gruplardan hiçbiriyle eşleşmedi.")
            aksiyon = "İlacın SUT ek listesindeki kurallarını manuel kontrol edin."
            if kapsam is None:
                kapsam = _sonuc("KONTROL_KAPSAMI", _KAPSAM_ADI, "UYARI",
                                f"{kod}: ilaç bazlı kontroller tanımlı; {grup_notu}", aksiyon)
            else:
                kapsam = kapsam.model_copy(update={
                    "mesaj": f"{kapsam.mesaj} Ayrıca {grup_notu}",
                    "onerilen_aksiyon": f"{kapsam.onerilen_aksiyon} {aksiyon}",
                })
        if kapsam is not None:  # reçete başına en fazla BİR kontrol kapsamı uyarısı
            sonuclar.append(kapsam)

        if grup_kodu is None:
            if not ilac_tanimli:  # ilaç bazlı tanımı olmayan ilaçta mevcut davranış
                sonuclar.append(_sonuc(
                    "ILAC_TANIMSIZ", "İlaç Grubu Tespiti", "UYARI",
                    "İlaç, SUT kural setindeki gruplardan hiçbiriyle eşleşmedi.",
                    "İlacın SUT ek listesindeki kurallarını manuel kontrol edin.",
                ))
            return self._yanit_olustur(None, degerler, sonuclar, eksik_kontrol)

        if icd_kaydi is not None:
            sonuclar.append(self._kontrol_ilac_tani(girdi, grup, gecerli_ek, istisna))
        sonuclar.extend(self._kontrol_brans(girdi, grup))
        # Not: grup düzeyindeki max_daily_dose / max_prescription_days kontrolleri devre dışı
        # (eczacıya göre doz ilacın gücüne göre değişiyor, reçete süresi ise iş günüyle sınırlı).
        # JSON alanları yerinde duruyor ama okunmuyor.
        sonuclar.extend(self._kontrol_rapor_gerekli(girdi, grup))
        sonuclar.extend(self._kontrol_lab(girdi, grup, degerler))
        sonuclar.extend(self._kontrol_ldl_esik(girdi, grup, degerler))
        sonuclar.extend(self._kontrol_klinik_uyarilar(grup, degerler))
        sonuclar.extend(self._kontrol_onceki_ilac(girdi, grup))

        return self._yanit_olustur(grup_kodu, degerler, sonuclar, eksik_kontrol)

    # ------------------------------------------------- Marka adı -> etkin madde
    @staticmethod
    def _etkenli_ad(ad: str, sonuc: Optional[dict]) -> Optional[str]:
        """Çözümlenmişse 'AD [etken: a, b]', değilse None (ad olduğu gibi bırakılır)."""
        if not sonuc or not sonuc.get("etken_madde"):
            return None
        return f"{ad} [etken: {', '.join(sonuc['etken_madde'])}]"

    def _ilac_adini_cozumle(
        self, girdi: ReceteGirdi, cozumleyici: Optional[IlacCozumleyici],
        toplu: Optional[IlacCozumleyiciToplu] = None,
    ) -> Tuple[ReceteGirdi, Optional[SutKuralSonuc]]:
        """Kapalıysa girdi aynen döner ve kart üretilmez (eski davranış). Açıksa ana ilaç, aynı
        reçetedeki diğer ilaçlar ve geçmiş ilaçlar TEK çağrıda çözülür (toplu verilmişse tek toplu
        sorgu; yoksa her benzersiz ad için cozumleyici). Tek bir bilgi kartı (UYGUN) üretilir; diğer
        ilaçlar için yalnızca sayılar yazılır, ad yazılmaz. Çözülemeyen ad olduğu gibi kalır."""
        if not (self.kural_seti.get("ilac_cozumleme") or {}).get("aktif"):
            return girdi, None
        kod, ad = "ILAC_COZUMLEME", "Marka → Etkin Madde"
        degismedi = "ilaç adı olduğu gibi değerlendirildi"
        if cozumleyici is None and toplu is None:
            return girdi, _sonuc(kod, ad, "UYGUN",
                                 f"Bilgi: marka→etkin madde çözülemedi, veritabanı yok; {degismedi}.")
        digerleri = list(dict.fromkeys(
            a for a in [*girdi.ayni_recetedeki_ilaclar, *(g.ilac_adi for g in girdi.gecmis_ilaclar)]
            if a.strip()))
        adlar = list(dict.fromkeys([girdi.ilac_adi, *digerleri]))
        # Veritabanından gelen geçmiş şema sınırından geçmez: fazlası çözümlenmeden kalır.
        asildi = len(adlar) > ILAC_AD_SINIRI
        adlar = adlar[:ILAC_AD_SINIRI]
        try:
            cozum = toplu(adlar) if toplu is not None else {a: cozumleyici(a) for a in adlar}
        except IlacCozumlemeHatasi:
            return girdi, _sonuc(kod, ad, "UYGUN",
                                 f"Bilgi: marka→etkin madde çözülemedi, veritabanına ulaşılamadı; {degismedi}.")

        sonuc = cozum.get(girdi.ilac_adi)
        yeni_ad = self._etkenli_ad(girdi.ilac_adi, sonuc)
        if yeni_ad is None:
            mesaj = f"Bilgi: '{girdi.ilac_adi}' için etkin madde bulunamadı ya da belirsiz; {degismedi}."
        else:
            etken = ", ".join(sonuc["etken_madde"])
            onay = f" ({ONAY_BEKLIYOR})" if sonuc.get("onay_bekliyor") else ""
            mesaj = (f"Bilgi: '{girdi.ilac_adi}' etkin madde olarak çözüldü: {etken}{onay}; "
                     "kurallar bu etkin maddeyle de eşleştirildi.")
        guncelle = {} if yeni_ad is None else {"ilac_adi": yeni_ad}
        if digerleri:
            yeni = {a: self._etkenli_ad(a, cozum.get(a)) for a in digerleri}
            cozulen = [a for a in digerleri if yeni[a]]
            bekleyen = sum(1 for a in cozulen if cozum[a].get("onay_bekliyor"))
            guncelle["ayni_recetedeki_ilaclar"] = [yeni.get(a) or a for a in girdi.ayni_recetedeki_ilaclar]
            guncelle["gecmis_ilaclar"] = [
                g.model_copy(update={"ilac_adi": yeni[g.ilac_adi]}) if yeni.get(g.ilac_adi) else g
                for g in girdi.gecmis_ilaclar]
            mesaj += (f" Diğer ilaçlar (aynı reçete ve geçmiş): {len(cozulen)} ilaç adı etkin maddesine "
                      f"çözümlendi" + (f" ({bekleyen} tanesi {ONAY_BEKLIYOR})" if bekleyen else "")
                      + f"; {len(digerleri) - len(cozulen)} ilaç adı çözümlenemedi.")
            if asildi:
                mesaj += f" En fazla {ILAC_AD_SINIRI} farklı ad çözümlenir; fazlası denenmedi."
        return (girdi.model_copy(update=guncelle) if guncelle else girdi), _sonuc(kod, ad, "UYGUN", mesaj)

    # ---------------------------------------------------------- Birlikte ödenmez
    @staticmethod
    def _bo_esleyen_ogeler(ilac_adi: str, taraf: List[str]) -> set:
        """
        Taraftaki öğelerden ilaç adına uyanlar. Öğe yazımı: 'a|b' eş anlamlı (biri yeter),
        'a+b' birleşik (hepsi adda geçmeli, ör. 'empagliflozin+linagliptin').
        """
        ad = _normalize(ilac_adi)
        return {
            oge for oge in taraf
            if any(all(_normalize(p) in ad for p in alt.split("+")) for alt in oge.split("|"))
        }

    def _bo_cakisiyor_mu(self, kayit: dict, ilac: str, diger: str) -> bool:
        """Bir ilaç bir tarafın, diğeri öbür tarafın FARKLI bir öğesine uyuyorsa çakışma."""
        if _normalize(ilac) == _normalize(diger):
            return False  # aynı ilaç tekrar yazılmış: bu kontrolün konusu değil
        for x_taraf, y_taraf in (("taraf_a", "taraf_b"), ("taraf_b", "taraf_a")):
            xler = self._bo_esleyen_ogeler(ilac, kayit[x_taraf])
            yler = self._bo_esleyen_ogeler(diger, kayit[y_taraf])
            if any(x != y for x in xler for y in yler):
                return True
        return False

    def _kontrol_birlikte_odenmez(self, girdi: ReceteGirdi) -> List[SutKuralSonuc]:
        bolum = self.kural_seti.get("birlikte_odenmez")
        if not bolum:
            return []
        kod, ad = "BIRLIKTE_ODENMEZ", "Birlikte Ödenmez"
        gun = bolum["gecmis_gun"]
        referans = girdi.recete_tarihi or date.today()
        sinir = referans - timedelta(days=gun)
        recetedeki = [x.strip() for x in girdi.ayni_recetedeki_ilaclar if x.strip()]
        sonuclar: List[SutKuralSonuc] = []
        bakilan: List[dict] = []
        for k in bolum["kayitlar"]:
            if not (self._bo_esleyen_ogeler(girdi.ilac_adi, k["taraf_a"])
                    or self._bo_esleyen_ogeler(girdi.ilac_adi, k["taraf_b"])):
                continue
            bakilan.append(k)
            etiket = f"{k['atif']}; {k['onay_notu']}"
            ayni = [d for d in recetedeki if self._bo_cakisiyor_mu(k, girdi.ilac_adi, d)]
            gecmis_tarihli, gecmis_tarihsiz = [], []
            for g in girdi.gecmis_ilaclar:
                if not self._bo_cakisiyor_mu(k, girdi.ilac_adi, g.ilac_adi):
                    continue
                if g.son_kullanim_tarihi is None:
                    gecmis_tarihsiz.append(g.ilac_adi)
                elif g.son_kullanim_tarihi >= sinir:
                    gecmis_tarihli.append(g.ilac_adi)
            if ayni:
                sonuclar.append(_sonuc(
                    kod, ad, k["sonuc"],
                    f"{k['id']}: '{girdi.ilac_adi}' ile aynı reçetedeki {', '.join(repr(d) for d in ayni)} "
                    f"birlikte ödenmez ({etiket}).",
                    "Birlikte ödenmeyen ilaçlardan birini reçeteden çıkarın; hekimle görüşün.",
                ))
            elif gecmis_tarihli or gecmis_tarihsiz:
                parcalar = []
                if gecmis_tarihli:
                    parcalar.append(f"son {gun} gün içinde kullanılan {', '.join(repr(d) for d in gecmis_tarihli)}")
                if gecmis_tarihsiz:
                    parcalar.append(f"geçmişteki {', '.join(repr(d) for d in gecmis_tarihsiz)} "
                                    f"(tarih bilinmiyor, {gun} gün kuralı uygulanamadı)")
                sonuclar.append(_sonuc(
                    kod, ad, "UYARI",
                    f"{k['id']}: '{girdi.ilac_adi}' ile {'; '.join(parcalar)} birlikte kullanım olabilir, "
                    f"doğrulayın ({etiket}; {bolum['gecmis_gun_onay_notu']}).",
                    "Önceki ilacın bırakılıp bırakılmadığını hastadan/kayıtlardan doğrulayın.",
                ))
        # Çakışma yoksa ve karşılaştırılacak bilgi verildiyse tek UYGUN kartı (bakılan kayıtlarla)
        if bakilan and not sonuclar and (recetedeki or girdi.gecmis_ilaclar):
            sonuclar.append(_sonuc(
                kod, ad, "UYGUN",
                f"{', '.join(k['id'] for k in bakilan)}: aynı reçetede ve son {gun} günlük geçmişte "
                f"'{girdi.ilac_adi}' ile birlikte ödenmeyen ilaç bulunmadı "
                f"({'; '.join(k['atif'] for k in bakilan)}; {ONAY_BEKLIYOR}).",
            ))
        return sonuclar

    # ---------------------------------------------------------- Hasta geçmişi
    @staticmethod
    def _hasta_gecmisini_uygula(
        girdi: ReceteGirdi, gecmis_kaynagi: Optional[GecmisKaynagi]
    ) -> Tuple[ReceteGirdi, Optional[SutKuralSonuc]]:
        kod = (girdi.hasta_kodu or "").strip().upper()
        if not kod:
            return girdi, None  # hasta kodu yok: eski davranış, ek kural üretilmez

        ad = "Hasta İlaç Geçmişi"
        if girdi.gecmis_ilaclar:
            return girdi, _sonuc(
                "HASTA_GECMIS", ad, "UYGUN",
                f"Geçmiş ilaçlar istekten alındı ({len(girdi.gecmis_ilaclar)} kayıt); "
                f"{kod} için veritabanı kaydı kullanılmadı.",
            )
        if gecmis_kaynagi is None:
            return girdi, _sonuc(
                "HASTA_GECMIS", ad, "UYARI",
                "Veritabanı yapılandırılmadığı için hasta kodu kullanılamadı; "
                "geçmiş ilaç kullanımı kontrol edilemedi.",
                "Geçmiş ilaçları elle girin.",
            )
        try:
            gecmis = gecmis_kaynagi(kod)
        except GecmisKaynagiHatasi:
            return girdi, _sonuc(
                "HASTA_GECMIS", ad, "UYARI",
                "Hasta geçmişi veritabanından alınamadı.",
                "Geçmiş ilaçları elle girin veya veritabanı bağlantısını kontrol edin.",
            )
        if gecmis is None:
            return girdi, _sonuc(
                "HASTA_GECMIS", ad, "UYARI",
                f"Hasta kodu veritabanında bulunamadı ({kod}).",
                "Hasta kodunu kontrol edin veya geçmiş ilaçları elle girin.",
            )
        return girdi.model_copy(update={"gecmis_ilaclar": list(gecmis)}), _sonuc(
            "HASTA_GECMIS", ad, "UYGUN",
            f"{kod} için veritabanından {len(gecmis)} ilaç kaydı alındı.",
        )

    # ------------------------------------------------------------- Kontroller
    def _kontrol_rutin_kontrol(self, girdi: ReceteGirdi, gecerli_ek: List[str]) -> List[SutKuralSonuc]:
        """
        Ana tanı rutin kontrol öneki (sut_rules.json rutin_kontrol_onekleri, şu an Z00) ile
        başlıyorsa geçerli ve rutin kontrol olmayan bir ek tanı gerekir (eczacı beyanı).
        """
        onekler = [_icd_normalize(p) for p in self.kural_seti.get("rutin_kontrol_onekleri", [])]

        def rutin_mi(kod: str) -> bool:
            return any(_icd_normalize(kod).startswith(p) for p in onekler)

        if not onekler or not rutin_mi(girdi.icd_kodu):
            return []
        kod, ad = "RUTIN_KONTROL_TANISI", "Rutin Kontrol Tanısı"
        ana = girdi.icd_kodu.strip().upper()
        uygun_ek = [e.upper() for e in gecerli_ek if not rutin_mi(e)]
        if uygun_ek:
            return [_sonuc(kod, ad, "UYGUN",
                           f"Ana tanı {ana} rutin kontrol muayenesi; ek tanı var ({', '.join(uygun_ek)}) "
                           f"({ECZACI_BEYANI}).")]
        neden = ("ek tanılarda yalnızca rutin kontrol kodu var" if gecerli_ek
                 else "geçerli bir ek tanı yok")
        return [_sonuc(kod, ad, "KESINTI_RISKI",
                       f"Ana tanı {ana}: rutin kontrol muayenesi tek başına ödenmez, ek tanı gerekli; "
                       f"{neden} ({ECZACI_BEYANI}).",
                       "Hekimden reçeteye geçerli bir ek tanı yazmasını isteyin.")]

    def _tek_tanim(self, ilac_adi: str) -> Optional[dict]:
        """İlaç adı TEK bir ilaç bazlı tanımla eşleşiyorsa o tanım, değilse None."""
        tanimlar = self.ilac_tanimi_bul(ilac_adi)
        return tanimlar[0] if len(tanimlar) == 1 else None

    def _istisna_eslesmesi(
        self, girdi: ReceteGirdi, grup: Optional[dict], gecerli_ek: List[str]
    ) -> Optional[dict]:
        """
        Grup tanı listesine uymayan ana/ek tanı, ilacın grup_icd_istisnasi öneklerinden birine
        uyuyorsa istisna bilgisi (kod, onek, tani, atif, tanim); aksi halde None.
        Grup listesine uyan tanıda istisna devreye girmez: mevcut davranış aynen kalır.
        """
        if grup is None:
            return None
        tanim = self._tek_tanim(girdi.ilac_adi)
        if tanim is None or not tanim.get("grup_icd_istisnasi"):
            return None
        izinli = grup.get("allowed_icd_prefixes", [])
        tanilar = [girdi.icd_kodu] + list(gecerli_ek)
        if not izinli or any(_onek_uyar_mi(k, izinli) for k in tanilar):
            return None
        for kod in tanilar:
            for onek in tanim["grup_icd_istisnasi"]:
                if _onek_uyar_mi(kod, [onek]):
                    return {"kod": tanim["ilac_kodu"], "onek": onek, "tani": kod.strip().upper(),
                            "atif": tanim["grup_icd_istisnasi_atif"], "tanim": tanim}
        return None

    @staticmethod
    def _kontrol_ilac_tani(girdi: ReceteGirdi, grup: dict, gecerli_ek: Optional[List[str]] = None,
                           istisna: Optional[dict] = None) -> SutKuralSonuc:
        """Ana tanı ya da geçerli ek tanılardan biri grubun izinli öneklerine uyuyorsa UYGUN.
        istisna: ilacın grup_icd_istisnasi ile eşleşen tanı (yalnızca o ilaç için uygun sayılır)."""
        izinli = grup.get("allowed_icd_prefixes", [])
        ana = girdi.icd_kodu.strip().upper()
        if istisna is not None:
            return _sonuc(
                "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "UYGUN",
                f"{grup['group_name']} listesinde {istisna['tani']} yok; {istisna['kod']} için ilaç bazlı "
                f"istisna ({istisna['onek']}) ile uygun sayıldı ({istisna['atif']}; {ONAY_BEKLIYOR}).",
            )
        if not izinli:
            return _sonuc(
                "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "UYGUN",
                f"{grup['group_name']} için {ana} tanısı uygundur.",
            )

        def uyar_mi(kod: str) -> bool:
            return any(_icd_normalize(kod).startswith(_icd_normalize(p)) for p in izinli)

        if uyar_mi(girdi.icd_kodu):
            return _sonuc(
                "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "UYGUN",
                f"{grup['group_name']} için {ana} tanısı uygundur.",
            )
        uyan_ek = [e.strip().upper() for e in (gecerli_ek or []) if uyar_mi(e)]
        if uyan_ek:
            return _sonuc(
                "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "UYGUN",
                f"{grup['group_name']} için ana tanı {ana} uygun değil, ek tanı "
                f"{', '.join(uyan_ek)} uygundur.",
            )
        ek_metni = f" (ek tanılar: {', '.join(e.strip().upper() for e in gecerli_ek)})" if gecerli_ek else ""
        return _sonuc(
            "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "KESINTI_RISKI",
            f"{grup['group_name']} için {ana} tanısı SUT'a uygun değil{ek_metni}.",
            f"Tanı şu gruplardan biri olmalı: {', '.join(izinli)}",
        )

    @staticmethod
    def _brans_yetkili_mi(hekim_brans: str, izinli_ham: List[str]) -> bool:
        brans = _normalize(hekim_brans)
        return any(brans == b or b in brans for b in (_normalize(x) for x in izinli_ham))

    @staticmethod
    def _icd_brans_kaydi(icd_kodu: str, grup: dict) -> Optional[dict]:
        """Ana tanıyla eşleşen icd_branslari kaydı; birden fazla eşleşirse en uzun önekli olan."""
        en_iyi, uzunluk = None, -1
        for kayit in grup.get("icd_branslari") or []:
            for onek in kayit["icd_onekleri"]:
                n = len(_icd_normalize(onek))
                if _onek_uyar_mi(icd_kodu, [onek]) and n > uzunluk:
                    en_iyi, uzunluk = kayit, n
        return en_iyi

    @staticmethod
    def _brans_veya_rapor_karti(
        girdi: ReceteGirdi, kod: str, ad: str, etiket: str, branslar: List[str],
        rapor_branslari: Optional[List[str]], atif: str,
    ) -> SutKuralSonuc:
        """Listedeki branş -> UYGUN; değilse rapor varsa UYGUN (raporu düzenleyen branş kuralı
        varsa ona bakılır), rapor yoksa KESİNTİ RİSKİ, rapor durumu bilinmiyorsa UYARI."""
        hekim = girdi.hekim_brans
        on_ek = (f"{etiket}: listedeki branşlar ({', '.join(branslar)}) ya da bu branşların raporuna "
                 f"dayanarak tüm hekimler ({atif}; {ONAY_BEKLIYOR})")
        if SutKuralMotoru._brans_yetkili_mi(hekim, branslar):
            return _sonuc(kod, ad, "UYGUN", f"{on_ek}. Reçeteyi yazan '{hekim}' listede.")
        on_ek += f". Reçeteyi yazan '{hekim}' listede değil"
        if girdi.rapor_var is None:
            return _sonuc(kod, ad, "UYARI", f"{on_ek}; rapor durumu belirtilmedi.", "'rapor_var' alanını doldurun.")
        if girdi.rapor_var is False:
            return _sonuc(kod, ad, "KESINTI_RISKI", f"{on_ek} ve rapor yok.",
                          "Listedeki branştan hekim reçetesi ya da uzman raporu gerekli.")
        return SutKuralMotoru._rapor_duzenleyen_karti(girdi, kod, ad, on_ek, rapor_branslari)

    @staticmethod
    def _kontrol_brans(girdi: ReceteGirdi, grup: dict) -> List[SutKuralSonuc]:
        """
        Grup branş kısıtı. icd_branslari tanımlı ve ana tanı bir kayıtla eşleşirse o kaydın
        branşları (branş dışı sonucu kayıttan, rapora dayalı branşlar rapor varsa uygun);
        aksi halde required_doctor_specialties (eski davranış). brans_veya_rapor: true ise
        listede olmayan hekim için rapor aranır.
        """
        kayit = SutKuralMotoru._icd_brans_kaydi(girdi.icd_kodu, grup)
        izinli_ham = kayit["branslar"] if kayit else grup.get("required_doctor_specialties", [])
        if not izinli_ham:
            return []
        kod, ad = "HEKIM_BRANS", "Hekim Branş Kısıtı"
        if grup.get("brans_veya_rapor"):
            atif = (kayit or {}).get("atif") or grup["brans_atif"]
            return [SutKuralMotoru._brans_veya_rapor_karti(
                girdi, kod, ad, grup["group_name"], izinli_ham, grup.get("rapor_duzenleyen_branslari"), atif)]
        if kayit is not None:
            return [SutKuralMotoru._icd_brans_karti(girdi, kayit)]
        if SutKuralMotoru._brans_yetkili_mi(girdi.hekim_brans, izinli_ham):
            return [_sonuc(
                "HEKIM_BRANS", "Hekim Branş Kısıtı", "UYGUN",
                f"'{girdi.hekim_brans}' branşı bu ilaç için yetkili.",
            )]
        return [_sonuc(
            "HEKIM_BRANS", "Hekim Branş Kısıtı", "KESINTI_RISKI",
            f"'{girdi.hekim_brans}' branşı bu ilacı yazmaya yetkili değil.",
            f"Yetkili branşlar: {', '.join(izinli_ham)}",
        )]

    @staticmethod
    def _icd_brans_karti(girdi: ReceteGirdi, kayit: dict) -> SutKuralSonuc:
        """icd_branslari kaydına göre branş kartı (tanıya göre branş, SUT atıflı)."""
        kod, ad = "HEKIM_BRANS", "Hekim Branş Kısıtı"
        hekim, ana = girdi.hekim_brans, girdi.icd_kodu.strip().upper()
        on_ek = (f"{ana} tanısında yetkili branşlar: {', '.join(kayit['branslar'])} "
                 f"({kayit['atif']}; {ONAY_BEKLIYOR})")
        if SutKuralMotoru._brans_yetkili_mi(hekim, kayit["branslar"]):
            return _sonuc(kod, ad, "UYGUN", f"{on_ek}. '{hekim}' listede.")
        rapor_ile = kayit.get("rapor_ile_branslar")
        disi = kayit.get("brans_disi_sonuc", "KESINTI_RISKI")
        if rapor_ile and SutKuralMotoru._brans_yetkili_mi(hekim, rapor_ile):
            on_ek += f"; '{hekim}' bu branşların raporuna dayanarak yazabilir"
            if girdi.rapor_var is True:
                return _sonuc(kod, ad, "UYGUN", f"{on_ek}, rapor var.")
            if girdi.rapor_var is None:
                return _sonuc(kod, ad, "UYARI", f"{on_ek}; rapor durumu belirtilmedi.",
                              "'rapor_var' alanını doldurun.")
            return _sonuc(kod, ad, disi, f"{on_ek}; rapor yok.",
                          "Listedeki branştan uzman raporu gerekli.")
        return _sonuc(kod, ad, disi, f"{on_ek}. '{hekim}' listede değil.",
                      "SUT'taki rapora dayalı yazım izinlerini rapordan kontrol edin."
                      if disi == "UYARI" else f"Yetkili branşlar: {', '.join(kayit['branslar'])}")

    def _kontrol_recete_gecerlilik(self, girdi: ReceteGirdi) -> SutKuralSonuc:
        """Teslim, reçete tarihinden sonraki N iş günü içinde olmalı (N: sut_rules.json)."""
        kod, ad = "RECETE_GECERLILIK", "Reçete Geçerlilik Süresi"
        recete, teslim = girdi.recete_tarihi, girdi.teslim_tarihi
        if recete is None or teslim is None:
            return _sonuc(
                kod, ad, "UYARI",
                "Reçete tarihi ve teslim tarihi birlikte girilmediği için reçetenin geçerlilik "
                "süresi kontrol edilemedi.",
                "'recete_tarihi' ve 'teslim_tarihi' alanlarını doldurun.",
            )
        if teslim < recete:
            return _sonuc(
                kod, ad, "KESINTI_RISKI",
                f"Tarih hatası: teslim tarihi {_tarih_yaz(teslim)}, reçete tarihinden "
                f"{_tarih_yaz(recete)} önce.",
                "Reçete ve teslim tarihlerini kontrol edin.",
            )

        n = self.kural_seti.get("recete_gecerlilik_is_gunu")
        sayim = self.kural_seti.get("gun_sayimi_baslangici", "ikisi")
        yarim_sayilir = self.kural_seti.get("yarim_gun_is_gunu_sayilir")
        if (isinstance(n, bool) or not isinstance(n, int) or n < 1
                or sayim not in _SAYIM_AYARLARI or not isinstance(yarim_sayilir, bool)):
            return _sonuc(
                kod, ad, "UYARI",
                "Reçete geçerlilik süresi sut_rules.json'da tanımlı değil veya geçersiz "
                "('recete_gecerlilik_is_gunu', 'gun_sayimi_baslangici', 'yarim_gun_is_gunu_sayilir').",
                "Kural dosyasını kontrol edin.",
            )

        # Yarım gün (arife) mesai olduğu için iş günü sayılır; ayar false ise tatil sayılır.
        tatiller = self.tatiller if yarim_sayilir else self.tatiller | self.yarim_gunler
        yontemler = _SAYIM_AYARLARI[sayim]
        sonlar = {y: is_gunu_ekle(recete, n, tatiller, y == "B") for y in yontemler}
        en_gec = max(sonlar.values())

        if len(yontemler) == 2:
            son_metni = (f"son geçerli teslim günü A ({_YONTEM_ADI['A']}): {_tarih_yaz(sonlar['A'])}, "
                         f"B ({_YONTEM_ADI['B']}): {_tarih_yaz(sonlar['B'])}")
        else:
            y = yontemler[0]
            son_metni = f"son geçerli teslim günü {_tarih_yaz(sonlar[y])} (yöntem: {_YONTEM_ADI[y]})"
        notlar = f"Süre {n} iş günü ({ECZACI_BEYANI})."
        pencere_yarim = sorted(g for g in self.yarim_gunler if recete <= g <= en_gec)
        if pencere_yarim:
            notlar += (f" Yarım gün (arife) {', '.join(g.isoformat() for g in pencere_yarim)} "
                       f"{'iş günü' if yarim_sayilir else 'tatil'} sayıldı (doğrulanacak).")
        notlar += self._tatil_kaynak_notu(range(recete.year, en_gec.year + 1))
        bilgi = f"Reçete {_tarih_yaz(recete)}, teslim {_tarih_yaz(teslim)}; {son_metni}. {notlar}"

        # Sayım penceresi (reçete .. en geç son gün) tatil listesinin kapsamadığı bir yıla
        # düşüyorsa sessizce "tatil yok" sayılmaz: sonuç kesin değil.
        eksik = sorted(set(range(recete.year, en_gec.year + 1)) - self.tatil_yillari)
        if eksik:
            yil = ", ".join(map(str, eksik))
            return _sonuc(kod, ad, "UYARI",
                          f"Tatil listesi bu yıl için tanımlı değil ({yil}); süre yalnızca hafta sonu "
                          f"ve bilinen tatiller hariç tutularak hesaplandı, kesin değil. {bilgi}",
                          f"resmi_tatiller.json'a {yil} tatillerini ekleyin.")

        uygun = [y for y in yontemler if teslim <= sonlar[y]]
        if len(uygun) == len(yontemler):
            return _sonuc(kod, ad, "UYGUN", bilgi)
        if not uygun:
            return _sonuc(kod, ad, "KESINTI_RISKI", f"Reçetenin süresi dolmuş. {bilgi}",
                          "Hekimden yeni reçete isteyin.")
        return _sonuc(kod, ad, "UYARI",
                      f"Sayım yöntemi eczacıyla doğrulanmalı: teslim A yöntemine göre süre içinde, "
                      f"B yöntemine göre süre dolmuş. {bilgi}",
                      "Reçete gününün sayılıp sayılmadığını eczacıyla doğrulayın.")

    @staticmethod
    def _kontrol_rapor_suresi(girdi: ReceteGirdi) -> List[SutKuralSonuc]:
        """Rapor tarihleri verilmişse reçete tarihi rapor aralığında olmalı (uçlar dahil)."""
        kod, ad = "RAPOR_SURESI", "Rapor Geçerlilik Aralığı"
        bas, bit, recete = girdi.rapor_baslangic_tarihi, girdi.rapor_bitis_tarihi, girdi.recete_tarihi
        if bas is None and bit is None:
            return []
        if bas is None or bit is None:
            return [_sonuc(kod, ad, "UYARI",
                           "Rapor başlangıç ve bitiş tarihlerinden biri eksik; reçetenin rapor "
                           "süresi içinde olduğu kontrol edilemedi.",
                           "Rapor başlangıç ve bitiş tarihlerini birlikte girin.")]
        if bit < bas:
            return [_sonuc(kod, ad, "KESINTI_RISKI",
                           f"Tarih hatası: rapor bitişi {bit.isoformat()}, başlangıçtan "
                           f"{bas.isoformat()} önce.",
                           "Rapor tarihlerini kontrol edin.")]
        if recete is None:
            return [_sonuc(kod, ad, "UYARI",
                           "Reçete tarihi girilmediği için reçetenin rapor süresi içinde olduğu "
                           "kontrol edilemedi.",
                           "'recete_tarihi' alanını doldurun.")]
        aralik = f"rapor süresi {bas.isoformat()} – {bit.isoformat()}"
        if bas <= recete <= bit:
            return [_sonuc(kod, ad, "UYGUN", f"Reçete tarihi {recete.isoformat()}, {aralik} içinde.")]
        return [_sonuc(kod, ad, "KESINTI_RISKI",
                       f"Reçete tarihi {recete.isoformat()}, {aralik} dışında.",
                       "Reçete tarihini kapsayan geçerli bir rapor isteyin.")]

    @staticmethod
    def _recete_gunluk_tableti(girdi: ReceteGirdi) -> Tuple[Optional[float], str]:
        """Reçetedeki günlük tablet: çevrilebilen doz şeması, yoksa gunluk_doz alanı."""
        if girdi.doz_semasi:
            cozulen = doz_semasindan_gunluk_tablet(girdi.doz_semasi.strip(), girdi.ilac_adi)
            if cozulen is not None:
                return cozulen, "doz şeması"
        if girdi.gunluk_doz is not None:
            return girdi.gunluk_doz, "günlük doz alanı"
        return None, ""

    def _kontrol_yasakli_icd(self, girdi: ReceteGirdi) -> List[SutKuralSonuc]:
        """ilac_kurallari.json'daki yasakli_icd_onekleri; liste boşsa kontrol üretilmez."""
        yasakli = (self.ilac_kurallari or {}).get("yasakli_icd_onekleri") or []
        if not yasakli:
            return []
        kod = _icd_normalize(girdi.icd_kodu)
        eslesen = [p for p in yasakli if kod.startswith(_icd_normalize(p))]
        if eslesen:
            return [_sonuc(
                "YASAKLI_ICD", "Yasaklı Tanı Kodu", "KESINTI_RISKI",
                f"{girdi.icd_kodu.strip().upper()} tanısı reçetede kullanılamayacak kodlar listesinde "
                f"({', '.join(eslesen)}; {ECZACI_BEYANI}).",
                "Reçeteyi hastalık tanısıyla yazdırın.",
            )]
        return [_sonuc("YASAKLI_ICD", "Yasaklı Tanı Kodu", "UYGUN",
                       f"{girdi.icd_kodu.strip().upper()} yasaklı tanı kodları listesinde değil.")]

    def _kontrol_ilac_bazli(
        self, girdi: ReceteGirdi, icd_kaydi: Optional[Tuple[str, str]],
        degerler: Optional[Dict[str, Optional[float]]] = None,
        istisna: Optional[dict] = None,
    ) -> Tuple[List[SutKuralSonuc], Optional[SutKuralSonuc], int]:
        """
        İlaç bazlı tanımdan ICD, branş, rapor, doz ve kutu kontrolleri.
        Döner: (gerçek bulgular, KONTROL_KAPSAMI uyarısı ya da None, yapılamayan kontrol sayısı).
        Tanım yoksa ya da alanları boşsa ayrı ayrı uyarı üretilmez: hepsi TEK bir
        KONTROL_KAPSAMI uyarısında toplanır. Tanımı dolu alanlar kendi bulgularını üretir.
        """
        if self.ilac_kurallari is None:
            return [], None, 0  # dosya yok: özellik devre dışı
        tanimlar = self.ilac_tanimi_bul(girdi.ilac_adi)
        ad = "İlaç Bazlı Tanım"
        tum_kontroller = len(_KONTROL_ALANLARI)
        if not tanimlar:
            return [], _sonuc(
                "KONTROL_KAPSAMI", _KAPSAM_ADI, "UYARI",
                "İlaç bazlı tanım yok: ICD, branş, rapor, doz ve kutu kontrolleri yapılamadı.",
                "İlacın tanı, branş, rapor, doz ve kutu kurallarını manuel kontrol edin.",
            ), tum_kontroller
        if len(tanimlar) > 1:
            return [], _sonuc(
                "KONTROL_KAPSAMI", _KAPSAM_ADI, "UYARI",
                "İlaç adı birden fazla ilaç bazlı tanımla eşleşti "
                f"({', '.join(t['ilac_kodu'] for t in tanimlar)}): ICD, branş, rapor, doz ve "
                "kutu kontrolleri yapılamadı.",
                "İlaç adını güç (mg) bilgisiyle birlikte tam yazın.",
            ), tum_kontroller

        t = tanimlar[0]
        kod = t["ilac_kodu"]
        sonuclar = [_sonuc("ILAC_BAZLI_TANIM", ad, "UYGUN",
                           f"İlaç bazlı tanım: {kod} ({t.get('not') or ECZACI_BEYANI}).")]
        eksik = [etiket for alan, etiket in _KONTROL_ALANLARI if t.get(alan) is None]

        # Maksimum günlük doz (tablet)
        k_ad = "İlaç Bazlı Maksimum Günlük Doz"
        en_fazla = t.get("max_gunluk_tablet")
        tablet, kaynak = self._recete_gunluk_tableti(girdi)
        if en_fazla is None:
            pass  # kontrol kapsamı uyarısında
        elif tablet is None:
            sonuclar.append(_sonuc("MAX_GUNLUK_DOZ", k_ad, "UYARI",
                                   "Reçetedeki günlük tablet sayısı belirlenemediği için "
                                   f"{kod} doz sınırı kontrol edilemedi.",
                                   "Doz şemasını veya günlük dozu girin."))
        elif tablet > en_fazla + 1e-9:
            sonuclar.append(_sonuc("MAX_GUNLUK_DOZ", k_ad, "KESINTI_RISKI",
                                   f"Reçetede günde {tablet:g} tablet ({kaynak}); {kod} için en fazla "
                                   f"{en_fazla:g} ({ECZACI_BEYANI}).",
                                   "Günlük dozu sınır içinde olacak şekilde düzenletin."))
        else:
            sonuclar.append(_sonuc("MAX_GUNLUK_DOZ", k_ad, "UYGUN",
                                   f"Reçetede günde {tablet:g} tablet ({kaynak}); {kod} sınırı "
                                   f"{en_fazla:g} ({ECZACI_BEYANI})."))

        # Kutu adedi (eczacı beyanı, doğrulanmadı): adet belirtilmediyse en küçük kutu verilmeli
        k_ad = "Kutu Adedi"
        secenekler = t.get("kutu_secenekleri")
        if secenekler is not None:
            liste = ", ".join(map(str, secenekler))
            en_kucuk = min(secenekler)
            kutu, belirtildi = girdi.kutu_adedi, girdi.recete_adet_belirtildi
            if kutu is None:
                sonuclar.append(_sonuc("KUTU_ADEDI", k_ad, "UYARI",
                                       f"Kutu adedi girilmedi; {kod} için kutu seçenekleri: "
                                       f"{liste} ({ECZACI_BEYANI}).",
                                       "'kutu_adedi' alanını doldurun."))
            elif kutu not in secenekler:
                sonuclar.append(_sonuc("KUTU_ADEDI", k_ad, "KESINTI_RISKI",
                                       f"{kutu}'lik kutu {kod} için tanımlı değil; seçenekler: "
                                       f"{liste} ({ECZACI_BEYANI}).",
                                       "Reçetedeki kutu adedini kontrol edin."))
            elif belirtildi is False and kutu > en_kucuk:
                sonuclar.append(_sonuc("KUTU_ADEDI", k_ad, "KESINTI_RISKI",
                                       f"Reçetede adet belirtilmemiş ve {kutu}'lik kutu verilmiş; reçetede "
                                       f"adet belirtilmediğinde en küçük kutu ({en_kucuk}'lik) verilmeli "
                                       f"({ECZACI_BEYANI}).",
                                       f"{en_kucuk}'lik kutu verin ya da hekimden adet yazdırın."))
            elif belirtildi is None and kutu > en_kucuk:
                sonuclar.append(_sonuc("KUTU_ADEDI", k_ad, "UYARI",
                                       f"{kutu}'lik kutu seçenekler arasında, ancak reçetede adet belirtilip "
                                       f"belirtilmediği bilinmiyor; belirtilmediyse en küçük kutu "
                                       f"({en_kucuk}'lik) verilmeli ({ECZACI_BEYANI}).",
                                       "'recete_adet_belirtildi' alanını doldurun."))
            else:
                sonuclar.append(_sonuc("KUTU_ADEDI", k_ad, "UYGUN",
                                       f"{kutu}'lik kutu, {kod} kutu seçenekleri arasında "
                                       f"({liste}; {ECZACI_BEYANI})."))

        # İlaç-tanı uyumu
        k_ad = "İlaç Bazlı Tanı Uyumu"
        izinli_icd = t.get("izinli_icd_onekleri")
        if izinli_icd is None:
            pass  # kontrol kapsamı uyarısında
        elif icd_kaydi is not None:  # geçersiz kod zaten ICD_GECERLILIK'te kesinti
            icd = _icd_normalize(girdi.icd_kodu)
            if any(icd.startswith(_icd_normalize(p)) for p in izinli_icd):
                sonuclar.append(_sonuc("ILAC_ICD", k_ad, "UYGUN",
                                       f"{girdi.icd_kodu.strip().upper()} tanısı {kod} için uygun."))
            else:
                sonuclar.append(_sonuc("ILAC_ICD", k_ad, "KESINTI_RISKI",
                                       f"{girdi.icd_kodu.strip().upper()} tanısı {kod} için tanımlı değil "
                                       f"({ECZACI_BEYANI}).",
                                       f"İzinli tanı önekleri: {', '.join(izinli_icd)}"))

        # Hekim branşı
        k_ad = "İlaç Bazlı Branş Kısıtı"
        izinli_brans = t.get("izinli_branslar")
        if izinli_brans is None:
            pass  # kontrol kapsamı uyarısında
        elif istisna is not None and t.get("brans_veya_rapor"):
            # İstisna tanıda (ör. SGLT2 + I50) branş/rapor şartı istisna kartında (ILAC_ISTISNA_RAPOR);
            # grup tanıları için yazılmış branş listesi bu tanıya uygulanmaz.
            pass
        elif t.get("brans_veya_rapor"):
            sonuclar.append(self._brans_veya_rapor_karti(
                girdi, "ILAC_BRANS", k_ad, kod, izinli_brans, t.get("rapor_duzenleyen_branslari"), t["brans_atif"]))
        elif izinli_brans == TUM_HEKIMLER:
            sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYGUN",
                                   f"{kod}: bu ilaç tüm hekimlerce reçete edilebilir "
                                   "(SUT 4.2.38, doğrulanacak)."))
        elif t.get("izinli_branslar_kimin") == "rapor_duzenleyen":
            # Liste raporu düzenleyen uzmana aittir; hekim_brans reçeteyi yazan hekimdir. Reçeteyi
            # başka bir hekim yazabileceği için uyuşmazlık kesinti değil uyarıdır.
            on_ek = (f"{kod}: raporu düzenleyen uzman şu branşlardan olmalı (reçeteyi yazan hekim "
                     f"değil): {', '.join(izinli_brans)} ({t.get('not') or ECZACI_BEYANI})")
            duzenleyen = girdi.rapor_duzenleyen_brans
            if duzenleyen is not None:
                # Raporu düzenleyen branş girildiyse doğrudan o denetlenir (girilmediyse eski yol)
                if self._brans_yetkili_mi(duzenleyen, izinli_brans):
                    sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYGUN",
                                           f"{on_ek}. Raporu düzenleyen branş '{duzenleyen}' listede."))
                else:
                    sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYARI",
                                           f"{on_ek}. Raporu düzenleyen branş '{duzenleyen}' listede değil.",
                                           "Raporu düzenleyen uzmanın branşını rapordan kontrol edin."))
            elif self._brans_yetkili_mi(girdi.hekim_brans, izinli_brans):
                sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYGUN",
                                       f"{on_ek}. Girilen branş '{girdi.hekim_brans}' listede."))
            else:
                sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYARI",
                                       f"{on_ek}. Girilen branş '{girdi.hekim_brans}' listede değil; "
                                       "bu reçeteyi yazan hekimin branşıysa raporu düzenleyen uzmanı "
                                       "rapordan kontrol edin.",
                                       "Raporu düzenleyen uzmanın branşını rapordan kontrol edin."))
        elif self._brans_yetkili_mi(girdi.hekim_brans, izinli_brans):
            sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "UYGUN",
                                   f"'{girdi.hekim_brans}' branşı {kod} için yetkili."))
        else:
            sonuclar.append(_sonuc("ILAC_BRANS", k_ad, "KESINTI_RISKI",
                                   f"'{girdi.hekim_brans}' branşı {kod} için yetkili değil ({ECZACI_BEYANI}).",
                                   f"Yetkili branşlar: {', '.join(izinli_brans)}"))

        # Rapor gerekliliği
        k_ad = "İlaç Bazlı Rapor Gerekliliği"
        gerekli = t.get("rapor_gerekli")
        if gerekli is None:
            pass  # kontrol kapsamı uyarısında
        elif gerekli is False:
            sonuclar.append(_sonuc("ILAC_RAPOR", k_ad, "UYGUN", f"{kod} için rapor gerekmiyor ({ECZACI_BEYANI})."))
        elif girdi.rapor_var is None:
            sonuclar.append(_sonuc("ILAC_RAPOR", k_ad, "UYARI",
                                   f"{kod} için rapor gerekli ({ECZACI_BEYANI}); rapor durumu belirtilmedi.",
                                   "'rapor_var' alanını doldurun."))
        elif girdi.rapor_var:
            sonuclar.append(_sonuc("ILAC_RAPOR", k_ad, "UYGUN", f"{kod} için rapor gerekli ve rapor var."))
        else:
            sonuclar.append(_sonuc("ILAC_RAPOR", k_ad, "KESINTI_RISKI",
                                   f"{kod} için rapor gerekli ({ECZACI_BEYANI}); reçetede rapor yok.",
                                   "Hekimden ilaç kullanım raporu isteyin."))

        # Grup ICD istisnasıyla gelen tanıda rapor ve raporu düzenleyen branş
        if istisna is not None and t.get("istisna_rapor_gerekli"):
            sonuclar.append(self._kontrol_istisna_raporu(girdi, istisna))

        # KMY şartı ve KMY tarihi (yalnızca kmy_sarti tanımlı girişler, şu an ZODINASIL)
        if t.get("kmy_sarti") is not None:
            sonuclar.extend(_kontrol_kmy(girdi, t["kmy_sarti"], kod, degerler or {}))

        kapsam = None
        if eksik:
            kapsam = _sonuc(
                "KONTROL_KAPSAMI", _KAPSAM_ADI, "UYARI",
                f"{kod} için şu kontroller tanım eksikliğinden yapılamadı: {', '.join(eksik)}.",
                f"ilac_kurallari.json'da {kod} için eksik alanları doldurun.",
            )
        return sonuclar, kapsam, len(eksik)

    @staticmethod
    def _rapor_duzenleyen_karti(
        girdi: ReceteGirdi, kod: str, ad: str, on_ek: str, branslar: Optional[List[str]]
    ) -> SutKuralSonuc:
        """Rapor VAR iken raporu düzenleyen branş denetimi. Liste yoksa UYGUN; branş girilmemişse
        ya da listede değilse UYARI (rapor girdisi rapor_duzenleyen_brans)."""
        if not branslar:
            return _sonuc(kod, ad, "UYGUN", f"{on_ek}; rapor var.")
        liste = ", ".join(branslar)
        brans = girdi.rapor_duzenleyen_brans
        if brans is None:
            return _sonuc(kod, ad, "UYARI",
                          f"{on_ek}; rapor var, raporu düzenleyen branş girilmedi (şunlardan biri olmalı: "
                          f"{liste}).",
                          "Raporu düzenleyen uzmanın branşını rapordan kontrol edip girin.")
        if SutKuralMotoru._brans_yetkili_mi(brans, branslar):
            return _sonuc(kod, ad, "UYGUN", f"{on_ek}; rapor var, raporu düzenleyen branş '{brans}' listede.")
        return _sonuc(kod, ad, "UYARI",
                      f"{on_ek}; raporu düzenleyen branş '{brans}' listede değil (şunlardan biri olmalı: "
                      f"{liste}).",
                      "Raporu düzenleyen uzmanın branşını rapordan kontrol edin.")

    @staticmethod
    def _kontrol_istisna_raporu(girdi: ReceteGirdi, istisna: dict) -> SutKuralSonuc:
        """Grup ICD istisnasıyla gelen tanı: rapor yoksa KESİNTİ RİSKİ, bilinmiyorsa UYARI;
        rapor varsa raporu düzenleyen branş (istisna_rapor_branslari) denetlenir."""
        kod, ad = "ILAC_ISTISNA_RAPOR", "İstisna Tanı Raporu"
        on_ek = (f"{istisna['kod']}: {istisna['tani']} tanısı (istisna {istisna['onek']}) için rapor gerekli "
                 f"({istisna['atif']}; {ONAY_BEKLIYOR})")
        if girdi.rapor_var is None:
            return _sonuc(kod, ad, "UYARI", f"{on_ek}; rapor durumu belirtilmedi.", "'rapor_var' alanını doldurun.")
        if girdi.rapor_var is False:
            return _sonuc(kod, ad, "KESINTI_RISKI", f"{on_ek}; reçetede rapor yok.",
                          "Hekimden bu tanı için gerekli raporu isteyin.")
        branslar = istisna["tanim"].get("istisna_rapor_branslari")
        if isinstance(branslar, dict):
            branslar = branslar.get(istisna["onek"])
        return SutKuralMotoru._rapor_duzenleyen_karti(girdi, kod, ad, on_ek, branslar)

    @staticmethod
    def _kontrol_doz(girdi: ReceteGirdi) -> List[SutKuralSonuc]:
        """
        Doz şemasını günlük tablete çevirir (DOZ_SEMASI) ve rapordaki günlük dozla
        karşılaştırır (RAPOR_DOZ). Reçetedeki günlük tablet: çevrilen doz şeması, yoksa gunluk_doz.
        rapor_gunluk_doz düz sayıysa tablet/gün, değilse aynı doz şeması çevirisiyle okunur.
        """
        sonuclar: List[SutKuralSonuc] = []
        tablet: Optional[float] = None
        kaynak = ""

        if girdi.doz_semasi:
            sema = girdi.doz_semasi.strip()
            cozulen = doz_semasindan_gunluk_tablet(sema, girdi.ilac_adi)
            if cozulen is None:
                sonuclar.append(_sonuc(
                    "DOZ_SEMASI", "Doz Şeması", "UYARI",
                    f"Doz şeması '{sema}' günlük tablet sayısına çevrilemedi.",
                    "Şemayı 'günde kaç kez * kaç tablet' (örn. 3*1) ya da 'kaç kez * kaç mg' "
                    "(örn. 2*1000 mg; ilaç adında tek bir mg değeri olmalı) biçiminde girin; "
                    "dönem öneki kullanılabilir: 'haftada 1*1', 'ayda 1*1', '2 haftada 1x1', "
                    "'14 günde 1x40 mg'.",
                ))
            else:
                tablet, kaynak = cozulen, "doz şeması"
                donem = doz_donemi_notu(sema)
                if girdi.gunluk_doz is not None and abs(girdi.gunluk_doz - cozulen) > 1e-9:
                    sonuclar.append(_sonuc(
                        "DOZ_SEMASI", "Doz Şeması", "UYARI",
                        f"Doz şeması '{sema}' günde {cozulen:g} tablet ediyor, ancak günlük doz "
                        f"alanında {girdi.gunluk_doz:g} yazıyor.{donem} {DOZ_SEMASI_VARSAYIMI}",
                        "Doz şemasını ve günlük dozu birbiriyle tutarlı hale getirin.",
                    ))
                else:
                    sonuclar.append(_sonuc(
                        "DOZ_SEMASI", "Doz Şeması", "UYGUN",
                        f"Doz şeması '{sema}' = günde {cozulen:g} tablet.{donem} {DOZ_SEMASI_VARSAYIMI}",
                    ))

        if tablet is None and girdi.gunluk_doz is not None:
            tablet, kaynak = girdi.gunluk_doz, "günlük doz alanı"

        ham = girdi.rapor_gunluk_doz.strip() if girdi.rapor_gunluk_doz else None
        if ham:
            rapor_doz = gunluk_tablete_cevir(ham, girdi.ilac_adi)
            # Düz sayı değilse mesajda nasıl çevrildiği de gösterilir: "'2*1000 mg' = 2 tablet"
            rapor_metni = (f"{rapor_doz:g}" if rapor_doz is not None and _DUZ_SAYI.fullmatch(ham)
                           else f"'{ham}' = {rapor_doz:g}" if rapor_doz is not None else "")
            if rapor_doz is None:
                sonuclar.append(_sonuc(
                    "RAPOR_DOZ", "Rapordaki Doza Uygunluk", "UYARI",
                    f"Rapordaki günlük doz '{ham}' günlük tablet sayısına çevrilemedi; rapora "
                    "uygunluk kontrol edilemedi.",
                    "Rapor dozunu düz sayı (örn. 2), 'kaç kez * kaç tablet' (3*1) ya da "
                    "'kaç kez * kaç mg' (2*1000 mg) biçiminde girin; dönem öneki kullanılabilir "
                    "('haftada 1*1', '14 günde 1x40 mg').",
                ))
            elif tablet is None:
                sonuclar.append(_sonuc(
                    "RAPOR_DOZ", "Rapordaki Doza Uygunluk", "UYARI",
                    "Reçetedeki günlük tablet sayısı belirlenemediği için rapordaki doza "
                    "uygunluk kontrol edilemedi.",
                    "Doz şemasını veya günlük dozu girin.",
                ))
            elif tablet > rapor_doz + 1e-9:
                sonuclar.append(_sonuc(
                    "RAPOR_DOZ", "Rapordaki Doza Uygunluk", "KESINTI_RISKI",
                    f"Reçetede günde {tablet:g} tablet ({kaynak}), raporda en fazla "
                    f"{rapor_metni} tablet: rapora göre olmayan doz.{doz_donemi_notu(ham)}",
                    "Dozu rapora uygun hale getirin veya raporu güncelletin.",
                ))
            else:
                sonuclar.append(_sonuc(
                    "RAPOR_DOZ", "Rapordaki Doza Uygunluk", "UYGUN",
                    f"Reçetede günde {tablet:g} tablet ({kaynak}), rapordaki {rapor_metni} "
                    f"tablet sınırını aşmıyor.{doz_donemi_notu(ham)}",
                ))
        return sonuclar

    @staticmethod
    def _kontrol_rapor_gerekli(girdi: ReceteGirdi, grup: dict) -> List[SutKuralSonuc]:
        """Grup 'rapor_gerekli: true' ise rapor_var kontrol edilir (bilinmiyorsa UYARI)."""
        if not grup.get("rapor_gerekli"):
            return []
        kod, ad = "RAPOR_GEREKLI", "Rapor Gerekliliği"
        on_ek = f"{grup['group_name']} için rapor gerekli ({ECZACI_BEYANI})"
        if girdi.rapor_var is None:
            return [_sonuc(kod, ad, "UYARI", f"{on_ek}; rapor durumu belirtilmedi.",
                           "'rapor_var' alanını doldurun.")]
        if girdi.rapor_var is False:
            return [_sonuc(kod, ad, "KESINTI_RISKI", f"{on_ek}; reçetede rapor yok.",
                           "Hekimden ilaç kullanım raporu isteyin.")]
        return [_sonuc(kod, ad, "UYGUN", f"{on_ek}; rapor var.")]

    @staticmethod
    def _kontrol_ldl_esik(
        girdi: ReceteGirdi, grup: dict, degerler: Dict[str, Optional[float]]
    ) -> List[SutKuralSonuc]:
        """
        Statin LDL eşiği (eczacı beyanı + SUT 4.2.28, doğrulanacak). Eşikler sut_rules.json
        ldl_esikleri'nde. Yalnızca LDL rapor metninden okunduysa çalışır; LDL yoksa karar
        mevcut varlık kuralına (LAB_LDL) aittir.
        """
        esikler = grup.get("ldl_esikleri")
        ldl = degerler.get("LDL")
        if not esikler or ldl is None:
            return []
        risk, yuksek = girdi.risk_faktoru_sayisi, girdi.yuksek_risk_durumu
        yr_esik = esikler["yuksek_risk_ldl_buyuktur"]
        kod, ad = "LDL_ESIK", "LDL Eşik Kontrolü"

        risk_yolu = next((
            y for y in esikler["risk_yollari"]
            if ldl > y["ldl_buyuktur"]
            and (y["min_risk_faktoru"] == 0 or (risk is not None and risk >= y["min_risk_faktoru"]))
        ), None)

        if risk_yolu is not None:
            kosul = f"LDL > {risk_yolu['ldl_buyuktur']:g}"
            if risk_yolu["min_risk_faktoru"]:
                kosul += f" ve en az {risk_yolu['min_risk_faktoru']} ek risk faktörü ({risk})"
            return [
                _sonuc(kod, ad, "UYGUN",
                       f"LDL = {ldl:g}; ({risk_yolu['yol']}) yolu sağlanıyor: {kosul} ({SUT_4228_NOTU})."),
                *_ldl_olcum_araligi(girdi, esikler),  # yalnızca (a)(b)(c) yolunda
            ]
        if yuksek is True and ldl > yr_esik:
            return [_sonuc(kod, ad, "UYGUN",
                           f"LDL = {ldl:g}; yüksek riskli durum var ve LDL > {yr_esik:g} "
                           f"({SUT_4228_NOTU}).")]
        if ldl <= yr_esik:
            return [_sonuc(kod, ad, "KESINTI_RISKI",
                           f"LDL = {ldl:g}; {yr_esik:g} ve altında, hiçbir eşik koşulu sağlanmıyor "
                           f"({SUT_4228_NOTU}).",
                           "Statin raporunun LDL eşiğini hekimle görüşün.")]
        # Eksik bilgi yalnızca sonucu değiştirebilecekse UYARI: yüksek riskli durum bilinmiyorsa
        # (LDL > yüksek risk eşiği) her zaman; risk faktörü sayısı bilinmiyorsa ancak LDL bir risk
        # yolunun eşiğini aşıyorsa (örn. LDL 100'de hiçbir risk sayısı uygunluk sağlamaz).
        eksik = []
        if risk is None and any(ldl > y["ldl_buyuktur"] for y in esikler["risk_yollari"]):
            eksik.append("ek risk faktörü sayısı")
        if yuksek is None:
            eksik.append("yüksek riskli durum")
        if not eksik:
            risk_metni = "ek risk faktörü sayısı bilinmiyor" if risk is None else f"{risk} ek risk faktörü"
            return [_sonuc(kod, ad, "KESINTI_RISKI",
                           f"LDL = {ldl:g}; {risk_metni}, yüksek riskli durum yok: "
                           f"eşik koşulu sağlanmıyor ({SUT_4228_NOTU}).",
                           "Statin raporunun LDL eşiğini hekimle görüşün.")]
        return [_sonuc(kod, ad, "UYARI",
                       f"LDL = {ldl:g}; risk faktörü bilgisi eksik ({', '.join(eksik)}), eşik kontrolü "
                       f"tamamlanamadı ({SUT_4228_NOTU}).",
                       "Ek risk faktörü sayısını ve yüksek riskli durumu girin.")]

    @staticmethod
    def _kontrol_lab(
        girdi: ReceteGirdi, grup: dict, degerler: Dict[str, Optional[float]]
    ) -> List[SutKuralSonuc]:
        sonuclar: List[SutKuralSonuc] = []
        # Tahlil geçerliliğinin referans tarihi: rapor başlangıç tarihi, yoksa reçete tarihi,
        # o da yoksa bugün (SUT'ta tahlil geçerliliği genelde rapor tarihine göre aranır).
        if girdi.rapor_baslangic_tarihi:
            referans, referans_adi = girdi.rapor_baslangic_tarihi, "rapor başlangıç tarihi"
        elif girdi.recete_tarihi:
            referans, referans_adi = girdi.recete_tarihi, "reçete tarihi"
        else:
            referans, referans_adi = date.today(), "bugün"

        for test in grup.get("required_lab_tests", []):
            if not test.get("aktif", True):
                continue  # pasif test (eczacı beyanı): kart da kapsam notu da üretilmez
            ad = test["test_name"]
            esik = test.get("min_value")  # None: eşik yok, yalnızca varlık kontrolü
            gecerlilik_gun = test.get("validity_days")
            gecerlilik_ay = test.get("validity_months")
            deger = degerler.get(ad)
            kural_adi = f"{ad} Eşik Kontrolü" if esik is not None else f"{ad} Varlık Kontrolü"
            kod = f"LAB_{ad.upper()}"

            if deger is None:
                if not test.get("deger_zorunlu", True):
                    # Değer şart değil (örn. HbA1c, SUT 4.2.38): yokluğu bulgu değildir;
                    # kart da kontrol kapsamı notu da üretilmez.
                    continue
                if esik is not None:
                    sonuclar.append(_sonuc(
                        kod, kural_adi, "UYARI",
                        f"Rapor metninde {ad} değeri bulunamadı.",
                        f"Güncel {ad} (>= {esik}) sonucunu rapora ekletin.",
                    ))
                elif girdi.rapor_metni and girdi.rapor_metni.strip():
                    sonuclar.append(_sonuc(
                        kod, kural_adi, "KESINTI_RISKI",
                        f"Raporda {ad} değeri yok; {ad} içermeyen rapor kesinti nedenidir "
                        f"({ECZACI_BEYANI}).",
                        f"Hekimden {ad} değerini rapora ekletin.",
                    ))
                else:
                    sonuclar.append(_sonuc(
                        kod, kural_adi, "UYARI",
                        f"Rapor metni girilmediği için raporda {ad} değeri olup olmadığı "
                        "kontrol edilemedi.",
                        "Rapor metnini girin.",
                    ))
                continue

            if esik is None:
                sonuclar.append(_sonuc(
                    kod, kural_adi, "UYGUN",
                    f"{ad} = {deger:g} raporda var (eşik uygulanmıyor, yalnızca varlık kontrolü).",
                ))
            elif deger >= esik:
                sonuclar.append(_sonuc(
                    kod, kural_adi, "UYGUN",
                    f"{ad} = {deger:g} (eşik >= {esik}) koşulu sağlanıyor.",
                ))
            else:
                # Eşik ihlalinin sonucu JSON'dan: ihlal_durumu (varsayılan KESINTI_RISKI).
                ihlal = test.get("ihlal_durumu", "KESINTI_RISKI")
                not_ = " Bu eşik SUT metninde doğrulanmadı." if ihlal == "UYARI" else ""
                sonuclar.append(_sonuc(
                    kod, kural_adi, ihlal,
                    f"{ad} = {deger:g}, eşik değer ({esik}) altında.{not_}",
                    "Hekimle görüşüp güncel laboratuvar sonucunu doğrulayın.",
                ))

            # Tahlil geçerlilik süresi: validity_days varsa gün, yoksa validity_months (takvim ayı)
            if gecerlilik_gun is not None or gecerlilik_ay is not None:
                gecerlilik_adi = f"{ad} Tahlil Geçerlilik Süresi"
                sure = f"{gecerlilik_gun} gün" if gecerlilik_gun is not None else f"{gecerlilik_ay} ay"
                if girdi.tahlil_tarihi is None:
                    sonuclar.append(_sonuc(
                        f"{kod}_GECERLILIK", gecerlilik_adi, "UYARI",
                        f"Tahlil tarihi girilmediği için {ad} sonucunun "
                        f"{sure} geçerliliği doğrulanamadı.",
                        "'tahlil_tarihi' alanını doldurun.",
                    ))
                else:
                    if gecerlilik_gun is not None:
                        son_gun = girdi.tahlil_tarihi + timedelta(days=gecerlilik_gun)
                    else:
                        son_gun = _ay_ekle(girdi.tahlil_tarihi, gecerlilik_ay)
                    tarih_bilgisi = (
                        f"Tahlil tarihi {girdi.tahlil_tarihi.isoformat()}, "
                        f"geçerlilik süresi {sure}. "
                        f"Tahlil geçerlilik sonu: {son_gun.isoformat()} "
                        f"(referans: {referans_adi} {referans.isoformat()})"
                    )
                    if referans <= son_gun:
                        sonuclar.append(_sonuc(
                            f"{kod}_GECERLILIK", gecerlilik_adi, "UYGUN",
                            f"{tarih_bilgisi}.",
                        ))
                    else:
                        # Süre doğrulanmadığı için aşım kesinti değil uyarı
                        sonuclar.append(_sonuc(
                            f"{kod}_GECERLILIK", gecerlilik_adi, "UYARI",
                            f"{tarih_bilgisi}; süre dolmuş. SUT'ta tahlil geçerliliği genelde "
                            "rapor tarihine göre aranır; bu süre doğrulanmadı.",
                            "Güncel tarihli tahlil sonucu isteyin.",
                        ))
        return sonuclar

    @staticmethod
    def _kontrol_klinik_uyarilar(
        grup: dict, degerler: Dict[str, Optional[float]]
    ) -> List[SutKuralSonuc]:
        """
        SUT kuralı olmayan, hasta güvenliğine yönelik klinik uyarılar.
        Aynı test için aynı yönde birden fazla eşik tetiklenirse yalnızca en ağırı
        döner (örn. GFR 25 -> "<30" ve "<45" yerine sadece "<30"); JSON sırası önemsizdir.
        """
        tetiklenen: Dict[Tuple[str, str], dict] = {}
        for uyari in grup.get("clinical_warnings", []):
            ad = uyari["test_name"]
            karsilastir = _OPERATORLER.get(uyari["operator"])
            deger = degerler.get(ad)
            if karsilastir is None or deger is None:
                continue
            if karsilastir(deger, uyari["value"]):
                anahtar = (ad, _YON[uyari["operator"]])
                mevcut = tetiklenen.get(anahtar)
                if mevcut is None or _uyari_agirligi(uyari) < _uyari_agirligi(mevcut):
                    tetiklenen[anahtar] = uyari

        return [
            _sonuc(
                f"KLINIK_{ad.upper()}", f"Klinik Uyarı ({ad})", "UYARI",
                f"{ad} = {degerler[ad]:g}. {uyari['message']}",
                "Eczacı/hekim değerlendirmesi önerilir.",
            )
            for (ad, _), uyari in tetiklenen.items()
        ]

    def _kontrol_onceki_ilac(self, girdi: ReceteGirdi, grup: dict) -> List[SutKuralSonuc]:
        if not grup.get("previous_medication_required"):
            return []

        onceki_grup = grup.get("previous_medication_group")
        gereken_gun = grup.get("previous_medication_days", 0)
        grup_adi = self.gruplar.get(onceki_grup, {}).get("group_name", str(onceki_grup))

        if not girdi.gecmis_ilaclar:
            return [_sonuc(
                "ONCEKI_ILAC", "Önceki İlaç Kullanım Şartı", "UYARI",
                f"Bu ilaç için daha önce {grup_adi} grubundan en az {gereken_gun} gün "
                "ilaç kullanımı gerekir; geçmiş ilaç bilgisi girilmedi.",
                "'gecmis_ilaclar' alanını doldurun.",
            )]

        toplam = sum(
            g.kullanim_gun
            for g in girdi.gecmis_ilaclar
            if self.ilac_grubu_bul(g.ilac_adi) == onceki_grup
        )
        if toplam >= gereken_gun:
            return [_sonuc(
                "ONCEKI_ILAC", "Önceki İlaç Kullanım Şartı", "UYGUN",
                f"{grup_adi} grubunda {toplam} gün kullanım var (gereken {gereken_gun}).",
            )]
        return [_sonuc(
            "ONCEKI_ILAC", "Önceki İlaç Kullanım Şartı", "KESINTI_RISKI",
            f"{grup_adi} grubunda {toplam} gün kullanım var; en az {gereken_gun} gün gerekir.",
            "Önceki ilaç kullanım kayıtlarını kontrol edin.",
        )]

    # ------------------------------------------------------------ Yanıt kurma
    @staticmethod
    def _yanit_olustur(
        grup_kodu: Optional[str],
        degerler: Dict[str, Optional[float]],
        sonuclar: List[SutKuralSonuc],
        eksik_kontrol: int = 0,
    ) -> AnalizYaniti:
        kesinti = [s for s in sonuclar if s.durum == "KESINTI_RISKI"]
        uyari = [s for s in sonuclar if s.durum == "UYARI"]

        if kesinti:
            genel, risk = "KESINTI_RISKI", "YUKSEK"
            ozet = f"{len(kesinti)} kuralda SGK kesinti riski tespit edildi."
        elif uyari:
            genel, risk = "UYARI", "ORTA"
            ozet = f"Kesinti riski yok ancak {len(uyari)} uyarı var; manuel kontrol önerilir."
        else:
            genel, risk = "UYGUN", "DUSUK"
            ozet = "Reçete denetlenen tüm SUT kurallarına uygun."
        calisan = len([s for s in sonuclar if s.kural_kodu != "KONTROL_KAPSAMI"])
        ozet += (f" {calisan} kontrol çalıştırıldı, {eksik_kontrol} kontrol tanım "
                 "eksikliğinden yapılamadı.")

        return AnalizYaniti(
            genel_durum=genel,
            risk_seviyesi=risk,
            ilac_grubu=grup_kodu,
            cikarilan_klinik_degerler=degerler,
            kural_sonuclari=sonuclar,
            ozet=ozet,
        )
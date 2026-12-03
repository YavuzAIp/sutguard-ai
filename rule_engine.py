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
from schemas import AnalizYaniti, GecmisIlac, ReceteGirdi, SutKuralSonuc


class GecmisKaynagiHatasi(Exception):
    """Hasta ilaç geçmişi kaynağına (örn. veritabanı) erişilemedi."""


# hasta_kodu -> ilaç geçmişi; hasta yoksa None, erişim hatasında GecmisKaynagiHatasi.
GecmisKaynagi = Callable[[str], Optional[List[GecmisIlac]]]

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
_GUN_ADLARI = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
_GUN_SAYIMLARI = {"ertesi_gun": False, "ayni_gun": True}  # değer: reçete günü sayılır mı?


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
_DOZ_SEMASI = re.compile(r"\s*(\d+)\s*[*xX×]\s*(\d+(?:[.,]\d+)?)\s*(mg)?\s*", re.IGNORECASE)
_ILAC_MG = re.compile(r"(\d+(?:[.,]\d+)?)\s*mg\b", re.IGNORECASE)
DOZ_SEMASI_VARSAYIMI = (
    "Varsayım: 'A*B' = günde A kez B tablet; 'A*B mg' = günde A kez B mg, tablet gücü ilaç "
    "adındaki mg değeri."
)


def _sayi(metin: str) -> float:
    return float(metin.replace(",", "."))


def doz_semasindan_gunluk_tablet(sema: Optional[str], ilac_adi: Optional[str]) -> Optional[float]:
    """
    Doz şemasını günlük tablet sayısına çevirir (varsayım DOZ_SEMASI_VARSAYIMI'nda):
      '3*1', '3x1', '3 x 1'  -> 3 kez x 1 tablet = 3
      '2*1000 mg' + 'Metformin 1000 mg' -> 2 kez x 1000 mg / 1000 mg = 2 tablet
    Çevrilemezse None: biçim dışı, sıfır değer, ilaç adında mg yok ya da birden fazla farklı mg var.
    """
    m = _DOZ_SEMASI.fullmatch(sema or "")
    if not m:
        return None
    kez, miktar = int(m.group(1)), _sayi(m.group(2))
    if kez <= 0 or miktar <= 0:
        return None
    if not m.group(3):
        return kez * miktar
    guclar = {_sayi(x) for x in _ILAC_MG.findall(ilac_adi or "")}
    if len(guclar) != 1:
        return None
    guc = guclar.pop()
    return kez * miktar / guc if guc > 0 else None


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
    ):
        self.csv_yolu = Path(csv_yolu)
        self.kural_yolu = Path(kural_yolu)
        # Varsayılan: kural dosyasının yanındaki resmi_tatiller.json (yoksa tatil listesi tanımsız)
        self.tatil_yolu = Path(tatil_yolu) if tatil_yolu else self.kural_yolu.parent / "resmi_tatiller.json"
        self.tatiller: frozenset = self._tatilleri_yukle()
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
            return json.load(f)

    def _tatilleri_yukle(self) -> frozenset:
        """resmi_tatiller.json: "YYYY-AA-GG" dizgilerinden oluşan liste. Dosya yoksa boş küme."""
        if not self.tatil_yolu.exists():
            return frozenset()
        with open(self.tatil_yolu, "r", encoding="utf-8-sig") as f:
            veri = json.load(f)
        if not isinstance(veri, list):
            raise ValueError(f"{self.tatil_yolu.name} bir tarih listesi olmalı (örn. [\"2026-10-29\"]).")
        return frozenset(date.fromisoformat(str(t)) for t in veri)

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
        self, girdi: ReceteGirdi, gecmis_kaynagi: Optional[GecmisKaynagi] = None
    ) -> AnalizYaniti:
        """
        gecmis_kaynagi verilirse ve istekte hasta_kodu varsa, gecmis_ilaclar bu kaynaktan
        doldurulur (istekte elle gelen gecmis_ilaclar her zaman önceliklidir).
        """
        girdi, hasta_sonucu = self._hasta_gecmisini_uygula(girdi, gecmis_kaynagi)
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

        if hasta_sonucu is not None:
            sonuclar.append(hasta_sonucu)

        # Reçete düzeyindeki kurallar: ilaç grubundan bağımsız, her reçeteye uygulanır.
        sonuclar.append(self._kontrol_recete_gecerlilik(girdi))
        sonuclar.extend(self._kontrol_rapor_suresi(girdi))
        sonuclar.extend(self._kontrol_doz(girdi))

        if grup_kodu is None:
            sonuclar.append(_sonuc(
                "ILAC_TANIMSIZ", "İlaç Grubu Tespiti", "UYARI",
                "İlaç, SUT kural setindeki gruplardan hiçbiriyle eşleşmedi.",
                "İlacın SUT ek listesindeki kurallarını manuel kontrol edin.",
            ))
            return self._yanit_olustur(None, degerler, sonuclar)

        grup = self.gruplar[grup_kodu]

        if icd_kaydi is not None:
            sonuclar.append(self._kontrol_ilac_tani(girdi, grup))
        sonuclar.extend(self._kontrol_brans(girdi, grup))
        # Not: grup düzeyindeki max_daily_dose / max_prescription_days kontrolleri devre dışı
        # (eczacıya göre doz ilacın gücüne göre değişiyor, reçete süresi ise iş günüyle sınırlı).
        # JSON alanları yerinde duruyor ama okunmuyor.
        sonuclar.extend(self._kontrol_rapor_gerekli(girdi, grup))
        sonuclar.extend(self._kontrol_lab(girdi, grup, degerler))
        sonuclar.extend(self._kontrol_klinik_uyarilar(grup, degerler))
        sonuclar.extend(self._kontrol_onceki_ilac(girdi, grup))

        return self._yanit_olustur(grup_kodu, degerler, sonuclar)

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
    @staticmethod
    def _kontrol_ilac_tani(girdi: ReceteGirdi, grup: dict) -> SutKuralSonuc:
        kod = _icd_normalize(girdi.icd_kodu)
        izinli = grup.get("allowed_icd_prefixes", [])
        if not izinli or any(kod.startswith(_icd_normalize(p)) for p in izinli):
            return _sonuc(
                "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "UYGUN",
                f"{grup['group_name']} için {girdi.icd_kodu.strip().upper()} tanısı uygundur.",
            )
        return _sonuc(
            "ILAC_TANI_UYUMU", "İlaç-Tanı Uyumu", "KESINTI_RISKI",
            f"{grup['group_name']} için {girdi.icd_kodu.strip().upper()} tanısı SUT'a uygun değil.",
            f"Tanı şu gruplardan biri olmalı: {', '.join(izinli)}",
        )

    @staticmethod
    def _kontrol_brans(girdi: ReceteGirdi, grup: dict) -> List[SutKuralSonuc]:
        izinli_ham = grup.get("required_doctor_specialties", [])
        if not izinli_ham:
            return []
        brans = _normalize(girdi.hekim_brans)
        izinli = [_normalize(b) for b in izinli_ham]
        if any(brans == b or b in brans for b in izinli):
            return [_sonuc(
                "HEKIM_BRANS", "Hekim Branş Kısıtı", "UYGUN",
                f"'{girdi.hekim_brans}' branşı bu ilaç için yetkili.",
            )]
        return [_sonuc(
            "HEKIM_BRANS", "Hekim Branş Kısıtı", "KESINTI_RISKI",
            f"'{girdi.hekim_brans}' branşı bu ilacı yazmaya yetkili değil.",
            f"Yetkili branşlar: {', '.join(izinli_ham)}",
        )]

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
        sayim = self.kural_seti.get("gun_sayimi_baslangici")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1 or sayim not in _GUN_SAYIMLARI:
            return _sonuc(
                kod, ad, "UYARI",
                "Reçete geçerlilik süresi sut_rules.json'da tanımlı değil veya geçersiz "
                "('recete_gecerlilik_is_gunu', 'gun_sayimi_baslangici').",
                "Kural dosyasını kontrol edin.",
            )

        ayni_gun = _GUN_SAYIMLARI[sayim]
        son = is_gunu_ekle(recete, n, self.tatiller, ayni_gun)
        notlar = (
            f"Süre {n} iş günü ({ECZACI_BEYANI}); sayım "
            f"{'reçete gününden' if ayni_gun else 'reçeteden sonraki günden'} başlar."
        )
        if not self.tatiller:
            notlar += " Resmi tatil listesi tanımlı değil, yalnızca hafta sonu hariç tutuldu."
        bilgi = (
            f"Reçete {_tarih_yaz(recete)}, teslim {_tarih_yaz(teslim)}; "
            f"son geçerli teslim günü {_tarih_yaz(son)}. {notlar}"
        )
        if teslim <= son:
            return _sonuc(kod, ad, "UYGUN", bilgi)
        return _sonuc(kod, ad, "KESINTI_RISKI", f"Reçetenin süresi dolmuş. {bilgi}",
                      "Hekimden yeni reçete isteyin.")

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
                    "(örn. 2*1000 mg; ilaç adında tek bir mg değeri olmalı) biçiminde girin.",
                ))
            else:
                tablet, kaynak = cozulen, "doz şeması"
                if girdi.gunluk_doz is not None and abs(girdi.gunluk_doz - cozulen) > 1e-9:
                    sonuclar.append(_sonuc(
                        "DOZ_SEMASI", "Doz Şeması", "UYARI",
                        f"Doz şeması '{sema}' günde {cozulen:g} tablet ediyor, ancak günlük doz "
                        f"alanında {girdi.gunluk_doz:g} yazıyor. {DOZ_SEMASI_VARSAYIMI}",
                        "Doz şemasını ve günlük dozu birbiriyle tutarlı hale getirin.",
                    ))
                else:
                    sonuclar.append(_sonuc(
                        "DOZ_SEMASI", "Doz Şeması", "UYGUN",
                        f"Doz şeması '{sema}' = günde {cozulen:g} tablet. {DOZ_SEMASI_VARSAYIMI}",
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
                    "'kaç kez * kaç mg' (2*1000 mg) biçiminde girin.",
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
                    f"{rapor_metni} tablet: rapora göre olmayan doz.",
                    "Dozu rapora uygun hale getirin veya raporu güncelletin.",
                ))
            else:
                sonuclar.append(_sonuc(
                    "RAPOR_DOZ", "Rapordaki Doza Uygunluk", "UYGUN",
                    f"Reçetede günde {tablet:g} tablet ({kaynak}), rapordaki {rapor_metni} "
                    "tablet sınırını aşmıyor.",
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
    def _kontrol_lab(
        girdi: ReceteGirdi, grup: dict, degerler: Dict[str, Optional[float]]
    ) -> List[SutKuralSonuc]:
        sonuclar: List[SutKuralSonuc] = []
        # Tahlil geçerliliğinin referans tarihi: reçete tarihi, yoksa bugün.
        referans = girdi.recete_tarihi or date.today()
        referans_adi = "reçete tarihi" if girdi.recete_tarihi else "bugün"

        for test in grup.get("required_lab_tests", []):
            ad = test["test_name"]
            esik = test.get("min_value")  # None: eşik yok, yalnızca varlık kontrolü
            gecerlilik_gun = test.get("validity_days")
            gecerlilik_ay = test.get("validity_months")
            deger = degerler.get(ad)
            kural_adi = f"{ad} Eşik Kontrolü" if esik is not None else f"{ad} Varlık Kontrolü"
            kod = f"LAB_{ad.upper()}"

            if deger is None:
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
                sonuclar.append(_sonuc(
                    kod, kural_adi, "KESINTI_RISKI",
                    f"{ad} = {deger:g}, eşik değer ({esik}) altında.",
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
                        sonuclar.append(_sonuc(
                            f"{kod}_GECERLILIK", gecerlilik_adi, "KESINTI_RISKI",
                            f"{tarih_bilgisi}; süre dolmuş.",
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

        return AnalizYaniti(
            genel_durum=genel,
            risk_seviyesi=risk,
            ilac_grubu=grup_kodu,
            cikarilan_klinik_degerler=degerler,
            kural_sonuclari=sonuclar,
            ozet=ozet,
        )
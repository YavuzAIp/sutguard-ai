"""
EK-4/A ürünlerine marka adından etkin madde türetir: çapa marka + eşdeğer grup yayılımı.

Kullanım:
    python etken_madde_turet.py [--kuru-calistir]

- Bağlantı adresi yalnızca DATABASE_URL'den okunur; ekrana/loga yazılmaz.
- Tahmin YOK; yalnızca iki kaynak:
  (1) çapa: ilaç adı etken_madde_capalari.json'daki bir marka önekiyle başlıyorsa (kelime sınırında,
      en uzun önek kazanır: "GALVUS MET" > "GALVUS") -> kaynak "capa".
  (2) grup: bir eşdeğer gruptaki çapalı ürünlerin hepsi AYNI etkin maddeyi veriyorsa gruptaki
      çapasız ürünlere yayılır -> kaynak "grup". Çapalar farklıysa grup ÇATIŞMA: o grubun hiçbir
      ürününe (çapalılar dahil) yazılmaz. Eşdeğer grup hücresinde birden fazla kod olabilir
      ("E954A/ E954C"): ürün hepsine ait sayılır.
- Yazılan her satır etken_madde_onay="bekliyor". "onayli" satırlara dokunulmaz.
- Bu betiğin önceki çalıştırmasından kalan (onaylanmamış) ama artık türemeyen değerler NULL'a döner;
  böylece betik tekrar çalıştırıldığında aynı sonucu verir.
- --kuru-calistir: veritabanına YAZMAZ (şema göçü de yapılmaz); rapor yine üretilir.
- Rapor: konsolda yalnızca sayılar/grup kodları/çapa önekleri; ilaç adı örnekleri yalnızca
  veri/etken_madde_raporu.csv'de (veri/ git'e girmez).
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, inspect, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from db import Ek4aIlac, ek4a_sutunlarini_guncelle, veritabani_motoru
from ek4a import ad_normalize

PROJE = Path(__file__).resolve().parent
CAPA_YOLU = PROJE / "etken_madde_capalari.json"
RAPOR_YOLU = PROJE / "veri" / "etken_madde_raporu.csv"
ORNEK_SAYISI = 5
_CAPA_ALANLARI = frozenset({"marka_oneki", "etken_madde", "atif"})
_ETKEN = re.compile(r"[a-z]+(?: [a-z]+)*")
_MG = re.compile(r"(\d+(?:[.,]\d+)?)\s*mg\b")


# ------------------------------------------------------------------ Çapa listesi
def capalari_yukle(yol: Path = CAPA_YOLU) -> List[dict]:
    """Çapa listesini okur ve doğrular; her kayda normalize önek ('onek') eklenir."""
    with open(yol, "r", encoding="utf-8-sig") as f:
        veri = json.load(f)
    if not isinstance(veri, list) or not veri:
        raise ValueError(f"{yol.name}: boş olmayan liste olmalı.")
    capalar, gorulen = [], set()
    for i, k in enumerate(veri):
        yer = f"{yol.name} [{i}]"
        if not isinstance(k, dict):
            raise ValueError(f"{yer}: nesne olmalı.")
        if set(k) != _CAPA_ALANLARI:
            raise ValueError(f"{yer}: alanlar tam olarak {sorted(_CAPA_ALANLARI)} olmalı.")
        onek = ad_normalize(k["marka_oneki"]) if isinstance(k["marka_oneki"], str) else ""
        if not onek:
            raise ValueError(f"{yer}: 'marka_oneki' boş olamaz.")
        etken = k["etken_madde"]
        if (not isinstance(etken, list) or not etken or len(set(etken)) != len(etken)
                or not all(isinstance(e, str) and _ETKEN.fullmatch(e) for e in etken)):
            raise ValueError(f"{yer}: 'etken_madde' küçük harf ASCII, tekrarsız, boş olmayan liste olmalı.")
        if not isinstance(k["atif"], str) or not k["atif"].strip():
            raise ValueError(f"{yer}: 'atif' gerekli.")
        if onek in gorulen:
            raise ValueError(f"{yer}: '{k['marka_oneki']}' öneki tekrar ediyor.")
        gorulen.add(onek)
        capalar.append({**k, "onek": onek})
    return capalar


def capa_bul(ilac_adi: Optional[str], capalar: Sequence[dict]) -> Optional[dict]:
    """Ad normalize edilir; önek adın başında ve kelime sınırında olmalı; en uzun önek kazanır."""
    ad = ad_normalize(ilac_adi)
    en_iyi = None
    for c in capalar:
        o = c["onek"]
        if ad.startswith(o) and (len(ad) == len(o) or not ad[len(o)].isalnum()):
            if en_iyi is None or len(o) > len(en_iyi["onek"]):
                en_iyi = c
    return en_iyi


def grup_kodlari(esdeger_grup: Optional[str]) -> List[str]:
    """'E954A/ E954C' -> ['E954A', 'E954C']; boş hücre -> []."""
    kodlar: List[str] = []
    for parca in (esdeger_grup or "").split("/"):
        p = parca.strip()
        if p and p not in kodlar:
            kodlar.append(p)
    return kodlar


def mg_degerleri(ilac_adi: Optional[str]) -> frozenset:
    return frozenset(float(x.replace(",", ".")) for x in _MG.findall(ad_normalize(ilac_adi)))


def _anahtar(etken: Sequence[str]) -> Tuple[str, ...]:
    """Etkin madde kümesinin sıradan bağımsız karşılaştırma anahtarı."""
    return tuple(sorted(etken))


# ------------------------------------------------------------------ Türetme
@dataclass
class Urun:
    barkod: str
    ilac_adi: str
    esdeger_grup: Optional[str] = None
    etken_madde: Optional[List[str]] = None
    etken_madde_kaynagi: Optional[str] = None
    etken_madde_onay: Optional[str] = None


@dataclass
class Turetim:
    yazilacak: Dict[str, Tuple[Optional[List[str]], Optional[str], Optional[str]]] = field(default_factory=dict)
    capa_eslesen: int = 0
    gruptan_tureyen: int = 0
    bos_kalan: int = 0
    onayli_atlanan: int = 0
    catisan_gruplar: Dict[str, List[Tuple[str, ...]]] = field(default_factory=dict)
    urun_catismalari: List[Tuple[str, str, List[Tuple[str, ...]]]] = field(default_factory=list)
    listede_olmayan_capalar: List[str] = field(default_factory=list)
    capa_yayilimi: Dict[str, List[str]] = field(default_factory=dict)  # marka_oneki -> barkodlar
    mg_uyusmazliklari: List[Tuple[str, str, str, List[float], List[float]]] = field(default_factory=list)
    degisen: int = 0


def turet(urunler: Sequence[Urun], capalar: Sequence[dict]) -> Turetim:
    sonuc = Turetim()
    adlar = {u.barkod: u.ilac_adi for u in urunler}
    capa_esl = {u.barkod: c for u in urunler if (c := capa_bul(u.ilac_adi, capalar))}
    gruplar = {u.barkod: grup_kodlari(u.esdeger_grup) for u in urunler}

    # Grup başına çapalı ürünler; çapalar farklı etkin madde veriyorsa grup çatışmadır
    grup_capalilari: Dict[str, List[str]] = defaultdict(list)
    for barkod, c in capa_esl.items():
        for g in gruplar[barkod]:
            grup_capalilari[g].append(barkod)
    grup_degeri: Dict[str, List[str]] = {}
    for g, barkodlar in sorted(grup_capalilari.items()):
        anahtarlar = sorted({_anahtar(capa_esl[b]["etken_madde"]) for b in barkodlar})
        if len(anahtarlar) > 1:
            sonuc.catisan_gruplar[g] = anahtarlar
        else:
            grup_degeri[g] = list(capa_esl[min(barkodlar)]["etken_madde"])

    yayilim: Dict[str, set] = defaultdict(set)
    for u in urunler:
        if u.etken_madde_onay == "onayli":
            sonuc.onayli_atlanan += 1
            continue
        yeni: Tuple[Optional[List[str]], Optional[str], Optional[str]] = (None, None, None)
        if any(g in sonuc.catisan_gruplar for g in gruplar[u.barkod]):
            pass  # çatışan gruptaki hiçbir ürüne yazılmaz
        elif u.barkod in capa_esl:
            c = capa_esl[u.barkod]
            yeni = (list(c["etken_madde"]), "capa", "bekliyor")
            yayilim[c["marka_oneki"]].add(u.barkod)
            sonuc.capa_eslesen += 1
        else:
            adaylar = {g: grup_degeri[g] for g in gruplar[u.barkod] if g in grup_degeri}
            farkli = sorted({_anahtar(v) for v in adaylar.values()})
            if len(farkli) > 1:
                sonuc.urun_catismalari.append((u.barkod, u.ilac_adi, farkli))
            elif adaylar:
                g0 = sorted(adaylar)[0]
                yeni = (adaylar[g0], "grup", "bekliyor")
                sonuc.gruptan_tureyen += 1
                capa_mg = set()
                for g in adaylar:
                    for b in grup_capalilari[g]:
                        yayilim[capa_esl[b]["marka_oneki"]].add(u.barkod)
                        if mg_degerleri(adlar[b]):
                            capa_mg.add(mg_degerleri(adlar[b]))
                urun_mg = mg_degerleri(u.ilac_adi)
                if urun_mg and capa_mg and urun_mg not in capa_mg:
                    sonuc.mg_uyusmazliklari.append((
                        u.barkod, u.ilac_adi, "/".join(sorted(adaylar)),
                        sorted(urun_mg), sorted(x for s in capa_mg for x in s)))
        if yeni[0] is None:
            sonuc.bos_kalan += 1
        sonuc.yazilacak[u.barkod] = yeni
        if yeni != (u.etken_madde, u.etken_madde_kaynagi, u.etken_madde_onay):
            sonuc.degisen += 1

    sonuc.capa_yayilimi = {c["marka_oneki"]: sorted(yayilim.get(c["marka_oneki"], set())) for c in capalar}
    dogrudan = {c["marka_oneki"] for c in capa_esl.values()}
    sonuc.listede_olmayan_capalar = [c["marka_oneki"] for c in capalar if c["marka_oneki"] not in dogrudan]
    return sonuc


# ------------------------------------------------------------------ Veritabanı
def urunleri_oku(engine: Engine) -> List[Urun]:
    """Var olan sütunları okur (kuru çalıştırmada eski şemada etkin madde sütunları olmayabilir)."""
    t = Ek4aIlac.__table__
    var_olan = {s["name"] for s in inspect(engine).get_columns(t.name)}
    alanlar = ["barkod", "ilac_adi", "esdeger_grup", "etken_madde", "etken_madde_kaynagi", "etken_madde_onay"]
    secilen = [t.c[a] for a in alanlar if a in var_olan]
    with engine.connect() as b:
        satirlar = b.execute(select(*secilen).order_by(t.c.barkod)).mappings().all()
    return [Urun(**{a: s.get(a) for a in alanlar}) for s in satirlar]


def yaz(engine: Engine, urunler: Sequence[Urun], sonuc: Turetim) -> int:
    """Yalnızca değişen satırlar tek işlemde yazılır; "onayli" satırlar koşulla da korunur."""
    eski = {u.barkod: (u.etken_madde, u.etken_madde_kaynagi, u.etken_madde_onay) for u in urunler}
    degisen = [{"b_barkod": b, "b_etken": e, "b_kaynak": k, "b_onay": o}
               for b, (e, k, o) in sonuc.yazilacak.items() if eski[b] != (e, k, o)]
    if not degisen:
        return 0
    t = Ek4aIlac.__table__
    ifade = (update(t)
             .where(t.c.barkod == bindparam("b_barkod"))
             .where((t.c.etken_madde_onay.is_(None)) | (t.c.etken_madde_onay != "onayli"))
             .values(etken_madde=bindparam("b_etken"), etken_madde_kaynagi=bindparam("b_kaynak"),
                     etken_madde_onay=bindparam("b_onay")))
    with engine.begin() as b:
        b.execute(ifade, degisen)
    return len(degisen)


# ------------------------------------------------------------------ Rapor
def rapor_yaz(sonuc: Turetim, adlar: Dict[str, str], toplam: int, yol: Path) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    with open(yol, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bolum", "anahtar", "sayi", "aciklama", "ornekler"])
        for anahtar, sayi in (("toplam_urun", toplam), ("capa_eslesen", sonuc.capa_eslesen),
                              ("gruptan_tureyen", sonuc.gruptan_tureyen), ("bos_kalan", sonuc.bos_kalan),
                              ("onayli_dokunulmadi", sonuc.onayli_atlanan),
                              ("catisan_grup", len(sonuc.catisan_gruplar)),
                              ("urun_catismasi", len(sonuc.urun_catismalari)),
                              ("mg_uyusmazligi", len(sonuc.mg_uyusmazliklari)), ("degisen_satir", sonuc.degisen)):
            w.writerow(["ozet", anahtar, sayi, "", ""])
        for onek, barkodlar in sonuc.capa_yayilimi.items():
            ornek = " | ".join(adlar[b] for b in barkodlar[:ORNEK_SAYISI])
            w.writerow(["capa_yayilimi", onek, len(barkodlar), "", ornek])
        for onek in sonuc.listede_olmayan_capalar:
            w.writerow(["listede_olmayan_capa", onek, 0, "EK-4/A'da doğrudan eşleşen ürün yok", ""])
        for g, anahtarlar in sonuc.catisan_gruplar.items():
            w.writerow(["catisan_grup", g, len(anahtarlar), " / ".join("+".join(a) for a in anahtarlar),
                        "hiçbir ürününe yazılmadı"])
        for barkod, ad, anahtarlar in sonuc.urun_catismalari:
            w.writerow(["urun_catismasi", barkod, len(anahtarlar), " / ".join("+".join(a) for a in anahtarlar), ad])
        for barkod, ad, grup, urun_mg, capa_mg in sonuc.mg_uyusmazliklari:
            w.writerow(["mg_uyusmazligi_eczaciya", barkod, "",
                        f"grup {grup}; ürün {urun_mg} mg, çapa {capa_mg} mg (yayıldı, kontrol edin)", ad])


def konsol_raporu(sonuc: Turetim, toplam: int) -> None:
    """Yalnızca sayılar, grup kodları ve çapa önekleri; ilaç adı dökülmez."""
    print(f"Toplam ürün: {toplam}")
    print(f"Çapa eşleşen: {sonuc.capa_eslesen}")
    print(f"Gruptan türeyen: {sonuc.gruptan_tureyen}")
    print(f"Etkin maddesi boş kalan: {sonuc.bos_kalan}")
    print(f"'onayli' (dokunulmadı): {sonuc.onayli_atlanan}")
    print(f"Çatışan grup: {len(sonuc.catisan_gruplar)}"
          + (f" -> {', '.join(sonuc.catisan_gruplar)}" if sonuc.catisan_gruplar else ""))
    print(f"Ürün düzeyinde grup çatışması (yazılmadı): {len(sonuc.urun_catismalari)}")
    print(f"mg uyuşmazlığı (yayıldı, eczacıya bakılacak): {len(sonuc.mg_uyusmazliklari)}")
    print("Listede olmayan çapa: "
          + (", ".join(sonuc.listede_olmayan_capalar) if sonuc.listede_olmayan_capalar else "yok"))
    print("Çapa başına ürün: " + ", ".join(f"{o}={len(b)}" for o, b in sonuc.capa_yayilimi.items()))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="EK-4/A ürünlerine çapa marka + eşdeğer grup ile etkin madde türetir.")
    ap.add_argument("--kuru-calistir", action="store_true", help="Veritabanına yazmadan raporu üret")
    ap.add_argument("--capa-dosyasi", type=Path, default=CAPA_YOLU, help=argparse.SUPPRESS)
    ap.add_argument("--rapor-dosyasi", type=Path, default=RAPOR_YOLU, help=argparse.SUPPRESS)
    arg = ap.parse_args(argv)

    try:
        capalar = capalari_yukle(arg.capa_dosyasi)
    except (OSError, ValueError) as hata:
        print(f"Çapa listesi okunamadı: {hata}", file=sys.stderr)
        return 2
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL tanımlı değil; işlem yapılmadı.", file=sys.stderr)
        return 1
    motor = veritabani_motoru(url)
    try:
        if not arg.kuru_calistir:
            ek4a_sutunlarini_guncelle(motor)
        urunler = urunleri_oku(motor)
        sonuc = turet(urunler, capalar)
        yazilan = 0 if arg.kuru_calistir else yaz(motor, urunler, sonuc)
    except SQLAlchemyError:
        print("Veritabanı hatası: hiçbir satır yazılmadı.", file=sys.stderr)
        return 1
    finally:
        motor.dispose()
    konsol_raporu(sonuc, len(urunler))
    rapor_yaz(sonuc, {u.barkod: u.ilac_adi for u in urunler}, len(urunler), arg.rapor_dosyasi)
    print(f"Ayrıntılı rapor: {arg.rapor_dosyasi.name} (veri/ klasörü, git dışı)")
    if arg.kuru_calistir:
        print(f"Kuru çalıştırma: veritabanına yazılmadı (yazılacak {sonuc.degisen} satır).")
    else:
        print(f"Yazılan satır: {yazilan} (etken_madde_onay='bekliyor').")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

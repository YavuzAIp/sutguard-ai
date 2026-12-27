// Reçete analizi paneli betiği (static/arayuz.html).
(function () {
  "use strict";

  // Gizlilik: bu betik hiçbir veriyi tarayıcı depolamasına, çereze veya konsola yazmaz.
  var API_ANALIZ = "/api/v1/recete-analiz";
  var API_ICD = "/api/v1/icd/";
  // Hasta kodu URL'de değil POST gövdesinde gider (sunucu erişim günlüğüne düşmesin)
  var API_HASTA = "/api/v1/hasta/gecmis";
  var ZAMAN_ASIMI_MS = 30000;

  var ALAN_ADLARI = {
    ilac_adi: "İlaç adı",
    icd_kodu: "ICD-10 tanı kodu",
    hekim_brans: "Hekim branşı",
    rapor_duzenleyen_brans: "Raporu düzenleyen branş",
    ayni_recetedeki_ilaclar: "Aynı reçetedeki diğer ilaçlar",
    rapor_metni: "Rapor metni",
    tahlil_tarihi: "Tahlil tarihi",
    gunluk_doz: "Günlük doz",
    recete_gun_sayisi: "Reçete süresi",
    gecmis_ilaclar: "Geçmiş ilaç kullanımı",
    kullanim_gun: "Kullanım (gün)",
    hasta_kodu: "Hasta kodu",
    recete_tarihi: "Reçete tarihi",
    teslim_tarihi: "Teslim tarihi",
    doz_semasi: "Doz şeması",
    rapor_var: "Rapor var mı?",
    rapor_baslangic_tarihi: "Rapor başlangıç tarihi",
    rapor_bitis_tarihi: "Rapor bitiş tarihi",
    rapor_gunluk_doz: "Rapordaki günlük doz",
    kutu_adedi: "Kutu adedi",
    recete_adet_belirtildi: "Reçetede kutu adedi",
    risk_faktoru_sayisi: "Ek risk faktörü sayısı",
    yuksek_risk_durumu: "Yüksek riskli durum",
    ldl_olcum_tarihleri: "LDL ölçüm tarihleri",
    hasta_yasi: "Hasta yaşı",
    patolojik_kirik: "Patolojik kırık",
    patolojik_kalca_kirigi_raporda: "Raporda patolojik kalça kırığı",
    sekonder_osteoporoz: "Sekonder osteoporoz",
    t_skoru: "T skoru",
    kmy_tarihi: "KMY tarihi",
    ek_tani_kodlari: "Ek tanı kodları"
  };
  // Ek tanı kodları: virgül/noktalı virgülle ayrılır, boşlar atlanır, liste olarak gönderilir
  function ekTanilariAyir(metin) {
    return metin.split(/[,;]/).map(function (k) { return k.trim(); })
      .filter(function (k) { return k !== ""; });
  }
  var METIN_ALANLARI = ["ilac_adi", "icd_kodu", "hekim_brans", "rapor_duzenleyen_brans", "rapor_metni", "tahlil_tarihi", "gunluk_doz", "recete_gun_sayisi",
    "recete_tarihi", "teslim_tarihi", "doz_semasi", "rapor_var", "rapor_baslangic_tarihi", "rapor_bitis_tarihi", "rapor_gunluk_doz",
    "kutu_adedi", "recete_adet_belirtildi", "risk_faktoru_sayisi", "yuksek_risk_durumu",
    "hasta_yasi", "patolojik_kirik", "patolojik_kalca_kirigi_raporda", "sekonder_osteoporoz", "t_skoru", "kmy_tarihi",
    "hasta_kodu"];
  // Üç seçenekli listeler: "" (bilinmiyor/belirtilmedi) gönderilmez, "true"/"false" -> bool
  var EVET_HAYIR_ALANLARI = ["rapor_var", "recete_adet_belirtildi", "yuksek_risk_durumu",
    "patolojik_kirik", "patolojik_kalca_kirigi_raporda", "sekonder_osteoporoz"];
  // rapor_gunluk_doz metin olarak gider: "2", "3*1" ve "2*1000 mg" sunucuda çevrilir.
  var SAYI_ALANLARI = ["gunluk_doz", "recete_gun_sayisi", "kutu_adedi", "risk_faktoru_sayisi", "hasta_yasi", "t_skoru"];
  // LDL ölçüm tarihleri: iki tarih kutusu tek liste alanına (ldl_olcum_tarihleri) gider; boşlar atlanır
  var LDL_TARIH_KUTULARI = ["ldl_olcum_tarihi_1", "ldl_olcum_tarihi_2"];

  var DURUM = {
    UYGUN:         { etiket: "UYGUN",         ikon: "✓", sinif: "uygun",   kural: "k-uygun",   sira: 2 },
    UYARI:         { etiket: "UYARI",         ikon: "!", sinif: "uyari",   kural: "k-uyari",   sira: 1 },
    KESINTI_RISKI: { etiket: "KESİNTİ RİSKİ", ikon: "✕", sinif: "kesinti", kural: "k-kesinti", sira: 0 }
  };
  var RISK = { DUSUK: "Düşük", ORTA: "Orta", YUKSEK: "Yüksek" };
  var SAYI_BICIMI = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });

  var form = document.getElementById("recete-formu");
  var analizDugmesi = document.getElementById("analiz-dugmesi");
  var sonucKutusu = document.getElementById("sonuc");
  var sonucBolumu = document.getElementById("sonuc-bolumu");
  var sonucBaslik = document.getElementById("sonuc-baslik");
  var ozetHata = document.getElementById("ozet-hata");
  var gecmisKap = document.getElementById("gecmis-satirlar");
  var gecmisBos = document.getElementById("gecmis-bos");
  var gecmisEkle = document.getElementById("gecmis-ekle");
  var sablon = document.getElementById("gecmis-sablon");
  var icdGirdi = document.getElementById("icd_kodu");
  var icdBilgi = document.getElementById("icd-bilgi");
  var hastaGirdi = document.getElementById("hasta_kodu");
  var hastaBilgi = document.getElementById("hasta-bilgi");
  var hastaIstekNo = 0;
  var ORNEKLER = JSON.parse(document.getElementById("ornek-verileri").textContent);

  var satirSayaci = 0;
  var icdIstekNo = 0;

  // ------------------------------------------------------------ Yardımcılar
  function el(etiket, sinif, metin) {
    var d = document.createElement(etiket);
    if (sinif) d.className = sinif;
    if (metin !== undefined && metin !== null) d.textContent = String(metin);
    return d;
  }

  function temizle(dugum) {
    while (dugum.firstChild) dugum.removeChild(dugum.firstChild);
  }

  function bugundenOnce(gun) {
    var t = new Date();
    t.setDate(t.getDate() - gun);
    var a = String(t.getMonth() + 1).padStart(2, "0");
    var g = String(t.getDate()).padStart(2, "0");
    return t.getFullYear() + "-" + a + "-" + g;
  }

  // "1,5" -> 1.5 ; sayı değilse ham metin gönderilir ve sunucu 422 ile açıklar.
  function sayiyaCevir(ham) {
    var t = ham.replace(",", ".");
    return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : ham;
  }

  function turkceHata(h) {
    var c = h.ctx || {};
    switch (h.type) {
      case "missing": return "Bu alan zorunludur.";
      case "string_too_short": return "En az " + c.min_length + " karakter olmalıdır.";
      case "greater_than": return c.gt + " değerinden büyük olmalıdır.";
      case "greater_than_equal": return "En az " + c.ge + " olmalıdır.";
      case "float_parsing": case "float_type": return "Geçerli bir sayı girin (örn. 2 veya 1,5).";
      case "int_parsing": case "int_type": return "Geçerli bir tam sayı girin.";
      case "int_from_float": return "Ondalıksız bir tam sayı girin.";
      case "date_parsing": case "date_from_datetime_parsing": case "date_from_datetime_inexact": case "date_type":
        return "Geçerli bir tarih girin.";
      case "string_type": return "Metin olarak girilmelidir.";
      case "list_type": return "Liste biçiminde olmalıdır.";
      case "bool_parsing": case "bool_type": return "Listeden bir seçim yapın.";
      case "string_too_long": return "En fazla " + c.max_length + " karakter olmalıdır.";
      // Sunucudaki doğrulayıcıların Türkçe mesajı ("Value error, ..." önekiyle gelir)
      case "value_error": return String(h.msg || "Geçersiz değer.").replace(/^Value error,\s*/, "");
      case "string_pattern_mismatch": return "Takma kod biçiminde girin (örn. HASTA-0001).";
      default: return "Geçersiz değer.";
    }
  }

  // ------------------------------------------------------- Geçmiş ilaç satırları
  function gecmisDurumunuGuncelle() {
    var satirlar = gecmisKap.querySelectorAll(".gecmis-satir");
    gecmisBos.hidden = satirlar.length > 0;
    satirlar.forEach(function (s, i) {
      s.querySelector('[data-rol="sil"]').setAttribute("aria-label", (i + 1) + ". geçmiş ilaç satırını sil");
    });
  }

  // kaynak: "elle" (kullanıcı girdi) veya "veritabani" (hasta kodundan geldi, değiştirilmedi)
  function gecmisSatirEkle(veri, odakla, kaynak) {
    var parca = sablon.content.cloneNode(true);
    var satir = parca.querySelector(".gecmis-satir");
    satir.setAttribute("data-kaynak", kaynak || "elle");
    satir.addEventListener("input", function () { satir.setAttribute("data-kaynak", "elle"); });
    var no = ++satirSayaci;
    var ad = satir.querySelector('[data-rol="ilac_adi"]');
    var gun = satir.querySelector('[data-rol="kullanim_gun"]');
    var hata = satir.querySelector('[data-rol="hata"]');
    ad.id = "gecmis-ad-" + no;
    gun.id = "gecmis-gun-" + no;
    hata.id = "gecmis-hata-" + no;
    satir.querySelector('[data-rol="ad-etiket"]').htmlFor = ad.id;
    satir.querySelector('[data-rol="gun-etiket"]').htmlFor = gun.id;
    ad.setAttribute("aria-describedby", hata.id);
    gun.setAttribute("aria-describedby", hata.id);
    if (veri) {
      ad.value = veri.ilac_adi || "";
      gun.value = veri.kullanim_gun !== undefined ? String(veri.kullanim_gun) : "";
    }
    satir.querySelector('[data-rol="sil"]').addEventListener("click", function () {
      satir.remove();
      gecmisDurumunuGuncelle();
      gecmisEkle.focus();
    });
    gecmisKap.appendChild(satir);
    gecmisDurumunuGuncelle();
    if (odakla) ad.focus();
  }

  gecmisEkle.addEventListener("click", function () { gecmisSatirEkle(null, true); });

  // ----------------------------------------------------------- Yük oluşturma
  // Boş alanlar JSON'a hiç konmaz (null veya "" gönderilmez).
  function yukOlustur() {
    var yuk = {};
    METIN_ALANLARI.forEach(function (ad) {
      var deger = document.getElementById(ad).value.trim();
      if (deger === "") return;
      if (SAYI_ALANLARI.indexOf(ad) !== -1) deger = sayiyaCevir(deger);
      if (EVET_HAYIR_ALANLARI.indexOf(ad) !== -1) deger = (deger === "true");  // "" yukarıda atlandı
      yuk[ad] = deger;
    });
    var ldlTarihleri = LDL_TARIH_KUTULARI
      .map(function (id) { return document.getElementById(id).value.trim(); })
      .filter(function (t) { return t !== ""; });
    if (ldlTarihleri.length) yuk.ldl_olcum_tarihleri = ldlTarihleri;
    var ekTanilar = ekTanilariAyir(document.getElementById("ek_tani_kodlari").value);
    if (ekTanilar.length) yuk.ek_tani_kodlari = ekTanilar;
    // Aynı reçetedeki diğer ilaçlar: her satır bir ilaç adı; boş satırlar atılır
    var ayniRecete = document.getElementById("ayni_recetedeki_ilaclar").value.split("\n")
      .map(function (s) { return s.trim(); })
      .filter(function (s) { return s !== ""; });
    if (ayniRecete.length) yuk.ayni_recetedeki_ilaclar = ayniRecete;
    var gecmis = [];
    gecmisKap.querySelectorAll(".gecmis-satir").forEach(function (s) {
      var ad = s.querySelector('[data-rol="ilac_adi"]').value.trim();
      var gun = s.querySelector('[data-rol="kullanim_gun"]').value.trim();
      if (ad === "" && gun === "") return; // tamamen boş satır yok sayılır
      var kayit = {};
      if (ad !== "") kayit.ilac_adi = ad;
      if (gun !== "") kayit.kullanim_gun = sayiyaCevir(gun);
      gecmis.push({ kayit: kayit, satir: s });
    });
    // Satırların hepsi hasta kodundan geldiyse ve değiştirilmediyse gönderilmez:
    // sunucu geçmişi veritabanından kendisi okur (tek kaynak). Elle satır varsa o önceliklidir.
    var hepsiVeritabanindan = gecmis.length > 0 && gecmis.every(function (g) {
      return g.satir.getAttribute("data-kaynak") === "veritabani";
    });
    if (yuk.hasta_kodu && hepsiVeritabanindan) gecmis = [];
    if (gecmis.length) yuk.gecmis_ilaclar = gecmis.map(function (g) { return g.kayit; });
    return { yuk: yuk, gecmisSatirlari: gecmis.map(function (g) { return g.satir; }) };
  }

  // --------------------------------------------------------------- Hatalar
  function hatalariTemizle() {
    form.querySelectorAll(".hata").forEach(function (p) { p.textContent = ""; });
    form.querySelectorAll('[aria-invalid="true"]').forEach(function (g) { g.removeAttribute("aria-invalid"); });
    ozetHata.hidden = true;
    temizle(ozetHata);
  }

  function hatalariGoster(liste, gecmisSatirlari) {
    var ozetMaddeleri = [];
    liste.forEach(function (h) {
      var loc = (h.loc || []).filter(function (x) { return x !== "body"; });
      var alan = loc[0];
      var mesaj = turkceHata(h);
      var hedefGirdi = null;
      var hataP = null;
      var etiket = ALAN_ADLARI[alan] || "Form";

      if (alan === "gecmis_ilaclar" && typeof loc[1] === "number" && gecmisSatirlari[loc[1]]) {
        var satir = gecmisSatirlari[loc[1]];
        var alt = loc[2];
        hedefGirdi = satir.querySelector('[data-rol="' + (alt || "ilac_adi") + '"]');
        hataP = satir.querySelector('[data-rol="hata"]');
        etiket = ALAN_ADLARI.gecmis_ilaclar + " " + (loc[1] + 1) + ". satır – " + (ALAN_ADLARI[alt] || "değer");
      } else if (alan === "ldl_olcum_tarihleri") {
        // Hata tek tarihe aitse (loc[1] = 0/1) o kutu, değilse ilk kutu işaretlenir
        hedefGirdi = document.getElementById(LDL_TARIH_KUTULARI[typeof loc[1] === "number" ? loc[1] : 0])
          || document.getElementById(LDL_TARIH_KUTULARI[0]);
        hataP = document.getElementById("hata-ldl_olcum_tarihleri");
      } else if (alan && document.getElementById(alan)) {
        hedefGirdi = document.getElementById(alan);
        hataP = document.getElementById("hata-" + alan);
      } else if (alan === "gecmis_ilaclar") {
        hataP = document.getElementById("hata-gecmis_ilaclar");
      }

      if (hataP) hataP.textContent = hataP.textContent ? hataP.textContent + " " + mesaj : mesaj;
      if (hedefGirdi) hedefGirdi.setAttribute("aria-invalid", "true");
      ozetMaddeleri.push({ etiket: etiket, mesaj: mesaj, hedef: hedefGirdi });
    });

    temizle(ozetHata);
    ozetHata.appendChild(el("h3", null, "Lütfen işaretli alanları düzeltin"));
    var ul = el("ul");
    ozetMaddeleri.forEach(function (m) {
      var li = el("li");
      if (m.hedef) {
        var a = el("a", null, m.etiket);
        a.href = "#" + m.hedef.id;
        a.addEventListener("click", function (e) { e.preventDefault(); m.hedef.focus(); });
        li.appendChild(a);
        li.appendChild(document.createTextNode(": " + m.mesaj));
      } else {
        li.textContent = m.etiket + ": " + m.mesaj;
      }
      ul.appendChild(li);
    });
    ozetHata.appendChild(ul);
    ozetHata.hidden = false;
    ozetHata.focus();
  }

  function mesajGoster(baslik, aciklama) {
    temizle(sonucKutusu);
    var k = el("div", "mesaj-kutu");
    k.setAttribute("role", "alert");
    k.appendChild(el("strong", null, baslik));
    if (aciklama) k.appendChild(el("p", null, aciklama));
    sonucKutusu.appendChild(k);
  }

  // ------------------------------------------------------------ Sonuç çizimi
  function rozet(durum) {
    var m = DURUM[durum] || { etiket: durum, ikon: "?", sinif: "" };
    var r = el("span", "rozet " + m.sinif);
    var ikon = el("span", null, m.ikon);
    ikon.setAttribute("aria-hidden", "true");
    r.appendChild(ikon);
    r.appendChild(document.createTextNode(m.etiket));
    return r;
  }

  function sonucuCiz(v) {
    temizle(sonucKutusu);
    var m = DURUM[v.genel_durum] || DURUM.UYARI;

    // Genel durum kartı
    var kart = el("div", "genel-kart " + m.sinif);
    var baslik = el("div", "baslik");
    var ikon = el("span", "ikon");
    ikon.setAttribute("aria-hidden", "true");
    ikon.appendChild(el("span", null, m.ikon));
    baslik.appendChild(ikon);
    var adi = el("span", "durum-adi", m.etiket);
    baslik.appendChild(el("span", "gorunmez", "Genel durum: "));
    baslik.appendChild(adi);
    kart.appendChild(baslik);

    var dl = el("dl");
    [["Risk seviyesi", RISK[v.risk_seviyesi] || v.risk_seviyesi],
     ["İlaç grubu", v.ilac_grubu || "Tanımlı grupla eşleşmedi"]].forEach(function (s) {
      dl.appendChild(el("dt", null, s[0]));
      dl.appendChild(el("dd", null, s[1]));
    });
    kart.appendChild(dl);
    kart.appendChild(el("p", "ozet", v.ozet));
    sonucKutusu.appendChild(kart);

    // Kural sonuçları: KESINTI_RISKI > UYARI > UYGUN (aynı durumda sunucu sırası korunur)
    var kurallar = (v.kural_sonuclari || []).map(function (k, i) { return { k: k, i: i }; });
    kurallar.sort(function (a, b) {
      var sa = (DURUM[a.k.durum] || { sira: 9 }).sira;
      var sb = (DURUM[b.k.durum] || { sira: 9 }).sira;
      return sa - sb || a.i - b.i;
    });
    sonucKutusu.appendChild(el("h3", "alt-baslik", "Kural sonuçları (" + kurallar.length + ")"));
    var ul = el("ul", "kurallar");
    kurallar.forEach(function (x) {
      var k = x.k;
      var li = el("li", "kural " + ((DURUM[k.durum] || {}).kural || ""));
      var ust = el("div", "ust-satir");
      ust.appendChild(rozet(k.durum));
      ust.appendChild(el("h4", null, k.kural_adi));
      ust.appendChild(el("span", "kod", k.kural_kodu));
      li.appendChild(ust);
      li.appendChild(el("p", null, k.mesaj));
      if (k.onerilen_aksiyon) {
        var p = el("p", "aksiyon");
        p.appendChild(el("strong", null, "Önerilen: "));
        p.appendChild(document.createTextNode(k.onerilen_aksiyon));
        li.appendChild(p);
      }
      ul.appendChild(li);
    });
    sonucKutusu.appendChild(ul);

    // Klinik değerler
    sonucKutusu.appendChild(el("h3", "alt-baslik", "Rapordan çıkarılan klinik değerler"));
    var tablo = el("table");
    var thead = el("thead");
    var tr = el("tr");
    var th1 = el("th", null, "Parametre"); th1.scope = "col";
    var th2 = el("th", null, "Değer"); th2.scope = "col";
    tr.appendChild(th1); tr.appendChild(th2);
    thead.appendChild(tr);
    tablo.appendChild(thead);
    var tbody = el("tbody");
    Object.keys(v.cikarilan_klinik_degerler || {}).forEach(function (ad) {
      var deger = v.cikarilan_klinik_degerler[ad];
      var satir = el("tr");
      var th = el("th", null, ad); th.scope = "row";
      satir.appendChild(th);
      if (deger === null || deger === undefined) {
        var tdYok = el("td", "yok", "—");
        tdYok.setAttribute("aria-label", "bulunamadı");
        satir.appendChild(tdYok);
      } else {
        satir.appendChild(el("td", "sayi", SAYI_BICIMI.format(deger)));
      }
      tbody.appendChild(satir);
    });
    tablo.appendChild(tbody);
    sonucKutusu.appendChild(tablo);
  }

  // -------------------------------------------------------------- İstekler
  function zamanAsimliFetch(url, secenek) {
    var kontrol = new AbortController();
    var zamanlayici = setTimeout(function () { kontrol.abort(); }, ZAMAN_ASIMI_MS);
    secenek = secenek || {};
    secenek.signal = kontrol.signal;
    secenek.cache = "no-store";
    return fetch(url, secenek).then(function (yanit) {
      // AUTH_AKTIF=1 iken oturum yoksa ya da süresi dolduysa giriş sayfasına dön
      if (yanit.status === 401) window.location.href = "/giris";
      return yanit;
    }).finally(function () { clearTimeout(zamanlayici); });
  }

  function agHatasiMesaji(hata) {
    if (hata && hata.name === "AbortError") {
      return ["İstek zaman aşımına uğradı.", "Sunucu " + (ZAMAN_ASIMI_MS / 1000) + " saniye içinde yanıt vermedi. Lütfen tekrar deneyin."];
    }
    return ["Sunucuya ulaşılamadı.", "SUTGuard AI servisinin çalıştığından ve ağ bağlantınızdan emin olup tekrar deneyin."];
  }

  function yukleniyor(acik) {
    analizDugmesi.disabled = acik;
    analizDugmesi.textContent = acik ? "Analiz ediliyor..." : "Analiz et";
    sonucBolumu.setAttribute("aria-busy", acik ? "true" : "false");
  }

  // Analiz bitince: odak sonuç başlığına (kaydırmadan); başlık ekran dışındaysa yumuşak kaydır.
  function sonucuGoster() {
    sonucBaslik.focus({ preventScroll: true });
    var r = sonucBaslik.getBoundingClientRect();
    if (r.top < 0 || r.bottom > window.innerHeight) {
      var az = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      sonucBaslik.scrollIntoView({ behavior: az ? "auto" : "smooth", block: "start" });
    }
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (analizDugmesi.disabled) return;
    hatalariTemizle();
    var olusan = yukOlustur();
    yukleniyor(true);

    zamanAsimliFetch(API_ANALIZ, {
      method: "POST",
      // X-Requested-With: durum değiştiren isteklerde CSRF koruması için zorunlu başlık
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-Requested-With": "fetch" },
      body: JSON.stringify(olusan.yuk)
    }).then(function (yanit) {
      return yanit.json().catch(function () { return null; }).then(function (govde) {
        if (yanit.ok && govde) {
          sonucuCiz(govde);
          sonucuGoster();
        } else if (yanit.status === 422 && govde && Array.isArray(govde.detail)) {
          mesajGoster("Form hatalı.", "Lütfen formdaki işaretli alanları düzeltin.");
          hatalariGoster(govde.detail, olusan.gecmisSatirlari);
        } else {
          var detay = govde && typeof govde.detail === "string" ? govde.detail : "Beklenmeyen bir yanıt alındı.";
          mesajGoster("Analiz tamamlanamadı (HTTP " + yanit.status + ").", detay);
        }
      });
    }).catch(function (hata) {
      var m = agHatasiMesaji(hata);
      mesajGoster(m[0], m[1]);
    }).finally(function () {
      yukleniyor(false);
    });
  });

  // ----------------------------------------------------------- ICD yardımcısı
  // Yıldızlı kodlar için ayrı not gösterilmez: ICD kuralı yıldızlı kaydı UYGUN sayar
  // (hekimler yalnızca kodu girer). API'nin "yildizli" alanı yine döner, arayüz kullanmaz.
  function icdBilgiYaz(sinif, metin) {
    temizle(icdBilgi);
    icdBilgi.className = "icd-bilgi " + (sinif || "");
    if (metin) icdBilgi.appendChild(document.createTextNode(metin));
  }

  function icdSorgula() {
    var kod = icdGirdi.value.trim();
    var istekNo = ++icdIstekNo;
    if (kod === "") { icdBilgiYaz("", ""); return; }
    icdBilgiYaz("bekliyor", "Sorgulanıyor…");
    zamanAsimliFetch(API_ICD + encodeURIComponent(kod), { headers: { "Accept": "application/json" } })
      .then(function (yanit) {
        return yanit.json().catch(function () { return null; }).then(function (govde) {
          if (istekNo !== icdIstekNo) return; // daha yeni bir sorgu var
          if (yanit.ok && govde) {
            icdBilgiYaz("tamam", "✓ " + govde.kod + " – " + govde.aciklama);
          } else if (yanit.status === 404) {
            icdBilgiYaz("yok", "✕ " + (govde && govde.detail ? govde.detail : "Kod ICD-10 listesinde bulunamadı."));
          } else {
            icdBilgiYaz("bekliyor", "Kod şu an doğrulanamadı (HTTP " + yanit.status + ").");
          }
        });
      })
      .catch(function () {
        if (istekNo !== icdIstekNo) return;
        icdBilgiYaz("bekliyor", "Kod doğrulanamadı: sunucuya ulaşılamıyor.");
      });
  }
  icdGirdi.addEventListener("blur", icdSorgula);

  // Ek tanılar: her kod ayrı sorgulanır, açıklamalar alt alta gösterilir
  var ekTaniGirdi = document.getElementById("ek_tani_kodlari");
  var ekTaniBilgi = document.getElementById("ek-tani-bilgi");
  var ekTaniIstekNo = 0;
  function ekTaniBilgiYaz(sinif, satirlar) {
    temizle(ekTaniBilgi);
    ekTaniBilgi.className = "icd-bilgi " + (sinif || "");
    satirlar.forEach(function (s, i) {
      if (i) ekTaniBilgi.appendChild(el("br"));
      ekTaniBilgi.appendChild(document.createTextNode(s));
    });
  }
  function ekTaniSorgula() {
    var kodlar = ekTanilariAyir(ekTaniGirdi.value);
    var istekNo = ++ekTaniIstekNo;
    if (!kodlar.length) { ekTaniBilgiYaz("", []); return; }
    ekTaniBilgiYaz("bekliyor", ["Sorgulanıyor…"]);
    Promise.all(kodlar.map(function (kod) {
      return zamanAsimliFetch(API_ICD + encodeURIComponent(kod), { headers: { "Accept": "application/json" } })
        .then(function (yanit) {
          return yanit.json().catch(function () { return null; }).then(function (govde) {
            if (yanit.ok && govde) return "✓ " + govde.kod + " – " + govde.aciklama;
            if (yanit.status === 404) return "✕ " + kod + ": " + (govde && govde.detail ? govde.detail : "Kod ICD-10 listesinde bulunamadı.");
            return kod + ": şu an doğrulanamadı (HTTP " + yanit.status + ").";
          });
        })
        .catch(function () { return kod + ": doğrulanamadı, sunucuya ulaşılamıyor."; });
    })).then(function (satirlar) {
      if (istekNo !== ekTaniIstekNo) return; // daha yeni bir sorgu var
      ekTaniBilgiYaz("", satirlar);
    });
  }
  ekTaniGirdi.addEventListener("blur", ekTaniSorgula);

  // ------------------------------------------------------ Hasta kodu (sentetik)
  function hastaBilgiYaz(sinif, metin) {
    hastaBilgi.className = "icd-bilgi " + (sinif || "");
    hastaBilgi.textContent = metin || "";
  }

  function veritabaniSatirlariniKaldir() {
    gecmisKap.querySelectorAll('.gecmis-satir[data-kaynak="veritabani"]').forEach(function (s) { s.remove(); });
    gecmisDurumunuGuncelle();
  }

  function elleSatirVarMi() {
    return Array.prototype.some.call(gecmisKap.querySelectorAll(".gecmis-satir"), function (s) {
      if (s.getAttribute("data-kaynak") !== "elle") return false;
      return s.querySelector('[data-rol="ilac_adi"]').value.trim() !== "" ||
             s.querySelector('[data-rol="kullanim_gun"]').value.trim() !== "";
    });
  }

  function hastaGecmisiGetir() {
    var kod = hastaGirdi.value.trim();
    var istekNo = ++hastaIstekNo;
    if (kod === "") { veritabaniSatirlariniKaldir(); hastaBilgiYaz("", ""); return; }
    hastaBilgiYaz("bekliyor", "Hasta geçmişi sorgulanıyor…");
    zamanAsimliFetch(API_HASTA, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-Requested-With": "fetch" },
      body: JSON.stringify({ hasta_kodu: kod })
    })
      .then(function (yanit) {
        return yanit.json().catch(function () { return null; }).then(function (govde) {
          if (istekNo !== hastaIstekNo) return;
          if (yanit.ok && govde) {
            if (elleSatirVarMi()) {
              hastaBilgiYaz("bekliyor", "Hasta bulundu, ancak elle girdiğiniz geçmiş ilaçlar korunuyor ve analizde öncelikli kullanılacak.");
              return;
            }
            veritabaniSatirlariniKaldir();
            (govde.gecmis_ilaclar || []).forEach(function (k) { gecmisSatirEkle(k, false, "veritabani"); });
            var n = (govde.gecmis_ilaclar || []).length;
            hastaBilgiYaz("tamam", "✓ " + govde.hasta_kodu + ": " + (n ? n + " ilaç kaydı veritabanından getirildi." : "veritabanında ilaç kaydı yok."));
          } else if (yanit.status === 404) {
            veritabaniSatirlariniKaldir();
            hastaBilgiYaz("yok", "✕ " + (govde && govde.detail ? govde.detail : "Sentetik hasta kaydı bulunamadı."));
          } else if (yanit.status === 422) {
            hastaBilgiYaz("yok", "✕ Takma kod biçiminde girin (örn. HASTA-0001).");
          } else if (yanit.status === 503) {
            hastaBilgiYaz("bekliyor", (govde && govde.detail ? govde.detail : "Veritabanı kullanılamıyor.") + " Geçmiş ilaçları elle girebilirsiniz.");
          } else {
            hastaBilgiYaz("bekliyor", "Hasta geçmişi alınamadı (HTTP " + yanit.status + ").");
          }
        });
      })
      .catch(function () {
        if (istekNo !== hastaIstekNo) return;
        hastaBilgiYaz("bekliyor", "Hasta geçmişi alınamadı: sunucuya ulaşılamıyor.");
      });
  }
  hastaGirdi.addEventListener("change", hastaGecmisiGetir);

  // ------------------------------------------------------- Örnek / temizle
  function formuSifirla() {
    form.reset();
    temizle(gecmisKap);
    gecmisDurumunuGuncelle();
    hatalariTemizle();
    icdIstekNo++;
    icdBilgiYaz("", "");
    ekTaniIstekNo++;
    ekTaniBilgiYaz("", []);
    hastaIstekNo++;
    hastaBilgiYaz("", "");
    temizle(sonucKutusu);
    var p = el("p", "bos-durum");
    p.appendChild(document.createTextNode("Reçete bilgilerini girip "));
    p.appendChild(el("strong", null, "Analiz et"));
    p.appendChild(document.createTextNode(" düğmesine basın."));
    sonucKutusu.appendChild(p);
  }

  function ornekYukle(ad) {
    var o = ORNEKLER[ad];
    if (!o) return;
    formuSifirla();
    var g = o.girdi;
    METIN_ALANLARI.forEach(function (alan) {
      if (g[alan] !== undefined && g[alan] !== null) document.getElementById(alan).value = String(g[alan]);
    });
    Object.keys(o.tarih_gun_once || {}).forEach(function (alan) {
      document.getElementById(alan).value = bugundenOnce(o.tarih_gun_once[alan]);
    });
    (g.gecmis_ilaclar || []).forEach(function (k) { gecmisSatirEkle(k, false); });
    if (g.ayni_recetedeki_ilaclar) document.getElementById("ayni_recetedeki_ilaclar").value = g.ayni_recetedeki_ilaclar.join("\n");
    icdSorgula();
    // Odak ve kaydırma yok: odak basılan örnek düğmesinde kalır, kullanıcı doldurulan
    // alanları olduğu yerde görür. Analiz yalnızca "Analiz et" ile çalışır.
  }

  document.querySelectorAll("[data-ornek]").forEach(function (b) {
    b.addEventListener("click", function () { ornekYukle(b.getAttribute("data-ornek")); });
  });
  document.getElementById("temizle").addEventListener("click", function () {
    formuSifirla();
    document.getElementById("ilac_adi").focus();
  });

  // ------------------------------------------------- Anonim istatistik (isteğe bağlı)
  var API_ISTATISTIK = "/api/v1/istatistik/ozet?gun=";
  var istatistikKap = document.getElementById("istatistik-kap");
  var istatistikBolumu = document.getElementById("istatistik-bolumu");
  var istatistikIcerik = document.getElementById("istatistik-icerik");
  var istatistikGun = document.getElementById("istatistik-gun");
  var istatistikIstekNo = 0;

  function sayiHucresi(sayi) {
    var td = el("td", "sayi", typeof sayi === "number" ? SAYI_BICIMI.format(sayi) : String(sayi));
    if (sayi === "<5") td.setAttribute("aria-label", "5'ten az");
    return td;
  }

  function istatistikTablosu(baslik, sutunlar, satirlar) {
    var kap = el("div");
    kap.appendChild(el("h3", "alt-baslik", baslik));
    if (!satirlar.length) { kap.appendChild(el("p", "bos-durum", "Bu dönemde kayıt yok.")); return kap; }
    var tablo = el("table");
    var tr = el("tr");
    sutunlar.forEach(function (s) { var th = el("th", null, s); th.scope = "col"; tr.appendChild(th); });
    var thead = el("thead"); thead.appendChild(tr); tablo.appendChild(thead);
    var tbody = el("tbody");
    satirlar.forEach(function (hucreler) {
      var satir = el("tr");
      hucreler.forEach(function (h) { satir.appendChild(h); });
      tbody.appendChild(satir);
    });
    tablo.appendChild(tbody);
    kap.appendChild(tablo);
    return kap;
  }

  function rozetHucresi(durum) { var td = el("td"); td.appendChild(rozet(durum)); return td; }

  function istatistikCiz(v) {
    temizle(istatistikIcerik);
    istatistikIcerik.appendChild(el("p", "ipucu", v.baslangic + " – " + v.bitis + " (" + v.gun + " gün)"));
    var izgara = el("div", "istatistik-izgara");
    izgara.appendChild(istatistikTablosu("Genel durum dağılımı", ["Durum", "Analiz"],
      (v.genel_durum_dagilimi || []).map(function (g) { return [rozetHucresi(g.genel_durum), sayiHucresi(g.sayi)]; })));
    izgara.appendChild(istatistikTablosu("Kural sonuçları", ["Kural kodu", "Durum", "Sayı"],
      (v.kurallar || []).map(function (k) {
        var kod = el("td", null, k.kural_kodu);
        kod.style.fontFamily = "ui-monospace, Consolas, monospace";
        return [kod, rozetHucresi(k.durum), sayiHucresi(k.sayi)];
      })));
    istatistikIcerik.appendChild(izgara);
  }

  // Sunucuda istatistik kapalıysa (404/503/ağ hatası) bölüm gizli kalır.
  function istatistikYukle() {
    var istekNo = ++istatistikIstekNo;
    zamanAsimliFetch(API_ISTATISTIK + encodeURIComponent(istatistikGun.value), { headers: { "Accept": "application/json" } })
      .then(function (yanit) {
        return yanit.json().catch(function () { return null; }).then(function (govde) {
          if (istekNo !== istatistikIstekNo) return;
          if (yanit.ok && govde) {
            istatistikKap.hidden = false;
            document.getElementById("yan-istatistik").hidden = false;
            istatistikCiz(govde);
          } else if (!istatistikKap.hidden) {
            temizle(istatistikIcerik);
            istatistikIcerik.appendChild(el("p", "bos-durum", "İstatistik şu an alınamadı (HTTP " + yanit.status + ")."));
          }
        });
      })
      .catch(function () {
        if (istekNo !== istatistikIstekNo || istatistikKap.hidden) return;
        temizle(istatistikIcerik);
        istatistikIcerik.appendChild(el("p", "bos-durum", "İstatistik alınamadı: sunucuya ulaşılamıyor."));
      });
  }

  document.getElementById("istatistik-yenile").addEventListener("click", istatistikYukle);
  istatistikGun.addEventListener("change", istatistikYukle);
  istatistikBolumu.addEventListener("toggle", function () { if (istatistikBolumu.open) istatistikYukle(); });
  form.addEventListener("submit", function () {
    // Analizden sonra açık bölümü tazele (kayıt arka planda yapıldığı için kısa gecikmeyle)
    if (istatistikBolumu.open) setTimeout(istatistikYukle, 800);
  });

  // ----------------------------------------------------------- Oturum (üst çubuk)
  // AUTH_AKTIF=1 iken eczane adı ve çıkış düğmesi gösterilir. Kapalıyken /ben 404 döner ve
  // üst çubuk eskisi gibi kalır (401 zaten zamanAsimliFetch içinde /giris'e yönlendirir).
  var ustEczane = document.getElementById("ust-eczane");
  var ustCikis = document.getElementById("ust-cikis");
  zamanAsimliFetch("/api/v1/auth/ben", { credentials: "same-origin", headers: { "Accept": "application/json" } })
    .then(function (yanit) {
      if (!yanit.ok) return;
      return yanit.json().then(function (govde) {
        ustEczane.textContent = govde.eczane_adi;
        ustEczane.hidden = false;
        ustCikis.hidden = false;
        document.getElementById("ust-ayrac").hidden = false;
      });
    }).catch(function () { /* oturum bilgisi alınamazsa üst çubuk değişmez */ });
  ustCikis.addEventListener("click", function () {
    zamanAsimliFetch("/api/v1/auth/cikis", {
      method: "POST", credentials: "same-origin",
      headers: { "Accept": "application/json", "X-Requested-With": "fetch" }
    }).then(function () { window.location.href = "/giris"; })
      .catch(function (hata) { var m = agHatasiMesaji(hata); mesajGoster(m[0], m[1]); });
  });

  // ------------------------------------------------- Veri kaynağı rozeti
  // GET /api/v1/kaynak/durum yalnızca modu döner. Yanıt alınamazsa rozet varsayılan metinde kalır.
  var KAYNAK_ROZETI = { kapali: "Medula: bağlantı yok", sahte: "Medula: sentetik veri" };
  zamanAsimliFetch("/api/v1/kaynak/durum", { headers: { "Accept": "application/json" } })
    .then(function (yanit) {
      if (!yanit.ok) return;
      return yanit.json().then(function (govde) {
        var metin = govde && KAYNAK_ROZETI[govde.mod];
        if (!metin) return;
        document.getElementById("kaynak-rozet").textContent = metin;
        document.getElementById("sentetik-uyari").hidden = govde.mod !== "sahte";
      });
    }).catch(function () { /* rozet varsayılan metinde kalır */ });

  // ------------------------------------------------------- Eczacı Asistanı
  // Bölüm yalnızca GET /api/v1/asistan/durum "kapali" dışında dönerse görünür. Soru ve cevap
  // tarayıcıda hiçbir yerde saklanmaz; tüm metinler textContent ile yazılır.
  var asistanKap = document.getElementById("asistan-kap");
  var asistanFormu = document.getElementById("asistan-formu");
  var asistanSonuc = document.getElementById("asistan-sonuc");
  var asistanDugmesi = document.getElementById("asistan-dugmesi");

  zamanAsimliFetch("/api/v1/asistan/durum", { headers: { "Accept": "application/json" } })
    .then(function (yanit) {
      if (!yanit.ok) return;
      return yanit.json().then(function (govde) {
        if (!govde || (govde.mod !== "sahte" && govde.mod !== "llm")) return;
        asistanKap.hidden = false;
        document.getElementById("yan-asistan").hidden = false;
        document.getElementById("asistan-sahte-uyari").hidden = govde.mod !== "sahte";
      });
    }).catch(function () { /* asistan bölümü gizli kalır */ });

  function asistanMesaj(metin) {
    temizle(asistanSonuc);
    var k = el("div", "mesaj-kutu");
    k.setAttribute("role", "alert");
    k.appendChild(el("strong", null, metin));
    asistanSonuc.appendChild(k);
  }

  function asistanKarti(baslik, maddeler, sinif) {
    if (!maddeler || !maddeler.length) return null;
    var kart = el("section", "asistan-kart" + (sinif ? " " + sinif : ""));
    kart.appendChild(el("h3", null, baslik));
    var ul = el("ul");
    maddeler.forEach(function (m) { ul.appendChild(el("li", null, m)); });
    kart.appendChild(ul);
    return kart;
  }

  function asistanCiz(v) {
    temizle(asistanSonuc);
    if (v.hekime_yonlendir) asistanSonuc.appendChild(el("p", "asistan-hekim", "⚠ Hekime yönlendirin."));
    [
      asistanKarti("Kırmızı bayraklar", v.kirmizi_bayraklar, "kirmizi"),
      asistanKarti("Hastaya sorulacak sorular", v.sorulacak_sorular),
      asistanKarti("Değerlendirilebilecek etkin madde sınıfları", v.secenek_siniflari),
      asistanKarti("Danışmanlık notları", v.danismanlik_notlari)
    ].forEach(function (k) { if (k) asistanSonuc.appendChild(k); });
    asistanSonuc.appendChild(el("p", "asistan-uyari", v.uyari));
  }

  asistanFormu.addEventListener("submit", function (e) {
    e.preventDefault();
    if (asistanDugmesi.disabled) return;
    asistanDugmesi.disabled = true;
    zamanAsimliFetch("/api/v1/asistan/soru", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-Requested-With": "fetch" },
      body: JSON.stringify({
        sikayet: document.getElementById("asistan-sikayet").value,
        yas_grubu: document.getElementById("asistan-yas").value,
        gebelik_emzirme: document.getElementById("asistan-gebelik").value
      })
    }).then(function (yanit) {
      return yanit.json().catch(function () { return null; }).then(function (govde) {
        if (yanit.ok && govde) { asistanCiz(govde); return; }
        if (yanit.status === 422 && govde && Array.isArray(govde.detail) && govde.detail.length) {
          // Sunucu mesajı girilen değeri içermez
          asistanMesaj(String(govde.detail[0].msg || "Form hatalı.").replace(/^Value error, /, ""));
          return;
        }
        asistanMesaj(govde && typeof govde.detail === "string" ? govde.detail : "Asistan şu an yanıt veremiyor.");
      });
    }).catch(function (hata) {
      asistanMesaj(agHatasiMesaji(hata)[0]);
    }).finally(function () {
      asistanDugmesi.disabled = false;
    });
  });

  gecmisDurumunuGuncelle();
  istatistikYukle();
})();

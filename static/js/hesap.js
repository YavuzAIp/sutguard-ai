// Hesabım: GET /api/v1/auth/ben, POST /api/v1/auth/sifre-degistir, POST /api/v1/auth/cikis.
// Şifreler yalnızca istek gövdesinde gönderilir; tarayıcı deposuna, çereze ya da konsola YAZILMAZ.
// Eczacı adı, il/ilçe ve telefon için API yok: yer tutucu gösterilir.
(function () {
  "use strict";
  var BASLIKLAR = { "Content-Type": "application/json", "Accept": "application/json", "X-Requested-With": "fetch" };
  var genelHata = document.getElementById("genel-hata");

  function kutu(el, metin) { el.textContent = metin || ""; el.hidden = !metin; }
  function govdeOku(yanit) { return yanit.json().catch(function () { return null; }); }
  function sunucuMesaji(govde, yanit) {
    return govde && typeof govde.detail === "string" ? govde.detail : "İşlem tamamlanamadı (HTTP " + yanit.status + ").";
  }

  fetch("/api/v1/auth/ben", { credentials: "same-origin", cache: "no-store", headers: { "Accept": "application/json" } })
    .then(function (yanit) {
      if (yanit.status === 401) { window.location.href = "/giris"; return; }
      if (yanit.status === 404) { kutu(genelHata, "Giriş sistemi şu an kapalı; hesap bilgileri gösterilemiyor."); return; }
      return govdeOku(yanit).then(function (govde) {
        if (yanit.ok && govde) {
          document.getElementById("ad").value = govde.eczane_adi;
          document.getElementById("em").value = govde.email;
          document.getElementById("ust-eczane").textContent = govde.eczane_adi;
        } else {
          kutu(genelHata, sunucuMesaji(govde, yanit));
        }
      });
    }).catch(function () { kutu(genelHata, "Sunucuya ulaşılamadı."); });

  var form = document.getElementById("sifre-form");
  var s0 = document.getElementById("s0");
  var s1 = document.getElementById("s1");
  var s2 = document.getElementById("s2");
  var btn = document.getElementById("sifre-btn");
  var hata = document.getElementById("sifre-hata");
  var tamam = document.getElementById("sifre-tamam");

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (btn.disabled) return;
    kutu(hata, ""); kutu(tamam, "");
    if (!s0.value || !s1.value) { kutu(hata, "Mevcut ve yeni şifreyi girin."); return; }
    if (s1.value !== s2.value) { kutu(hata, "Yeni şifreler eşleşmiyor."); return; }
    btn.disabled = true;
    fetch("/api/v1/auth/sifre-degistir", {
      method: "POST", credentials: "same-origin", cache: "no-store", headers: BASLIKLAR,
      body: JSON.stringify({ mevcut_sifre: s0.value, yeni_sifre: s1.value })
    }).then(function (yanit) {
      if (yanit.status === 401) { window.location.href = "/giris"; return; }
      return govdeOku(yanit).then(function (govde) {
        if (yanit.ok && govde) { kutu(tamam, govde.mesaj); s0.value = ""; s1.value = ""; s2.value = ""; }
        else kutu(hata, sunucuMesaji(govde, yanit));
      });
    }).catch(function () {
      kutu(hata, "Sunucuya ulaşılamadı.");
    }).finally(function () { btn.disabled = false; });
  });

  document.getElementById("cikis").addEventListener("click", function () {
    fetch("/api/v1/auth/cikis", { method: "POST", credentials: "same-origin", cache: "no-store", headers: BASLIKLAR })
      .then(function (yanit) {
        if (yanit.ok || yanit.status === 404) { window.location.href = "/giris"; return; }
        return govdeOku(yanit).then(function (govde) { kutu(genelHata, sunucuMesaji(govde, yanit)); });
      }).catch(function () { kutu(genelHata, "Sunucuya ulaşılamadı."); });
  });
})();

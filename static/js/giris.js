// Giriş: POST /api/v1/auth/giris. Şifre yalnızca istek gövdesinde gönderilir; tarayıcı deposuna,
// çereze ya da konsola YAZILMAZ. Oturum çerezi sunucu tarafından HttpOnly olarak verilir.
(function () {
  "use strict";
  var mail = document.getElementById("mail");
  var sifre = document.getElementById("sifre");
  var btn = document.getElementById("giris-btn");
  var goster = document.getElementById("goster");
  var form = document.getElementById("giris-form");
  var hata = document.getElementById("hata");
  var gonderiliyor = false;

  function kontrol() {
    btn.disabled = gonderiliyor || mail.value.trim() === "" || sifre.value === "";
  }
  function hataGoster(metin) {
    hata.textContent = metin;
    hata.hidden = !metin;
  }
  mail.addEventListener("input", kontrol);
  sifre.addEventListener("input", kontrol);
  goster.addEventListener("click", function () {
    var gizli = sifre.type === "password";
    sifre.type = gizli ? "text" : "password";
    goster.textContent = gizli ? "Gizle" : "Göster";
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    kontrol();
    if (btn.disabled) return;
    gonderiliyor = true;
    kontrol();
    hataGoster("");
    fetch("/api/v1/auth/giris", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-Requested-With": "fetch" },
      body: JSON.stringify({ email: mail.value.trim(), sifre: sifre.value })
    }).then(function (yanit) {
      if (yanit.ok) { window.location.href = "/arayuz"; return; }
      if (yanit.status === 404) { hataGoster("Giriş şu an kullanılamıyor"); return; }
      return yanit.json().catch(function () { return null; }).then(function (govde) {
        hataGoster(govde && typeof govde.detail === "string"
          ? govde.detail : "Giriş yapılamadı (HTTP " + yanit.status + ").");
        sifre.value = "";
      });
    }).catch(function () {
      hataGoster("Sunucuya ulaşılamadı.");
    }).finally(function () {
      gonderiliyor = false;
      kontrol();
    });
  });
  kontrol();
})();

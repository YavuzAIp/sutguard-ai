// Tasarım prototipi: gerçek giriş henüz yok. Sonra POST /api/v1/auth/giris ile değiştirilecek.
// Şifre hiçbir yerde saklanmaz, loglanmaz.
(function () {
  var mail = document.getElementById('mail');
  var sifre = document.getElementById('sifre');
  var btn = document.getElementById('giris-btn');
  var goster = document.getElementById('goster');
  var form = document.getElementById('giris-form');
  function kontrol() {
    btn.disabled = !(mail.value.indexOf('@') > 0 && sifre.value.length > 0);
  }
  mail.addEventListener('input', kontrol);
  sifre.addEventListener('input', kontrol);
  goster.addEventListener('click', function () {
    var gizli = sifre.type === 'password';
    sifre.type = gizli ? 'text' : 'password';
    goster.textContent = gizli ? 'Gizle' : 'Göster';
  });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (!btn.disabled) { window.location.href = 'panel.html'; }
  });
  kontrol();
})();

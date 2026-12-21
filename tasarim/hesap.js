// Tasarım prototipi: iki adımlı doğrulama anahtarı yalnızca görsel. Gerçek sürümde "Yakında" ve pasif olacak.
(function () {
  var b = document.getElementById('iki-adim');
  b.addEventListener('click', function () {
    var acik = b.getAttribute('aria-pressed') === 'true';
    b.setAttribute('aria-pressed', acik ? 'false' : 'true');
    b.textContent = acik ? 'Kapalı' : 'Açık';
  });
})();

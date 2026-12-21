// Tasarım prototipi: sabit örnek sonuçlar gösterir. Gerçek analiz POST /api/v1/recete-analiz ile yapılır.
(function () {
  var ETIKET = { uygun: 'UYGUN', uyari: 'UYARI', kesinti: 'KESİNTİ RİSKİ' };
  var SENARYO = {
    normal: {
      risk: 'ORTA', ozet: '1 uyarı, 4 uygun', kip: 'uyari',
      tani: 'E11.9', aciklama: 'Tip 2 diabetes mellitus, komplikasyonsuz', ek: 'I10',
      kartlar: [
        ['uygun', 'İlaç–tanı uyumu', 'Metformin, E11.9 (tip 2 diyabet) tanısıyla uyumlu. SUT 4.2.38.'],
        ['uygun', 'Hekim branşı', 'Metformin tüm hekimlerce reçete edilebilir.'],
        ['uygun', 'Günlük doz', '3*1 = günde 3 tablet. 1000 mg için üst sınır 3 tablet.'],
        ['uygun', 'Reçete geçerliliği', 'Reçete günü dahil 4 iş günü. Son teslim tarihi: 21 Aralık 2026.'],
        ['uyari', 'Geçmiş ilaç kullanımı', 'Medula bağlantısı kapalı. Geçmiş kullanım doğrulanamadı.']
      ]
    },
    riskli: {
      risk: 'YÜKSEK', ozet: '1 kesinti riski, 1 uyarı', kip: 'kesinti',
      tani: 'Z00.0', aciklama: 'Genel tıbbi muayene', ek: '',
      kartlar: [
        ['kesinti', 'Rutin kontrol tanısı', 'Ana tanı Z00.0 (genel muayene) tek başına ödenmez. Geçerli bir ek tanı kodu girilmeli.'],
        ['uygun', 'Hekim branşı', 'Metformin tüm hekimlerce reçete edilebilir.'],
        ['uyari', 'Geçmiş ilaç kullanımı', 'Medula bağlantısı kapalı. Geçmiş kullanım doğrulanamadı.']
      ]
    }
  };
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined) { e.textContent = text; }
    return e;
  }
  function goster(ad) {
    var s = SENARYO[ad];
    document.getElementById('tani').value = s.tani;
    document.getElementById('tani-aciklama').textContent = s.aciklama;
    document.getElementById('ek').value = s.ek;
    var kap = document.getElementById('sonuc');
    kap.textContent = '';
    var risk = el('div', 'risk-kart');
    var sol = el('div');
    sol.appendChild(el('small', '', 'Genel risk'));
    sol.appendChild(el('div', 'risk-ad', s.risk));
    risk.appendChild(sol);
    risk.appendChild(el('span', 'risk-rozet chip-' + s.kip, s.ozet));
    kap.appendChild(risk);
    s.kartlar.forEach(function (k) {
      var kart = el('article', 'sonuc');
      kart.appendChild(el('span', 'chip chip-' + k[0], ETIKET[k[0]]));
      var ic = el('div');
      ic.appendChild(el('h2', '', k[1]));
      ic.appendChild(el('p', '', k[2]));
      kart.appendChild(ic);
      kap.appendChild(kart);
    });
    kap.appendChild(el('p', 'not', 'Örnek çıktı, sentetik veri. Kural motoru sonuçları gerçek reçetelerde eczacı tarafından doğrulanmalıdır.'));
    kap.hidden = false;
    document.getElementById('bos').hidden = true;
  }
  document.getElementById('recete-form').addEventListener('submit', function (e) { e.preventDefault(); goster('normal'); });
  document.getElementById('riskli').addEventListener('click', function () { goster('riskli'); });
})();

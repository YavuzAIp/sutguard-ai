# Tasarım (düz HTML)

SUTGuard AI arayüz tasarımının düz HTML/CSS/JS karşılığı. Sayfalar: tanitim, giris, panel, hesap.

- Satır içi stil, satır içi betik, dış yazı tipi ve CDN yok. `Content-Security-Policy: default-src 'self'` ile uyumlu.
- Betikler yalnızca tasarım prototipidir: giriş her geçerli e-posta/şifre ile panele gider, analiz sabit örnek sonuç gösterir.
- Gerçek giriş (`/api/v1/auth/giris`) ve gerçek analiz (`/api/v1/recete-analiz`) bağlantıları repoya aktarılırken yazılacak.
- Veriler sentetiktir. Medula şifresi için alan yoktur ve eklenmemelidir.

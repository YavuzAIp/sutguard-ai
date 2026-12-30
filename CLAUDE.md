# SUTGuard AI: ajan talimatları

Serbest eczaneler için SUT uyum denetimi. FastAPI servisi, Python kural motoru, düz HTML/JS arayüz.
Gereksinimler ve kabul kriterleri `SPEC.md` dosyasındadır.

## Komutlar

```
pip install -r requirements-dev.txt
pytest                                  # bütün testler
pytest tests/test_kabul_kriterleri.py   # demo kabul kriterleri
pytest --cov=. --cov-report=term        # kapsam
uvicorn main:app                        # http://127.0.0.1:8000/arayuz
```

## Kurallar

1. Commit etme. Değişikliği raporla; commit'i ekip yapar.
2. SUT maddesi veya kaynağı olmayan kural yazma. Yeni değer "eczacı onayı bekliyor" notuyla girer.
3. Emin olmadığın tıbbi eşiği tahmin etme; "doğrulanacak" diye bırak ve raporla.
4. Eşik, süre, branş ve tanı listeleri koda değil `sut_rules.json` ve `ilac_kurallari.json` dosyalarına yazılır.
5. Marka adını `ilac_kurallari.json` dosyasına koyma.
6. Yeni alan tanımlı değilse eski davranış aynen kalır.
7. Mevcut testler değişmeden geçer. Değişmesi gerekirse nedenini testin içine yaz.
8. Her yeni kuralda sınır değeri, eksik bilgi ve kural kapalı durumu için test yaz.
9. Kapsam %99'un, `rule_engine.py` kapsamı %100'ün altına düşmez.
10. Yalnızca sentetik veri kullan. Hasta kodu ve reçete numarası URL'ye, günlüğe veya hata mesajına yazılmaz.
11. Şifre, API anahtarı ve `DATABASE_URL` depoya yazılmaz.
12. Dışarıdan liste alan her girdiye üst sınır koy ve sınırı test et.
13. Bir kabul kriteri değişirse `SPEC.md`, ilgili test ve demo senaryosu birlikte güncellenir.

## İş akışı

- Büyük değişiklikte önce plan yaz ve onay bekle.
- Her aşamanın sonunda testleri çalıştır. Test kırılırsa dur ve raporla.
- Raporda şunlar olsun: yapılanlar, test sonucu, değişen eski testler ve nedenleri, yapılmayanlar.
- Değişiklik ayrı dalda yapılır, PR açılır ve diğer ekip üyesi inceler.

import pdfplumber
import pandas as pd

pdf_path = "ICD10_Codes_Table.pdf"  # PDF dosyanın adı
output_csv = "icd10_kodlari.csv"

all_data = []

print("PDF okunuyor, lütfen bekleyin...")

with pdfplumber.open(pdf_path) as pdf:
    for page_num, page in enumerate(pdf.pages, start=1):
        tables = page.extract_tables()
        for table in tables:
            for row in table:
                # Boş veya hatalı satırları filtrele
                if len(row) >= 2 and row[0] and row[1]:
                    code = row[0].strip().replace('\n', '')
                    description = row[1].strip().replace('\n', ' ')
                    
                    # Başlık satırını atla
                    if code.upper() != "ICD10" and code != "KOD":
                        all_data.append({"icd_code": code, "description": description})
        
        if page_num % 50 == 0:
            print(f"{page_num} sayfa işlendi...")

# Pandas DataFrame oluştur ve CSV olarak kaydet
df = pd.DataFrame(all_data)

# Mükerrer (tekrar eden) satırlar varsa temizle
df.drop_duplicates(subset=["icd_code"], inplace=True)

df.to_csv(output_csv, index=False, encoding="utf-8-sig")
print(f"İşlem tamamlandı! Toplam {len(df)} adet ICD-10 tanısı '{output_csv}' dosyasına aktarıldı.")
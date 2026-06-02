# Çok Dilli Çeviri + Lokalizasyon Pipeline'ı (MVP)

Kaynak içeriği **ham çeviri → kültürel lokalizasyon → diff** akışından geçirir.

```
Kaynak metin  ─▶  Ham çeviri (DeepL / Claude)  ─▶  Claude lokalizasyon  ─▶  Diff
```

Lokalizasyon adımı sadece çeviri yapmaz: para/ölçü birimlerini çevirir,
deyimleri ve pazarlama tonunu hedef pazara uyarlar.

## Kurulum

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # sonra .env içine ANTHROPIC_API_KEY yaz
```

## Çalıştırma

```powershell
# Örnek ürün açıklamasıyla (sample_input.txt)
python localize.py

# Kendi dosyanla / metninle
python localize.py --file urun.txt --target-lang DE --market "Almanya"
python localize.py --text "Merhaba dünya" --target-lang EN --market "ABD"
```

`DEEPL_API_KEY` boşsa ham çeviri de Claude ile yapılır; key eklenince
otomatik DeepL'e geçer.

## Toplu işlem (batch)

Birden çok ürünü tek seferde lokalize eder ve inceleme için HTML diff raporu üretir.

```powershell
python batch_localize.py --in products.csv --out localized `
    --target-lang DE --market "Almanya" --workers 4
```

Girdi CSV sütunları: `id, source_text`. Çıktılar:
- `localized.csv` — `id, source_text, raw_translation, localized, engine, error`
- `localized.html` — ürün başına ham→lokalize diff'i (tarayıcıda aç, onayla)

Her ürün ayrı satır olarak işlenir; bir üründe hata olursa diğerleri devam eder
(`error` sütununa yazılır). `--workers` ile eşzamanlılık ayarlanır.

## Google Sheets entegrasyonu

CSV yerine doğrudan bir Google E-Tablo'sundan okur ve sonuçları aynı tabloya
yeni sütunlar olarak geri yazar (`sheets_localize.py`). Batch mantığı aynıdır.

### Tek seferlik kurulum

1. [Google Cloud Console](https://console.cloud.google.com/)'da bir proje aç.
2. **Google Sheets API** ve **Google Drive API**'yi etkinleştir.
3. **Service account** oluştur → **JSON anahtarı** indir.
4. Hedef tabloyu, JSON içindeki `client_email` adresiyle **Editör** olarak paylaş.
5. `.env`'e ekle:
   ```
   GOOGLE_SERVICE_ACCOUNT_JSON=C:\yol\service_account.json
   SHEET_URL=https://docs.google.com/spreadsheets/d/.../edit
   ```

### Tablo düzeni

İlk satır başlık olmalı; en az `id` ve `source_text` sütunları gerekir.
Çıktı sütunları (`raw_translation, localized, engine, status, error`) yoksa
otomatik eklenir.

### Çalıştırma

```powershell
python sheets_localize.py --target-lang DE --market "Almanya" --worksheet Sayfa1
# Sadece daha önce işlenmemiş satırlar için:
python sheets_localize.py --only-empty
```

## Sonraki adım

- **Orkestrasyon**: n8n/Airflow ile zamanlama, yeni satır geldikçe tetikleme.
- **Maliyet**: lokalizasyon sistem talimatı her üründe aynı; prompt caching
  (`cache_control`) ile toplu işlemde tekrar tekrar ücretlendirilmez.

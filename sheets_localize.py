"""Google Sheets üzerinden toplu lokalizasyon.

Bir Google E-Tablo'sundaki ürünleri okur, pipeline'dan geçirir ve sonuçları
AYNI tabloya yeni sütunlar olarak geri yazar. CSV akışıyla aynı mantık;
sadece girdi/çıktı Sheets.

Beklenen tablo düzeni (ilk satır başlık):
    id | source_text | (raw_translation | localized | engine | status | error)
Çıktı sütunları yoksa otomatik eklenir.

Kurulum (tek seferlik):
    1. Google Cloud'da bir proje aç, "Google Sheets API" ve "Google Drive API"yi etkinleştir.
    2. Bir "service account" oluştur, JSON anahtarını indir.
    3. Hedef tabloyu, JSON'daki client_email adresiyle "Editör" olarak paylaş.
    4. .env içine yolları yaz:
         GOOGLE_SERVICE_ACCOUNT_JSON=C:\\yol\\service_account.json
         SHEET_URL=https://docs.google.com/spreadsheets/d/.../edit

Kullanım:
    python sheets_localize.py --target-lang DE --market "Almanya" --worksheet Sayfa1
"""

from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import gspread
from dotenv import load_dotenv

from llm import make_llm
from batch_localize import process_row  # pipeline mantığı tek kaynaktan

# Tabloya geri yazılacak çıktı sütunları (sırası önemli değil, isimle eşleşir).
OUTPUT_COLS = ["raw_translation", "localized", "engine", "status", "error"]


def open_worksheet(args: argparse.Namespace) -> gspread.Worksheet:
    sa_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    sheet_url = args.sheet or os.environ.get("SHEET_URL")
    if not sa_path:
        sys.exit("HATA: GOOGLE_SERVICE_ACCOUNT_JSON tanımlı değil (.env).")
    if not sheet_url:
        sys.exit("HATA: SHEET_URL tanımlı değil (.env) veya --sheet ver.")
    if not os.path.exists(sa_path):
        sys.exit(f"HATA: service account JSON bulunamadı: {sa_path}")

    gc = gspread.service_account(filename=sa_path)
    try:
        spreadsheet = gc.open_by_url(sheet_url)
    except gspread.exceptions.APIError as exc:
        sys.exit(
            "HATA: tabloya erişilemedi. Tabloyu service account e-postasıyla "
            f"'Editör' olarak paylaştın mı?\nDetay: {exc}"
        )
    return spreadsheet.worksheet(args.worksheet) if args.worksheet else spreadsheet.sheet1


def ensure_output_columns(ws: gspread.Worksheet, header: list[str]) -> dict[str, int]:
    """Çıktı sütunlarının var olduğundan emin olur; sütun -> 1-tabanlı indeks döndürür."""
    col_index = {name: i + 1 for i, name in enumerate(header)}
    next_col = len(header) + 1
    new_headers: list[gspread.cell.Cell] = []
    for name in OUTPUT_COLS:
        if name not in col_index:
            col_index[name] = next_col
            new_headers.append(gspread.cell.Cell(1, next_col, name))
            next_col += 1
    if new_headers:
        ws.update_cells(new_headers)
    return col_index


def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser(description="Google Sheets üzerinden toplu lokalizasyon")
    p.add_argument("--sheet", help="Tablo URL'si (yoksa .env SHEET_URL)")
    p.add_argument("--worksheet", help="Sayfa adı (yoksa ilk sayfa)")
    p.add_argument("--target-lang", default="DE")
    p.add_argument("--market", default="Almanya")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--only-empty",
        action="store_true",
        help="Sadece 'localized' sütunu boş olan satırları işle (tekrarı önler)",
    )
    args = p.parse_args()

    llm = make_llm()
    deepl_key = os.environ.get("DEEPL_API_KEY") or None
    ws = open_worksheet(args)

    header = ws.row_values(1)
    if "source_text" not in header:
        sys.exit("HATA: tabloda 'source_text' sütunu yok (ilk satır başlık olmalı).")
    records = ws.get_all_records()  # başlık satırını anahtar olarak kullanır
    if not records:
        sys.exit("HATA: işlenecek veri satırı yok.")

    col_index = ensure_output_columns(ws, header)

    # Hangi satırların işleneceğini seç (satır numarası = indeks + 2, başlık 1. satır).
    todo = []
    for idx, rec in enumerate(records):
        if args.only_empty and str(rec.get("localized", "")).strip():
            continue
        todo.append((idx + 2, rec))
    if not todo:
        print("İşlenecek yeni satır yok (--only-empty).")
        return
    print(f"{len(todo)} satır işlenecek ({args.workers} işçi)...")

    cells: list[gspread.cell.Cell] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(
                process_row, llm, deepl_key, dict(rec), args.target_lang, args.market
            ): row_no
            for row_no, rec in todo
        }
        done = 0
        for fut in as_completed(futs):
            row_no = futs[fut]
            res = fut.result()
            res["status"] = "HATA" if res["error"] else "ok"
            for name in OUTPUT_COLS:
                cells.append(
                    gspread.cell.Cell(row_no, col_index[name], res.get(name, ""))
                )
            done += 1
            print(f"  [{done}/{len(todo)}] satır {row_no} -> {res['status']}")

    if cells:
        ws.update_cells(cells)  # tek API çağrısında toplu yaz
    errors = sum(1 for c in cells if c.col == col_index["status"] and c.value == "HATA")
    print(f"\nBitti. Sonuçlar tabloya yazıldı. {errors} hata.")


if __name__ == "__main__":
    main()

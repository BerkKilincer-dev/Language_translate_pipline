"""Toplu lokalizasyon: CSV -> lokalize CSV + inceleme için HTML diff raporu.

CSV girdi sütunları:  id, source_text
Çıktılar:
    - <out>.csv  : id, source_text, raw_translation, localized, engine, error
    - <out>.html : ürün başına ham->lokalize diff'i (insan onayı için)

Kullanım:
    python batch_localize.py --in products.csv --out localized \
        --target-lang DE --market "Almanya" --workers 4
"""

from __future__ import annotations

import argparse
import csv
import difflib
import html
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from dotenv import load_dotenv

# MVP pipeline mantığını tek kaynaktan kullan (kopyalama yok).
from llm import LLM, make_llm
from localize import localize_text, raw_translate


# ---------------------------------------------------------------------------
# Tek bir ürünü işle
# ---------------------------------------------------------------------------
def process_row(
    llm: LLM,
    deepl_key: str | None,
    row: dict[str, str],
    target_lang: str,
    market: str,
) -> dict[str, str]:
    result = {
        "id": row.get("id", ""),
        "source_text": row.get("source_text", ""),
        "raw_translation": "",
        "localized": "",
        "engine": "",
        "error": "",
    }
    try:
        text = row["source_text"]
        raw, engine = raw_translate(llm, text, target_lang, deepl_key)
        localized = localize_text(llm, raw, target_lang, market)
        result.update(raw_translation=raw, localized=localized, engine=engine)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
    return result


# ---------------------------------------------------------------------------
# HTML inceleme raporu
# ---------------------------------------------------------------------------
def _diff_html(raw_text: str, localized: str) -> str:
    """Ham -> lokalize kelime farkını renkli HTML olarak döndürür."""
    raw_words = raw_text.split()
    loc_words = localized.split()
    sm = difflib.SequenceMatcher(a=raw_words, b=loc_words)
    parts: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            parts.append(html.escape(" ".join(raw_words[i1:i2])))
        else:
            if i1 != i2:
                parts.append(
                    f'<span class="del">{html.escape(" ".join(raw_words[i1:i2]))}</span>'
                )
            if j1 != j2:
                parts.append(
                    f'<span class="ins">{html.escape(" ".join(loc_words[j1:j2]))}</span>'
                )
    return " ".join(parts)


def write_html_report(rows: list[dict[str, str]], path: str, meta: str) -> None:
    cards: list[str] = []
    for r in rows:
        if r["error"]:
            body = f'<p class="err">HATA: {html.escape(r["error"])}</p>'
        else:
            body = (
                '<div class="grid">'
                f'<div><h4>Kaynak</h4><p>{html.escape(r["source_text"])}</p></div>'
                f'<div><h4>Ham çeviri ({html.escape(r["engine"])})</h4>'
                f'<p>{html.escape(r["raw_translation"])}</p></div>'
                f'<div><h4>Lokalize</h4><p>{html.escape(r["localized"])}</p></div>'
                "</div>"
                f'<h4>Diff (ham → lokalize)</h4>'
                f'<p class="diff">{_diff_html(r["raw_translation"], r["localized"])}</p>'
            )
        cards.append(f'<section><h3>#{html.escape(r["id"])}</h3>{body}</section>')

    doc = f"""<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<title>Lokalizasyon İnceleme Raporu</title>
<style>
  body {{ font: 15px/1.5 system-ui, sans-serif; max-width: 1100px; margin: 2rem auto; color: #1a1a1a; }}
  h1 {{ margin-bottom: .2rem; }}
  .meta {{ color: #666; margin-bottom: 2rem; }}
  section {{ border: 1px solid #e2e2e2; border-radius: 10px; padding: 1rem 1.25rem; margin-bottom: 1.5rem; }}
  h3 {{ margin-top: 0; color: #2563eb; }}
  h4 {{ margin: .8rem 0 .2rem; font-size: .8rem; text-transform: uppercase; letter-spacing: .04em; color: #888; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 1rem; }}
  .grid p {{ margin: 0; }}
  .diff .del {{ background: #ffd7d5; color: #82071e; text-decoration: line-through; padding: 0 2px; }}
  .diff .ins {{ background: #ccffd8; color: #116329; padding: 0 2px; }}
  .err {{ color: #b91c1c; font-weight: 600; }}
  @media (max-width: 800px) {{ .grid {{ grid-template-columns: 1fr; }} }}
</style></head>
<body>
  <h1>Lokalizasyon İnceleme Raporu</h1>
  <p class="meta">{html.escape(meta)} &middot; {len(rows)} ürün</p>
  {''.join(cards)}
</body></html>"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(doc)


# ---------------------------------------------------------------------------
# Ana akış
# ---------------------------------------------------------------------------
def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser(description="Toplu lokalizasyon (CSV -> CSV + HTML)")
    p.add_argument("--in", dest="infile", default="products.csv", help="Girdi CSV")
    p.add_argument("--out", default="localized", help="Çıktı dosya öneki (.csv/.html)")
    p.add_argument("--target-lang", default="DE")
    p.add_argument("--market", default="Almanya")
    p.add_argument("--workers", type=int, default=4, help="Eşzamanlı istek sayısı")
    args = p.parse_args()

    llm = make_llm()
    deepl_key = os.environ.get("DEEPL_API_KEY") or None

    with open(args.infile, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        sys.exit(f"HATA: {args.infile} boş veya okunamadı.")
    print(f"{len(rows)} ürün okundu. Lokalize ediliyor ({args.workers} işçi)...")

    results: list[dict[str, str]] = [None] * len(rows)  # type: ignore[list-item]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(
                process_row, llm, deepl_key, row, args.target_lang, args.market
            ): idx
            for idx, row in enumerate(rows)
        }
        done = 0
        for fut in as_completed(futs):
            idx = futs[fut]
            results[idx] = fut.result()
            done += 1
            status = "HATA" if results[idx]["error"] else "ok"
            print(f"  [{done}/{len(rows)}] #{results[idx]['id']} -> {status}")

    csv_path = f"{args.out}.csv"
    html_path = f"{args.out}.html"
    fields = ["id", "source_text", "raw_translation", "localized", "engine", "error"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)

    meta = f"{args.target_lang} · {args.market} · {llm.name} {llm.model}"
    write_html_report(results, html_path, meta)

    errors = sum(1 for r in results if r["error"])
    print(f"\nBitti. {len(rows) - errors} başarılı, {errors} hata.")
    print(f"  CSV : {csv_path}")
    print(f"  HTML: {html_path}  (tarayıcıda aç, diff'leri incele)")


if __name__ == "__main__":
    main()

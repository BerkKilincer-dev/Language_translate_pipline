"""Çok dilli çeviri + lokalizasyon pipeline'ı (MVP).

Akış:  Kaynak metin  ->  ham çeviri (DeepL veya LLM)  ->  LLM ile kültürel
lokalizasyon  ->  iki aşama arasındaki farkın (diff) gösterimi.

LLM sağlayıcısı (Claude veya Gemini) hangi API anahtarı tanımlıysa ona göre
otomatik seçilir; bkz. llm.py.

Kullanım:
    python localize.py --file sample_input.txt --target-lang DE --market "Almanya"
    python localize.py --text "Merhaba dünya" --target-lang EN --market "ABD"

DeepL anahtarı (DEEPL_API_KEY) yoksa ham çeviri de LLM ile yapılır.
"""

from __future__ import annotations

import argparse
import difflib
import os
import sys

import requests
from dotenv import load_dotenv

from llm import LLM, make_llm

# ---------------------------------------------------------------------------
# Renkli terminal çıktısı için küçük yardımcılar
# ---------------------------------------------------------------------------
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[31m"
GREEN = "\033[32m"
CYAN = "\033[36m"
YELLOW = "\033[33m"


def header(text: str) -> str:
    return f"\n{BOLD}{CYAN}{'=' * 70}\n{text}\n{'=' * 70}{RESET}"


# ---------------------------------------------------------------------------
# 1. Aşama: ham çeviri
# ---------------------------------------------------------------------------
def deepl_translate(text: str, target_lang: str, api_key: str) -> str:
    """DeepL ile ham (literal) çeviri. Free anahtarları ':fx' ile biter."""
    is_free = api_key.endswith(":fx")
    url = (
        "https://api-free.deepl.com/v2/translate"
        if is_free
        else "https://api.deepl.com/v2/translate"
    )
    resp = requests.post(
        url,
        data={"text": text, "target_lang": target_lang.upper()},
        headers={"Authorization": f"DeepL-Auth-Key {api_key}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["translations"][0]["text"]


LITERAL_SYSTEM = (
    "Sen profesyonel bir çevirmensin. Verilen metni hedef dile BİREBİR ve "
    "sadık biçimde çevir. Kültürel uyarlama YAPMA, deyimleri olduğu gibi "
    "bırak, sadece dil çevirisi yap. Sadece çeviriyi döndür, açıklama ekleme."
)


def llm_literal_translate(llm: LLM, text: str, target_lang: str) -> str:
    """DeepL yokken kullanılan yedek: LLM'den birebir/literal çeviri."""
    return llm.complete(
        system=LITERAL_SYSTEM,
        user=f"Hedef dil: {target_lang}\n\nMetin:\n{text}",
    )


def raw_translate(
    llm: LLM, text: str, target_lang: str, deepl_key: str | None
) -> tuple[str, str]:
    """Ham çeviriyi döndürür ve hangi motorun kullanıldığını bildirir."""
    if deepl_key:
        try:
            return deepl_translate(text, target_lang, deepl_key), "DeepL"
        except Exception as exc:  # noqa: BLE001
            print(f"{YELLOW}DeepL başarısız ({exc}), LLM'e düşülüyor.{RESET}")
    return llm_literal_translate(llm, text, target_lang), f"{llm.name} (literal)"


# ---------------------------------------------------------------------------
# 2. Aşama: LLM ile kültürel lokalizasyon
# ---------------------------------------------------------------------------
LOCALIZE_SYSTEM = """Sen, içeriği hedef pazara uyarlayan uzman bir lokalizasyon \
editörüsün. Sana birebir çevrilmiş bir metin verilecek. Görevin onu hedef \
ülkenin kültürüne, alışkanlıklarına ve pazarlama diline uyarlamak.

Uyarlama kuralları:
- Ölçü birimlerini ve para birimini hedef pazara çevir (TL -> EUR vb.), \
makul güncel bir kur kullan ve sayıları yerel biçimde yaz.
- Deyimleri, kalıpları ve pazarlama tonunu hedef kültüre uygun hale getir.
- Yerel mevzuat/beklentilere uygun ifadeler kullan (ör. AB kozmetik dili).
- Anlamı koru; abartıdan ve yanlış bilgiden kaçın.
- SADECE uyarlanmış metni döndür; açıklama, başlık veya not ekleme."""


def localize_text(llm: LLM, raw_text: str, target_lang: str, market: str) -> str:
    return llm.complete(
        system=LOCALIZE_SYSTEM,
        user=(
            f"Hedef dil: {target_lang}\n"
            f"Hedef pazar: {market}\n\n"
            f"Birebir çevrilmiş metin:\n{raw_text}"
        ),
        cache=True,  # sistem talimatı her üründe aynı -> önbelleğe uygun
    )


# ---------------------------------------------------------------------------
# 3. Aşama: diff gösterimi
# ---------------------------------------------------------------------------
def show_word_diff(raw_text: str, localized: str) -> None:
    """Ham çeviri ile lokalize metin arasındaki kelime bazlı farkı renklendirir."""
    raw_words = raw_text.split()
    loc_words = localized.split()
    sm = difflib.SequenceMatcher(a=raw_words, b=loc_words)

    out: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append(" ".join(raw_words[i1:i2]))
        elif tag == "delete":
            out.append(f"{RED}{DIM}[-{' '.join(raw_words[i1:i2])}-]{RESET}")
        elif tag == "insert":
            out.append(f"{GREEN}[+{' '.join(loc_words[j1:j2])}+]{RESET}")
        elif tag == "replace":
            out.append(f"{RED}{DIM}[-{' '.join(raw_words[i1:i2])}-]{RESET}")
            out.append(f"{GREEN}[+{' '.join(loc_words[j1:j2])}+]{RESET}")
    print(" ".join(out))
    print(
        f"\n{DIM}Lejant: {RED}[-silinen-]{RESET}{DIM}  "
        f"{GREEN}[+eklenen+]{RESET}{DIM}  (lokalizasyonun yaptığı uyarlamalar){RESET}"
    )


# ---------------------------------------------------------------------------
# Ana akış
# ---------------------------------------------------------------------------
def run(text: str, target_lang: str, market: str) -> None:
    llm = make_llm()
    deepl_key = os.environ.get("DEEPL_API_KEY") or None

    print(header("KAYNAK METİN"))
    print(text.strip())

    print(f"\n{DIM}Ham çeviri yapılıyor...{RESET}")
    raw, engine = raw_translate(llm, text, target_lang, deepl_key)
    print(header(f"1) HAM ÇEVİRİ  ({engine}  ->  {target_lang})"))
    print(raw)

    print(f"\n{DIM}Kültürel lokalizasyon yapılıyor ({llm.name} {llm.model})...{RESET}")
    localized = localize_text(llm, raw, target_lang, market)
    print(header(f"2) LOKALİZE METİN  (pazar: {market})"))
    print(localized)

    print(header("3) DIFF  (ham -> lokalize)"))
    show_word_diff(raw, localized)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="DeepL/LLM lokalizasyon pipeline'ı (MVP)")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--text", help="Doğrudan çevrilecek metin")
    src.add_argument("--file", help="Çevrilecek metni içeren dosya")
    p.add_argument("--target-lang", default="DE", help="Hedef dil kodu (varsayılan: DE)")
    p.add_argument("--market", default="Almanya", help="Hedef pazar (varsayılan: Almanya)")
    return p.parse_args()


def main() -> None:
    load_dotenv()
    args = parse_args()
    if args.text:
        text = args.text
    elif args.file:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    else:
        with open("sample_input.txt", encoding="utf-8") as fh:
            text = fh.read()
        print(f"{YELLOW}Girdi verilmedi, sample_input.txt kullanılıyor.{RESET}")
    run(text, args.target_lang, args.market)


if __name__ == "__main__":
    main()

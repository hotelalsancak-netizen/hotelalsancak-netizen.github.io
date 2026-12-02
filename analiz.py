"""Analizler — Satış › Analizler sayfası için kayıtlı analiz yazıları.

Sahibi 02.12.2026: "admin panel satış menüsü altına analizler bölümü yaratıp bu analizi oraya kaydedebilir
misin". Analizler gelir rakamı içerdiği için site_data/analizler.enc.json'da YÖNETİM parolasıyla şifreli
durur (depo herkese açık; düz metin ASLA commit edilmez). Panel her derlemede DASH_PW_MANAGER ile açar.

Kullanım (parola .env'deki DASH_PW_MANAGER'dan okunur):
    python3 analiz.py liste
    python3 analiz.py ekle KIMLIK "Başlık" 2026-12-02 "Bir cümlelik özet" yazi.md
        (aynı KIMLİK varsa üzerine yazar; yazi.md sade Markdown: # / ## başlık, paragraf, **kalın**,
         - madde, 1. sıralı madde, | tablo |)
    python3 analiz.py sil KIMLIK
"""
import html
import json
import os
import re
import sys
from pathlib import Path

import dashcrypto
from elektra_api import load_env

DOSYA = Path(__file__).resolve().parent / "site_data" / "analizler.enc.json"


def parola():
    env = {**load_env(), **os.environ}
    pw = (env.get("DASH_PW_MANAGER") or env.get("DASH_PASSWORD") or "").strip()
    if not pw:
        sys.exit("DASH_PW_MANAGER yok (.env)")
    return pw


def oku(pw):
    if not DOSYA.exists():
        return []
    return json.loads(dashcrypto.decrypt_multi(json.loads(DOSYA.read_text()), pw)).get("analizler", [])


def yaz(liste, pw):
    DOSYA.parent.mkdir(parents=True, exist_ok=True)
    DOSYA.write_text(json.dumps(dashcrypto.encrypt_multi(
        json.dumps({"analizler": liste}, ensure_ascii=False), [pw])), encoding="utf-8")


def _satir_ici(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return s


def md_html(md):
    """Sade Markdown → HTML (başlık, paragraf, kalın, madde, sıralı madde, tablo)."""
    out, bloklar = [], re.split(r"\n\s*\n", md.strip())
    for b in bloklar:
        satirlar = [x.rstrip() for x in b.strip().splitlines() if x.strip()]
        if not satirlar:
            continue
        ilk = satirlar[0]
        if ilk.startswith("#"):
            n = min(len(ilk) - len(ilk.lstrip("#")), 4)
            out.append(f"<h{n + 1}>{_satir_ici(ilk.lstrip('#').strip())}</h{n + 1}>")
            if len(satirlar) > 1:
                out.append(md_html("\n".join(satirlar[1:])))
        elif ilk.startswith("|"):
            hucre = lambda x: [c.strip() for c in x.strip().strip("|").split("|")]
            bas, govde = hucre(satirlar[0]), [hucre(x) for x in satirlar[2:]]
            out.append("<div class='tw'><table><thead><tr>" + "".join(f"<th>{_satir_ici(c)}</th>" for c in bas)
                       + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{_satir_ici(c)}</td>" for c in r) + "</tr>"
                                                         for r in govde) + "</tbody></table></div>")
        elif all(x.lstrip().startswith("- ") for x in satirlar):
            out.append("<ul>" + "".join(f"<li>{_satir_ici(x.lstrip()[2:])}</li>" for x in satirlar) + "</ul>")
        elif all(re.match(r"\s*\d+\.\s", x) for x in satirlar):
            maddeler = [re.sub(r"^\s*\d+\.\s", "", x) for x in satirlar]
            out.append("<ol>" + "".join(f"<li>{_satir_ici(x)}</li>" for x in maddeler) + "</ol>")
        else:
            out.append(f"<p>{_satir_ici(' '.join(satirlar))}</p>")
    return "\n".join(out)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("liste", "ekle", "sil"):
        sys.exit(__doc__)
    pw = parola()
    liste = oku(pw)
    if sys.argv[1] == "liste":
        for a in liste:
            print(a["id"], a["tarih"], a["baslik"])
        return
    if sys.argv[1] == "sil":
        liste = [a for a in liste if a["id"] != sys.argv[2]]
    else:
        _, _, kimlik, baslik, tarih, ozet, dosya = sys.argv[:7]
        md = Path(dosya).read_text(encoding="utf-8")
        liste = [a for a in liste if a["id"] != kimlik] + [
            {"id": kimlik, "baslik": baslik, "tarih": tarih, "ozet": ozet, "html": md_html(md)}]
    liste.sort(key=lambda a: a["tarih"], reverse=True)
    yaz(liste, pw)
    print(f"{DOSYA.name}: {len(liste)} analiz")


if __name__ == "__main__":
    main()

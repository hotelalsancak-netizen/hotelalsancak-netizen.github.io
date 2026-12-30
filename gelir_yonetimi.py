"""Gelir Yönetimi — 1. adım: GÖRMEK (sahibi 30.12.2026: "IDeaS, Duetto, Atomize gibi bir program geliştirebilir
miyiz" → "evet başla").

Önümüzdeki 90 gecenin her biri için:
  - bu yıl şu an kaç oda satılı (OTB, "on the books"),
  - geçen yıl AYNI GÜN (bugün − 364 gün, aynı hafta günü; 24.12–06.01 arası aynı takvim günü) o gece için kaç oda satılıydı,
  - geçen yıl o gece sonunda kaç oda doldu,
  - son 7 günde o geceye kaç oda satıldı (bu yıl / geçen yıl aynı 7 gün),
  - Elektra'daki güncel Stüdyo fiyatı, kampanya / elle fiyat / yılbaşı / fuar notu.
Hiçbir fiyata dokunmaz. 2. adım (öneri) ve 3. adım (otomatik) bu tablonun üstüne kurulacak.

Kaynak: Elektra rezervasyonları (QA_HOTEL_RESERVATION). Her satır bir oda. Geçen yılın "aynı gün" sayısı,
o gün itibarıyla var olan rezervasyonlardan (CREATEDATE ≤ o gün, o gün iptal edilmemiş) yeniden kurulur;
silinen (Deleted) ve iptal tarihi bilinmeyen iptaller sayılmaz.
"""
import datetime as dt

import checks
import elektra_api as E
from checks import esc, PAGE, now_str, tr_g

ODA_SAYISI = 55
UFUK = 90
GERI_GUN = 60            # uzun konaklamalar: girişi bu kadar gün önce olan rezervasyonlar da geceyi kapsar
YIL = 364                # aynı hafta günü
FARK_ESIK = 5            # oda — bu kadar geride/önde olan gece renklenir
GUN_KISA = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")

# İzmir fuarları (rivahotelalsancak-web/araclar/fuar_takvimi.py, 2027) — gün, ay, bitiş gün, bitiş ay, ad
FUARLAR_2027 = [
    (19, 1, 22, 1, "IF Wedding Fashion"), (2, 2, 6, 2, "Agroexpo"), (17, 3, 21, 3, "İzfurnex"),
    (25, 3, 28, 3, "Pet İzmir"), (26, 3, 28, 3, "Optic World"), (13, 4, 16, 4, "Marble İzmir"),
    (16, 4, 25, 4, "İzkitap"), (16, 4, 2, 5, "İzmir Expo"), (1, 5, 5, 5, "MAST"), (26, 5, 29, 5, "Minex"),
    (26, 5, 30, 5, "IAAF"), (28, 5, 30, 5, "Jewellery Show"), (7, 9, 9, 9, "Interfresh"),
    (27, 9, 29, 9, "Fashion Prime"), (6, 10, 8, 10, "Logistech"), (3, 11, 5, 11, "Bridal Week"),
    (3, 11, 7, 11, "Motta"), (1, 12, 4, 12, "Horeca"),
]

CSS = """<style>
.gy-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin:14px 0 6px}
.gy-st{border:1px solid var(--line,#e5e7eb);border-radius:10px;padding:10px 12px}
.gy-st .n{font-size:22px;font-weight:700}.gy-st .l{font-size:12px;color:var(--mut,#6b7280)}
.gy-st .d{font-size:13px;font-weight:600}.gy-up{color:#15803d}.gy-dn{color:#b91c1c}
table.gy{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}
table.gy th{text-align:right;font-size:11px;font-weight:600;color:var(--mut,#6b7280);padding:6px 6px;border-bottom:1px solid var(--line,#e5e7eb);position:sticky;top:0;background:var(--bg,#fff)}
table.gy th:first-child,table.gy td:first-child,table.gy th.l,table.gy td.l{text-align:left}
table.gy td{text-align:right;padding:5px 6px;border-bottom:1px solid var(--line,#eef0f3);font-variant-numeric:tabular-nums;white-space:nowrap}
table.gy tr.hs td{border-top:2px solid var(--line,#d1d5db)}
table.gy tr.geri td{background:rgba(220,38,38,.07)}table.gy tr.ileri td{background:rgba(22,163,74,.07)}
table.gy td.f{font-weight:700}
.gy-bar{display:inline-block;width:70px;height:7px;border-radius:4px;background:var(--line,#e5e7eb);vertical-align:middle;margin-left:6px;position:relative;overflow:hidden}
.gy-bar i{position:absolute;left:0;top:0;bottom:0;background:#0e7490}
.gy-bar b{position:absolute;top:-2px;bottom:-2px;width:2px;background:#f59e0b}
.gy-not{font-size:11.5px;color:var(--mut,#6b7280);white-space:normal}
.gy-et{display:inline-block;font-size:10.5px;font-weight:700;border-radius:999px;padding:1px 7px;margin-right:3px}
.gy-k{background:#e0f2fe;color:#075985}.gy-e{background:#fef3c7;color:#92400e}.gy-y{background:#fce7f3;color:#9d174d}.gy-fu{background:#ede9fe;color:#5b21b6}
</style>"""


def gecen_yil(g):
    """Geçen yılın karşılığı: normalde aynı hafta günü (−364 gün); 24.12–06.01 tatil haftasında aynı takvim günü
    (yoksa 30.12, geçen yılın 31.12'siyle eşleşiyordu)."""
    if (g.month == 12 and g.day >= 24) or (g.month == 1 and g.day <= 6):
        try:
            return g.replace(year=g.year - 1)
        except ValueError:
            return g - dt.timedelta(days=365)
    return g - dt.timedelta(days=YIL)


def _gun(s):
    return dt.datetime.fromisoformat(str(s)[:19]) if s else None


def _gecerli_mi(x):
    return (x.get("ROOMTYPE") or "").strip().upper() != "SYSTEM ROOMTYPE" and int(x.get("NIGHT") or 0) > 0


def _kapsar(x, gece):
    ci, co = _gun(x.get("CHECKIN")), _gun(x.get("CHECKOUT"))
    return bool(ci and co) and ci.date() <= gece < co.date()


def _o_gun_var_mi(x, an):
    """Rezervasyon `an` itibarıyla satılmış ve iptal edilmemiş miydi?"""
    olus = _gun(x.get("CREATEDATE"))
    if not olus or olus > an:
        return False
    durum = str(x.get("RESSTATE") or "")
    if durum == "Deleted":
        return False
    if durum == "Cancelled":
        ip = _gun(x.get("CANCEL_DATE"))
        return bool(ip and ip > an)
    return True


def _satili(x):
    return str(x.get("RESSTATE") or "") not in ("Cancelled", "Deleted", "No Show")


def _fuar(gece):
    adlar = []
    for g1, a1, g2, a2, ad in FUARLAR_2027:
        try:
            bas, son = dt.date(gece.year, a1, g1), dt.date(gece.year, a2, g2)
        except ValueError:
            continue
        if bas <= gece <= son:
            adlar.append(ad)
    return adlar


def veri(env=None, bugun=None):
    """{gece: {...}} — sayfa ve ileride öneri motoru aynı veriyi kullanır."""
    bugun = bugun or checks.tr_bugun()
    son = bugun + dt.timedelta(days=UFUK - 1)
    ly_bugun = bugun - dt.timedelta(days=YIL)
    simdi = dt.datetime.combine(bugun, dt.time(23, 59, 59))
    bu = [x for x in E.fetch_reservations_between("CHECKIN", (bugun - dt.timedelta(days=GERI_GUN)).isoformat(),
                                                   son.isoformat(), env=env) if _gecerli_mi(x)]
    ly = [x for x in E.fetch_reservations_between("CHECKIN", (ly_bugun - dt.timedelta(days=GERI_GUN + 2)).isoformat(),
                                                   (son - dt.timedelta(days=YIL)).isoformat(), env=env) if _gecerli_mi(x)]
    yedi = simdi - dt.timedelta(days=7)
    # Güncel Stüdyo fiyatı (Elektra temel fiyat × kur); okunamazsa boş
    fiyat = {}
    try:
        import fiyat_bandi as FB
        e, envx = E.connect(env)
        hid = int(envx.get("ELEKTRA_HOTELID", E.DEFAULT_TENANT))
        kur = FB.elektra_kur(e, hid, bugun)
        stu = [rt for rt in FB.ODA if FB.ODA[rt][0][0] == "stu"]
        if kur and stu:
            for (d, rt), p in FB.elektra_fiyatlar(e, hid, bugun, son).items():
                if rt == stu[0] and p > 0:
                    fiyat[d] = round(p * kur)
    except Exception:
        pass
    out = {}
    for i in range(UFUK):
        g = bugun + dt.timedelta(days=i)
        gl = gecen_yil(g)
        an = dt.datetime.combine(bugun - (g - gl), dt.time(23, 59, 59))   # geçen yıl "bugün"ün karşılığı
        an7 = an - dt.timedelta(days=7)
        bu_k = [x for x in bu if _kapsar(x, g)]
        ly_k = [x for x in ly if _kapsar(x, gl)]
        out[g] = {
            "ly_gece": gl,
            "otb": sum(1 for x in bu_k if _satili(x)),
            "ly_ayni": sum(1 for x in ly_k if _o_gun_var_mi(x, an)),
            "ly_son": sum(1 for x in ly_k if _satili(x)),
            "p7": sum(1 for x in bu_k if _satili(x) and (_gun(x.get("CREATEDATE")) or simdi) > yedi),
            "ly_p7": sum(1 for x in ly_k if _o_gun_var_mi(x, an) and (_gun(x.get("CREATEDATE")) or an) > an7),
            "fiyat": fiyat.get(g),
            "kampanya": g in getattr(checks, "KAMPANYA", {}),
            "elle": (g, "stu") in checks.ELLE_FIYAT,
            "yilbasi": bool(checks.ozel_gece_ek(g)) if hasattr(checks, "ozel_gece_ek") else False,
            "fuar": _fuar(g),
        }
    return out


def _toplam(v, a, b):
    s = [r for i, (g, r) in enumerate(sorted(v.items())) if a <= i < b]
    return sum(r["otb"] for r in s), sum(r["ly_ayni"] for r in s), sum(r["ly_son"] for r in s)


def _yuzde(a, b):
    return f"{(a - b) / b * 100:+.0f}%" if b else ("yeni" if a else "—")


def build(env):
    bugun = checks.tr_bugun()
    v = veri(env, bugun)
    stats = []
    for ad, a, b in (("Önümüzdeki 7 gece", 0, 7), ("8–30. geceler", 7, 30), ("31–90. geceler", 30, 90)):
        otb, ly, lys = _toplam(v, a, b)
        cls = "gy-up" if otb >= ly else "gy-dn"
        stats.append(f"<div class='gy-st'><div class='l'>{esc(ad)} · satılı oda-gece</div><div class='n'>{otb}</div>"
                     f"<div class='d {cls}'>geçen yıl aynı gün {ly} · {_yuzde(otb, ly)}</div>"
                     f"<div class='l'>geçen yıl sonunda {lys} oldu</div></div>")
    satir, geri_30 = [], 0
    for i, (g, r) in enumerate(sorted(v.items())):
        fark = r["otb"] - r["ly_ayni"]
        if i < 30 and fark <= -FARK_ESIK:
            geri_30 += 1
        cls = "geri" if fark <= -FARK_ESIK else ("ileri" if fark >= FARK_ESIK else "")
        if g.weekday() == 0 and i:
            cls += " hs"
        etiket = ""
        if r["yilbasi"]:
            etiket += "<span class='gy-et gy-y'>yılbaşı</span>"
        if r["kampanya"]:
            etiket += "<span class='gy-et gy-k'>kampanya</span>"
        if r["elle"]:
            etiket += "<span class='gy-et gy-e'>elle fiyat</span>"
        etiket += "".join(f"<span class='gy-et gy-fu'>{esc(f)}</span>" for f in r["fuar"])
        doluluk = min(100, round(r["otb"] / ODA_SAYISI * 100))
        ly_isaret = min(100, round(r["ly_son"] / ODA_SAYISI * 100))
        fcls = "gy-up" if fark > 0 else ("gy-dn" if fark < 0 else "")
        fiy = (format(r["fiyat"], ",").replace(",", ".") + " ₺") if r["fiyat"] else "—"
        satir.append(
            f"<tr class='{cls.strip()}'><td>{g.day}.{g.month:02d} {GUN_KISA[g.weekday()]}</td>"
            f"<td class='f'>{r['otb']}<span class='gy-bar' title='turuncu çizgi: geçen yıl sonunda'>"
            f"<i style='width:{doluluk}%'></i><b style='left:{ly_isaret}%'></b></span></td>"
            f"<td>{r['ly_ayni']}</td><td class='f {fcls}'>{fark:+d}</td><td>{r['ly_son']}</td>"
            f"<td>{r['p7']} / {r['ly_p7']}</td>"
            f"<td>{fiy}</td>"
            f"<td class='l gy-not'>{etiket}</td></tr>")
    tablo = ("<div style='overflow-x:auto'><table class='gy'><thead><tr><th>Gece</th><th>Bu yıl satılı</th>"
             "<th>Geçen yıl aynı gün</th><th>Fark</th><th>Geçen yıl sonunda</th><th>Son 7 gün<br>bu yıl / geçen yıl</th>"
             "<th>Stüdyo fiyatı</th><th class='l'>Not</th></tr></thead><tbody>" + "".join(satir) + "</tbody></table></div>")
    lead = ("<p class='lead'>Her gece için <b>bugün kaç oda satılı</b> ve <b>geçen yıl bugün</b> (364 gün önce, aynı hafta günü) "
            "o gece için kaç oda satılıydı (yılbaşı haftasında aynı takvim günü). <b style='color:#b91c1c'>Kırmızı</b> satır: geçen yılın "
            f"{FARK_ESIK}+ oda gerisinde (kampanya düşünülür). <b style='color:#15803d'>Yeşil</b>: {FARK_ESIK}+ oda önünde "
            "(zam düşünülür). Çubuk doluluk; turuncu çizgi geçen yıl o gecenin sonunda ulaştığı doluluk. "
            "Bu sayfa hiçbir fiyatı değiştirmez — fiyat önerileri 2. adımda gelecek.</p>")
    body = CSS + lead + "<div class='gy-stats'>" + "".join(stats) + "</div>" + tablo
    return {"label": "Gelir Yönetimi", "count": geri_30, "count_label": "geride gece (30 gün)",
            "tone": "bad" if geri_30 else "ok",
            "sub": f"önümüzdeki 90 gece · geçen yılın aynı günüyle · {tr_g(bugun)}", "updated": now_str(),
            "html": PAGE("SATIŞ / GELİR YÖNETİMİ", "Gelir Yönetimi",
                         "bu yıl satılı oda ↔ geçen yıl aynı gün · son 7 gün satış · güncel fiyat", body)}

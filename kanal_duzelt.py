#!/usr/bin/env python3
"""Kanal eşitleme — her kanalda misafirin gördüğü fiyat Booking ile aynı kalsın, yalnız Elektra'dan.

Sahibi (16.11.2026): "senin görevin fark olmamasını sağlamak ... her gün panellere giremeyiz, Elektra'dan
bunu yapman lazım". ets_duzelt.py (Etstur, 13.11) bütün kanallara genişletildi; gece_duzelt.py'nin
(14–16.11) hatalarından ders alındı: obilet değişikliği saatlerce yansıtmadı, program her saat biraz daha
indirip −%14'e gitti; yakın gece okumaları (oda dolunca başka oda) güvenilmez.

Kaldıraç: Elektra "Kanal Fiyat Çarpanları" (HOTEL_CHANNELMANAGER_PRICING), kanal × oda tipi başına TEK uzun
satır (→ 31.03.2027). Uzun satırın içine tek gecelik satır eklenemez (Elektra yok sayar, 13.11 denendi);
o yüzden yalnız uzun satır. Yakın gecelerdeki (0–2 gün) kanalın kendi son dakika indirimi buradan
düzeltilmez; o, kanalın kendi panelindeki promosyondan kapatılır.

Her kanal × oda türü için (yarım saatte bir, fiyat-bandi.yml):
  1. Okumalar: son TAZE_SAAT, bugün+YAKIN_GUN … +UFUK_GUN geceleri, satırın değeri en son değiştikten
     BEKLE_DK sonra alınmış. Oran = görülen ÷ Elektra'nın o geceki TL fiyatı (Booking'in gösterdiği).
     En az EN_AZ_OKUMA okuma, en az 2 ayrı gece. Ortanca.
  2. |oran − 1| ≤ ESIK → hedefte, dokunma.
  3. YANIT DENETİMİ: satır son 48 saatte değiştiyse, değişiklikten önceki okumaların oranıyla kıyasla;
     oran beklenen yönde beklenen yolun yarısı kadar bile gitmediyse kanal yansıtmıyor demektir → dokunma.
  4. Yeni % = (1 + eski%) ÷ oran − 1; bir adımda en fazla ADIM puan; [ALT, UST] içinde.
  5. Satır güncellenir (yoksa eklenir), kanal önbelleği temizlenir (resetcache), oda yeniden gönderilir.
Hiçbir satır silinmez. --kuru: yazmadan göster. --kanal: yalnız biri.

Yakın geceler (08.12.2026, yakin_duzelt): bugün..bugün+2 için son 2 okuma Booking'den aynı yönde ±ESIK sapıyorsa
o kanal × odada uzun satır bugün+3'ten başlatılır ve o geceler tek günlük satırla düzeltilir (uzun satırın
en çok YAKIN_TAVAN puan üstüne, hiçbir zaman altına değil). Gerekmedikçe Elektra'ya istek atmaz.
"""
import argparse
import datetime as dt
import json
import statistics
import sys
import time

import requests

import checks
import elektra_api as E
import fiyat_bandi as FB

# panel anahtarı → (ad, CHANNELMANAGERID, HOTELCHANNELMANAGERID, okumada hariç oda türleri, okuma çarpanı)
KANALLAR = {
    "booking":        ("Booking", 12, 23670, ("sui",), 1.0),      # Suit okuması 3 kişilik (×1,05)
    "hotels":         ("Expedia", 10, 23672, (), 0.9),            # trivago üye OLMAYAN fiyatı gösterir
    "etstur":         ("Etstur", 147, 50099, (), 1.0),
    "trip":           ("Trip.com", 211, 59988, (), 1.0),   # 31.12.2026: Elektra Trip'i "Ctripv2"ye taşıdı (eski 72/59207 pasif)           # 23.12 sahibi "neden 3500 Trip'te yok": hedef trivago'da görünen fiyat (eski 0,9 Trip'i %10+ pahalı tutuyordu)
    "obilet":         ("obilet", 153, 57720, (), 1.0),
    "enuygun":        ("Enuygun", 136, 40136, ("sui",), 1.0),     # Suit okuması 4 kişilik (×1,10)
    "jolly":          ("Jollytur", 83, 38893, (), 1.0),
    "tatilbudur":     ("TatilBudur", 107, 24784, (), 1.0),
    "tatilsepeticom": ("Tatilsepeti", 78, 24226, (), 1.0),
    "inhores":        ("Inhores", 103, 52621, ("sui",), 1.0),  # 08.12 açıldı; Suit eşleşmesi yok. Okuma gelince eşitlenir
}
# Sahibi (21.11.2026): "booking ve expedia 3800 civarında çünkü %20 üye indirimi ve kampanya var, bunlara
# dokunmayalım; geri kalan tüm kanallar 4000 bandında olsun." Okumaları panoda kalır, satırları yazılmaz.
DOKUNMA = ("booking", "hotels")
RATETYPE = 44257
SON = dt.date(2027, 3, 31)
ESIK = 0.025
ADIM = 4.0                # puan — bir çalışmada en fazla bu kadar değişir
ALT, UST = -15.0, 25.0          # üst 15→25 (21.11): Trip iade edilemez planı uygulamada hedefin altına iniyordu
# 02.01.2027: Trip Ocak'ta kendi indirimlerini büyüttü; +%25'te bile Stüdyo hedefin ~%14 altında (3.265 / 3.800).
# Kanal bazında daha yüksek tavan; Trip indirimi kalkarsa program fiyatı birkaç saatte geri indirir.
UST_KANAL = {"trip": 45.0}
TAZE_SAAT = 8
YAKIN_GUN = 3
UFUK_GUN = 60
EN_AZ_OKUMA = 3
BEKLE_DK = 30
ODALAR = ("stu", "sup", "dlx", "sui")
# Fiyat listesi değişince kanallar yeni fiyatı saatler içinde alır (trivago uzak tarihleri daha geç); o arada
# okumalar sahte "ucuz" çıkar ve çarpan boşuna oynar (02.12: Jolly 5.12'de hâlâ eski Cumartesi 3.302).
LISTE_DEGISIM = [dt.datetime(2026, 12, 2, 12, 0), dt.datetime(2026, 12, 4, 12, 0), dt.datetime(2026, 12, 4, 14, 0),
                 dt.datetime(2026, 12, 7, 12, 0), dt.datetime(2026, 12, 16, 14, 0), dt.datetime(2026, 12, 18, 12, 0),
                 dt.datetime(2026, 12, 20, 9, 0), dt.datetime(2026, 12, 21, 13, 10), dt.datetime(2027, 1, 1, 0, 0)]   # 07.12: Aralık eski liste; 01.01 Ocak listesi   # 04.12: Cuma hafta içi fiyatı   # yeni liste girişleri (İstanbul saati)
LISTE_BEKLE_SAAT = 12


def satirlar(e, hid, kanal):
    r = e._post("Select/HOTEL_CHANNELMANAGER_PRICING",
                {"Object": "HOTEL_CHANNELMANAGER_PRICING",
                 "Where": [{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "CHANNELID", "Operator": "=", "Value": kanal}], "Select": [],
                 "Paging": {"ItemsPerPage": 1000, "Current": 1}},   # yoksa yalnız 10 satır döner
                action_name="Select")
    return ((r or {}).get("ResultSets") or [[]])[0]


def gecmis(e, hid, satir):
    """[(İstanbul zamanı 'YYYY-AA-GG SS:DD', %)] — yalnız değerin değiştiği kayıtlar. Okunamazsa None."""
    if not satir:
        return []
    for _ in range(3):
        try:
            r = e._post("GetLog/HOTEL_CHANNELMANAGER_PRICING",
                        {"Object": "HOTEL_CHANNELMANAGER_PRICING", "PrimaryKey": satir["ID"], "Tenant": hid},
                        action_name="GetLog")
            break
        except Exception:
            time.sleep(5)
    else:
        return None
    out, onceki = [], object()
    for t, body in sorted((x.get("LOGTIMEUTC", ""), x.get("BODY") or "{}")
                          for x in ((r or {}).get("ResultSets") or [[]])[0]):
        try:
            y = float(json.loads(body).get("WEEKDAYPERCENT") or 0)
        except (ValueError, TypeError):
            continue
        if y != onceki:
            tr = dt.datetime.strptime(t[:16], "%Y-%m-%d %H:%M") + dt.timedelta(hours=3)
            out.append((tr.strftime("%Y-%m-%d %H:%M"), y))
            onceki = y
    return out


def kaydet(e, r):
    islem = "Update" if "ID" in r else "Insert"
    x = e._post(f"{islem}/HOTEL_CHANNELMANAGER_PRICING",
                {"Object": "HOTEL_CHANNELMANAGER_PRICING", "Row": r}, action_name=islem)
    if not (x or {}).get("Success"):
        raise E.ElektraError(f"HOTEL_CHANNELMANAGER_PRICING {islem} {r}: {x}")


def gonder(e, hid, kanal, hcm, rt, a, b):
    while a <= b:
        s = min(b, a + dt.timedelta(days=89))
        p = {"FROM": a.isoformat(), "TO": s.isoformat(), "ROOMTYPEID": rt, "RATETYPEID": RATETYPE,
             "CHANNELMANAGERID": kanal, "HOTELCHANNELMANAGERID": hcm, "WHATTOREFRESH": 1, "HOTELID": hid}
        for o in ("SP_RESEND_HOTEL_ROOMTYPE_AVAILABILITY", "SP_RESEND_CHANGE_COMMAND"):
            e._post("Execute/" + o, {"Object": o, "Parameters": p}, action_name="Execute")
        a = s + dt.timedelta(days=1)


def calistir(e, hid, anahtar, bugun, simdi, fiyat, gozlem, kuru, zorla=False):
    ad, kanal, hcm, haric, okuma_kat = KANALLAR[anahtar]
    rows = satirlar(e, hid, kanal)
    ilk, son_gece = bugun + dt.timedelta(days=YAKIN_GUN), bugun + dt.timedelta(days=UFUK_GUN)
    okuma = {}   # oda türü → [(zaman, gece, oran)]
    # 02.12.2026: oran, AYNI saatte AYNI gece okunan Booking fiyatına göre (sahibinin kuralı "Booking ile aynı").
    # Eskiden Elektra'nın BUGÜNKÜ fiyatına bölünüyordu: liste +500 TL değişince sabahki eski okumalar sahte
    # "çok ucuz" çıktı, yanıt denetimi de "kanal yansıtmadı" deyip Etstur'u −%3'te bıraktı.
    booking = {(g.get("zaman", "")[:13], g.get("tarih"), g.get("oda")): g.get("fiyat")
               for g in gozlem if g.get("kanal") == "booking" and g.get("fiyat")}
    taze = (simdi - dt.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M")
    for g in gozlem:
        d, k, f, z = checks.pdate(g.get("tarih")), g.get("oda", "stu"), g.get("fiyat"), g.get("zaman", "")
        if g.get("kanal") != anahtar or k not in ODALAR or k in haric or not f or not d or not ilk <= d <= son_gece:
            continue
        if (d, k) in checks.ELLE_FIYAT:
            continue
        if not zorla and any(t <= dt.datetime.strptime(z[:16], "%Y-%m-%d %H:%M") < t + dt.timedelta(hours=LISTE_BEKLE_SAAT)
                             for t in LISTE_DEGISIM):
            continue
        p = fiyat.get((d, FB.ODA_TIPLERI[k][0][0]))
        if p:
            # Trip'in kendi sayfası da bilgisayar fiyatını gösterir; uygulamadaki %10 orada da yok (21.11)
            kat = okuma_kat if ("trivago" in str(g.get("kaynak", "")) or anahtar == "trip") else 1.0
            bk = booking.get((z[:13], g.get("tarih"), k)) if "sui" not in KANALLAR["booking"][3] or k != "sui" else None
            if bk:
                okuma.setdefault(k, []).append((z, d, f * kat / bk))
            elif z >= taze and all(z[:16] >= (t + dt.timedelta(hours=LISTE_BEKLE_SAAT)).strftime("%Y-%m-%d %H:%M")
                                   for t in LISTE_DEGISIM):
                # Booking eşi yok (Suit): yalnız taze okuma, Elektra'nın bugünkü fiyatıyla (liste değişiminden sonra)
                okuma.setdefault(k, []).append((z, d, f * kat / (p * FB.KUR)))
    sinir = (simdi - dt.timedelta(hours=TAZE_SAAT)).strftime("%Y-%m-%d %H:%M")
    degisen = []
    for k in ODALAR:
        tipler = [rt for rt, _ in FB.ODA_TIPLERI[k]]
        uzun = {}
        for s in rows:
            if s["ROOMTYPEID"] in tipler and str(s["TODATE"])[:10] == SON.isoformat() \
                    and str(s["FROMDATE"])[:10] < str(s["TODATE"])[:10]:
                uzun[s["ROOMTYPEID"]] = s
        s0 = uzun.get(tipler[0])
        cur = float(s0["WEEKDAYPERCENT"]) if s0 else 0.0
        gc = gecmis(e, hid, s0)
        if gc is None:
            print(f"{ad} {k}: değişiklik kaydı okunamadı · dokunmadım")
            continue
        t_deg = gc[-1][0] if gc else ""      # satırın değerinin en son değiştiği (ya da eklendiği) an
        t_bas = ((dt.datetime.strptime(t_deg, "%Y-%m-%d %H:%M") + dt.timedelta(minutes=BEKLE_DK))
                 .strftime("%Y-%m-%d %H:%M") if t_deg else "")
        sonra = [x for x in okuma.get(k, []) if x[0] >= sinir and x[0] > t_bas]
        if len(sonra) < EN_AZ_OKUMA or len({x[1] for x in sonra}) < 2:
            print(f"{ad} {k}: %{cur:g} · yeterli yeni okuma yok ({len(sonra)})")
            continue
        oran = statistics.median(x[2] for x in sonra)
        if abs(oran - 1) <= ESIK:
            print(f"{ad} {k}: %{cur:g} · görülen÷Booking {oran:.3f} → hedefte")
            continue
        # Yanıt denetimi: son değişiklik kanalda karşılık buldu mu?
        if not zorla and len(gc) >= 2 and t_deg >= (simdi - dt.timedelta(hours=48)).strftime("%Y-%m-%d %H:%M"):
            v_once = gc[-2][1]
            t_once = (dt.datetime.strptime(t_deg, "%Y-%m-%d %H:%M") - dt.timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
            once = [x[2] for x in okuma.get(k, []) if t_once <= x[0] < t_deg]
            if len(once) >= 2:
                r0 = statistics.median(once)
                bek = r0 * (1 + cur / 100) / (1 + v_once / 100)
                if abs(bek - r0) > 0.01 and (oran - r0) / (bek - r0) < 0.5:
                    print(f"{ad} {k}: %{cur:g} · görülen÷Booking {oran:.3f} ama son değişiklik ({t_deg}, "
                          f"%{v_once:g}→%{cur:g}) kanala yansımadı (önce {r0:.3f}, beklenen {bek:.3f}) · bekliyorum")
                    continue
        hedef = ((1 + cur / 100) / oran - 1) * 100
        yeni = round(max(ALT, min(UST_KANAL.get(anahtar, UST), max(cur - ADIM, min(cur + ADIM, hedef)))), 2)
        print(f"{ad} {k}: %{cur:g} · {len(sonra)} okuma, görülen÷Booking {oran:.3f} → %{yeni:g}"
              + (f" (tam düzeltme %{hedef:.1f}, adım sınırı)" if abs(yeni - hedef) > 0.05 else ""))
        if abs(yeni - cur) < 0.5:
            continue
        for rt in tipler:
            s = uzun.get(rt)
            if s:
                # geçmişte başlayan satırın başlangıcı bugüne çekilir; yoksa Elektra "Past date cannot be changed" der (21.11)
                bas = max(bugun, dt.date.fromisoformat(str(s["FROMDATE"])[:10]))
                r = {k2: s[k2] for k2 in ("ID", "HOTELID", "CHANNELID", "ROOMTYPEID", "AVAILABILITYOFFSET")}
                r.update(FROMDATE=bas.isoformat(), TODATE=SON.isoformat(), WEEKDAYPERCENT=yeni,
                         WEEKENDPERCENT=yeni, WEEKDAYAMOUNT=0, WEEKENDAMOUNT=0)
            else:
                # uzun satır, bugünden ve bu oda tipinin tek günlük satırlarından sonra başlar (çakışırsa Elektra yok sayar)
                gunler = [dt.date.fromisoformat(str(x["FROMDATE"])[:10]) for x in rows
                          if x["ROOMTYPEID"] == rt and str(x["FROMDATE"])[:10] == str(x["TODATE"])[:10]
                          and str(x["TODATE"])[:10] >= bugun.isoformat()]
                bas = max([bugun] + [g + dt.timedelta(days=1) for g in gunler])
                r = {"HOTELID": hid, "CHANNELID": kanal, "ROOMTYPEID": rt, "FROMDATE": bas.isoformat(),
                     "TODATE": SON.isoformat(), "WEEKDAYPERCENT": yeni, "WEEKENDPERCENT": yeni,
                     "WEEKDAYAMOUNT": 0, "WEEKENDAMOUNT": 0, "AVAILABILITYOFFSET": 0}
            degisen.append((r, rt, max(bas, bugun)))
    if not degisen or kuru:
        return
    for r, _, _ in degisen:
        kaydet(e, r)
    requests.get(f"https://channelmanager.elektraweb.com/booking?hotelId={hid}&action=resetcache"
                 "&resetCacheByHotel=true", headers={"Authorization": e.token}, timeout=60)
    for _, rt, bas in degisen:
        gonder(e, hid, kanal, hcm, rt, bas, SON)
    print(f"   {ad}: {len(degisen)} satır yazıldı, yeniden gönderildi")


# ---- Yakın geceler (bugün, yarın, öbür gün) — 08.12.2026 sahibi: "elektradan otomatik fiyatı yükselt" ----
# Uzun satır bütün geceleri birlikte oynatır; Etstur 08.12 sabah bu gece/yarın için kendi fiyatını %4 indirdi
# (ileri geceler hedefteydi), TatilBudur/obilet yakın gecelerde hep ~%4,5 ucuz. Çözüm: o kanal × oda için uzun
# satırın başlangıcı bugün+3'e çekilir, bugün..bugün+2 gece gece TEK GÜNLÜK satırla yazılır (uzun satırın İÇİNE
# tek günlük satır konamaz, Elektra yok sayar — 13.11). Yapı kendi kendine tutarlı kalır: tek günlükler
# [X−3, X−1], uzun satır [X, 31.03]; program hiç çalışmasa da boşluk oluşmaz. Yalnız GEREKİNCE yazar.
YAKIN_TAZE_SAAT = 3      # yalnız son 3 saatin okumaları
YAKIN_ARDISIK = 2        # aynı gece için son 2 okuma aynı yönde sapmalı (oda dolunca başka oda okunabilir)
YAKIN_TAVAN = 10.0       # puan — tek günlük satır uzun satırın en fazla bu kadar üstüne çıkar
# 28.12.2026: Jolly (ve onu birebir gösteren obilet) aynı gün kendi %20'sini uyguluyor, uzak geceler ise pahalı →
# uzun satır −15'te, yakın gece +10 tavanı yetmiyordu (bu gece 3.325). Kanal bazında daha yüksek tavan.
YAKIN_TAVAN_KANAL = {"jolly": 20.0, "obilet": 20.0}


def yakin_duzelt(e, hid, anahtar, bugun, simdi, gozlem, kuru, zorla=False):
    ad, kanal, hcm, haric, okuma_kat = KANALLAR[anahtar]
    geceler = [bugun + dt.timedelta(days=i) for i in range(YAKIN_GUN)]
    booking = {(g.get("zaman", "")[:13], g.get("tarih"), g.get("oda")): g.get("fiyat")
               for g in gozlem if g.get("kanal") == "booking" and g.get("fiyat")}
    bk_liste = {}
    for g in gozlem:
        if g.get("kanal") == "booking" and g.get("fiyat") and "trivago" not in str(g.get("kaynak", "")):
            bk_liste.setdefault((g.get("tarih"), g.get("oda", "stu")), []).append((g.get("zaman", ""), g["fiyat"]))
    taze = (simdi - dt.timedelta(hours=YAKIN_TAZE_SAAT)).strftime("%Y-%m-%d %H:%M")
    okuma = {}   # (oda, gece) → [(zaman, oran)]
    for g in gozlem:
        d, k, f, z = checks.pdate(g.get("tarih")), g.get("oda", "stu"), g.get("fiyat"), g.get("zaman", "")
        if g.get("kanal") != anahtar or k not in ODALAR or k in haric or not f or d not in geceler or z < taze:
            continue
        if (d, k) in checks.ELLE_FIYAT or (k == "sui" and "sui" in KANALLAR["booking"][3]):
            continue
        if not zorla and any(t <= dt.datetime.strptime(z[:16], "%Y-%m-%d %H:%M") < t + dt.timedelta(hours=LISTE_BEKLE_SAAT)
                             for t in LISTE_DEGISIM):
            continue
        bk = booking.get((z[:13], g.get("tarih"), k))
        if not bk:
            # o saatte Booking okunamadıysa (08.12 12:30) ±3 saat içindeki en yakın Booking okuması
            yakin = [(abs((dt.datetime.strptime(bz[:16], "%Y-%m-%d %H:%M")
                           - dt.datetime.strptime(z[:16], "%Y-%m-%d %H:%M")).total_seconds()), bf)
                     for bz, bf in bk_liste.get((g.get("tarih"), k), [])]
            yakin = [x for x in yakin if x[0] <= YAKIN_TAZE_SAAT * 3600]
            bk = min(yakin)[1] if yakin else None
        if bk:
            kat = okuma_kat if ("trivago" in str(g.get("kaynak", "")) or anahtar == "trip") else 1.0
            okuma.setdefault((k, d), []).append((z, f * kat / bk))
    # Önce API'siz ön eleme: hiçbir yakın gecede son 2 okuma aynı yönde sapmıyorsa Elektra'ya hiç sorma.
    aday = {}
    for (k, d), xs in okuma.items():
        xs.sort()
        son = [o for _, o in xs[-YAKIN_ARDISIK:]]
        if len(son) == YAKIN_ARDISIK and (all(o < 1 - ESIK for o in son) or all(o > 1 + ESIK for o in son)):
            aday[(k, d)] = xs
    if not aday:
        return
    rows = satirlar(e, hid, kanal)
    yaz_l, gonderilecek = [], set()
    for k in ODALAR:
        hedef_g = {d: xs for (k2, d), xs in aday.items() if k2 == k}
        if not hedef_g:
            continue
        for rt in [rt for rt, _ in FB.ODA_TIPLERI[k]]:
            uzun = next((s for s in rows if s["ROOMTYPEID"] == rt and str(s["TODATE"])[:10] == SON.isoformat()
                         and str(s["FROMDATE"])[:10] < str(s["TODATE"])[:10]), None)
            u_pct = float(uzun["WEEKDAYPERCENT"]) if uzun else 0.0
            tek = {dt.date.fromisoformat(str(s["FROMDATE"])[:10]): s for s in rows
                   if s["ROOMTYPEID"] == rt and str(s["FROMDATE"])[:10] == str(s["TODATE"])[:10]}
            u_bas = dt.date.fromisoformat(str(uzun["FROMDATE"])[:10]) if uzun else None
            plan = {}   # gece → yeni %
            for d, xs in sorted(hedef_g.items()):
                s1 = tek.get(d)
                if s1 is not None and (u_bas is None or d < u_bas):
                    cur = float(s1["WEEKDAYPERCENT"])
                    gc = gecmis(e, hid, s1)
                    t_deg = gc[-1][0] if gc else ""
                elif uzun is not None and u_bas <= d:
                    cur = u_pct
                    gc = gecmis(e, hid, uzun)
                    t_deg = gc[-1][0] if gc else ""
                else:
                    cur, t_deg = 0.0, ""
                t_bas = ((dt.datetime.strptime(t_deg, "%Y-%m-%d %H:%M") + dt.timedelta(minutes=BEKLE_DK))
                         .strftime("%Y-%m-%d %H:%M") if t_deg else "")
                son = [o for z, o in xs if z > t_bas][-YAKIN_ARDISIK:]
                if len(son) < YAKIN_ARDISIK or not (all(o < 1 - ESIK for o in son) or all(o > 1 + ESIK for o in son)):
                    print(f"{ad} {k} {d:%d.%m}: yakın gece · değişiklikten sonra yeterli okuma yok, bekliyorum")
                    continue
                oran = son[-1]
                # Yanıt denetimi: bu gece zaten uzun satırın üstüne çıkarıldıysa ve değişiklikten önceki okumalara
                # göre fiyat beklenen yönde yarı yol bile gitmediyse kanal yansıtmıyor (ör. trivago'daki TatilBudur
                # okuması aslında Etstur'un sattığı oda) → bir daha yükseltme, bekle.
                if cur > u_pct + 0.5 and t_deg and not zorla:
                    once = [o for z, o in xs if z < t_deg][-YAKIN_ARDISIK:]
                    if once:
                        r0 = statistics.median(once)
                        onceki_pct = gc[-2][1] if len(gc) >= 2 else u_pct
                        bek = r0 * (1 + cur / 100) / (1 + onceki_pct / 100)
                        if abs(bek - r0) > 0.01 and (oran - r0) / (bek - r0) < 0.5:
                            print(f"{ad} {k} {d:%d.%m}: yakın gece · %{cur:g} yazıldı ama kanala yansımadı "
                                  f"(önce {r0:.3f}, şimdi {oran:.3f}, beklenen {bek:.3f}) · bir daha yükseltmiyorum")
                            continue
                tavan = YAKIN_TAVAN_KANAL.get(anahtar, YAKIN_TAVAN)
                yeni = round(max(u_pct, min(u_pct + tavan, UST_KANAL.get(anahtar, UST), ((1 + cur / 100) / oran - 1) * 100)), 2)
                if abs(yeni - cur) < 0.5 or (oran < 1 and yeni < cur):   # hâlâ ucuzken asla indirme (28.12)
                    continue
                print(f"{ad} {k} {d:%d.%m}: yakın gece · görülen÷Booking {oran:.3f} · %{cur:g} → %{yeni:g}")
                plan[d] = yeni
            if not plan:
                continue
            # uzun satır yakın gecelerin içindeyse başlangıcını bugün+3'e çek; aradaki geceler tek günlük olur
            if uzun is not None and u_bas <= geceler[-1]:
                r = {k2: uzun[k2] for k2 in ("ID", "HOTELID", "CHANNELID", "ROOMTYPEID", "AVAILABILITYOFFSET")}
                r.update(FROMDATE=(geceler[-1] + dt.timedelta(days=1)).isoformat(), TODATE=SON.isoformat(),
                         WEEKDAYPERCENT=u_pct, WEEKENDPERCENT=u_pct, WEEKDAYAMOUNT=0, WEEKENDAMOUNT=0)
                yaz_l.append(r)
                kapsa = [d for d in geceler if d >= u_bas]
            else:
                kapsa = []
            for d in geceler:
                if d not in plan and d not in kapsa:
                    continue
                pct = plan.get(d, u_pct)
                s1 = tek.get(d)
                if s1 is not None:
                    r = {k2: s1[k2] for k2 in ("ID", "HOTELID", "CHANNELID", "ROOMTYPEID", "AVAILABILITYOFFSET")}
                else:
                    r = {"HOTELID": hid, "CHANNELID": kanal, "ROOMTYPEID": rt, "AVAILABILITYOFFSET": 0}
                r.update(FROMDATE=d.isoformat(), TODATE=d.isoformat(), WEEKDAYPERCENT=pct, WEEKENDPERCENT=pct,
                         WEEKDAYAMOUNT=0, WEEKENDAMOUNT=0)
                yaz_l.append(r)
            gonderilecek.add(rt)
    if not yaz_l or kuru:
        return
    for r in yaz_l:          # sıra önemli: önce uzun satır kısalır, sonra tek günlükler eklenir
        kaydet(e, r)
    requests.get(f"https://channelmanager.elektraweb.com/booking?hotelId={hid}&action=resetcache"
                 "&resetCacheByHotel=true", headers={"Authorization": e.token}, timeout=60)
    for rt in gonderilecek:
        gonder(e, hid, kanal, hcm, rt, bugun, geceler[-1] + dt.timedelta(days=1))
    print(f"   {ad}: yakın geceler {len(yaz_l)} satır yazıldı, yeniden gönderildi")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kuru", action="store_true")
    ap.add_argument("--kanal", choices=sorted(KANALLAR))
    ap.add_argument("--zorla", action="store_true", help="yanıt denetimini ve liste beklemesini atla (elle, tek kanal)")
    a = ap.parse_args()
    e, env = E.connect()
    hid = int(env.get("ELEKTRA_HOTELID", E.DEFAULT_TENANT))
    simdi = dt.datetime.now(FB.ZoneInfo("Europe/Istanbul")).replace(tzinfo=None)
    bugun = simdi.date()
    FB.KUR = FB.elektra_kur(e, hid, bugun)
    if not FB.KUR:
        print("kur okunamadı; dokunmadım")
        return
    fiyat = FB.elektra_fiyatlar(e, hid, bugun, bugun + dt.timedelta(days=UFUK_GUN))
    gozlem = checks.fiyat_tum_gozlemler()
    for k in ([a.kanal] if a.kanal else [k for k in KANALLAR if k not in DOKUNMA]):
        try:
            calistir(e, hid, k, bugun, simdi, fiyat, gozlem, a.kuru, a.zorla and bool(a.kanal))
        except Exception as ex:      # biri bozulursa öbürleri yine çalışsın
            print(f"{k}: HATA {ex}")
        try:
            yakin_duzelt(e, hid, k, bugun, simdi, gozlem, a.kuru, a.zorla and bool(a.kanal))
        except Exception as ex:
            print(f"{k} yakın geceler: HATA {ex}")


if __name__ == "__main__":
    sys.exit(main())

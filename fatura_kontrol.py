"""
Gelmeyen Faturalar (Muhasebe, yalnız yönetim) — parası bankadan çıkmış ama faturası/fişi gelmemiş ödemeler, ay ay.

Sahibi 31.12.2026: "11 Eylül'de şirket kartıyla fritöz aldım (PayTR / 724 Mutfak, 7.744,51 ₺), firma faturayı
kesmemiş; fritöz bozulup arayınca öğrendim. Kesilmeyen faturaları aylık kontrol eden bir sayfa istiyorum. Sen
faturanın gelmediğini göster yeter." → İşaretleme/takip YOK; belge Elektra'ya düşünce satır kendiliğinden kalkar.

Nasıl çalışır:
- ÖDEME  = 102 (banka) hesabından çıkan para; karşı hesabı 195 (iş avansı) ya da 320 (satıcılar). Muhasebeci kart
  alışverişini 195'e yazar, belgesi gelince aynı hesaptan düşer.
- BELGE  = alış faturaları (QA_EASYPMS_EINVOICE_ALL, BUYINGSELLING=1 — e-faturalar Elektra'ya kendiliğinden düşer,
  muhasebeci işlemeden de görünür) + 195/320'ye işlenmiş fiş, makbuz ve elle girilmiş faturalar.
- Eşleşme tutarla yapılır; tarih ve satıcı adı hangi belgenin hangi ödemeye ait olduğunu seçer. Bir belge yalnız bir
  ödemeyi kapatır. İade edilen ödeme listeden düşer.
- Parça parça ödenen satıcılarda ödeme–fatura birebir değildir: ödemeler, aynı satıcının kalan belgeleri toplamından
  eskiden yeniye düşülür; yetmeyen kısım listede kalır.
"""
import datetime as dt
import re
from collections import defaultdict
from functools import lru_cache
from itertools import combinations

MUHTELIF = "320.00207"
_TR = str.maketrans("ÇĞİIÖŞÜçğıöşüâîû", "CGIIOSUcgiosuaiu")


def num(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def gun(x):
    try:
        return dt.date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def duz(s):
    return re.sub(r"[^A-Z0-9 ]+", " ", str(s or "").translate(_TR).upper())


# Satıcı adında ayırt edici olmayan sözcükler (şirket türü, banka kalıbı, ödeme altyapısı)
_DOLGU = set("""LTD STI SAN TIC AS A S VE SANAYI TICARET LIMITED SIRKETI ANONIM SIRKET ISLETMELERI ISLETMESI HIZMETLERI HIZM HIZMET
 GIDA INSAAT INS TURIZM TUR TURZ PAZARLAMA PAZ MAGAZACILIK MAGAZALARI MAG MAGAZA ITHALAT IHRACAT URUNLERI MALZEMELERI MALZ NOLU ALIS
 FATURASI FIS NO FT FATURA MAKBUZ XXXX 2223 TEMASSIZ POS ODEMESI ODEMESIDIR ODEME ODENEN KIS MBL HAV FAST EFT PAYTR OD PAYU IYZICO
 IYZI SIPAY PARAM CRAFTGATE QNBPAY COM TR ONLINE ALISVERIS IZMIR ALSANCAK SUBE SB PERAKENDE ELEKTRONIK TEKNOLOJI BILISIM KOZMETIK
 TEKSTIL ISTANBUL TURKEY TURKIYE YENI GENEL MERKEZ KREDI KART KARTI BEDELI MASRAFI KUZEY GUNEY GRUP GROUP MARKET OTEL HOTEL
 RESTAURANT RESTORAN PETROL AKARYAKIT SAGLIK YAPI KURU TEMIZLEME TEMIZLIK MALZEME ENDUSTRIYEL MUTFAK EKIPMANLARI SISTEMLERI
 MAKINA MAKINE KIMYA DAYANIKLI TUKETIM MOBIL OHT PETR TAAHHUT TAAH ELKT ELEKT ELK TEM MUH MUHENDISLIK KONTROL ISLERI FATURA TAHSILAT ELEKTRIK ISTASYONU NOLU HIZMETI ALIM BAKIYEYE ISTINADEN""".split())

# Bankadaki ad ile faturadaki unvan bambaşka olabiliyor (bilinen markalar)
_TAKMA = [("TURNA", "TRIPENIA"), ("TRCELL", "TURKCELL"), ("SUPERONLINE", "TURKCELL"), ("MONEYPAY", "MIGROS"), ("TALATPASA M", "MIGROS"),
          ("MACFIT", "MARS SPOR"), ("SUPPLEMENTLE", "DIKEY VITAMIN"), ("IZMIR SU", "IZSU"), ("IKEA", "MAPA MOBILYA"), ("ZARA", "ITX"),
          ("MASSIMO", "ITX"), ("DEFREITAS", "ANTHROPIC"), ("IZMIR TICA", "TICARET ODASI"), ("KONAK BEL", "BELEDIYESI"), ("E FINANS", "QNB EFINANS")]


@lru_cache(maxsize=20000)
def sozler(s):
    d = duz(s)
    d += "".join(" " + y for x, y in _TAKMA if x in d)
    return {w for w in d.split() if len(w) >= 3 and w not in _DOLGU and not w.isdigit()}


def _tek_harf(x, y):
    """Bir harf farklı / eksik / fazla mı? (ÇİFÇİ–ÇİFTÇİ)"""
    if len(x) == len(y):
        return len(x) >= 6 and sum(p != q for p, q in zip(x, y)) == 1
    k, u = (x, y) if len(x) < len(y) else (y, x)
    return any(u[:i] + u[i + 1:] == k for i in range(len(u)))


@lru_cache(maxsize=200000)
def _onek(s):
    return frozenset(w[:3] for w in sozler(s))          # benzer iki sözün ilk 3 harfi hep aynıdır → hızlı eleme


def ad_benzer(a, b):
    return not _onek(a).isdisjoint(_onek(b)) and _benzer(a, b)


@lru_cache(maxsize=200000)
def _benzer(a, b):
    """İki satıcı adı aynı firmayı mı anlatıyor? Banka adı keser (MIGROSO, HEPSIPAY), elle girişte harf kayar (…GÖR/…GÜR)."""
    for x in sozler(a):
        for y in sozler(b):
            n = min(len(x), len(y))
            if x == y or (n >= 5 and x[:n] == y[:n] and abs(len(x) - len(y)) <= (1 if n < 7 else 9)):
                return True
            if n >= 5 and x[:3] == y[:3] and abs(len(x) - len(y)) <= 1 and _tek_harf(x, y):
                return True
    return False


def ayni_satici(o, b):
    """Tutar farklıyken (taksit, cari usulü) belgeyi ödemeye bağlamak için SIKI ad kontrolü: iki ortak söz; ya da biri tek
    sözse o; ya da kişilerde soyadı. Yalnız ön adı aynı olan iki kişi karışmasın."""
    if o["hesap"] == b["hesap"] and o["hesap"].startswith("320") and o["hesap"] != MUHTELIF:
        return True
    if (_onek(o["ad"]) | _onek(o["acik"])).isdisjoint(_onek(b["ad"])):
        return False
    return _siki(o["ad"], o["acik"], b["ad"], b["hesap"].startswith("320") and b["hesap"] != MUHTELIF and b["tutar"] > 0)


@lru_cache(maxsize=200000)
def _siki(ad, acik, bad, kendi_carisi):
    A = [w for w in duz(ad).split() if w in sozler(ad)]
    B = list(dict.fromkeys(w for w in duz(bad).split() if w in sozler(bad)))
    if not A or not B:
        return False
    hep = A + sorted(sozler(acik))
    if sum(any(ad_benzer(x, y) for x in hep) for y in B) >= 2:
        return True
    firma = re.search(r"\b(LTD|STI|SAN|TIC|A S|AS|GIDA|INS)\b", duz(ad))
    if kendi_carisi and not firma:                      # X Ambalaj'ın faturası aynı soyadlı bir kişiye sayılmasın
        return False
    if len(set(A)) == 1 or len(B) == 1:
        return any(ad_benzer(x, y) for x in A for y in B)
    return ad_benzer(A[-1], B[-1])


# ---------------------------------------------------------------------------------------------- ödemeler
def satici_adi(n):
    """Banka açıklamasından okunur satıcı adı: '046 PAYTR ÖD /724MUTFAK XXXX 2223 3D' → 'PAYTR ÖD / 724MUTFAK'."""
    s = re.sub(r"\s+", " ", str(n or "")).strip()
    s = re.sub(r"\s*(TEMASSIZ\s*)?X{3,}\s*\d{0,4}\s*(3D|TEMASSIZ)?\s*$", "", s, flags=re.I)
    m = re.match(r"^\d{3,4}/(?:KİŞ|MBL|KIS)[-–](.*)$", s)
    if m:
        s = re.sub(r"^(?:HAV\.|\d{4,}-)\s*", "", m.group(1))
        p = [x.strip() for x in s.split("-") if x.strip()]
        s = (p[0] if len(p[0]) > 3 or len(p) < 2 else p[0] + "-" + p[1]) if p else s
    else:
        s = re.sub(r"^\d{3}\s+(?:S/)?", "", s)
    return s.strip(" -/").replace("/", " / ").replace("  ", " ")[:60]


_ARACI = [("PAYTR", "PayTR"), ("IYZICO", "iyzico"), ("SIPAY", "Sipay"), ("QNBPAY", "QNBpay"), ("PARAM", "Param"), ("PAYU", "PayU")]


def goster_ad(ad):
    """Banka kısaltmasını okunur yapar: 'PAYTR ÖD / 724MUTFAK' → '724MUTFAK (PayTR ile)'."""
    d = duz(ad)
    if "HEPSI" in d:
        return "Hepsiburada"
    if "MONEYPAY" in d:
        return "Migros internet siparişi"
    m = re.match(r"^(.*?)\s*-\s*(ELEKTRİK|SU|DOĞALGAZ|FATURA TAHSİLAT)\s*/\s*(\d+)", ad)
    if m:
        return f"{m.group(1)} — {m.group(2).lower().replace('i̇', 'i')} (abone {m.group(3)})"
    p = [x.strip() for x in ad.split(" / ") if x.strip()]
    for k, g in _ARACI:
        if len(p) > 1 and k in duz(p[0]):
            return f"{p[1]} ({g} ile)"
    return re.sub(r"^\d{4,}-", "", ad)


def aciklama(n):
    """Havale açıklaması ('…-mutfak malzeme ödemesidir'); kart harcamasında boş."""
    m = re.match(r"^\d{3,4}/(?:KİŞ|MBL|KIS)[-–](.*)$", re.sub(r"\s+", " ", str(n or "")).strip())
    if not m:
        return ""
    p = [x.strip() for x in re.sub(r"^(?:HAV\.|\d{4,}-)\s*", "", m.group(1)).split("-") if x.strip()]
    return " ".join(p[1:])[:70]


# Faturası zaten beklenmeyen çıkışlar (alışveriş değil)
_BEKLENMEZ = [
    ("Nakit çekme", re.compile(r"PARA ?CEKME|\bATM\b")),
    ("Maaş, avans, SGK, vergi", re.compile(r"\bMAAS|\bAVANS(I|LAR)?\b|\bSGK\b|^VERGI|VERGI ODEME|PRIM ODEME|\bICRA\b|TRAFIK CEZA")),
    ("Site aidatı", re.compile(r"\bAIDAT|(BINA|SITE) YONETIM|RESIDENCE")),
    ("Kendi hesaplarımız arası / banka masrafı", re.compile(r"\bVIRMAN|KENDI VEYA ILISKILI|\bBSMV\b|HESAP ISLETIM")),
]
_YURTDISI = re.compile(r"^YDS |GOOGLE|ANTHROPIC|OPENAI|FACEBK|META PLATFORMS|CLOUDFLARE|MICROSOFT|APPLE COM|NETFLIX|SPOTIFY|ADOBE|CANVA")
_VIRMAN = re.compile(r"^(VIRMAN|ACILIS|KAPANIS)")


def odemeler(bank):
    """Bankadan 195/320 karşılığı çıkan paralar. İade edilen (aynı satıcıdan aynı tutar geri gelen) ödeme `iade` olur."""
    od, iadeler, soyadlar = [], [], set()       # soyadlar: "… İŞ AVANSI" hesabının sahibi (koda kişi adı yazılmaz)
    for r in bank:
        kr = str(r.get("CROSSACCOUNT") or "").strip()
        # karşı hesabı boş satır (çok satırlı fiş): yalnız alıcısı yazan havale ya da kart harcamasıysa al
        if kr[:3] not in ("195", "320") and (kr or not re.search(r"XXXX|^\d{3,4}/(KİŞ|MBL)-", str(r.get("DETAILNOTES") or ""))):
            continue
        d, c, b = gun(r.get("RECEIPTDATE")), num(r.get("LOCALCREDIT")), num(r.get("LOCALDEBIT"))
        n = str(r.get("DETAILNOTES") or r.get("RECEIPTNOTES") or "")
        if not d:
            continue
        if b > 0 or c < 0:
            iadeler.append({"gun": d, "tutar": round(b or -c, 2), "not": n, "kul": False})
        elif c > 0:
            dn, tur = duz(n), ""
            soyad = duz(kr).split(" IS AVANSI")[0].split()[-1] if " IS AVANSI" in duz(kr) else ""
            soyadlar.add(soyad) if soyad else None
            if "XXXX" not in n.upper() and soyadlar & set(duz(satici_adi(n)).split()):   # yalnız ALICI ailedense
                tur = "Sahip / ortak / aile havalesi"
            for ad, rx in _BEKLENMEZ:
                if not tur and rx.search(dn):
                    tur = ad
            od.append({"gun": d, "tutar": round(c, 2), "not": n, "ad": satici_adi(n), "acik": aciklama(n),
                       "hesap": kr.split(" ")[0], "hesap_ad": kr[len(kr.split(" ")[0]):].strip(),
                       "kart": "XXXX" in n.upper(), "yd": bool(_YURTDISI.search(dn)), "beklenmez": tur, "belge": None})
    for x in iadeler:                                   # iade: aynı tutar, 3 gün önce – 60 gün sonra, tercihen aynı ad
        a = [o for o in od if not o["belge"] and o["tutar"] == x["tutar"] and -3 <= (x["gun"] - o["gun"]).days <= 60]
        a = [o for o in a if ad_benzer(o["not"], x["not"])] or [o for o in a if o["tutar"] >= 500 and "TERS" in duz(x["not"])]
        if a:
            min(a, key=lambda o: abs((x["gun"] - o["gun"]).days))["belge"] = ("iade", x["gun"], x["not"][:60])
    return od


# ---------------------------------------------------------------------------------------------- belgeler
def belgeler(faturalar, avans, satici, bas):
    """Alış faturaları + muhasebeye elle işlenmiş fiş/makbuz/fatura. Aynı fatura iki kaynakta da varsa bir kez."""
    out, var = [], set()
    for f in faturalar:
        t, d = round(num(f.get("GTOTAL")), 2), gun(f.get("INVDATE"))
        if t <= 0 or not d or str(f.get("TYPEID")) != "6":        # 6 = alış; 25 = satıştan iade (komisyon vb.) → alış değil
            continue
        var.add(str(f.get("INVNO") or ""))
        out.append({"gun": d, "tutar": t, "ad": str(f.get("TAXNAME") or "").strip(), "no": f.get("INVNO"),
                    "hesap": str(f.get("VENDORCODE") or ""), "tur": "fatura"})
    for r in list(avans) + list(satici):
        t, d = round(num(r.get("LOCALCREDIT")), 2), gun(r.get("DOCDATE")) or gun(r.get("RECEIPTDATE"))
        n = str(r.get("DETAILNOTES") or r.get("RECEIPTNOTES") or "").strip()
        if t <= 0 or not d or str(r.get("CROSSACCOUNT") or "").startswith("102") or _VIRMAN.match(duz(n).strip()):
            continue
        no = str(r.get("INVOICENUMBER") or "")
        if no and no in var:
            continue
        ad = re.sub(r"^(?:FİŞ|FIS|FT|MKBZ|MAK|MAKBUZ)\s*(?:NO)?\s*:?\s*\S*\s*", "", n, flags=re.I)
        ad = re.sub(r"^\S+ Nolu ", "", ad)
        out.append({"gun": d, "tutar": t, "ad": ad[:70] or str(r.get("RECEIPTNOTES") or "")[:70], "no": no or r.get("DOCNO"),
                    "hesap": str(r.get("ACCOUNTCODE") or ""), "tur": "fiş" if r.get("DOCTYPEOTHER") == "ÖKC" else "belge"})
    for b in out:
        b["kalan"] = b["tutar"]
        b["eski"] = b["gun"] < bas              # geçen yılın faturası: yalnız tutarı aynıysa bu yılki ödemeyi kapatır
    # Kendi carisi olan satıcıya yılbaşından devreden borcumuz: o borcun faturası geçen yıl kesilmiş, ona yapılan
    # ödeme faturasız değildir. Muhasebecinin "VİRMAN" ile sildiği kısım düşülür (14.10.2026'da bakiyeler böyle
    # sıfırlandı, bir kısmı iki kez); virmanın kendisi ne ödeme ne belge sayılır.
    devir, silinen, adlar = defaultdict(float), defaultdict(float), {}
    for r in satici:
        adlar[str(r.get("ACCOUNTCODE") or "")] = str(r.get("ACCOUNTNAME") or "")
        h, n = str(r.get("ACCOUNTCODE") or ""), duz(r.get("DETAILNOTES") or r.get("RECEIPTNOTES")).strip()
        if h != MUHTELIF and n.startswith("ACILIS"):
            devir[h] += num(r.get("LOCALCREDIT"))
        elif h != MUHTELIF and n.startswith("VIRMAN"):
            silinen[h] += num(r.get("LOCALDEBIT"))
    yil = min((b["gun"].year for b in out), default=dt.date.today().year)
    for h, v in devir.items():
        k = round(v - silinen[h], 2)
        if k > 1:
            out.append({"gun": dt.date(yil, 1, 1), "tutar": 0.0, "ad": adlar.get(h, ""), "no": "", "hesap": h, "tur": "geçen yıldan borç", "kalan": k, "eski": False})
    return out


# ---------------------------------------------------------------------------------------------- eşleştirme
def _ayirt_edici(t):
    """2.910,00 gibi yuvarlak tutar başka alışverişle çakışabilir; 7.744,51 çakışmaz."""
    return round(t * 100) % 100 != 0 or (t >= 1000 and t % 50 != 0)


_PAZAR = re.compile(r"HEPSI|\bN11|TRENDYOL|AMAZON|CICEKSEPETI|PTTAVM|PAZARAMA")


def _ayni(o, b):
    kendi = o["hesap"] == b["hesap"] and o["hesap"].startswith("320") and o["hesap"] != MUHTELIF
    return kendi or ad_benzer(o["not"], b["ad"])


def _tutarla(od, bl, takma):
    """Aynı tutar. Ad tutuyorsa tarih serbest; tutmuyorsa tarih yakın olmalı (banka adı ≠ şirket unvanı olabilir)."""
    tut = defaultdict(list)
    for i, b in enumerate(bl):
        if b["tutar"] > 0 and b["kalan"] == b["tutar"]:
            tut[round(b["tutar"] * 100)].append(i)
    aday = []
    for j, o in enumerate(od):
        if o["belge"]:
            continue
        k = round(o["tutar"] * 100)
        internet = o["kart"] and re.search(r"3D\s*$", o["not"]) and not re.search(r"YEMEK|GETIR|UBER", duz(o["not"]))
        for kk in range(k - 5, k + 6):
            for i in tut.get(kk, ()):
                b = bl[i]
                f = (b["gun"] - o["gun"]).days
                ayni = _ayni(o, b)
                if ayni:
                    ok = -120 <= f
                elif (duz(o["ad"]), duz(b["ad"])) in takma and not internet:
                    ok = -21 <= f <= 21         # öğrenilen unvan: yalnız yakın tarihte
                elif o["yd"] or (internet and b["tur"] == "fiş"):
                    ok = False          # yurt dışı harcaması / internet alışverişi başka dükkânın yazarkasa fişiyle kapanmaz
                elif o["tutar"] >= 1000 and k % 100:
                    ok = -30 <= f <= 400        # kuruşlu büyük tutar rastlantıyla tutmaz: aylar sonra kesilen fatura da bulunsun
                elif _ayirt_edici(o["tutar"]):
                    ok = -30 <= f <= 60
                else:
                    ok = -7 <= f <= 3
                if ok:
                    aday.append(((0 if ayni else 1), abs(f) + abs(kk - k) / 10, j, i))
    cift = defaultdict(int)
    for ad_yok, _, j, i in sorted(aday):
        if not od[j]["belge"] and bl[i]["kalan"] == bl[i]["tutar"]:
            od[j]["belge"] = (bl[i]["tur"], bl[i]["gun"], bl[i]["ad"])
            bl[i]["kalan"] = 0
            if ad_yok and abs((bl[i]["gun"] - od[j]["gun"]).days) <= 3:
                cift[(duz(od[j]["ad"]), duz(bl[i]["ad"]))] += 1
    return {k for k, n in cift.items() if n >= 2}


def esle(od, bl):
    # 1) Aynı tutar; en az iki kez birlikte görülen "banka adı ↔ unvan" (kasabın tabelası ↔ sahibinin adı) öğrenilip tekrar bakılır
    takma = _tutarla(od, bl, set())
    if takma:
        _tutarla(od, bl, takma)
    # 1b) Açıklamada geçen yılın fatura numarası yazıyorsa faturası vardır (bu yılın listesinde aranmaz)
    yil = min((o["gun"].year for o in od), default=0)
    for o in od:
        m = None if o["belge"] else re.search(r"\b[A-Z0-9]{3}(20\d\d)\d{6,9}", o["not"].upper())
        if m and int(m.group(1)) < yil:
            o["belge"] = ("fatura no yazılı", o["gun"], m.group(0))
    # 2) Aynı satıcı, %3'e kadar fazla ödeme (gecikme zammı) ya da küsurat
    for o in sorted((o for o in od if not o["belge"]), key=lambda o: o["gun"]):
        a = [b for b in bl if b["kalan"] == b["tutar"] > 0 and -0.005 <= (o["tutar"] - b["tutar"]) / b["tutar"] <= 0.03
             and -120 <= (b["gun"] - o["gun"]).days <= 60 and (ayni_satici(o, b) or o["kart"] and _ayni(o, b))]
        if a:
            b = min(a, key=lambda b: abs((b["gun"] - o["gun"]).days))
            o["belge"], b["kalan"] = (b["tur"], b["gun"], b["ad"]), 0
    # 3) Pazaryeri (Hepsiburada, N11, Trendyol…): tek ödemeye 2–3 ayrı satıcı fatura keser → toplamı kuruşu kuruşuna tutmalı
    for o in sorted((o for o in od if not o["belge"] and _PAZAR.search(duz(o["not"])) and _ayirt_edici(o["tutar"])),
                    key=lambda o: o["gun"]):
        a = [b for b in bl if b["kalan"] == b["tutar"] and b["hesap"][:3] in ("195", "") and b["tutar"] < o["tutar"]
             and -3 <= (b["gun"] - o["gun"]).days <= 21][:40]
        t1 = [b for b in bl if b["kalan"] == b["tutar"] and b["hesap"][:3] in ("195", "") and b["tur"] == "fatura"
              and -3 <= (b["gun"] - o["gun"]).days <= 21 and 0 < b["tutar"] - o["tutar"] <= min(30, o["tutar"] * 0.05)]
        if t1:                                          # kupon / sepet indirimi: fatura ödemeden en çok 30 ₺ fazla
            b = min(t1, key=lambda b: abs((b["gun"] - o["gun"]).days))
            o["belge"], b["kalan"] = (b["tur"], b["gun"], b["ad"]), 0
            continue
        for n in (2, 3):
            c = next((c for c in combinations(a, n) if abs(sum(b["tutar"] for b in c) - o["tutar"]) < 0.06), None)
            if c:
                o["belge"] = ("fatura", c[0]["gun"], " + ".join(b["ad"][:24] for b in c))
                for b in c:
                    b["kalan"] = 0
                break
    # 4) Cari usulü / taksitli ödeme: aynı satıcının kalan belgeleri toplamı ödemeleri kapatır (eskiden yeniye).
    #    Kısmen kapanan ödemede yalnız faturasız kalan kısım gösterilir.
    for o in sorted((o for o in od if not o["belge"] and not o["beklenmez"]), key=lambda o: o["gun"]):
        if o["kart"] and not o["yd"]:            # kart alışverişi tek seferliktir; market siparişinde tartı farkı kadar oynar
            a = [b for b in bl if b["kalan"] == b["tutar"] > 0 and -4 <= (b["gun"] - o["gun"]).days <= 10
                 and abs(b["tutar"] - o["tutar"]) <= max(30, o["tutar"] * 0.12) and _ayni(o, b)]
            if a:
                b = min(a, key=lambda b: abs(b["tutar"] - o["tutar"]))
                o["belge"], b["kalan"] = (b["tur"], b["gun"], b["ad"]), 0
            continue
        kal = o["tutar"]
        if o["hesap"] == MUHTELIF or o["hesap"][:3] != "320":   # belgeler ödemenin dörtte birini bile tutmuyorsa bağlama
            ta = sum(b["kalan"] for b in bl if b["kalan"] > 0.01 and not b["eski"] and ayni_satici(o, b))
            if ta < o["tutar"] * 0.25:
                continue
        a = sorted((b for b in bl if b["kalan"] > 0.01 and not b["eski"] and ayni_satici(o, b)), key=lambda b: b["gun"])
        son = None
        for b in a:
            x = min(kal, b["kalan"])
            b["kalan"] = round(b["kalan"] - x, 2)
            kal, son = round(kal - x, 2), b
            if kal <= 0.01:
                break
        if son and kal <= max(1, o["tutar"] * 0.01):
            o["belge"] = (son["tur"], son["gun"], son["ad"])
        elif son:
            o["kalan"] = kal
    return od, bl


# ---------------------------------------------------------------------------------------------- sayfa
ESIK = 1000          # ₺ — altındakiler (market, taksi, yemek) ayın sonunda kapalı bölümde
YENI_GUN = 7         # satıcının fatura kesmek için yasal süresi (VUK 231/5): bu kadar yeni ödeme "yeni" diye işaretlenir
FATURA_OBJE = "QA_EASYPMS_EINVOICE_ALL"
FATURA_KOLON = ["ID", "TAXNAME", "INVDATE", "INVNO", "GTOTAL", "TYPEID", "VENDORCODE", "CREATION_DATE"]

CSS = """<style>
.fk-say{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin:0 0 12px}
.fk-say b{font-size:26px;font-weight:800;color:var(--statbad);font-variant-numeric:tabular-nums}
.fk-say span{color:var(--sub);font-size:13.5px}
.fk-t td{vertical-align:top}.fk-t .ad{font-weight:700}
.fk-t .ac{color:var(--sub);font-size:12px}
.fk-t .ks{font-size:11.5px;color:var(--sub);white-space:nowrap}
.fk-yeni{display:inline-block;margin-left:6px;padding:0 7px;border-radius:999px;font-size:11px;font-weight:700;background:var(--th-bg);color:var(--sub)}
.fk-d{border:1px solid var(--border);border-radius:12px;background:var(--card);margin:10px 0 0;padding:0 14px}
.fk-d summary{cursor:pointer;padding:11px 0;font-size:13px;font-weight:700}
.fk-d summary small{font-weight:500;color:var(--sub)}
.fk-d table{margin:0 0 12px;font-size:12.5px}
.mtabs button i{font-style:normal;font-weight:600;opacity:.75;margin-left:5px}
</style>"""


def _faturalar(env, bas):
    import elektra_api as E
    e, env = E.connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", E.DEFAULT_TENANT))
    return e.select(FATURA_OBJE, FATURA_KOLON, per_page=2000, max_pages=10, where=[
        {"Column": "HOTELID", "Operator": "=", "Value": hid},
        {"Column": "INVDATE", "Operator": ">=", "Value": f"{bas} 00:00:00"},
        {"Column": "BUYINGSELLING", "Operator": "=", "Value": 1}])


def hesapla(bank, avans, satici, faturalar, bas):
    od = odemeler(bank)
    return esle(od, belgeler(faturalar, avans, satici, bas))[0]


def _iso(d):
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def build(env=None):
    import checks as C
    import elektra_api as E
    bugun = C.tr_bugun()
    # Ocak–haziranda geçen yıl da görünür; muhasebe yıl başından okunur ki devreden borç (Açılış Fişi) hesaba girsin.
    bas = dt.date((bugun - dt.timedelta(days=183)).year, 1, 1)
    bank, avans, satici = (E.fetch_account_statement(k, bas.isoformat(), bugun.isoformat(), env=env) for k in ("102", "195", "320"))
    faturalar = _faturalar(env, bas - dt.timedelta(days=184))
    if len(bank) < 50 or len(faturalar) < 50:       # belge listesi boşsa HER ödeme, banka boşsa HİÇBİRİ eksik görünürdü
        raise RuntimeError(f"muhasebe verisi eksik geldi (banka {len(bank)}, fatura {len(faturalar)}) — sayfa üretilmedi")
    od = hesapla(bank, avans, satici, faturalar, bas)
    esc, tl = C.esc, lambda x: C.tl(x)
    acik = [dict(o, eksik=o.get("kalan", o["tutar"])) for o in od if not o["belge"] and not o["beklenmez"]]
    aylar = sorted({(o["gun"].year, o["gun"].month) for o in od}, reverse=True)[:12]

    def satir(o):
        yeni = "<span class='fk-yeni'>yeni ödeme</span>" if (bugun - o["gun"]).days <= YENI_GUN else ""
        kismi = (f"<div class='ks'>{tl(o['tutar'])} ₺ ödendi,<br>{tl(o['tutar'] - o['eksik'])} ₺ belgesi var</div>"
                 if o["tutar"] - o["eksik"] > 1 else "")
        return (f"<tr><td class='mono'>{o['gun'].day:02d}.{o['gun'].month:02d}</td>"
                f"<td><span class='ad'>{esc(goster_ad(o['ad']))}</span>{yeni}"
                + (f"<div class='ac'>{esc(o['acik'])}</div>" if o["acik"] else "")
                + f"</td><td>{'Şirket kartı' if o['kart'] else 'Havale / EFT'}</td>"
                f"<td class='r money'>{tl(o['eksik'])} ₺{kismi}</td></tr>")

    def kapali(baslik, alt, govde):
        return f"<details class='fk-d'><summary>{baslik} <small>· {alt}</small></summary>{govde}</details>"

    sekme, bolum, ozet = [], [], {}
    for i, (y, a) in enumerate(aylar):
        ay = [o for o in acik if (o["gun"].year, o["gun"].month) == (y, a)]
        yd, asil = [o for o in ay if o["yd"]], [o for o in ay if not o["yd"]]
        buyuk = sorted((o for o in asil if o["eksik"] >= ESIK), key=lambda o: -o["eksik"])
        kucuk = sorted((o for o in asil if o["eksik"] < ESIK), key=lambda o: -o["eksik"])
        top, on, mid = sum(o["eksik"] for o in buyuk), " on" if i == 0 else "", f"f{y}{a:02d}"
        ozet[(y, a)] = (len(buyuk), top)
        ad = C.TR_MON_FULL[a] + ("" if y == bugun.year else f" {y}")
        sekme.append(f"<button class='{on.strip()}' data-m='{mid}'>{ad}<i>{len(buyuk)}</i></button>")
        baslik = "<tr><th>Tarih</th><th>Kime ödendi</th><th>Nasıl</th><th class='r'>Faturası gelmeyen</th></tr>"
        h = (f"<div class='fk-say'><b>{tl(top)} ₺</b><span>{ad} ayında ödenmiş, <b style='font-size:inherit;color:inherit'>"
             f"{len(buyuk)} ödemenin</b> faturası ya da fişi gelmemiş</span></div>"
             f"<div class='tw'><table class='fk-t'>{baslik}{''.join(map(satir, buyuk))}</table></div>" if buyuk
             else f"<div class='empty'>✓ {ad}: {tl(ESIK)[:-3]} ₺ ve üstü bütün ödemelerin faturası ya da fişi var.</div>")
        if kucuk:
            h += kapali(f"{tl(ESIK)[:-3]} ₺ altı küçük harcamalar", f"{len(kucuk)} ödeme, {tl(sum(o['eksik'] for o in kucuk))} ₺",
                        f"<table class='fk-t'>{baslik}{''.join(map(satir, kucuk))}</table>")
        if yd:
            g = defaultdict(lambda: [0, 0.0])
            for o in yd:
                k = re.sub(r"^YDS ", "", o["ad"]).split("*")[0].strip().title()
                g[k][0] += 1
                g[k][1] += o["eksik"]
            h += kapali("Yurt dışı internet hizmetleri", f"{len(yd)} ödeme, {tl(sum(o['eksik'] for o in yd))} ₺ · e-fatura olarak düşmez, firmanın sitesinden indirilir",
                        "<table><tr><th>Firma</th><th class='r'>Ödeme</th><th class='r'>Tutar</th></tr>" + "".join(
                            f"<tr><td>{esc(k)}</td><td class='r'>{n}</td><td class='r money'>{tl(v)} ₺</td></tr>"
                            for k, (n, v) in sorted(g.items(), key=lambda t: -t[1][1])) + "</table>")
        b = defaultdict(lambda: [0, 0.0])
        for o in od:
            if o["beklenmez"] and not o["belge"] and (o["gun"].year, o["gun"].month) == (y, a):
                b[o["beklenmez"]][0] += 1
                b[o["beklenmez"]][1] += o["tutar"]
        if b:
            h += kapali("Fatura beklenmeyenler", "alışveriş olmadığı için listeye alınmadı",
                        "<table>" + "".join(f"<tr><td>{esc(k)}</td><td class='r'>{n} işlem</td><td class='r money'>{tl(v)} ₺</td></tr>"
                                            for k, (n, v) in sorted(b.items(), key=lambda t: -t[1][1])) + "</table>")
        bolum.append(f"<div class='gg-m{on}' id='{mid}'>{h}</div>")

    # Veri nereye kadar? Her bankanın son işlendiği gün — işlenmemiş hareketin faturası da burada görünmez.
    son = {}
    for r in bank:
        ad = duz(r.get("ACCOUNTNAME"))
        k = "Akbank" if "AKBANK" in ad else "Ziraat" if "ZIRAAT" in ad else "İş Bankası" if "IS BANK" in ad or "ISBANK" in ad else ""
        if k and num(r.get("LOCALCREDIT")) > 0:
            son[k] = max(son.get(k, dt.date.min), gun(r.get("RECEIPTDATE")) or dt.date.min)
    ef = max((str(f.get("CREATION_DATE") or "")[:16] for f in faturalar), default="")
    gec = any((bugun - d).days > 7 for d in son.values())
    fresh = (f"<div class='fresh{' old' if gec or 'İş Bankası' not in son else ''}'>📒 Muhasebecinin Elektra'ya işlediği son ödemeler: "
             + " · ".join(f"<b>{k}</b> {_iso(d)}" for k, d in sorted(son.items()))
             + ("" if "İş Bankası" in son else " · <b>İş Bankası</b> hiç işlenmemiş")
             + ". Sonraki ödemeler işlenince burada görünür."
             + (f" Son gelen e-fatura: {ef[8:10]}.{ef[5:7]}.{ef[:4]} {ef[11:16]}." if ef else "") + "</div>")
    note = ("<div class='note'><b>Nasıl çalışıyor?</b> Bankadan şirket kartıyla ya da havaleyle çıkan her ödeme, Elektra'ya gelen "
            "alış faturaları ve muhasebecinin işlediği fişlerle karşılaştırılır. Faturası gelen ödeme <b>kendiliğinden</b> listeden "
            "çıkar; bir şey işaretlemeniz gerekmez. Parça parça ödenen firmalarda (çamaşırhane, ambalaj, yazılım…) ödemelerin "
            "toplamı faturaların toplamıyla karşılaştırılır. Satıcı faturayı <b>7 gün</b> içinde kesmek zorundadır; daha yeni "
            "ödemeler “yeni ödeme” diye işaretlenir. Vergi, maaş, nakit çekme ve aile havaleleri listeye girmez. "
            "Kasadan nakit yapılan ödemeler bankadan geçmediği için burada görünmez. Eşleştirme tutar, tarih ve satıcı adına göre "
            "yapılır: faturayı başka bir firma başka bir tutarla kestiyse ödeme listede kalabilir.</div>")
    body = (f"{C.SALES_CSS}{C.GG_CSS}{CSS}<div class='lock'>🔒 Yalnız yönetici</div>{fresh}"
            f"<div class='mtabs'>{''.join(sekme)}</div>{''.join(bolum)}{note}{C.GG_JS}")
    (y, a), (n, top) = aylar[0], ozet[aylar[0]]
    return {"label": "Gelmeyen Faturalar", "count": n, "count_label": f"ödeme · {C.TR_MON_FULL[a]}", "tone": "ok",
            "sub": f"{C.TR_MON_FULL[a]}: {n} ödemenin faturası yok, {tl(top)} ₺ · son {len(aylar)} ay",
            "updated": C.now_str(), "html": C.PAGE(None, "Gelmeyen Faturalar", "", body)}

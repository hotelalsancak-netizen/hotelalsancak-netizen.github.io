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
- Parça parça ödenen satıcılarda ödeme–fatura birebir değildir: önce tek havale = 2–4 fatura, tek fatura = 2–4 ödeme
  denenir; kalan ödemeler aynı satıcının kalan belgelerinden eskiden yeniye düşülür, yetmeyen kısım listede kalır.
- Geçen yıl da birlikte işlenir (ocakta ödenen "geçen yılın bakım ücreti" faturasız görünmesin).
- KURAL DEĞİŞTİRİNCE sahibin/muhasebecinin doğruladığı firmalarla sına (31.12.2026): asansör, Diversey, iş sağlığı, peynir,
  yangın, çamaşırhane, yazılım firmaları 0; tekstilci 35.090; tadilat ustası ~284 bin; fritöz listede.
"""
import datetime as dt
import json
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
 MAKINA MAKINE KIMYA DAYANIKLI TUKETIM MOBIL OHT PETR TAAHHUT TAAH ELKT ELEKT ELK TEM MUH MUHENDISLIK KONTROL ISLERI SIR TAS HIZ BUYUKSEHIR GUVENLIGI GUVENLIK SAGLIGI TAR TARIM URN URUN FATURA TAHSILAT ELEKTRIK ISTASYONU NOLU HIZMETI ALIM BAKIYEYE ISTINADEN""".split())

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


@lru_cache(maxsize=20000)
def _ham(s):
    """Şirket türü ekleri atılmış bütün sözler (genel sözler dahil)."""
    return frozenset(w for w in duz(s).split() if len(w) >= 3 and w not in ("LTD", "STI", "SAN", "TIC", "SANAYI", "TICARET", "LIMITED",
                     "SIRKETI", "ANONIM", "SIR", "HIZ", "HIZMETLERI", "PAZ", "PAZARLAMA", "INS", "INSAAT", "GIDA", "TUR", "TURIZM"))


@lru_cache(maxsize=200000)
def _siki(ad, acik, bad, kendi_carisi):
    A = [w for w in duz(ad).split() if w in sozler(ad)]
    B = list(dict.fromkeys(w for w in duz(bad).split() if w in sozler(bad)))
    if not A or not B:
        return False
    hep = A + sorted(sozler(acik))
    if sum(any(ad_benzer(x, y) for x in hep) for y in B) >= 2 and any(ad_benzer(x, y) for x in A for y in B):
        return True             # en az biri ALICI adından: açıklamada adı geçen üçüncü kişi/kurum yetmez
    firma = re.search(r"\b(LTD|STI|SAN|TIC|A S|AS|GIDA|INS)\b", duz(ad))
    # Aynı ilk adlı iki ayrı şirket (X İş Sağlığı – X Grup Metal): ikisinin adı da uzunsa bir ortak söz daha aranır
    ha, hb = _ham(ad), _ham(bad)
    if len(ha) >= 3 and len(hb) >= 3 and sum(any(x[:3] == y[:3] for x in ha) for y in hb) < 2:
        return False
    if kendi_carisi and not firma:                      # X Ambalaj'ın faturası aynı soyadlı bir kişiye sayılmasın
        return False
    if len(set(A)) == 1 or (len(B) == 1 and firma):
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
    if "IZMIR TICA" in d:
        return "İzmir Ticaret Odası"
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
def belgeler(faturalar, avans, satici):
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
        b["eski"] = False                       # True: yalnız tutarı aynıysa kapatır (bkz. gecen_yildan)
    return out


def devirler(satici, od, bas):
    """Kendi carisi olan satıcıya yılbaşından devreden borcumuz: faturası geçen yıl kesildi, ona yapılan ödeme faturasız
    değildir. Muhasebecinin "VİRMAN" borçları çoğunlukla başka hesaba yazılmış ödemenin asıl cariye taşınmasıdır (bazısı
    30.09 ve 14.10.2026'da iki kez yazıldı) → o ödeme zaten listede; yalnız karşılığı olmayan kısmı devirden düşülür."""
    acilis, virman, adlar = defaultdict(float), defaultdict(dict), {}
    for r in satici:
        h, n = str(r.get("ACCOUNTCODE") or ""), duz(r.get("DETAILNOTES") or r.get("RECEIPTNOTES")).strip()
        adlar[h] = str(r.get("ACCOUNTNAME") or "").strip()
        if h != MUHTELIF and n.startswith("ACILIS"):
            acilis[h] += num(r.get("LOCALCREDIT")) - num(r.get("LOCALDEBIT"))
        elif h != MUHTELIF and n.startswith("VIRMAN") and num(r.get("LOCALDEBIT")) > 0:
            d, v = gun(r.get("RECEIPTDATE")), round(num(r.get("LOCALDEBIT")), 2)
            virman[h][v] = max(d, virman[h].get(v, d))              # aynı tutar iki kez = tekrar
    out = []
    for h, v in acilis.items():
        b = {"ad": adlar[h], "hesap": h, "tutar": 0.0}
        sil = sum(virman[h])
        if sil:
            son = max(virman[h].values())
            sil = max(0.0, sil - sum(o["tutar"] for o in od if o["hesap"] != h and o["gun"] <= son and ayni_satici(o, b)))
        k = round(v - sil, 2)
        if k > 1:
            out.append(dict(b, gun=bas, no="", tur="geçen yılın faturası", kalan=k, eski=False))
    return out


def gecen_yil(bank, avans, satici, faturalar, bas):
    """Geçen yılın ödeme ve belgeleri, bu yılınkilerle birlikte eşleştirilmek üzere: ocakta ödenen "2025 yılı bakım ücreti"nin
    faturası geçen yıldadır. Kendi carisi olan satıcıların faturası (eski=True) yalnız aynı tutarı kapatır; toplu borcu
    devirler()'dedir. 5 aydan eski öteki faturalar da bu yılki ödemeyi yalnız tutarı aynıysa kapatır."""
    gorulen, tek = set(), []
    for r in bank:                                  # 20–24.08.2025 fişleri banka satırlarını iki kez içeriyor
        k = (str(r.get("RECEIPTDATE"))[:10], r.get("LOCALCREDIT"), r.get("LOCALDEBIT"), r.get("DETAILNOTES"))
        if k not in gorulen:
            gorulen.add(k)
            tek.append(r)
    od, bl = odemeler(tek), belgeler(faturalar, avans, satici)
    for o in od:
        o["gecen"] = True
    for b in bl:
        b["gecen"], b["kendi"] = True, b["hesap"].startswith("320") and b["hesap"] != MUHTELIF
        b["eski"] = b["kendi"] or (bas - b["gun"]).days > 150
    return od, bl


# ---------------------------------------------------------------------------------------------- eşleştirme
def _ayirt_edici(t):
    """2.910,00 gibi yuvarlak tutar başka alışverişle çakışabilir; 7.744,51 çakışmaz."""
    return round(t * 100) % 100 != 0 or (t >= 1000 and t % 50 != 0)


_PAZAR = re.compile(r"HEPSI|\bN11|TRENDYOL|AMAZON|CICEKSEPETI|PTTAVM|PAZARAMA")


def _ayni(o, b):
    kendi = o["hesap"] == b["hesap"] and o["hesap"].startswith("320") and o["hesap"] != MUHTELIF
    return kendi or ad_benzer(o["not"], b["ad"])


def _uzak(o, b):
    """Yakınlık sırası: ödemeden önce (ya da 3 gün içinde) kesilmiş belge, sonra kesilene tercih edilir."""
    f = (b["gun"] - o["gun"]).days
    return (f > 3, abs(f))


def _kapat(o, belgeler_, tur=None):
    """Ödemeyi belge(ler)le kapatır; belgenin hangi yılın ödemesine gittiğini de yazar."""
    son = max(belgeler_, key=lambda b: b["gun"])
    o["belge"] = (tur or son["tur"], son["gun"], son["ad"])
    for b in belgeler_:
        b["kalan"], b["bu_yil"] = 0, not o.get("gecen")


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
                if o.get("gecen") and not b.get("gecen") and f > 45:
                    ok = False          # geçen yılın avansı, aylar sonra kesilen bu yılın faturasını almasın
                elif ayni:
                    ok = -120 <= f
                elif (duz(o["ad"]), duz(b["ad"])) in takma and not internet:
                    ok = -21 <= f <= 21         # öğrenilen unvan: yalnız yakın tarihte
                elif o["yd"] or (internet and b["tur"] == "fiş"):
                    ok = False          # yurt dışı harcaması / internet alışverişi başka dükkânın yazarkasa fişiyle kapanmaz
                elif not o["kart"] and (b["tur"] == "fiş" or k % 50000 == 0):
                    ok = f == 0 and b["tur"] == "belge"     # havalede alıcının gerçek adı yazar: yuvarlak tutarla başka firmaya bağlama
                elif o["tutar"] >= 1000 and k % 100:
                    ok = -30 <= f <= 400        # kuruşlu büyük tutar rastlantıyla tutmaz: aylar sonra kesilen fatura da bulunsun
                elif _ayirt_edici(o["tutar"]):
                    ok = -30 <= f <= 60
                else:
                    ok = -7 <= f <= 3
                if ok:
                    aday.append(((0 if ayni else 1), (abs(f) if f <= 3 else 30 + 2 * f) + abs(kk - k) / 10, j, i))
    cift = defaultdict(int)
    for ad_yok, _, j, i in sorted(aday):
        if not od[j]["belge"] and bl[i]["kalan"] == bl[i]["tutar"]:
            _kapat(od[j], [bl[i]])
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
    # 2) Tek havaleyle aynı satıcının 2–4 faturası birden ödenmiş (toplamı 1 ₺'ye kadar tutuyor)
    for o in sorted((o for o in od if not o["belge"] and not o["kart"] and not o["beklenmez"]), key=lambda o: o["gun"]):
        a = sorted((b for b in bl if b["kalan"] == b["tutar"] > 0 and b["tutar"] < o["tutar"] and b["tur"] != "fiş"
                    and -200 <= (b["gun"] - o["gun"]).days <= 45 and ayni_satici(o, b)),
                   key=lambda b: _uzak(o, b))[:14]
        for n in (2, 3, 4):
            c = next((c for c in combinations(a, n) if abs(sum(b["tutar"] for b in c) - o["tutar"]) <= 1), None)
            if c:
                _kapat(o, c, f"{n} fatura")
                break
    # 2b) Aynı satıcı, %3'e kadar fazla ödeme (gecikme zammı) ya da küsurat
    for o in sorted((o for o in od if not o["belge"]), key=lambda o: o["gun"]):
        a = [b for b in bl if b["kalan"] == b["tutar"] > 0 and -0.005 <= (o["tutar"] - b["tutar"]) / b["tutar"] <= 0.03
             and -120 <= (b["gun"] - o["gun"]).days <= 60 and (ayni_satici(o, b) or o["kart"] and _ayni(o, b))]
        if a:
            b = min(a, key=lambda b: _uzak(o, b))
            _kapat(o, [b])
    # 2c) Tek fatura, aynı satıcıya parça parça yapılmış 2–4 ödemeyi birden karşılıyor (avanslar sonra tek fatura)
    for b in sorted((b for b in bl if b["kalan"] == b["tutar"] >= 1000 and b["tur"] != "fiş"), key=lambda b: b["gun"]):
        a = sorted((o for o in od if not o["belge"] and not o["kart"] and not o["beklenmez"] and o["tutar"] < b["tutar"]
                    and -15 <= (b["gun"] - o["gun"]).days <= 150 and ayni_satici(o, b)),
                   key=lambda o: abs((b["gun"] - o["gun"]).days))[:14]
        for n in (2, 3, 4):
            c = next((c for c in combinations(a, n) if abs(sum(o["tutar"] for o in c) - b["tutar"]) <= 1), None)
            if c:
                for o in c:
                    _kapat(o, [b], f"{n} ödemeye tek {b['tur']}")
                break
    for b in bl:                 # geçen yılın aynı tutarla kapanan faturası, devreden borçtan da düşülür (iki kez sayılmasın)
        if b["tur"] == "geçen yılın faturası":
            b["kalan"] = max(0.0, round(b["kalan"] - sum(x["tutar"] for x in bl if x.get("kendi") and x["hesap"] == b["hesap"] and x.get("bu_yil")), 2))
    # 3) Pazaryeri (Hepsiburada, N11, Trendyol…): tek ödemeye 2–3 ayrı satıcı fatura keser → toplamı kuruşu kuruşuna tutmalı
    for o in sorted((o for o in od if not o["belge"] and _PAZAR.search(duz(o["not"])) and _ayirt_edici(o["tutar"])),
                    key=lambda o: o["gun"]):
        a = [b for b in bl if b["kalan"] == b["tutar"] and b["hesap"][:3] in ("195", "") and b["tutar"] < o["tutar"]
             and -3 <= (b["gun"] - o["gun"]).days <= 21][:40]
        t1 = [b for b in bl if b["kalan"] == b["tutar"] and b["hesap"][:3] in ("195", "") and b["tur"] == "fatura"
              and -3 <= (b["gun"] - o["gun"]).days <= 21 and 0 < b["tutar"] - o["tutar"] <= min(30, o["tutar"] * 0.05)]
        if t1:                                          # kupon / sepet indirimi: fatura ödemeden en çok 30 ₺ fazla
            b = min(t1, key=lambda b: abs((b["gun"] - o["gun"]).days))
            _kapat(o, [b])
            continue
        for n in (2, 3):
            c = next((c for c in combinations(a, n) if abs(sum(b["tutar"] for b in c) - o["tutar"]) < 0.06), None)
            if c:
                _kapat(o, c, f"{n} fatura")
                break
    # 4) Cari usulü / taksitli ödeme: aynı satıcının kalan belgeleri toplamı ödemeleri kapatır (eskiden yeniye).
    #    Kısmen kapanan ödemede yalnız faturasız kalan kısım gösterilir.
    cari = []
    for o in sorted((o for o in od if not o["belge"] and not o["beklenmez"]), key=lambda o: o["gun"]):
        if o["kart"] and not o["yd"]:            # kart alışverişi tek seferliktir; market siparişinde tartı farkı kadar oynar
            a = [b for b in bl if b["kalan"] == b["tutar"] > 0 and -4 <= (b["gun"] - o["gun"]).days <= 10
                 and abs(b["tutar"] - o["tutar"]) <= max(30, o["tutar"] * 0.12) and _ayni(o, b)]
            if a:
                b = min(a, key=lambda b: abs(b["tutar"] - o["tutar"]))
                _kapat(o, [b])
            continue
        kal = o["tutar"]
        cari.append(o)
    kendi = lambda h: h.startswith("320") and h != MUHTELIF
    for o in cari:
        if o.get("gecen") and kendi(o["hesap"]):
            continue                                    # geçen yılın kendi carisi: sonucu devirler()'de
        kal = o["tutar"]
        a = sorted((b for b in bl if b["kalan"] > 0.01 and (b.get("gecen") and not kendi(b["hesap"]) if o.get("gecen") else not b["eski"])
                    and ayni_satici(o, b)), key=lambda b: b["gun"])   # geçen yılın ödemesi bu yılın faturasını tüketmez
        if not kendi(o["hesap"]) and sum(b["kalan"] for b in a) < o["tutar"] * 0.25:
            continue                                    # belgeler ödemenin dörtte birini bile tutmuyorsa bağlama
        son = None
        for b in a:
            x = min(kal, b["kalan"])
            b["kalan"], kal, son = round(b["kalan"] - x, 2), round(kal - x, 2), b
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
.fk-ar{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 14px}
.fk-ar button{font:inherit;font-size:13px;font-weight:700;padding:8px 14px;border-radius:9px;cursor:pointer;border:1px solid var(--eyebrow);background:none;color:var(--eyebrow)}
.fk-ar button:hover{background:var(--th-bg)}
.fk-g{border:1px solid var(--border);border-radius:12px;background:var(--card);margin:0 0 9px;padding:0 15px}
.fk-g>summary{cursor:pointer;list-style:none;padding:12px 0}.fk-g>summary::-webkit-details-marker{display:none}
.fk-g .u{display:flex;justify-content:space-between;gap:14px;align-items:baseline}
.fk-g .u b{font-size:14.5px}.fk-g .u b::before{content:"▸";display:inline-block;width:15px;color:var(--sub)}
.fk-g[open] .u b::before{content:"▾"}
.fk-g .u .money{color:var(--statbad);font-size:15px;font-weight:800;white-space:nowrap}
.fk-g .a{color:var(--sub);font-size:12.5px;margin:2px 0 7px 15px}
.fk-g .bar{height:6px;border-radius:4px;background:var(--statbad);overflow:hidden;margin-left:15px}
.fk-g .bar i{display:block;height:6px;background:var(--statok)}
.fk-g table{margin:2px 0 13px;font-size:12.5px}
.fk-v{color:var(--statok);font-weight:600}.fk-y{color:var(--statbad);font-weight:700}
.fk-h{margin:0 0 14px}.fk-h h3{font-size:14px;margin:0 0 6px}.fk-h h3 small{font-weight:500;color:var(--sub)}
@media print{.mtabs,.fk-ar,.note,.fresh{display:none!important}.fk-g,.fk-d{break-inside:avoid}}
</style>"""


_JS = r"""
  function h(v){ if(typeof v==='number') return v.toFixed(2).replace('.',',');
    v=String(v||''); if(/^[=+\-@]/.test(v)) v="'"+v; return '"'+v.replace(/"/g,'""')+'"'; }
  document.getElementById('fkXls').addEventListener('click',function(){
    var s=[['Tarih','Kime ödendi','Açıklama','Nasıl','Ödenen (TL)','Belgesi gelen (TL)','Faturası gelmeyen (TL)']].concat(L)
      .map(function(r){return r.map(h).join(';');}).join('\r\n');
    var a=document.createElement('a'); a.href=URL.createObjectURL(new Blob(['\ufeff'+s],{type:'text/csv;charset=utf-8'}));
    a.download='Gelmeyen-Faturalar-'+new Date().toLocaleDateString('tr-TR').replace(/\./g,'-')+'.csv';
    document.body.appendChild(a); a.click(); setTimeout(function(){URL.revokeObjectURL(a.href);a.remove();},2000); });
  document.getElementById('fkPrn').addEventListener('click',function(){
    var k=[].slice.call(document.querySelectorAll('.gg-m.on details:not([open])')); k.forEach(function(d){d.open=true;});
    window.print(); k.forEach(function(d){d.open=false;}); });
"""


def _faturalar(env, bas):
    import elektra_api as E
    e, env = E.connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", E.DEFAULT_TENANT))
    return e.select(FATURA_OBJE, FATURA_KOLON, per_page=2000, max_pages=10, where=[
        {"Column": "HOTELID", "Operator": "=", "Value": hid},
        {"Column": "INVDATE", "Operator": ">=", "Value": f"{bas} 00:00:00"},
        {"Column": "BUYINGSELLING", "Operator": "=", "Value": 1}])


def hesapla(bank, avans, satici, faturalar, bas, gecen=None):
    """gecen: geçen yılın (bank, avans, satici) satırları; `faturalar` iki yılı da içerir."""
    od = odemeler(bank)
    bu = [f for f in faturalar if (gun(f.get("INVDATE")) or bas) >= bas]
    bl = belgeler(bu, avans, satici) + devirler(satici, od, bas)
    if gecen:
        od0, bl0 = gecen_yil(*gecen, [f for f in faturalar if (gun(f.get("INVDATE")) or bas) < bas], bas)
        od, bl = od0 + od, bl0 + bl
    return [o for o in esle(od, bl)[0] if not o.get("gecen")]


def _kisi(ad):
    return not re.search(r"\b(LTD|STI|SAN|TIC|A S|AS|PERAKENDE|COM)\b", duz(ad)) and len(duz(ad).split()) <= 3


def _ayni_alici(a, b):
    """İki ödeme aynı yere mi yapılmış? (ayrıntılı listede tek satırda toplamak için)"""
    na, nb = duz(goster_ad(a["ad"])), duz(goster_ad(b["ad"]))
    if na == nb:
        return True
    if _kisi(a["ad"]) and _kisi(b["ad"]):       # aile üyesine "… adına" yapılan ödeme, adı geçen ustayla birlikte
        s, x, y = (lambda t: set(duz(t).split())), set(na.split()), set(nb.split())
        return x == y or (len(y) >= 2 and y <= s(a["acik"])) or (len(x) >= 2 and x <= s(b["acik"]))
    if a["kart"] != b["kart"] or _onek(a["ad"]).isdisjoint(_onek(b["ad"])):
        return False
    return _siki(a["ad"], "", b["ad"], False)


def grupla(od):
    """[(ad, ödemeler)] — belgesi eksik ödemesi olan her alıcı, o alıcıya yapılmış BÜTÜN ödemelerle (belgeli olanlar da)."""
    ham = [o for o in od if not o["beklenmez"] and not o["yd"] and o["tutar"] >= ESIK and not (o["belge"] and o["belge"][0] == "iade")]
    kume = []
    for o in [o for o in ham if o["eksik"] >= ESIK]:
        ait = [k for k in kume if any(_ayni_alici(o, x) for x in k)]
        for k in ait[1:]:
            ait[0].extend(k)
            kume.remove(k)
        ait[0].append(o) if ait else kume.append([o])
    out = []
    for k in kume:
        idler = {id(o) for o in k}
        k = k + [o for o in ham if id(o) not in idler and o["eksik"] < ESIK and any(_ayni_alici(o, x) for x in k)]
        adlar = sorted({re.sub(r" — .*| \(abone.*", "", goster_ad(o["ad"])) for o in k}, key=lambda a: (a.isupper(), -len(a)))
        if all(_kisi(a) for a in adlar):
            tek = {}
            for a in adlar:
                tek.setdefault(frozenset(duz(a).split()), " ".join(w.capitalize() if w.isascii() else w[:1] + w[1:].replace("I", "ı").replace("İ", "i").lower() for w in a.split()))
            ad = " / ".join(sorted(tek.values()))
        else:
            ad = max(adlar, key=len)
        out.append((ad, sorted(k, key=lambda o: o["gun"])))
    return sorted(out, key=lambda g: -sum(o["eksik"] for o in g[1] if o["eksik"] >= ESIK))


def _iso(d):
    return f"{d.day:02d}.{d.month:02d}.{d.year}"


def build(env=None):
    import checks as C
    import elektra_api as E
    bugun = C.tr_bugun()
    # Ocak–haziranda geçen yıl da görünür; muhasebe yıl başından okunur ki devreden borç (Açılış Fişi) hesaba girsin.
    bas = dt.date((bugun - dt.timedelta(days=183)).year, 1, 1)
    once = dt.date(bas.year - 1, 1, 1)
    from concurrent.futures import ThreadPoolExecutor
    al = lambda k, a, b: E.fetch_account_statement(k, a.isoformat(), b.isoformat(), env=env)
    with ThreadPoolExecutor(4) as ex:
        bu = [ex.submit(al, k, bas, bugun) for k in ("102", "195", "320")]
        eski = [ex.submit(al, k, once, bas - dt.timedelta(days=1)) for k in ("102", "195", "320")]
        fat = ex.submit(_faturalar, env, once)
        bank, avans, satici = (f.result() for f in bu)
        gecen, faturalar = tuple(f.result() for f in eski), fat.result()
    if len(bank) < 50 or len(faturalar) < 50:       # belge listesi boşsa HER ödeme, banka boşsa HİÇBİRİ eksik görünürdü
        raise RuntimeError(f"muhasebe verisi eksik geldi (banka {len(bank)}, fatura {len(faturalar)}) — sayfa üretilmedi")
    od = hesapla(bank, avans, satici, faturalar, bas, gecen)
    esc, tl = C.esc, lambda x: C.tl(x)
    for o in od:
        o["eksik"] = 0.0 if o["belge"] or o["beklenmez"] else o.get("kalan", o["tutar"])
    acik = [o for o in od if o["eksik"] > 0]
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
    baslik = "<tr><th>Tarih</th><th>Kime ödendi</th><th>Nasıl</th><th class='r'>Faturası gelmeyen</th></tr>"
    ilk = dt.date(*aylar[-1], 1)
    ana = [o for o in acik if not o["yd"] and o["eksik"] >= ESIK and o["gun"] >= ilk]
    donem = f"{C.TR_MON_FULL[aylar[-1][1]]} – {C.TR_MON_FULL[aylar[0][1]]} {aylar[0][0]}"

    # ---- 1) Kime göre: her alıcının ödemeleri tek tek
    def belge_hucre(o):
        if o["eksik"] >= ESIK and o["tutar"] - o["eksik"] <= 1:
            return "<span class='fk-y'>✗ belgesi yok</span>"
        if o["eksik"] >= ESIK:
            return f"<span class='fk-y'>✗ {tl(o['eksik'])} ₺ eksik</span><div class='ks'>{tl(o['tutar'] - o['eksik'])} ₺ belgesi var</div>"
        b = o["belge"]
        return f"<span class='fk-v'>✓ {esc(b[0])}</span> <span class='ks'>{_iso(b[1])}</span>" if b else "<span class='fk-v'>✓ belgesi var</span>"

    def grup_html(ad, k):
        e = [o for o in k if o["eksik"] >= ESIK]
        eks, ode = sum(o["eksik"] for o in e), sum(o["tutar"] for o in k)
        r = "".join(f"<tr><td class='mono'>{_iso(o['gun'])}</td><td>{esc(goster_ad(o['ad']))}"
                    + (f"<div class='ac'>{esc(o['acik'])}</div>" if o["acik"] else "")
                    + f"</td><td>{'Kart' if o['kart'] else 'Havale'}</td><td class='r money'>{tl(o['tutar'])} ₺</td><td>{belge_hucre(o)}</td></tr>" for o in k)
        return (f"<details class='fk-g'><summary><div class='u'><b>{esc(ad)}</b><span class='money'>{tl(eks)} ₺</span></div>"
                f"<div class='a'>{len(e)} ödemenin belgesi yok · toplam ödenen {tl(ode)} ₺ · belgesi olan {tl(ode - eks)} ₺</div>"
                f"<div class='bar'><i style='width:{max(0, (ode - eks) / ode * 100):.1f}%'></i></div></summary>"
                f"<div class='tw'><table class='fk-t'><tr><th>Tarih</th><th>Kime / ne için</th><th>Nasıl</th><th class='r'>Ödenen</th><th>Belge</th></tr>{r}</table></div></details>")
    gruplar = grupla([o for o in od if o["gun"] >= ilk])
    b_eks = lambda k: sum(o["eksik"] for o in k if o["eksik"] >= ESIK)
    ust, alt = [g for g in gruplar if b_eks(g[1]) >= 5000], [g for g in gruplar if b_eks(g[1]) < 5000]
    sekme.append(f"<button class='on' data-m='kime'>Kime göre<i>{len(gruplar)}</i></button>")
    bolum.append(
        f"<div class='gg-m on' id='kime'><div class='fk-say'><b>{tl(sum(o['eksik'] for o in ana))} ₺</b><span>{donem}: "
        f"{tl(ESIK)[:-3]} ₺ ve üstü <b style='font-size:inherit;color:inherit'>{len(ana)} ödemenin</b> faturası ya da fişi gelmemiş</span></div>"
        "<p class='lead'>Satıra tıklayınca o kişiye ya da firmaya yapılan ödemeler tek tek açılır. Yeşil kısım belgesi gelen, kırmızı kısım gelmeyen. "
        "Parça parça ödenenlerde önemli olan <b>toplam farktır</b>; faturalar eskiden yeniye düşülür.</p>"
        + "".join(grup_html(*g) for g in ust)
        + (f"<details class='fk-d'><summary>5.000 ₺ altı diğerleri <small>· {len(alt)} kişi/firma, {tl(sum(b_eks(k) for _, k in alt))} ₺</small></summary>"
           + "".join(grup_html(*g) for g in alt) + "</details>" if alt else "") + "</div>")

    # ---- 2) Haftalık kontrol: son 8 hafta
    pzt = bugun - dt.timedelta(days=bugun.weekday())
    hh, gecikmis = [], [o for o in ana if YENI_GUN < (bugun - o["gun"]).days <= 35]
    for w in range(8):
        a, z = pzt - dt.timedelta(days=7 * w), pzt - dt.timedelta(days=7 * w - 6)
        h = sorted((o for o in ana if a <= o["gun"] <= z), key=lambda o: -o["eksik"])
        ad = (f"{a.day}–{z.day} {C.TR_MON_FULL[z.month]}" if a.month == z.month else f"{a.day} {C.TR_MON_FULL[a.month]} – {z.day} {C.TR_MON_FULL[z.month]}")
        if a > max(gun(r.get("RECEIPTDATE")) for r in bank):
            ic = "<div class='lead'>Banka hareketleri muhasebeye henüz işlenmemiş; işlenince burada görünür.</div>"
        elif h:
            ic = f"<div class='tw'><table class='fk-t'>{baslik}{''.join(map(satir, h))}</table></div>"
        else:
            ic = "<div class='empty'>✓ Bu haftanın bütün ödemelerinin faturası ya da fişi var.</div>"
        hh.append(f"<div class='fk-h'><h3>{ad}{' (bu hafta)' if not w else ''} <small>· {len(h)} ödeme, {tl(sum(o['eksik'] for o in h))} ₺</small></h3>{ic}</div>")
    sekme.append(f"<button data-m='hafta'>Haftalık kontrol<i>{len(gecikmis)}</i></button>")
    bolum.append(f"<div class='gg-m' id='hafta'><div class='fk-say'><b>{len(gecikmis)}</b><span>ödemenin üzerinden 7 gün geçti, "
                 f"faturası hâlâ gelmedi (son 5 hafta, {tl(sum(o['eksik'] for o in gecikmis))} ₺)</span></div>"
                 "<p class='lead'>Her hafta bir kez bakın: burada görünen satıcıdan fatura isteyin. Fatura gelince satır kendiliğinden kalkar.</p>"
                 + "".join(hh) + "</div>")
    for i, (y, a) in enumerate(aylar):
        ay = [o for o in acik if (o["gun"].year, o["gun"].month) == (y, a)]
        yd, asil = [o for o in ay if o["yd"]], [o for o in ay if not o["yd"]]
        buyuk = sorted((o for o in asil if o["eksik"] >= ESIK), key=lambda o: -o["eksik"])
        kucuk = sorted((o for o in asil if o["eksik"] < ESIK), key=lambda o: -o["eksik"])
        top, on, mid = sum(o["eksik"] for o in buyuk), "", f"f{y}{a:02d}"
        ozet[(y, a)] = (len(buyuk), top)
        ad = C.TR_MON_FULL[a] + ("" if y == bugun.year else f" {y}")
        sekme.append(f"<button class='{on.strip()}' data-m='{mid}'>{ad}<i>{len(buyuk)}</i></button>")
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
    liste = [[_iso(o["gun"]), goster_ad(o["ad"]), o["acik"], "Şirket kartı" if o["kart"] else "Havale / EFT", round(o["tutar"], 2),
              round(o["tutar"] - o["eksik"], 2), round(o["eksik"], 2)] for o in sorted(ana, key=lambda o: o["gun"])]
    dugme = ("<div class='fk-ar'><button id='fkXls'>⤓ Excel'e indir (muhasebeciye gönder)</button><button id='fkPrn'>🖨 Yazdır / PDF</button></div>")
    js = ("<script>(function(){var L=" + json.dumps(liste, ensure_ascii=False).replace("</", "<\\/") + ";" + _JS + "})();</script>")
    body = (f"{C.SALES_CSS}{C.GG_CSS}{CSS}<div class='lock'>🔒 Yalnız yönetici</div>{fresh}{dugme}"
            f"<div class='mtabs'>{''.join(sekme)}</div>{''.join(bolum)}{note}{C.GG_JS}{js}")
    top = sum(o["eksik"] for o in gecikmis)
    return {"label": "Gelmeyen Faturalar", "count": len(gecikmis), "count_label": "fatura gelmedi (son 5 hafta)",
            "tone": "bad" if gecikmis else "ok",
            "sub": f"son 5 haftada {len(gecikmis)} ödeme, {tl(top)} ₺ · {donem} toplam {len(ana)} ödeme, {tl(sum(o['eksik'] for o in ana))} ₺",
            "updated": C.now_str(), "html": C.PAGE(None, "Gelmeyen Faturalar", "", body)}

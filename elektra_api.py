#!/usr/bin/env python3
"""
elektra_api.py — ElektraWeb JSON API client. Primary data source for paycheck.py.

Elektra has a real API, so we don't need a browser at all. `elektra.py` (Playwright)
stays as a fallback / discovery aid; this module is what the daily check should use.

Everything below was reverse engineered from the public frontend bundle
(app.elektraweb.com/main.*.js) and verified live as far as is possible without
credentials.

PROTOCOL (verified)
    Every call is  POST {base}{Action}  with a JSON body whose "Action" repeats the
    path. Auth is a LoginToken carried on subsequent calls.

    1. Resolve the tenant's API host — unauthenticated, confirmed working:
         POST https://wololo.elektraweb.com/GetEndpoint
         {"Action":"GetEndpoint","Fields":["TENANTUID","API_URL","USE_IDP"],
          "Tenant":"29481"}
         -> {"API_URL":"https://api.s06.elektraweb.com/",
             "TENANTUID":"6FF96EDC-1DCD-464E-95EA-C0E4354F8855","USE_IDP":false}
         Riva lives on server s06 and does NOT use SSO, so usercode/password works.

    2. Login:
         POST {base}Login  {"Action":"Login","Usercode":…,"Password":…,"Tenant":"29481"}
         -> {"Success":true,"LoginToken":…,"AdminLevel":…,"RoleName":…}
         Response Code 20/30/31 = two-factor challenge (needs AuthCode).
         ttCaptchaId / ttCaptchaCode exist for captcha challenges.

    3. Query — a generic SQL-ish interface over tables/views. Captured from the real
       client, so this is the exact shape the server expects:
         POST {base}Select/QA_HOTEL_RESERVATION
         {"Action":"Select","Object":"QA_HOTEL_RESERVATION","Select":[cols],
          "Where":[true,{"Column":"HOTELID","Operator":"=","Value":29481}],
          "OrderBy":[{"Column":"CHECKIN","Direction":"DESC"}],
          "Paging":{"ItemsPerPage":100,"Current":1},"TotalCount":false,"Joins":[]}
       -> {"ResultSets":[[ {row}, … ]], "DataTypes":…, "TotalCount":…}
       Rows live in ResultSets[0]. Note the literal `true` seeding Where, and that
       the object name appears BOTH in the path and in the body.

    Confirmed live WITHOUT credentials:
      * POST /Echo   {"Action":"Echo","Data":"rivacheck"} -> {"Data":"rivacheck"} 200
      * POST /Select without a token -> 403 "You do not have permission to Select
        on {{HOTEL}}."  — the API is live and enforcing permissions.

    Other actions seen in the bundle / live traffic: Insert, Update, Execute,
    Function, GetConfig, Logout, LockScreen, RemoteLogin, SSO, HtmlToPdf, GetLog.
    Config for a screen: POST {base}GetConfig/grid.res-all.config

RESERVATION VIEW — QA_HOTEL_RESERVATION (verified). Its columns match the "Günlük
Kontrol" layout: ROOMNO, ROOMSTATE, AGENCY, GUESTNAMES, CHECKIN, CHECKOUT, ADULT,
GUESTBALANCE, AGENCYBALANCE, GENERALBALANCE, AVERAGENIGHTPRICE, CURRENCYRATE,
CURRENCYCODE, RESSTATE, RESID.
GENERALBALANCE is the "Genel Bakiye" the whole check turns on.
"""
import argparse, base64, datetime as dt, hashlib, hmac, json, os, pathlib, re, struct, sys, time
from concurrent.futures import ThreadPoolExecutor

import requests

GET_ENDPOINT_URL = "https://wololo.elektraweb.com/GetEndpoint"
DEFAULT_TENANT = "29481"          # Riva Hotel Alsancak
TIMEOUT = 60

# Grid column -> our field name. Column names verified from the frontend bundle.
FIELD_MAP = {
    "ROOMNO": "room",
    "AGENCY": "agency",
    "GUESTNAMES": "guest",
    "CHECKIN": "checkin",
    "CHECKOUT": "checkout",
    "GUESTBALANCE": "misafir_bakiye",
    "AGENCYBALANCE": "acenta_bakiye",
    "GENERALBALANCE": "genel_bakiye",
    "AVERAGENIGHTPRICE": "ort_oda",
    "MCTOTALPRICE": "toplam",    # master-currency (TL) total; TOTALPRICE is booking-currency
    "PAYMENTTYPE": "odeme_tipi",
    "CURRENCYCODE": "currency",
    "CURRENCYRATE": "kur",       # rezervasyon parasını TL'ye çevirir (EUR×kur=TL)
    "RESSTATE": "durum",
    "RESID": "rez_id",
    "ROOMSTATE": "oda_durum",
    "ADULT": "yetiskin",
}
SELECT_COLUMNS = list(FIELD_MAP.keys())

# VERIFIED: this is the view behind app/grid/res-all/reservation. Captured from the
# real client, which posts to Select/QA_HOTEL_RESERVATION. Guessing was hopeless —
# the API returns an identical 403 for "no permission" and "no such object".
RES_OBJECT = "QA_HOTEL_RESERVATION"

class ElektraError(RuntimeError):
    """Anything that stopped us getting the data. Never means 'everyone paid'."""


def load_env(path=".env"):
    """Config from a `.env` file if present, else from OS environment variables. On the
    office PC the creds live in `.env`; in CI (GitHub Actions) there is NO .env file —
    the secrets arrive as environment variables. So read `.env` when it exists, then fill
    any missing ELEKTRA_/DASH_/CARD_/GITHUB_ keys from os.environ. Dependency-free (no
    python-dotenv) so the Windows build needs nothing but `requests`."""
    env = {}
    if os.path.exists(path):
        for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    # os.environ fallback (CI/secrets) — .env stays authoritative where it set a key.
    for k, v in os.environ.items():
        if k.startswith(("ELEKTRA_", "DASH_", "CARD_", "GITHUB_")) and not env.get(k):
            env[k] = v
    for k in ("ELEKTRA_USER", "ELEKTRA_PASS"):
        if not env.get(k):
            raise ElektraError(f"{k} not set — {path} yok ve ortam değişkeni de tanımsız.")
    return env


class Elektra:
    def __init__(self, tenant=DEFAULT_TENANT):
        self.tenant = tenant
        self.base = None
        self.token = None
        self.s = requests.Session()

    def _post(self, path, body, auth=True, action_name=None):
        """POST {base}{path}. The body's Action is the bare action name, while the
        path may carry the object too (e.g. path='Select/QA_HOTEL_RESERVATION',
        Action='Select') — that is what the real client does."""
        if not self.base:
            raise ElektraError("call resolve_endpoint() first")
        payload = {"Action": action_name or path, **body}
        headers = {"Content-Type": "application/json"}
        if auth and self.token:
            payload["LoginToken"] = self.token
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            r = self.s.post(self.base + path, json=payload, headers=headers,
                            timeout=TIMEOUT)
        except requests.RequestException as e:
            raise ElektraError(f"{path} request failed: {e}") from e
        if r.status_code == 403:
            raise ElektraError(f"{path} denied (403): {r.text[:200]}")
        if not r.ok:
            raise ElektraError(f"{path} HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except ValueError:
            raise ElektraError(f"{path} returned non-JSON: {r.text[:200]}")

    def resolve_endpoint(self):
        try:
            r = requests.post(GET_ENDPOINT_URL, json={
                "Action": "GetEndpoint",
                "Fields": ["TENANTUID", "API_URL", "USE_IDP"],
                "Tenant": self.tenant}, timeout=TIMEOUT)
            r.raise_for_status()
            d = r.json()
        except requests.RequestException as e:
            raise ElektraError(f"GetEndpoint failed: {e}") from e
        self.base = d.get("API_URL") or d.get("Endpoint")
        if not self.base:
            raise ElektraError(f"no API_URL for tenant {self.tenant}: {d}")
        if not self.base.endswith("/"):
            self.base += "/"
        # 18.11.2026 ~08:55 TR: GetEndpoint bu otel için USE_IDP=True döndürmeye başladı
        # ve buradaki eski `raise` panonun TÜM bölümlerini durdurdu (her yayın iptal).
        # Oysa kullanıcı adı/parola ile Login aynı gün hâlâ çalışıyordu. Bayrak tek
        # başına girişin imkânsız olduğunu göstermiyor: girişi dene, reddedilirse
        # login() hatası SSO'yu ayrıca anar.
        self.uses_idp = bool(d.get("USE_IDP"))
        return self.base

    def echo(self, data="ping"):
        return self._post("Echo", {"Data": data}, auth=False)

    def login(self, usercode, password, auth_code=None):
        body = {"Usercode": usercode, "Password": password, "Tenant": self.tenant}
        if auth_code:
            body["AuthCode"] = auth_code
        d = self._post("Login", body, auth=False)
        code = d.get("Code")
        if code is not None and str(code).isdigit() and int(code) in (20, 30, 31):
            raise ElektraError(
                f"login needs two-factor auth (Code {code}: {d.get('Message')}; AuthCode "
                f"{'gönderildi' if auth_code else 'gönderilmedi'}). Pass --auth-code, or "
                "set ELEKTRA_TOTP_SECRET for unattended cron runs.")
        if not d.get("LoginToken"):
            sso = (" — bu otel Elektra'da SSO (USE_IDP) olarak işaretli; parola girişi "
                   "kapatılmış olabilir") if getattr(self, "uses_idp", False) else ""
            raise ElektraError(f"login rejected{sso}: {json.dumps(d, ensure_ascii=False)[:300]}")
        self.token = d["LoginToken"]
        return d

    def select(self, obj, columns=None, where=None, order_by=None, per_page=100,
               max_pages=200):
        """Select rows, following pagination. Verified against the live API.

        Request shape copied from what the res-all grid actually sends:
          POST {base}Select/{Object}
          {"Action":"Select","Object":…,"Select":[…],
           "Where":[true, {"Column":…,"Operator":…,"Value":…}],
           "OrderBy":[…],"Paging":{"ItemsPerPage":100,"Current":1},
           "TotalCount":false,"Joins":[]}

        The leading `true` in Where is not a typo — the server builds "WHERE true AND
        …", so the list seeds with a literal true and every real condition ANDs onto
        it. Omitting it returns an error.
        """
        rows, page = [], 1
        while True:
            body = {
                "Object": obj,
                "Select": columns or [],
                "Where": [True] + list(where or []),
                "OrderBy": order_by or [],
                "Paging": {"ItemsPerPage": per_page, "Current": page},
                "TotalCount": False,
                "Joins": [],
            }
            d = self._post(f"Select/{obj}", body, action_name="Select")
            sets = d.get("ResultSets") if isinstance(d, dict) else None
            if not isinstance(sets, list) or not sets:
                raise ElektraError("unexpected Select response shape: "
                                   f"{json.dumps(d, ensure_ascii=False)[:300]}")
            batch = sets[0] or []
            rows.extend(batch)
            if len(batch) < per_page or page >= max_pages:
                return rows
            page += 1

    def function(self, name, parameters, per_page=50000):
        """Call a server FUNCTION (as opposed to a Select over a view).

        Captured from the room-calendar screen:
          POST {base}Function/FN_ROOMCALENDAR_BASIC
          {"Action":"Function","Object":"FN_ROOMCALENDAR_BASIC",
           "Parameters":{…},"Paging":{"Current":1,"ItemsPerPage":50000},
           "LoginToken":…}
        The result is a list of result-sets; the rows are in the first one.
        """
        d = self._post(f"Function/{name}",
                       {"Object": name, "Parameters": parameters,
                        "Paging": {"Current": 1, "ItemsPerPage": per_page}},
                       action_name="Function")
        if isinstance(d, list) and d and isinstance(d[0], list):
            return d[0]
        if isinstance(d, dict):
            sets = d.get("ResultSets")
            if isinstance(sets, list) and sets:
                return sets[0] or []
        raise ElektraError(f"unexpected Function/{name} response shape: "
                           f"{json.dumps(d, ensure_ascii=False)[:200]}")


def normalise(rec):
    return {FIELD_MAP[k.upper()]: v for k, v in rec.items() if k.upper() in FIELD_MAP}


def totp(secret, now=None):
    """6 haneli TOTP kodu (RFC 6238, 30 sn, SHA1) — telefondaki doğrulama uygulamasının
    ürettiğinin aynısı. 21.11.2026'dan beri Elektra API kullanıcısında 2FA zorunlu
    (Login → Code 20 "2FA setup must be completed"); cron'un kodsuz girebilmesi için
    kurulum anahtarı ELEKTRA_TOTP_SECRET olarak .env / GitHub Secrets'ta durur."""
    key = base64.b32decode(secret.replace(" ", "").upper() + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", int((now or time.time()) // 30)), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


# 03.12.2026: Elektra "API kullanıcısından aşırı istek" uyarısı verdi. Ölçüm: bir pano derlemesi 344 istek,
# bunun 106'sı Login (her bölüm connect() ile baştan giriş yapıyordu). Artık aynı süreç içinde tek giriş
# yapılır ve oturum paylaşılır; ORTAK_SURE dolunca yeniden girilir.
_ORTAK = {}
ORTAK_SURE = 30 * 60   # sn


def connect(env=None):
    env = env or load_env()
    tenant = env.get("ELEKTRA_HOTELID", DEFAULT_TENANT)
    anahtar = (str(tenant), env.get("ELEKTRA_USER"))
    kayit = _ORTAK.get(anahtar)
    if kayit and kayit[0].token and time.time() - kayit[1] < ORTAK_SURE:
        return kayit[0], env
    e = Elektra(tenant)
    e.resolve_endpoint()
    code = env.get("ELEKTRA_AUTHCODE")
    if not code and env.get("ELEKTRA_TOTP_SECRET"):
        code = totp(env["ELEKTRA_TOTP_SECRET"])
    e.login(env["ELEKTRA_USER"], env["ELEKTRA_PASS"], code)
    _ORTAK[anahtar] = (e, time.time())
    return e, env


def fetch_arrivals(date, env=None, raw=False):
    """Reservations whose arrival (CHECKIN) falls on `date` (YYYY-MM-DD).

    Mirrors the res-all grid filtered to Geliş = date. HOTELID is not optional —
    the view spans hotels, so without it you would be checking someone else's.
    """
    e, env = connect(env)
    obj = env.get("ELEKTRA_RES_OBJECT", RES_OBJECT)
    hotel_id = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(obj, SELECT_COLUMNS, where=[
        {"Column": "HOTELID", "Operator": "=", "Value": hotel_id},
        {"Column": "CHECKIN", "Operator": ">=", "Value": f"{date} 00:00:00"},
        {"Column": "CHECKIN", "Operator": "<=", "Value": f"{date} 23:59:59.999"},
    ], order_by=[{"Column": "CHECKIN", "Direction": "ASC"}])
    return rows if raw else [normalise(r) for r in rows]


def _connected_select(where, order_by=None, env=None, raw=False):
    e, env = connect(env)
    obj = env.get("ELEKTRA_RES_OBJECT", RES_OBJECT)
    hotel_id = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(obj, SELECT_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hotel_id}] + where,
                    order_by=order_by)
    return rows if raw else [normalise(r) for r in rows]


def fetch_checkouts(date, env=None, raw=False):
    """Reservations whose departure (CHECKOUT) falls on `date`. The walkout check:
    a guest who left with a net balance owed."""
    return _connected_select(
        [{"Column": "CHECKOUT", "Operator": ">=", "Value": f"{date} 00:00:00"},
         {"Column": "CHECKOUT", "Operator": "<=", "Value": f"{date} 23:59:59.999"}],
        order_by=[{"Column": "CHECKOUT", "Direction": "ASC"}], env=env, raw=raw)


def fetch_inhouse(env=None, raw=False):
    """All guests currently in house, regardless of arrival date — so a multi-night
    stay building an unpaid balance is caught, not just yesterday's arrivals."""
    return _connected_select(
        [{"Column": "RESSTATE", "Operator": "=", "Value": "InHouse"}],
        order_by=[{"Column": "CHECKOUT", "Direction": "ASC"}], env=env, raw=raw)


def fetch_departed_range(frm, to, env=None, raw=False):
    """Checkouts across a date range [frm, to] — for sweeping several days of
    departures at once (e.g. catching a walkout missed over a weekend)."""
    return _connected_select(
        [{"Column": "CHECKOUT", "Operator": ">=", "Value": f"{frm} 00:00:00"},
         {"Column": "CHECKOUT", "Operator": "<=", "Value": f"{to} 23:59:59.999"},
         {"Column": "RESSTATE", "Operator": "=", "Value": "CheckOut"}],
        order_by=[{"Column": "CHECKOUT", "Direction": "ASC"}], env=env, raw=raw)


# ---------------------------------------------------------------------------
# Extended fetchers for the owner-control lists (cash/POS reconciliation,
# cancels, discounts, balances, stats). These return RAW rows (original column
# names) so the check modules can read the full reservation / folio model.
# ---------------------------------------------------------------------------

RES_EXT_COLUMNS = [
    "RESID", "ROOMNO", "GUESTNAMES", "AGENCY", "CHECKIN", "CHECKOUT",
    "RESSTATE", "RESSTATEID", "GENERALBALANCE", "GUESTBALANCE", "AGENCYBALANCE",
    "TOTALPRICE", "AVERAGENIGHTPRICE", "PAIDAMOUNT", "NIGHT", "ADULT",
    "ROOMTYPE", "SOURCE", "RATECODE", "PAYMENTTYPENAME", "CURRENCYCODE", "CURRENCYRATE",
    "CANCEL_DATE", "CANCELUSER", "CREATORUSER", "UPDATEUSER", "CREATEDATE",
]


def fetch_reservations(where, env=None, columns=None, order_by=None):
    """Raw reservation rows for an arbitrary WHERE (HOTELID is prepended). Original
    column names are kept untouched — the control lists want the full model."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    return e.select(env.get("ELEKTRA_RES_OBJECT", RES_OBJECT), columns or RES_EXT_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid}] + list(where),
                    order_by=order_by, per_page=500)


def fetch_reservations_between(col, frm, to, env=None, extra=None, columns=None):
    """Reservations whose `col` (CHECKIN / CHECKOUT / CANCEL_DATE …) is in [frm, to]."""
    w = [{"Column": col, "Operator": ">=", "Value": f"{frm} 00:00:00"},
         {"Column": col, "Operator": "<=", "Value": f"{to} 23:59:59.999"}]
    return fetch_reservations(w + list(extra or []), env=env, columns=columns,
                              order_by=[{"Column": col, "Direction": "ASC"}])


FOLIO_OBJECT = "QA_HOTEL_FOLIO"
FOLIO_COLUMNS = [
    "ID", "RESID", "ROOMNO", "GUESTNAMES", "AGENCY", "DEPNAME", "DEPCODE",
    "DEPTTYPE", "DEPTTYPENAME", "TYPE", "REVENUENAME", "TOTAL", "CTOTAL",
    "CURRENCY", "USERCODE", "USERFULLNAME", "FOLIODATE",
]


def fetch_folio(frm, to, env=None, columns=None):
    """Folio lines (charges + collections) with FOLIODATE in [frm, to] — raw rows.

    DEPTTYPENAME 'PAYMENT' rows are collections; DEPNAME is the method
    (Cash / Credit Card / Havale / CityLedger). 'REVENUE' rows are charges.
    TYPE in ('Discount','Rebate') are price reductions. USERFULLNAME is who did it."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    return e.select(FOLIO_OBJECT, columns or FOLIO_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "FOLIODATE", "Operator": ">=", "Value": f"{frm} 00:00:00"},
                           {"Column": "FOLIODATE", "Operator": "<=", "Value": f"{to} 23:59:59.999"}],
                    per_page=1000)


# Ön Kasa (front-cash) hareket defteri — Elektra'nın /app/grid/front-cash detayının
# (QA_EASYPMS_DAILYCASHDETAIL, grid.front-cash2.config'ten) kaynağı. Nakdin resepsiyon →
# otel kasası → banka yolculuğunu görünür kılar. TYPE: 'Folio Cash'/'Folio Credit Card'/
# 'Folio Wire Transfer'/'Folio Cityledger' (misafir tahsilatı) ve 'Safe Advance' (kasalar
# arası devir / bankaya yatırma / nakit gider — hepsi tek tip, notla ayrılır). CASHTAKEN =
# kasaya giren, CASHGIVEN = kasadan çıkan; LOCALAMOUNT = TL tutar. NOT: giderler de nakitten
# ödendiği ve notlar serbest-metin olduğu için OTOMATİK hırsızlık-flag'i GÜVENİLİR DEĞİL —
# bu veriyi yalnızca ŞEFFAF GÖSTERİM için kullan; sahip kendi iş akışıyla farkı görür.
CASHDETAIL_OBJECT = "QA_EASYPMS_DAILYCASHDETAIL"


def fetch_cash_detail(frm, to, env=None):
    """Ön Kasa hareketleri (nakit/kart/havale tahsilat + kasa devir/banka/gider) [frm,to]."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    return e.select(CASHDETAIL_OBJECT, None,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "DATE", "Operator": ">=", "Value": f"{frm} 00:00:00"},
                           {"Column": "DATE", "Operator": "<=", "Value": f"{to} 23:59:59.999"}],
                    per_page=2000, max_pages=10)


# The view behind /app/grid/res-guest-balance-list. FOLIO_BALANCE is the NET folio
# balance with FOLIO ROUTING already consolidated (a reservation whose folio is routed
# to another shows 0 here; the target carries the combined balance) and agency
# prepayments already netted. So FOLIO_BALANCE > 0 == the folio genuinely owes money
# (red in Elektra), whichever side (GUEST_BALANCE or AGENCY_BALANCE) it sits on. This is
# why per-reservation GENERALBALANCE misses cases: an agency-side debt or a routed folio.
GUESTFOLIO_OBJECT = "QA_HOTEL_RESERVATION_GUESTFOLIOS"


def fetch_guest_folios(env=None):
    """res-guest-balance-list rows: in-house + last-180-day check-outs. Columns include
    RESID, ROOMNO, GUESTNAMES, AGENCY, CHECKINDATE, CHECKOUTDATE, RESSTATEID (3=InHouse,
    4=CheckOut), FOLIO_BALANCE, GUEST_BALANCE, AGENCY_BALANCE."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    since = (dt.date.today() - dt.timedelta(days=180)).isoformat()
    inhouse = e.select(GUESTFOLIO_OBJECT, None, where=[
        {"Column": "HOTELID", "Operator": "=", "Value": hid},
        {"Column": "RESSTATEID", "Operator": "=", "Value": 3}], per_page=1000, max_pages=20)
    recent_out = e.select(GUESTFOLIO_OBJECT, None, where=[
        {"Column": "HOTELID", "Operator": "=", "Value": hid},
        {"Column": "RESSTATEID", "Operator": "=", "Value": 4},
        {"Column": "CHECKOUTDATE", "Operator": ">=", "Value": f"{since} 00:00:00"}],
        per_page=1000, max_pages=20)
    return inhouse + recent_out


# Kredili Hesaplar (/app/grid/credit-accounts) backing view, discovered via
# GetConfig {"ConfigName":"grid.credit-accounts.config"} -> Object QA_ACCOUNTS.
ACCOUNTS_OBJECT = "QA_ACCOUNTS"
ACCOUNTS_COLUMNS = ["HOTELID", "CODE", "NAME", "ISLEAF", "LOCALDEBIT", "LOCALCREDIT",
                    "LOCALBALANCE", "BALANCETEXT", "CURRENCYCODE"]


def fetch_credit_accounts(env=None):
    """Chart-of-accounts rows. For receivables use the 'Alıcılar' accounts (CODE starts
    '120.', ISLEAF). LOCALBALANCE is the cumulative NET balance in local currency (TL);
    BALANCETEXT '(D)' == a debit balance == the account owes the hotel (receivable), '(C)'
    == we owe them. (The live grid's period 'Bakiye' comes from a recalc proc we don't run;
    LOCALBALANCE is the persisted net.)"""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    return e.select(ACCOUNTS_OBJECT, ACCOUNTS_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid}],
                    per_page=2000, max_pages=10)


# The Elektra 'Hesap İşlemleri' (account statement / ekstre) grid is backed by the proc
# SP_ACC_TRANS_WITH_STARTING_BALANCE (found via grid.account-transactions.config: rowAction
# "Transactions"). It returns EVERY posting under a master code with the correct
# per-transaction LOCALDEBIT/LOCALCREDIT — the LIVE figures. This matters because the cached
# QA_ACCOUNTS.LOCALBALANCE lags reality until SP_ACCOUNTING_RECALCULATEBALANCES is run, so it
# both OVERSTATES (a paid-down agency still showing its old debt) and MISSES (a new debt still
# showing 0) real receivables. Verified live 08.2026: the proc's per-account totals match the
# Elektra ekstre exactly. Params: HOTELID, CODE (master, e.g. '120'), FROM, TO.
ACC_TRANS_PROC = "SP_ACC_TRANS_WITH_STARTING_BALANCE"


def fetch_account_balances(env=None, master_code="120"):
    """TRUE current balance of every leaf account under `master_code` ('120' = Alıcılar /
    receivables), from the statement proc (one Execute call), grouped by leaf ACCOUNTCODE.
    Each item: {CODE, NAME, LOCALBALANCE} where LOCALBALANCE = Σ(LOCALDEBIT − LOCALCREDIT);
    > 0 means the account owes the hotel (debit / receivable). Use this, NOT the stale cached
    balance, for who-owes-us figures. FROM spans all history so no opening balance is missed."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    d = e._post("Execute/" + ACC_TRANS_PROC,
                {"Object": ACC_TRANS_PROC, "Action": "Execute", "Select": ["*"],
                 "Parameters": {"HOTELID": hid, "CODE": master_code,
                                "FROM": "2000-01-01", "TO": "2099-12-31"}},
                action_name="Execute")
    # The proc endpoint returns [[...rows...]] (a list holding one result set).
    if isinstance(d, list):
        rows = d[0] if (d and isinstance(d[0], list)) else d
    else:
        rs = (d or {}).get("ResultSets") or [[]]
        rows = rs[0] if rs else []
    agg = {}
    for r in rows:
        code = str(r.get("ACCOUNTCODE") or "").strip()
        if not code or code == master_code:
            continue
        a = agg.setdefault(code, {"CODE": code,
                                  "NAME": (r.get("ACCOUNTNAME") or "").strip(),
                                  "LOCALBALANCE": 0.0})
        a["LOCALBALANCE"] += (r.get("LOCALDEBIT") or 0) - (r.get("LOCALCREDIT") or 0)
    return list(agg.values())



def fetch_account_statement(code, frm="2000-01-01", to="2099-12-31", env=None):
    """Hesap ekstresi: `code` (ana hesap ya da yaprak, ör. '320.0126') altındaki HER fiş
    satırı, ham haliyle (RECEIPTDATE, LOCALDEBIT/LOCALCREDIT, DOCTYPE, INVOICENUMBER,
    DETAILNOTES, RECEIPTNOTES, RECEIPTID …). Borçlar sayfası Bilsa carisinin aylık seyrini
    ve son hareketlerini buradan çıkarır. Yıl kapanış/açılış fişleri de gelir (RECEIPTNOTES
    'Kapanış Fişi' / 'Açılış Fişi'); bakiye seyrinde bunları ATLA, yoksa ocakta sıçrar."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    d = e._post("Execute/" + ACC_TRANS_PROC,
                {"Object": ACC_TRANS_PROC, "Action": "Execute", "Select": ["*"],
                 "Parameters": {"HOTELID": hid, "CODE": code, "FROM": frm, "TO": to}},
                action_name="Execute")
    if isinstance(d, list):
        return d[0] if (d and isinstance(d[0], list)) else d
    return ((d or {}).get("ResultSets") or [[]])[0]

# ---------------------------------------------------------------------------
# Muhasebe MİZANI — /app/grid/acctrialbalance4 ("Trial Balance") ekranının arkasındaki
# proc. GetConfig/grid.acctrialbalance4.config -> Object SP_EASYPMS_ACCOUNT_TRIALBALANCE4.
# Bir tarih aralığındaki HER hesabın (1 haneli sınıf, 2 haneli grup, 3 haneli ana hesap,
# alt kırılımlar) borç/alacak HAREKETİNİ ve bakiyesini döner. Vergi sayfası bunu kullanır:
# muhasebecinin işlediği her fiş/fatura/bordro buradadır — fatura listesi ise sadece
# faturaları görür, o yüzden vergi hesabı MİZANDAN yapılır.
# Kolonlar: CO=kod, NM=ad, D/C=dönem borç/alacak hareketi, DB/CB=borç/alacak bakiyesi.
# DİKKAT: kapanmış bir yılda (690/691/692 kapanış fişleri atıldıktan sonra) gelir/gider
# hesaplarının borcu ve alacağı eşitlenir; bu yüzden gelir-gider yalnızca CARİ yıl için
# anlamlıdır. Doğrulandı 20.08.2026 (07.2026 mizanı Elektra ekranıyla birebir).
# ---------------------------------------------------------------------------
TRIALBALANCE_PROC = "SP_EASYPMS_ACCOUNT_TRIALBALANCE4"


def fetch_trial_balance(frm, to, env=None):
    """Mizan for [frm, to] (YYYY-MM-DD): [{code, name, debit, credit, dbal, cbal}].
    debit/credit are the PERIOD movements, dbal/cbal the resulting balance. Codes
    arrive at every level ('6', '60', '600', '600.01', '600.01.0001') — pick the
    level you need by prefix/length; summing levels would double-count."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    d = e._post("Execute/" + TRIALBALANCE_PROC,
                {"Object": TRIALBALANCE_PROC, "Action": "Execute", "Select": ["*"],
                 "Parameters": {"HOTELID": hid, "FROMDATE": frm, "TODATE": to,
                                "FROMCODE": "", "TOCODE": "", "LNG": "TR", "LEVEL": 1}},
                action_name="Execute")
    if isinstance(d, list):
        rows = d[0] if (d and isinstance(d[0], list)) else d
    else:
        rows = ((d or {}).get("ResultSets") or [[]])[0]
    out = []
    for r in rows:
        code = str(r.get("CO") or "").strip()
        if not code:
            continue
        out.append({"code": code, "name": (r.get("NM") or "").strip(),
                    "debit": float(r.get("D") or 0), "credit": float(r.get("C") or 0),
                    "dbal": float(r.get("DB") or 0), "cbal": float(r.get("CB") or 0)})
    return out


# ---------------------------------------------------------------------------
# Room changes (Oda Değişimi) — the report behind /app/grid/room-changerapor.
# Backing view Q_HOTELROOMCHANGE, discovered from GetConfig/grid.room-changerapor
# .config and verified live (54 rows for 13–20.07 == the Elektra grid). Feeds the
# card-security check so a moved guest is not flagged as an unsold-room read.
# ---------------------------------------------------------------------------

# NOTE: the guest-folio view QA_HOTEL_RESERVATION_GUESTFOLIOS (res-guest-balance-list)
# exposes GUEST_BALANCE, but that GROSS figure over-counts on check-outs (an agency
# prepayment offsets it to zero net). "Bakiye Kontrolü" instead uses NET GENERALBALANCE
# from QA_HOTEL_RESERVATION — see checks.build_bakiye — which is the proven signal.

def fetch_channel_factors(env=None):
    """OTA channels the hotel pushes rates to, with each channel's PRICEFACTOR (rate
    multiplier) and currency. Backs "Parite Kontrolü": OTA price ≈ base × PRICEFACTOR.
    Source: FN_QUICKPANEL_CHANNELMANAGER (TYPEID=1) behind /app/grid/mini-channels."""
    e, env = connect(env)
    rows = e.function("FN_QUICKPANEL_CHANNELMANAGER", {"TYPEID": 1})
    out = []
    for r in rows:
        out.append({"name": (r.get("CHANNELMANAGERNAME") or "").strip(),
                    "factor": r.get("PRICEFACTOR"),
                    "currency_id": r.get("CURRENCYID"),
                    "active": bool(r.get("ACTIVE")),
                    "sendrates": bool(r.get("SENDRATES"))})
    return out


ROOMCHANGE_OBJECT = "Q_HOTELROOMCHANGE"


def fetch_room_changes(frm, to, env=None):
    """Room changes with RCDATE in [frm, to] (YYYY-MM-DD), mapped to the shape
    analyze.py wants: {when, guest, from_room, to_room, rez_id, user}."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(ROOMCHANGE_OBJECT,
                    ["RCDATE", "ROOMNO_FIRSTROOMID", "ROOMNO_LASTROOMID",
                     "GUESTNAMES", "USERCODE", "RESID"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "RCDATE", "Operator": ">=", "Value": f"{frm} 00:00:00"},
                           {"Column": "RCDATE", "Operator": "<=", "Value": f"{to} 23:59:59.999"}],
                    order_by=[{"Column": "RCDATE", "Direction": "ASC"}])
    out = []
    for r in rows:
        out.append({
            "when": str(r.get("RCDATE") or "")[:16],
            "guest": (r.get("GUESTNAMES") or "").strip(),
            "from_room": str(r.get("ROOMNO_FIRSTROOMID") or "").strip(),
            "to_room": str(r.get("ROOMNO_LASTROOMID") or "").strip(),
            "rez_id": str(r.get("RESID") or ""),
            "user": (r.get("USERCODE") or "").strip(),
        })
    return out


def fetch_notes(res_ids, env=None):
    """RESID -> ALLNOTES (a reservation's notes; the reception's 'Oda Notu' — the
    reason a room change was made, e.g. "321-322'YE RC OLDU YANGIN TADİLATI" — is
    concatenated here). Used to show WHY each room change happened, so an
    uncontrolled room change is auditable, not silent."""
    ids = sorted({int(r) for r in res_ids if str(r).strip().isdigit()})
    if not ids:
        return {}
    e, env = connect(env)
    hotel_id = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(RES_OBJECT, ["RESID", "ALLNOTES"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hotel_id},
                           {"Column": "RESID", "Operator": "IN", "Value": ids}])
    return {str(r["RESID"]): (r.get("ALLNOTES") or "").strip()
            for r in rows if (r.get("ALLNOTES") or "").strip()}


ROOMNOTE_TYPEID = 1005     # RES_NOTE_TYPE "Room Note" == the reception's "Oda Notu"


def fetch_room_notes(res_ids, env=None):
    """RESID -> the reservation's **Oda Notu** only (RES_NOTE type 1005 'Room Note'),
    where reception writes the ROOM-CHANGE reason (e.g. "411'den 401'e RC sigorta atma
    nedeniyle"). Unlike fetch_notes/ALLNOTES this does NOT mix in Channel/Checkin/Fiyat
    notes — those made the reason column show wrong text. A reservation can carry several
    Room Notes (appended over time); they are joined. Missing/empty -> not in the dict."""
    ids = sorted({int(r) for r in res_ids if str(r).strip().isdigit()})
    if not ids:
        return {}
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select("RES_NOTE", ["RESID", "NOTES", "NOTETYPEID", "TAKENTIME"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "NOTETYPEID", "Operator": "=", "Value": ROOMNOTE_TYPEID},
                           {"Column": "RESID", "Operator": "IN", "Value": ids}],
                    order_by=[{"Column": "TAKENTIME", "Direction": "ASC"}], per_page=2000)
    out = {}
    for r in rows:
        t = (r.get("NOTES") or "").strip()
        if not t:
            continue
        k = str(r.get("RESID"))
        out[k] = (out[k] + " · " + t) if k in out else t
    return out


def fetch_res_dates(res_ids, env=None):
    """RESID -> (checkin_date, checkout_date, checkin_time) — the guest's stay dates plus
    the ACTUAL arrival time (ARRIVALTIME, e.g. '11:46'). The check-in time separates a
    room change made at assignment (near/just after check-in — benign) from one made
    mid-stay (a real problem). ARRIVALTIME is a time-only field on the 1970 epoch date;
    CHECKINTIME is the planned/default 14:00, not the real arrival — so use ARRIVALTIME."""
    ids = sorted({int(r) for r in res_ids if str(r).strip().isdigit()})
    if not ids:
        return {}
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(RES_OBJECT, ["RESID", "CHECKINDATE", "CHECKIN", "CHECKOUT", "ARRIVALTIME"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "RESID", "Operator": "IN", "Value": ids}], per_page=2000)
    out = {}
    for r in rows:
        cin = str(r.get("CHECKINDATE") or r.get("CHECKIN") or "")[:10]
        cout = str(r.get("CHECKOUT") or "")[:10]
        atime = str(r.get("ARRIVALTIME") or "")
        cintime = atime[11:16] if len(atime) >= 16 else ""   # 'HH:MM'; '00:00' => not arrived
        out[str(r["RESID"])] = (cin, cout, "" if cintime == "00:00" else cintime)
    return out


def fetch_res_times(res_ids, env=None):
    """RESID -> (checkin_date, checkin_time, checkout_date, checkout_time). ACTUAL times:
    ARRIVALTIME (gerçek giriş) + DEPARTURETIME (gerçek çıkış). İkisi de 1970 epoch üstünde
    saat-only; '00:00' = henüz giriş/çıkış yok -> ''."""
    ids = sorted({int(r) for r in res_ids if str(r).strip().isdigit()})
    if not ids:
        return {}
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    rows = e.select(RES_OBJECT, ["RESID", "CHECKINDATE", "CHECKIN", "CHECKOUT",
                                 "ARRIVALTIME", "DEPARTURETIME"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "RESID", "Operator": "IN", "Value": ids}], per_page=2000)

    def hhmm(v):
        s = str(v or "")
        t = s[11:16] if len(s) >= 16 else ""
        return "" if t == "00:00" else t
    out = {}
    for r in rows:
        cin = str(r.get("CHECKINDATE") or r.get("CHECKIN") or "")[:10]
        cout = str(r.get("CHECKOUT") or "")[:10]
        out[str(r["RESID"])] = (cin, hhmm(r.get("ARRIVALTIME")), cout, hhmm(r.get("DEPARTURETIME")))
    return out


# One row PER GUEST per reservation (verified live 20.10.2026). Carries each guest's own
# GUESTPHONE (= the guest profile's PHONE) next to the reservation's CONTACTPHONE, and the
# guest's ID numbers (GUESTTCKN / GUESTPASSPORT). TCHD = all children (YCHD+ECHD); BABY is
# separate; a reservation with NO guest record still returns one row with GUESTID null. Heavy
# view: a 4-month CHECKOUT window timed out (>60 s), 14 days took 0.6 s — keep windows short.
RESGUEST_OBJECT = "QA_HOTEL_RESERVATION_GUEST"
RESGUEST_COLUMNS = ["RESID", "ROOMNO", "GUESTNO", "GUESTID", "GUESTNAME", "GUESTSURNAME",
                    "GUESTNAMES", "GUESTPHONE", "CONTACTPHONE", "GUESTTCKN", "GUESTPASSPORT",
                    "AGENCY", "ADULT", "TCHD", "BABY", "CHECKIN", "CHECKOUT",
                    "RESSTATE", "RESSTATEID", "CREATORUSER"]


def fetch_res_guests(where, env=None):
    """Raw per-guest rows for a WHERE (HOTELID is prepended), e.g. RESSTATE=InHouse."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    return e.select(RESGUEST_OBJECT, RESGUEST_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid}] + list(where),
                    per_page=500)


_CHECKIN_USERS = {}   # RESID -> (usercode, yerel saat); giriş bir kez yapılır → süreç boyunca sakla


def fetch_checkin_users(res_ids, env=None):
    """RESID -> (usercode, 'DD.MM HH:MM' local) of whoever performed the Check-In, read
    from each reservation's log ("Check-In (SP_EASYPMS_CHECKIN)" entry; USERID there is
    the staff usercode). LOGTIMEUTC is UTC; Turkey is UTC+3 all year. One GetLog
    call per reservation (~0.7 s), so pass only the ids you need; they run on a few
    parallel connections sharing ONE login (59 ids: 44 s serial). A reservation with no
    check-in entry is left out. Results are cached for the process (_CHECKIN_USERS), so the
    Eksik Bilgiler page and the Günlük Rapor tab built in the same run ask Elektra once."""
    ids = sorted({int(r) for r in res_ids if str(r).strip().isdigit()})
    need = [i for i in ids if i not in _CHECKIN_USERS]
    if not need:
        return {str(i): _CHECKIN_USERS[i] for i in ids if i in _CHECKIN_USERS}
    e, env = connect(env)

    def last_checkin(logs):
        best = None
        for lg in logs:
            if "CHECKIN" not in str(lg.get("ACTION") or "").upper().replace("-", ""):
                continue
            when = str(lg.get("LOGTIMEUTC") or "")[:19]
            if best is None or when > best[0]:
                best = (when, str(lg.get("USERID") or "").strip())
        return best

    def run(chunk):
        c = Elektra(e.tenant)
        c.base, c.token = e.base, e.token        # aynı oturum, iş parçacığı başına ayrı bağlantı
        return [(rid, last_checkin(_reservation_log(c, rid))) for rid in chunk]

    workers = min(6, len(need))
    with ThreadPoolExecutor(workers) as ex:
        found = [x for part in ex.map(run, [need[i::workers] for i in range(workers)]) for x in part]
    for rid, best in found:
        if not best:
            continue
        try:
            t = dt.datetime.strptime(best[0], "%Y-%m-%d %H:%M:%S") + dt.timedelta(hours=3)
            local = t.strftime("%d.%m %H:%M")
        except ValueError:
            local = ""
        _CHECKIN_USERS[rid] = (best[1], local)
    return {str(i): _CHECKIN_USERS[i] for i in ids if i in _CHECKIN_USERS}


# ---------------------------------------------------------------------------
# Room calendar — the occupancy source for the room-usage security check.
# ---------------------------------------------------------------------------
# FN_ROOMCALENDAR_BASIC is what draws the Oda Planı. Verified live 15.07.2026.
#
# FROM/TO select by OVERLAP, not by start date: asking FROM=2026-07-15 returned
# stays that checked in as far back as 2026-06-15 and were still running. That is
# exactly what the check needs — a guest staying 28.06 -> 05.07 must not be missed,
# or their room reads as unsold and innocent nights get flagged.
#
# RESSTATEID, verified against live data for 01–14.07.2026:
#   3  Konaklayan    guest in house      -> SOLD
#   4  Çıkış yapmış  guest checked out   -> SOLD
#   2  Rezervasyon/blocked. In a PAST window every one of these was an out-of-order
#      block, not a guest: GUESTNAMES reads TADİLAT / RAMPA / SPRINKLER / SİFON /
#      KAPI ARIZASI / KAPALI, AGENCY empty, and many are zero-length (checkin ==
#      checkout) or even reversed (05.07 -> 04.07). NOT a sale — counting these as
#      sold would hide the very thing we are looking for: a room marked under
#      maintenance but opened with a guest card.
ROOMCAL_FUNCTION = "FN_ROOMCALENDAR_BASIC"
SOLD_STATES = {3, 4}
BLOCK_STATE = 2
STATE_NAMES = {2: "Rezervasyon / blocked", 3: "Konaklayan", 4: "Çıkış yapmış"}


def fetch_room_calendar(frm, to, env=None, raw=False):
    """Calendar rows overlapping [frm, to] (YYYY-MM-DD)."""
    e, env = connect(env)
    rows = e.function(ROOMCAL_FUNCTION, {
        "FROM": frm, "TO": to, "ROOMTYPEIDS": None,
        "HOTELID": int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))})
    return rows if raw else to_occupancy(rows, frm, to)


def to_occupancy(rows, frm, to):
    """Split raw calendar rows into real guest occupancy vs maintenance blocks."""
    res, blocks = [], []
    for r in rows:
        rec = dict(room=str(r["ROOMNO"]),
                   guest=(r.get("GUESTNAMES") or "").strip(),
                   checkin=str(r["CHECKIN"])[:10],
                   checkout=str(r["CHECKOUT"])[:10],
                   rez_id=str(r.get("RESID") or r.get("ID") or ""),
                   state=r["RESSTATEID"],
                   state_name=STATE_NAMES.get(r["RESSTATEID"], str(r["RESSTATEID"])),
                   agency=(r.get("AGENCY") or "").strip())
        if r["RESSTATEID"] in SOLD_STATES:
            res.append(rec)
        elif r["RESSTATEID"] == BLOCK_STATE:
            blocks.append(rec)
    return {"fetched": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "from": frm, "to": to, "reservations": res, "blocks": blocks}


# ---------------------------------------------------------------------------
# T-folyo (skip-payment) occupancy recovery — via the reservation LOG.
# ---------------------------------------------------------------------------
# When a guest leaves without paying, reception moves their folio to a VIRTUAL
# room ("T-folyo", ROOMNO is 'T' + the reservation id, USEVIRTUALROOM=True). The physical
# room they actually slept in is then FREED on the room calendar — so a room
# that was genuinely occupied (and whose card was legitimately used) looks
# "used while vacant" and gets falsely flagged. The Oda Değişimi list does NOT
# capture the move to a virtual room either.
#
# The truth survives only in the reservation's LOG. The web client reads it via
#   POST {base}GetLog/HOTEL_RES   {Object:"HOTEL_RES", PrimaryKey:<RESID>}
# (the card's BaseObject is HOTEL_RES; "HOTEL" returns nothing). Each entry has
# a BODY holding the CHANGED fields of that operation; the physical room appears
# as ROOMID (sometimes a bare number 389624, sometimes a quoted "389624") inside
# Insert / Update / "Assign Room (SP_EASYPMS_ASSIGNROOM)" entries. Verified live
# against known skip-payment reservations (mechanism confirmed 08.2026).
_ROOMID_IN_LOG = re.compile(r'"ROOMID"\s*:\s*"?(\d+)"?')


def _reservation_log(e, res_id):
    """Log records for one reservation using an ALREADY-connected client `e` (no
    re-login per call). Returns [] on a bad id or unexpected/empty response.
    Tenant is REQUIRED since ~10.2026: without it Elektra answers HTTP 400 "Tenant
    parameter cannot be null", which this function swallowed into [] — silently
    disabling the T-folyo recovery until it was added (fixed 20.10.2026)."""
    try:
        d = e._post("GetLog/HOTEL_RES",
                    {"Object": "HOTEL_RES", "PrimaryKey": int(res_id), "Tenant": e.tenant},
                    action_name="GetLog")
    except (ValueError, TypeError, ElektraError):
        return []
    rs = d.get("ResultSets") or [[]]
    return rs[0] if rs else []


def fetch_reservation_log(res_id, env=None):
    """Raw log records (newest first) for one reservation. Room-assignment history
    lives here even after the calendar loses it to a virtual T-folyo room."""
    e, env = connect(env)
    return _reservation_log(e, res_id)


def _log_room_timeline(logs, rmap):
    """Chronological physical-room assignments from a reservation's log, as ascending
    [(datetime, roomno)]. ROOMID appears in an entry BODY on Insert / Update / Assign
    Room; the move to the virtual room writes ROOMID null (no digits) and is skipped, as
    are ROOMIDs outside rmap. The last ROOMID in an entry is the value it set."""
    ev = []
    for lg in logs:
        body = lg.get("BODY")
        if not isinstance(body, str):
            continue
        phys = [int(m) for m in _ROOMID_IN_LOG.findall(body) if int(m) in rmap]
        if not phys:
            continue
        try:
            when = dt.datetime.strptime(str(lg.get("LOGTIMEUTC") or "")[:19],
                                        "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        ev.append((when, rmap[phys[-1]]))
    ev.sort(key=lambda x: x[0])
    return ev


def fetch_tfolio_occupancy(frm, to, env=None):
    """Recover physical-room occupancy for T-folyo (skip-payment) guests whose stay was
    hidden by a move to a virtual room, so those nights are not false-flagged.

    Finds every virtual-room reservation that (a) overlaps [frm, to] and (b) really
    stayed (RESSTATEID in SOLD_STATES — a Cancelled/no-show virtual folio is skipped so
    it can't mask a real off-book night), reads each one's log ONCE (shared connection),
    and reconstructs from the log's ROOMID timeline WHICH physical room the guest held on
    EACH night. Emits occupancy records shaped like fetch_room_calendar's `reservations`
    (plus tfolyo=True), one per contiguous run of nights in a room — NOT the union of all
    rooms across the whole stay, so a card opening a room AFTER the guest left it still
    reads as suspicious. rez_id is blanked: the room history comes wholly from the log, so
    these records must not be re-split by Oda Değişimi in build_occupancy."""
    e, env = connect(env)
    hid = int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))
    # ROOMID -> ROOMNO from a WIDE (±31d) calendar: a walkout's physical room must map
    # even when it has no OTHER booking in the analysed week, else its log ROOMID would be
    # dropped and the very false positive we target would silently survive.
    try:
        wlo = (dt.date.fromisoformat(str(frm)[:10]) - dt.timedelta(days=31)).isoformat()
        whi = (dt.date.fromisoformat(str(to)[:10]) + dt.timedelta(days=31)).isoformat()
    except ValueError:
        wlo, whi = frm, to
    cal = e.function(ROOMCAL_FUNCTION,
                     {"FROM": wlo, "TO": whi, "ROOMTYPEIDS": None, "HOTELID": hid})
    rmap = {int(r["ROOMID"]): str(r["ROOMNO"]) for r in cal
            if r.get("ROOMID") and not str(r.get("ROOMNO", "")).startswith("T")}
    # Reservations overlapping the window (checkout>=frm AND checkin<=to).
    rows = e.select(env.get("ELEKTRA_RES_OBJECT", RES_OBJECT),
                    ["RESID", "ROOMNO", "GUESTNAMES", "AGENCY", "CHECKIN", "CHECKOUT",
                     "RESSTATEID", "USEVIRTUALROOM"],
                    where=[{"Column": "HOTELID", "Operator": "=", "Value": hid},
                           {"Column": "CHECKOUT", "Operator": ">=", "Value": f"{frm} 00:00:00"},
                           {"Column": "CHECKIN", "Operator": "<=", "Value": f"{to} 23:59:59.999"}],
                    per_page=500)
    out = []
    for r in rows:
        roomno = str(r.get("ROOMNO") or "")
        is_virtual = roomno.startswith("T") or r.get("USEVIRTUALROOM") in (True, "True", 1)
        if not is_virtual or r.get("RESSTATEID") not in SOLD_STATES:
            continue
        try:
            ci = dt.date.fromisoformat(str(r["CHECKIN"])[:10])
            co = dt.date.fromisoformat(str(r["CHECKOUT"])[:10])
        except (ValueError, KeyError, TypeError):
            continue
        timeline = _log_room_timeline(_reservation_log(e, r["RESID"]), rmap)
        if not timeline:
            continue
        base = dict(guest=(r.get("GUESTNAMES") or "").strip(),
                    state=r.get("RESSTATEID"),
                    state_name="T-folyo (ödemesiz ayrılış · oda logdan)",
                    agency=(r.get("AGENCY") or "").strip(),
                    rez_id="", tfolyo=True)
        # Walk nights ci..co-1; each night's room = latest assignment on or before it.
        # Group contiguous same-room nights into one record.
        run_room, run_start, d = None, None, ci
        while d < co:
            room = timeline[0][1]
            for when, rm in timeline:
                if when.date() <= d:
                    room = rm
                else:
                    break
            if room != run_room:
                if run_room is not None:
                    out.append(dict(base, room=run_room,
                                    checkin=run_start.isoformat(), checkout=d.isoformat()))
                run_room, run_start = room, d
            d += dt.timedelta(days=1)
        if run_room is not None:
            out.append(dict(base, room=run_room,
                            checkin=run_start.isoformat(), checkout=co.isoformat()))
    return out


def probe(env=None):
    """Sanity-check the connection and the reservation view."""
    e, env = connect(env)
    print(f"[*] logged in to {e.base} as {env['ELEKTRA_USER']}")
    rows = e.select(RES_OBJECT, SELECT_COLUMNS,
                    where=[{"Column": "HOTELID", "Operator": "=",
                            "Value": int(env.get("ELEKTRA_HOTELID", DEFAULT_TENANT))}],
                    per_page=5, max_pages=1)
    print(f"[*] {RES_OBJECT} readable — sample keys: {list(rows[0].keys())[:8] if rows else '—'}")
    return [RES_OBJECT]


def main():
    ap = argparse.ArgumentParser(description="ElektraWeb JSON API client")
    ap.add_argument("--date", default=(dt.date.today() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--probe", action="store_true", help="find the reservation view")
    ap.add_argument("--echo", action="store_true", help="protocol test, no credentials")
    ap.add_argument("--dump", help="write raw rows to this file")
    ap.add_argument("--occupancy", nargs=2, metavar=("FROM", "TO"),
                    help="fetch the room calendar for FROM..TO -> occupancy.json")
    a = ap.parse_args()

    if a.occupancy:
        frm, to = a.occupancy
        occ = fetch_room_calendar(frm, to)
        if not occ["reservations"]:
            raise ElektraError(
                f"no guest reservations returned for {frm}..{to}. Refusing to write an "
                "empty occupancy file — it would mark every room unsold and flag the "
                "whole hotel.")
        pathlib.Path("occupancy.json").write_text(
            json.dumps(occ, ensure_ascii=False, indent=1))
        print(f"{len(occ['reservations'])} guest reservations (sold), "
              f"{len(occ['blocks'])} maintenance/blocked rows -> occupancy.json")
        return 0

    if a.echo:
        e = Elektra()
        print("endpoint:", e.resolve_endpoint())
        print("echo:   ", e.echo("rivacheck"))
        return 0
    if a.probe:
        return 0 if probe() else 2

    rows = fetch_arrivals(a.date)
    if a.dump:
        pathlib.Path(a.dump).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(f"{len(rows)} rows for {a.date}")
    print(json.dumps(rows[:3], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ElektraError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

# AGENTS.md — Riva Hotel Alsancak Dashboard

Bu dosya, bu proje üzerinde çalışacak yapay zekâ asistanı (Claude Code vb.) içindir.
Kullanıcı **Riva Hotel Alsancak'ın sahibi**, teknik değil — **Türkçe** ve **sade** yanıt ver.

## Ne bu proje
Otel sahibinin **resepsiyon kaynaklı kaçağı/hırsızlığı** kontrol etmesi için, **şifreli** ve
**otomatik güncellenen** bir web dashboard. Kilit soru: "ödeme alınmadı mı, eksik mi alındı,
boş oda satılıp cebe mi atıldı?"

- **Canlı adres:** https://hotelalsancak-netizen.github.io/  (girişte parola sorar)
- **Repo (public):** `hotelalsancak-netizen/hotelalsancak-netizen.github.io` — GitHub Pages
- **11 bölüm (tile):** `gunsonu` (Gün Sonu), `odeme` (Günlük Ödeme Kontrolü — **tarih-seçimli**
  son 7 gün giriş ödemeleri + **açık bakiye paneli** res-guest-balance-list), `kasa` (Kasa & POS
  mutabakatı — **haftalık, çok-dövizli** TL/EUR/USD, banka **xlsx yükleme**, Elektra kart↔banka
  POS T+1), `iptal` (İptal/Silinen), `indirim`, `bakiye` (Açık bakiye), `fiyat` (Fiyat Kontrol — kanallarda
  görülen fiyat hedefle aynı mı + kapı fiyatları; iki rol de görür; elle gözlemler `site_data/fiyat/gozlem.json`,
  otomatik gözlemler `fiyat_topla.py` → `.github/workflows/fiyat.yml` (saatte bir, pano-nabzi.yml tetikler; yurt dışı sunucu;
  Booking/Etstur/Trip) → `fiyat-veri` dalı → pano derlemesi `site_data/fiyat/otomatik.json`), `kart` (Haftalık Kart Güvenliği — çok-haftalı, hafta seçicili;
  güçlü/zayıf ayrımı), `stats` (Doluluk/ADR/grafikler), `satis` (Aylık satışlar), `vergi` (**Vergi Sayfası** —
  muhasebe mizanından aylık KDV + konaklama vergisi + dönemsel kurumlar/geçici vergi), `eksik` (**Eksik
  Bilgiler** — iki rol de görür; otel müdürü kontrol eder. Yalnız **telefon + kimlik** (e-posta istenmedi).
  Kaynak `QA_HOTEL_RESERVATION_GUEST` (misafir başına satır; ağır görünüm, kısa pencere kullan).
  Telefon: odada **tek numara yeter** (`CONTACTPHONE` ya da herhangi bir `GUESTPHONE`). **Elektra Ekim 2026
  sonundan beri telefon/e-postayı `***0X***` diye maskeliyor** → maskeli = "girilmiş"; yer tutucu gönderen
  kanallarda (Expedia `111111111111`, Tatil Budur `0`) "elle kontrol" listesi. Kimlik: **her kişi** için geçerli
  TC (kontrol haneli) ya da pasaport — **Kasım 2026'dan beri TC/pasaport da `***0X***` maskeli, maskeli = girilmiş** —, ve kayıt sayısı ≥ yetişkin+çocuk(`TCHD`)+`BABY`. Girişi yapan =
  rezervasyon log'undaki Check-In kullanıcısı (`E._CHECKIN_USERS` süreç önbelleği); **`GetLog` artık `Tenant` ister**, yoksa HTTP 400 → sessizce boş liste). Günlük Rapor'da da **Eksik Bilgiler sekmesi** var: son `EKSIK_GUNLUK_GUN`=7 günün girişleri gömülür, sekme seçilen gün + önceki günü gösterir, konaklayanlar üstte.
- **Fiyat bandı (Elektra'ya YAZAR):** `fiyat_bandi.py` → `.github/workflows/fiyat-bandi.yml` (yarım saatte bir). Tablo `checks.FIYAT_ODALAR` (normal plan + başlangıç fiyatı), eşik `checks.ESIK_ODA` = 30 oda, € = TL ÷ `KUR`. Bir gece 30 oda olunca o gecenin temel fiyatını normal plana çıkarır; 30 altı gecelere dokunmaz (sahibi elle fiyat giriyor), asla düşürmez, fiyatı 0 olan (satışa kapalı) geceye dokunmaz. Tablo ya da kur değişince bir kez `python fiyat_bandi.py --tablo BAŞ SON` (önce `--kuru`). Çağrı `Execute/SP_AVAILABILITY_UPDATE` (Toplu Güncelleme formu); ROOMTYPEID boşsa BÜTÜN oda tiplerine uygulanır.
- **Canlı fiyat (site için):** `motor_fiyat.py` → `.github/workflows/canli-fiyat.yml` (saatte bir) → `canli-fiyat` dalı → rivaalsancak.com/oda-fiyatlari.html okur. Otelin kendi rezervasyon motoru, 30 gece; captcha'yı sayfa kendisi çözer, başarısız saatlerde dala yazılmaz.

## Mimari
- **Tek yayıncı = bulut GitHub Actions** (`.github/workflows/dashboard.yml`). Her `main` push'unda
  ve günlük cron'da (TR 21:00/23:00/01:00/03:00/05:00) çalışır. Bilgisayara bağlı DEĞİL.
- `python dashboard.py --build`: Elektra'dan canlı bölümleri üretir → **şifreler** → `public/`
  yazar → Pages'e deploy. Kart bölümü `site_data/kart/` içindeki commit'li şifreli haftalardan gelir.
- **Şifreleme:** `dashcrypto.encrypt_multi` (PBKDF2-SHA256 + AES-256-GCM, `v2` çok-alıcılı).
  Yayınlanan her şey **ciphertext**; tarayıcı doğru parolayla bellekte çözer (`dashboard_shell.html`).
- **İKİ ROL:** `DASH_PW_MANAGER` (yönetim/sahip — her şeyi görür), `DASH_PW_RECEPTION`
  (resepsiyon — yalnızca `dashboard.py` içindeki `RECEPTION_SECTIONS`, şu an
  `{"gunsonu", "odeme", "bakiye"}`). Denetim sayfaları (`kart`, `iptal`, `indirim`, `kasa`) ve finans sayfaları (`vergi`, `satis`, `stats`) **yönetime özeldir** — bunlar
  resepsiyon kaynaklı kaçağı yakalamak için var, resepsiyon görürse neyin yakalandığını da
  görür (sahibin kararı, 24.08.2026). **Üçüncü rol — muhasebeci** (31.12.2026): `DASH_PW_ACCOUNTANT`, yalnız
  `ACCOUNTANT_SECTIONS` (faturasiz, gelirgider, vergi, bakiye, kasa, nakit, kart); **borclar ona KAPALI**. Kart haftalarına
  muhasebeci kutusu derlemede eklenir (`kart_haftasi_kopyala`); erişimi kapatmak = Secret'ı silmek. Parolalar **Secrets/.env**'de; **repoda ASLA yok.**

## Dosyalar
**Repoda (public, bulut derlemesi kullanır):** `dashboard.py`, `checks.py`, `dashcrypto.py`,
`elektra_api.py`, `nightaudit.py`, `paycheck.py`, `audit.py`, `dashboard_shell.html`,
`requirements.txt`, `.github/workflows/dashboard.yml`, `site_data/kart/*.enc.json` + `index.json`
(hepsi şifreli/PII'siz — güvenli).

**YALNIZCA YEREL — `.gitignore`'da, public repoya ASLA girmez** (kimlik/PII):
`.env`, `cards.json`, `occupancy.json`, `room_changes.json`, `cardreads/`, `build_report.py`,
`analyze.py`, `parse_cards.py`, `kart_yukle.py`, `room_changes.py`, `discover/`, `testdata/`,
`report.*`, `public/`.

> ⚠️ **YENİ MAKİNE:** Yerel dosyalar `git clone` ile GELMEZ. Çalışmak için **tüm proje klasörünü**
> kopyala (USB/Drive) — özellikle `.env` (parolalar + Elektra bilgileri + GITHUB_TOKEN) ve kart
> araçları olmadan hiçbir şey çalışmaz.

## Kurulum (yeni bilgisayarda)
1. Python 3.11+ ve `pip install -r requirements.txt` (requests, cryptography).
2. Kart raporu için `pdftotext`: macOS `brew install poppler`, Linux `apt install poppler-utils`.
3. `.env` mevcut olmalı: `ELEKTRA_URL/HOTELID/USER/PASS`, `DASH_PW_MANAGER`, `DASH_PW_RECEPTION`,
   `GITHUB_TOKEN`. (Değerleri bu dosyada YAZMA — .env'de dururlar.)
4. Her komuttan önce ortamı yükle: `set -a; source .env; set +a`

## Sık işlemler
- **Dashboard güncelle:** otomatik (cron + her push). Elle test: `python3 dashboard.py --build`
  (yerelde `public/` üretir; canlıya gitmesi için commit + `git push`).
- **Haftalık kart yükle** (resepsiyon PC'sindeki zip'ten): `python3 kart_yukle.py "<hafta.zip>"`
  → zip'i açar, PDF'leri çözer, haftayı **dosya adındaki tarihten** belirler (biten hafta), Elektra'dan
  doluluğu çeker, raporu üretir, **yönetim parolasıyla** şifreler, `site_data/kart/`'a yazar, push + deploy.
  Seçenekler: `--week YYYY-MM-DD` (haftayı elle ver), `--no-publish` (sadece yerel).
- **Parola değiştir:** `.env` güncelle → GitHub Secret güncelle (`gh secret set DASH_PW_MANAGER ...`)
  → kart bloklarını yeniden üret (parola değişince eski bloklar açılmaz!) → push (bulut canlı
  bölümleri yeni parolayla yeniden şifreler).
- **Yeni liste ekle:** `checks.py`'de `build_<ad>(env)` yaz (bölüm dict döndürür:
  `{label,count,count_label,tone,sub,updated,html}`), sonra `dashboard.py`'de `live` tuple'ına +
  `SECTION_ORDER`'a `<ad>` ekle. Resepsiyonun da görmesini istersen `RECEPTION_SECTIONS`'a ekle.
  Panel **sol menülüdür** (27.10.2026): `dashboard_shell.html`'deki `GROUPS`'a anahtarı uygun gruba,
  `ICONS`'a bir simge ekle — eklenmezse menünün sonunda "Diğer" altında çıkar. Menü rozeti `tone`'dan
  gelir: `bad` = kırmızı sayı, `ok` + 0 = yeşil tik, `ok` + sayı = gri değer. Grafik gerekiyorsa `checks.py`'deki `svg_bars/svg_line/svg_donut/svg_hbars` (harici kütüphane yok).

## Git — DİKKAT (paralel oturumlar)
Bu repoya **başka Claude oturumları da push edebiliyor** (kullanıcı birden çok makine/oturum kullanıyor).
- Push'tan **ÖNCE `git fetch`** + karşılaştır. Reddedilirse (non-fast-forward) **körlemesine
  force-push YOK** — gelen commit'i `git show` ile incele, kendi işini onun **üstüne** yeniden uygula,
  kullanıcıya bildir.
- Commit mesajları Türkçe.
- **SAHİBİN KURALI (23.11.2026): Her oturum işini bitirince PUSH eder.** Değiştirdiğin her dosya
  iş bitince bu repoya commit + push edilir (önce `git fetch`, gerekirse rebase); yerelde ya da
  geçici klasörde bırakılmaz. Sahibi evden ve otelden ayrı oturumlarla çalışıyor; push edilmeyen iş
  öteki makinede görünmez ve bir sonraki kopyalamada ezilir. Otel makinesindeki yerel klasör
  (`/home/work/Desktop/dev/rivacheck`) git değildir: push'tan sonra değişen dosyaları oraya da kopyala.

## Güvenlik / KVKK
- Panel **misafir verisi (PII)** içerir. Public repoya **ASLA:** `.env`, `cards.json`,
  `occupancy.json`, `room_changes.json`, `cardreads/`, veya **yorumlarında isim geçen** yerel kod.
  Yeni kod eklerken PII taraması yap.
- Parola/token repoda olmamalı. Güvenlik **şifrelemeye** dayanır (parola), gizli adrese değil.

## Veri kaynağı (Elektra PMS)
`elektra_api.py` — `Select/QA_HOTEL_RESERVATION`, `QA_HOTEL_FOLIO`, `Function/FN_ROOMCALENDAR_BASIC`.
Önemli: fiyatlar **çok para birimli**; TL için `MCTOTALPRICE` (ana para) kullan. Doluluk = **room
calendar'dan fiziksel (numerik) oda**, iptal/silinen + sanal tur odaları hariç, tekilleştirilmiş;
bugünün doluluğuna **gelmemiş rezervasyonlar da** dahil (Elektra ile birebir). `ROOMS_TOTAL=55`.
Folio `TOTAL` **her zaman TL** (ana para); `CTOTAL` = **orijinal para birimi** (EUR satırında EUR).
`USERFULLNAME/CANCELUSER` ile her anomali personele bağlanır.

## Günlük Rapor notları — ortak defter (25.12.2026)
- Notlar, yorum kutuları ve oda/temizlik problemleri artık tarayıcıda DEĞİL, `https://api.rivaalsancak.com/v1/gunluk`'ta
  (Worker `riva-panel-api` + KV). İstemci: `kayit.py` → sayfada `window.RK`; Günlük Rapor ve Anlık Durum kullanır.
  Yeni not alanı eklerken `localStorage` değil `RK.get/set` kullan ve alan adını Worker'daki `GK` kuralına ekle.
- Her tarayıcı yalnız KENDİ defterine yazar, sayfa birleştirir; ortak tek nesneyi "oku–değiştir–yaz" YAPMA (not kaybettirir).
- Rapor **bugünle** açılır (sahibi 25.12.2026). F5'te şifre sorulmaz, bölüm/sekme/gün korunur: şifre yalnız sayfa
  kapanırken `sessionStorage`'a yazılır, açılışta hemen silinir, yalnız yenilemede (reload, <2 dk) kullanılır.

## Gelmeyen Faturalar — özel notlar (31.12.2026)
- `fatura_kontrol.py` → `faturasiz` bölümü (Muhasebe, **yönetim + muhasebeci**; `RECEPTION_SECTIONS`'a ekleme). Bankadan (102) çıkıp
  karşı hesabı 195 (iş avansı) / 320 (satıcılar) olan ödemeler ↔ alış faturaları (`QA_EASYPMS_EINVOICE_ALL`,
  `BUYINGSELLING=1`, `TYPEID=6`; e-fatura Elektra'ya kendiliğinden düşer) + muhasebeye işlenmiş fiş/makbuz.
- Sahibin isteği: **işaretleme/takip yok**, yalnız "faturası gelmedi" gösterilir; belge düşünce satır kendiliğinden kalkar.
- Cari bakiyeyle kontrol ETME: "VİRMAN" satırları (30.09 / 14.10.2026, bazısı iki kez) çoğunlukla başka hesaba yazılmış ödemenin
  taşınmasıdır. Geçen yıldan devreden borç ve geçen yılın faturaları da hesaba katılır (yoksa eski borç ödemesi "faturasız" görünür).
- Sekmeler: **Kime göre** (alıcı bazında tek tek) · **Haftalık kontrol** (7 günü geçmiş, faturası gelmemiş) · aylar. Excel (CSV) + yazdır.
- Doğrulanmış firmalarla sına (dosya başındaki liste); biri bile bozulursa yayınlama.
- Kural değiştirirken önce/sonra listesini karşılaştır; koda kişi/firma sahibi adı yazma (repo herkese açık).

## Kasa & POS + Günlük Ödeme — özel notlar
- **Kasa (`checks.build_kasa`)** haftalık. Elektra kart tahsilatı **döviz-başına** (native) bloğa
  gömülür: `cardTRY`(TL), `cardEUR`/`cardUSD`(=CTOTAL). Kullanıcı banka **Hesap Hareketleri xlsx**'ini
  (TL/EUR/USD ayrı dosya) sürükle-bırak yükler. **Mutabakat tamamen tarayıcıda** (`KASA_RECON_JS`):
  xlsx `DecompressionStream('deflate-raw')` ile açılır (kütüphanesiz), "Döviz Cinsi" satırından
  para birimi tanınır; POS = `AKPOS PES ODE` (net + `KS:` komisyon = brüt), Elektra kart **T+1**
  hizalanır. Elektra verisi olmayan gün "karşılaştırma dışı" (yanıltıcı fark yok). Banka verisi
  dışarı gitmez. Ayrıntı: [[folio-banka-para-modeli]].
- **Günlük Ödeme (`checks.build_odeme`)** tarih-seçimli: son 7 günün girişleri `paycheck.classify`
  ile ayrı ayrı bloğa gömülür (JS `daySel` ile değişir) + üstte **açık bakiye paneli**.
- **`checks.open_balances(env)`** paylaşımlı helper = res-guest-balance-list (net `GENERALBALANCE>0`
  ve `GUESTBALANCE>0`, konaklayan + son 180g çıkış). Hem `build_bakiye` hem `build_odeme` kullanır.

## Vergi Sayfası — özel notlar
- Kaynak **fatura listesi değil, MUHASEBE MİZANI**: `elektra_api.fetch_trial_balance` →
  `Execute/SP_EASYPMS_ACCOUNT_TRIALBALANCE4` (grid `acctrialbalance4`'ün arkasındaki proc,
  parametreler `FROMDATE/TODATE/FROMCODE/TOCODE/LNG/LEVEL`). Mizanda muhasebecinin işlediği
  **her şey** var (fatura + elden fiş + bordro + banka); fatura listesi bordroyu görmez.
- `checks.build_vergi` cari yılın **her ayı için bir mizan** çeker (+1 tane yıl başı–bugün),
  ~12 çağrı / ~15 sn. Tek düzen hesap planı **2 haneli GRUP** bazında okunur; grup kendi
  yansıtma hesabını netler (74 = 740 − 741), böylece gider iki kez sayılmaz:
  60/64/67 gelir · 61 satış iadesi (gelirden düş) · 62/63/65/66/68 + 7x gider · 689 K.K.E.G.
  (gidere girer, **matraha geri eklenir**).
- **KDV'de tek taraf alınır**: hesaplanan = `391` ALACAK, indirilecek = `191` BORÇ. Sebep:
  muhasebeci ay sonu kapanış fişi atıyor (391 borç / 191 alacak / 360 alacak); net alırsak
  kapanış kendi kendini götürür ve ay sıfırlanır. `191.03` = sorumlu sıfatıyla (KDV-2) dâhil.
- **Konaklama vergisi** = `360` altındaki "KONAKLAMA" yaprak hesabının **ALACAĞI** (tahakkuk).
  Net alınırsa o ay yapılan ödeme (borç) düşülüp eksiye döner.
- **YALNIZCA CARİ YIL** hesaplanır: kapanmış yılda 690/691/692 kapanış fişleri gelir/gider
  hesaplarının borcunu alacağına eşitler, o yüzden geçmiş yıl bu yöntemle hesaplanamaz.
- Kurumlar vergisi **tahminidir** — amortisman/kıdem/enflasyon düzeltmesi genelde yıl sonunda
  işlenir. Geçici vergi dönemleri kümülatif, 4. dönem 2024'te kaldırıldı. Oran `KV_RATE=0.25`.
- Sayfada **tarayıcı-içi düzeltme** kartı var (`VERGI_ADJUST_HTML`): yıl başı devreden KDV +
  Elektra'ya henüz girilmemiş fişler; localStorage (`riva_vergi_v1`), sunucuya hiçbir şey gitmez.

## Borçlar + Vergiler (vadeli takip) — özel notlar (16.11.2026)
- **İkisi de YALNIZ YÖNETİM** (`RECEPTION_SECTIONS`'ta yok; sahibin şartı). Menüde Muhasebe =
  Bakiye, Borçlar, Vergiler. Vergi bölümünün anahtarı hâlâ `vergi`, etiketi "Vergiler".
- **Borçlar (`checks.build_borclar`)**: TÜM ZAMANLARIN mizanı (`_mizan_all`, 2000-01-01→bugün) —
  bilanço bakiyesi yıl kapanışından etkilenmez. Gruplar `BORC_GRUPLARI` (320/321/329 tedarikçi,
  30x/40x banka, 360/368/369 vergi, 361 SGK, 370 vergi karşılığı, 33x ortak/personel); toplamı
  eksi çıkan grup (fazla ödeme/avans) toplama katılmaz. 340 alınan avanslar borç sayılmaz.
- **Bilsa carisi (`_bilsa`)**: 320 altında adı BİLSA olan yaprak hesap; `elektra_api.fetch_account_statement`
  ile ekstre. **Kapanış/Açılış fişlerini atla** (yoksa ocakta bakiye sıçrar). 2025 kapanışına
  hareketlerden 155.000 ₺ FAZLA devredilmiş (5.161.622 vs 5.006.622) — sayfa hareket toplamını
  kullanır (7,95 mn), yalnız 2026 ekstresi 8,10 mn gösterir; YMM'ye soruldu. Bir fatura iptal
  edilip yeniden kaydedildiyse (BLA2026000000002) adet farklı fatura numarasıyla sayılır.
  Bu yılki gider = brüt fatura − aynı fişteki 191 KDV; TPA serisi faturalarda KDV yok.
- **Vergiler üst kısmı (`_vergi_takip`)**: bu ay ödenecekler = GEÇEN AYIN tahakkuku: muhtasar
  (360 gelir v. stopajı + damga + serbest meslek, YILLIK hariç) 26'sı; KDV-1 (KDV tablosundaki
  geçen ay "ödenecek"), KDV-2 (360 "tevkifat"), konaklama 28'i; SGK (361) ay sonu; geçici vergi
  17 May/Ağu/Kas. Vade hafta sonu/sabit tatile denk gelirse ilk iş gününe kayar (dini bayramlar
  YOK). **"Ödendi"** = aynı 360/361 yaprağında BU AY tahakkuk kadar borç kaydı. Türkçe büyük
  harf için `_tr_up` (Python `upper()` "tevkifat"ı "TEVKIFAT" yapar, eşleşmez).
- **Kapanmamış bakiyeler**: 360/361/370 yaprak bakiyesi − (geçen ay + bu ay alacak tahakkuku).
  16.11.2026: ~1,59 mn fark (Ödenecek KDV 758 bin'in tamamı dâhil) — YMM'ye sorulacak.
- **Elle kalemler**: `site_data/elle.enc.json` (YÖNETİM parolasıyla şifreli; depo public, düz
  metin ASLA). `python3 elle_kayit.py goster|yaz kayit.json`. Borçlar toplama eklenir; vergiler
  (vade YYYY-AA-GG) o ayın ödemeler tablosuna girer. **Yönetim parolası değişirse bu dosya da
  yeniden şifrelenmeli** (kart haftaları gibi). Emlak vergisi ve MTV tutarlarını sahibi verecek.

## Gelir-Gider + Satış grafikleri — özel notlar (20.11.2026)
- **Gelir-Gider (`gelirgider`, `checks.build_gelirgider`) YALNIZ YÖNETİM.** Menüde Muhasebe'nin başında.
  Kaynak: Elektra muhasebe, 102 Bankalar altındaki fiş satırları (`fetch_account_statement("102", …)`).
  Muhasebeci banka hareketlerini birkaç gün geriden işler; sayfa "son muhasebe kaydı"nı gösterir.
  Her satır **karşı hesabına** (CROSSACCOUNT) ve açıklamasına göre kaleme ayrılır (`_gg_kalem`,
  kurallar `GG_TEDARIK` / `GG_KART_*`). Kalemin giren mi çıkan mı olduğunu ayın NET tutarının işareti belirler.
  Tuzaklar:
  - Proc en fazla 1000 satır döner, bu yüzden 10 günlük parçalarla okunur.
  - Kendi hesaplar arası virman atlanır.
  - "Para Yatırma" Akbank EURO karşılıklı işleniyor: yalnız TL bacağı (borç) sayılır.
  - ATM "Para Çekme" için yalnız TL bacağı (alacak) sayılır.
  - 195 iş avansı = sahibin kartı ve avansı. Reklam, yazılım ve bakım-onarım kendi kalemine gider,
    kalanı "Sahip kartı & iş avansı" altında kırılımlı durur.
  - Açılış ve kapanış fişleri atlanır.
  - Eşleştirme `_fold` ile yapılır (İ/I, Ş/S… ASCII); yoksa "Booking" ≠ "BOOKİNG".
- **Grafikler (`svg_bars` / `svg_line` / `ch_bars2`)** artık HTML/CSS ile, sabit piksel yükseklikte
  çiziliyor (eskiden SVG genişlikle büyüyüp ekranı kaplıyordu; sahibi "küçük ve profesyonel" istedi).
  CSS `CHART_CSS` her sayfaya `PAGE` ile eklenir.
- Satışlar ve İstatistikler: iç başlık yok (`PAGE(None, …)`), KPI kutuları (`kpi`, `SALES_CSS`),
  grafikler ikişer yan yana. Elektra verisi Ara 2025'te başlıyor: `_veri_aylari` doluluğu %15'in
  altındaki ilk ayları atar. "Geçen yıla göre" sütunu veri olunca (Ara 2026'dan itibaren) kendiliğinden çıkar.

## Vergiler: bankadan ödendi (23.11.2026)
- `_vergi_odemeleri` banka (102) satırlarındaki "VERGI-xxxx" açıklamalarını okur. Kod → tür eşlemesi
  `VERGI_KOD`'da: 0015 KDV-1, 4017 KDV-2, 0003 stopaj, 0059 konaklama, 0068 turizm payı, 0033 geçici.
  Ayrıca "SGK(" açıklamalarını okur.
- Ay belirleme: VERGI satırlarında THN'nin tarihi (beyan ayı) esas alınır. SGK'da THN yok; ay sonu
  vadesi hafta sonuna kayarsa ertesi ayın ilk günlerindeki ödeme ÖNCEKİ aya yazılır.
- Açıklamada RİVA yoksa ödeme şahıs adınadır (Bağ-Kur, aile adına vergi/harç); ayrı satırda gösterilir.
- `_vergi_takip` satırı, bankada o ayın ödemesi tutarın ≥%99'u ise "Ödendi · bankada gg.aa" yazar.
- Banka satırları `_banka_6ay` ile Gelir-Gider ile ortak okunur (tek çağrı, önbellek).
- Muhasebe ~3 gün geriden işler; sayfa son banka kaydı tarihini söyler.

## Kart (haftalık) — özel notlar
- Kapı kilidi dökümleri **~2 aylık geçmiş** tutar; hafta veriden değil **export tarihinden** belirlenir.
- `build_report.build(cards, changes, occ, lo, hi)` haftaya göre **parametreli**.
- **Oda Değişimi (room changes)** — taşınan misafirlerin yanlışlıkla "şüpheli" görünmesini önler. Çok kritik:
  gerçek veri gelince 13-19 haftası **29 → 3 şüpheliye** düştü (26'sı taşınan misafirdi).
  - ✅ **OTOMATİK (Elektra'dan çekiliyor):** `elektra_api.fetch_room_changes(frm,to)` → view **`Q_HOTELROOMCHANGE`**
    (Oda Değişimi raporu `/app/grid/room-changerapor`'un arkasındaki tablo). Kolonlar: `RCDATE` (tarih),
    `ROOMNO_FIRSTROOMID` (ilk oda), `ROOMNO_LASTROOMID` (son oda), `GUESTNAMES`, `USERCODE`, `RESID`.
    `kart_yukle.py` oda değişimini **önce buradan** çeker — elle export GEREKMEZ.
  - Endpoint nasıl bulundu (başka rapor lazım olursa aynı yöntem): `GetConfig/menu` → grid `id`'sini bul
    (ör. Room Change → `room-changerapor`), sonra `GetConfig/grid.<id>.config` → arkadaki `Object`. Body:
    `{"Action":"GetConfig","ConfigName":"<name>","LoginToken":...}`. Elektra "izin yok"/"nesne yok" için aynı 403'ü döner.
  - **Yedek yollar** (Elektra çekilemezse): zip'in içinde/yanında Excel/CSV/JSON export ararsa kullanır
    (Türkçe başlık esnek eşleme: Tarih/Misafir/Eski Oda/Yeni Oda/Rez No; Excel için `pip install openpyxl`),
    o da yoksa `room_changes.json`, o da yoksa rapora uyarı. Hedef format: `{when,guest,from_room,to_room,rez_id}`.

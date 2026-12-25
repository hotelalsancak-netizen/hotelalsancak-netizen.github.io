"""
Günlük Rapor notlarının ORTAK defteri (25.12.2026).

Sahibi: "Kendi şifremle kaydettiğimi görüyorum ama resepsiyon bilgisayarında kaydedilen yorum çıkmıyor."
Sebep: notlar, onay kutuları ve problemler yalnız yazıldığı tarayıcının localStorage'ında duruyordu.
Artık https://api.rivaalsancak.com/v1/gunluk'ta (Cloudflare Worker "riva-panel-api" + KV; kaynak
rivahotelalsancak-web/cloudflare/panel-api) tutulur; iki şifre ve bütün bilgisayarlar aynı notları görür.

Düzen: her tarayıcının ("cihaz") sunucuda KENDİ defteri vardır ve yalnız ona yazar → iki kişi aynı anda
yazınca kimse kimsenin notunu silemez. Sayfa bütün defterleri birleştirir:
  - Bir alanda en son yazılan görünür.
  - İki kişi aynı metin alanına birbirini GÖRMEDEN yazdıysa ikisi alt alta görünür; biri düzeltince teke iner.
  - Onay kutusunda birbirini görmeyen iki kayıttan işaretli olan kazanır.
Eski localStorage notları ("RG:…") ilk açılışta zamanı bilinmeyen (t=1) kayıt olarak deftere alınır; asılları silinmez.

Sayfaya kayit_js() konur, `window.RK` gelir: get / set / list / item / setItem / addItem / silItem / start /
onChange / onDurum. Anahtar "RG:<gün>:<alan>:<satır>"; problem kaydı alan alan "RG:<gün>:odap|temp#<id>.<alan>".
Anahtar GitHub Secret PANEL_KEY_MUDUR → bölümün şifreli HTML'ine gömülür (iki rol de bu sayfayı açıyor).
KV ücretsiz sınırı günde 1.000 yazma / 100.000 okuma: yazma 2,5 sn'lik gruplar hâlinde, yoklama 30 sn'de bir
(sayfa gizliyken hiç, 30 dk dokunulmazsa 2 dk'da bir). Başka yerdeki not en geç ~1 dakikada görünür.
"""
import json
import os

API = "https://api.rivaalsancak.com/v1/"

_JS = r"""<script>
window.RK=(function(){
  var URL_=__API__+'gunluk', KEY=__KEY__, YOKLA=30000, GRUP=2500, SAKLA=400;   // SAKLA: gün
  var ALAN=['oda','problem','note','done','t','sil'];
  var ben='', O={}, D={}, M={}, enson=0, giden=0, fark=0, chg=[], dur=[], zam=null, mesgul=false, basladi=false, sonHareket=Date.now();
  var durum=KEY?'yukleniyor':'yok';
  function ls(f){try{return f(localStorage);}catch(e){return null;}}
  function oku(k){var s=ls(function(s){return s.getItem(k);});if(!s)return null;try{return JSON.parse(s);}catch(e){return null;}}
  function yaz(k,v){ls(function(s){s.setItem(k,typeof v==='string'?v:JSON.stringify(v));});}
  function rasgele(n){var s='';while(s.length<n)s+=Math.random().toString(36).slice(2);return s.slice(0,n);}

  // ---- birleştirme ----
  function tur_(k){var m=/^RG:[\d-]{10}:(\w+)(?::|#[^.]*\.?)(.*)$/.exec(k)||[];var a=m[1];
    if(a==='odap'||a==='temp')a=m[2];
    if(a==='yistendi'||a==='yind')return 'kutu';
    return /^(rc|bal|cari|sales|yaci|yyor|problem|note)$/.test(a)?'metin':'tek';}
  function hepsi(k){var r=[];if(O[k])r.push([ben,O[k]]);
    for(var c in D){var e=D[c].k[k];if(e)r.push([c,e]);}
    return r.sort(function(a,b){return a[1][1]-b[1][1]||(a[0]<b[0]?-1:1);});}
  function deger(k){
    var r=hepsi(k);if(!r.length)return '';
    var son=r[r.length-1],v=son[1][0],g=son[1][2]||{},t=tur_(k);
    if(r.length===1||t==='tek'&&v)return v;
    var gormedi=r.slice(0,-1).filter(function(x){return !(g[x[0]]>=x[1][1])&&x[1][0]!=='';});    // sonuncunun haberi olmadığı kayıtlar
    if(!gormedi.length)return v;
    if(t==='kutu')return gormedi.some(function(x){return x[1][0]==='1';})?'1':v;
    if(t==='tek')return gormedi[gormedi.length-1][1][0];
    var p=[];gormedi.map(function(x){return x[1][0];}).concat([v]).forEach(function(s){
      if(!s||p.some(function(q){return q.indexOf(s)>=0;}))return;
      p=p.filter(function(q){return s.indexOf(q)<0;});p.push(s);});
    return p.join('\n').slice(0,6000);}
  function tazele(ks){var d=[];ks.forEach(function(k){var v=deger(k);if((M[k]||'')!==v){M[k]=v;d.push(k);}});return d;}
  function anahtarlar(){var h={},k,c;for(k in O)h[k]=1;for(c in D)for(k in D[c].k)h[k]=1;return Object.keys(h);}
  function setDurum(d){durum=d;dur.forEach(function(f){try{f(d);}catch(e){}});}
  function haber(ks){if(ks.length)chg.forEach(function(f){try{f(ks);}catch(e){if(window.console)console.error(e);}});}

  // ---- yerel ----
  function benimkiniOku(){var d=oku('RGO');if(d&&d.k&&(d.t||0)>=enson){O=d.k;enson=d.t||0;}}       // aynı tarayıcıdaki öbür sekme de yazmış olabilir
  function koy(k,v,t,g){O[k]=g&&Object.keys(g).length?[v,t,g]:[v,t];}
  function set(k,v){
    v=String(v==null?'':v).slice(0,6000);if((M[k]||'')===v)return;
    benimkiniOku();
    var t=Date.now()+fark,g={};hepsi(k).forEach(function(x){if(x[1][1]>=t)t=x[1][1]+1;if(x[0]!==ben)g[x[0]]=x[1][1];});
    koy(k,v,t,g);M[k]=v;enson=Math.max(enson+1,t);yaz('RGO',{t:enson,k:O});sonHareket=Date.now();
    if(!KEY){setDurum('yok');return;}setDurum('bekliyor');planla(GRUP);}
  function get(k){return M[k]||'';}

  (function ac(){
    ben=ls(function(s){return s.getItem('RGC');})||'';if(!/^[a-z0-9]{8,24}$/.test(ben)){ben=rasgele(12);yaz('RGC',ben);}
    benimkiniOku();giden=+(ls(function(s){return s.getItem('RGG');})||0);fark=+(ls(function(s){return s.getItem('RGF');})||0);
    D=oku('RGD')||{};
    if(!ls(function(s){return s.getItem('RGT');})){                       // bu tarayıcıdaki ESKİ notlar (bir kez)
      ls(function(s){for(var i=0;i<s.length;i++){var k=s.key(i),v=s.getItem(k);
        if(k.indexOf('RG:')!==0||!v||v==='0')continue;
        var m=/^(RG:\d{4}-\d{2}-\d{2}:(?:odap|temp))$/.exec(k);
        if(!m){if(!O[k])koy(k,v.slice(0,6000),1);continue;}
        var a=[];try{a=JSON.parse(v)||[];}catch(e){}
        a.forEach(function(r,n){if(!r||!(r.oda||r.problem))return;var y=k+'#e'+ben+n;
          ALAN.forEach(function(f){var x=f==='done'?(r.done?'1':''):(f==='t'?String(n+1):String(r[f]||''));if(x&&f!=='sil')koy(y+'.'+f,x.slice(0,6000),1);});});}});
      enson=Math.max(enson,1);yaz('RGO',{t:enson,k:O});yaz('RGT','1');}
    tazele(anahtarlar());
  })();

  // ---- problem kayıtları (alan alan saklanır; biri "yapıldı" derken öbürü açıklama yazabilir) ----
  function item(on){var r={_k:on};ALAN.forEach(function(f){r[f]=get(on+'.'+f);});if(r.sil||!(r.oda||r.problem||r.note))return null;
    r.done=r.done==='1';r.t=+r.t||0;return r;}
  function list(onek){var h={};onek+='#';for(var k in M)if(k.indexOf(onek)===0)h[k.slice(0,k.lastIndexOf('.'))]=1;
    return Object.keys(h).map(item).filter(Boolean).sort(function(a,b){return a.t-b.t||(a._k<b._k?-1:1);});}
  function setItem(r){ALAN.forEach(function(f){if(f!=='sil')set(r._k+'.'+f,f==='done'?(r.done?'1':''):String(r[f]||''));});}
  function addItem(onek,r){r._k=onek+'#'+Date.now().toString(36)+rasgele(5);r.t=Date.now()+fark;setItem(r);}
  function silItem(on){set(on+'.sil','1');}

  // ---- sunucu ----
  function iste(yol,opt){opt=opt||{};opt.headers={'X-Key':KEY};if(opt.body)opt.headers['Content-Type']='application/json';opt.cache='no-store';
    var kes=window.AbortController?new AbortController():null,sa=kes&&setTimeout(function(){kes.abort();},20000);if(kes)opt.signal=kes.signal;   // takılan istek eşitlemeyi kilitlemesin
    return fetch(URL_+yol,opt).then(function(r){return r.json().catch(function(){return {};}).then(function(d){
      if(!r.ok){var e=new Error(d.hata||('HTTP '+r.status));e.kod=r.status;e.k=d.k;throw e;}
      if(d.simdi){fark=d.simdi-Date.now();if(Math.abs(fark)<3000)fark=0;yaz('RGF',String(fark));}return d;});}).then(function(d){clearTimeout(sa);return d;},function(e){clearTimeout(sa);throw e;});}
  function govde(){var sinir=new Date(Date.now()-SAKLA*864e5).toISOString().slice(0,10);
    Object.keys(O).forEach(function(k){if(k.slice(3,13)<sinir)delete O[k];});return JSON.stringify({t:enson,k:O});}
  function gonder(keep){
    benimkiniOku();if(giden>=enson||!Object.keys(O).length)return Promise.resolve();
    var t=enson,b=govde();if(keep&&b.length>60000)return Promise.resolve();
    return iste('/'+ben,{method:'PUT',body:b,keepalive:!!keep}).then(function(){giden=Math.max(giden,t);yaz('RGG',String(giden));},function(e){
      if(e.kod===400&&e.k&&O[e.k]){if(window.console)console.warn('kayıt reddedildi',e.k);delete O[e.k];yaz('RGO',{t:enson,k:O});return gonder(keep);}   // tek bozuk kayıt gerisini tutmasın
      throw e;});}
  function al(){
    var g=Object.keys(D).map(function(c){return c+':'+D[c].t;}).join(',');
    return iste('?ben='+ben+(Object.keys(O).length&&giden?'&var=1':'')+'&g='+g).then(function(d){
      var ks={},n=0;Object.keys(d.cihaz||{}).forEach(function(c){var y=d.cihaz[c];if(c===ben||!y||!y.k)return;n++;
        for(var k in (D[c]||{k:{}}).k)ks[k]=1;for(var k2 in y.k)ks[k2]=1;D[c]=y;});
      if(!n)return [];yaz('RGD',D);return tazele(Object.keys(ks));});}
  function tur(){
    if(!KEY||mesgul)return;mesgul=true;clearTimeout(zam);var deg=[];
    gonder().then(al).then(function(x){deg=x;mesgul=false;var kaldi=giden<enson;setDurum(kaldi?'bekliyor':'tamam');haber(deg);planla(kaldi?GRUP:ara());})
      .catch(function(e){mesgul=false;setDurum(e.kod===401?'yetki':(e.kod===404?'yok':'hata'));planla(YOKLA);});}
  function ara(){return Date.now()-sonHareket>18e5?YOKLA*4:YOKLA;}
  function planla(ms){clearTimeout(zam);zam=setTimeout(function(){if(document.hidden&&giden>=enson)return;tur();},ms);}     // gizliyken yoklama yok; görünür olunca hemen
  function start(){basladi=true;if(KEY)tur();else setDurum('yok');}
  window.addEventListener('online',function(){if(basladi)tur();});
  window.addEventListener('storage',function(e){if(e.key==='RGO'){benimkiniOku();haber(tazele(Object.keys(O)));}});
  document.addEventListener('visibilitychange',function(){if(!document.hidden&&basladi)tur();});
  ['pointerdown','keydown'].forEach(function(o){document.addEventListener(o,function(){sonHareket=Date.now();},true);});
  document.addEventListener('focusout',function(){if(KEY&&giden<enson)planla(300);});
  window.addEventListener('pagehide',function(){if(KEY)gonder(true).catch(function(){});});
  return {get:get,set:set,list:list,item:item,setItem:setItem,addItem:addItem,silItem:silItem,start:start,
    onChange:function(f){chg.push(f);},onDurum:function(f){dur.push(f);f(durum);},durum:function(){return durum;}};
})();
</script>"""


def kayit_js():
    """Sayfaya konacak <script>. PANEL_KEY_MUDUR yoksa notlar eskisi gibi yalnız o tarayıcıda kalır ve sayfa bunu söyler."""
    key = os.environ.get("PANEL_KEY_MUDUR", "").strip()
    return _JS.replace("__API__", json.dumps(os.environ.get("PANEL_API") or API)).replace("__KEY__", json.dumps(key))

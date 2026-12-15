import os,json,re,time,statistics,html,datetime as dt
from pathlib import Path
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
BASE='https://www.amazon.com.mx'; NOW=dt.datetime.now(dt.timezone.utc); DAY=NOW.date().isoformat(); start=time.monotonic(); deadline=start+440
path=Path('history.json'); state=json.loads(path.read_text()) if path.exists() else {}; cfg=json.loads(Path('config.json').read_text()); meta=state.setdefault('_meta',{}); pending=meta.setdefault('pending',{}); session=requests.Session(); session.headers['User-Agent']='AmazonMXHunter/2.5 (personal price monitor)'; blocked=False; errors=0; last_request=0

def save():
 tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2)); tmp.replace(path)

def notify(msg, image=None, formatted=False):
 options={'parse_mode':'HTML'} if formatted else {}
 token=os.environ.get('TELEGRAM_BOT_TOKEN'); chat=os.environ.get('TELEGRAM_CHAT_ID')
 if not token or not chat:print('Telegram: faltan credenciales');return False
 if image and len(msg)<=1024:
  try:
   r=requests.post(f'https://api.telegram.org/bot{token}/sendPhoto',json={'chat_id':chat,'photo':image,'caption':msg,**options},timeout=8)
   if r.ok and r.json().get('ok'):return True
  except (requests.RequestException,ValueError):pass
  print('Imagen no disponible en Telegram; se intenta alerta de texto.')
 try:
  r=requests.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':msg[:4000],'disable_web_page_preview':True,**options},timeout=8); return r.ok and r.json().get('ok',False)
 except (requests.RequestException,ValueError):return False

def fetch(url):
 global blocked,errors,last_request
 if blocked or time.monotonic()+15>=deadline or urlparse(url).hostname!='www.amazon.com.mx':return None
 time.sleep(max(0,3-(time.monotonic()-last_request))); last_request=time.monotonic()
 try:
  r=session.get(url,timeout=(4,8),allow_redirects=False)
  if r.status_code in (403,429,503) or 'validateCaptcha' in r.text or 'captchacharacters' in r.text:
   blocked=True; meta['cooldown_until']=time.time()+3600; print('Acceso restringido; pausa de una hora.');return None
  if r.status_code!=200:errors+=1;return None
  return BeautifulSoup(r.text,'html.parser')
 except requests.RequestException:errors+=1;return None

def money(s):
 m=re.fullmatch(r'\s*(?:MXN\s*)?\$?\s*([\d,]+(?:\.\d{1,2})?)\s*',s or '')
 if not m:return None
 v=float(m[1].replace(',',''));return v if v>0 else None

def price(s,selector):
 x=s.select_one(selector);return money(x.get_text(strip=True)) if x else None

def product(asin):
 s=fetch(BASE+'/dp/'+asin)
 if not s:return None
 title=s.select_one('#productTitle'); p=price(s,'#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen, #corePriceDisplay_desktop_feature_div .a-price:not(.a-text-price) .a-offscreen'); ref=price(s,'#corePriceDisplay_desktop_feature_div .a-text-price .a-offscreen, #corePrice_feature_div .a-text-price .a-offscreen'); avail=s.select_one('#availability'); a=avail.get_text(' ',strip=True).lower() if avail else ''
 if not title or not p or any(x in a for x in ['no disponible','agotado','no está disponible']):return None
 deal_nodes=s.select('#corePriceDisplay_desktop_feature_div, #corePrice_feature_div, #dealBadge, #dealBadge_feature_div, #dealCountdown, #dealCountdown_feature_div')
 lightning=any(re.search(r'oferta\s+rel[aá]mpago|lightning\s+deal', n.get_text(' ',strip=True), re.I) for n in deal_nodes)
 image=None
 img=s.select_one('#landingImage, #imgBlkFront, #ebooksImgBlkFront')
 if img:
  candidates=[img.get('data-old-hires'),img.get('src')]
  try:
   dynamic=json.loads(img.get('data-a-dynamic-image','{}')); candidates.extend(sorted(dynamic,key=lambda u:dynamic[u][0]*dynamic[u][1],reverse=True))
  except (ValueError,TypeError,IndexError,KeyError):pass
  for url in candidates:
   if not isinstance(url,str):continue
   parsed=urlparse(url); host=parsed.hostname or ''
   if parsed.scheme=='https' and (host.endswith('.media-amazon.com') or host.endswith('.ssl-images-amazon.com')):
    image=url;break
 return title.get_text(' ',strip=True),p,ref,lightning,image

def main():
 if time.time()<meta.get('cooldown_until',0):print('Pausa por restricción activa');return
 regular=list(dict.fromkeys(cfg['sources']+cfg.get('category_sources', [BASE+'/s?k='+q for q in ('electronica','computadoras','herramientas','hogar+y+cocina','juguetes','ropa','calzado','belleza','deportes','mascotas','automotriz','videojuegos','libros','oficina','jardin','electrodomesticos','alimentos','navidad','celulares','audio','muebles','bebes')])));  cursor=meta.get('cursor',0); lightning_sources=cfg.get('lightning_sources',[]); sources=lightning_sources+regular[cursor%len(regular):]+regular[:cursor%len(regular)]; priority=set(); source_count=0; missing=0; eligible=0; duplicates=0; failed=0; discovered=0; analyzed=0; alerts=0; attempted=0; new=0
 tracked={x['asin']:x for x in cfg.get('watchlist',[]) if re.fullmatch('[A-Z0-9]{10}',x['asin'])}
 # Rotate sources, reserving most of the time for product checks.
 for i in range(min(len(sources), 24)):
  if time.monotonic()-start>100 or blocked:break
  idx=i; s=fetch(sources[idx]);
  if idx>=len(lightning_sources):meta['cursor']=(cursor+idx-len(lightning_sources)+1)%len(regular)
  if not s:continue
  source_count+=1
  for a in s.select('a[href]'):
   m=re.search(r'/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)',a['href'])
   if m and sources[idx] in lightning_sources:priority.add(m[1])
   if m and m[1] not in pending and m[1] not in state:pending[m[1]]=0;discovered+=1
   elif m and m[1] in state:pending.setdefault(m[1],0)
 for asin in tracked:pending.setdefault(asin,0)
 # Known products remain eligible, but are revisited after new products.
 for asin in state:
  if re.fullmatch('[A-Z0-9]{10}',asin):pending.setdefault(asin,0)
 ids=sorted(pending,key=lambda a:(a not in tracked,a in state,pending[a],a not in priority,state.get(a,{}).get('last_checked',0)))
 for asin in ids:
  if blocked or time.monotonic()+25>=deadline:break
  if time.time()-pending[asin]<(3600 if asin not in state else 900):continue
  attempted+=1; result=product(asin); pending[asin]=time.time()
  if not result:missing+=1;continue
  analyzed+=1; new+=asin not in state; title,p,ref,lightning,image=result; item=state.setdefault(asin,{'days':{},'last_alert':None}); days={k:v for k,v in item['days'].items() if k>=(NOW-dt.timedelta(days=90)).date().isoformat()}; prev=[v for k,v in days.items() if k<DAY and k>=(NOW-dt.timedelta(days=30)).date().isoformat()]; baseline=statistics.median(prev) if len(prev)>=7 else None; historical=(1-p/baseline)*100 if baseline else None; advertised=(1-p/ref)*100 if ref and ref>p else 0; target=tracked.get(asin,{}).get('target'); threshold=cfg['min_discount']; kind='Posible anomalía de precio' if historical is not None and historical>=80 else 'Descuento histórico' if historical is not None and historical>=threshold else 'Precio objetivo alcanzado' if target is not None and p<=target else 'Oferta anunciada' if advertised>=threshold else None
  if lightning and advertised>=threshold:kind='Oferta relámpago anunciada'
  days[DAY]=min(days.get(DAY,p),p);item.update(days=days,title=title,price=p,last_seen=DAY,last_checked=time.time())
  if kind:
   eligible+=1
   key=f'{kind}:{p:.2f}'; sent=item.setdefault('sent',{}); sent={k:v for k,v in sent.items() if time.time()-v<86400*30};item['sent']=sent
   legacy_key=f'{kind} (sin validar):{p:.2f}'
   if key not in sent and legacy_key not in sent and item.get('last_alert') not in (key,legacy_key):
    comparison=baseline if kind in ('Posible anomalía de precio','Descuento histórico') else ref
    discount=(1-p/comparison)*100 if comparison and comparison>p else None
    lowest=min(days.values()); old_prices=list(prev)
    record=bool(old_prices) and p<min(old_prices)
    headline='⚡ OFERTA RELÁMPAGO' if lightning else '🔥 '+kind.upper()
    if record:headline+=' — NUEVO MÍNIMO REGISTRADO'
    short=title[:180]; description=short.split(',')[0][:100]
    url=f'{BASE}/dp/{asin}'
    msg=f'<b>{html.escape(headline)}</b>\n\n{html.escape(description)}\n\n<b>Amazon:</b> {html.escape(short)}\n\n🔗 <a href="{url}">Ver oferta</a>\n\n🔥 <b>Ahora: ${p:,.2f} MXN'+(f' (-{discount:.1f}%)' if discount is not None else '')+'</b>'
    if discount is not None:
     label='Referencia histórica' if comparison==baseline and kind in ('Posible anomalía de precio','Descuento histórico') else 'Antes (referencia anunciada)'
     msg+=f'\n{label}: ${comparison:,.2f}\n💰 Ahorro: ${comparison-p:,.2f}'
    msg+=f'\n\n📉 Precio más bajo registrado (90 días): ${lowest:,.2f}'
    if not old_prices:msg+=' (historial inicial)'
    msg+='\nVerifica precio final y disponibilidad.'
    if notify(msg,image,formatted=True):sent[key]=time.time();item['last_alert']=key;alerts+=1
    else:failed+=1
   else:duplicates+=1
  save()
 report=f'Amazon MX Hunter\nDescubiertos nuevos: {discovered}\nConsultados: {attempted}\nPrecios leídos: {analyzed}\nNuevos analizados: {new}\nAlertas enviadas: {alerts}\nPendientes nuevos: {sum(a not in state for a in pending)}\nErrores HTTP/red: {errors}\nFuentes leídas: {source_count}\nConsultas sin precio válido: {missing}\nOfertas elegibles: {eligible}\nDuplicadas: {duplicates}\nEnvíos fallidos: {failed}'
 print(report); meta['last_report']=report
 if blocked:notify('Amazon restringió el acceso. Pausa de una hora.\n'+report)
 elif time.time()-meta.get('last_report_sent',0)>=21600:
  if notify(report):meta['last_report_sent']=time.time()
 save()
if __name__=='__main__':main()

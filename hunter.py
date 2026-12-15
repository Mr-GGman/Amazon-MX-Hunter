import os,json,re,time,statistics,datetime as dt
from pathlib import Path
from urllib.parse import urljoin,urlparse
import requests
from bs4 import BeautifulSoup
BASE='https://www.amazon.com.mx'; NOW=dt.datetime.now(dt.timezone.utc); DAY=NOW.date().isoformat()
statefile=Path('history.json'); state=json.loads(statefile.read_text()) if statefile.exists() else {}; cfg=json.loads(Path('config.json').read_text()); session=requests.Session(); session.headers['User-Agent']='AmazonMXHunter/1.0 (personal price monitor)'; blocked=False

def fetch(url):
 global blocked
 if blocked:return None
 if urlparse(url).hostname!='www.amazon.com.mx':return None
 time.sleep(3)
 try:
  r=session.get(url,timeout=20)
  if r.status_code in (403,429,503) or 'validateCaptcha' in r.text or 'captchacharacters' in r.text:
   blocked=True; print('Acceso restringido; se detiene la consulta.');return None
  r.raise_for_status(); return BeautifulSoup(r.text,'html.parser')
 except requests.RequestException as e: print('Consulta fallida:',type(e).__name__);return None

def money(s):
 if not s:return None
 m=re.fullmatch(r'\s*(?:MXN\s*)?\$?\s*([\d,]+(?:\.\d{1,2})?)\s*',s)
 if not m:return None
 v=float(m[1].replace(',',''));return v if v>0 else None

def price(node,selector):
 x=node.select_one(selector);return money(x.get_text(strip=True)) if x else None

def product(asin):
 s=fetch(BASE+'/dp/'+asin)
 if not s:return None
 title=s.select_one('#productTitle'); p=price(s,'#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen, #corePriceDisplay_desktop_feature_div .a-price:not(.a-text-price) .a-offscreen'); ref=price(s,'#corePriceDisplay_desktop_feature_div .a-text-price .a-offscreen, #corePrice_feature_div .a-text-price .a-offscreen')
 if not title or not p:return None
 avail=s.select_one('#availability'); a=avail.get_text(' ',strip=True).lower() if avail else ''
 if any(x in a for x in ['no disponible','agotado','no está disponible']):return None
 return title.get_text(' ',strip=True),p,ref

def discover():
 found=set()
 for url in cfg['sources']:
  s=fetch(url)
  if not s:continue
  for a in s.select('a[href]'):
   m=re.search(r'/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)',a['href'])
   if m:found.add(m[1])
   if len(found)>=cfg['max_discovered']:return sorted(found)
 return sorted(found)

def notify(msg):
 token=os.environ.get('TELEGRAM_BOT_TOKEN'); chat=os.environ.get('TELEGRAM_CHAT_ID')
 if not token or not chat:print('Telegram sin configurar:',msg);return False
 try:
  r=requests.post(f'https://api.telegram.org/bot{token}/sendMessage',json={'chat_id':chat,'text':msg[:4000],'disable_web_page_preview':True},timeout=20)
  if r.ok and r.json().get('ok'):return True
 except (requests.RequestException,ValueError):pass
 print('Telegram: envío fallido');return False

def main():
 tracked={x['asin']:x for x in cfg['watchlist'] if re.fullmatch('[A-Z0-9]{10}',x['asin'])}; ids=list(dict.fromkeys(list(tracked)+discover()))
 for asin in ids:
  if blocked:break
  result=product(asin)
  if not result:continue
  title,p,ref=result; item=state.setdefault(asin,{'days':{},'last_alert':None}); days=item['days']; days={k:v for k,v in days.items() if k>=(NOW-dt.timedelta(days=90)).date().isoformat()}; previous=[v for k,v in days.items() if k<DAY and k>=(NOW-dt.timedelta(days=30)).date().isoformat()]; baseline=statistics.median(previous) if len(previous)>=7 else None
  historical=(1-p/baseline)*100 if baseline else None; advertised=(1-p/ref)*100 if ref and ref>p else 0; target=tracked.get(asin,{}).get('target'); hit=target is not None and p<=target
  days[DAY]=min(days.get(DAY,p),p);item.update(days=days,title=title,price=p,last_seen=DAY)
  threshold=cfg['min_discount']; kind='Posible anomalía de precio' if historical is not None and historical>=80 else 'Descuento histórico' if historical is not None and historical>=threshold else 'Precio objetivo alcanzado' if hit else 'Oferta anunciada (sin validar)' if advertised>=threshold else None
  if kind:
   key=f'{kind}:{p:.2f}'; last=item.get('last_alert');
   if last!=key:
    msg=f'{kind}\n{title}\nContado mostrado: ${p:,.2f} MXN\n'+(f'Caída histórica: {historical:.1f}%\n' if historical is not None else 'Historial insuficiente\n')+f'Descuento anunciado: {advertised:.1f}%\n{BASE}/dp/{asin}\nVerifica variante, vendedor, disponibilidad y precio final.'
    if notify(msg):item['last_alert']=key
  else:item['last_alert']=None
 statefile.write_text(json.dumps(state,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

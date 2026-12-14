"""CA-12 en servidor de pruebas local. Configurar según README."""
import os,uuid
from html.parser import HTMLParser
from locust import HttpUser,task,between
from locust.exception import StopUser
class Campos(HTMLParser):
 def __init__(self):
  super().__init__()
  self.valores={}
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if tag=='input' and a.get('type')=='hidden' and 'name' in a:
   self.valores[a['name']]=a.get('value','')
class Sesion(HttpUser):
 host='http://127.0.0.1:5000'
 wait_time=between(.3,.9)
 def on_start(self):
  if self.host!='http://127.0.0.1:5000':raise StopUser()
  form=Campos()
  form.feed(self.client.get('/login').text)
  form.valores.update(username=os.environ['DEMO_USER'],password=os.environ['DEMO_PASSWORD'])
  self.client.post('/login',data=form.valores)
  if not self.historial():raise StopUser()
 @task
 def historial(self):
  with self.client.get('/inspections?status=accepted',catch_response=True,allow_redirects=False) as r:
   if r.status_code!=200 or os.environ['DEMO_MARKER'] not in r.text or 'type="password"' in r.text:
    r.failure('No se obtuvo el historial autenticado')
    return False
   return True
 @task
 def captura(self):
  meta={k:os.environ['DEMO_'+k.upper()] for k in ['recipe','lot','batch','operator']}
  meta.update(external_id=uuid.uuid4().hex,measured_angle=10,shift='A')
  with self.client.post('/api/inspections',headers={'X-API-Key':os.environ['AZA_CAPTURE_API_KEY']},json=meta,catch_response=True,allow_redirects=False) as r:
   if r.status_code!=201:r.failure('No se confirmó la creación')

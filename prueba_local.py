"""CA-05, CA-10 y duplicado. Solo contra una instancia local de pruebas."""
import os,uuid,json,io
from PIL import Image
import requests
url='http://127.0.0.1:5000/api/inspections'
key=os.environ['AZA_CAPTURE_API_KEY']
assert key
meta={k:os.environ['DEMO_'+k.upper()] for k in ['recipe','lot','batch','operator']}
meta.update(external_id=uuid.uuid4().hex,measured_angle=10,shift='A')
s=requests.Session()
s.trust_env=False
def send(case,status,auth=None,photo=None):
 headers={} if auth is None else {'X-API-Key':auth}
 args=dict(json=meta) if photo is None else dict(data={'metadata':json.dumps(meta)},files={'image':('prueba.png',photo,'image/png')})
 r=s.post(url,headers=headers,timeout=30,allow_redirects=False,**args)
 print(case,r.status_code,'esperado',status)
 if r.status_code!=status: raise RuntimeError(case)
 return r
send('CA-05 sin clave',401)
send('CA-05 clave inválida',401,uuid.uuid4().hex)
buf=io.BytesIO()
Image.new('RGB',(100,100),'navy').save(buf,'PNG')
send('CA-10 contenido inválido',400,key,b'archivo de texto')
big=io.BytesIO()
Image.new('RGB',(2048,2048),'blue').save(big,'PNG',compress_level=0)
assert len(big.getvalue())>10*1024**2
send('CA-10 petición mayor de 12 MiB',413,key,big.getvalue())
big=io.BytesIO()
Image.new('RGB',(1950,1950),'blue').save(big,'PNG',compress_level=0)
assert 10*1024**2<len(big.getvalue())<12*1024**2
send('CA-10 imagen mayor de 10 MiB',400,key,big.getvalue())
r=send('CA-10 válida',201,key,buf.getvalue())
print('Verificar imagen y operador en detalle',meta['external_id'],r.text[:350])
assert send('CA-09 duplicado',200,key,buf.getvalue()).json().get('duplicate')

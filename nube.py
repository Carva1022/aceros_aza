"""Arranque WSGI para la vista privada de demostración."""
import os,time
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).with_name('.env'))
os.environ['TZ']='America/Santiago'
if hasattr(time,'tzset'):
    time.tzset()
os.environ['COOKIE_SECURE']='true'
if not os.getenv('FLASK_SECRET_KEY'):
    raise RuntimeError('Configure FLASK_SECRET_KEY antes de iniciar')
from src.main import app as application
@application.after_request
def headers(response):
    response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='same-origin'
    return response
if __name__=='__main__':
    from waitress import serve
    serve(application,host='0.0.0.0',port=3000,url_scheme='https',threads=6)

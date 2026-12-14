"""Regresión ES4 sobre SQLite real y peticiones Flask."""
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import sqlite3
import unittest

from flask import Flask
from src.web.routes import bp
from src.database.models import inicializar_db
from src.database.auth import bootstrap_admin
from src.database.connection import close_db, get_db, transaction


class Entrega(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.app = Flask('src')
        self.app.config.update(TESTING=True, SECRET_KEY='testing', DATABASE_PATH=root/'main.db',
                               IMAGE_DIR=root/'photos', CAPTURE_OUTBOX_PATH=root/'pending.db',
                               CAPTURE_API_KEY='sample', MAX_IMAGE_SIZE=10485760)
        self.app.register_blueprint(bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            inicializar_db()
            with transaction() as db:
                bootstrap_admin(db,'test','solo-para-pruebas')
                db.execute("INSERT INTO recipes(name,min_angle,max_angle) VALUES('R',9,11)")
                db.execute("INSERT INTO lots(code) VALUES ('L'),('otro')")
                db.execute("INSERT INTO batches(code,lot_id) VALUES('B',1)")
                for role in ['supervisor','operator']:
                    u=db.execute("INSERT INTO users(username,password_hash) VALUES(?,'x')",(role,)).lastrowid
                    db.execute("INSERT INTO user_roles SELECT ?,id FROM roles WHERE name=?",(u,role))
        self.client=self.app.test_client()
        self.identify(1)
        self.payload=dict(external_id='e1',measured_angle=10,recipe='R',lot='L',batch='B',operator='operator')
        self.headers={'X-API-Key':'sample'}

    def identify(self,uid):
        with self.client.session_transaction() as s:
            s['user_id']=uid
            s['_csrf_token']='testing'

    def post(self,url,**kw):
        return self.client.post(url,data=dict(_csrf_token='testing',**kw))

    def test_api_auth(self):
        for h in ({},{'X-API-Key':'otra'}):
            self.assertEqual(self.client.post('/api/inspections',json=self.payload,headers=h).status_code,401)

    def test_capture_to_dashboard(self):
        raw=(Path(__file__).resolve().parents[1]/'test_images/muestra_prueba_azul.png').read_bytes()
        r=self.client.post('/api/inspections',headers=self.headers,
                           data={'metadata':json.dumps(self.payload),'image':(io.BytesIO(raw),'foto.png')})
        self.assertEqual((r.status_code,r.json['status']),(201,'accepted'))
        image=self.client.get(r.json['image_url'])
        self.assertEqual(image.data,raw)
        image.close()
        page=self.client.get('/').text
        self.assertIn(r.json['image_url'],page)
        self.assertIn('rotate(-10.0',page)
        self.assertIn('operator',self.client.get('/inspections/1').text)
        self.assertIn('Tendencia diaria',self.client.get('/reports').text)
        self.assertTrue(self.client.post('/api/inspections',headers=self.headers,json=self.payload).json['duplicate'])

    def test_version(self):
        self.client.post('/api/inspections',headers=self.headers,json=self.payload)
        self.post('/admin/recipes',name='R-v2',min_angle=6,max_angle=8,ideal=7,diameter=6,
                  billet_yield=90,wire_rod_material='acero',previous_id=1)
        with self.app.app_context():
            db=get_db()
            self.assertEqual([tuple(x) for x in db.execute('SELECT active,previous_id FROM recipes ORDER BY id')],[(0,None),(1,1)])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE recipes SET min_angle=1 WHERE id=1')
        self.assertIn('9.0°',self.client.get('/inspections/1').text)

    def test_batch(self):
        self.client.post('/api/inspections',headers=self.headers,json=self.payload)
        self.post('/admin/batches/1/lot',lot_id=2)
        with self.app.app_context():
            self.assertEqual(get_db().execute('SELECT lot_id FROM batches').fetchone()[0],1)

    def test_pagination(self):
        with self.app.app_context(), transaction() as db:
            db.executemany("INSERT INTO inspections(external_id,status,inspected_at) VALUES(?,'review',CURRENT_TIMESTAMP)",[(str(k),) for k in range(501)])
        self.assertIn('/inspections/1"',self.client.get('/inspections?page=11&status=review').text)
        self.assertNotIn('Siguiente',self.client.get('/inspections?page=11&status=review').text)
        self.assertIn('Siguiente',self.client.get('/inspections?page=1&status=review').text)

    def test_roles(self):
        with self.app.app_context():
            get_db().execute("UPDATE users SET locked_until=datetime('now','+1 hour') WHERE id=3")
        self.identify(3)
        self.assertEqual(self.post('/access/3').status_code,403)
        self.identify(2)
        self.assertEqual(self.post('/access/1').status_code,403)
        self.assertEqual(self.post('/access/3').status_code,302)
        with self.app.app_context():
            self.assertIsNone(get_db().execute('SELECT locked_until FROM users WHERE id=3').fetchone()[0])

    def test_profile_and_audit(self):
        self.assertEqual(self.client.post('/admin/users/3/edit').status_code,400)
        self.post('/admin/users/3/edit',display_name='Turno A')
        self.assertIn('Turno A',self.client.get('/admin/users').text)
        self.assertIn('edit_profile',self.client.get('/events').text)

    def test_expiry(self):
        with self.client.session_transaction() as s:
            s['activity']=1
        self.assertEqual(self.client.get('/').status_code,302)

    def test_recovery_once(self):
        import re
        response=self.post('/recovery',password='solo-para-pruebas')
        code=re.search(r'<code[^>]*>([^<]+)',response.text)[1]
        self.assertEqual(self.post('/recover',username='test',password='nueva-para-pruebas',code=code).status_code,302)
        self.identify(1)
        self.assertEqual(self.post('/recover',username='test',password='nueva-para-pruebas',code=code).status_code,400)

    def test_device_keys(self):
        self.app.config['DEVICE_KEYS']=[dict(id='sensor',key='sample',expires=1)]
        headers={**self.headers,'X-Device-ID':'sensor'}
        self.assertEqual(self.client.post('/api/inspections',headers=headers,json=self.payload).status_code,401)
        self.app.config['DEVICE_KEYS'][0]['expires']=4102444800
        self.assertEqual(self.client.post('/api/inspections',headers=headers,json=self.payload).status_code,201)

    def test_guard(self):
        self.app.config['LOGIN_GUARD']=True
        self.client=self.app.test_client()
        self.client.get('/login')
        with self.client.session_transaction() as s:
            csrf=s['_csrf_token']
        data=dict(username='test',password='incorrecta',_csrf_token=csrf)
        self.assertIn('Verificación',self.client.post('/login',data=data).text)
        with self.client.session_transaction() as s:
            data.update(answer=str(sum(s['challenge'])),password='solo-para-pruebas')
        self.assertEqual(self.client.post('/login',data=data).status_code,302)
        self.assertEqual(self.client.get('/').status_code,200)

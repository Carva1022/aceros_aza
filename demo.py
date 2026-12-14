"""Carga aislada en una instalación nueva de demostración. No apunta a planta."""
import os
from pathlib import Path
from datetime import datetime,timedelta
from src.core.config import Config
from src.database.connection import transaction
from src.database.models import inicializar_db
from src.database.auth import bootstrap_admin,hash_password
from src.capture_sync import process_capture
from flask import Flask
from shutil import copyfile
from secrets import token_urlsafe

def seed():
    if not os.getenv('AZA_ADMIN_PASSWORD'):
        raise SystemExit('Ejecuta configurar.py primero.')
    app=Flask(__name__)
    app.config.from_object(Config)
    path=Path(app.config['DATABASE_PATH'])
    if path.exists():
        raise SystemExit('Por seguridad, demo.py solo crea bases nuevas. Usa una carpeta de demostración limpia.')
    with app.app_context():
        inicializar_db()
        with transaction() as db:
            bootstrap_admin(db)
            for i in range(1,4):
                db.execute('INSERT INTO recipes(name,min_angle,max_angle,ideal,diameter,billet_yield,wire_rod_material,wire_rod_grade) VALUES(?,?,?,?,?,?,?,?)',
                           (f'R-0{i}',8+i,10+i,9+i,5+i,95,'Acero al carbono','Demo'))
                db.execute('INSERT INTO lots(code) VALUES(?)',(f'L-0{i}',))
                for j in range(2):
                    db.execute('INSERT INTO batches(code,lot_id) VALUES(?,?)',(f'B-{i}{j}',i))
                uid=db.execute('INSERT INTO users(username,password_hash) VALUES(?,?)',(f'operador{i}',hash_password(token_urlsafe(24)))).lastrowid
                db.execute("INSERT INTO user_roles SELECT ?,id FROM roles WHERE name='operator'",(uid,))
        images=Path(Config.IMAGE_DIR)/'demo'
        images.mkdir(exist_ok=True,parents=True)
        now=datetime.now().replace(microsecond=0)
        for k in range(540):
            i=1+(k//6)%3
            dt=now-timedelta(minutes=40*k)
            photo=None
            if k<6:
                photo=f'demo/captura{k}.png'
                copyfile(Path(__file__).parent/'test_images'/('rechazada_01.png' if k==1 else 'muestra_prueba_azul.png'),Config.IMAGE_DIR/photo)
            data=dict(recipe=f'R-0{i}' if k%23!=7 else 'Pendiente',lot=f'L-0{i}',batch=f'B-{i}{k%2}',
                      measured_angle=9+i+(3 if k%(4+dt.day%5)==1 else 0),operator=f'operador{1+(k//2)%3}',
                      external_id=f'DEMO-{k:04}',shift='ABC'[dt.hour//8],inspected_at=dt.isoformat(sep=' '))
            process_capture(data,photo)
    print('540 registros de demostración creados.')
if __name__=='__main__':
    seed()

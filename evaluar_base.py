"""Compara consultas en una COPIA de la base proporcionada y prueba la migración."""
from pathlib import Path
import sqlite3,sys,statistics,time,tempfile
from flask import Flask
from src.database.models import inicializar_db
from src.database.connection import get_db,close_db

def benchmark(db):
    for field in ['recipe_id','lot_id','batch_id']:
        value=db.execute(f'SELECT {field} FROM inspections WHERE {field} IS NOT NULL LIMIT 1').fetchone()
        if not value:
            continue
        sql=f'SELECT COUNT(*) FROM inspections WHERE {field}=?'
        n=db.execute(sql,value).fetchone()[0]
        durations=[]
        for _ in range(101):
            t=time.perf_counter_ns()
            assert db.execute(sql,value).fetchone()[0]==n
            durations.append(time.perf_counter_ns()-t)
        print(field,n,statistics.median(durations)/1000,'µs',db.execute('EXPLAIN QUERY PLAN '+sql,value).fetchone()[-1])

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as temp:
        source=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True)
        dest=Path(temp)/'demo.db'
        target=sqlite3.connect(dest)
        source.backup(target)
        source.close()
        print('Antes',sqlite3.sqlite_version)
        benchmark(target)
        n=target.execute('SELECT count(*) FROM inspections').fetchone()[0]
        target.close()
        app=Flask(__name__)
        app.config['DATABASE_PATH']=dest
        app.teardown_appcontext(close_db)
        with app.app_context():
            inicializar_db()
            inicializar_db()
            db=get_db()
            print('Después')
            benchmark(db)
            assert db.execute('SELECT count(*) FROM inspections').fetchone()[0]==n
            assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
            assert not db.execute('pragma foreign_key_check').fetchall()
            print(n,'registros preservados. Integridad OK.')

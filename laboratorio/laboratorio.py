"""Ensayo aislado. No abre ni altera la base de la aplicación."""
import sqlite3,random,statistics,time,csv,datetime,html
from pathlib import Path
out=Path('resultados')
out.mkdir(exist_ok=True)
db=sqlite3.connect(':memory:')
q=db.execute
db.executescript("""
PRAGMA foreign_keys=ON;
CREATE TABLE versions(recipe_id INTEGER,version INTEGER,lo REAL NOT NULL,hi REAL NOT NULL,PRIMARY KEY(recipe_id,version),CHECK(lo<=hi));
CREATE TRIGGER immutable BEFORE UPDATE ON versions BEGIN SELECT RAISE(ABORT,'Crear otra versión'); END;
CREATE TABLE batches(id INTEGER PRIMARY KEY,lot_id INTEGER NOT NULL, UNIQUE(id,lot_id));
CREATE TABLE inspections(external_id TEXT PRIMARY KEY,inspected_at TEXT NOT NULL,recipe_id INTEGER NOT NULL,version INTEGER NOT NULL,lot_id INTEGER NOT NULL,batch_id INTEGER NOT NULL,operator TEXT NOT NULL,shift TEXT NOT NULL,angle REAL NOT NULL,
FOREIGN KEY(recipe_id,version) REFERENCES versions, FOREIGN KEY(batch_id,lot_id) REFERENCES batches(id,lot_id));
CREATE VIEW report AS SELECT *,CASE WHEN angle BETWEEN lo AND hi THEN 'Aceptada' ELSE 'Rechazada' END AS status FROM inspections JOIN versions USING(recipe_id,version);
""")
for i in range(1,9):
 for v in [1,2]:q('INSERT INTO versions VALUES(?,?,?,?)',(i,v,8+i,10+i+(v-1)*.5))
db.executemany('INSERT INTO batches VALUES(?,?)',[(i,i//50+1) for i in range(1000)])
rng=random.Random(42)
start=datetime.datetime(2026,1,1,tzinfo=datetime.timezone.utc)
def rows():
 for i in range(50000):
  b=i//50
  r=b//50%8+1
  yield (f'SIM-{i:05}',(start+datetime.timedelta(minutes=i*2)).isoformat(),r,1+int(i>=25000),b//50+1,b,'OP'+str(i//240%6),'ABC'[i//240%3],round(rng.gauss(9+r,.75),2))
db.executemany('INSERT INTO inspections VALUES(?,?,?,?,?,?,?,?,?)',rows())
for sql in ['UPDATE batches SET lot_id=22 WHERE id=0','UPDATE versions SET hi=90 WHERE recipe_id=1','INSERT INTO inspections SELECT * FROM inspections LIMIT 1']:
 try:q(sql)
 except sqlite3.IntegrityError:continue
 raise AssertionError(sql)
def export(name,cur):
 with open(out/(name+'.csv'),'w',encoding='utf-8-sig',newline='') as f:
  w=csv.writer(f,delimiter=';')
  w.writerow([x[0] for x in cur.description])
  w.writerows(cur)
export('detalle',q('SELECT * FROM report ORDER BY inspected_at'))
for col in ['shift','recipe_id','lot_id','batch_id','operator','date(inspected_at)']:
 export(col.split('(')[0],q(f"""SELECT {col} grupo,count(*) total,round(avg(angle),3) grados,round(100*avg(status='Aceptada'),2) aprobacion_pct,round(100*avg(status='Rechazada'),2) rechazo_pct FROM report GROUP BY 1 ORDER BY 1"""))
def medir(c):
 s=f'SELECT count(*) FROM inspections WHERE {c}=?'
 a=(3,)
 plan=q('EXPLAIN QUERY PLAN '+s,a).fetchone()[-1]
 n=q(s,a).fetchone()[0]
 t=[]
 for _ in range(101):
  inicio=time.perf_counter_ns()
  assert q(s,a).fetchone()[0]==n
  t.append((time.perf_counter_ns()-inicio)/1000)
 return n,statistics.median(t),plan
for c in ['recipe_id','lot_id','batch_id']:
 n,t,p=medir(c)
 q(f'CREATE INDEX idx_inspections_{c} ON inspections({c})')
 m,u,z=medir(c)
 assert n==m
 print(c,n,round(t,2),round(u,2),p,z)
print('SQLite',sqlite3.sqlite_version,q('SELECT status,count(*) FROM report GROUP BY status').fetchall())

"""Respaldo local con comprobación de integridad. Restaurar en una carpeta nueva."""
import hashlib
import json
import logging
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify(root):
    root = Path(root)
    for name, expected in json.loads((root/'manifest.json').read_text()).items():
        file = (root/name).resolve()
        if not file.is_relative_to(root.resolve()) or digest(file) != expected:
            raise ValueError('Fallo de integridad de respaldo')
    with closing(sqlite3.connect((root/'aza_trazabilidad.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Base inconsistente')
        for (name,) in db.execute('SELECT image_path FROM inspections WHERE image_path IS NOT NULL'):
            photo=(root/'images'/name).resolve()
            if not photo.is_relative_to((root/'images').resolve()) or not photo.is_file():
                raise ValueError('Falta una imagen referenciada')
        return db.execute('SELECT count(*) FROM inspections').fetchone()[0]


def backup(config, destination):
    root=Path(destination).resolve()/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    images=Path(config['IMAGE_DIR']).resolve()
    if root.is_relative_to(images):
        raise ValueError('Use un destino fuera de las imágenes')
    stage=root.with_suffix('.partial')
    stage.mkdir(mode=0o700,parents=True)
    for key, name in [('DATABASE_PATH','aza_trazabilidad.sqlite3'),('CAPTURE_OUTBOX_PATH','capture_outbox.sqlite3')]:
        source=Path(config[key]).resolve()
        if key=='CAPTURE_OUTBOX_PATH' and not source.exists():
            continue
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db, closing(sqlite3.connect(stage/name)) as clone:
            db.backup(clone)
    if images.is_dir():
        shutil.copytree(images,stage/'images')
    hashes={p.relative_to(stage).as_posix():digest(p) for p in stage.rglob('*') if p.is_file()}
    (stage/'manifest.json').write_text(json.dumps(hashes))
    verify(stage)
    stage.rename(root)
    logging.info('Respaldo verificado %s',root)
    return root


if __name__=='__main__':
    import sys
    from src.core.config import Config
    if len(sys.argv)==4 and sys.argv[1]=='restore':
        source,target=map(lambda path:Path(path).resolve(),sys.argv[2:])
        if target.is_relative_to(source):
            raise ValueError('Use una carpeta externa nueva')
        verify(source)
        shutil.copytree(source,target)
        print('Inspecciones restauradas y verificadas:',verify(target))
    elif len(sys.argv)==3 and sys.argv[1]=='backup':
        print(backup(vars(Config),sys.argv[2]))
    else:
        raise SystemExit('python -m src.respaldo backup DESTINO | restore ORIGEN DESTINO_NUEVO')

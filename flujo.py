"""Envío real por la cola de captura a la demo local."""
from src.core.config import Config
from src.capture_client import CaptureOutbox,sync_once
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory
import os
if __name__=='__main__':
    with TemporaryDirectory() as temp:
        box=CaptureOutbox(Path(temp)/'pendientes.db')
        capture='TEST-'+uuid4().hex
        box.enqueue(dict(recipe='R-01',lot='L-01',batch='B-10',measured_angle=10,operator='operador1',external_id=capture,shift='A'),'test_images/muestra_prueba_azul.png')
        result=sync_once(box,'http://127.0.0.1:5000/api/inspections',Config.CAPTURE_API_KEY)
        print(capture,result)
        if result['sent']!=1:
            raise SystemExit('No se recibió confirmación. Solo se descarta la captura sintética temporal.')

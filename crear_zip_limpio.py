from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
base = Path(__file__).resolve().parent
target = base.parent/'Codigo_AZA_ES4.zip'
folders = {'src','tests','sql','test_images','evidencias','laboratorio','.github'}
files = {'nube.py','NUBE.md','Dockerfile','.gitignore','.dockerignore','.env.example','README.md','requirements.txt',
         'requirements-web.txt','requirements-dev.txt','instalar.bat','iniciar.bat','demo.py',
         'configurar.py','flujo.py','evaluar_base.py','locustfile.py','prueba_local.py',
         'crear_zip_limpio.py','crear_zip_limpio.bat'}
with ZipFile(target,'w',ZIP_DEFLATED) as z:
    for path in sorted(base.rglob('*')):
        rel=path.relative_to(base)
        if not path.is_file() or path.is_symlink() or '__pycache__' in rel.parts:
            continue
        if rel.parts[0] not in folders and rel.as_posix() not in files:
            continue
        if path.name=='.env' or path.suffix in {'.db','.sqlite3','.lock','.pyc'}:
            continue
        z.write(path,Path('aceros_aza')/rel)
print(target)

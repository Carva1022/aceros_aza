import warnings
from datetime import datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from flask import current_app
from PIL import Image, UnidentifiedImageError
from werkzeug.datastructures import FileStorage

_ALLOWED_FORMATS = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "BMP": ".bmp",
}


def save_inspection_image(upload: FileStorage) -> str:
    """Guarda una imagen validada y devuelve su ruta relativa para la base de datos."""
    image_data = upload.stream.read(current_app.config["MAX_IMAGE_SIZE"] + 1)
    if not image_data:
        raise ValueError("La imagen está vacía.")
    if len(image_data) > current_app.config["MAX_IMAGE_SIZE"]:
        raise ValueError("La imagen supera el límite de 10 MB.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(image_data)) as image:
                image_format = image.format
                width, height = image.size
                if image_format not in _ALLOWED_FORMATS:
                    raise ValueError("Formato no válido; se acepta PNG, JPEG o BMP.")
                if width * height > 25_000_000:
                    raise ValueError("La imagen supera el límite de 25 megapíxeles.")
                image.verify()
            with Image.open(BytesIO(image_data)) as image:
                image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError, OSError) as error:
        raise ValueError("El archivo no es una imagen válida o supera el límite de decodificación.") from error

    extension = _ALLOWED_FORMATS[image_format]
    now = datetime.now()
    relative_path = Path(now.strftime("%Y")) / now.strftime("%m") / f"{uuid4().hex}{extension}"
    destination = Path(current_app.config["IMAGE_DIR"]) / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as image_file:
        image_file.write(image_data)
    return relative_path.as_posix()


def remove_inspection_image(relative_path: str | None) -> bool:
    if not relative_path:
        return False
    image_root = Path(current_app.config["IMAGE_DIR"]).resolve()
    stored_path = Path(relative_path)
    if stored_path.is_absolute() or ".." in stored_path.parts:
        raise ValueError("La ruta de imagen almacenada no es válida.")
    image_path = (image_root / stored_path).resolve()
    if not image_path.is_relative_to(image_root):
        raise ValueError("La ruta de imagen está fuera del almacenamiento permitido.")
    if image_path.is_file():
        image_path.unlink()
        return True
    return False

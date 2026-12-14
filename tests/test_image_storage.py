import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask
from PIL import Image
from werkzeug.datastructures import FileStorage

from src.web.image_storage import remove_inspection_image, save_inspection_image


class InspectionImageStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.app = Flask(__name__)
        self.app.config.update(
            IMAGE_DIR=Path(self.temp_dir.name),
            MAX_IMAGE_SIZE=1024 * 1024,
        )
        self.context = self.app.app_context()
        self.context.push()
        self.addCleanup(self.context.pop)

    def _image_upload(self, image_format: str, filename: str = "input.png") -> FileStorage:
        stream = BytesIO()
        Image.new("RGB", (8, 8), (20, 80, 140)).save(stream, format=image_format)
        return FileStorage(stream=BytesIO(stream.getvalue()), filename=filename)

    def test_saves_supported_image_with_generated_relative_path(self):
        for image_format, suffix in (("PNG", ".png"), ("JPEG", ".jpg"), ("BMP", ".bmp")):
            with self.subTest(image_format=image_format):
                path = save_inspection_image(
                    self._image_upload(image_format, "../../client-controlled.png")
                )
                saved_file = Path(self.temp_dir.name) / path
                self.assertTrue(saved_file.is_file())
                self.assertEqual(saved_file.suffix, suffix)
                with Image.open(saved_file) as image:
                    self.assertEqual(image.format, image_format)
                remove_inspection_image(path)
                self.assertFalse(saved_file.exists())

    def test_rejects_non_image_data(self):
        upload = FileStorage(stream=BytesIO(b"not an image"), filename="photo.png")
        with self.assertRaisesRegex(ValueError, "imagen válida"):
            save_inspection_image(upload)

    def test_rejects_image_over_size_limit(self):
        upload = FileStorage(
            stream=BytesIO(b"x" * (self.app.config["MAX_IMAGE_SIZE"] + 1)),
            filename="large.png",
        )
        with self.assertRaisesRegex(ValueError, "10 MB"):
            save_inspection_image(upload)

    def test_rejects_path_outside_image_directory(self):
        outside = Path(self.temp_dir.name).parent / f"{Path(self.temp_dir.name).name}-outside.txt"
        outside.write_text("keep", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        with self.assertRaisesRegex(ValueError, "ruta de imagen almacenada"):
            remove_inspection_image(f"../{outside.name}")
        self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()

"""Local OCR worker for non-Windows hosts. Read one image from stdin."""
import io
import json
import site
import sys
from pathlib import Path

import tessdata
from PIL import Image, ImageOps
from tesserocr import PSM, RIL, PyTessBaseAPI, iterate_level


def scan(data):
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as original:
        if original.width * original.height > 16_000_000:
            raise ValueError("Image too large")
        image = ImageOps.exif_transpose(original).convert("L")
    image.thumbnail((3200, 3200))
    # Small chat previews often lose all but the largest amount in sparse OCR.
    if image.width < 960 and image.height > image.width:
        scale = min(5, 960 / image.width, 2800 / image.height)
        if scale > 1:
            image = image.resize((round(image.width * scale), round(image.height * scale)),
                                 Image.Resampling.LANCZOS)
            image = ImageOps.autocontrast(image)
    directories = [Path(tessdata.data_path()), Path(tessdata.__file__).parent / "share" / "tessdata"]
    if site.getuserbase():
        directories.append(Path(site.getuserbase()) / "share" / "tessdata")
    directory = next(folder for folder in directories if (folder / "eng.traineddata").is_file())
    lines = []
    with PyTessBaseAPI(path=str(directory), lang="eng", psm=PSM.SPARSE_TEXT) as api:
        api.SetImage(image)
        api.Recognize()
        iterator = api.GetIterator()
        if iterator and not iterator.Empty(RIL.TEXTLINE):
            for line in iterate_level(iterator, RIL.TEXTLINE):
                box = line.BoundingBox(RIL.TEXTLINE)
                text = (line.GetUTF8Text(RIL.TEXTLINE) or "").strip()
                if box and text:
                    lines.append(dict(text=text, x=box[0]/image.width, y=box[1]/image.height))
    return dict(lines=lines, ratio=image.height/image.width)


if __name__ == "__main__":
    print(json.dumps(scan(sys.stdin.buffer.read())))

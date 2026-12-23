"""Uploaded pictures: every file is decoded and re-encoded, so nothing but pixels is stored."""
import io
import secrets
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageCms, ImageOps

from .config import settings

Image.MAX_IMAGE_PIXELS = 80_000_000
MAX_BYTES = 12 * 1024 * 1024
URL_PREFIX = "/uploads/"


def root() -> Path:
    path = Path(settings.upload_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def path_for(url: str) -> Path:
    base = root().resolve()
    path = (base / url.removeprefix(URL_PREFIX)).resolve()
    if not url.startswith(URL_PREFIX) or not path.is_relative_to(base):
        raise ValueError("Not an uploaded file")
    return path


def open_image(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"])
        img.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(415, "Could not read this picture. Use a JPG, PNG or WebP file.")
    img = ImageOps.exif_transpose(img)
    icc = img.info.get("icc_profile")
    if icc and img.mode in ("RGB", "RGBA", "L"):
        try:
            img = ImageCms.profileToProfile(img, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                            ImageCms.createProfile("sRGB"),
                                            outputMode="RGBA" if img.mode == "RGBA" else "RGB")
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass
    return img


def pdf_pages(data: bytes, limit: int) -> list[Image.Image]:
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        raise HTTPException(415, "Could not open this PDF. It may be damaged or password-protected.")
    try:
        if len(doc) > limit:
            raise HTTPException(413, f"This menu has too many pages (the limit is {limit}).")
        pages = []
        for page in doc:
            w, h = page.get_size()
            scale = min(3.0, 1600 / max(1.0, min(w, h)), 7000 / max(w, h, 1.0))
            pages.append(page.render(scale=scale).to_pil().convert("RGB"))
        return pages
    finally:
        doc.close()


def save(img: Image.Image, tenant_id: int, kind: str, max_side: int, quality: int = 86) -> str:
    """Store as WebP under a random name and return its URL."""
    img = img.convert("RGBA" if "A" in img.getbands() or "transparency" in img.info else "RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    folder = root() / str(tenant_id) / kind
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.webp"
    img.save(folder / name, "WEBP", quality=quality, method=4)
    return f"{URL_PREFIX}{tenant_id}/{kind}/{name}"


def load(url: str) -> Image.Image:
    with Image.open(path_for(url)) as img:
        return img.convert("RGB")

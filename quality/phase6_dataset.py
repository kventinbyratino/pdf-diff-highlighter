"""Synthetic replacement corpus; not a reconstruction of historical results."""
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

import fitz
from PIL import Image
from pypdf import PdfReader, PdfWriter, Transformation

PAGE_SIZE = fitz.Rect(0, 0, 400, 300)
ADDED_LINE = (244, 109, 320, 109)  # raster-facing PDF points, from top


@dataclass(frozen=True)
class Case:
    name: str
    left: str
    right: str
    expected_image_changed: bool
    expected_text_changed: bool = False


BASE = 'vector_base.pdf'
LINE = 'vector_added_line.pdf'
SCAN = 'scan_base.pdf'
CASES = (
    Case('vector_identical', BASE, BASE, False),
    Case('added_line', BASE, LINE, True),
    Case('removed_line', LINE, BASE, True),
    Case('text_change', BASE, 'vector_text.pdf', True, True),
    Case('page_shift_2pt', BASE, 'vector_shift_2pt.pdf', False),
    Case('page_scale_1pct', BASE, 'vector_scale.pdf', False),
    Case('page_rotation_0_5deg', BASE, 'vector_rotation.pdf', False),
    Case('different_page_size', BASE, 'vector_wider_page.pdf', True),
    Case('scan_identical', SCAN, SCAN, False),
    Case('vector_vs_scan', BASE, SCAN, False),
)


def _show_transformed(source: Path, destination: Path, *, target=None, page_size=None, rotate=0):
    width, height = PAGE_SIZE.width, PAGE_SIZE.height
    size = PAGE_SIZE if page_size is None else page_size
    if target is None:
        target = size
    transform = Transformation().scale(target.width / width, target.height / height)
    if rotate:
        cx, cy = target.width / 2, target.height / 2
        transform = transform.translate(-cx, -cy).rotate(rotate).translate(cx, cy)
    transform = transform.translate(target.x0, size.height - target.y1)
    writer = PdfWriter()
    page = writer.add_blank_page(width=size.width, height=size.height)
    page.merge_transformed_page(PdfReader(source).pages[0], transform)
    writer.write(destination)


def _vector(path, *, line=False, label='SHEET 04 / REV A'):
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=300)
        page.draw_rect(fitz.Rect(34, 30, 365, 270), width=0.8)
        for x in (65, 123, 204, 342):
            page.draw_line((x, 58), (x, 224), width=1.1)
        for y in (58, 112, 224):
            page.draw_line((65, y), (342, y), width=1.1)
        page.draw_circle((155, 159), 17, width=0.9)
        page.draw_polyline([(230, 82), (282, 100), (316, 74)], width=0.8)
        page.insert_text((230, 253), label, fontsize=11)
        if line:
            x0, y0, x1, y1 = ADDED_LINE
            page.draw_line((x0, PAGE_SIZE.height - y0), (x1, PAGE_SIZE.height - y1), width=0.65)
        doc.save(path)


def generate_dataset(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    base = root / BASE
    _vector(base)
    _vector(root / LINE, line=True)
    _vector(root / 'vector_text.pdf', label='SHEET 04 / REV B')
    _show_transformed(base, root / 'vector_shift_2pt.pdf', target=fitz.Rect(2, 2, 402, 302))
    _show_transformed(base, root / 'vector_scale.pdf', target=fitz.Rect(-2, -1.5, 402, 301.5))
    _show_transformed(base, root / 'vector_rotation.pdf', rotate=0.5)
    _show_transformed(base, root / 'vector_wider_page.pdf', target=PAGE_SIZE,
                      page_size=fitz.Rect(0, 0, 500, 300))
    with fitz.open(base) as doc:
        pix = doc[0].get_pixmap(matrix=fitz.Matrix(3, 3))
        png = BytesIO()
        with Image.frombytes('RGB', (pix.width, pix.height), pix.samples) as image:
            image.save(png, format='PNG')
    with fitz.open() as scan:
        scan.new_page(width=400, height=300).insert_image(PAGE_SIZE, stream=png.getvalue())
        scan.save(root / SCAN)
    return [asdict(case) for case in CASES]

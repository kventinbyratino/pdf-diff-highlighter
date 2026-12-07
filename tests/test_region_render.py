import fitz
import pytest
import numpy as np
from pypdf import PdfReader, PdfWriter

from pdf_compare import _crop_rect, _render_page, _render_region


@pytest.mark.parametrize('rotation', [0, 90, 180, 270])
def test_region_matches_full_render(tmp_path, rotation):
    original = tmp_path / 'original.pdf'
    with fitz.open() as pdf:
        p = pdf.new_page(width=220.21, height=179.18)
        for x in range(0, 220, 12):
            p.draw_line((x, 0), (219-x, 179), width=0.25)
        p.insert_text((40, 100), 'Sheet 01', fontsize=13)
        pdf.save(original)
    rotated = tmp_path / 'rotated.pdf'
    writer = PdfWriter()
    writer.add_page(PdfReader(original).pages[0]).rotate(rotation)
    writer.write(rotated)
    with fitz.open(rotated) as pdf:
        page = pdf[0]
        with _render_page(page) as full:
            for x, y, w, h in ((0, 0, 90, 90), (13, 28, 453, 276),
                               (full.width-49, full.height-40, 200, 300),
                               (full.width+2, full.height+2, 20, 20)):
                rect = dict(x=x, y=y, width=w, height=h)
                with _crop_rect(full, rect) as expected, _render_region(page, rect) as actual:
                    assert actual.size == expected.size
                    delta = np.abs(np.asarray(actual, dtype=np.int16) - np.asarray(expected, dtype=np.int16))
                    # PDFium rounds antialiasing slightly differently at crop boundaries.
                    assert delta.max() <= 5


def test_region_detects_only_changes_inside_selection(tmp_path):
    from pdf_compare import compare_pdf_area

    left, right = tmp_path / 'left.pdf', tmp_path / 'right.pdf'
    for path in (left, right):
        with fitz.open() as pdf:
            page = pdf.new_page(width=200, height=200)
            page.draw_line((10, 10), (40, 10), width=0.5)
            if path == right:
                page.draw_line((50, 100), (100, 100), width=0.6)
            pdf.save(path)

    def compare(y):
        rect = dict(x=120, y=y, width=220, height=100)
        images = {}

        def capture(_number, kind, image):
            images[kind] = np.asarray(image).copy()
            return 'test-only'

        result = compare_pdf_area(str(left), str(right), rect, rect, artifact_writer=capture)
        rgb = images['diff'].astype(np.int16)
        return result['pages'][0].image_changed, rgb[:, :, 0] - rgb[:, :, 1] > 20

    changed, mask = compare(250)
    assert changed and mask[44:56, 44:172].any(axis=0).all()
    assert not mask[:30].any()
    changed, mask = compare(50)
    assert not changed and not mask.any()

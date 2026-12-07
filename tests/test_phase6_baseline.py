from __future__ import annotations

import fitz

from pdf_compare import compare_pdfs
from quality.phase6_dataset import CASES, generate_dataset

EXPECTED_CASES = {
    'vector_identical',
    'added_line',
    'removed_line',
    'text_change',
    'page_shift_2pt',
    'page_scale_1pct',
    'page_rotation_0_5deg',
    'different_page_size',
    'scan_identical',
    'vector_vs_scan',
}


def discard_artifact(_page_number, _kind, _image):
    return 'test-only'


def test_phase6_dataset_is_complete_and_valid(tmp_path):
    manifest = generate_dataset(tmp_path / 'fixtures')

    assert {case['name'] for case in manifest} == EXPECTED_CASES
    assert {case.name for case in CASES} == EXPECTED_CASES
    for case in CASES:
        for filename in (case.left, case.right):
            with fitz.open(tmp_path / 'fixtures' / filename) as document:
                assert document.page_count == 1


def test_phase6_stable_detection_invariants(tmp_path):
    root = tmp_path / 'fixtures'
    generate_dataset(root)
    expected = {
        'vector_identical': (False, False),
        'added_line': (True, False),
        'removed_line': (True, False),
        'text_change': (True, True),
        'different_page_size': (True, False),
        'scan_identical': (False, False),
    }

    by_name = {case.name: case for case in CASES}
    for name, outcome in expected.items():
        case = by_name[name]
        result = compare_pdfs(
            str(root / case.left),
            str(root / case.right),
            precision=50,
            artifact_writer=discard_artifact,
        )
        page = result['pages'][0]
        assert (page.image_changed, page.text_changed) == outcome


def test_synthetic_alignment_matrix(tmp_path):
    root = tmp_path / 'matrix'
    generate_dataset(root)
    for precision in (1, 50, 100):
        for case in CASES:
            page = compare_pdfs(
                str(root / case.left), str(root / case.right),
                precision=precision, align_pages=True,
                artifact_writer=discard_artifact,
            )['pages'][0]
            assert (page.image_changed, page.text_changed) == (
                case.expected_image_changed, case.expected_text_changed,
            ), (case.name, precision, page.note)

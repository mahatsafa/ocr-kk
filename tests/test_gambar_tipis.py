"""Gambar terlalu tipis (potongan PDF) tidak boleh membuat RapidOCR galat; hasilnya bukanKK."""
import io

from PIL import Image

from ocr_kk.baca import baca_file


def _jpg(w, h):
    b = io.BytesIO()
    Image.new('RGB', (w, h), 'white').save(b, 'JPEG')
    return b.getvalue()


def test_gambar_tipis_bukan_kk_tanpa_galat():
    r = baca_file(_jpg(2400, 20))  # sebelumnya ResizeImgError
    assert r['bukanKK'] is True
    assert r['hasil']['anggota'] == []
    assert 'tipis' in r['sumber']


"""Pemilihan model rec latihan sendiri: dipakai hanya bila ada dan sha256 persis; selain itu model bawaan."""
import hashlib

from ocr_kk.mesin import pilih_model_rec


def test_tidak_ada_berkas_pakai_bawaan(tmp_path):
    assert pilih_model_rec(str(tmp_path / 'tidak-ada.onnx'), '0' * 64) is None


def test_sha_beda_pakai_bawaan(tmp_path):
    f = tmp_path / 'm.onnx'
    f.write_bytes(b'isi model')
    assert pilih_model_rec(str(f), '0' * 64) is None


def test_sha_cocok_dipakai(tmp_path):
    f = tmp_path / 'm.onnx'
    f.write_bytes(b'isi model')
    assert pilih_model_rec(str(f), hashlib.sha256(b'isi model').hexdigest()) == str(f)


def test_berkas_terpasang_cocok_dengan_sha_tertulis():
    """Bila berkas model ada di mesin ini, sidik jarinya harus sama dengan yang tertulis di kode."""
    import os

    from ocr_kk.mesin import MODEL_REC_SISIR
    if os.path.exists(MODEL_REC_SISIR):
        assert pilih_model_rec() == MODEL_REC_SISIR

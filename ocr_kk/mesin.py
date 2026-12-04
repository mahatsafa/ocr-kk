"""Pembungkus RapidOCR (PP-OCR dalam ONNX, cukup CPU). Model dimuat sekali per proses."""
import json
import os

import numpy as np

# Pengaturan model, bisa ditimpa lewat env OCR_PARAMS (JSON) untuk uji banding.
PARAMS = {'Global.log_level': 'error', 'Rec.model_type': 'small'}

# Pengenal teks hasil latih ulang pada KK Sisir (kamus ASCII, 2026-12-04). Berkas bobot TIDAK ada di git
# (dilatih dari data warga, bisa menghafal): disalin ke server lewat rsync. Dipakai hanya bila sha256 persis
# sama; berkas tidak ada atau sha beda = model bawaan RapidOCR (gagal tertutup) dengan peringatan di stderr.
MODEL_REC_SISIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               'model', 'rec-sisir-20261204.onnx')
MODEL_REC_SISIR_SHA256 = '85360442728cefe209840c1e1a352b4b2aec59b51f17036121e597eeb6211ed6'


def pilih_model_rec(path: str = MODEL_REC_SISIR, sha256: str = MODEL_REC_SISIR_SHA256) -> str | None:
    """Path model rec latihan sendiri bila ada dan sidik jarinya cocok; selain itu None (pakai bawaan)."""
    import hashlib
    import sys

    if not os.path.exists(path):
        print(f'ocr-kk: model rec Sisir tidak ada ({os.path.basename(path)}), memakai model bawaan', file=sys.stderr)
        return None
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for blok in iter(lambda: f.read(1 << 20), b''):
            h.update(blok)
    if h.hexdigest() != sha256:
        print(f'ocr-kk: sha256 model rec Sisir TIDAK cocok, memakai model bawaan', file=sys.stderr)
        return None
    return path

_mesin = None


def mesin():
    global _mesin
    if _mesin is None:
        from rapidocr import RapidOCR

        from rapidocr.utils.typings import ModelType, OCRVersion, LangRec

        awal = dict(PARAMS)
        model_rec = pilih_model_rec()
        if model_rec:
            awal['Rec.model_path'] = model_rec
        p = {**awal, **json.loads(os.environ.get('OCR_PARAMS', '{}'))}
        ubah = {'Rec.model_type': ModelType, 'Det.model_type': ModelType, 'Rec.ocr_version': OCRVersion,
                'Det.ocr_version': OCRVersion, 'Rec.lang_type': LangRec}
        p = {k: (ubah[k](v) if k in ubah else v) for k, v in p.items()}
        _mesin = RapidOCR(params=p)
    return _mesin


UNCLIP = 1.6  # lebar kotak deteksi bawaan RapidOCR
UNCLIP_LEBAR = 2.0  # kotak lebih lebar: angka tanggal di tepi kotak tidak terpotong, tetapi kolom nama bisa tergabung


def baca_kotak(img: np.ndarray, lebar: bool = False, cls: bool = True) -> list[dict]:
    """Daftar kotak teks: {'p': [[x,y]*4], 't': teks, 's': skor}. cls=False: tanpa pengklasifikasi arah baris
    (untuk gambar yang sudah tegak; cls kadang membalik baris No. KK berkotak-kotak sehingga tak terbaca)."""
    unclip = UNCLIP_LEBAR if lebar else float(json.loads(os.environ.get('OCR_PARAMS', '{}')).get('Det.unclip_ratio', UNCLIP))
    r = mesin()(img, unclip_ratio=unclip, use_cls=cls)
    if r.boxes is None:
        return []
    return [
        {'p': [[float(x), float(y)] for x, y in b], 't': str(t), 's': float(s)}
        for b, t, s in zip(r.boxes, r.txts, r.scores)
    ]

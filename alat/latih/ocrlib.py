"""Alat bersama: pangkas kamus model rec ke ASCII, konversi ONNX<->torch, pra-proses sama dengan RapidOCR."""
import glob
import math
import os

import cv2
import numpy as np
import onnx
import onnxruntime as ort
from onnx import numpy_helper

MODEL_ASAL = glob.glob(os.path.expanduser(
    '~/ocr-kk/.venv/lib/python*/site-packages/rapidocr/models/PP-OCRv6_rec_small.onnx'))[0]
TINGGI = 48


def kamus_asal(path=MODEL_ASAL):
    s = ort.InferenceSession(path, providers=['CPUExecutionProvider'])
    return s.get_modelmeta().custom_metadata_map['character'].split('\n')


def betulkan_pad(m):
    """onnx2torch tidak mendukung auto_pad SAME_UPPER; kernel 2x2 stride 1 setara pads [0,0,1,1]."""
    for n in m.graph.node:
        if n.op_type in ('Conv', 'MaxPool'):
            for a in list(n.attribute):
                if a.name == 'auto_pad' and a.s == b'SAME_UPPER':
                    n.attribute.remove(a)
                    n.attribute.append(onnx.helper.make_attribute('pads', [0, 0, 1, 1]))
    return m


def pangkas_ascii(path=MODEL_ASAL):
    """Model dengan keluaran hanya: blank + ASCII cetak + spasi. Kembalikan (model onnx, daftar karakter)."""
    chars = kamus_asal(path)
    simpan = [(i, c) for i, c in enumerate(chars) if len(c) == 1 and 33 <= ord(c) <= 126]
    idx = [0] + [i + 1 for i, _ in simpan] + [len(chars) + 1]   # blank, karakter, spasi (kelas terakhir)
    daftar = [c for _, c in simpan]
    m = betulkan_pad(onnx.load(path))
    for init in m.graph.initializer:
        if init.name == 'linear_8.w_0':
            w = numpy_helper.to_array(init)[:, idx]
            init.CopyFrom(numpy_helper.from_array(w.astype('float32'), init.name))
        elif init.name == 'linear_8.b_0':
            b = numpy_helper.to_array(init)[idx]
            init.CopyFrom(numpy_helper.from_array(b.astype('float32'), init.name))
    for o in m.graph.output:
        o.type.tensor_type.shape.dim[-1].dim_value = len(idx)
    for vi in list(m.graph.value_info):
        if len(vi.type.tensor_type.shape.dim) and vi.type.tensor_type.shape.dim[-1].dim_value == 18710:
            vi.type.tensor_type.shape.dim[-1].dim_value = len(idx)
    return m, daftar


def tulis_metadata(m, daftar):
    del m.metadata_props[:]
    p = m.metadata_props.add()
    p.key, p.value = 'character', '\n'.join(daftar)
    return m


def praproses(img_rgb_layout, lebar_maks_rasio):
    """Sama dengan RapidOCR.resize_norm_img. Masukan: array seperti yang diterima RapidOCR dari ocr-kk."""
    h, w = img_rgb_layout.shape[:2]
    lebar = int(TINGGI * lebar_maks_rasio)
    rw = lebar if math.ceil(TINGGI * w / h) > lebar else int(math.ceil(TINGGI * w / h))
    r = cv2.resize(img_rgb_layout, (rw, TINGGI)).astype('float32').transpose((2, 0, 1)) / 255
    r = (r - 0.5) / 0.5
    out = np.zeros((3, TINGGI, lebar), dtype='float32')
    out[:, :, :rw] = r
    return out


def dekode(prob, daftar):
    """CTC greedy seperti RapidOCR: kelas 0 blank, 1..N karakter, N+1 spasi. prob: (T, C)."""
    arah = prob.argmax(-1)
    teks, sebelum = [], -1
    for k in arah:
        if k != sebelum and k != 0:
            teks.append(' ' if k == len(daftar) + 1 else daftar[k - 1])
        sebelum = k
    return ''.join(teks)

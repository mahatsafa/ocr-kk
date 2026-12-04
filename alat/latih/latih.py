"""Fine-tune pengenal teks (CTC) dari model PP-OCRv6 rec small yang kamusnya dipangkas ke ASCII.
Pakai: .venv/bin/python latih.py --epoch 30 --keluar hasil1
Hanya angka yang dicetak; potongan gambar dan label tetap di ~/data-kk/ocr-latih (privat)."""
import argparse
import io
import json
import math
import os
import random
import time
from pathlib import Path

import cv2
import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn as nn
import torch.nn.functional as F
from onnx2torch import convert

import ocrlib

DATA = Path.home() / 'data-kk/ocr-latih'
KAMUS = ('agama', 'pendidikan', 'kawin', 'pekerjaan')
MAKS_LEBAR_RASIO = 20.0   # batas atas lebar/tinggi potongan (yang lebih panjang dibuang)


def baca_label():
    daftar = ocrlib.pangkas_ascii()[1]
    kelas = {c: i + 1 for i, c in enumerate(daftar)}
    kelas[' '] = len(daftar) + 1
    data = {'latih': [], 'val': []}
    baris_semua = [b.rstrip('\n').split('\t') for b in open(DATA / 'label.tsv', encoding='utf-8')]
    # katalog nilai berkamus (muncul >= 10x sebagai label): teks OCR yang persis nilai LAIN = salah pasang, dibuang
    katalog = {}
    for r in baris_semua:
        if r[3] in KAMUS:
            katalog.setdefault(r[3], {}).setdefault(r[1], 0)
            katalog[r[3]][r[1]] += 1
    katalog = {k: {v for v, n in d.items() if n >= 10} for k, d in katalog.items()}
    buang = 0
    for nama, v, t, jenis, st, bagian in baris_semua:
        if not v or any(c not in kelas for c in v):
            continue
        if jenis in KAMUS and st == 'salah' and (t.upper() in katalog[jenis] or 'BLM' in t.upper()):
            buang += 1
            continue
        data[bagian].append({'f': DATA / 'img' / nama, 'y': [kelas[c] for c in v], 'v': v, 'jenis': jenis, 'st': st})
    print('dibuang salah-pasang/singkatan', buang, flush=True)
    return daftar, data


def muat_gambar(p):
    im = cv2.imread(str(p))
    if im is None:
        return None
    return cv2.cvtColor(im, cv2.COLOR_BGR2RGB)   # susunan kanal yang sama dengan masukan RapidOCR dari ocr-kk


def augmentasi(im, rng):
    h, w = im.shape[:2]
    # skala lebar acak
    s = rng.uniform(0.85, 1.15)
    im = cv2.resize(im, (max(8, int(w * s)), h))
    # rotasi kecil
    if rng.random() < 0.4:
        a = rng.uniform(-1.5, 1.5)
        M = cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), a, 1.0)
        im = cv2.warpAffine(im, M, (im.shape[1], im.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    # buram / derau
    if rng.random() < 0.3:
        k = rng.choice([3, 5])
        im = cv2.GaussianBlur(im, (k, k), 0)
    f = im.astype('float32')
    f = f * rng.uniform(0.75, 1.25) + rng.uniform(-25, 25)
    if rng.random() < 0.3:
        f = f + np.random.RandomState(rng.randrange(1 << 30)).normal(0, rng.uniform(2, 8), f.shape)
    im = np.clip(f, 0, 255).astype('uint8')
    if rng.random() < 0.3:
        ok, enc = cv2.imencode('.jpg', im, [cv2.IMWRITE_JPEG_QUALITY, rng.randint(35, 85)])
        im = cv2.imdecode(enc, cv2.IMREAD_COLOR)
    return im


def susun_batch(contoh, rng, aug):
    ims = []
    for c in contoh:
        im = muat_gambar(c['f'])
        ims.append(augmentasi(im, rng) if aug else im)
    rasio = max(320 / 48, max(i.shape[1] / i.shape[0] for i in ims))
    x = np.stack([ocrlib.praproses(i, rasio) for i in ims])
    return torch.from_numpy(x)


def batch_iter(daftar, ukuran, rng):
    """Kelompokkan menurut lebar supaya pelapis (padding) sedikit; urutan batch diacak."""
    idx = list(range(len(daftar)))
    rng.shuffle(idx)
    batch = []
    for i in range(0, len(idx), ukuran * 20):
        blok = sorted(idx[i:i + ukuran * 20], key=lambda j: daftar[j]['rasio'])
        batch += [blok[k:k + ukuran] for k in range(0, len(blok), ukuran)]
    rng.shuffle(batch)
    return batch


def jarak(a, b):
    p = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        q = [i]
        for j, cb in enumerate(b, 1):
            q.append(min(p[j] + 1, q[j - 1] + 1, p[j - 1] + (ca != cb)))
        p = q
    return p[-1]


@torch.no_grad()
def nilai(model, daftar, contoh, ukuran=32):
    model.eval()
    rng = random.Random(0)
    hasil = {}
    idx = sorted(range(len(contoh)), key=lambda j: contoh[j]['rasio'])
    for i in range(0, len(idx), ukuran):
        bat = [contoh[j] for j in idx[i:i + ukuran]]
        prob = model(susun_batch(bat, rng, False)).numpy()
        for c, p in zip(bat, prob):
            tebak = ocrlib.dekode(p, daftar)
            k = (c['jenis'] if c['jenis'] in ('nik', 'nokk', 'penjaga') else 'teks', c['st'])
            r = hasil.setdefault(k, [0, 0, 0, 0])
            r[0] += 1
            r[1] += tebak == c['v']
            r[2] += jarak(tebak, c['v'])
            r[3] += len(c['v'])
    return {f'{k[0]}/{k[1]}': {'n': r[0], 'persis': round(r[1] / r[0], 4), 'cer': round(r[2] / max(1, r[3]), 4)}
            for k, r in sorted(hasil.items())}


def cer_total(h):
    n = sum(v['n'] for v in h.values())
    return sum(v['cer'] * v['n'] for v in h.values()) / max(1, n)


def ekspor(model, daftar, path):
    model.eval()
    x = torch.randn(2, 3, 48, 320)
    torch.onnx.export(model, x, str(path), input_names=['x'], output_names=['fetch_name_0'],
                      dynamic_axes={'x': {0: 'N', 3: 'W'}, 'fetch_name_0': {0: 'N', 1: 'T'}},
                      opset_version=17, dynamo=False)
    m = onnx.load(str(path))
    ocrlib.tulis_metadata(m, daftar)
    onnx.save(m, str(path))
    # bukti: hasil onnxruntime = hasil torch
    for w in (320, 480):
        x = torch.randn(3, 3, 48, w)
        with torch.no_grad():
            a = model(x).numpy()
        b = ort.InferenceSession(str(path), providers=['CPUExecutionProvider']).run(None, {'x': x.numpy()})[0]
        print('ekspor lebar', w, 'selisih maks', float(np.abs(a - b).max()), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--langkah', type=int, default=500)
    ap.add_argument('--ulang-digit', type=int, default=0, help='salinan tambahan sampel NIK/No. KK')
    ap.add_argument('--eval-tiap', type=int, default=100)
    ap.add_argument('--awal', default='', help='checkpoint .pt untuk dilanjutkan')
    ap.add_argument('--batch', type=int, default=32)
    ap.add_argument('--lr', type=float, default=1e-4)
    ap.add_argument('--keluar', default='hasil1')
    ap.add_argument('--batas-menit', type=float, default=0, help='berhenti bila lewat (0 = tanpa batas)')
    ap.add_argument('--thread', type=int, default=11)
    ap.add_argument('--hanya-awal', action='store_true', help='ukur + ekspor model pangkas tanpa melatih')
    a = ap.parse_args()
    torch.set_num_threads(a.thread)
    keluar = Path(a.keluar)
    keluar.mkdir(exist_ok=True)
    daftar, data = baca_label()
    for bag in data.values():
        for c in bag:
            im = cv2.imread(str(c['f']), cv2.IMREAD_UNCHANGED)
            c['rasio'] = im.shape[1] / im.shape[0]
    data['latih'] = [c for c in data['latih'] if c['rasio'] <= MAKS_LEBAR_RASIO and len(c['y']) * 2 + 2 <= c['rasio'] * 6]
    if a.ulang_digit:
        angka = [c for c in data['latih'] if c['jenis'] in ('nik', 'nokk')]
        data['latih'] += angka * a.ulang_digit   # salinan diaugmentasi berbeda tiap putaran
    print('latih', len(data['latih']), 'val', len(data['val']), 'kelas', len(daftar) + 2, flush=True)
    m, _ = ocrlib.pangkas_ascii()
    model = convert(m)
    for mod in model.modules():
        if isinstance(mod, nn.BatchNorm2d):
            mod.eval()
    awal = nilai(model, daftar, data['val'])
    print('val awal (pangkas, belum dilatih)', json.dumps(awal), flush=True)
    ekspor(model, daftar, keluar / 'awal-ascii.onnx')
    if a.hanya_awal:
        return
    if a.awal:
        model.load_state_dict(torch.load(a.awal))
        print('lanjut dari', a.awal, flush=True)
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / 20) * 0.5 * (1 + math.cos(math.pi * min(1.0, s / a.langkah))))
    rng = random.Random(2)
    mulai, langkah, rugi_total, n_rugi = time.time(), 0, 0.0, 0
    while langkah < a.langkah:
        model.train()
        for mod in model.modules():
            if isinstance(mod, nn.BatchNorm2d):
                mod.eval()
        for bat_idx in batch_iter(data['latih'], a.batch, rng):
            bat = [data['latih'][j] for j in bat_idx]
            x = susun_batch(bat, rng, True)
            out = model(x)                                   # (N, T, C) sudah softmax
            lp = torch.log(out.clamp_min(1e-8)).permute(1, 0, 2)
            T = lp.shape[0]
            tgt = torch.tensor([k for c in bat for k in c['y']], dtype=torch.long)
            tl = torch.tensor([len(c['y']) for c in bat], dtype=torch.long)
            il = torch.full((len(bat),), T, dtype=torch.long)
            rugi = F.ctc_loss(lp, tgt, il, tl, blank=0, reduction='mean', zero_infinity=True)
            opt.zero_grad()
            rugi.backward()
            torch.nn.utils.clip_grad_norm_(params, 5.0)
            opt.step()
            sched.step()
            langkah += 1
            rugi_total += float(rugi)
            n_rugi += 1
            if langkah % a.eval_tiap == 0 or langkah >= a.langkah:
                h = nilai(model, daftar, data['val'])
                print(f'langkah {langkah} rugi {rugi_total / n_rugi:.4f} cer_val {cer_total(h):.4f} '
                      f'menit {(time.time() - mulai) / 60:.1f}', json.dumps(h), flush=True)
                rugi_total, n_rugi = 0.0, 0
                torch.save(model.state_dict(), keluar / f'langkah{langkah}.pt')
                ekspor(model, daftar, keluar / f'langkah{langkah}.onnx')
                model.train()
                for mod in model.modules():
                    if isinstance(mod, nn.BatchNorm2d):
                        mod.eval()
            if langkah >= a.langkah or (a.batas_menit and (time.time() - mulai) / 60 > a.batas_menit):
                break
        if a.batas_menit and (time.time() - mulai) / 60 > a.batas_menit:
            print('batas waktu tercapai', flush=True)
            break


if __name__ == '__main__':
    main()

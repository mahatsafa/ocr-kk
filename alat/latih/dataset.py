"""Bangun potongan baris teks + label untuk melatih ulang pengenal teks.

Label = nilai di database yang SUDAH diperiksa (bukan hasil OCR). Teks OCR tiap kotak hanya dipakai
untuk mencari kotak mana yang berisi nilai itu (kemiripan >= ambang); yang meragukan dibuang.
100 KK berkunci (set uji) dan semua KK yang sama dikeluarkan sepenuhnya.
Pakai: PYTHONPATH=~/ocr-kk ~/ocr-kk/.venv/bin/python dataset.py   (data pribadi hanya ke ~/data-kk/ocr-latih)"""
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from multiprocessing import Pool
from pathlib import Path

import cv2
import numpy as np

from ocr_kk.gambar import muat
from ocr_kk.tata import putar_gambar

H = Path.home()
UJI = H / 'data-kk/ocr-kk-uji'
SUMBER = H / 'data-kk/Sisir_KK'
KELUAR = H / 'data-kk/ocr-latih'
FOLDER = ['sisir', 'rw01', 'm40', 'xt3', 'tegak', 'tegak3600', 'gagal-urai-2026-49', 's30-medium']
MAKS_TOTAL = 60000          # batas atas jumlah potongan
PROB_PERSIS = 0.35          # potongan yang sudah terbaca benar hanya diambil sebagian
AMBANG = 0.72
MAKS_PER_TEKS = 25         # salinan maksimum per teks penjaga
MAKS_PENJAGA = 6000         # batas atas sampel penjaga
MAKS_PANJANG = 60           # panjang label maksimum (karakter)
KOLOM = [('nama', 1), ('tempat', 2), ('tgl', 3), ('agama', 4), ('pendidikan', 5), ('pekerjaan', 6),
         ('kawin', 7), ('ayah', 8), ('ibu', 9)]


G = {}


def alnum(s):
    return re.sub(r'[^A-Z0-9]', '', s.upper())


def muat_db():
    nik, kk = {}, defaultdict(list)
    for baris in open(KELUAR / 'db.tsv', encoding='utf-8'):
        f = baris.rstrip('\n').split('\t')
        if len(f) != 12 or not re.fullmatch(r'\d{16}', f[0]):
            continue
        r = {'nik': f[0], 'f': f[1:10], 'nokk': f[10], 'kk': f[11]}
        nik[f[0]] = r
        kk[f[11]].append(r)
    return nik, kk


def ham(a, b):
    return sum(x != y for x, y in zip(a, b)) if len(a) == len(b) else 99


def potong(img, p):
    """Potong poligon kotak jadi gambar baris (cara PaddleOCR; vertikal diputar)."""
    p = np.asarray(p, dtype='float32')
    w = int(max(np.linalg.norm(p[0] - p[1]), np.linalg.norm(p[2] - p[3])))
    h = int(max(np.linalg.norm(p[0] - p[3]), np.linalg.norm(p[1] - p[2])))
    if w < 4 or h < 4:
        return None
    dst = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    out = cv2.warpPerspective(img, cv2.getPerspectiveTransform(p, dst), (w, h),
                              borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)
    if h / w >= 1.5:
        out = np.rot90(out)
    return out


def kerja(arg):
    kode, json_path, ambil_acak = arg
    nik_db, kk_db, dilarang_kk = G['nik'], G['kk'], G['dilarang']
    d = json.load(open(json_path))
    berkas = SUMBER / d['file']
    if not berkas.exists():
        return kode, [], 'tanpa_file'
    try:
        halaman = muat(berkas.read_bytes())
    except Exception:
        return kode, [], 'gagal_muat'
    hasil, status = [], 'ok'
    for i, hal in enumerate(d['halaman']):
        if i >= len(halaman):
            break
        img = putar_gambar(halaman[i], hal['derajat'])
        if img.shape[1] != hal['w'] or img.shape[0] != hal['h']:
            status = 'ukuran_beda'
            continue
        kotak = hal['kotak']
        # jangkar: kotak berisi NIK database persis
        jangkar = Counter()
        for k in kotak:
            dg = re.sub(r'\D', '', k['t'])
            if len(dg) == 16 and dg in nik_db:
                jangkar[nik_db[dg]['kk']] += 1
        if not jangkar:
            status = 'tanpa_jangkar'
            continue
        kkid, n = jangkar.most_common(1)[0]
        anggota = kk_db[kkid]
        if kkid in dilarang_kk:
            return kode, [], 'heldout'
        if n < 2 and len(anggota) > 1:
            status = 'jangkar_lemah'
            continue
        # daftar kebenaran: (jenis, nilai)
        kebenaran = [('nokk', anggota[0]['nokk'])] if re.fullmatch(r'\d{16}', anggota[0]['nokk']) else []
        for a in anggota:
            kebenaran.append(('nik', a['nik']))
            for (nama, j) in KOLOM:
                v = a['f'][j - 1].strip().upper()
                if len(v) >= 3 and v != '\\N':
                    kebenaran.append((nama, v))
        # pasangan (skor, kotak, kebenaran)
        pas = []
        for ki, k in enumerate(kotak):
            t = k['t'].strip()
            if not t or len(t) > MAKS_PANJANG:
                continue
            at, dg = alnum(t), re.sub(r'\D', '', t)
            for kj, (jenis, v) in enumerate(kebenaran):
                if jenis in ('nokk', 'nik'):
                    if len(dg) == 16 and ham(dg, v) <= 3:
                        pas.append((1.0 - ham(dg, v) / 100, ki, kj))
                else:
                    av = alnum(v)
                    if not av or abs(len(at) - len(av)) > 3 or len(at) < 2:
                        continue
                    s = SequenceMatcher(None, at, av).ratio()
                    if s >= AMBANG:
                        pas.append((s, ki, kj))
        pas.sort(reverse=True)
        pakai_k, pakai_j, lulus = set(), set(), []
        for s, ki, kj in pas:
            if ki in pakai_k:
                continue
            jenis, v = kebenaran[kj]
            if jenis in ('nokk', 'nik') and kj in pakai_j:
                continue
            pakai_k.add(ki)
            pakai_j.add(kj)
            lulus.append((ki, jenis, v))
        for ki, k in enumerate(kotak):
            t = k['t'].strip()
            if (ki in pakai_k or k['s'] < 0.93 or not (2 <= len(t) <= MAKS_PANJANG)
                    or any(not (32 <= ord(ch) <= 126) for ch in t) or sum(ch.isdigit() for ch in t) >= 8):
                continue
            c = potong(img, k['p'])
            if c is None:
                continue
            nama = f'{kode}_{i}_{ki}.jpg'
            cv2.imwrite(str(KELUAR / 'img' / nama), cv2.cvtColor(np.ascontiguousarray(c), cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 95])
            hasil.append((nama, t, t, 'penjaga', 'penjaga', kode))
        for ki, jenis, v in lulus:
            t = kotak[ki]['t'].strip()
            persis = (t.upper() == v) if jenis not in ('nik', 'nokk') else (re.sub(r'\D', '', t) == v and t == v)
            if persis:
                # deterministik: ambil sebagian saja
                h = int(hashlib.sha1(f'{kode}{i}{ki}'.encode()).hexdigest()[:6], 16) / 0xFFFFFF
                if h > ambil_acak:
                    continue
            c = potong(img, kotak[ki]['p'])
            if c is None:
                continue
            nama = f'{kode}_{i}_{ki}.jpg'
            cv2.imwrite(str(KELUAR / 'img' / nama), cv2.cvtColor(np.ascontiguousarray(c), cv2.COLOR_RGB2BGR),
                        [cv2.IMWRITE_JPEG_QUALITY, 95])
            hasil.append((nama, v, t, jenis, 'persis' if persis else 'salah', kode))
    return kode, hasil, status


def main():
    (KELUAR / 'img').mkdir(parents=True, exist_ok=True)
    nik_db, kk_db = muat_db()
    kunci = json.load(open(UJI / 'kunci.json'))
    dilarang = {nik_db[n]['kk'] for n in kunci if n in nik_db}
    berkunci = {f[:10] for f in os.listdir(UJI / 'berkunci') if f.endswith('.json')}
    G.update(nik=nik_db, kk=kk_db, dilarang=dilarang)
    print('db anggota', len(nik_db), 'KK', len(kk_db), 'KK dilarang (uji)', len(dilarang), file=sys.stderr)
    tugas, lihat = [], set(berkunci)
    for fo in FOLDER:
        for f in sorted(os.listdir(UJI / fo)):
            if f.endswith('.json') and len(f) == 15 and f[:10] not in lihat:
                lihat.add(f[:10])
                tugas.append((f[:10], str(UJI / fo / f), PROB_PERSIS))
    print('file', len(tugas), file=sys.stderr)
    semua, stat = [], Counter()
    with Pool(10) as pool:
        for n, (kode, hasil, st) in enumerate(pool.imap_unordered(kerja, tugas, chunksize=4), 1):
            stat[st] += 1
            semua.extend(hasil)
            if n % 100 == 0:
                print(n, len(semua), dict(stat), file=sys.stderr, flush=True)
    print('status', dict(stat), 'potongan', len(semua), file=sys.stderr)
    # batas atas: buang kelebihan 'persis' dahulu, lalu acak deterministik
    penjaga = sorted((r for r in semua if r[3] == 'penjaga'), key=lambda r: hashlib.sha1(r[0].encode()).hexdigest())
    semua = [r for r in semua if r[3] != 'penjaga']
    per_teks, pj = Counter(), []
    for r in penjaga:                       # satu teks (mis. judul kolom) paling banyak MAKS_PER_TEKS salinan
        kunci_t = alnum(r[1]) or r[1]
        if per_teks[kunci_t] < MAKS_PER_TEKS:
            per_teks[kunci_t] += 1
            pj.append(r)
    penjaga = pj[:MAKS_PENJAGA]
    semua.sort(key=lambda r: (r[4] == 'persis', hashlib.sha1(r[0].encode()).hexdigest()))
    semua = semua[:MAKS_TOTAL] + penjaga
    with open(KELUAR / 'label.tsv', 'w', encoding='utf-8') as out:
        for nama, v, t, jenis, st, kode in semua:
            val = int(hashlib.sha1(kode.encode()).hexdigest()[:4], 16) % 20 == 0  # ~5% halaman jadi validasi
            out.write('\t'.join([nama, v, t, jenis, st, 'val' if val else 'latih']) + '\n')
    os.chmod(KELUAR / 'label.tsv', 0o600)
    c = Counter((r[3], r[4]) for r in semua)
    print('ringkasan', dict(c), file=sys.stderr)


if __name__ == '__main__':
    main()

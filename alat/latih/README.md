# Latih ulang pengenal teks (rec) ocr-kk

Alat ini melatih ulang model rec PP-OCRv6 small untuk blanko KK Sisir. Tidak ada data di folder ini.
Data dan potongan gambar privat ada di `~/data-kk/ocr-latih/` (jangan masuk git).

Urutan (terakhir dipakai 2026-12-04):
1. Ekspor kebenaran dari DB server ke `~/data-kk/ocr-latih/db.tsv` (nik, nama, tempat, tgl DD-MM-YYYY, agama,
   pendidikan, pekerjaan, status kawin, ayah, ibu, noKK, id KK). Kolom persis seperti yang dibaca `dataset.py`.
2. `PYTHONPATH=~/ocr-kk ~/ocr-kk/.venv/bin/python dataset.py` membuat `label.tsv` + `img/`. 100 KK berkunci
   dan KK yang sama dikeluarkan. Termasuk sampel "penjaga" (teks non-data dibaca yakin oleh model lama) supaya
   judul kolom tidak rusak (tanpa penjaga: 6 KK hilang total).
3. Venv terpisah dengan torch CPU + onnx2torch + onnx + onnxruntime + opencv. `latih.py` memangkas kamus ke ASCII,
   lalu fine-tune CTC; `--awal` untuk lanjut dari checkpoint, `--ulang-digit` memperbanyak sampel NIK/No. KK.
   Resep terakhir: 2 epoch -> 400 langkah dengan penjaga (lr 5e-5) -> 500 langkah dengan `--ulang-digit 2` (lr 3e-5).
   Satu langkah batch 32 sekitar 6-8 detik di 12 thread CPU.
4. Ukur WAJIB: baca ulang 100 KK berkunci dengan `OCR_PARAMS='{"Rec.model_path": "..."}'` + `alat/kumpul.py`,
   lalu `alat/banding.py`. Pasang hanya bila KK dikenali dan No. KK benar tidak turun dan tidak ada KK yang hilang.
5. Pasang: salin onnx ke `model/`, ubah nama + sha256 di `ocr_kk/mesin.py`, rsync `mesin.py` dan model ke server.
   Bobot tidak masuk git (dilatih dari data warga).

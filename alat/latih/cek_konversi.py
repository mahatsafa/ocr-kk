import glob, os, numpy as np, onnx, onnxruntime as ort, torch
from onnx2torch import convert
p = glob.glob(os.path.expanduser('~/ocr-kk/.venv/lib/python*/site-packages/rapidocr/models/PP-OCRv6_rec_small.onnx'))[0]
m = onnx.load(p)
for n in m.graph.node:
    if n.op_type in ('Conv', 'MaxPool'):
        for i, a in enumerate(list(n.attribute)):
            if a.name == 'auto_pad' and a.s == b'SAME_UPPER':
                n.attribute.remove(a)
                n.attribute.append(onnx.helper.make_attribute('pads', [0, 0, 1, 1]))  # k=2, stride 1: sisa di akhir
t = convert(m).eval()
x = np.random.rand(2, 3, 48, 320).astype('float32') * 2 - 1
a = ort.InferenceSession(p, providers=['CPUExecutionProvider']).run(None, {'x': x})[0]
with torch.no_grad():
    b = t(torch.from_numpy(x)).numpy()
print(a.shape, b.shape, float(np.abs(a - b).max()), a.sum(-1)[0, :2])
print(sum(q.numel() for q in t.parameters()) / 1e6, 'M param')
print([n for n, _ in t.named_modules()][-14:])
for n, q in list(t.named_parameters())[-4:]: print(n, tuple(q.shape))

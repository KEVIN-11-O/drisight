"""AI model: image quality check, DR grading with ONNX Runtime, and Grad-CAM in NumPy.

dr_features.onnx  = EfficientNet-B0 up to its last block (outputs feature maps A).
dr_head.npz       = weights of the head (1x1 conv -> batch norm -> SiLU -> pool -> linear).
Computing the head here lets us take the exact gradient for Grad-CAM without PyTorch.
"""
import threading

import cv2
import numpy as np
import onnxruntime as ort

from . import config

IMG_SIZE = 224
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
STORE_SIDE = 640        # stored retinal image size (longest side)
HEAT_SIDE = 320         # stored heatmap size (browser scales it up smoothly)

_lock = threading.Lock()
_m = {}


def load():
    """Load the model once (thread safe)."""
    if _m:
        return _m
    with _lock:
        if _m:
            return _m
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        sess = ort.InferenceSession(str(config.MODEL_DIR / 'dr_features.onnx'),
                                    sess_options=opts, providers=['CPUExecutionProvider'])
        h = np.load(config.MODEL_DIR / 'dr_head.npz')
        bn_scale = (h['gamma'] / np.sqrt(h['var'] + h['eps'])).astype(np.float64)
        _m.update(
            sess=sess,
            input=sess.get_inputs()[0].name,
            w_head=h['w_head'].astype(np.float64),
            b_head=h['b_head'].astype(np.float64),
            bn_scale=bn_scale,
            bn_shift=(h['beta'] - h['mean'] * bn_scale).astype(np.float64),
            w_cls=h['w_cls'].astype(np.float64),
            b_cls=h['b_cls'].astype(np.float64),
        )
    return _m


# ---------------------------------------------------------------- images
def decode(data: bytes):
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return img


def resize_max(bgr, side):
    h, w = bgr.shape[:2]
    s = side / max(h, w)
    if s >= 1:
        return bgr
    return cv2.resize(bgr, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)


def to_jpeg(bgr, quality=88):
    return cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def to_png(img):
    return cv2.imencode('.png', img)[1].tobytes()


def retina_mask(bgr):
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    m = (g > 15).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return m.astype(np.float32)


# ---------------------------------------------------------------- quality
def check_quality(bgr):
    """Return dict(ok, issues, sharpness, brightness, visible, score)."""
    g = cv2.cvtColor(cv2.resize(bgr, (512, 512)), cv2.COLOR_BGR2GRAY)
    visible = float((g > 20).mean())
    inside = g[g > 20]
    sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
    brightness = float(inside.mean()) if inside.size else 0.0
    h, w = bgr.shape[:2]
    issues = []
    if min(h, w) < 200:
        issues.append('image resolution is too low')
    if sharp < 15:
        issues.append('image is blurry')
    if brightness < 30:
        issues.append('image is too dark')
    if brightness > 215:
        issues.append('image is overexposed')
    if visible < 0.3:
        issues.append('retina is not clearly visible')
    # simple 0-100 score for display
    score = 100
    score -= max(0, 40 - sharp) * 1.2
    score -= max(0, 50 - brightness) * 1.0 + max(0, brightness - 190) * 1.0
    score -= max(0, 0.5 - visible) * 100
    score = int(max(0, min(100, score)))
    return {'ok': not issues, 'issues': issues, 'sharpness': round(sharp, 1),
            'brightness': round(brightness, 1), 'visible': round(visible * 100, 1),
            'score': score if not issues else min(score, 40)}


# ---------------------------------------------------------------- inference
def preprocess(bgr):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (IMG_SIZE, IMG_SIZE)).astype(np.float32) / 255.0
    return ((rgb - MEAN) / STD).transpose(2, 0, 1)[None].astype(np.float32)


def _head(A):
    m = load()
    C, h, w = A.shape
    Af = A.reshape(C, -1)
    zn = m['bn_scale'][:, None] * (m['w_head'] @ Af + m['b_head'][:, None]) + m['bn_shift'][:, None]
    sig = 1.0 / (1.0 + np.exp(-np.clip(zn, -60, 60)))
    pooled = (zn * sig).mean(axis=1)
    logits = m['w_cls'] @ pooled + m['b_cls']
    e = np.exp(logits - logits.max())
    return e / e.sum(), Af, zn, sig


def _features(bgr):
    m = load()
    return m['sess'].run(None, {m['input']: preprocess(bgr)})[0][0].astype(np.float64)  # (C,h,w)


def predict_probs(bgr):
    """Probabilities only (used for the stability re-test)."""
    return _head(_features(bgr))[0]


def predict(bgr):
    """Return (probabilities 0..1 for the 5 grades, Grad-CAM map 224x224 in 0..1)."""
    m = load()
    A = _features(bgr)
    C, h, w = A.shape
    n = h * w
    probs, Af, zn, sig = _head(A)
    c = int(probs.argmax())

    # gradient of the class score with respect to A (chain rule through the head)
    g = (m['w_cls'][c][:, None] / n) * (sig * (1 + zn * (1 - sig))) * m['bn_scale'][:, None]
    grad_A = m['w_head'].T @ g
    weights = grad_A.mean(axis=1)
    cam = np.maximum(weights @ Af, 0).reshape(h, w)
    cam = cam - cam.min()
    cam = cam / (cam.max() + 1e-7)
    cam = cv2.resize(cam.astype(np.float32), (IMG_SIZE, IMG_SIZE), interpolation=cv2.INTER_CUBIC)
    return probs, np.clip(cam, 0, 1)


def heatmap_rgba(bgr_small, cam):
    """Transparent PNG: JET colours, opacity follows the Grad-CAM value, nothing outside the retina."""
    h, w = bgr_small.shape[:2]
    s = HEAT_SIDE / max(h, w)
    hw, ww = max(1, round(h * s)), max(1, round(w * s))
    mask = cv2.resize(retina_mask(bgr_small), (ww, hw), interpolation=cv2.INTER_AREA)
    c = cv2.resize(cam, (ww, hw), interpolation=cv2.INTER_CUBIC).clip(0, 1) * mask
    color = cv2.applyColorMap(np.uint8(255 * c), cv2.COLORMAP_JET)
    alpha = np.clip((c - 0.15) / 0.85, 0, 1) ** 0.8
    rgba = np.dstack([color, np.uint8(255 * alpha)])
    return to_png(rgba)


def blend(orig_bytes, heat_bytes, opacity=0.75):
    """Composite the transparent heatmap over the retinal image (used for the PDF)."""
    base = decode(orig_bytes).astype(np.float32)
    heat = cv2.imdecode(np.frombuffer(heat_bytes, np.uint8), cv2.IMREAD_UNCHANGED)
    heat = cv2.resize(heat, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_CUBIC)
    if heat.ndim == 3 and heat.shape[2] == 4:
        a = (heat[:, :, 3:4].astype(np.float32) / 255) * opacity
        out = base * (1 - a) + heat[:, :, :3].astype(np.float32) * a
    else:
        out = heat.astype(np.float32)
    return to_jpeg(np.uint8(out.clip(0, 255)), 90)


def analyze(data: bytes):
    """Full pipeline on uploaded bytes. Returns dict or raises ValueError(message)."""
    bgr = decode(data)
    if bgr is None:
        raise ValueError('Could not read the image. Please upload a JPG or PNG retinal photo.')
    quality = check_quality(bgr)
    if not quality['ok']:
        return {'quality': quality}
    probs, cam = predict(bgr)
    small = resize_max(bgr, STORE_SIDE)
    return {
        'quality': quality,
        'probs': [round(float(p) * 100, 1) for p in probs],
        'orig_img': to_jpeg(small),
        'heat_img': heatmap_rgba(small, cam),
        'bgr': small,
        'cam': cam,
    }

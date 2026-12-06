"""Second opinions and explanations for a fundus image.

1. Stability re-test (test-time augmentation): the AI model is run on small variations of the
   same photo (mirrored, brighter, slightly rotated). A trustworthy result should not change.
2. Lesion analysis: classic image processing (no AI) finds small dark-red spots (possible
   microaneurysms / small haemorrhages) and bright yellow spots (possible hard exudates), and
   locates the optic disc and macula. A rule-based grade is estimated from the counts.
3. Explanation: turns the Grad-CAM map and the lesion findings into plain language and an
   annotated picture.

The lesion analysis is a simple, unvalidated heuristic meant as an independent cross-check.
"""
import cv2
import numpy as np

from . import clinical, model

WORK = 512   # working width for image processing


# ---------------------------------------------------------------- 1. stability re-test
def stability(bgr, main_probs_pct):
    h, w = bgr.shape[:2]
    rot = cv2.getRotationMatrix2D((w / 2, h / 2), 8, 1.0)
    variants = {
        'Mirrored': cv2.flip(bgr, 1),
        'Brighter (+12%)': cv2.convertScaleAbs(bgr, alpha=1.12, beta=0),
        'Darker (-12%)': cv2.convertScaleAbs(bgr, alpha=0.88, beta=0),
        'Rotated 8°': cv2.warpAffine(bgr, rot, (w, h), borderValue=(0, 0, 0)),
    }
    main_grade = int(np.argmax(main_probs_pct))
    rows = [{'variant': 'Original photo', 'grade': main_grade, 'confidence': round(float(max(main_probs_pct)), 1)}]
    all_probs = [np.array(main_probs_pct) / 100]
    for name, img in variants.items():
        p = model.predict_probs(img)
        all_probs.append(p)
        g = int(np.argmax(p))
        rows.append({'variant': name, 'grade': g, 'confidence': round(float(p[g]) * 100, 1)})
    P = np.array(all_probs)
    mean = P.mean(axis=0)
    agree = sum(1 for r in rows if r['grade'] == main_grade)
    referable_votes = sum(1 for r in rows if r['grade'] >= 2)
    spread = round(float(P[:, main_grade].std()) * 100, 1)
    return {
        'rows': rows,
        'agree': agree, 'total': len(rows),
        'referable_votes': referable_votes,
        'mean_probs': [round(float(x) * 100, 1) for x in mean],
        'spread': spread,
        'stable': agree == len(rows) and spread < 10,
    }


# ---------------------------------------------------------------- 2. lesion analysis
def _retina_mask(bgr):
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    m = (g > 18).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    return cv2.erode(m, np.ones((15, 15), np.uint8))


def _landmarks(img, mask):
    """Optic disc = brightest large blob; fovea = darkest area roughly 2.5 disc diameters away,
    towards the centre of the retina."""
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    if len(xs) < 100:
        return None
    cx, cy = xs.mean(), ys.mean()
    radius = max(xs.max() - xs.min(), ys.max() - ys.min()) / 2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    k = int(radius * 0.25) | 1
    disc_r = radius * 0.085
    ks = int(disc_r * 1.6) | 1
    kl = int(radius * 0.9) | 1
    # the disc is a compact bright spot; remove the slow brightness gradient of the photo first
    local = cv2.GaussianBlur(gray, (ks, ks), 0) - cv2.GaussianBlur(gray, (kl, kl), 0)
    inner = cv2.erode(mask, np.ones((9, 9), np.uint8)) > 0
    thr = np.percentile(local[inner], 98.5)
    blob = ((local >= thr) & inner).astype(np.uint8)
    kc = max(9, int(disc_r * 1.3))          # bridge the gaps left by vessels crossing the disc
    blob = cv2.morphologyEx(blob, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kc, kc)))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(blob, 8)
    if n > 1:
        best = max(range(1, n), key=lambda i: local[lab == i].sum())
        disc = (int(cent[best][0]), int(cent[best][1]))
        disc_r = max(disc_r, float(np.sqrt(stats[best][4] / np.pi)) * 1.15)
    else:
        local[~inner] = -1e9
        _, _, _, disc = cv2.minMaxLoc(local)
    # fovea: darkest point in a band at 2-3 disc diameters from the disc, on the side of the centre
    green = cv2.GaussianBlur(img[:, :, 1].astype(np.float32), (k, k), 0)
    yy, xx = np.mgrid[:h, :w]
    d = np.hypot(xx - disc[0], yy - disc[1])
    toward = ((xx - disc[0]) * (cx - disc[0]) + (yy - disc[1]) * (cy - disc[1])) > 0
    band = (d > 3.6 * disc_r) & (d < 6.4 * disc_r) & toward & (np.abs(yy - disc[1]) < 2.5 * disc_r) & (mask > 0)
    if band.sum() > 50:
        g2 = np.where(band, green, 1e9)
        fy, fx = np.unravel_index(np.argmin(g2), g2.shape)
    else:
        fx, fy = int(cx + (cx - disc[0]) * 0.1), int(cy)
    return {'center': (float(cx), float(cy)), 'radius': float(radius), 'disc': (int(disc[0]), int(disc[1])),
            'disc_r': float(disc_r), 'fovea': (int(fx), int(fy)), 'macula_r': float(disc_r * 2.2)}


def _components(binary, min_a, max_a, max_elong, exclude=None, max_overlap=0.25):
    n, lab, stats, cent = cv2.connectedComponentsWithStats(binary, 8)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if not (min_a <= area <= max_a):
            continue
        if exclude is not None:
            comp = lab[y:y + bh, x:x + bw] == i
            if (exclude[y:y + bh, x:x + bw][comp] > 0).mean() > max_overlap:
                continue
        elong = max(bw, bh) / max(1, min(bw, bh))
        fill = area / float(bw * bh)
        if elong > max_elong or fill < 0.35:
            continue
        out.append({'x': float(cent[i][0]), 'y': float(cent[i][1]), 'r': float(max(bw, bh) / 2 + 1.5), 'area': int(area)})
    return out


def lesions(bgr):
    """Return lesion findings in WORK-pixel coordinates plus the resized image."""
    s = WORK / bgr.shape[1]
    img = cv2.resize(bgr, (WORK, max(1, int(bgr.shape[0] * s))), interpolation=cv2.INTER_AREA)
    mask = _retina_mask(img)
    lm = _landmarks(img, mask)
    if lm is None:
        return {'ok': False}
    green = img[:, :, 1]
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(green)
    bg = cv2.medianBlur(clahe, 41).astype(np.int16)
    c16 = clahe.astype(np.int16)
    inside = mask > 0
    # dark lesions: darker than local background, small and roundish (vessels are long and thin)
    dark = ((bg - c16) > 22) & inside
    # remove vessels with a morphological opening along lines: vessels survive an opening with a long line
    dark_u8 = dark.astype(np.uint8)
    vessels = np.zeros_like(dark_u8)
    for ang in range(0, 180, 15):
        L = 15
        ker = np.zeros((L, L), np.uint8)
        c = L // 2
        dx, dy = np.cos(np.radians(ang)), np.sin(np.radians(ang))
        cv2.line(ker, (int(c - dx * c), int(c - dy * c)), (int(c + dx * c), int(c + dy * c)), 1, 1)
        vessels |= cv2.morphologyEx(dark_u8, cv2.MORPH_OPEN, ker)
    spots = dark_u8 & (1 - vessels)
    # pieces touching a vessel are usually vessel bends or crossings, not lesions
    near_vessel = cv2.dilate(vessels, np.ones((7, 7), np.uint8))
    spots = cv2.morphologyEx(spots, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    red = _components(spots, 4, 260, 2.4, exclude=near_vessel, max_overlap=0.2)
    # bright lesions: brighter than background, yellowish, away from the optic disc
    bright = ((c16 - bg) > 30) & inside
    b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
    yellow = (r > 120) & (g > 90) & (g - b > 25)
    bright_u8 = (bright & yellow).astype(np.uint8)
    yy, xx = np.mgrid[:img.shape[0], :img.shape[1]]
    near_disc = np.hypot(xx - lm['disc'][0], yy - lm['disc'][1]) < lm['disc_r'] * 1.8
    bright_u8[near_disc] = 0
    ex = _components(bright_u8, 4, 1500, 3.5)
    red = [p for p in red if np.hypot(p['x'] - lm['disc'][0], p['y'] - lm['disc'][1]) > lm['disc_r'] * 1.3]

    # quadrants relative to the fovea; "nasal" is the side of the optic disc
    nasal_left = lm['disc'][0] < lm['fovea'][0]

    def quad(p):
        vert = 'superior' if p['y'] < lm['fovea'][1] else 'inferior'
        horiz = 'nasal' if ((p['x'] < lm['fovea'][0]) == nasal_left) else 'temporal'
        return f'{vert}-{horiz}'

    quads = {q: {'red': 0, 'bright': 0} for q in ('superior-temporal', 'superior-nasal', 'inferior-temporal', 'inferior-nasal')}
    for p in red:
        quads[quad(p)]['red'] += 1
    for p in ex:
        quads[quad(p)]['bright'] += 1
    in_macula = lambda p: np.hypot(p['x'] - lm['fovea'][0], p['y'] - lm['fovea'][1]) < lm['macula_r']
    mac_red = sum(1 for p in red if in_macula(p))
    mac_bright = sum(1 for p in ex if in_macula(p))

    # rule-based grade (rough approximation of ETDRS / 4-2-1 rule)
    n_red, n_ex = len(red), len(ex)
    heavy_quads = sum(1 for q in quads.values() if q['red'] >= 8)
    if n_red == 0 and n_ex == 0:
        g_est, why = 0, 'No red or yellow spots found.'
    elif n_ex == 0 and n_red <= 5:
        g_est, why = 1, 'Only a few small red dots (typical of microaneurysms).'
    elif heavy_quads >= 4:
        g_est, why = 3, 'Many red spots in all four quadrants (similar to the "4-2-1 rule" for severe NPDR).'
    else:
        g_est, why = 2, 'More red spots and/or yellow deposits than mild disease.'
    return {'ok': True, 'img': img, 'landmarks': lm, 'red': red, 'bright': ex, 'quadrants': quads,
            'macula_red': mac_red, 'macula_bright': mac_bright, 'grade': g_est, 'why': why,
            'nasal_left': nasal_left}


def annotate(les):
    """Picture with circles around findings and labelled landmarks (JPEG bytes)."""
    img = les['img'].copy()
    lm = les['landmarks']
    over = img.copy()
    fx, fy = lm['fovea']
    cv2.line(over, (fx, 0), (fx, img.shape[0]), (255, 255, 255), 1, cv2.LINE_AA)
    cv2.line(over, (0, fy), (img.shape[1], fy), (255, 255, 255), 1, cv2.LINE_AA)
    img = cv2.addWeighted(over, 0.35, img, 0.65, 0)
    cv2.circle(img, lm['disc'], int(lm['disc_r'] * 1.4), (255, 255, 255), 2, cv2.LINE_AA)
    cv2.circle(img, (fx, fy), int(lm['macula_r']), (40, 190, 255), 2, cv2.LINE_AA)
    for p in les['red']:
        cv2.circle(img, (int(p['x']), int(p['y'])), int(max(5, p['r'] + 3)), (40, 40, 255), 2, cv2.LINE_AA)
    for p in les['bright']:
        cv2.circle(img, (int(p['x']), int(p['y'])), int(max(5, p['r'] + 3)), (0, 255, 255), 2, cv2.LINE_AA)

    def label(text, x, y):
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        x = int(min(max(4, x), img.shape[1] - tw - 6))
        y = int(min(max(th + 6, y), img.shape[0] - 6))
        cv2.rectangle(img, (x - 3, y - th - 4), (x + tw + 3, y + 4), (0, 0, 0), -1)
        cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    label('Optic disc', lm['disc'][0] - 30, lm['disc'][1] - lm['disc_r'] * 1.6)
    label('Macula (centre of vision)', fx - 80, fy + lm['macula_r'] + 16)
    return model.to_jpeg(img, 88)


# ---------------------------------------------------------------- 3. explanation
def _where(cam, les):
    """Describe where the Grad-CAM attention is, in everyday words."""
    lm = les['landmarks']
    h, w = les['img'].shape[:2]
    c = cv2.resize(cam, (w, h))
    thr = c >= max(0.6, float(c.max()) * 0.6)
    if thr.sum() == 0:
        return 'spread across the retina', None
    ys, xs = np.nonzero(thr)
    x, y = float(xs.mean()), float(ys.mean())
    d_fovea = np.hypot(x - lm['fovea'][0], y - lm['fovea'][1])
    d_disc = np.hypot(x - lm['disc'][0], y - lm['disc'][1])
    if d_fovea < lm['macula_r'] * 1.3:
        return 'around the centre of vision (the macula)', 'macula'
    if d_disc < lm['disc_r'] * 2.5:
        return 'around the optic disc (where the nerve and blood vessels enter the eye)', 'disc'
    vert = 'upper' if y < h / 2 else 'lower'
    horiz = 'left' if x < w / 2 else 'right'
    return f'in the {vert}-{horiz} part of the photo', 'other'


def explain(grade, cam, les, stab):
    pts = []
    if les.get('ok'):
        where, _ = _where(cam, les)
        pts.append(f'The AI paid most attention to the area {where}. Red and yellow colours on the heatmap mark '
                   'these areas; blue areas had little influence.')
        nr, nb = len(les['red']), len(les['bright'])
        if nr or nb:
            parts = []
            if nr:
                parts.append(f'{nr} small dark-red spot{"s" if nr != 1 else ""} (these can be tiny bulges in blood '
                             'vessels called microaneurysms, or small bleeds)')
            if nb:
                parts.append(f'{nb} bright yellow spot{"s" if nb != 1 else ""} (these can be fatty deposits that leak '
                             'from damaged vessels, called hard exudates)')
            pts.append('Image analysis found ' + ' and '.join(parts) + '. They are circled in the third picture.')
            m = les['macula_red'] + les['macula_bright']
            if m:
                pts.append(f'{m} of these spots {"is" if m == 1 else "are"} close to the centre of vision, where '
                           'damage affects eyesight the most.')
        else:
            pts.append('Image analysis did not find red spots or yellow deposits.')
    pts.append('What this grade means: ' + clinical.PLAIN[grade])
    if stab:
        if stab['stable']:
            pts.append(f'The result stayed the same when the photo was mirrored, brightened, darkened and rotated '
                       f'({stab["agree"]} of {stab["total"]} checks agree), so it is a stable result.')
        else:
            pts.append(f'The result changed in some re-checks ({stab["agree"]} of {stab["total"]} agree). Treat it '
                       'with caution and ask a doctor to review the photo.')
    return pts


HOW_TO_READ = [
    'Picture 1, the retinal photo: the back of the eye. The bright circle is the optic disc, where the nerve leaves the eye. '
    'The darker area in the middle is the macula, which gives sharp central vision.',
    'Picture 2, where the AI looked: a heatmap laid over the photo. Red and yellow show the areas that influenced the AI '
    'most; green and blue show areas that mattered little. It shows where the AI looked, not confirmed damage.',
    'Picture 3, what was found: circles drawn by image analysis. Red circles mark dark-red spots (possible '
    'microaneurysms or bleeds), yellow circles mark yellow deposits (possible exudates), the white circle marks the '
    'optic disc and the gold circle marks the macula.',
]


# ---------------------------------------------------------------- 4. compare methods
def compare(ai_grade, ai_conf, stab, les, risk_level):
    methods = [{'method': 'AI model (EfficientNet-B0 deep learning)', 'result': clinical.LABELS[ai_grade],
                'referable': ai_grade >= 2, 'detail': f'{ai_conf}% confidence'}]
    if stab:
        sg = int(np.argmax(stab['mean_probs']))
        methods.append({'method': 'AI stability re-test (5 versions of the photo)', 'result': clinical.LABELS[sg],
                        'referable': stab['referable_votes'] > stab['total'] / 2,
                        'detail': f'{stab["agree"]} of {stab["total"]} versions agree; spread ±{stab["spread"]}%'})
    if les.get('ok'):
        methods.append({'method': 'Lesion analysis (image processing, no AI)', 'result': clinical.LABELS[les['grade']],
                        'referable': les['grade'] >= 2,
                        'detail': f'{len(les["red"])} red spots, {len(les["bright"])} yellow spots. {les["why"]}'
                                  + (' Cannot detect new vessels (PDR).' if ai_grade == 4 else '')})
    votes = [m['referable'] for m in methods]
    n_ref = sum(votes)
    if n_ref in (0, len(votes)):
        agreement, level = f'All {len(votes)} methods agree the eye is {"referable" if n_ref else "not referable"}.', 'strong'
    else:
        agreement, level = (f'{n_ref} of {len(votes)} methods suggest referable disease. The methods disagree, so a '
                            'clinician should review this image.'), 'mixed'
    if risk_level:
        methods.append({'method': 'Risk-factor profile (patient history)', 'result': f'{risk_level} risk',
                        'referable': None, 'detail': 'Based on diabetes duration, HbA1c, blood pressure and treatment. '
                                                     'Describes future risk, not the current photo.'})
    return {'methods': methods, 'agreement': agreement, 'level': level}


def lesion_summary(les):
    if not les.get('ok'):
        return None
    lm = les['landmarks']
    sc = lambda v: round(float(v), 1)
    return {'red': len(les['red']), 'bright': len(les['bright']), 'quadrants': les['quadrants'],
            'macula_red': les['macula_red'], 'macula_bright': les['macula_bright'], 'grade': les['grade'],
            'why': les['why'], 'disc': [sc(lm['disc'][0]), sc(lm['disc'][1])], 'fovea': [sc(lm['fovea'][0]), sc(lm['fovea'][1])]}


def run(bgr, probs_pct, cam, risk_level=None):
    """Full analysis. Returns (analysis dict for JSON, annotated JPEG bytes or None)."""
    ai_grade = int(np.argmax(probs_pct))
    try:
        stab = stability(bgr, probs_pct)
    except Exception:          # never let a second opinion break the main result
        stab = None
    try:
        les = lesions(bgr)
    except Exception:
        les = {'ok': False}
    annotated = annotate(les) if les.get('ok') else None
    cmp_ = compare(ai_grade, round(float(max(probs_pct)), 1), stab, les, risk_level)
    return ({'stability': stab, 'lesions': lesion_summary(les), 'comparison': cmp_,
             'explanation': explain(ai_grade, cam, les, stab) if les.get('ok') else
             explain(ai_grade, cam, {'ok': False}, stab), 'how_to_read': HOW_TO_READ}, annotated)

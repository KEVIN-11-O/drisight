"""Multi-page PDF screening report (ReportLab).

Page 1  summary: patient, visit vitals, result in plain language, second opinions, review
Page 2  the images explained (photo, heatmap, findings) and comparison with reference retinas
Page 3  what published studies say for this stage, and the patient's risk-factor profile
Page 4+ visit history: trend chart, all previous visits and what was observed at each
"""
import io
import threading
import urllib.request
from xml.sax.saxutils import escape

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image as RLImage
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from . import clinical, model

BRAND = colors.HexColor('#0e7c86')
INK = colors.HexColor('#0f2a43')
MUTE = colors.HexColor('#5a6b78')
LINE = colors.HexColor('#d5dee3')
SOFT = colors.HexColor('#eef4f6')
GRADE_HEX = ['#2e7d4f', '#6f9e2f', '#c98a1b', '#d9661a', '#c93b3b']
GENDER = {'female': 'Female', 'male': 'Male', 'transgender': 'Transgender', 'other': 'Other',
          'prefer_not': 'Prefer not to say'}

_ref_cache, _ref_lock = {}, threading.Lock()


def _reference_image(ref):
    """Download a public-domain reference photo once and keep it in memory (None if offline)."""
    with _ref_lock:
        if ref['key'] in _ref_cache:
            return _ref_cache[ref['key']]
    data = None
    try:
        req = urllib.request.Request(ref['image'], headers={'User-Agent': 'DRisight/2.1 (student project; report generator)'})
        with urllib.request.urlopen(req, timeout=6) as r:
            raw = r.read(3_000_000)
        img = model.decode(raw)
        if img is not None:
            data = model.to_jpeg(model.resize_max(img, 640), 85)
    except Exception:
        data = None
    with _ref_lock:
        _ref_cache[ref['key']] = data
    return data


def _e(v):
    return escape(str(v)) if v not in (None, '') else '-'


def _txt(v):
    return escape(str(v or '').replace('→', '->'))


def _styles():
    ss = getSampleStyleSheet()
    body = ParagraphStyle('b', parent=ss['BodyText'], fontName='Helvetica', fontSize=9.4, leading=13, textColor=INK)
    return {
        'body': body,
        'small': ParagraphStyle('s', parent=body, fontSize=8, leading=10.5, textColor=MUTE),
        'cell': ParagraphStyle('c', parent=body, fontSize=8.4, leading=10.8),
        'cellb': ParagraphStyle('cb', parent=body, fontSize=8.4, leading=10.8, fontName='Helvetica-Bold'),
        'h1': ParagraphStyle('h1', parent=ss['Title'], fontName='Helvetica-Bold', fontSize=17, leading=21, textColor=INK,
                             spaceAfter=2),
        'h2': ParagraphStyle('h2', parent=ss['Heading2'], fontName='Helvetica-Bold', fontSize=12.5, leading=16,
                             textColor=BRAND, spaceBefore=8, spaceAfter=5),
        'h3': ParagraphStyle('h3', parent=body, fontName='Helvetica-Bold', fontSize=10, leading=13, spaceBefore=6,
                             spaceAfter=3),
        'bullet': ParagraphStyle('bl', parent=body, leftIndent=12, bulletIndent=2, spaceAfter=3),
        'center': ParagraphStyle('ce', parent=body, fontSize=8, leading=10, alignment=1, textColor=MUTE),
        'box': ParagraphStyle('bx', parent=body, backColor=SOFT, borderPadding=8, leftIndent=8, rightIndent=8,
                              spaceBefore=4, spaceAfter=10),
    }


def _grid(rows, widths, st, header=True, label_cols=()):
    data = [[Paragraph(str(x), st['cellb'] if (header and i == 0) or (j in label_cols) else st['cell'])
             for j, x in enumerate(r)] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [('GRID', (0, 0), (-1, -1), 0.5, LINE), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
             ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]
    if header:
        style.append(('BACKGROUND', (0, 0), (-1, 0), SOFT))
    for col in label_cols:
        style.append(('BACKGROUND', (col, 0), (col, -1), SOFT))
    t.setStyle(TableStyle(style))
    return t


def _img(data, w, h):
    return RLImage(io.BytesIO(data), width=w, height=h, kind='proportional') if data else Paragraph('-', _styles()['small'])


def _legend():
    d = Drawing(16 * cm, 1.1 * cm)
    stops = ['#1b3cff', '#1f9bff', '#2fd0a0', '#c8e83a', '#ffb000', '#ff2a1a']
    x0, wseg = 2.6 * cm, 1.6 * cm
    for i, col in enumerate(stops):
        d.add(Rect(x0 + i * wseg, 0.45 * cm, wseg, 0.32 * cm, fillColor=colors.HexColor(col), strokeColor=None))
    d.add(String(0, 0.5 * cm, 'Heatmap colours:', fontName='Helvetica-Bold', fontSize=8, fillColor=INK))
    d.add(String(x0, 0.05 * cm, 'little influence on the AI', fontName='Helvetica', fontSize=7.5, fillColor=MUTE))
    d.add(String(x0 + 6 * wseg, 0.05 * cm, 'strong influence', fontName='Helvetica', fontSize=7.5, fillColor=MUTE,
                 textAnchor='end'))
    return d


def _trend(history):
    eyes = {}
    for x in history:
        eyes.setdefault(x['eye'], []).append(x)
    if not any(len(v) >= 2 for v in eyes.values()):
        return None
    d = Drawing(16 * cm, 5.2 * cm)
    lp = LinePlot()
    lp.x, lp.y, lp.width, lp.height = 2.6 * cm, 0.8 * cm, 12.6 * cm, 3.9 * cm
    lp.data = [[(i, x['final_grade']) for i, x in enumerate(v)] for v in eyes.values()]
    palette = [colors.HexColor('#0e7c86'), colors.HexColor('#d9661a'), colors.HexColor('#5a6b78')]
    for i in range(len(lp.data)):
        lp.lines[i].strokeColor = palette[i % 3]
        lp.lines[i].strokeWidth = 1.6
        lp.lines[i].symbol = makeMarker('FilledCircle', size=4)
    lp.yValueAxis.valueMin, lp.yValueAxis.valueMax, lp.yValueAxis.valueSteps = -0.2, 4.2, [0, 1, 2, 3, 4]
    lp.yValueAxis.labelTextFormat = lambda v: clinical.LABELS[int(round(v))] if 0 <= v <= 4 else ''
    lp.yValueAxis.labels.fontSize = 7
    lp.xValueAxis.valueMin = -0.3
    lp.xValueAxis.valueMax = max(len(v) for v in eyes.values()) - 0.7
    lp.xValueAxis.valueSteps = list(range(max(len(v) for v in eyes.values())))
    lp.xValueAxis.labelTextFormat = lambda v: f'Visit {int(v) + 1}'
    lp.xValueAxis.labels.fontSize = 7
    d.add(lp)
    for i, eye in enumerate(eyes):
        d.add(String(2.6 * cm + i * 3.4 * cm, 4.95 * cm, f'— {eye.capitalize()} eye', fontName='Helvetica-Bold',
                     fontSize=8, fillColor=palette[i % 3]))
    return d


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont('Helvetica', 7.5)
    canvas.setFillColor(MUTE)
    canvas.drawString(1.6 * cm, 1.0 * cm, 'DRisight: AI screening aid, not a diagnosis. Results must be reviewed by a '
                                          'qualified doctor.')
    canvas.drawRightString(A4[0] - 1.6 * cm, 1.0 * cm, f'Page {doc.page}')
    canvas.restoreState()


def build(s, patient, history, user, imgs, risk, clinic_name):
    st = _styles()
    W = A4[0] - 3.2 * cm
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.3 * cm,
                            bottomMargin=1.6 * cm, title=f"DRisight report {s['id']}", author='DRisight')
    g = s['final_grade']
    an = s.get('analysis') or {}
    story = [Paragraph('DRisight: Diabetic Retinopathy Screening Report', st['h1']),
             Paragraph(f'{_e(clinic_name)}  |  Report #{s["id"]}  |  '
                       f'{s["created_at"].replace("T", " ").replace("Z", " UTC")}', st['center']), Spacer(1, 8)]

    # ---------------- page 1: patient & result
    p = patient
    vit = []
    if s.get('hba1c') is not None:
        vit.append(f'HbA1c {s["hba1c"]:g}%')
    if s.get('rbs') is not None:
        vit.append(f'Blood sugar {s["rbs"]:g} mg/dL')
    if s.get('bp_sys'):
        vit.append(f'BP {s["bp_sys"]}/{s.get("bp_dia") or "-"} mmHg')
    dtype = {'type1': 'Type 1', 'type2': 'Type 2', 'gestational': 'Gestational', 'other': 'Other',
             'unknown': 'Not known'}.get(p.get('diabetes_type') or '', '-')
    info = [
        ['Patient ID', _e(p['code']), 'Name', _e(p['name'])],
        ['Date of birth', f'{_e(p.get("dob"))} (age {_e(p.get("age"))})', 'Gender', GENDER.get(p.get('gender') or '', '-')],
        ['Address', _e(', '.join(x for x in (p.get('address'), p.get('district')) if x)), 'Phone', _e(p.get('phone'))],
        ['Diabetes', f'{dtype}, {_e(p.get("diabetes_years"))} years', 'Treatment',
         ('On insulin' if p.get('on_insulin') else 'Not on insulin') + (', high BP' if p.get('hypertension') else '')],
        ['Eye examined', _e(s['eye']).capitalize(), 'Vitals this visit', _e(', '.join(vit))],
        ['Symptoms', _e(s.get('symptoms')), 'Screened by', _e(s.get('screened_by') or user.get('full_name') or user['username'])],
    ]
    story.append(_grid(info, [2.6 * cm, 5.9 * cm, 2.8 * cm, W - 11.3 * cm], st, header=False, label_cols=(0, 2)))
    story.append(Paragraph('Result', st['h2']))
    who = ('Clinician grade' if s['review_status'] == 'disagree' else
           f'AI grade, {s["confidence"]}% confidence' + (', confirmed by a clinician' if s['review_status'] == 'agree' else ''))
    story.append(Paragraph(f"<font size='14' color='{GRADE_HEX[g]}'><b>{escape(clinical.FULL_LABELS[g])}</b></font>"
                           f"<br/><font color='#5a6b78'>{escape(who)}</font>", st['body']))
    story.append(Spacer(1, 4))
    story.append(Paragraph(f'<b>What this means:</b> {escape(clinical.PLAIN[g])}', st['box']))
    action = clinical.ADVICE[g]
    if s.get('referral'):
        r = s['referral']
        action += (f" Referral: {escape(r.get('urgency') or '')}, status {escape(r['status'])}, due by "
                   f"{_e(r.get('due_date'))}" + (f", to {escape(r['facility'])}" if r.get('facility') else '') + '.')
    story.append(Paragraph(f'<b>Next step:</b> {action} <b>Next screening of this eye:</b> {_e(s.get("next_due"))}.',
                           st['body']))
    if s.get('uncertain_reasons'):
        story.append(Paragraph('<b>Caution:</b> ' + escape(' '.join(s['uncertain_reasons'])) +
                               ' A clinician should review this image.', st['body']))
    if s['review_status'] in ('agree', 'disagree'):
        verdict = ('agreed with the AI grade.' if s['review_status'] == 'agree' else
                   f"changed the grade from {escape(s['severity'])} to <b>{escape(clinical.LABELS[s['review_grade']])}</b>.")
        story.append(Paragraph(f"<b>Clinician review</b> ({_e(s.get('reviewed_by'))}, {_e((s.get('reviewed_at') or '')[:10])}): "
                               f"{verdict} {_txt(s.get('review_note'))}", st['body']))
    else:
        story.append(Paragraph('<b>Clinician review:</b> pending.', st['body']))

    if an.get('comparison'):
        story.append(Paragraph('Second opinions: comparing independent methods', st['h2']))
        rows = [['Method', 'Result', 'Details']]
        for m in an['comparison']['methods']:
            rows.append([_e(m['method']), f"<b>{_e(m['result'])}</b>", _e(m['detail'])])
        story.append(_grid(rows, [5.4 * cm, 2.9 * cm, W - 8.3 * cm], st))
        story.append(Paragraph(f"<b>Agreement:</b> {escape(an['comparison']['agreement'])}", st['body']))
    if s.get('probs'):
        story.append(Paragraph('AI probability for each grade', st['h3']))
        story.append(_grid([clinical.LABELS, [f'{v}%' for v in s['probs']]], [W / 5] * 5, st))

    # ---------------- page 2: images explained
    story.append(PageBreak())
    story.append(Paragraph('Understanding the images', st['h2']))
    iw = (W - 0.6 * cm) / 3
    heat = None
    if imgs.get('orig') and imgs.get('heat'):
        heat = model.blend(imgs['orig'], imgs['heat']) if s.get('heat_kind') == 'alpha' else imgs['heat']
    cells = [_img(imgs.get('orig'), iw, iw), _img(heat, iw, iw), _img(imgs.get('annot'), iw, iw)]
    caps = [Paragraph('<b>1. Retinal photo</b><br/>The back of the eye as photographed.', st['center']),
            Paragraph('<b>2. Where the AI looked</b><br/>Red and yellow areas influenced the result most.', st['center']),
            Paragraph('<b>3. What was found</b><br/>Red circles: dark-red spots. Yellow circles: yellow deposits. '
                      'White: optic disc. Gold: macula.', st['center'])]
    t = Table([cells, caps], colWidths=[iw + 0.2 * cm] * 3)
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('ALIGN', (0, 0), (-1, -1), 'CENTER')]))
    story += [t, Spacer(1, 4), _legend(), Spacer(1, 4)]
    if an.get('explanation'):
        story.append(Paragraph('What the pictures show', st['h3']))
        for line in an['explanation']:
            story.append(Paragraph(escape(line), st['bullet'], bulletText='•'))
    story.append(Paragraph('How to read these pictures', st['h3']))
    for line in (an.get('how_to_read') or []):
        story.append(Paragraph(escape(line), st['bullet'], bulletText='•'))
    ref_block = [Paragraph('Compared with reference retinas', st['h2'])]
    rw = (W - 0.6 * cm) / 3
    row_imgs, row_caps = [_img(imgs.get('orig'), rw, rw * 0.8)], [Paragraph(
        f'<b>This patient</b> ({escape(s["eye"])} eye)<br/>{escape(clinical.LABELS[g])}', st['center'])]
    for ref in clinical.REFERENCES:
        data = _reference_image(ref)
        row_imgs.append(_img(data, rw, rw * 0.8) if data else
                        Paragraph(f'<link href="{ref["page"]}" color="#0e7c86"><u>Open reference photo</u></link>', st['center']))
        row_caps.append(Paragraph(f'<b>{escape(ref["title"])}</b><br/>{escape(ref["credit"])}<br/>'
                                  f'<link href="{ref["page"]}" color="#0e7c86"><u>View source</u></link>', st['center']))
    t = Table([row_imgs, row_caps], colWidths=[rw + 0.2 * cm] * 3)
    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('ALIGN', (0, 0), (-1, -1), 'CENTER')]))
    looks = [[Paragraph(f'<b>{escape(ref["title"])}: what to look for</b>', st['cellb'])] +
             [Paragraph('• ' + escape(x), st['cell']) for x in ref['look_for']] for ref in clinical.REFERENCES]
    ref_block += [t, Spacer(1, 4), Table([[[*looks[0]], [*looks[1]]]], colWidths=[W / 2, W / 2])]
    story.append(KeepTogether(ref_block))

    # ---------------- page 3: evidence and risk
    story.append(PageBreak())
    ev = clinical.evidence_for(g)
    story.append(Paragraph(f'What published studies say about {escape(clinical.LABELS[g])}', st['h2']))
    story.append(Paragraph('Different studies measured different things over different time periods, so their '
                           'numbers are not identical. Seeing them side by side gives a fairer picture than any single '
                           'number. Click a source to open it.', st['small']))
    rows = [['Figure', 'What was found', 'Over', 'Source']]
    for row in ev['rows']:
        rows.append([f"<b>{escape(row['figure'])}</b>", escape(row['finding']), escape(row['time']),
                     f'<link href="{row["source"]["url"]}" color="#0e7c86"><u>{escape(row["source"]["title"])}</u></link>'])
    story.append(_grid(rows, [2.0 * cm, 7.0 * cm, 2.2 * cm, W - 11.2 * cm], st))
    if risk:
        story.append(Paragraph(f'Personal risk-factor profile: <font color="{BRAND.hexval().replace("0x", "#")}">'
                               f'{escape(risk["level"])} risk</font> (score {risk["score"]})', st['h2']))
        rows = [['Factor', 'Value', 'Points', 'Why it matters', 'Source']]
        for f in risk['factors']:
            rows.append([escape(f['factor']), escape(str(f['value'])), str(f['points']), escape(f['why']),
                         f'<link href="{f["source"]["url"]}" color="#0e7c86"><u>{escape(f["source"]["title"].split(" (")[0])}</u></link>'])
        story.append(_grid(rows, [3.3 * cm, 2.6 * cm, 1.3 * cm, 6.0 * cm, W - 13.2 * cm], st))
        if risk['missing']:
            story.append(Paragraph('Not included (not recorded): ' + escape(', '.join(risk['missing'])) + '.', st['small']))
        story.append(Paragraph('What would help', st['h3']))
        for tip in risk['tips']:
            story.append(Paragraph(escape(tip), st['bullet'], bulletText='•'))
        story.append(Paragraph(escape(risk['disclaimer']), st['small']))
    les = an.get('lesions')
    if les:
        story.append(Paragraph('Lesion analysis by area of the retina', st['h3']))
        q = les['quadrants']
        rows = [['Area', 'Dark-red spots', 'Yellow spots']] + [
            [k.replace('-', ' ').capitalize(), str(v['red']), str(v['bright'])] for k, v in q.items()] + [
            ['Within the macula', str(les['macula_red']), str(les['macula_bright'])]]
        story.append(_grid(rows, [5 * cm, 3 * cm, 3 * cm], st))
        story.append(Paragraph('Nasal = the side of the optic disc; temporal = the other side. Image processing '
                               'counts are approximate and need confirmation by a clinician.', st['small']))

    # ---------------- page 4: history
    story.append(PageBreak())
    story.append(Paragraph('Visit history and previous observations', st['h2']))
    if len(history) <= 1:
        story.append(Paragraph('This is the first recorded screening for this patient.', st['body']))
    else:
        chart = _trend(history)
        if chart:
            story += [chart, Paragraph('Final grade (after clinician review where available) at each visit.',
                                       st['center']), Spacer(1, 6)]
        rows = [['Date', 'Eye', 'AI result', 'Final grade', 'Confidence', 'HbA1c', 'BP', 'Review']]
        for x in history:
            rows.append([x['created_at'][:10], x['eye'].capitalize(), x['severity'], f"<b>{x['final_severity']}</b>",
                         f"{x['confidence']}%", f"{x['hba1c']:g}%" if x.get('hba1c') is not None else '-',
                         f"{x['bp_sys']}/{x.get('bp_dia') or '-'}" if x.get('bp_sys') else '-',
                         {'agree': 'Confirmed', 'disagree': 'Regraded'}.get(x['review_status'], 'Pending')])
        story.append(_grid(rows, [2.0 * cm, 1.6 * cm, 2.6 * cm, 2.6 * cm, 1.8 * cm, 1.5 * cm, 1.8 * cm, W - 13.9 * cm], st))
    story.append(Paragraph('Observations at each visit', st['h3']))
    for x in reversed(history):
        obs = [f"AI grade {x['severity']} ({x['confidence']}% confidence)"]
        if x['review_status'] == 'disagree':
            obs.append(f"clinician regraded to {clinical.LABELS[x['review_grade']]}")
        elif x['review_status'] == 'agree':
            obs.append('clinician confirmed')
        xa = x.get('analysis') or {}
        if xa.get('lesions'):
            obs.append(f"{xa['lesions']['red']} dark-red spots and {xa['lesions']['bright']} yellow spots found "
                       f"({xa['lesions']['macula_red'] + xa['lesions']['macula_bright']} near the macula)")
        if xa.get('comparison'):
            obs.append(xa['comparison']['agreement'].rstrip('.').lower())
        if x.get('symptoms'):
            obs.append(f"symptoms: {x['symptoms']}")
        if x.get('hba1c') is not None:
            obs.append(f"HbA1c {x['hba1c']:g}%")
        if x.get('bp_sys'):
            obs.append(f"BP {x['bp_sys']}/{x.get('bp_dia') or '-'}")
        text = f"<b>{x['created_at'][:10]}, {escape(x['eye'])} eye{' (this visit)' if x['id'] == s['id'] else ''}:</b> " + \
               escape('; '.join(obs)) + '.'
        if x.get('notes'):
            text += f" <i>Notes:</i> {_txt(x['notes'])}"
        if x.get('review_note'):
            text += f" <i>Clinician note:</i> {_txt(x['review_note'])}"
        story.append(Paragraph(text, st['bullet'], bulletText='•'))
    thumbs = [x for x in reversed(history) if x.get('thumb')][:8]
    if len(thumbs) > 1:
        story.append(Paragraph('Retinal photos from previous visits', st['h3']))
        tw = (W - 0.6 * cm) / 4
        cells = [[_img(x['thumb'], tw, tw * 0.85), Paragraph(f"{x['created_at'][:10]}<br/>{escape(x['eye'])}: "
                                                             f"{escape(x['final_severity'])}", st['center'])] for x in thumbs]
        grid = [[c[0] for c in cells[i:i + 4]] + [''] * (4 - len(cells[i:i + 4])) for i in range(0, len(cells), 4)]
        caps = [[c[1] for c in cells[i:i + 4]] + [''] * (4 - len(cells[i:i + 4])) for i in range(0, len(cells), 4)]
        rows = []
        for a, b in zip(grid, caps):
            rows += [a, b]
        t = Table(rows, colWidths=[tw + 0.15 * cm] * 4)
        t.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        story.append(KeepTogether(t))
    story.append(Spacer(1, 10))
    story.append(Paragraph('Disclaimer: generated by DRisight, an AI screening aid built as a student prototype. It is not '
                           'a diagnosis and has not been clinically validated. All results must be reviewed by a qualified '
                           'ophthalmologist or doctor. Reference photos are public-domain images credited above.', st['small']))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def report_for(c, user, sid):
    import json
    from . import services
    s = services.get_screening(c, user, sid)
    patient = services._patient_row(c, user, s['patient_id'])
    rows = c.all(f'SELECT {services.SCREENING_COLS}, analysis, orig_img FROM screenings WHERE patient_id = ? AND clinic_id = ? '
                 'ORDER BY created_at, id', (s['patient_id'], user['clinic_id']))
    history = []
    for x in rows:
        thumb = x.pop('orig_img', None)
        x = services._public_screening(x)
        if thumb:
            img = model.decode(thumb)
            x['thumb'] = model.to_jpeg(model.resize_max(img, 260), 80) if img is not None else None
        history.append(x)
    imgs = c.one('SELECT orig_img, heat_img, annot_img FROM screenings WHERE id = ?', (sid,))
    risk = services.patient_risk(c, user, s['patient_id'], patient)
    clinic = c.value('SELECT name FROM clinics WHERE id = ?', (user['clinic_id'],))
    return build(s, patient, history, user, {'orig': imgs['orig_img'], 'heat': imgs['heat_img'], 'annot': imgs['annot_img']},
                 risk, clinic)

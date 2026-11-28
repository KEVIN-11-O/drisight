"""PDF screening report (ReportLab)."""
import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import clinical, model

BRAND = colors.HexColor('#0e7c86')
GRADE_COLORS = ['#2e7d4f', '#6f9e2f', '#c98a1b', '#d9661a', '#c93b3b']


def _e(v):
    return escape(str(v)) if v not in (None, '') else '-'


def _grid(t, header_row=False, label_cols=()):
    style = [('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#d5dee3')),
             ('FONTSIZE', (0, 0), (-1, -1), 8.5),
             ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]
    if header_row:
        style.append(('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#eef4f6')))
    for col in label_cols:
        style.append(('BACKGROUND', (col, 0), (col, -1), colors.HexColor('#eef4f6')))
    t.setStyle(TableStyle(style))
    return t


def build(s, patient, history, user, orig, heat):
    styles = getSampleStyleSheet()
    body = styles['BodyText']
    body.fontSize = 9.5
    small = body.clone('small', fontSize=8, textColor=colors.grey, leading=10)
    h2 = styles['Heading2'].clone('h2', textColor=BRAND, spaceBefore=6)
    title = styles['Title'].clone('t', textColor=colors.HexColor('#0f2a43'), fontSize=18)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.4 * cm, bottomMargin=1.4 * cm,
                            title=f"DRisight report {s['id']}", author='DRisight')
    story = [Paragraph('DRisight · Diabetic Retinopathy Screening Report', title),
             Paragraph('Explainable AI screening aid — not a diagnosis', small.clone('c', alignment=1)),
             Spacer(1, 10)]

    sex = {'female': 'Female', 'male': 'Male', 'other': 'Other'}.get(patient.get('sex') or '', '-')
    info = [
        ['Report no.', f"#{s['id']}", 'Date (UTC)', s['created_at'].replace('T', ' ').replace('Z', '')],
        ['Patient ID', _e(patient['code']), 'Name', _e(patient['name'])],
        ['Age / Sex', f"{_e(patient.get('age'))} / {sex}", 'Eye', _e(s['eye']).capitalize()],
        ['Diabetes', f"{_e(patient.get('diabetes_years'))} years", 'HbA1c',
         f"{patient['hba1c']}%" if patient.get('hba1c') else '-'],
        ['Village', _e(patient.get('village')), 'Phone', _e(patient.get('phone'))],
        ['Screened by', _e(user.get('full_name') or user['username']), 'Facility', _e(user.get('facility'))],
    ]
    story += [_grid(Table(info, colWidths=[2.8 * cm, 5.6 * cm, 2.8 * cm, 6.2 * cm]), label_cols=(0, 2)),
              Spacer(1, 10)]

    g = s['grade']
    story.append(Paragraph(
        f"AI result: <font color='{GRADE_COLORS[g]}'><b>{escape(s['severity'])}</b></font> "
        f"&nbsp;(confidence {s['confidence']}%)", h2))
    story.append(Paragraph(escape(s['advice']), body))
    if s.get('uncertain'):
        story.append(Paragraph('<b>Flag:</b> ' + escape(' '.join(s.get('uncertain_reasons') or
                                                                  ['Low confidence.'])) +
                               ' Clinician review recommended.', body))
    if s['review_status'] in ('agree', 'disagree'):
        verdict = ('Clinician agreed with the AI grade.' if s['review_status'] == 'agree' else
                   f"Clinician changed the grade to <b>{escape(clinical.LABELS[s['review_grade']])}</b>.")
        story.append(Paragraph(f"<b>Clinician review</b> ({_e(s.get('reviewed_by'))}, "
                               f"{_e((s.get('reviewed_at') or '')[:10])}): {verdict} "
                               f"{escape(s.get('review_note') or '')}", body))
    else:
        story.append(Paragraph('<b>Clinician review:</b> pending.', body))
    if s.get('referral'):
        r = s['referral']
        story.append(Paragraph(f"<b>Referral:</b> {escape(r['urgency'] or '')} — status {escape(r['status'])}, "
                               f"due by {_e(r.get('due_date'))}"
                               + (f", to {escape(r['facility'])}" if r.get('facility') else '') + '.', body))
    story.append(Paragraph(f"<b>Next screening due:</b> {_e(s.get('next_due'))}", body))
    story.append(Spacer(1, 8))

    if s.get('probs'):
        rows = [['Grade'] + clinical.LABELS, ['Probability'] + [f'{v}%' for v in s['probs']]]
        story += [_grid(Table(rows, colWidths=[2.4 * cm] + [3.0 * cm] * 5), header_row=True), Spacer(1, 10)]

    cells, caps = [], []
    if orig:
        cells.append(RLImage(io.BytesIO(orig), width=7.6 * cm, height=7.6 * cm, kind='proportional'))
        caps.append(Paragraph('Retinal (fundus) image', small))
    if heat:
        img = model.blend(orig, heat) if (orig and s.get('heat_kind') == 'alpha') else heat
        cells.append(RLImage(io.BytesIO(img), width=7.6 * cm, height=7.6 * cm, kind='proportional'))
        caps.append(Paragraph('AI explanation (Grad-CAM heatmap)', small))
    if cells:
        story.append(Table([cells, caps]))
        story.append(Paragraph('Red and yellow regions influenced the AI prediction most. A heatmap shows '
                               'where the model looked, not a confirmed lesion.', small))
        story.append(Spacer(1, 10))

    q = s.get('quality')
    if q:
        story.append(Paragraph(f"Image quality score {q.get('score')}/100 · sharpness {q.get('sharpness')} · "
                               f"brightness {q.get('brightness')} · retina visible {q.get('visible')}%", small))
        story.append(Spacer(1, 6))

    if len(history) > 1:
        story.append(Paragraph('Screening history', h2))
        rows = [['Report', 'Date', 'Eye', 'AI result', 'Final grade', 'Confidence']]
        for x in history:
            rows.append([f"#{x['id']}", x['created_at'][:10], x['eye'], x['severity'],
                         x['final_severity'], f"{x['confidence']}%"])
        story += [_grid(Table(rows, colWidths=[1.8 * cm, 2.6 * cm, 2.4 * cm, 3.6 * cm, 3.6 * cm, 2.4 * cm]),
                        header_row=True), Spacer(1, 10)]

    story.append(Paragraph(
        'Disclaimer: generated by DRisight, an AI screening aid built as a student prototype. It is not a '
        'diagnosis and has not been clinically validated. All results must be reviewed by a qualified '
        'ophthalmologist or doctor.', small))
    doc.build(story)
    return buf.getvalue()


def report_for(c, uid, sid, user):
    from . import services
    s = services.get_screening(c, uid, sid)
    patient = c.one('SELECT * FROM patients WHERE id = ?', (s['patient_id'],))
    history = [services._public_screening(x) for x in c.all(
        f'SELECT {services.SCREENING_COLS} FROM screenings WHERE patient_id = ? AND user_id = ? '
        'ORDER BY created_at, id', (s['patient_id'], uid))]
    imgs = c.one('SELECT orig_img, heat_img FROM screenings WHERE id = ?', (sid,))
    return build(s, patient, history, user, imgs['orig_img'], imgs['heat_img'])

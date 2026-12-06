"""Clinical knowledge used by the app: grades, advice, timings, published evidence and the
risk-factor score.

The timings are screening-programme defaults for a prototype. The team's healthcare lead
must check them against the guideline the programme follows before any real use.
Every published figure below links to its source so it can be verified.
"""

LABELS = ['No DR', 'Mild', 'Moderate', 'Severe', 'Proliferative DR']
FULL_LABELS = ['No diabetic retinopathy', 'Mild non-proliferative DR (NPDR)', 'Moderate non-proliferative DR (NPDR)',
               'Severe non-proliferative DR (NPDR)', 'Proliferative diabetic retinopathy (PDR)']

ADVICE = [
    'No signs of diabetic retinopathy detected. Repeat screening in 12 months.',
    'Mild non-proliferative DR. Repeat screening in 6 to 12 months and keep blood sugar controlled.',
    'Moderate non-proliferative DR. Ophthalmologist consultation recommended within 3 months.',
    'Severe non-proliferative DR. Urgent referral to an ophthalmologist.',
    'Proliferative DR. Immediate referral to an ophthalmologist.',
]

# Plain-language meaning of each grade, for patients and families
PLAIN = [
    'The photo does not show signs of eye damage from diabetes. Keep blood sugar under control and get the eyes checked again next year.',
    'There are early, small changes in the tiny blood vessels at the back of the eye. Vision is usually not affected yet. '
    'Good control of blood sugar and blood pressure can stop it getting worse.',
    'Several blood vessels in the back of the eye are damaged and leaking. Eyesight may still be normal, but an eye '
    'specialist should check the eyes within the next 3 months.',
    'Many blood vessels are damaged and parts of the retina are not getting enough blood. There is a high chance of '
    'serious problems soon. The patient should see an eye specialist urgently.',
    'New, fragile blood vessels are growing in the eye. They can bleed and cause sudden loss of vision. The patient '
    'needs to see an eye specialist immediately; treatment can save sight.',
]

RESCREEN_DAYS = [365, 180, 90, 30, 7]
URGENCY = {2: 'routine', 3: 'urgent', 4: 'immediate'}
REFERRAL_DAYS = {2: 90, 3: 30, 4: 7}

LOW_CONFIDENCE = 60.0   # % below which a result is flagged
HIDDEN_RISK = 35.0      # % on grades 2-4 that flags a "not referable" result

SYMPTOMS = ['Blurred vision', 'Floaters', 'Dark spots', 'Sudden vision loss',
            'Difficulty at night', 'Eye pain', 'None']

# ---------------------------------------------------------------- sources
SOURCES = {
    'etdrs12': {'title': 'ETDRS Report No. 12 (Ophthalmology, 1991)',
                'url': 'https://pubmed.ncbi.nlm.nih.gov/2062515/'},
    'etdrs_table': {'title': 'ETDRS severity levels and 1-year risk of PDR (review table, PMC5429356)',
                    'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC5429356/'},
    'ukemr3': {'title': 'UK DR Electronic Medical Record Users Group, Report 3 (Am J Ophthalmol, 2017)',
               'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC5608549/'},
    'drcr_aa': {'title': 'DRCR Retina Network Protocol AA (JAMA Ophthalmology, 2022)',
                'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC9389433/'},
    'smart_india': {'title': 'SMART India population-based study (Lancet Global Health, 2022)',
                    'url': 'https://pubmed.ncbi.nlm.nih.gov/36327997/'},
    'india_survey': {'title': 'National DR survey of India, Vashist et al. (Indian J Ophthalmol, 2021)',
                     'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC8725073/'},
    'dcct': {'title': 'Diabetes Control and Complications Trial (N Engl J Med, 1993)',
             'url': 'https://pubmed.ncbi.nlm.nih.gov/8366922/'},
    'ukpds35': {'title': 'UKPDS 35: glycaemia and complications of type 2 diabetes (BMJ, 2000)',
                'url': 'https://www.dtu.ox.ac.uk/Manuscripts/DTU001_Abstract.pdf'},
    'ukpds38': {'title': 'UKPDS 38: tight blood pressure control in type 2 diabetes (BMJ, 1998)',
                'url': 'https://pubmed.ncbi.nlm.nih.gov/9732337/'},
    'metaeye': {'title': 'Meta-Analysis for Eye Disease (META-EYE) Study Group (Diabetes Care, 2012)',
                'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC3322721/'},
    'wales': {'title': 'Diabetic Retinopathy Screening Service for Wales, 91,393 people (2015)',
              'url': 'https://pubmed.ncbi.nlm.nih.gov/25091950/'},
    'dia_ch21': {'title': 'Diabetes in America, 3rd ed., Chapter 21 (NIDDK): WESDR findings',
                 'url': 'https://www.niddk.nih.gov/-/media/Files/Strategic-Plans/Diabetes-in-America-3rd-Edition/DIA_Ch21.pdf'},
    'eyewiki_fundus': {'title': 'EyeWiki (American Academy of Ophthalmology): interpreting colour fundus photographs',
                       'url': 'https://eyewiki.aao.org/Color_Fundus_Photography_Interpretation_of_Ophthalmic_Findings'},
}


def src(key):
    return dict(SOURCES[key], key=key)


# What different studies report for the risk of an eye at each stage getting worse.
# Each row: source, finding (as published), timeframe.
PROGRESSION = {
    0: [
        {'source': src('ukemr3'), 'figure': '2.2%', 'finding': 'of eyes with no DR developed proliferative DR', 'time': 'within 5 years'},
        {'source': src('smart_india'), 'figure': '12.5%', 'finding': 'of Indians aged 40+ with diabetes already have some DR (4.0% sight-threatening)', 'time': 'at screening'},
        {'source': src('india_survey'), 'figure': '16.9%', 'finding': 'of Indians aged 50+ with diabetes had DR (3.6% sight-threatening)', 'time': 'at screening'},
    ],
    1: [
        {'source': src('etdrs_table'), 'figure': '6.2%', 'finding': 'of eyes at ETDRS level 30 (mild NPDR) progressed to proliferative DR', 'time': 'within 1 year'},
        {'source': src('ukemr3'), 'figure': '13.0%', 'finding': 'of eyes with mild NPDR developed proliferative DR', 'time': 'within 5 years'},
        {'source': src('drcr_aa'), 'figure': '45%', 'finding': 'of eyes with mild NPDR worsened by 2+ steps or needed treatment', 'time': 'within 4 years'},
    ],
    2: [
        {'source': src('etdrs_table'), 'figure': '11.3%', 'finding': 'of eyes at ETDRS level 41 (moderate NPDR) progressed to proliferative DR', 'time': 'within 1 year'},
        {'source': src('ukemr3'), 'figure': '27.2%', 'finding': 'of eyes with moderate NPDR developed proliferative DR', 'time': 'within 5 years'},
        {'source': src('drcr_aa'), 'figure': '40%', 'finding': 'of eyes with moderate NPDR worsened by 2+ steps or needed treatment', 'time': 'within 4 years'},
    ],
    3: [
        {'source': src('ukemr3'), 'figure': 'about 52%', 'finding': 'of eyes with severe NPDR progressed to proliferative DR (ETDRS, as cited in this report)', 'time': 'within 1 year'},
        {'source': src('ukemr3'), 'figure': '45.5%', 'finding': 'of eyes with severe NPDR developed proliferative DR in a UK clinic cohort', 'time': 'within 5 years'},
        {'source': src('drcr_aa'), 'figure': '43%', 'finding': 'of eyes with severe or very severe NPDR worsened by 2+ steps or needed treatment', 'time': 'within 4 years'},
    ],
    4: [
        {'source': src('dia_ch21'), 'figure': '23% / 6%', 'finding': 'of people with type 1 / type 2 diabetes in the WESDR study had proliferative DR', 'time': 'at baseline exam'},
        {'source': src('dcct'), 'figure': '54%', 'finding': 'intensive blood-sugar control slowed progression of existing retinopathy by 54% compared with conventional treatment', 'time': 'mean 6.5 years'},
        {'source': src('ukpds38'), 'figure': '34%', 'finding': 'tight blood pressure control reduced 2-step worsening of retinopathy by 34%', 'time': '9 years'},
    ],
}

# Evidence that changing a risk factor changes risk (shown with the risk calculator)
MODIFIABLE = [
    {'factor': 'Blood sugar (HbA1c)', 'source': src('ukpds35'),
     'finding': 'Each 1% reduction in HbA1c was associated with a 37% lower risk of microvascular complications.'},
    {'factor': 'Blood sugar (HbA1c)', 'source': src('dcct'),
     'finding': 'Intensive control reduced the risk of developing retinopathy by 76% and slowed its progression by 54%.'},
    {'factor': 'Blood pressure', 'source': src('ukpds38'),
     'finding': 'Tight blood pressure control reduced 2-step worsening of retinopathy by 34% over 9 years.'},
]


def interpret(probs_pct):
    """probs_pct: list of 5 percentages. Returns grade, flags and texts for the result."""
    grade = max(range(5), key=lambda i: probs_pct[i])
    confidence = probs_pct[grade]
    referable_prob = round(sum(probs_pct[2:]), 1)
    reasons = []
    if confidence < LOW_CONFIDENCE:
        reasons.append(f'AI confidence is low ({confidence}%).')
    if grade < 2 and referable_prob >= HIDDEN_RISK:
        reasons.append(f'{referable_prob}% of the probability points to referable DR.')
    return {
        'grade': grade,
        'severity': LABELS[grade],
        'confidence': confidence,
        'referable_prob': referable_prob,
        'refer': grade >= 2,
        'uncertain': bool(reasons),
        'uncertain_reasons': reasons,
        'advice': ADVICE[grade],
        'rescreen_days': RESCREEN_DAYS[grade],
    }


def evidence_for(grade):
    return {'grade': grade, 'label': FULL_LABELS[grade], 'plain': PLAIN[grade], 'rows': PROGRESSION[grade]}


# ---------------------------------------------------------------- risk-factor score
LEVELS = [(0, 'Low'), (4, 'Moderate'), (8, 'High'), (12, 'Very high')]


def risk_score(patient, latest_grade=None, latest_bp=None):
    """Educational points score built from risk factors reported in published studies.
    Not a validated clinical prediction tool."""
    factors = []

    def add(name, value, points, why, source):
        factors.append({'factor': name, 'value': value, 'points': points, 'why': why, 'source': src(source)})

    if latest_grade is not None:
        pts = [0, 2, 4, 6, 8][latest_grade]
        add('Current retinopathy stage', LABELS[latest_grade], pts,
            'The more advanced the stage, the higher the chance of progressing to sight-threatening disease.', 'ukemr3')
    yrs = patient.get('diabetes_years')
    if yrs is not None:
        pts = 0 if yrs < 5 else 1 if yrs < 10 else 2 if yrs < 15 else 3 if yrs < 20 else 4
        add('Years with diabetes', f'{yrs:g} years', pts,
            'Retinopathy becomes more common the longer a person has had diabetes.', 'metaeye')
    a1c = patient.get('hba1c')
    if a1c is not None:
        pts = 0 if a1c < 7 else 1 if a1c < 8 else 2 if a1c < 9 else 3 if a1c < 10 else 4
        add('Blood sugar control (HbA1c)', f'{a1c:g}%', pts,
            'Higher HbA1c is linked to more retinopathy; lowering it reduces risk.', 'ukpds35')
    sys_bp = (latest_bp or {}).get('sys')
    if sys_bp:
        pts = 0 if sys_bp < 130 else 1 if sys_bp < 140 else 2 if sys_bp < 160 else 3
        dia = (latest_bp or {}).get('dia')
        add('Blood pressure', f'{sys_bp}/{dia or "-"} mmHg', pts,
            'High blood pressure speeds up damage to retinal vessels.', 'ukpds38')
    elif patient.get('hypertension'):
        add('Blood pressure', 'Known high blood pressure', 2,
            'High blood pressure speeds up damage to retinal vessels.', 'ukpds38')
    if patient.get('on_insulin') and patient.get('diabetes_type') != 'type1':
        add('Insulin treatment (type 2 diabetes)', 'Yes', 1,
            'In type 2 diabetes, insulin treatment was associated with more retinopathy (often a marker of longer, harder-to-control diabetes).', 'wales')
    if patient.get('diabetes_type') == 'type1':
        add('Type 1 diabetes', 'Yes', 1, 'Retinopathy is more common in type 1 than in type 2 diabetes.', 'metaeye')

    total = sum(f['points'] for f in factors)
    level = [name for th, name in LEVELS if total >= th][-1]
    missing = [m for m, ok in (('HbA1c', a1c is not None), ('blood pressure', bool(sys_bp) or patient.get('hypertension')),
                               ('a screening result', latest_grade is not None)) if not ok]
    tips = []
    if a1c is not None and a1c >= 7:
        tips.append(f'Bringing HbA1c down from {a1c:g}% towards 7% would lower risk: each 1% reduction was linked to 37% fewer microvascular complications (UKPDS 35).')
    if (sys_bp and sys_bp >= 140) or (not sys_bp and patient.get('hypertension')):
        tips.append('Controlling blood pressure (target agreed with the doctor) reduced retinopathy worsening by 34% in UKPDS 38.')
    if latest_grade is not None and latest_grade >= 2:
        tips.append('Make sure the eye-specialist referral is completed; treatment at this stage protects sight.')
    if not tips:
        tips.append('Keep blood sugar and blood pressure under control and attend yearly eye screening.')
    return {'score': total, 'max': 24, 'level': level, 'factors': factors, 'missing': missing, 'tips': tips,
            'evidence': MODIFIABLE,
            'disclaimer': 'Educational score combining risk factors reported in published studies. It is not a '
                          'validated clinical prediction tool and does not replace a doctor\'s judgement.'}


# ---------------------------------------------------------------- reference images (public domain)
REFERENCES = [
    {'key': 'normal', 'title': 'Healthy retina', 'grade': 0,
     'image': 'https://commons.wikimedia.org/wiki/Special:FilePath/Fundus_photograph_of_normal_left_eye.jpg?width=640',
     'page': 'https://commons.wikimedia.org/wiki/File:Fundus_photograph_of_normal_left_eye.jpg',
     'credit': 'Mikael Häggström, Wikimedia Commons (CC0 public domain)',
     'look_for': ['Clear orange-red background', 'Sharp optic disc (bright circle) with smooth vessels',
                  'Darker, even macula (centre of vision)', 'No red dots, blots or yellow spots']},
    {'key': 'pdr', 'title': 'Proliferative diabetic retinopathy', 'grade': 4,
     'image': 'https://commons.wikimedia.org/wiki/Special:FilePath/Fundus_Proliferative_retinopathy_EDA01.JPG?width=640',
     'page': 'https://commons.wikimedia.org/wiki/File:Fundus_Proliferative_retinopathy_EDA01.JPG',
     'credit': 'National Eye Institute, National Institutes of Health (public domain)',
     'look_for': ['Abnormal new blood vessels and scar tissue on the retina surface',
                  'Bleeding (red patches) and leaked fluid', 'Patchy, uneven background',
                  'Can bleed into the eye and cause sudden vision loss']},
]

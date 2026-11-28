"""Clinical rules used by the app: grade names, advice, follow-up and referral timing.

These are screening-programme defaults for a prototype. They must be checked by the
team's healthcare lead against the guideline the programme follows (e.g. ICO / national
NPCBVI guidance) before any real use.
"""

LABELS = ['No DR', 'Mild', 'Moderate', 'Severe', 'Proliferative DR']

ADVICE = [
    'No signs of diabetic retinopathy detected. Repeat screening in 12 months.',
    'Mild non-proliferative DR. Repeat screening in 6 to 12 months and keep blood sugar controlled.',
    'Moderate non-proliferative DR. Ophthalmologist consultation recommended within 3 months.',
    'Severe non-proliferative DR. Urgent referral to an ophthalmologist.',
    'Proliferative DR. Immediate referral to an ophthalmologist.',
]

# days until the next screening for this eye
RESCREEN_DAYS = [365, 180, 90, 30, 7]

# referral created for grade >= 2
URGENCY = {2: 'routine', 3: 'urgent', 4: 'immediate'}
REFERRAL_DAYS = {2: 90, 3: 30, 4: 7}

# below this confidence (%) the result is flagged for clinician review
LOW_CONFIDENCE = 60.0
# if the AI says "not referable" but this much probability (%) sits on grades 2-4, flag it
HIDDEN_RISK = 35.0

SYMPTOMS = ['Blurred vision', 'Floaters', 'Dark spots', 'Sudden vision loss',
            'Difficulty at night', 'Eye pain', 'None']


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

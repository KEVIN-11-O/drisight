"""Request bodies (validated by Pydantic, which also documents them at /docs)."""
from typing import Literal, Optional

from pydantic import BaseModel, Field

DATE = r'^\d{4}-\d{2}-\d{2}$'


class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    password: str = Field(min_length=6, max_length=128)
    full_name: str = Field('', max_length=80)
    facility: str = Field('', max_length=120)
    mode: Literal['create', 'join'] = 'create'
    clinic_name: str = Field('', max_length=120)
    join_code: str = Field('', max_length=12)
    invite: str = ''


class LoginIn(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=128)


class ProfileIn(BaseModel):
    full_name: str = Field('', max_length=80)
    facility: str = Field('', max_length=120)


class PasswordIn(BaseModel):
    old: str
    new: str = Field(min_length=6, max_length=128)


Gender = Optional[Literal['female', 'male', 'transgender', 'other', 'prefer_not', '']]
DiabetesType = Optional[Literal['type1', 'type2', 'gestational', 'other', 'unknown', '']]
PrevDR = Optional[Literal['none', 'yes', 'unknown', '']]


class PatientIn(BaseModel):
    code: str = Field('', max_length=30)
    name: str = Field(min_length=1, max_length=80)
    dob: str = Field(pattern=DATE)
    gender: Gender = ''
    phone: str = Field('', max_length=20)
    address: str = Field('', max_length=300)
    district: str = Field('', max_length=80)
    diabetes_type: DiabetesType = ''
    diabetes_years: float = Field(ge=0, le=80)
    hba1c: Optional[float] = Field(None, ge=3, le=20)
    on_insulin: bool = False
    hypertension: bool = False
    prev_dr: PrevDR = ''
    notes: str = Field('', max_length=1000)


class PatientUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    dob: Optional[str] = Field(None, pattern=DATE)
    gender: Gender = None
    phone: Optional[str] = Field(None, max_length=20)
    address: Optional[str] = Field(None, max_length=300)
    district: Optional[str] = Field(None, max_length=80)
    diabetes_type: DiabetesType = None
    diabetes_years: Optional[float] = Field(None, ge=0, le=80)
    hba1c: Optional[float] = Field(None, ge=3, le=20)
    on_insulin: Optional[bool] = None
    hypertension: Optional[bool] = None
    prev_dr: PrevDR = None
    notes: Optional[str] = Field(None, max_length=1000)


class ReviewIn(BaseModel):
    status: Literal['agree', 'disagree']
    grade: Optional[int] = Field(None, ge=0, le=4)
    note: str = Field('', max_length=1000)
    reviewer: str = Field('', max_length=80)


class ReferralUpdate(BaseModel):
    status: Optional[Literal['pending', 'referred', 'attended', 'closed']] = None
    facility: Optional[str] = Field(None, max_length=120)
    due_date: Optional[str] = Field(None, pattern=DATE)
    notes: Optional[str] = Field(None, max_length=1000)
    outcome: Optional[str] = Field(None, max_length=1000)


class DeleteAccountIn(BaseModel):
    password: str


class ClinicUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class MemberUpdate(BaseModel):
    role: Literal['health_worker', 'doctor', 'admin']


class ReminderIn(BaseModel):
    patient_id: int
    channel: Literal['whatsapp', 'sms', 'call']
    language: Literal['en', 'hi'] = 'en'
    kind: Literal['rescreen', 'referral'] = 'rescreen'

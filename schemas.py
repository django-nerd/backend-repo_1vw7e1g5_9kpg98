"""
Database Schemas for Swedish Time Reporting & Payroll

Each Pydantic model corresponds to a MongoDB collection:
- Employee -> "employee"
- TimeEntry -> "timeentry"
- OrgSettings -> "orgsettings"
- PayRun -> "payrun"

Notes:
- We use a simplified Swedish tax model with configurable rates so it can be adjusted without code changes.
- Default rates are reasonable placeholders and should be validated by an accountant before production use.
"""

from pydantic import BaseModel, Field
from typing import Optional, List, Literal
from datetime import date as dt_date, datetime as dt_datetime

# -----------------------------
# Core Domain Schemas
# -----------------------------

class Employee(BaseModel):
    full_name: str = Field(..., description="Employee full name")
    personal_number: Optional[str] = Field(None, description="Personnummer (YYYYMMDD-XXXX)")
    email: Optional[str] = Field(None, description="Email")
    hourly_rate: float = Field(..., ge=0, description="Base hourly rate in SEK")
    tax_table_percent: float = Field(30.0, ge=0, le=60, description="Withholding tax percent (simplified)")
    vacation_supplement_percent: float = Field(12.0, ge=0, le=20, description="Semesterersättning % on gross if used")
    active: bool = Field(True, description="Active employee")

class TimeEntry(BaseModel):
    employee_id: str = Field(..., description="Reference to employee _id as string")
    date: dt_date = Field(..., description="Work date")
    hours: float = Field(..., ge=0, description="Worked hours")
    project: Optional[str] = Field(None, description="Project/customer")
    activity: Optional[str] = Field(None, description="Task/activity")
    overtime_multiplier: float = Field(1.0, ge=0.5, le=3.0, description="Multiplier for overtime (e.g., 1.5)")
    pay_type: Literal["regular", "overtime", "holiday"] = "regular"
    note: Optional[str] = Field(None)

class OrgSettings(BaseModel):
    name: str = Field("Företag AB")
    employer_contribution_percent: float = Field(31.42, ge=0, le=40, description="Arbetsgivaravgifter %")
    default_tax_percent: float = Field(30.0, ge=0, le=60, description="Default withholding tax %")
    vacation_supplement_percent: float = Field(12.0, ge=0, le=20, description="Semesterersättning %")
    rounding_to_ore: bool = Field(True, description="Round amounts to SEK öre")

class PayRunLine(BaseModel):
    employee_id: str
    employee_name: str
    hours: float
    base_rate: float
    gross_amount: float
    vacation_supplement_amount: float
    tax_withheld: float
    net_pay: float
    employer_contribution: float

class PayRun(BaseModel):
    period_start: dt_date
    period_end: dt_date
    created_at: dt_datetime = Field(default_factory=dt_datetime.utcnow)
    lines: List[PayRunLine]
    total_gross: float
    total_tax: float
    total_net: float
    total_employer_contribution: float

# Request model for generating a pay run
class PayRunRequest(BaseModel):
    period_start: dt_date
    period_end: dt_date
    include_vacation_supplement: bool = True
    employee_ids: Optional[List[str]] = None

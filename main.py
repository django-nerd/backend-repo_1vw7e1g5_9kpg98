import os
from datetime import date, datetime
from typing import List, Optional, Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from bson.objectid import ObjectId

from database import db, create_document, get_documents
from schemas import Employee, TimeEntry, OrgSettings, PayRunRequest, PayRunLine, PayRun

app = FastAPI(title="Swedish Time Reporting & Payroll API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------------
# Helpers
# -----------------------------

def serialize_doc(doc: dict) -> dict:
    if not doc:
        return doc
    d = dict(doc)
    _id = d.pop("_id", None)
    if _id is not None:
        d["id"] = str(_id)
    # Convert datetime to iso
    for k, v in list(d.items()):
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


def get_org_settings() -> OrgSettings:
    if db is None:
        # Fallback defaults if DB isn't connected
        return OrgSettings()
    settings_docs = get_documents("orgsettings", {}, 1)
    if settings_docs:
        s = serialize_doc(settings_docs[0])
        # Build only known fields
        data = {k: s.get(k) for k in OrgSettings.model_fields.keys()}
        return OrgSettings(**data)
    return OrgSettings()


# -----------------------------
# Meta endpoints
# -----------------------------

@app.get("/")
def read_root():
    return {"message": "Swedish Time Reporting & Payroll API"}


@app.get("/schema")
def get_schema():
    """Expose Pydantic model schemas for no-code UI builders."""
    def pydantic_schema(model: Any) -> dict:
        return model.model_json_schema()

    return {
        "employee": pydantic_schema(Employee),
        "timeentry": pydantic_schema(TimeEntry),
        "orgsettings": pydantic_schema(OrgSettings),
        "payrunrequest": pydantic_schema(PayRunRequest),
        "payrun": pydantic_schema(PayRun),
    }


@app.get("/test")
def test_database():
    response = {
        "backend": "✅ Running",
        "database": "❌ Not Available",
        "database_url": "✅ Set" if os.getenv("DATABASE_URL") else "❌ Not Set",
        "database_name": None,
        "connection_status": "Not Connected",
        "collections": []
    }
    try:
        if db is not None:
            response["database"] = "✅ Connected & Working"
            response["database_name"] = db.name
            response["connection_status"] = "Connected"
            response["collections"] = db.list_collection_names()[:20]
    except Exception as e:
        response["database"] = f"❌ Error: {str(e)[:80]}"
    return response


# -----------------------------
# Employees
# -----------------------------

class EmployeeCreate(Employee):
    pass


@app.post("/employees")
def create_employee(payload: EmployeeCreate):
    emp_id = create_document("employee", payload)
    # Return the created resource in a simple form
    created = payload.model_dump()
    created["id"] = emp_id
    return created


@app.get("/employees")
def list_employees() -> List[dict]:
    if db is None:
        return []
    docs = get_documents("employee")
    return [serialize_doc(d) for d in docs]


# -----------------------------
# Time Entries
# -----------------------------

class TimeEntryCreate(TimeEntry):
    pass


@app.post("/time-entries")
def create_time_entry(payload: TimeEntryCreate):
    entry_id = create_document("timeentry", payload)
    created = payload.model_dump()
    created["id"] = entry_id
    return created


@app.get("/time-entries")
def list_time_entries(
    employee_id: Optional[str] = None,
    start: Optional[str] = Query(default=None, description="Inclusive start date YYYY-MM-DD"),
    end: Optional[str] = Query(default=None, description="Inclusive end date YYYY-MM-DD"),
) -> List[dict]:
    if db is None:
        return []
    filt: dict = {}
    if employee_id:
        filt["employee_id"] = employee_id
    # We store date as string 'YYYY-MM-DD' for simplicity and portability
    if start and end:
        filt["date"] = {"$gte": start, "$lte": end}
    elif start:
        filt["date"] = {"$gte": start}
    elif end:
        filt["date"] = {"$lte": end}
    docs = get_documents("timeentry", filt)
    return [serialize_doc(d) for d in docs]


# -----------------------------
# Org Settings
# -----------------------------

class OrgSettingsUpdate(OrgSettings):
    pass


@app.get("/settings")
def read_settings() -> dict:
    return get_org_settings().model_dump()


@app.post("/settings")
def upsert_settings(payload: OrgSettingsUpdate):
    if db is None:
        # Return what would be stored
        return payload.model_dump()
    existing = db.orgsettings.find_one({})
    if existing:
        db.orgsettings.update_one({"_id": existing["_id"]}, {"$set": payload.model_dump()})
        doc = db.orgsettings.find_one({"_id": existing["_id"]})
    else:
        _id = create_document("orgsettings", payload)
        doc = db.orgsettings.find_one({"_id": ObjectId(_id)})
    return serialize_doc(doc)


# -----------------------------
# Payroll calculation
# -----------------------------

@app.post("/payrun", response_model=PayRun)
def generate_payrun(payload: PayRunRequest):
    settings = get_org_settings()

    # Determine target employees
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    if payload.employee_ids:
        emps = list(db.employee.find({"_id": {"$in": [ObjectId(eid) for eid in payload.employee_ids]}}))
    else:
        emps = list(db.employee.find({"active": True}))

    if not emps:
        raise HTTPException(status_code=400, detail="No employees found")

    # Collect entries per employee within period (dates stored as strings)
    lines: List[PayRunLine] = []
    total_gross = 0.0
    total_tax = 0.0
    total_net = 0.0
    total_ag = 0.0

    start_s = payload.period_start.isoformat()
    end_s = payload.period_end.isoformat()

    for emp in emps:
        emp_id = str(emp["_id"])
        emp_name = emp.get("full_name")
        base_rate = float(emp.get("hourly_rate", 0))
        tax_percent = float(emp.get("tax_table_percent", settings.default_tax_percent))

        entries = list(db.timeentry.find({
            "employee_id": emp_id,
            "date": {"$gte": start_s, "$lte": end_s}
        }))

        hours_total = 0.0
        gross = 0.0
        for e in entries:
            hours = float(e.get("hours", 0.0))
            multiplier = float(e.get("overtime_multiplier", 1.0))
            line_amount = hours * base_rate * multiplier
            hours_total += hours
            gross += line_amount

        vac_amt = 0.0
        if payload.include_vacation_supplement:
            vac_percent = float(emp.get("vacation_supplement_percent", settings.vacation_supplement_percent))
            vac_amt = gross * (vac_percent / 100.0)

        gross_total = gross + vac_amt
        tax = gross_total * (tax_percent / 100.0)
        net = gross_total - tax
        ag = gross_total * (settings.employer_contribution_percent / 100.0)

        total_gross += gross_total
        total_tax += tax
        total_net += net
        total_ag += ag

        lines.append(PayRunLine(
            employee_id=emp_id,
            employee_name=emp_name,
            hours=round(hours_total, 2),
            base_rate=round(base_rate, 2),
            gross_amount=round(gross_total, 2),
            vacation_supplement_amount=round(vac_amt, 2),
            tax_withheld=round(tax, 2),
            net_pay=round(net, 2),
            employer_contribution=round(ag, 2)
        ))

    payrun = PayRun(
        period_start=payload.period_start,
        period_end=payload.period_end,
        lines=lines,
        total_gross=round(total_gross, 2),
        total_tax=round(total_tax, 2),
        total_net=round(total_net, 2),
        total_employer_contribution=round(total_ag, 2)
    )

    return payrun


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)

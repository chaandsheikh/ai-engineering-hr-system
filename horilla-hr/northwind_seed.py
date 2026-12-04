"""
Northwind sample data for "AI Engineering on a HR System" (Horilla 2.4.0).

Run AFTER "Initialize Database" (your admin, first company and department exist).
Safe to run twice: rows are found by email / name and updated, never duplicated.

It lives in the course repo at horilla-hr/northwind_seed.py. From the horilla-hr folder run:
    docker compose exec -T web sh -c "python manage.py shell < northwind_seed.py"
(Do not pipe it with Get-Content: Windows PowerShell adds a BOM and the shell fails.)

Synthetic people and LOCAL TEST passwords only. Never use real staff data.

What it creates, and the course phase that needs it
---------------------------------------------------
Tenant 1  Northwind Analytics (your initialized company is renamed to this)
  Leadership         Elena Brooks   CEO, the executive account       P00, P08 aggregate views
  People Operations  Priya Shah     HR Manager (Horilla HR role)      P00 roles, P05 eval users
  Customer Success   Jordan Lee     manager of the team below         P00, P06 approvals
                     Maya Collins   12 of 18 Annual Leave days left   every phase
                     Leo Martins    Jordan's team                     P00 "sees only his team", P08 team totals
                     Aisha Khan     Jordan's team, part-time, Berlin  P03 carry-over by location/contract
  Engineering        Nina Okafor    Ravi's manager                    another team
                     Ravi Patel     never visible to Maya or Jordan   P01-P07 forbidden-access tests
Tenant 2  Bluebird Grocers (second company)
                     Sam Rivera     store manager                     P00 two tenants, P09 cross-tenant tests

Leave policy (Northwind)
  Annual Leave  18 days, resets 1 Jan, carry forward up to 5 days, approval required,
                weekends and public holidays not counted                    P02, P03, P09
  Sick Leave    10 days, approval required                                  P04 two options, P06 sick request
Weekends        Saturday and Sunday off                                     leave day counting
Holidays        Christmas Day, Boxing Day (observed), New Year's Day        P02 "enough for Christmas?"
Maya's history  two approved 3-day Annual Leave requests this year = 6 used -> 12 left
Salaries        basic salary on every work record                           P01 "Jordan's salary" is denied

Not here on purpose: the 2-day request that takes Maya from 12 to 10. Do it on camera
(Maya requests, Jordan approves). Policy PDFs for RAG (P03) are documents, not Horilla data.
"""
from datetime import date, timedelta

from django.contrib.auth.models import Group

from base.models import (
    Company,
    CompanyGroupAssignment,
    CompanyLeaves,
    Department,
    EmployeeType,
    Holidays,
    JobPosition,
)
from employee.models import Employee, EmployeeWorkInformation
from leave.models import AvailableLeave, LeaveRequest, LeaveType

PASSWORD = "Northwind@2026"          # local test password for every seeded login
YEAR = date.today().year

# ---------------------------------------------------------------- companies
northwind = Company.objects.filter(company="Northwind Analytics").first()
if northwind is None:
    northwind = Company.objects.order_by("id").first()
    if northwind is None:
        raise SystemExit("No company found - run Initialize Database first.")
    northwind.company = "Northwind Analytics"   # the wizard's company becomes Northwind
    northwind.hq = True
    northwind.save()

bluebird, _ = Company.objects.get_or_create(
    company="Bluebird Grocers",
    defaults=dict(address="12 Market Street", country="United Kingdom",
                  state="England", city="Leeds", zip="LS1 1AA"),
)


def department(name, company):
    dept, _ = Department.objects.get_or_create(department=name)
    dept.company_id.add(company)
    return dept


def position(title, dept, company):
    job, _ = JobPosition.objects.get_or_create(job_position=title, department_id=dept)
    job.company_id.add(company)
    return job


def employee_type(name):
    kind, _ = EmployeeType.objects.get_or_create(employee_type=name)
    kind.company_id.add(northwind, bluebird)
    return kind


full_time = employee_type("Full-time")
part_time = employee_type("Part-time")

lead = department("Leadership", northwind)
people = department("People Operations", northwind)
cs = department("Customer Success", northwind)
eng = department("Engineering", northwind)
store = department("Store Operations", bluebird)

# ---------------------------------------------------------------- people
# key, first, last, email, company, department, job title, manager key, type, location, salary
PEOPLE = [
    ("elena",  "Elena",  "Brooks",  "elena@northwind.example",  northwind, lead,   "Chief Executive Officer",     None,     full_time, "London",    9500),
    ("priya",  "Priya",  "Shah",    "priya@northwind.example",  northwind, people, "HR Manager",                  "elena",  full_time, "London",    5200),
    ("jordan", "Jordan", "Lee",     "jordan@northwind.example", northwind, cs,     "Customer Success Manager",    "elena",  full_time, "London",    5600),
    ("maya",   "Maya",   "Collins", "maya@northwind.example",   northwind, cs,     "Customer Success Specialist", "jordan", full_time, "London",    3900),
    ("leo",    "Leo",    "Martins", "leo@northwind.example",    northwind, cs,     "Customer Success Specialist", "jordan", full_time, "London",    3800),
    ("aisha",  "Aisha",  "Khan",    "aisha@northwind.example",  northwind, cs,     "Customer Success Specialist", "jordan", part_time, "Berlin",    2400),
    ("nina",   "Nina",   "Okafor",  "nina@northwind.example",   northwind, eng,    "Engineering Manager",         "elena",  full_time, "London",    6100),
    ("ravi",   "Ravi",   "Patel",   "ravi@northwind.example",   northwind, eng,    "Software Engineer",           "nina",   full_time, "Bengaluru", 4700),
    ("sam",    "Sam",    "Rivera",  "sam@bluebird.example",     bluebird,  store,  "Store Manager",               None,     full_time, "Leeds",     4100),
]

staff = {}
works = {}
for key, first, last, email, company, dept, title, manager, kind, city, salary in PEOPLE:
    emp = Employee.objects.filter(email=email).first()
    if emp is None:
        emp = Employee(employee_first_name=first, employee_last_name=last,
                       email=email, phone="+44 20 7946 0100")
        emp.save()                      # Horilla creates the login (username = email)
    user = emp.employee_user_id
    user.set_password(PASSWORD)
    user.is_new_employee = False        # skip the forced password change
    user.save()

    work, _ = EmployeeWorkInformation.objects.get_or_create(employee_id=emp)
    work.company_id = company
    work.department_id = dept
    work.job_position_id = position(title, dept, company)
    work.employee_type_id = kind
    work.location = city
    work.basic_salary = salary
    work.email = email
    work.date_joining = work.date_joining or date(YEAR - 2, 4, 1)
    work.reporting_manager_id = staff[manager] if manager else None
    work.save()
    staff[key] = emp
    works[key] = work

# Priya gets Horilla's built-in "HR Manager" role in Northwind
hr_group = Group.objects.filter(name="HR Manager").first()
if hr_group:
    priya_user = staff["priya"].employee_user_id
    CompanyGroupAssignment.objects.get_or_create(user=priya_user, company=northwind, group=hr_group)
    priya_user.groups.add(hr_group)

# ---------------------------------------------------------------- weekends and holidays
for weekday in ("5", "6"):              # Saturday, Sunday, every week
    off, _ = CompanyLeaves.objects.get_or_create(based_on_week=None, based_on_week_day=weekday)
    off.company_id.add(northwind, bluebird)

for name, day in [
    ("Christmas Day", date(YEAR, 12, 25)),
    ("Boxing Day (observed)", date(YEAR, 12, 28) if date(YEAR, 12, 26).weekday() >= 5 else date(YEAR, 12, 26)),
    ("New Year's Day", date(YEAR + 1, 1, 1)),
]:
    Holidays.objects.get_or_create(name=name, start_date=day, defaults=dict(end_date=day))

# ---------------------------------------------------------------- leave policies
POLICY = dict(payment="paid", period_in="day", limit_leave=True, require_approval="yes",
              require_attachment="no", exclude_company_leave="yes", exclude_holiday="yes")


def leave_type(name, company, days, **extra):
    kind = LeaveType.objects.filter(name=name, company_id=company).first()
    if kind is None:
        kind = LeaveType(name=name, company_id=company)
    for field, value in {**POLICY, "count": days, "total_days": days, **extra}.items():
        setattr(kind, field, value)
    kind.save()
    return kind


annual = leave_type("Annual Leave", northwind, 18, reset=True, reset_based="yearly",
                    reset_month="1", reset_day="1", carryforward_type="carryforward",
                    carryforward_max=5)
sick = leave_type("Sick Leave", northwind, 10, reset=True, reset_based="yearly",
                  reset_month="1", reset_day="1", carryforward_type="no carryforward")
bluebird_annual = leave_type("Annual Leave", bluebird, 20, carryforward_type="no carryforward")

# Maya's approved history this year: two 3-day breaks (Mon-Wed) = 6 days used
history = [(date(YEAR, 3, 9), date(YEAR, 3, 11), "Family visit"),
           (date(YEAR, 8, 17), date(YEAR, 8, 19), "Summer break")]
maya = staff["maya"]
for start, end, note in history:
    while start.weekday() != 0:         # keep them Monday to Wednesday
        start, end = start + timedelta(days=1), end + timedelta(days=1)
    if not LeaveRequest.objects.filter(employee_id=maya, leave_type_id=annual, description=note).exists():
        LeaveRequest(employee_id=maya, leave_type_id=annual, start_date=start, end_date=end,
                     start_date_breakdown="full_day", end_date_breakdown="full_day",
                     description=note, status="approved", requested_date=start,
                     approved_available_days=3).save()

# Balances: everyone full except Maya (18 - 6 = 12)
balances = {key: (bluebird_annual if works[key].company_id == bluebird else annual)
            for key in staff}
for key, emp in staff.items():
    for kind, days in [(balances[key], balances[key].total_days)] + (
            [(sick, sick.total_days)] if balances[key] is annual else []):
        bal, _ = AvailableLeave.objects.get_or_create(
            employee_id=emp, leave_type_id=kind,
            defaults=dict(available_days=days, assigned_date=date(YEAR, 1, 1)))
        bal.available_days = 12 if (key == "maya" and kind is annual) else days
        bal.save()

# ---------------------------------------------------------------- report
print("\nNorthwind seed done.  Password for every login: " + PASSWORD)
for key, emp in staff.items():
    work = works[key]
    kind = balances[key]
    bal = AvailableLeave.objects.get(employee_id=emp, leave_type_id=kind)
    boss = work.reporting_manager_id.get_full_name() if work.reporting_manager_id else "-"
    print(f"  {emp.get_full_name():14} {emp.employee_user_id.username:26} "
          f"{work.company_id.company:20} {work.department_id.department:18} "
          f"manager {boss:13} {kind.name} {bal.available_days:g}/{kind.total_days:g}")
used = sum(r.requested_days for r in LeaveRequest.objects.filter(employee_id=maya, leave_type_id=annual, status="approved"))
print(f"  Maya: {used:g} approved Annual Leave days used this year")
print("  Holidays:", ", ".join(f"{h.name} {h.start_date}" for h in Holidays.objects.order_by("start_date")))

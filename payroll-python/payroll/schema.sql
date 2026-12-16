-- MFI Staff Management: SQLite schema.
-- Mirrors the tables of the original Payroll.mdb (Access) with clearer names.
-- Periods are stored as 'YYYY-MM'.

CREATE TABLE IF NOT EXISTS company (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    name        TEXT NOT NULL DEFAULT 'My Company',
    address     TEXT, email TEXT, telephone TEXT, mobile TEXT, fax TEXT,
    business    TEXT,
    pin         TEXT, nssf_no TEXT, nhif_no TEXT
);

-- "Monthly Constants" in the original.
CREATE TABLE IF NOT EXISTS settings (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    year             INTEGER NOT NULL,
    month            INTEGER NOT NULL,
    nssf_rate        REAL NOT NULL DEFAULT 5,      -- % of gross
    max_nssf         REAL NOT NULL DEFAULT 200,    -- monthly cap
    pension_perc     REAL NOT NULL DEFAULT 30,     -- max pension relief, % of gross
    max_pension      REAL NOT NULL DEFAULT 20000,  -- max pension relief, amount
    std_loan_int     REAL NOT NULL DEFAULT 8,      -- prescribed rate for low-interest loan benefit, % p.a.
    monthly_hrs      REAL NOT NULL DEFAULT 195,
    daily_casual_hrs REAL NOT NULL DEFAULT 8,
    mpr              REAL NOT NULL DEFAULT 1162,   -- monthly personal relief
    max_hosp         REAL NOT NULL DEFAULT 4000,   -- home ownership savings plan cap
    max_ooi          REAL NOT NULL DEFAULT 8333,   -- owner-occupier interest cap
    insurance_rate   REAL NOT NULL DEFAULT 15,     -- insurance relief, % of premiums
    max_insurance    REAL NOT NULL DEFAULT 3000,   -- insurance relief cap per month
    nssf_tier1_limit REAL NOT NULL DEFAULT 0,      -- NSSF lower earnings limit (0 = flat rate with max_nssf)
    nssf_tier2_limit REAL NOT NULL DEFAULT 0,      -- NSSF upper earnings limit
    shif_rate        REAL NOT NULL DEFAULT 0,      -- SHIF % of gross (0 = use the NHIF band table)
    shif_min         REAL NOT NULL DEFAULT 0,      -- SHIF minimum a month
    housing_levy_rate REAL NOT NULL DEFAULT 0,     -- Affordable Housing Levy % of gross (employee; employer matches)
    round_down       INTEGER NOT NULL DEFAULT 0,   -- 1 = round taxable pay and tax down to the shilling (old method)
    levy_gl          TEXT,
    usd_rate         REAL NOT NULL DEFAULT 0,      -- KES per USD, for staff paid in US dollars
    paye_gl TEXT, nssf_gl TEXT, nhif_gl TEXT, pension_gl TEXT, net_gl TEXT,
    gross_gl TEXT, house_gl TEXT, overdrawn_gl TEXT
);

CREATE TABLE IF NOT EXISTS paye_rates (
    id INTEGER PRIMARY KEY, band_from REAL NOT NULL, band_to REAL NOT NULL, rate REAL NOT NULL
);
-- Rates of the five previous years, used to tax gratuity spread over past years.
CREATE TABLE IF NOT EXISTS paye_rates_history (
    id INTEGER PRIMARY KEY, years_back INTEGER NOT NULL,
    band_from REAL NOT NULL, band_to REAL NOT NULL, rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mpr_history (
    years_back INTEGER PRIMARY KEY, rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS nhif_rates (
    id INTEGER PRIMARY KEY, band_from REAL NOT NULL, band_to REAL NOT NULL, amount REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (code TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sections (code TEXT PRIMARY KEY, description TEXT NOT NULL, department TEXT);
CREATE TABLE IF NOT EXISTS subsections (code TEXT PRIMARY KEY, description TEXT NOT NULL, section TEXT);
CREATE TABLE IF NOT EXISTS positions (code TEXT PRIMARY KEY, description TEXT NOT NULL, reports_to TEXT);
CREATE TABLE IF NOT EXISTS grades (
    code TEXT PRIMARY KEY, description TEXT NOT NULL, lower_basic REAL DEFAULT 0, upper_basic REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS leave_types (
    code TEXT PRIMARY KEY, description TEXT NOT NULL, days REAL DEFAULT 21,
    saturday INTEGER DEFAULT 0, sunday INTEGER DEFAULT 0, holiday INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS districts (code TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ethnic_groups (code TEXT PRIMARY KEY, description TEXT NOT NULL);

-- Earnings and deductions ("ED Setup").
-- category: E earning, D deduction, L loan, S savings, M lump sum
-- input_type: K amount, H hours/units x hourly rate x ratio, R rate % of basic pay
CREATE TABLE IF NOT EXISTS ed_types (
    ed_no       INTEGER PRIMARY KEY,
    description TEXT NOT NULL,
    category    TEXT NOT NULL DEFAULT 'E',
    input_type  TEXT NOT NULL DEFAULT 'K',
    taxable     INTEGER NOT NULL DEFAULT 1,
    constant    INTEGER NOT NULL DEFAULT 1,
    ratio       REAL NOT NULL DEFAULT 0,   -- hours multiplier, loan interest % p.a., or default rate
    gl_code     TEXT,
    no_levy     INTEGER NOT NULL DEFAULT 0, -- 1 = left out of the Housing Levy base
    no_shif     INTEGER NOT NULL DEFAULT 0  -- 1 = left out of the SHIF base
);

CREATE TABLE IF NOT EXISTS benefit_types (
    code TEXT PRIMARY KEY, description TEXT NOT NULL,
    default_amount REAL DEFAULT 0, gl_code TEXT, carry_forward INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pension_schemes (
    code TEXT PRIMARY KEY, description TEXT NOT NULL,
    emp_rate REAL DEFAULT 0, company_rate REAL DEFAULT 0,
    max_employee REAL DEFAULT 0, max_company REAL DEFAULT 0,
    basis TEXT DEFAULT 'Basic Pay'   -- Gross Pay | Basic Pay | Basic Pay + House Allowance
);

CREATE TABLE IF NOT EXISTS bank_codes (
    bank_ref TEXT PRIMARY KEY, name TEXT NOT NULL, branch TEXT, address TEXT, sfi_code TEXT
);

CREATE TABLE IF NOT EXISTS employees (
    emp_no           TEXT PRIMARY KEY,
    first_name       TEXT NOT NULL,
    middle_name      TEXT,
    surname          TEXT NOT NULL,
    sex              TEXT, marital_status TEXT, date_of_birth TEXT,
    nationality      TEXT, id_no TEXT, passport_no TEXT, ethnic_group TEXT, district TEXT,
    spouse           TEXT, next_of_kin TEXT,
    telephone        TEXT, mobile TEXT, postal_address TEXT, home_address TEXT,
    department       TEXT, section TEXT, subsection TEXT, position TEXT, grade TEXT,
    category         TEXT NOT NULL DEFAULT 'Permanent',   -- Permanent | Management | Casual/Contract
    leave_code       TEXT, gl_code TEXT,
    employment_date  TEXT,
    terminated       INTEGER NOT NULL DEFAULT 0,
    termination_date TEXT,
    pin_no TEXT, nssf_no TEXT, nhif_no TEXT, pension_no TEXT,
    payment_type     TEXT NOT NULL DEFAULT 'Bank',        -- Cash | Bank | Cheque
    currency         TEXT NOT NULL DEFAULT 'KES',         -- KES | USD: the currency pay entries are made in
    bank_ref TEXT, bank_account TEXT,
    pays_paye        INTEGER NOT NULL DEFAULT 1,
    pays_nssf        INTEGER NOT NULL DEFAULT 1,
    pays_nhif        INTEGER NOT NULL DEFAULT 1,   -- SHIF, or NHIF under the old rules
    pays_housing_levy INTEGER NOT NULL DEFAULT 1,
    gets_mpr         INTEGER NOT NULL DEFAULT 1,
    pensionable      INTEGER NOT NULL DEFAULT 0,
    pension_code     TEXT,
    insurance_relief INTEGER NOT NULL DEFAULT 0,
    annual_premiums  REAL DEFAULT 0,
    housing_relief_type TEXT,          -- HOSP | OOI | blank
    housing_relief_amt  REAL DEFAULT 0,
    housed           INTEGER NOT NULL DEFAULT 0,
    agriculture_emp  INTEGER NOT NULL DEFAULT 0,
    company_rent     REAL DEFAULT 0,   -- rent paid / market value of housing provided
    employee_rent    REAL DEFAULT 0,   -- rent recovered from the employee
    monthly_hours    REAL DEFAULT 0,   -- 0 = use the company constant
    daily_rate       REAL DEFAULT 0,
    overdrawn_bfwd   REAL NOT NULL DEFAULT 0
);

-- Current-period entries ("Transaction Entries").
CREATE TABLE IF NOT EXISTS transactions (
    id       INTEGER PRIMARY KEY,
    emp_no   TEXT NOT NULL REFERENCES employees(emp_no) ON UPDATE CASCADE ON DELETE CASCADE,
    period   TEXT NOT NULL,
    ed_no    INTEGER NOT NULL REFERENCES ed_types(ed_no),
    amount   REAL NOT NULL DEFAULT 0,  -- K: amount; L/S: instalment
    units    REAL NOT NULL DEFAULT 0,  -- H: hours; R: rate %
    balance  REAL NOT NULL DEFAULT 0,  -- L: outstanding balance; S: savings to date
    constant INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_tx_period ON transactions(period, emp_no);

CREATE TABLE IF NOT EXISTS transactions_archive (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, period TEXT NOT NULL, ed_no INTEGER NOT NULL,
    amount REAL, units REAL, balance REAL, interest REAL, computed REAL, constant INTEGER
);
CREATE INDEX IF NOT EXISTS ix_txa_period ON transactions_archive(period, emp_no);

CREATE TABLE IF NOT EXISTS monthly_benefits (
    id INTEGER PRIMARY KEY,
    emp_no TEXT NOT NULL REFERENCES employees(emp_no) ON UPDATE CASCADE ON DELETE CASCADE,
    period TEXT NOT NULL, code TEXT NOT NULL REFERENCES benefit_types(code), amount REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS gratuity (
    id INTEGER PRIMARY KEY,
    emp_no TEXT NOT NULL REFERENCES employees(emp_no) ON UPDATE CASCADE ON DELETE CASCADE,
    period TEXT NOT NULL, ed_no INTEGER NOT NULL, amount REAL NOT NULL, years INTEGER NOT NULL,
    detail TEXT,              -- JSON: per-year earnings, PAYE paid, new tax
    total_tax REAL NOT NULL, net_amount REAL NOT NULL
);

-- One row per employee per processed period ("Tax Details"): feeds P9A, P10 and statutory lists.
CREATE TABLE IF NOT EXISTS payroll_results (
    period TEXT NOT NULL, emp_no TEXT NOT NULL,
    basic REAL, house_allowance REAL, gross REAL, taxable_earnings REAL,
    benefits REAL, loan_benefit REAL, housing REAL,
    nssf REAL, pension REAL, company_pension REAL, pension_relief REAL, housing_relief REAL,
    taxable REAL, tax_charged REAL, mpr REAL, insurance_relief REAL, paye REAL,
    nhif REAL, housing_levy REAL DEFAULT 0, nssf_tier1 REAL DEFAULT 0, nssf_tier2 REAL DEFAULT 0,
    other_deductions REAL, total_deductions REAL, net_pay REAL,
    overdrawn_cfwd REAL DEFAULT 0, hours REAL,
    currency TEXT DEFAULT 'KES', fx_rate REAL DEFAULT 1, net_pay_fx REAL,
    closed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (period, emp_no)
);

CREATE TABLE IF NOT EXISTS payslip_lines (
    id INTEGER PRIMARY KEY, period TEXT NOT NULL, emp_no TEXT NOT NULL,
    line_no INTEGER NOT NULL, section TEXT NOT NULL, ed_no INTEGER,
    description TEXT NOT NULL, amount REAL, balance REAL, gl_code TEXT
);
CREATE INDEX IF NOT EXISTS ix_slip ON payslip_lines(period, emp_no);

CREATE TABLE IF NOT EXISTS tax_payments (
    id INTEGER PRIMARY KEY, period TEXT NOT NULL, paid_on TEXT, cheque_no TEXT, bank TEXT, amount REAL
);

CREATE TABLE IF NOT EXISTS security_categories (code TEXT PRIMARY KEY, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    code TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL, category TEXT NOT NULL REFERENCES security_categories(code)
);
CREATE TABLE IF NOT EXISTS permissions (
    category TEXT NOT NULL, permission TEXT NOT NULL, allowed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (category, permission)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    user TEXT, action TEXT NOT NULL, emp_no TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS logins (
    id INTEGER PRIMARY KEY, user TEXT NOT NULL,
    login_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), logout_at TEXT
);

-- Staff self-service (added with the HR modules)
CREATE TABLE IF NOT EXISTS next_of_kin (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, name TEXT NOT NULL, relationship TEXT NOT NULL,
    phone TEXT, email TEXT, is_emergency INTEGER NOT NULL DEFAULT 1, is_beneficiary INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_nok ON next_of_kin(emp_no);

-- Leave (added with the HR modules). leave_types above stays the annual-leave scheme an employee is on.
CREATE TABLE IF NOT EXISTS leave_kinds (
    code TEXT PRIMARY KEY, name TEXT NOT NULL,
    days_per_year REAL NOT NULL DEFAULT 0,       -- full-pay days a year (annual: unless the staff member's scheme says otherwise)
    half_pay_days REAL NOT NULL DEFAULT 0,       -- further days a year on half pay (sick leave)
    count_mode TEXT NOT NULL DEFAULT 'working',  -- working | calendar
    gender TEXT,                                 -- F | M | blank for everyone
    carry_over_max REAL NOT NULL DEFAULT 0,      -- days that may move to next year
    max_per_request REAL NOT NULL DEFAULT 0,     -- 0 = no limit
    needs_hr INTEGER NOT NULL DEFAULT 0,         -- HR approves after the manager
    document_after REAL NOT NULL DEFAULT 0,      -- a document is needed for requests longer than this (0 = never)
    paid INTEGER NOT NULL DEFAULT 1,             -- 0 = unpaid: the days are deducted in the payroll
    annual INTEGER NOT NULL DEFAULT 0,           -- 1 = annual leave: pro-rated in the year someone joins
    active INTEGER NOT NULL DEFAULT 1, sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS public_holidays (holiday_date TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leave_requests (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, kind TEXT NOT NULL,
    start_date TEXT NOT NULL, end_date TEXT NOT NULL, days REAL NOT NULL,
    reason TEXT, relief_emp TEXT, document TEXT,
    status TEXT NOT NULL,                        -- PENDING_MANAGER | PENDING_HR | APPROVED | DECLINED | CANCELLED
    approver_no TEXT,                            -- the manager asked to approve
    manager_by TEXT, manager_at TEXT, manager_note TEXT,
    hr_by TEXT, hr_at TEXT, hr_note TEXT,
    created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_leave_emp ON leave_requests(emp_no, start_date);
CREATE TABLE IF NOT EXISTS leave_adjustments (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, kind TEXT NOT NULL, year INTEGER NOT NULL,
    days REAL NOT NULL, reason TEXT NOT NULL, by_user TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS leave_payroll (
    id INTEGER PRIMARY KEY, period TEXT NOT NULL, emp_no TEXT NOT NULL, request_id INTEGER,
    days REAL NOT NULL, pay_factor REAL NOT NULL, amount REAL NOT NULL, ed_no INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS leave_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), deduction_ed INTEGER, days_divisor REAL NOT NULL DEFAULT 22
);

-- Evaluation (performance reviews)
CREATE TABLE IF NOT EXISTS review_cycles (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
    self_due TEXT, manager_due TEXT,
    goals_weight REAL NOT NULL DEFAULT 50,          -- % of the final score from goals; the rest from the competencies
    status TEXT NOT NULL DEFAULT 'OPEN',            -- OPEN | CLOSED
    created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), closed_at TEXT
);
CREATE TABLE IF NOT EXISTS review_criteria (
    id INTEGER PRIMARY KEY, cycle_id INTEGER NOT NULL REFERENCES review_cycles(id) ON DELETE CASCADE,
    title TEXT NOT NULL, description TEXT, weight REAL NOT NULL DEFAULT 1, sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY, cycle_id INTEGER NOT NULL REFERENCES review_cycles(id) ON DELETE CASCADE,
    emp_no TEXT NOT NULL, reviewer_no TEXT,
    status TEXT NOT NULL DEFAULT 'SELF_REVIEW',     -- SELF_REVIEW | MANAGER_REVIEW | COMPLETED
    self_comments TEXT, self_submitted_at TEXT, self_skipped_by TEXT,
    strengths TEXT, improvements TEXT, development_plan TEXT, recommendation TEXT, manager_comments TEXT,
    manager_by TEXT, completed_at TEXT,
    competency_score REAL, goals_score REAL, final_score REAL, rating TEXT,
    ack_at TEXT, ack_comments TEXT, hr_comments TEXT,
    UNIQUE (cycle_id, emp_no)
);
CREATE TABLE IF NOT EXISTS review_scores (
    review_id INTEGER NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    criterion_id INTEGER NOT NULL REFERENCES review_criteria(id) ON DELETE CASCADE,
    self_score INTEGER, manager_score INTEGER, self_note TEXT, manager_note TEXT,
    PRIMARY KEY (review_id, criterion_id)
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY, review_id INTEGER NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    title TEXT NOT NULL, measure TEXT, weight REAL NOT NULL DEFAULT 0, due_on TEXT,
    progress INTEGER NOT NULL DEFAULT 0, self_score INTEGER, manager_score INTEGER, self_note TEXT, manager_note TEXT,
    created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Staff documents and profile change requests
CREATE TABLE IF NOT EXISTS staff_documents (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, doc_type TEXT NOT NULL, title TEXT,
    file_name TEXT NOT NULL, stored TEXT NOT NULL, size_bytes INTEGER,
    issued_on TEXT, expires_on TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',      -- PENDING | VERIFIED | REJECTED
    hr_only INTEGER NOT NULL DEFAULT 0,          -- hidden from the staff member
    note TEXT, uploaded_by TEXT, verified_by TEXT, verified_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_docs_emp ON staff_documents(emp_no);
CREATE TABLE IF NOT EXISTS profile_changes (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, field TEXT NOT NULL, old_value TEXT, new_value TEXT,
    reason TEXT, document_id INTEGER,
    status TEXT NOT NULL DEFAULT 'PENDING',      -- PENDING | APPROVED | DECLINED | CANCELLED
    decided_by TEXT, decided_at TEXT, note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Salary advances, staff loans and IOUs
CREATE TABLE IF NOT EXISTS loan_products (
    code TEXT PRIMARY KEY, name TEXT NOT NULL,
    kind TEXT NOT NULL,                      -- ADVANCE | LOAN | IOU
    ed_no INTEGER,                           -- the payroll ED it is recovered through (loans: an L ED, its ratio is the interest)
    max_months INTEGER NOT NULL DEFAULT 1,
    max_times_gross REAL NOT NULL DEFAULT 0, -- loans: most it can be, as times monthly gross pay (0 = no limit)
    max_share_net REAL NOT NULL DEFAULT 0,   -- advances: most it can be, as a share of net pay (0 = no limit)
    every_months INTEGER NOT NULL DEFAULT 0, -- advances: at most once in this many months (0 = no limit)
    note TEXT, active INTEGER NOT NULL DEFAULT 1, sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS loan_requests (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, product TEXT NOT NULL,
    amount REAL NOT NULL, months INTEGER NOT NULL DEFAULT 1, instalment REAL NOT NULL,
    purpose TEXT, guarantor TEXT, needed_on TEXT, settle_by TEXT,
    status TEXT NOT NULL,                    -- PENDING_MANAGER | PENDING_HR | APPROVED | RUNNING | SETTLING | CLOSED | DECLINED | CANCELLED
    approver_no TEXT, manager_by TEXT, manager_at TEXT, manager_note TEXT,
    hr_by TEXT, hr_at TEXT, hr_note TEXT,
    posted_period TEXT, posted_ed INTEGER,
    spent REAL, returned REAL, settled_at TEXT, recovered REAL,
    created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_loans_emp ON loan_requests(emp_no);

-- Recruitment: a manager asks for a post, HR approves it as a vacancy, candidates go through stages, the one hired
-- becomes a staff record with an onboarding checklist.
CREATE TABLE IF NOT EXISTS vacancies (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL,
    department TEXT, section TEXT, position TEXT, grade TEXT,
    category TEXT NOT NULL DEFAULT 'Permanent', openings INTEGER NOT NULL DEFAULT 1,
    reason TEXT NOT NULL DEFAULT 'New post',          -- New post | Replacement
    replaces TEXT,                                    -- the staff number of whoever left
    salary_min REAL, salary_max REAL, location TEXT,
    description TEXT, requirements TEXT, justification TEXT,
    closing_date TEXT, internal INTEGER NOT NULL DEFAULT 1,  -- shown to staff on the internal jobs board
    status TEXT NOT NULL,              -- PENDING | OPEN | ON_HOLD | FILLED | CLOSED | DECLINED
    hiring_manager TEXT,               -- the staff number of the manager the post reports to
    requested_by TEXT, hr_by TEXT, hr_at TEXT, hr_note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY, vacancy_id INTEGER NOT NULL REFERENCES vacancies(id) ON DELETE CASCADE,
    first_name TEXT NOT NULL, surname TEXT NOT NULL, email TEXT, phone TEXT, id_no TEXT, sex TEXT,
    source TEXT NOT NULL DEFAULT 'Advert',            -- Advert | Referral | Internal | Agency | Walk-in | Other
    referred_by TEXT, emp_no TEXT,                    -- internal applicant's own staff number, or the hire's new one
    current_employer TEXT, expected_salary REAL, notice TEXT,
    cv_name TEXT, cv_stored TEXT,
    stage TEXT NOT NULL DEFAULT 'APPLIED',  -- APPLIED | SCREENING | SHORTLISTED | INTERVIEW | OFFER | HIRED | REJECTED | WITHDRAWN
    notes TEXT, reject_reason TEXT,
    offer_salary REAL, offer_start TEXT, offer_status TEXT, offer_at TEXT,  -- offer_status: MADE | ACCEPTED | DECLINED
    created_by TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    moved_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_cand_vac ON candidates(vacancy_id);
CREATE TABLE IF NOT EXISTS interviews (
    id INTEGER PRIMARY KEY, candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    at TEXT NOT NULL, mode TEXT NOT NULL DEFAULT 'In person', place TEXT, panel TEXT,
    status TEXT NOT NULL DEFAULT 'SCHEDULED',         -- SCHEDULED | DONE | CANCELLED
    score REAL, recommendation TEXT, feedback TEXT,   -- recommendation: Hire | Maybe | Do not hire
    feedback_by TEXT, feedback_at TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS onboarding_tasks (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, task TEXT NOT NULL, owner TEXT NOT NULL DEFAULT 'HR',
    due_on TEXT, done_at TEXT, done_by TEXT, sort INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_onb_emp ON onboarding_tasks(emp_no);

-- Attendance: staff clock in and out; HR keeps the register and corrects it.
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY, emp_no TEXT NOT NULL, day TEXT NOT NULL,
    time_in TEXT, time_out TEXT,                 -- HH:MM
    source TEXT NOT NULL DEFAULT 'Self',         -- Self | HR
    note TEXT, edited_by TEXT, edited_at TEXT,
    UNIQUE (emp_no, day)
);
CREATE TABLE IF NOT EXISTS attendance_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    start_time TEXT NOT NULL DEFAULT '08:00', end_time TEXT NOT NULL DEFAULT '17:00',
    grace_minutes INTEGER NOT NULL DEFAULT 15, saturday INTEGER NOT NULL DEFAULT 0
);

-- Policies: HR publishes, staff read and acknowledge.
CREATE TABLE IF NOT EXISTS policies (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'General',
    version TEXT, summary TEXT, file_name TEXT, stored TEXT,
    needs_ack INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1,
    published_by TEXT, published_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS policy_acks (
    policy_id INTEGER NOT NULL REFERENCES policies(id) ON DELETE CASCADE, emp_no TEXT NOT NULL,
    acked_at TEXT NOT NULL, PRIMARY KEY (policy_id, emp_no)
);

-- Community: announcements with likes and comments; birthdays and work anniversaries come from the staff records.
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY, title TEXT, body TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'News',           -- News | Event | Notice | Welcome
    pinned INTEGER NOT NULL DEFAULT 0, event_on TEXT,
    author TEXT, author_no TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS post_likes (post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    who TEXT NOT NULL, PRIMARY KEY (post_id, who));
CREATE TABLE IF NOT EXISTS post_comments (
    id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    who TEXT NOT NULL, who_name TEXT, body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Chat: one-to-one messages between staff.
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, sender TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), read_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_msg_pair ON messages(recipient, sender);

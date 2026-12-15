CREATE TABLE branches (
    branch_id text NOT NULL,
    name text NOT NULL,
    emirate text NOT NULL CHECK (emirate IN ('Abu Dhabi', 'Dubai', 'Sharjah', 'Ajman', 'Umm Al Quwain', 'Ras Al Khaimah', 'Fujairah')),
    PRIMARY KEY (branch_id)
);

CREATE TABLE users (
    user_id text NOT NULL,
    name text NOT NULL,
    role text NOT NULL CHECK (role IN ('l1_investigator', 'l2_investigator', 'quality_checker', 'mlro', 'branch_manager')),
    clearance text NOT NULL CHECK (clearance IN ('standard', 'restricted', 'mlro_only')),
    can_approve_close boolean NOT NULL,
    active boolean NOT NULL,
    PRIMARY KEY (user_id)
);

CREATE TABLE user_branches (
    user_id text NOT NULL,
    branch_id text NOT NULL,
    PRIMARY KEY (user_id, branch_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (branch_id) REFERENCES branches(branch_id)
);

CREATE TABLE customers (
    customer_id text NOT NULL,
    customer_type text NOT NULL CHECK (customer_type IN ('individual', 'business')),
    name_en text NOT NULL,
    name_ar text NOT NULL,
    id_number text NOT NULL,
    birth_or_incorporation_date date NOT NULL,
    country text NOT NULL,
    phone text NOT NULL,
    address text NOT NULL,
    emirate text NOT NULL CHECK (emirate IN ('Abu Dhabi', 'Dubai', 'Sharjah', 'Ajman', 'Umm Al Quwain', 'Ras Al Khaimah', 'Fujairah')),
    branch_id text NOT NULL,
    access_label text NOT NULL CHECK (access_label IN ('standard', 'restricted', 'mlro_only')),
    relationship_start date NOT NULL,
    relationship_end date,
    PRIMARY KEY (customer_id),
    FOREIGN KEY (branch_id) REFERENCES branches(branch_id)
);

CREATE TABLE user_conflicts (
    user_id text NOT NULL,
    customer_id text NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (user_id, customer_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE kyc_profiles (
    profile_id text NOT NULL,
    customer_id text NOT NULL,
    occupation text,
    business_activity text,
    annual_income_or_turnover_aed numeric(18,2) NOT NULL,
    source_of_funds text NOT NULL,
    risk_rating text NOT NULL CHECK (risk_rating IN ('low', 'medium', 'high')),
    risk_reason text NOT NULL,
    is_pep boolean NOT NULL,
    onboarding_notes text NOT NULL,
    valid_from date NOT NULL,
    valid_to date,
    PRIMARY KEY (profile_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE expected_activity (
    profile_id text NOT NULL,
    direction text NOT NULL CHECK (direction IN ('credit', 'debit')),
    channel text NOT NULL CHECK (channel IN ('cash_branch', 'cash_atm', 'transfer', 'wire', 'card', 'cheque')),
    country text NOT NULL,
    monthly_amount_aed numeric(18,2) NOT NULL,
    monthly_count integer NOT NULL,
    PRIMARY KEY (profile_id, direction, channel, country),
    FOREIGN KEY (profile_id) REFERENCES kyc_profiles(profile_id)
);

CREATE TABLE related_parties (
    party_id text NOT NULL,
    customer_id text NOT NULL,
    linked_customer_id text,
    name text NOT NULL,
    role text NOT NULL CHECK (role IN ('beneficial_owner', 'authorised_signatory', 'relative')),
    ownership_pct numeric(5,2),
    valid_from date NOT NULL,
    valid_to date,
    PRIMARY KEY (party_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (linked_customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE accounts (
    account_id text NOT NULL,
    customer_id text NOT NULL,
    iban text NOT NULL,
    account_type text NOT NULL CHECK (account_type IN ('current', 'savings')),
    currency text NOT NULL CHECK (currency IN ('AED')),
    status text NOT NULL CHECK (status IN ('active', 'closed')),
    opened_at date NOT NULL,
    closed_at date,
    opening_balance numeric(18,2) NOT NULL,
    PRIMARY KEY (account_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE transactions (
    transaction_id text NOT NULL,
    account_id text NOT NULL,
    booked_at timestamptz NOT NULL,
    direction text NOT NULL CHECK (direction IN ('credit', 'debit')),
    amount numeric(18,2) NOT NULL,
    currency text NOT NULL,
    amount_aed numeric(18,2) NOT NULL,
    channel text NOT NULL CHECK (channel IN ('cash_branch', 'cash_atm', 'transfer', 'wire', 'card', 'cheque')),
    location_emirate text CHECK (location_emirate IN ('Abu Dhabi', 'Dubai', 'Sharjah', 'Ajman', 'Umm Al Quwain', 'Ras Al Khaimah', 'Fujairah')),
    counterparty_name text,
    counterparty_account text,
    counterparty_bank text,
    counterparty_country text,
    purpose_text text NOT NULL,
    balance_after numeric(18,2) NOT NULL,
    PRIMARY KEY (transaction_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);

CREATE TABLE monitoring_rules (
    rule_id text NOT NULL,
    version integer NOT NULL,
    name text NOT NULL,
    applies_to text NOT NULL CHECK (applies_to IN ('individual', 'business', 'all')),
    logic text NOT NULL,
    parameters jsonb NOT NULL,
    window_days integer NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    PRIMARY KEY (rule_id, version)
);

CREATE TABLE alerts (
    alert_id text NOT NULL,
    customer_id text NOT NULL,
    created_at timestamptz NOT NULL,
    due_at timestamptz NOT NULL,
    score integer NOT NULL CHECK (score BETWEEN 0 AND 100),
    status text NOT NULL CHECK (status IN ('open', 'closed', 'escalated')),
    assigned_to text NOT NULL,
    PRIMARY KEY (alert_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (assigned_to) REFERENCES users(user_id)
);

CREATE TABLE alert_hits (
    alert_id text NOT NULL,
    rule_id text NOT NULL,
    rule_version integer NOT NULL,
    hit_date date NOT NULL,
    window_start date NOT NULL,
    window_end date NOT NULL,
    observed jsonb NOT NULL,
    PRIMARY KEY (alert_id, rule_id, rule_version),
    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
    FOREIGN KEY (rule_id,rule_version) REFERENCES monitoring_rules(rule_id,version)
);

CREATE TABLE alert_transactions (
    alert_id text NOT NULL,
    rule_id text NOT NULL,
    transaction_id text NOT NULL,
    PRIMARY KEY (alert_id, rule_id, transaction_id),
    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);

CREATE TABLE alert_decisions (
    decision_id text NOT NULL,
    alert_id text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('close', 'escalate')),
    reason_code text NOT NULL,
    notes text NOT NULL,
    maker_user_id text NOT NULL,
    checker_user_id text,
    decided_at timestamptz NOT NULL,
    PRIMARY KEY (decision_id),
    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
    FOREIGN KEY (maker_user_id) REFERENCES users(user_id),
    FOREIGN KEY (checker_user_id) REFERENCES users(user_id)
);

CREATE TABLE cases (
    case_id text NOT NULL,
    alert_id text NOT NULL,
    customer_id text NOT NULL,
    investigator_id text NOT NULL,
    opened_at timestamptz NOT NULL,
    closed_at timestamptz,
    outcome text NOT NULL CHECK (outcome IN ('under_investigation', 'closed_no_further_action', 'referred_to_mlro')),
    notes text NOT NULL,
    access_label text NOT NULL CHECK (access_label IN ('standard', 'restricted', 'mlro_only')),
    PRIMARY KEY (case_id),
    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (investigator_id) REFERENCES users(user_id)
);

CREATE TABLE str_records (
    str_id text NOT NULL,
    case_id text NOT NULL,
    customer_id text NOT NULL,
    filed_by text NOT NULL,
    determined_at timestamptz NOT NULL,
    filed_at timestamptz NOT NULL,
    narrative text NOT NULL,
    access_label text NOT NULL CHECK (access_label IN ('mlro_only')),
    PRIMARY KEY (str_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (filed_by) REFERENCES users(user_id)
);

CREATE TABLE screening_results (
    screening_id text NOT NULL,
    customer_id text NOT NULL,
    screened_at timestamptz NOT NULL,
    list_type text NOT NULL CHECK (list_type IN ('sanctions', 'pep', 'adverse_media')),
    matched_name text NOT NULL,
    match_score integer NOT NULL CHECK (match_score BETWEEN 0 AND 100),
    status text NOT NULL CHECK (status IN ('false_positive', 'confirmed', 'pending')),
    reason text NOT NULL,
    PRIMARY KEY (screening_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE supporting_documents (
    document_id text NOT NULL,
    customer_id text NOT NULL,
    doc_type text NOT NULL CHECK (doc_type IN ('salary_letter', 'trade_licence', 'tenancy_contract', 'invoice_summary', 'sale_agreement', 'cash_declaration', 'gift_declaration', 'customer_reply')),
    received_at date NOT NULL,
    title text NOT NULL,
    text text NOT NULL,
    language text NOT NULL CHECK (language IN ('en', 'ar')),
    access_label text NOT NULL CHECK (access_label IN ('standard', 'restricted', 'mlro_only')),
    PRIMARY KEY (document_id),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE policy_chunks (
    chunk_id text NOT NULL,
    doc_id text NOT NULL,
    version integer NOT NULL,
    doc_title text NOT NULL,
    section text NOT NULL,
    section_title text NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    access_label text NOT NULL CHECK (access_label IN ('standard', 'restricted', 'mlro_only')),
    language text NOT NULL CHECK (language IN ('en', 'ar')),
    text text NOT NULL,
    embedding vector(1024),
    PRIMARY KEY (chunk_id)
);

CREATE INDEX ON transactions (account_id, booked_at);
CREATE INDEX ON accounts (customer_id);
CREATE INDEX ON kyc_profiles (customer_id, valid_from);
CREATE INDEX ON alerts (customer_id, created_at);
CREATE INDEX ON cases (customer_id);
CREATE INDEX ON supporting_documents (customer_id);
CREATE INDEX ON policy_chunks (doc_id, version);
CREATE INDEX ON transactions (counterparty_account);

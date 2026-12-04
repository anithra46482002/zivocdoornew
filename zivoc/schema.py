import threading

from . import config, db

SCHEMA_FILE = config.BASE_DIR / 'schema.sql'
_lock = threading.Lock()
_ready = {'done': False}


def apply_schema():
    sql = SCHEMA_FILE.read_text(encoding='utf-8')
    for statement in sql.split(';'):
        statement = statement.strip()
        if not statement:
            continue
        if statement.startswith('INSERT INTO products'):
            if int(db.one('SELECT COUNT(*) n FROM products')['n']) == 0:
                db.q(statement)
        else:
            db.q(statement)


def ensure_role_schema():
    role = db.one("SHOW COLUMNS FROM users LIKE 'role'")
    if role and "'fabricator'" not in str(role['Type']):
        db.q("ALTER TABLE users MODIFY role ENUM('admin','finance','salesman','freelancer','fabricator') NOT NULL DEFAULT 'salesman'")
    source = db.one("SHOW COLUMNS FROM orders LIKE 'source'")
    if source and "'fabricator'" not in str(source['Type']):
        db.q("ALTER TABLE orders MODIFY source ENUM('salesman','admin','ecommerce','freelancer','fabricator') NOT NULL")
    if db.one("SHOW TABLES LIKE 'leads'") and not db.one("SHOW COLUMNS FROM leads LIKE 'erp_lead'"):
        db.q("ALTER TABLE leads ADD COLUMN erp_lead VARCHAR(140) NULL")


def hr_ensure():
    ensure_role_schema()
    if db.one("SHOW TABLES LIKE 'hr_settings'") and db.one("SELECT setting_value FROM hr_settings WHERE setting_key='schema_version'"):
        return
    apply_schema()


def wf_ensure():
    if db.one("SHOW TABLES LIKE 'wf_meta'") and db.one("SELECT meta_value FROM wf_meta WHERE meta_key='schema_version'"):
        return
    apply_schema()


def qt_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='quotation_ui_v2'"):
        return
    columns = {
        'customer_details': 'TEXT NULL',
        'discount_type': "VARCHAR(10) NOT NULL DEFAULT 'amount'",
        'discount_value': 'DECIMAL(12,2) NOT NULL DEFAULT 0',
        'template_id': 'INT NULL',
    }
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM wf_quotations LIKE '%s'" % column):
            db.q('ALTER TABLE wf_quotations ADD COLUMN `%s` %s' % (column, definition))
    db.q("UPDATE wf_quotations SET discount_value=discount WHERE discount_type='amount' AND discount_value=0 AND discount<>0")
    db.q('ALTER TABLE wf_quotation_items MODIFY measurement_id INT NULL, MODIFY drawing_id INT NULL')
    db.q(
        'CREATE TABLE IF NOT EXISTS qt_templates (id INT AUTO_INCREMENT PRIMARY KEY, title VARCHAR(150) NOT NULL, '
        'terms TEXT NOT NULL, active BOOLEAN NOT NULL DEFAULT 1, created_by INT NOT NULL, '
        'FOREIGN KEY(created_by) REFERENCES users(id))'
    )
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('quotation_ui_v2','1')")


def erp_order_ensure():
    if not db.one("SHOW COLUMNS FROM orders LIKE 'erp_sales_order'"):
        db.q('ALTER TABLE orders ADD COLUMN erp_sales_order VARCHAR(140) NULL')


def quote_flow_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='quotation_flow_v3'"):
        return
    if not db.one("SHOW COLUMNS FROM wf_surveys LIKE 'survey_at'"):
        db.q('ALTER TABLE wf_surveys ADD COLUMN survey_at DATETIME NULL')
    if not db.one("SHOW COLUMNS FROM wf_quotations LIKE 'converted_at'"):
        db.q('ALTER TABLE wf_quotations ADD COLUMN converted_at DATETIME NULL')
    db.q("UPDATE wf_surveys s JOIN (SELECT order_id,MIN(due_at) due FROM reminders WHERE title LIKE 'Door survey%' AND order_id IS NOT NULL GROUP BY order_id) r "
         'ON r.order_id=s.order_id SET s.survey_at=r.due WHERE s.survey_at IS NULL')
    db.q("UPDATE wf_quotations q JOIN wf_surveys s ON s.order_id=q.order_id SET q.converted_at=COALESCE(s.updated_at,NOW()) "
         "WHERE q.converted_at IS NULL AND s.status IN ('completed','approved')")
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('quotation_flow_v3','1')")


def survey_ensure():

    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='survey_sides_v1'"):
        return
    db.q(
        'CREATE TABLE IF NOT EXISTS door_handle_brands (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(150) NOT NULL, '
        'company VARCHAR(190) NULL, details TEXT NULL, active BOOLEAN NOT NULL DEFAULT 1, created_by INT NOT NULL, '
        'created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(created_by) REFERENCES users(id))'
    )
    columns = {
        'side_top': 'VARCHAR(40) NULL',
        'side_bottom': 'VARCHAR(40) NULL',
        'side_left': 'VARCHAR(40) NULL',
        'side_right': 'VARCHAR(40) NULL',
        'inner_detail': 'VARCHAR(80) NULL',
        'handle_brand_id': 'INT NULL',
        'handle_brand': 'VARCHAR(150) NULL',
    }
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM wf_measurements LIKE '%s'" % column):
            db.q('ALTER TABLE wf_measurements ADD COLUMN `%s` %s' % (column, definition))
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('survey_sides_v1','1')")


def brand_image_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='brand_image_v1'"):
        return
    if not db.one("SHOW COLUMNS FROM door_handle_brands LIKE 'image'"):
        db.q('ALTER TABLE door_handle_brands ADD COLUMN image VARCHAR(80) NULL')
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('brand_image_v1','1')")


def lead_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='lead_ui_v2'"):
        return
    columns = {
        'lead_no': 'VARCHAR(40) NULL',
        'lead_date': 'DATE NULL',
        'customer_type': "VARCHAR(15) NOT NULL DEFAULT 'new'",
        'address2': 'VARCHAR(500) NULL',
        'postal_code': 'VARCHAR(20) NULL',
        'post_office': 'VARCHAR(190) NULL',
        'state': 'VARCHAR(100) NULL',
        'district': 'VARCHAR(100) NULL',
        'contact_date': 'DATE NULL',
        'stage': "VARCHAR(30) NOT NULL DEFAULT 'Lead'",
        'status_remark': 'TEXT NULL',
    }
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM leads LIKE '%s'" % column):
            db.q('ALTER TABLE leads ADD COLUMN `%s` %s' % (column, definition))
    db.q('UPDATE leads SET lead_date=DATE(COALESCE(created_at,NOW())) WHERE lead_date IS NULL')
    db.q("UPDATE leads SET stage=CASE status WHEN 'qualified' THEN 'Oppurtunity' WHEN 'converted' THEN 'Quotation' WHEN 'lost' THEN 'Lost Quotation' ELSE 'Lead' END WHERE stage='Lead'")
    db.q("UPDATE leads SET lead_no=CONCAT(LPAD(MOD(YEAR(lead_date)-(MONTH(lead_date)<4),100),2,'0'),'-',"
         "LPAD(MOD(YEAR(lead_date)-(MONTH(lead_date)<4)+1,100),2,'0'),'-LEAD-',LPAD(id,4,'0')) WHERE lead_no IS NULL")
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('lead_ui_v2','1')")


def team_ensure():
    if not db.one("SHOW COLUMNS FROM users LIKE 'employee_id'"):
        db.q('ALTER TABLE users ADD COLUMN employee_id VARCHAR(60) NULL')


def commission_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='commission_schemes_v1'"):
        return
    db.q(
        'CREATE TABLE IF NOT EXISTS commission_schemes (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(150) NOT NULL, '
        'percentage DECIMAL(5,2) NOT NULL DEFAULT 0.00, created_by INT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
        'UNIQUE KEY uq_commission_scheme_name (name))'
    )
    if not db.one("SHOW COLUMNS FROM users LIKE 'commission_scheme_id'"):
        db.q('ALTER TABLE users ADD COLUMN commission_scheme_id INT NULL')
    for row in db.rows("SELECT DISTINCT commission_rate FROM users WHERE role IN ('salesman','freelancer') AND commission_rate>0"):
        rate = row['commission_rate']
        label = ('%.2f' % float(rate)).rstrip('0').rstrip('.') + '% Commission'
        db.q('INSERT IGNORE INTO commission_schemes(name,percentage) VALUES (%s,%s)', [label, rate])
        scheme = db.one('SELECT id FROM commission_schemes WHERE name=%s', [label])
        db.q("UPDATE users SET commission_scheme_id=%s WHERE role IN ('salesman','freelancer') AND commission_rate=%s AND commission_scheme_id IS NULL",
             [scheme['id'], rate])
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('commission_schemes_v1','1')")


def commission_v2_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='commission_v2'"):
        return
    columns = {
        'type': "VARCHAR(10) NOT NULL DEFAULT 'fixed'",
        'is_default': 'TINYINT(1) NOT NULL DEFAULT 0',
        'active': 'TINYINT(1) NOT NULL DEFAULT 1',
    }
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM commission_schemes LIKE '%s'" % column):
            db.q('ALTER TABLE commission_schemes ADD COLUMN `%s` %s' % (column, definition))
    db.q(
        'CREATE TABLE IF NOT EXISTS commission_scheme_ranges (id INT AUTO_INCREMENT PRIMARY KEY, scheme_id INT NOT NULL, min_qty INT NOT NULL, '
        'max_qty INT NULL, percentage DECIMAL(5,2) NOT NULL DEFAULT 0.00, KEY scheme_ranges_scheme (scheme_id))'
    )
    db.q(
        'CREATE TABLE IF NOT EXISTS invoices (id INT AUTO_INCREMENT PRIMARY KEY, order_id INT NOT NULL, invoice_no VARCHAR(30) NOT NULL, '
        'quantity INT NOT NULL DEFAULT 0, subtotal DECIMAL(12,2) NOT NULL, discount DECIMAL(12,2) NOT NULL DEFAULT 0, grand_total DECIMAL(12,2) NOT NULL, '
        'commission_amount DECIMAL(12,2) NOT NULL DEFAULT 0, created_by INT NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, '
        'UNIQUE KEY invoice_order (order_id))'
    )
    extra = {'created_at': 'TIMESTAMP NULL DEFAULT CURRENT_TIMESTAMP', 'invoice_id': 'INT NULL', 'rate': 'DECIMAL(5,2) NULL', 'quantity': 'INT NULL'}
    for column, definition in extra.items():
        if not db.one("SHOW COLUMNS FROM commissions LIKE '%s'" % column):
            db.q('ALTER TABLE commissions ADD COLUMN `%s` %s' % (column, definition))
            if column == 'created_at':
                db.q('UPDATE commissions c JOIN orders o ON o.id=c.order_id SET c.created_at=o.created_at')
    if not db.one('SELECT id FROM commission_schemes WHERE is_default=1'):
        db.q("INSERT INTO commission_schemes(name,type,percentage,is_default,active) VALUES ('Default Commission','fixed',0,1,1) "
             'ON DUPLICATE KEY UPDATE is_default=1,active=1')
    from .commission import sync_rates
    sync_rates()
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('commission_v2','1')")


def commission_v3_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='commission_v3'"):
        return
    columns = {'status': "VARCHAR(12) NOT NULL DEFAULT 'approved'", 'approved_by': 'INT NULL', 'approved_at': 'DATETIME NULL', 'subtotal': 'DECIMAL(12,2) NULL',
               'discount': 'DECIMAL(12,2) NULL', 'gross': 'DECIMAL(12,2) NULL', 'scheme_name': 'VARCHAR(190) NULL'}
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM commissions LIKE '%s'" % column):
            db.q('ALTER TABLE commissions ADD COLUMN `%s` %s' % (column, definition))
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('commission_v3','1')")


def commission_release_ensure():
    for column, definition in (('erp_journal_entry', 'VARCHAR(140) NULL'), ('released_at', 'DATETIME NULL'), ('released_by', 'INT NULL')):
        if not db.one('SHOW COLUMNS FROM commissions LIKE %s', [column]):
            db.q('ALTER TABLE commissions ADD COLUMN ' + column + ' ' + definition)


def commission_amount_audit_ensure():
    db.q("CREATE TABLE IF NOT EXISTS commission_amount_audit (id INT AUTO_INCREMENT PRIMARY KEY, commission_id INT NOT NULL, previous_amount DECIMAL(12,2) NOT NULL, new_amount DECIMAL(12,2) NOT NULL, reason VARCHAR(1000) NOT NULL, updated_by INT NOT NULL, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, KEY commission_amount_audit_commission (commission_id), KEY commission_amount_audit_updated (updated_at), CONSTRAINT commission_amount_audit_commission_fk FOREIGN KEY (commission_id) REFERENCES commissions(id) ON DELETE RESTRICT) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    user_fk = db.one("SELECT CONSTRAINT_NAME FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE() AND TABLE_NAME='commission_amount_audit' AND CONSTRAINT_NAME='commission_amount_audit_user_fk'")
    if user_fk:
        db.q('ALTER TABLE commission_amount_audit DROP FOREIGN KEY commission_amount_audit_user_fk')
    commission_fk = db.one("SELECT DELETE_RULE FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE() AND TABLE_NAME='commission_amount_audit' AND CONSTRAINT_NAME='commission_amount_audit_commission_fk'")
    if commission_fk and commission_fk['DELETE_RULE'] != 'RESTRICT':
        db.q('ALTER TABLE commission_amount_audit DROP FOREIGN KEY commission_amount_audit_commission_fk')
        db.q('ALTER TABLE commission_amount_audit ADD CONSTRAINT commission_amount_audit_commission_fk FOREIGN KEY (commission_id) REFERENCES commissions(id) ON DELETE RESTRICT')


def avatar_ensure():
    if not db.one("SHOW COLUMNS FROM users LIKE 'avatar'"):
        db.q('ALTER TABLE users ADD COLUMN avatar VARCHAR(80) NULL')
    if not db.one("SHOW COLUMNS FROM users LIKE 'avatar_src'"):
        db.q('ALTER TABLE users ADD COLUMN avatar_src VARCHAR(255) NULL')


def survey_view_ensure():
    if not db.one("SHOW COLUMNS FROM wf_measurements LIKE 'frame_mode'"):
        db.q("ALTER TABLE wf_measurements ADD COLUMN frame_mode VARCHAR(10) NOT NULL DEFAULT 'frame'")
    if not db.one("SHOW COLUMNS FROM wf_measurements LIKE 'display_unit'"):
        db.q("ALTER TABLE wf_measurements ADD COLUMN display_unit VARCHAR(5) NOT NULL DEFAULT 'cm'")


def deletion_ensure():
    from .deletion import ensure_log_table
    ensure_log_table()


def lead_gst_ensure():
    if not db.one("SHOW COLUMNS FROM leads LIKE 'gst_number'"):
        db.q('ALTER TABLE leads ADD COLUMN gst_number VARCHAR(20) NULL')


def notify_ensure():
    db.q("CREATE TABLE IF NOT EXISTS reminder_events (id INT NOT NULL AUTO_INCREMENT PRIMARY KEY, reminder_id INT NOT NULL, actor_id INT NULL, kind VARCHAR(20) NOT NULL, from_due DATETIME NULL, to_due DATETIME NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, KEY reminder_id (reminder_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    if not db.one("SHOW COLUMNS FROM reminders LIKE 'created_at'"):
        db.q('ALTER TABLE reminders ADD COLUMN created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP')
    if not db.one("SHOW COLUMNS FROM users LIKE 'reminders_seen_at'"):
        db.q('ALTER TABLE users ADD COLUMN reminders_seen_at DATETIME NULL')
        db.q('UPDATE users SET reminders_seen_at=NOW()')


def stock_ensure():
    db.q('CREATE TABLE IF NOT EXISTS stock_categories (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(150) NOT NULL UNIQUE)')
    db.q(
        'CREATE TABLE IF NOT EXISTS stock_products (id INT AUTO_INCREMENT PRIMARY KEY, erp_name VARCHAR(190) NOT NULL UNIQUE, '
        'item_code VARCHAR(190) NOT NULL, item_name VARCHAR(190) NOT NULL, item_group VARCHAR(140) NOT NULL DEFAULT \'\', '
        'stock_uom VARCHAR(50) NOT NULL DEFAULT \'\', image VARCHAR(500) NULL, standard_price DECIMAL(15,2) NULL, '
        'retail_price DECIMAL(15,2) NULL, category_id INT NULL, synced_at DATETIME NULL, '
        'KEY stock_products_category (category_id), KEY stock_products_name (item_name), KEY stock_products_code (item_code))'
    )


def approval_ensure():
    if db.one("SELECT meta_value FROM wf_meta WHERE meta_key='order_approval_v1'"):
        return
    columns = {
        'approval_status': 'VARCHAR(20) NULL',
        'approved_by': 'INT NULL',
        'approved_at': 'DATETIME NULL',
    }
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM orders LIKE '%s'" % column):
            db.q('ALTER TABLE orders ADD COLUMN `%s` %s' % (column, definition))
    db.q("INSERT IGNORE INTO wf_meta(meta_key,meta_value) VALUES ('order_approval_v1','1')")


def delivery_ensure():
    db.q(
        'CREATE TABLE IF NOT EXISTS vehicles (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(150) NOT NULL, brand VARCHAR(100) NOT NULL, '
        'image VARCHAR(190) NULL, mfg_year SMALLINT NOT NULL, fitness_expiry DATE NOT NULL, insurance_date DATE NOT NULL, insurance_expiry DATE NOT NULL, '
        'vehicle_number VARCHAR(20) NOT NULL UNIQUE, created_by INT NOT NULL, updated_by INT NULL, '
        'created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP NULL)'
    )
    db.q(
        'CREATE TABLE IF NOT EXISTS delivery_schedules (id INT AUTO_INCREMENT PRIMARY KEY, order_id INT NOT NULL, delivery_date DATE NOT NULL, '
        "vehicle_type VARCHAR(10) NOT NULL DEFAULT 'company', vehicle_number VARCHAR(20) NOT NULL DEFAULT '', created_by INT NOT NULL, "
        'created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, KEY delivery_order (order_id), KEY delivery_date (delivery_date))'
    )
    columns = {'vehicle_id': 'INT NULL', 'rescheduled_by': 'INT NULL', 'rescheduled_at': 'DATETIME NULL'}
    for column, definition in columns.items():
        if not db.one("SHOW COLUMNS FROM delivery_schedules LIKE '%s'" % column):
            db.q('ALTER TABLE delivery_schedules ADD COLUMN `%s` %s' % (column, definition))


def receipt_ensure():
    db.q(
        'CREATE TABLE IF NOT EXISTS order_receipts (id INT AUTO_INCREMENT PRIMARY KEY, order_id INT NOT NULL, requested_by INT NOT NULL, '
        "status VARCHAR(20) NOT NULL DEFAULT 'requested', requested_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, receipt_no VARCHAR(30) NULL, "
        'payment_method VARCHAR(30) NULL, amount DECIMAL(14,2) NULL, received_for VARCHAR(150) NULL, generated_by INT NULL, generated_at DATETIME NULL, '
        'pdf_file VARCHAR(190) NULL, KEY receipt_order (order_id))'
    )
    for column, ddl in (('req_method', 'VARCHAR(30) NULL'), ('req_amount', 'DECIMAL(14,2) NULL'), ('erp_payment_entry', 'VARCHAR(60) NULL')):
        if not db.one('SHOW COLUMNS FROM order_receipts LIKE %s', [column]):
            db.q('ALTER TABLE order_receipts ADD COLUMN ' + column + ' ' + ddl)
    if db.one("SHOW INDEX FROM order_receipts WHERE Key_name='receipt_order' AND Non_unique=0"):
        db.q('ALTER TABLE order_receipts DROP INDEX receipt_order, ADD KEY receipt_order (order_id)')


def erp_sales_ensure():
    db.q(
        'CREATE TABLE IF NOT EXISTS erp_sales_orders (name VARCHAR(140) NOT NULL PRIMARY KEY, grand_total DECIMAL(14,2) NOT NULL DEFAULT 0, '
        "advance_paid DECIMAL(14,2) NOT NULL DEFAULT 0, status VARCHAR(60) NULL, docstatus TINYINT NOT NULL DEFAULT 0, "
        'synced_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)'
    )


def invoice_ensure():
    columns = (
        ('status', "VARCHAR(20) NOT NULL DEFAULT 'approved'"), ('approved_by', 'INT NULL'), ('approved_at', 'DATETIME NULL'),
        ('invoice_date', 'DATE NULL'), ('erp_sales_invoice', 'VARCHAR(140) NULL'), ('snapshot', 'MEDIUMTEXT NULL'),
    )
    for column, definition in columns:
        if not db.one('SHOW COLUMNS FROM invoices LIKE %s', [column]):
            db.q('ALTER TABLE invoices ADD COLUMN `' + column + '` ' + definition)
    if not db.one("SHOW INDEX FROM invoices WHERE Key_name='invoice_status'"):
        db.q('ALTER TABLE invoices ADD KEY invoice_status (status)')


def permission_ensure():
    db.q(
        'CREATE TABLE IF NOT EXISTS role_permissions (role VARCHAR(20) NOT NULL, nav_key VARCHAR(40) NOT NULL, visible TINYINT(1) NOT NULL DEFAULT 1, '
        'PRIMARY KEY (role, nav_key))'
    )


def superadmin_ensure():
    role = db.one("SHOW COLUMNS FROM users LIKE 'role'")
    if role and "'superadmin'" not in str(role['Type']):
        db.q("ALTER TABLE users MODIFY role ENUM('admin','superadmin','finance','hr','salesman','freelancer','fabricator') NOT NULL DEFAULT 'salesman'")
    db.q("UPDATE users SET role='superadmin' WHERE email='admin@zivoc.invalid' AND role='admin'")


def pwd_ensure():
    if not db.one("SHOW COLUMNS FROM users LIKE 'must_change_password'"):
        db.q('ALTER TABLE users ADD COLUMN must_change_password TINYINT(1) NOT NULL DEFAULT 0')
    if not db.one("SHOW COLUMNS FROM login_attempts LIKE 'login'"):
        db.q('ALTER TABLE login_attempts ADD COLUMN login VARCHAR(190) NULL, ADD KEY login_attempt (login, attempted_at)')


def task_ensure():
    from .tasks import ensure as tasks_ensure
    tasks_ensure()

def ensure_all():

    if _ready['done']:
        return
    with _lock:
        if _ready['done']:
            return
        hr_ensure()
        wf_ensure()
        qt_ensure()
        quote_flow_ensure()
        survey_ensure()
        brand_image_ensure()
        lead_ensure()
        lead_gst_ensure()
        team_ensure()
        commission_ensure()
        commission_v2_ensure()
        commission_v3_ensure()
        commission_release_ensure()
        commission_amount_audit_ensure()
        salary_ensure()
        avatar_ensure()
        survey_view_ensure()
        deletion_ensure()
        notify_ensure()
        stock_ensure()
        approval_ensure()
        delivery_ensure()
        receipt_ensure()
        permission_ensure()
        superadmin_ensure()
        pwd_ensure()
        erp_order_ensure()
        erp_sales_ensure()
        sales_orders_ensure()
        invoice_ensure()
        from .leadcrm import ensure as crm_ensure
        crm_ensure()
        task_ensure()

        _ready['done'] = True


def salary_ensure():
    role = db.one("SHOW COLUMNS FROM users LIKE 'role'")
    if role and "'hr'" not in str(role['Type']):
        db.q("ALTER TABLE users MODIFY role ENUM('admin','finance','hr','salesman','freelancer','fabricator') NOT NULL DEFAULT 'salesman'")
    for column, definition in (('basic_pay', 'DECIMAL(12,2) NOT NULL DEFAULT 0'), ('pan_number', 'VARCHAR(20) NULL'), ('bank_name', 'VARCHAR(120) NULL'),
                               ('bank_account', 'VARCHAR(40) NULL'), ('bank_ifsc', 'VARCHAR(20) NULL'), ('salary_template_id', 'INT NULL')):
        if not db.one('SHOW COLUMNS FROM users LIKE %s', [column]):
            db.q('ALTER TABLE users ADD COLUMN ' + column + ' ' + definition)
    db.q('CREATE TABLE IF NOT EXISTS salary_templates (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(120) NOT NULL UNIQUE, inc_basic TINYINT NOT NULL DEFAULT 1, '
         'inc_pan TINYINT NOT NULL DEFAULT 0, inc_bank TINYINT NOT NULL DEFAULT 0, created_by INT NULL, created_at DATETIME DEFAULT CURRENT_TIMESTAMP) '
         'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4')
    db.q("CREATE TABLE IF NOT EXISTS salary_template_fields (id INT AUTO_INCREMENT PRIMARY KEY, template_id INT NOT NULL, name VARCHAR(120) NOT NULL, "
         "kind ENUM('addition','deduction') NOT NULL, amount DECIMAL(12,2) NOT NULL DEFAULT 0, sort_order INT NOT NULL DEFAULT 0, KEY template_id (template_id), "
         "CONSTRAINT salary_field_template FOREIGN KEY (template_id) REFERENCES salary_templates(id) ON DELETE CASCADE) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    db.q("CREATE TABLE IF NOT EXISTS salary_submissions (id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, period CHAR(7) NOT NULL, "
         "template_name VARCHAR(120) NOT NULL, net_pay DECIMAL(12,2) NOT NULL DEFAULT 0, details MEDIUMTEXT NULL, status VARCHAR(12) NOT NULL DEFAULT 'pending', "
         "submitted_by INT NULL, submitted_at DATETIME DEFAULT CURRENT_TIMESTAMP, approved_by INT NULL, approved_at DATETIME NULL, "
         "UNIQUE KEY salary_user_period (user_id, period), KEY salary_status (status)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")


def sales_orders_ensure():
    for column, definition in (('customer', 'VARCHAR(190) NULL'), ('phone', 'VARCHAR(40) NULL'), ('order_date', 'DATE NULL'),
                               ('assigned_to', 'INT NULL'), ('hidden', 'TINYINT NOT NULL DEFAULT 0')):
        if not db.one('SHOW COLUMNS FROM erp_sales_orders LIKE %s', [column]):
            db.q('ALTER TABLE erp_sales_orders ADD COLUMN ' + column + ' ' + definition)

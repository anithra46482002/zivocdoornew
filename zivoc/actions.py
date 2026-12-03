import re
import secrets
from datetime import datetime, timedelta

from flask import current_app, request, session

from . import catalog as erp
from . import config, db
from .core import AppError, Redirect, tz, files, filter_int, hash_equals, hash_password, is_numeric, now, php_round, post, random_hex, today, utf8_len, verify_password
from .helpers import csrf_token, next_stage, owner, positive, privileged, redirect, require_manager, required, salesman, to_int, user, val, reset_user_cache
from .hr import hr_action, hr_lock
from .leads import lead_create, lead_update
from .leadcrm import lead_action
from . import avatars
from .avatars import avatar_upload
from .team import EMPLOYMENT_TYPE_BY_ROLE, create_employee, delete_erp_employee, sync_team
from .commission import sync_rates
from .customers import customer_create, customer_delete

from .deletion import deletion_action
from .doorhandles import dh_action
from .quotations import qt_action
from .delivery import delivery_action
from .vehicles import vehicle_action
from .receipts import receipt_action
from .invoices import invoice_action
from .permissions import permission_action
from .payables import payables_action
from .erpsales import order_assign, so_assign, so_delete
from .stocks import FILTER_KEYS, stock_action
from .uploads import image_info, read_upload
from .workflow import wf_action, wf_production_gate, wf_survey
from .tasks import action as task_action

EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
SAVE_FORM_ACTIONS = ('wf_survey', 'wf_quote', 'qt_create', 'qt_update', 'lead', 'lead_update')
PAGES = ('home', 'leads', 'lead', 'customers', 'lead_create', 'orders', 'order', 'products', 'profile', 'team', 'attendance', 'commissions', 'reminders', 'calendar',
         'salary', 'checkout', 'quotations', 'quotation_create', 'quote_templates', 'survey', 'order_forms', 'door_handles', 'commission_schemes', 'payables_salary', 'payables_commission', 'deletion_logs', 'stocks', 'delivery', 'vehicles', 'order_receipts', 'sales_orders', 'sales_invoices', 'sales_invoice', 'permission_manager', 'tasks', 'task_create', 'task')
MONTH_RE = re.compile(r'^20[0-9]{2}-(0[1-9]|1[0-2])$')


def client_ip():
    return (request.remote_addr or 'unknown')[:64]


def _login():
    from . import schema
    schema.ensure_all()
    ip = client_ip()
    login = required('login', 190)
    key = login.lower()[:190]
    if int(db.one('SELECT COUNT(*) n FROM login_attempts WHERE (ip=%s OR login=%s) AND attempted_at > DATE_SUB(NOW(), INTERVAL 15 MINUTE)', [ip, key])['n']) >= 10:
        raise AppError('Too many attempts. Try again in 15 minutes.')
    db.q('INSERT INTO login_attempts(ip,login) VALUES (%s,%s)', [ip, key])
    account = db.one('SELECT * FROM users WHERE (username=%s OR email=%s) AND active=1', [login, login])
    if not account:
        sync_team(force=False)
        account = db.one('SELECT * FROM users WHERE (username=%s OR email=%s) AND active=1', [login, login])
    if not account or not verify_password(val('password'), account['password']):
        raise AppError('Username / email or password is incorrect.')
    db.q('DELETE FROM login_attempts WHERE ip=%s OR login=%s', [ip, key])
    session.regenerate()
    session['uid'] = account['id']
    session['csrf'] = random_hex(32)
    reset_user_cache()
    redirect('/')


def _lead_status(u):
    record = owner('leads', to_int(val('id')), u)
    status = val('status')
    if status not in ('new', 'contacted', 'qualified', 'lost') or record['status'] == 'converted':
        raise AppError('Invalid lead status.')
    db.q('UPDATE leads SET status=%s WHERE id=%s', [status, record['id']])



def _order(u):
    if u['role'] == 'finance':
        raise AppError('Sales or admin access required to create orders.')
    lead_id = to_int(val('lead_id'))
    lead = owner('leads', lead_id, u) if lead_id else None
    sid = int(lead['salesman_id']) if lead else salesman(u)
    selected = post().get('items', {})
    if not isinstance(selected, dict) or not selected or len(selected) > 100:
        raise AppError('Select between 1 and 100 products.')
    catalog = erp.catalog()
    checked = []
    total = 0
    for code, qty in selected.items():
        qty = filter_int(qty)
        if code not in catalog or not qty or qty < 1 or qty > 10000:
            raise AppError('Invalid product or quantity.')
        checked.append((catalog[code], qty))
        total += float(catalog[code]['price']) * qty
    if total > 999999999:
        raise AppError('Order total exceeds limit.')
    customer = lead['name'] if lead else required('customer', 150)
    phone = lead['phone'] if lead else required('phone', 30)
    address = lead['address'] if lead else required('address', 3000)
    lines = [(erp.local_product(item), qty, float(item['price'])) for item, qty in checked]
    rate = db.one('SELECT commission_rate FROM users WHERE id=%s', [sid])['commission_rate']
    db.begin()
    if not lead:
        db.q("INSERT INTO leads(salesman_id,name,phone,address,status) VALUES (%s,%s,%s,%s,'converted')", [sid, customer, phone, address])
        lead_id = int(db.insert_id())
    db.q("INSERT INTO orders(salesman_id,lead_id,customer,phone,address,source,total,commission_rate,stage) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'order')",
         [sid, lead_id, customer, phone, address, u['role'], total, rate])
    oid = int(db.insert_id())
    quote_items = {}
    for product_id, qty, price in lines:
        db.q('INSERT INTO order_items(order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)', [oid, product_id, qty, price])
        quote_items['item_%s' % db.insert_id()] = {'quantity': qty, 'unit_price': price}
    db.q('INSERT INTO wf_surveys(order_id,updated_by) VALUES (%s,%s)', [oid, u['id']])
    db.q("UPDATE leads SET stage='Quotation',status='converted' WHERE id=%s", [lead_id])
    data = post()
    data['order_id'] = oid
    data['revision'] = 0
    data['quote_items'] = quote_items
    wf_action('wf_quote', u, False, True)
    db.q("INSERT INTO order_history(order_id,actor_id,stage,note) VALUES (%s,%s,'survey','Customer and products saved. Quotation sent. Survey pending.')", [oid, u['id']])
    db.commit()
    session['flash'] = 'Customer and products saved. Quotation sent.'
    redirect('/?page=quotations')


def _stage(u):
    db.begin()
    record = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [to_int(val('id'))])
    if not record or (not privileged(u) and int(record['salesman_id']) != int(u['id'])):
        raise AppError('Order unavailable.')
    wf_production_gate(record)
    target = 'production' if wf_survey(int(record['id'])) else next_stage(record['stage'])
    if not target:
        raise AppError('Order is already in production.')
    if target in ('verified', 'production') and not privileged(u):
        raise AppError('Finance or admin approval required.')
    if u['role'] == 'finance' and target not in ('verified', 'production'):
        raise AppError('Only finance approval and production release are available to finance.')
    survey = val('survey')
    advance = record['advance']
    note = required('note', 2000)
    if target == 'advance' and survey == '':
        raise AppError('Record door dimensions and survey details first.')
    if target == 'finance':
        advance = positive('advance')
        if advance > float(record['total']):
            raise AppError('Advance cannot exceed order total.')
    db.q("UPDATE orders SET stage=%s, advance=%s, survey=COALESCE(NULLIF(%s,''),survey) WHERE id=%s", [target, advance, survey, record['id']])
    db.q('INSERT INTO order_history(order_id,actor_id,stage,note) VALUES (%s,%s,%s,%s)', [record['id'], u['id'], target, note])
    db.commit()


def _reminder(u):
    order_id = to_int(val('order_id'))
    lead_id = to_int(val('lead_id'))
    sid = int(u['id'])
    if order_id:
        sid = int(owner('orders', order_id, u)['salesman_id'])
    if lead_id:
        lead = owner('leads', lead_id, u)
        if order_id and sid != int(lead['salesman_id']):
            raise AppError('Record owners do not match.')
        sid = int(lead['salesman_id'])
    text = val('due_at')
    try:
        date = datetime.strptime(text, '%Y-%m-%dT%H:%M')
    except ValueError:
        date = None
    if date is None or date.strftime('%Y-%m-%dT%H:%M') != text:
        raise AppError('Enter a valid reminder date and time.')
    db.q('INSERT INTO reminders(salesman_id,order_id,lead_id,title,due_at) VALUES (%s,%s,%s,%s,%s)',
         [sid, order_id or None, lead_id or None, required('title', 200), date.strftime('%Y-%m-%d %H:%M:%S')])


def _team_sync(u):
    require_manager(u)
    result = sync_team(force=True)
    if result['error']:
        raise AppError(result['error'])
    session['flash'] = 'ERP sync complete: %d added, %d updated.' % (result['added'], result['updated'])



def _user_update(u):
    require_manager(u)
    user_id = to_int(val('id'))
    record = db.one('SELECT * FROM users WHERE id=%s', [user_id])
    if not record:
        raise AppError('Team member unavailable.')
    if u['role'] == 'hr' and record['role'] in ('admin', 'superadmin'):
        raise AppError('Only an administrator can edit an administrator account.')
    sales_side = record['role'] in ('salesman', 'freelancer')
    scheme_id = to_int(val('commission_scheme_id')) or None
    if record['role'] not in ('salesman', 'freelancer'):
        scheme_id = None
    elif scheme_id and not db.one('SELECT id FROM commission_schemes WHERE id=%s AND is_default=0', [scheme_id]):
        raise AppError('Commission scheme unavailable.')
    target = positive('monthly_target', True) if sales_side else record['monthly_target']
    basic_pay = positive('basic_pay', True) if val('basic_pay') != '' else 0
    pan = val('pan_number', 20).upper()
    if pan and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', pan):
        raise AppError('Enter a valid PAN number.')
    bank_name = val('bank_name', 120)
    account = val('bank_account', 40)
    if account and not re.match(r'^[0-9]{6,20}$', account):
        raise AppError('Enter a valid bank account number.')
    ifsc = val('bank_ifsc', 20).upper()
    if ifsc and not re.match(r'^[A-Z]{4}0[A-Z0-9]{6}$', ifsc):
        raise AppError('Enter a valid IFSC code.')
    active = 1 if val('active') == '1' or int(record['id']) == int(u['id']) else 0
    db.begin()
    db.q('UPDATE users SET monthly_target=%s,commission_scheme_id=%s,active=%s,basic_pay=%s,pan_number=%s,bank_name=%s,bank_account=%s,bank_ifsc=%s WHERE id=%s',
         [target, scheme_id, active, basic_pay, pan or None, bank_name or None, account or None, ifsc or None, user_id])
    sync_rates()
    db.commit()


def _employee_date(key, label, past_only):
    text = val(key)
    if text == '':
        raise AppError(label + ' is required.')
    try:
        parsed = datetime.strptime(text, '%Y-%m-%d')
    except ValueError:
        parsed = None
    if parsed is None or parsed.strftime('%Y-%m-%d') != text or parsed.year < 1900:
        raise AppError('Enter a valid ' + label.lower() + '.')
    if past_only and text >= today():
        raise AppError(label + ' must be in the past.')
    return text


def _employee_create(u):
    require_manager(u)
    name = required('name', 120)
    phone = re.sub(r'[^0-9]', '', required('phone', 30))
    if len(phone) < 10 or len(phone) > 15:
        raise AppError('Enter a valid phone number.')
    email = required('email', 190).lower()
    if not EMAIL_RE.match(email):
        raise AppError('Enter a valid email address.')
    role = val('role')
    if role not in EMPLOYMENT_TYPE_BY_ROLE:
        raise AppError('Choose a role.')
    gender = required('gender', 60)
    company = required('company', 140)
    birth = _employee_date('date_of_birth', 'Date of birth', True)
    joining = _employee_date('date_of_joining', 'Date of joining', False)
    if db.one('SELECT id FROM users WHERE username=%s', [phone]):
        raise AppError('An employee with this phone number already exists.')
    if db.one('SELECT id FROM users WHERE email=%s', [email]):
        raise AppError('An employee with this email already exists.')
    code, result = create_employee(name, phone, email, role, gender, birth, joining, company)
    if result['error']:
        session['flash'] = 'Employee %s was created in ERP, but the app account could not be synced yet.' % code
    else:
        session['flash'] = 'Employee %s added to ERP.' % (code or name)


def _user_delete(u):
    require_manager(u)
    user_id = to_int(val('id'))
    record = db.one('SELECT * FROM users WHERE id=%s', [user_id])
    if not record:
        raise AppError('User unavailable.')
    if int(record['id']) == int(u['id']):
        raise AppError('You cannot delete your own account.')
    if u['role'] == 'hr' and record['role'] in ('admin', 'superadmin'):
        raise AppError('Only an administrator can remove an administrator account.')
    if record['role'] in ('admin', 'superadmin') and int(db.one("SELECT COUNT(*) n FROM users WHERE role IN ('admin','superadmin') AND active=1 AND id<>%s", [user_id])['n']) == 0:
        raise AppError('The last active administrator cannot be deleted.')
    delete_erp_employee(str(record.get('employee_id') or '').strip())
    try:
        db.begin()
        db.q('DELETE FROM users WHERE id=%s', [user_id])
        db.commit()
    except db.MySQLError:
        db.rollback()
        db.q('UPDATE users SET active=0 WHERE id=%s', [user_id])
        reset_user_cache()
        session['flash'] = '%s has leads, orders or other history, so the account was disabled and kept for records.' % record['name']
        return
    avatars._remove(record.get('avatar'))
    sync_rates()
    session['flash'] = '%s was deleted.' % record['name']


def _scheme_ranges():
    raw = post().get('ranges', {})
    if not isinstance(raw, dict):
        raise AppError('Invalid quantity ranges.')
    rows = []
    for key in sorted(raw, key=lambda k: to_int(k)):
        row = raw[key]
        if not isinstance(row, dict):
            continue
        low, high, pct = [str(row.get(name, '')).strip() for name in ('min', 'max', 'pct')]
        if low == '' and high == '' and pct == '':
            continue
        if not low.isdigit() or int(low) < 1 or int(low) > 1000000:
            raise AppError('Enter a valid starting quantity for every range.')
        if high != '' and (not high.isdigit() or int(high) < int(low) or int(high) > 1000000):
            raise AppError('The end quantity must be at least the start quantity.')
        if not is_numeric(pct) or float(pct) < 0 or float(pct) > 100:
            raise AppError('Range commission must be between 0 and 100.')
        rows.append((int(low), int(high) if high != '' else None, php_round(float(pct), 2)))
    rows.sort(key=lambda r: r[0])
    for index, row in enumerate(rows[1:], 1):
        previous = rows[index - 1]
        if previous[1] is None or row[0] < previous[1]:
            raise AppError('Quantity ranges must not overlap. Leave the end blank only on the last range.')
    return rows


def _commission_scheme(u):
    require_manager(u)
    scheme_id = to_int(val('scheme_id')) or 0
    existing = db.one('SELECT id,is_default FROM commission_schemes WHERE id=%s', [scheme_id]) if scheme_id else None
    if scheme_id and not existing:
        raise AppError('Commission scheme unavailable.')
    name = required('name', 150)
    kind = val('type')
    if kind not in ('fixed', 'range'):
        raise AppError('Choose a commission type.')
    if db.one('SELECT id FROM commission_schemes WHERE LOWER(name)=LOWER(%s) AND id<>%s', [name, scheme_id]):
        raise AppError('A commission scheme with this name already exists.')
    percentage = 0
    ranges = []
    if kind == 'fixed':
        percentage = positive('percentage', True)
        if percentage > 100:
            raise AppError('Percentage must be between 0 and 100.')
    else:
        ranges = _scheme_ranges()
        if not ranges:
            raise AppError('Add at least one quantity range.')
    is_default = bool(existing and int(existing['is_default']))
    active = 1 if is_default or val('active') == '1' else 0
    db.begin()
    if scheme_id:
        db.q('UPDATE commission_schemes SET name=%s,type=%s,percentage=%s,active=%s WHERE id=%s', [name, kind, percentage, active, scheme_id])
    else:
        db.q('INSERT INTO commission_schemes(name,type,percentage,active,created_by) VALUES (%s,%s,%s,%s,%s)', [name, kind, percentage, active, u['id']])
        scheme_id = int(db.insert_id())
    db.q('DELETE FROM commission_scheme_ranges WHERE scheme_id=%s', [scheme_id])
    for low, high, pct in ranges:
        db.q('INSERT INTO commission_scheme_ranges(scheme_id,min_qty,max_qty,percentage) VALUES (%s,%s,%s,%s)', [scheme_id, low, high, pct])
    sync_rates()
    db.commit()


def _commission_scheme_delete(u):
    require_manager(u)
    scheme_id = to_int(val('scheme_id'))
    scheme = db.one('SELECT id,is_default FROM commission_schemes WHERE id=%s', [scheme_id])
    if not scheme:
        raise AppError('Commission scheme unavailable.')
    if int(scheme['is_default']):
        raise AppError('The default commission scheme cannot be deleted.')
    used = int(db.one('SELECT COUNT(*) n FROM users WHERE commission_scheme_id=%s', [scheme_id])['n'])
    if used:
        raise AppError('This scheme is assigned to %d team member(s). Reassign them first.' % used)
    db.begin()
    db.q('DELETE FROM commission_scheme_ranges WHERE scheme_id=%s', [scheme_id])
    db.q('DELETE FROM commission_schemes WHERE id=%s', [scheme_id])
    db.commit()


def _commission_assign(u):
    require_manager(u)
    user_id = to_int(val('user_id'))
    if not db.one("SELECT id FROM users WHERE id=%s AND role IN ('salesman','freelancer')", [user_id]):
        raise AppError('Only salesmen and freelancers can be assigned a commission scheme.')
    scheme_id = to_int(val('commission_scheme_id')) or None
    if scheme_id and not db.one('SELECT id FROM commission_schemes WHERE id=%s AND is_default=0', [scheme_id]):
        raise AppError('Commission scheme unavailable.')
    db.begin()
    db.q('UPDATE users SET commission_scheme_id=%s WHERE id=%s', [scheme_id, user_id])
    sync_rates()
    db.commit()


def _password(u):
    if not verify_password(val('current_password'), u['password']):
        raise AppError('Current password is incorrect.')
    new = required('password')
    if utf8_len(new) < 12:
        raise AppError('Use at least 12 characters.')
    db.q('UPDATE users SET password=%s,must_change_password=0 WHERE id=%s', [hash_password(new), u['id']])
    session.regenerate()


def _password_reset(u):
    if u['role'] != 'admin':
        raise AppError('Administrator access required.')
    user_id = to_int(val('id'))
    record = db.one('SELECT id,name,role FROM users WHERE id=%s', [user_id])
    if not record or int(record['id']) == int(u['id']):
        raise AppError('Team member unavailable.')
    temp = secrets.token_urlsafe(9)
    db.q('UPDATE users SET password=%s,must_change_password=1 WHERE id=%s', [hash_password(temp), user_id])
    session['flash'] = 'Temporary password for %s: %s (shown once; they must change it at next login).' % (record['name'], temp)


def _attendance(u):
    db.begin()
    hr_lock(int(u['id']))
    if db.one("SELECT id FROM leave_requests WHERE user_id=%s AND status='approved' AND start_date<=%s AND end_date>=%s", [u['id'], today(), today()]):
        raise AppError('You have approved leave today. Contact admin before checking in.')
    lat, lon, acc = val('latitude'), val('longitude'), val('accuracy')
    if not is_numeric(lat) or not is_numeric(lon) or not is_numeric(acc) or abs(float(lat)) > 90 or abs(float(lon)) > 180 or float(acc) < 0:
        raise AppError('Valid GPS location is required.')
    upload = files().get('selfie')
    limit = 5 * 1024 * 1024
    data = read_upload(upload, limit)
    if data is None or not data or len(data) > limit:
        raise AppError('Capture a selfie below 5 MB.')
    info = image_info(data)
    if not info or info[0] not in ('image/jpeg', 'image/png', 'image/webp') or info[1] > 6000 or info[2] > 6000:
        raise AppError('Use a valid JPG, PNG or WebP selfie.')
    name = secrets.token_hex(24) + '.' + {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp'}[info[0]]
    config.SELFIE_DIR.mkdir(parents=True, exist_ok=True)
    path = config.SELFIE_DIR / name
    try:
        with open(path, 'wb') as handle:
            handle.write(data)
    except OSError:
        raise AppError('Unable to save selfie.')
    try:
        db.q('INSERT INTO attendance(user_id,day,punched_at,latitude,longitude,accuracy,selfie) VALUES (%s,%s,%s,%s,%s,%s,%s)',
             [u['id'], today(), now().strftime('%Y-%m-%d %H:%M:%S'), lat, lon, acc, name])
        db.commit()
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


SIMPLE_ACTIONS = {
    'lead': lead_create,
    'lead_update': lead_update,
    'lead_status': _lead_status,
    'order': _order,
    'stage': _stage,
    'reminder': _reminder,
    'team_sync': _team_sync,
    'employee_create': _employee_create,
    'user_delete': _user_delete,
    'user_update': _user_update,
    'avatar_upload': avatar_upload,
    'commission_scheme': _commission_scheme,
    'commission_scheme_delete': _commission_scheme_delete,
    'commission_assign': _commission_assign,
    'password': _password,
    'user_password_reset': _password_reset,
    'attendance': _attendance,
}


def _mark_done(u):
    record = owner('reminders', to_int(val('id')), u)
    if int(record['done'] or 0):
        return
    db.q('UPDATE reminders SET done=1 WHERE id=%s', [record['id']])
    db.q("INSERT INTO reminder_events(reminder_id,actor_id,kind,from_due,to_due) VALUES (%s,%s,'done',%s,%s)", [record['id'], u['id'], record['due_at'], record['due_at']])


def _reminder_reschedule(u):
    record = owner('reminders', to_int(val('id')), u)
    text = val('due_at')
    try:
        date = datetime.strptime(text, '%Y-%m-%dT%H:%M')
    except ValueError:
        date = None
    if date is None or date.strftime('%Y-%m-%dT%H:%M') != text:
        raise AppError('Enter a valid reminder date and time.')
    db.q('UPDATE reminders SET due_at=%s,done=0 WHERE id=%s', [date.strftime('%Y-%m-%d %H:%M:%S'), record['id']])
    db.q("INSERT INTO reminder_events(reminder_id,actor_id,kind,from_due,to_due) VALUES (%s,%s,'rescheduled',%s,%s)",
         [record['id'], u['id'], record['due_at'], date.strftime('%Y-%m-%d %H:%M:%S')])


SIMPLE_ACTIONS['done'] = _mark_done
SIMPLE_ACTIONS['reminder_reschedule'] = _reminder_reschedule
SIMPLE_ACTIONS['customer_create'] = customer_create
SIMPLE_ACTIONS['delete_customer'] = customer_delete
SIMPLE_ACTIONS['so_assign'] = so_assign
SIMPLE_ACTIONS['order_assign'] = order_assign
SIMPLE_ACTIONS['so_delete'] = so_delete


def _dispatch(action, u):
    if action == 'login':
        _login()
    if not u:
        raise AppError('Please sign in.')
    if u.get('must_change_password') and action not in ('password', 'logout'):
        raise AppError('Set a new password before continuing.')
    if u['role'] == 'freelancer' and action in ('attendance', 'leave_request', 'workdays'):
        raise AppError('Attendance is not available for freelancers.')
    if task_action(action, u) or deletion_action(action, u) or qt_action(action, u) or dh_action(action, u) or stock_action(action, u) or wf_action(action, u) or hr_action(action, u) or delivery_action(action, u) or vehicle_action(action, u) or receipt_action(action, u) or invoice_action(action, u) or permission_action(action, u) or payables_action(action, u) or lead_action(action, u):
        session['flash'] = 'Saved successfully.'
        return
    if action == 'logout':
        session.destroy()
        redirect('/')
    if action in ('product', 'product_update'):
        raise AppError('Products are managed by the ERP API.')
    handler = SIMPLE_ACTIONS.get(action)
    if handler is None:
        raise AppError('Unknown action.')
    handler(u)


def handle_post():
    valid_csrf = False
    action = ''
    try:
        if not hash_equals(csrf_token(), post().get('csrf', '')):
            raise AppError('Session expired. Reload and try again.')
        valid_csrf = True
        action = val('action')
        _dispatch(action, user())
        if action in SAVE_FORM_ACTIONS:
            session.pop('save_form', None)
        if 'flash' not in session:
            session['flash'] = 'Saved successfully.'
    except Redirect:
        raise
    except Exception as exc:
        if valid_csrf and action in SAVE_FORM_ACTIONS:
            saved = dict(post())
            saved.pop('csrf', None)
            session['save_form'] = saved
        try:
            db.rollback()
        except Exception:
            pass
        if isinstance(exc, db.MySQLError):
            reference = secrets.token_hex(4)
            current_app.logger.error('Save reference %s action %s: %r', reference, action or 'unknown', exc)
            if exc.args and exc.args[0] == 1062:
                session['error'] = 'This record already exists (daily attendance, email or order reference).'
            elif exc.args and exc.args[0] == 2059:
                session['error'] = 'Database authentication is not configured for this application. Ask the database administrator to switch the ZIVOC application account to a password-compatible MariaDB authentication plugin; no quotation SQL update is required.'
            else:
                session['error'] = 'Database save failed (reference %s). Check the server log and database configuration; entered values have been retained.' % reference
        elif isinstance(exc, AppError):
            session['error'] = str(exc)
        else:
            current_app.logger.exception('Unhandled error in action %s', action or 'unknown')
            session['error'] = 'The request could not be completed. Check the server log.'
    to_list = session.pop('quote_to_list', None)
    created = session.pop('quote_created_order', None)
    go_orders = session.pop('go_orders', None)
    go_delivery = session.pop('go_delivery', None)
    back_to_order = session.pop('back_to_order', None)
    go_receipts = session.pop('go_receipts', None)
    if back_to_order and 'error' not in session:
        return redirect_response('/?page=quotation_create&id=%d&view=order' % int(back_to_order))
    if go_receipts and 'error' not in session:
        return redirect_response('/?page=order_receipts&order=%d' % int(go_receipts))
    if go_delivery and 'error' not in session:
        return redirect_response('/?page=delivery')
    if go_orders and 'error' not in session:
        return redirect_response('/?page=orders')
    if to_list and 'error' not in session:
        return redirect_response('/?page=quotations')
    if created is not None:
        created = int(created)
        quote = db.one('SELECT id FROM wf_quotations WHERE order_id=%s', [created])
        if val_safe('print_after') == '1' and quote:
            return redirect_response('/workflow-file?quotation=%d' % int(quote['id']))
        return redirect_response('/?page=order&id=%d#wf-quotation' % created)
    page = request.args.get('page', 'home')
    if action in ('lead', 'lead_update') and 'error' not in session:
        page = 'leads'
    if page not in PAGES:
        page = 'home'
    context = ''
    if 'employee_id' in request.args:
        context += '&employee_id=%d' % to_int(request.args.get('employee_id'))
    month = request.args.get('month', '')
    if month and MONTH_RE.match(month):
        from urllib.parse import quote as urlquote
        context += '&month=' + urlquote(month, safe='')
    target = '/?page=' + page + context
    if 'id' in request.args:
        target += '&id=%d' % to_int(request.args.get('id'))
    if request.args.get('from') == 'order' and page in ('survey', 'quotation_create'):
        target += '&from=order' if page == 'survey' else '&view=order'
    if request.args.get('item') and page == 'survey':
        target += '&item=%d' % to_int(request.args.get('item'))
    if page == 'stocks':
        from urllib.parse import urlencode
        keep = {key: request.args[key] for key in ('view', 'p') + FILTER_KEYS if request.args.get(key)}
        if keep:
            target += '&' + urlencode(keep)
    if page == request.args.get('page', 'home') and not (action in ('lead', 'lead_update') and 'error' not in session):
        from urllib.parse import urlencode as _enc
        handled = {'page', 'employee_id', 'month', 'id', 'item', 'csrf', 'action'}
        if page in ('survey', 'quotation_create'):
            handled.add('from')
        if page == 'stocks':
            handled.update(('view', 'p') + tuple(FILTER_KEYS))
        extra = [(k, v) for k, vs in request.args.lists() if k not in handled for v in vs]
        if extra:
            target += '&' + _enc(extra)
    return redirect_response(target)


def val_safe(key):
    try:
        return val(key)
    except AppError:
        return ''


def redirect_response(location):
    from flask import redirect as flask_redirect
    return flask_redirect(location, 303)

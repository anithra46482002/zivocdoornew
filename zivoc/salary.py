import json
import re

from flask import request

from . import db
from .core import AppError, now, post
from .helpers import required, to_int, val

PERIOD_RE = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')
PAN_RE = re.compile(r'^[A-Z]{5}[0-9]{4}[A-Z]$')
IFSC_RE = re.compile(r'^[A-Z]{4}0[A-Z0-9]{6}$')
HR_TABS = ('templates', 'assign', 'send')
FIN_TABS = ('pending', 'approved')


def _require_hr(u):
    if u['role'] != 'hr':
        raise AppError('HR access required.')


def _require_finance(u):
    if u['role'] != 'finance':
        raise AppError('Finance access required.')


def _money(value):
    return round(float(value or 0), 2)


def _templates():
    templates = db.rows('SELECT id,name,inc_basic,inc_pan,inc_bank FROM salary_templates ORDER BY name')
    fields = {}
    for row in db.rows('SELECT template_id,name,kind,amount FROM salary_template_fields ORDER BY sort_order,id'):
        row['amount'] = _money(row['amount'])
        fields.setdefault(int(row['template_id']), []).append(row)
    for t in templates:
        t['fields'] = fields.get(int(t['id']), [])
        t['additions'] = [f for f in t['fields'] if f['kind'] == 'addition']
        t['deductions'] = [f for f in t['fields'] if f['kind'] == 'deduction']
    return templates


def _bank_text(emp):
    parts = [str(emp.get('bank_name') or '').strip(), str(emp.get('bank_account') or '').strip(), str(emp.get('bank_ifsc') or '').strip()]
    return ' / '.join(p for p in parts if p)


def _slip(emp, template):
    basic = _money(emp.get('basic_pay')) if template['inc_basic'] else 0.0
    additions = [{'name': f['name'], 'amount': _money(f['amount'])} for f in template['additions']]
    deductions = [{'name': f['name'], 'amount': _money(f['amount'])} for f in template['deductions']]
    add_total = round(sum(a['amount'] for a in additions), 2)
    ded_total = round(sum(d['amount'] for d in deductions), 2)
    slip = {'basic': basic, 'include_basic': bool(template['inc_basic']), 'additions': additions, 'deductions': deductions,
            'additions_total': add_total, 'deductions_total': ded_total, 'net': round(basic + add_total - ded_total, 2)}
    if template['inc_pan']:
        slip['pan'] = str(emp.get('pan_number') or '')
    if template['inc_bank']:
        slip['bank_name'] = str(emp.get('bank_name') or '')
        slip['bank_account'] = str(emp.get('bank_account') or '')
        slip['bank_ifsc'] = str(emp.get('bank_ifsc') or '')
    return slip


def _employees():
    return db.rows('SELECT u.id,u.name,u.role,u.basic_pay,u.pan_number,u.bank_name,u.bank_account,u.bank_ifsc,u.salary_template_id,t.name template_name '
                   'FROM users u LEFT JOIN salary_templates t ON t.id=u.salary_template_id WHERE u.active=1 ORDER BY u.name')


def ctx_payables_salary(u):
    if u['role'] == 'hr':
        tab = request.args.get('tab')
        tab = tab if tab in HR_TABS else 'templates'
        period = request.args.get('month', '')
        period = period if PERIOD_RE.match(period) else now().strftime('%Y-%m')
        templates = _templates()
        by_id = {int(t['id']): t for t in templates}
        employees = _employees()
        status = {int(r['user_id']): r for r in db.rows('SELECT user_id,status,net_pay,approved_at FROM salary_submissions WHERE period=%s', [period])}
        for emp in employees:
            template = by_id.get(int(emp['salary_template_id'])) if emp['salary_template_id'] else None
            emp['net'] = _slip(emp, template)['net'] if template else None
            emp['submission'] = status.get(int(emp['id']))
            emp['basic_pay'] = _money(emp['basic_pay'])
        return {'sal_role': 'hr', 'sal_tab': tab, 'sal_period': period, 'sal_templates': templates, 'sal_employees': employees,
                'sal_pending': sum(1 for e in employees if e['submission'] and e['submission']['status'] == 'pending')}
    tab = 'approved' if request.args.get('tab') == 'approved' else 'pending'
    counts = db.one("SELECT SUM(status='pending') p,SUM(status='approved') a FROM salary_submissions") or {}
    rows = db.rows('SELECT s.id,s.period,s.template_name,s.net_pay,s.details,s.status,s.submitted_at,s.approved_at,u.name employee,u.employee_id '
                   'FROM salary_submissions s JOIN users u ON u.id=s.user_id WHERE s.status=%s ORDER BY ' +
                   ('s.approved_at DESC,s.id DESC' if tab == 'approved' else 's.submitted_at DESC,s.id DESC') + ' LIMIT 1000', [tab])
    for row in rows:
        try:
            row['slip'] = json.loads(row['details'] or '{}')
        except ValueError:
            row['slip'] = {}
        row['net_pay'] = _money(row['net_pay'])
    return {'sal_role': 'finance', 'sal_tab': tab, 'sal_rows': rows, 'sal_pending': int(counts.get('p') or 0), 'sal_approved': int(counts.get('a') or 0),
            'sal_total': round(sum(r['net_pay'] for r in rows), 2)}


def _template_fields():
    raw = post().get('fields', {})
    items = raw.values() if isinstance(raw, dict) else []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name', '')).strip()
        amount_text = str(item.get('amount', '')).strip()
        if name == '' and amount_text == '':
            continue
        if name == '':
            raise AppError('Enter a name for every field.')
        if len(name) > 120:
            raise AppError('Field name is too long.')
        kind = item.get('kind')
        if kind not in ('addition', 'deduction'):
            raise AppError('Select addition or deduction for ' + name + '.')
        try:
            amount = float(amount_text)
        except ValueError:
            raise AppError('Enter a valid amount for ' + name + '.')
        if amount != amount or amount < 0 or amount > 999999999:
            raise AppError('Enter a valid amount for ' + name + '.')
        out.append((name, kind, round(amount, 2)))
    if len(out) > 50:
        raise AppError('A template can have at most 50 fields.')
    return out


def _template_save(u):
    _require_hr(u)
    template_id = to_int(val('template_id'))
    name = required('name', 120)
    if template_id and not db.one('SELECT id FROM salary_templates WHERE id=%s', [template_id]):
        raise AppError('Salary template unavailable.')
    if db.one('SELECT id FROM salary_templates WHERE name=%s AND id<>%s', [name, template_id]):
        raise AppError('A salary template with this name already exists.')
    fields = _template_fields()
    flags = [1 if val('inc_basic') == '1' else 0, 1 if val('inc_pan') == '1' else 0, 1 if val('inc_bank') == '1' else 0]
    db.begin()
    if template_id:
        db.q('UPDATE salary_templates SET name=%s,inc_basic=%s,inc_pan=%s,inc_bank=%s WHERE id=%s', [name] + flags + [template_id])
        db.q('DELETE FROM salary_template_fields WHERE template_id=%s', [template_id])
    else:
        db.q('INSERT INTO salary_templates (name,inc_basic,inc_pan,inc_bank,created_by) VALUES (%s,%s,%s,%s,%s)', [name] + flags + [int(u['id'])])
        template_id = db.insert_id()
    for order, (fname, kind, amount) in enumerate(fields):
        db.q('INSERT INTO salary_template_fields (template_id,name,kind,amount,sort_order) VALUES (%s,%s,%s,%s,%s)', [template_id, fname, kind, amount, order])
    db.commit()


def _template_delete(u):
    _require_hr(u)
    template_id = to_int(val('template_id'))
    if not db.one('SELECT id FROM salary_templates WHERE id=%s', [template_id]):
        raise AppError('Salary template unavailable.')
    db.begin()
    db.q('UPDATE users SET salary_template_id=NULL WHERE salary_template_id=%s', [template_id])
    db.q('DELETE FROM salary_templates WHERE id=%s', [template_id])
    db.commit()


def _assign(u):
    _require_hr(u)
    user_id = to_int(val('user_id'))
    template_id = to_int(val('template_id')) or None
    if not db.one('SELECT id FROM users WHERE id=%s AND active=1', [user_id]):
        raise AppError('Employee unavailable.')
    if template_id and not db.one('SELECT id FROM salary_templates WHERE id=%s', [template_id]):
        raise AppError('Salary template unavailable.')
    db.q('UPDATE users SET salary_template_id=%s WHERE id=%s', [template_id, user_id])


def _ids(key):
    raw = post().get(key, {})
    values = raw.values() if isinstance(raw, dict) else []
    return sorted({int(v) for v in values if str(v).isdigit()})


def _send(u):
    _require_hr(u)
    period = val('period')
    if not PERIOD_RE.match(period):
        raise AppError('Select a valid salary month.')
    ids = _ids('ids')
    if not ids:
        raise AppError('Select at least one employee.')
    marks = ','.join(['%s'] * len(ids))
    employees = db.rows('SELECT * FROM users WHERE active=1 AND id IN (' + marks + ')', ids)
    if len(employees) != len(ids):
        raise AppError('Some selected employees are unavailable. Reload and try again.')
    templates = {int(t['id']): t for t in _templates()}
    prepared = []
    for emp in employees:
        template = templates.get(int(emp['salary_template_id'])) if emp['salary_template_id'] else None
        if not template:
            raise AppError('%s has no salary template assigned.' % emp['name'])
        if template['inc_basic'] and _money(emp['basic_pay']) <= 0:
            raise AppError('%s has no basic pay set.' % emp['name'])
        if template['inc_pan'] and not str(emp['pan_number'] or '').strip():
            raise AppError('%s has no PAN number set.' % emp['name'])
        if template['inc_bank'] and not (str(emp['bank_account'] or '').strip() and str(emp['bank_ifsc'] or '').strip()):
            raise AppError('%s has incomplete bank details.' % emp['name'])
        slip = _slip(emp, template)
        slip['employee'] = emp['name']
        slip['period'] = period
        prepared.append((emp, template, slip))
    db.begin()
    stamp = now().strftime('%Y-%m-%d %H:%M:%S')
    for emp, template, slip in prepared:
        existing = db.one('SELECT id,status FROM salary_submissions WHERE user_id=%s AND period=%s FOR UPDATE', [emp['id'], period])
        if existing and existing['status'] == 'approved':
            raise AppError('Salary for %s is already approved for %s.' % (emp['name'], period))
        payload = json.dumps(slip)
        if existing:
            db.q("UPDATE salary_submissions SET template_name=%s,net_pay=%s,details=%s,status='pending',submitted_by=%s,submitted_at=%s,approved_by=NULL,approved_at=NULL WHERE id=%s",
                 [template['name'], slip['net'], payload, int(u['id']), stamp, existing['id']])
        else:
            db.q("INSERT INTO salary_submissions (user_id,period,template_name,net_pay,details,status,submitted_by,submitted_at) VALUES (%s,%s,%s,%s,%s,'pending',%s,%s)",
                 [emp['id'], period, template['name'], slip['net'], payload, int(u['id']), stamp])
    db.commit()


def _approve(u):
    _require_finance(u)
    ids = _ids('ids')
    if not ids:
        raise AppError('Select at least one salary submission.')
    marks = ','.join(['%s'] * len(ids))
    db.begin()
    rows = db.rows("SELECT id FROM salary_submissions WHERE status='pending' AND id IN (" + marks + ') FOR UPDATE', ids)
    if len(rows) != len(ids):
        raise AppError('Some selected submissions are already approved or unavailable. Reload and try again.')
    db.q("UPDATE salary_submissions SET status='approved',approved_by=%s,approved_at=%s WHERE id IN (" + marks + ')',
         [int(u['id']), now().strftime('%Y-%m-%d %H:%M:%S')] + ids)
    db.commit()


ACTIONS = {'salary_template_save': _template_save, 'salary_template_delete': _template_delete, 'salary_assign': _assign,
           'salary_send': _send, 'salary_approve': _approve}


def salary_action(action, u):
    handler = ACTIONS.get(action)
    if handler is None:
        return False
    handler(u)
    return True

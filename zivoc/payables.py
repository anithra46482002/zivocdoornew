import logging
from flask import session

from . import config, db
from .core import AppError, now, post, today
from .erporders import _call, _headers
from .helpers import order_label, privileged
from .salary import salary_action

log = logging.getLogger(__name__)
SELECT = ('SELECT c.id,c.order_id,c.salesman_id,c.erp_journal_entry,c.released_at,c.amount final,COALESCE(c.discount,0) discount,'
          'COALESCE(c.gross,c.amount+COALESCE(c.discount,0)) commission,u.name salesman,u.employee_id,o.customer,o.salesman_id order_salesman_id,q.id quote_id,q.quote_date '
          'FROM commissions c JOIN users u ON u.id=c.salesman_id JOIN orders o ON o.id=c.order_id LEFT JOIN wf_quotations q ON q.order_id=c.order_id '
          "WHERE c.status='approved' AND ")


def _voucher(row):
    if row.get('quote_id'):
        return 'ZIV-Q-' + str(row['quote_date'])[:4] + '-' + str(int(row['quote_id'])).zfill(5)
    return order_label(row['order_id'])


def ctx_payables_commission(u):
    from flask import request
    tab = 'released' if request.args.get('tab') == 'released' else 'not_released'
    counts = db.one("SELECT SUM(erp_journal_entry IS NULL) n,SUM(erp_journal_entry IS NOT NULL) r FROM commissions WHERE status='approved'") or {}
    released = tab == 'released'
    clause = 'c.erp_journal_entry IS NOT NULL' if released else 'c.erp_journal_entry IS NULL'
    order = 'c.released_at DESC,c.id DESC' if released else 'COALESCE(c.approved_at,c.created_at) DESC,c.id DESC'
    rows = db.rows(SELECT + clause + ' ORDER BY ' + order + ' LIMIT 1000')
    for row in rows:
        row['voucher'] = _voucher(row)
        for key in ('final', 'discount', 'commission'):
            row[key] = float(row[key] or 0)
    return {'pc_can_release': privileged(u) or bool(u.get('is_super')), 'pc_tab': tab, 'pc_rows': rows, 'pc_not_released': int(counts.get('n') or 0), 'pc_released': int(counts.get('r') or 0),
            'pc_total': round(sum(r['final'] for r in rows), 2)}


def _account(company, name, override):
    if override:
        return override
    data = _call('GET', '/api/resource/Account', params={
        'filters': '[["company","=","%s"],["account_name","=","%s"],["is_group","=",0]]' % (company.replace('"', ''), name),
        'fields': '["name"]', 'limit_page_length': 1}).get('data') or []
    if not data:
        raise AppError('ERPNext account "%s" was not found for %s.' % (name, company))
    return data[0]['name']


def _submit(doc):
    draft = _call('POST', '/api/resource/Journal Entry', json=doc).get('data') or {}
    name = draft.get('name')
    if not name:
        raise AppError('ERPNext did not return a journal entry.')
    try:
        _call('POST', '/api/method/frappe.client.submit', json={'doc': draft})
    except AppError:
        try:
            import requests
            requests.delete(config.ERP_BASE_URL + '/api/resource/Journal Entry/' + name, headers=_headers(), timeout=(5, 20))
        except Exception:
            log.exception('Could not remove draft journal entry %s', name)
        raise
    return name


def release_commissions(ids, u):
    if not (privileged(u) or bool(u.get('is_super'))):
        raise AppError('You do not have permission to release commissions.')
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    ids = sorted({int(i) for i in ids if str(i).isdigit()})
    if not ids:
        raise AppError('Select at least one commission to release.')
    marks = ','.join(['%s'] * len(ids))
    scope = '' if (u['role'] == 'admin' or bool(u.get('is_super'))) else ' AND c.salesman_id=%s'
    params = list(ids) + ([] if not scope else [int(u['id'])])
    params = list(ids) + ([] if not scope else [int(u['id'])])
    rows = db.rows(SELECT + 'c.id IN (' + marks + ')' + scope + ' ORDER BY c.id FOR UPDATE', params)
    if len(rows) != len(ids) or any(r['erp_journal_entry'] for r in rows):
        raise AppError('Some selected commissions are already released or unavailable. Reload and try again.')
    for row in rows:
        if int(row['order_salesman_id']) != int(row['salesman_id']):
            raise AppError('The commission salesman does not match the linked order.')
        if not row['employee_id']:
            raise AppError('%s has no ERPNext employee linked.' % row['salesman'])
        if float(row['final'] or 0) <= 0:
            raise AppError('Commission for order %s has no payable amount.' % row['order_id'])
    company = config.ERP_COMPANY
    debit = _account(company, 'Commissions on Sales', config.ERP_COMMISSION_ACCOUNT)
    credit = _account(company, 'Payroll Payable', config.ERP_PAYROLL_ACCOUNT)
    accounts = []
    for row in rows:
        amount = round(float(row['final']), 2)
        remark = 'Commission for order %s' % _voucher(row)
        party = {'party_type': 'Employee', 'party': row['employee_id'], 'user_remark': remark}
        accounts.append(dict(party, account=debit, debit_in_account_currency=amount, credit_in_account_currency=0))
        accounts.append(dict(party, account=credit, credit_in_account_currency=amount, debit_in_account_currency=0))
    doc = {'doctype': 'Journal Entry', 'voucher_type': 'Journal Entry', 'company': company, 'posting_date': str(today()),
           'user_remark': 'Sales commission released from dashboard by %s' % u['name'], 'accounts': accounts, 'custom_description': 'Sales commission payable released from dashboard by %s' % u['name']}
    name = _submit(doc)
    db.q('UPDATE commissions SET erp_journal_entry=%s,released_at=%s,released_by=%s WHERE id IN (' + marks + ')',
         [name, now().strftime('%Y-%m-%d %H:%M:%S'), int(u['id'])] + ids)
    db.commit()
    return name


def update_commission_amount(commission_id, amount, reason, u):
    if not (u['role'] == 'admin' or bool(u.get('is_super'))):
        raise AppError('Only Admin or Super Admin can edit commission amounts.')
    from decimal import Decimal, InvalidOperation
    try:
        commission_id = int(commission_id)
        new_amount = Decimal(str(amount)).quantize(Decimal('0.01'))
    except (InvalidOperation, TypeError, ValueError):
        raise AppError('Enter a valid commission and amount.')
    if commission_id <= 0:
        raise AppError('Invalid commission.')
    if not new_amount.is_finite() or new_amount <= 0 or new_amount > Decimal('9999999999.99'):
        raise AppError('Commission amount must be a positive valid amount.')
    reason = str(reason or '').strip()
    if not reason or len(reason) > 1000:
        raise AppError('Enter a reason (maximum 1000 characters).')
    db.begin()
    row = db.one('SELECT id,amount,status,erp_journal_entry FROM commissions WHERE id=%s FOR UPDATE', [commission_id])
    if not row or row['status'] != 'approved' or row['erp_journal_entry']:
        raise AppError('This commission is unavailable or has already been released.')
    previous = Decimal(str(row['amount'])).quantize(Decimal('0.01'))
    if previous == new_amount:
        raise AppError('The new amount must differ from the current amount.')
    db.q('UPDATE commissions SET amount=%s WHERE id=%s AND erp_journal_entry IS NULL', [str(new_amount), commission_id])
    db.q('INSERT INTO commission_amount_audit(commission_id,previous_amount,new_amount,reason,updated_by) VALUES (%s,%s,%s,%s,%s)',
         [commission_id, str(previous), str(new_amount), reason, int(u['id'])])
    db.commit()
    return True


def payables_action(action, u):
    if action == 'commission_amount_update':
        data = post()
        update_commission_amount(data.get('commission_id'), data.get('new_amount'), data.get('reason'), u)
        return True
    if salary_action(action, u):
        return True
    if action != 'commission_release':
        return False
    if not (privileged(u) or bool(u.get('is_super'))):
        raise AppError('You do not have permission to release commissions.')
    ids = post().get('ids', {})
    name = release_commissions(list(ids.values()) if isinstance(ids, dict) else [ids], u)
    session['action_flash'] = 'Commission released successfully. Journal Entry: %s' % name
    return True

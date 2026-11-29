import logging

from . import config, db
from .core import AppError, now, post, today
from .erporders import _call, _headers
from .helpers import finance_access, order_label
from .salary import salary_action

log = logging.getLogger(__name__)
SELECT = ('SELECT c.id,c.order_id,c.salesman_id,c.erp_journal_entry,c.released_at,c.amount final,COALESCE(c.discount,0) discount,'
          'COALESCE(c.gross,c.amount+COALESCE(c.discount,0)) commission,u.name salesman,u.employee_id,o.customer,q.id quote_id,q.quote_date '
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
    return {'pc_can_release': finance_access(u), 'pc_tab': tab, 'pc_rows': rows, 'pc_not_released': int(counts.get('n') or 0), 'pc_released': int(counts.get('r') or 0),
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
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    ids = sorted({int(i) for i in ids if str(i).isdigit()})
    if not ids:
        raise AppError('Select at least one commission to release.')
    marks = ','.join(['%s'] * len(ids))
    db.begin()
    rows = db.rows(SELECT + 'c.id IN (' + marks + ') ORDER BY c.id FOR UPDATE', ids)
    if len(rows) != len(ids) or any(r['erp_journal_entry'] for r in rows):
        raise AppError('Some selected commissions are already released or unavailable. Reload and try again.')
    for row in rows:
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


def payables_action(action, u):
    if salary_action(action, u):
        return True
    if action != 'commission_release':
        return False
    if not finance_access(u):
        raise AppError('Only finance users can release commissions.')
    ids = post().get('ids', {})
    release_commissions(list(ids.values()) if isinstance(ids, dict) else [], u)
    return True

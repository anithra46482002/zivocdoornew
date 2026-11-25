import json
import logging
import time
from urllib.parse import urlencode

from . import config, db
from .core import AppError
from .erporders import _call
from .helpers import privileged, require_admin, required, to_int, val

log = logging.getLogger(__name__)
FIELDS = ['name', 'docstatus', 'status', 'grand_total', 'advance_paid']
MISSING = 'Not found in ERP'


def _fetch(names):
    found = {}
    for start in range(0, len(names), 100):
        chunk = names[start:start + 100]
        data = _call('GET', '/api/resource/Sales Order', params={
            'filters': json.dumps([['name', 'in', chunk]]), 'fields': json.dumps(FIELDS), 'limit_page_length': 0,
        }).get('data') or []
        for row in data:
            found[row['name']] = row
    return found


def _changed(old, new):
    return (not old or float(old['grand_total'] or 0) != new['grand_total'] or float(old['advance_paid'] or 0) != new['advance_paid']
            or old['status'] != new['status'] or int(old['docstatus'] or 0) != new['docstatus'])


def sync(names):
    if not names or not config.ERP_TOKEN or not config.ERP_BASE_URL:
        return False
    try:
        found = _fetch(names)
    except AppError:
        log.exception('Sales order sync failed')
        return False
    marks = ','.join(['%s'] * len(names))
    cache = {r['name']: r for r in db.rows('SELECT * FROM erp_sales_orders WHERE name IN (%s)' % marks, names)}
    for name in names:
        row = found.get(name)
        if row:
            new = {'grand_total': round(float(row.get('grand_total') or 0), 2), 'advance_paid': round(float(row.get('advance_paid') or 0), 2),
                   'status': str(row.get('status') or '')[:60], 'docstatus': int(row.get('docstatus') or 0)}
        else:
            old = cache.get(name)
            new = {'grand_total': float(old['grand_total']) if old else 0, 'advance_paid': float(old['advance_paid']) if old else 0,
                   'status': MISSING, 'docstatus': int(old['docstatus']) if old else 0}
        if _changed(cache.get(name), new):
            db.q('INSERT INTO erp_sales_orders(name,grand_total,advance_paid,status,docstatus) VALUES (%s,%s,%s,%s,%s) '
                 'ON DUPLICATE KEY UPDATE grand_total=VALUES(grand_total),advance_paid=VALUES(advance_paid),status=VALUES(status),docstatus=VALUES(docstatus)',
                 [name, new['grand_total'], new['advance_paid'], new['status'], new['docstatus']])
    db.q('UPDATE erp_sales_orders SET synced_at=NOW() WHERE name IN (%s)' % marks, names)
    return True


LIST_FIELDS = ['name', 'docstatus', 'status', 'grand_total', 'advance_paid', 'customer', 'customer_name', 'transaction_date', 'contact_mobile', 'contact_phone']
_state = {'at': 0.0, 'ok': False}


def sync_all():
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        return False
    if time.time() - _state['at'] < 30:
        return _state['ok']
    _state['at'] = time.time()
    try:
        data = _call('GET', '/api/resource/Sales Order', params={'fields': json.dumps(LIST_FIELDS), 'limit_page_length': 0, 'order_by': 'creation desc'}).get('data') or []
    except AppError:
        log.exception('Sales order list sync failed')
        _state['ok'] = False
        return False
    cache = {r['name']: r for r in db.rows('SELECT * FROM erp_sales_orders')}
    seen = set()
    for row in data:
        name = row['name']
        seen.add(name)
        new = {'grand_total': round(float(row.get('grand_total') or 0), 2), 'advance_paid': round(float(row.get('advance_paid') or 0), 2),
               'status': str(row.get('status') or '')[:60], 'docstatus': int(row.get('docstatus') or 0),
               'customer': str(row.get('customer_name') or row.get('customer') or '')[:190],
               'phone': str(row.get('contact_mobile') or row.get('contact_phone') or '')[:40], 'order_date': row.get('transaction_date') or None}
        old = cache.get(name)
        if (_changed(old, new) or str(old.get('customer') or '') != new['customer'] or str(old.get('phone') or '') != new['phone']
                or str(old.get('order_date') or '') != str(new['order_date'] or '')):
            db.q('INSERT INTO erp_sales_orders(name,grand_total,advance_paid,status,docstatus,customer,phone,order_date) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) '
                 'ON DUPLICATE KEY UPDATE grand_total=VALUES(grand_total),advance_paid=VALUES(advance_paid),status=VALUES(status),docstatus=VALUES(docstatus),'
                 'customer=VALUES(customer),phone=VALUES(phone),order_date=VALUES(order_date)',
                 [name, new['grand_total'], new['advance_paid'], new['status'], new['docstatus'], new['customer'], new['phone'], new['order_date']])
    for name, old in cache.items():
        if name not in seen and old['status'] != MISSING:
            db.q('UPDATE erp_sales_orders SET status=%s WHERE name=%s', [MISSING, name])
    db.q('UPDATE erp_sales_orders SET synced_at=NOW()')
    _state['ok'] = True
    return True


def ctx_sales_orders(u, all_access):
    from flask import request
    from .workflow import wf_date
    args = request.args
    live = sync_all()
    missing = [r['n'] for r in db.rows("SELECT DISTINCT o.erp_sales_order n FROM orders o LEFT JOIN erp_sales_orders e ON e.name=o.erp_sales_order "
                                       "WHERE o.erp_sales_order IS NOT NULL AND o.erp_sales_order<>'' AND e.name IS NULL")]
    if missing:
        sync(missing)
    owner = 'COALESCE(e.assigned_to,o.salesman_id)'
    day = 'COALESCE(e.order_date,DATE(o.created_at))'
    party_expr = 'COALESCE(o.customer,e.customer)'
    scope = '1=1' if privileged(u) else owner + '=%d' % int(u['id'])
    where = [scope, 'e.hidden=0']
    params = []
    date_from = date_to = ''
    try:
        date_from = wf_date(args['from']) if args.get('from') else ''
    except AppError:
        date_from = ''
    try:
        date_to = wf_date(args['to']) if args.get('to') else ''
    except AppError:
        date_to = ''
    if date_from:
        where.append(day + '>=%s')
        params.append(date_from)
    if date_to:
        where.append(day + '<=%s')
        params.append(date_to)
    search = args.get('search', '').strip()[:100]
    if search:
        where.append('(' + party_expr + ' LIKE %s OR COALESCE(o.phone,e.phone) LIKE %s OR CAST(o.id AS CHAR) LIKE %s OR e.name LIKE %s OR su.name LIKE %s)')
        params.extend(['%' + search + '%'] * 5)
    party = args.get('party', '').strip()[:100]
    if party:
        where.append(party_expr + ' LIKE %s')
        params.append('%' + party + '%')
    role = args.get('role', '').strip()[:30] if privileged(u) else ''
    if role:
        where.append('su.role=%s')
        params.append(role)
    f_status = []
    for value in args.getlist('status'):
        if value and value not in f_status:
            f_status.append(value[:60])
    status_expr = "COALESCE(NULLIF(e.status,''),'—')"
    base = 'FROM erp_sales_orders e LEFT JOIN orders o ON o.erp_sales_order=e.name LEFT JOIN users su ON su.id=' + owner + ' WHERE '
    status_options = [r['s'] for r in db.rows('SELECT DISTINCT ' + status_expr + ' s ' + base + ' AND '.join(where) + ' ORDER BY s', params)]
    for value in f_status:
        if value not in status_options:
            status_options.append(value)
    status_options.sort()
    if f_status:
        where.append(status_expr + ' IN (%s)' % ','.join(['%s'] * len(f_status)))
        params.extend(f_status)
    clause = ' AND '.join(where)
    live_ok = "e.docstatus<>2 AND COALESCE(e.status,'')<>'" + MISSING + "'"
    agg = db.one(
        'SELECT COUNT(*) n,'
        'COALESCE(SUM(CASE WHEN ' + live_ok + ' THEN e.grand_total END),0) g,'
        'COALESCE(SUM(CASE WHEN ' + live_ok + ' THEN e.advance_paid END),0) a,'
        'COALESCE(SUM(CASE WHEN ' + live_ok + ' THEN GREATEST(ROUND(e.grand_total-e.advance_paid,2),0) END),0) o ' + base + clause, params)
    count = int(agg['n'])
    limit = args.get('limit', '100')
    if limit not in ('100', '250', '500', '1000', 'All'):
        limit = '100'
    size = count if limit == 'All' else int(limit)
    pages = max(1, -(-count // size)) if size else 1
    try:
        page_no = int(args.get('p', 1))
    except ValueError:
        page_no = 1
    page_no = min(max(1, page_no), pages)
    offset = (page_no - 1) * size if limit != 'All' else 0
    tail = '' if limit == 'All' else ' LIMIT %d OFFSET %d' % (size, offset)
    orders = db.rows(
        'SELECT e.name erp_sales_order,o.id,' + party_expr + ' customer,COALESCE(o.phone,e.phone) phone,' + day + ' created_at,su.name salesman,su.id assigned_id,'
        'e.grand_total,e.advance_paid,e.status,e.docstatus ' + base + clause + ' ORDER BY ' + day + ' DESC,e.name DESC' + tail, params)
    rows = []
    for o in orders:
        row = dict(o)
        grand = float(o['grand_total'] or 0)
        allocated = float(o['advance_paid'] or 0)
        cancelled = int(o['docstatus'] or 0) == 2
        row.update({'grand': grand, 'allocated': allocated, 'outstanding': 0.0 if cancelled else max(round(grand - allocated, 2), 0.0),
                    'status': o['status'] or '—', 'known': True, 'created_at': str(o['created_at']) if o['created_at'] else ''})
        rows.append(row)
    synced = (db.one('SELECT MAX(synced_at) s FROM erp_sales_orders') or {}).get('s')
    totals = {'grand': float(agg['g']), 'allocated': float(agg['a']), 'outstanding': float(agg['o'])}
    parties = [r['p'] for r in db.rows(
        'SELECT DISTINCT ' + party_expr + ' p ' + base + scope + " AND e.hidden=0 AND " + party_expr + " IS NOT NULL AND " + party_expr + "<>'' ORDER BY p LIMIT 1000")]
    roles = [r['role'] for r in db.rows('SELECT DISTINCT su.role FROM erp_sales_orders e LEFT JOIN orders o ON o.erp_sales_order=e.name JOIN users su ON su.id=' + owner + ' WHERE e.hidden=0 ORDER BY su.role')] if privileged(u) else []
    assignees = db.rows("SELECT id,name,role FROM users WHERE active=1 AND role IN ('salesman','freelancer','fabricator','admin') ORDER BY name") if u['role'] == 'admin' else []
    keep = {k: v for k, v in (('from', date_from), ('to', date_to), ('status', f_status), ('search', search), ('role', role), ('party', party), ('limit', limit)) if v not in ('', None, [])}
    return {'so_rows': rows, 'so_totals': totals, 'so_live': live, 'so_synced': synced, 'so_parties': parties, 'so_roles': roles, 'so_assignees': assignees,
            'so_status_options': status_options, 'sf_status': f_status, 'sf_search': search, 'sf_party': party, 'sf_role': role,
            'sf_from': date_from, 'sf_to': date_to, 'sf_limit': limit, 'so_count': count, 'so_page': page_no, 'so_pages': pages, 'so_offset': offset,
            'so_query': urlencode(keep, doseq=True), 'so_role_base': urlencode({k: v for k, v in keep.items() if k != 'role'}, doseq=True)}


def so_assign(u):
    require_admin(u)
    name = required('name', 140)
    user_id = to_int(val('assigned_to')) or None
    if not db.one('SELECT name FROM erp_sales_orders WHERE name=%s', [name]):
        raise AppError('Sales order unavailable.')
    if user_id and not db.one("SELECT id FROM users WHERE id=%s AND active=1 AND role IN ('salesman','freelancer','fabricator','admin')", [user_id]):
        raise AppError('Select an active team member.')
    db.q('UPDATE erp_sales_orders SET assigned_to=%s WHERE name=%s', [user_id, name])


def so_delete(u):
    require_admin(u)
    name = required('name', 140)
    if not db.one('SELECT name FROM erp_sales_orders WHERE name=%s', [name]):
        raise AppError('Sales order unavailable.')
    db.q('UPDATE erp_sales_orders SET hidden=1 WHERE name=%s', [name])

import json
import logging
from urllib.parse import urlencode

from . import config, db
from .core import AppError
from .erporders import _call
from .helpers import privileged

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


def ctx_sales_orders(u, all_access):
    from flask import request
    from .core import add_days
    from .workflow import wf_date
    args = request.args
    scope = '1=1' if privileged(u) else 'o.salesman_id=%d' % int(u['id'])
    where = [scope, "o.erp_sales_order IS NOT NULL", "o.erp_sales_order<>''"]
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
        where.append('o.created_at>=%s')
        params.append(date_from)
    if date_to:
        where.append('o.created_at<%s')
        params.append(add_days(date_to, 1))
    search = args.get('search', '').strip()[:100]
    if search:
        where.append('(o.customer LIKE %s OR o.phone LIKE %s OR CAST(o.id AS CHAR) LIKE %s OR o.erp_sales_order LIKE %s OR su.name LIKE %s)')
        params.extend(['%' + search + '%'] * 5)
    party = args.get('party', '').strip()[:100]
    if party:
        where.append('o.customer LIKE %s')
        params.append('%' + party + '%')
    role = args.get('role', '').strip()[:30] if privileged(u) else ''
    if role:
        where.append('su.role=%s')
        params.append(role)
    f_status = []
    for value in args.getlist('status'):
        if value and value not in f_status:
            f_status.append(value[:60])
    status_expr = "CASE WHEN e.name IS NULL THEN 'Not synced yet' ELSE COALESCE(NULLIF(e.status,''),'—') END"
    base = ('FROM orders o LEFT JOIN users su ON su.id=o.salesman_id LEFT JOIN erp_sales_orders e ON e.name=o.erp_sales_order WHERE ')
    status_options = [r['s'] for r in db.rows('SELECT DISTINCT ' + status_expr + ' s ' + base + ' AND '.join(where) + ' ORDER BY s', params)]
    for value in f_status:
        if value not in status_options:
            status_options.append(value)
    status_options.sort()
    if f_status:
        where.append(status_expr + ' IN (%s)' % ','.join(['%s'] * len(f_status)))
        params.extend(f_status)
    clause = ' AND '.join(where)
    live_ok = "e.name IS NOT NULL AND e.docstatus<>2 AND COALESCE(e.status,'')<>'" + MISSING + "'"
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
        'SELECT o.id,o.customer,o.phone,o.created_at,o.erp_sales_order,su.name salesman ' + base + clause + ' ORDER BY o.id DESC' + tail, params)
    names = [o['erp_sales_order'] for o in orders]
    live = sync(names)
    cache = {}
    if names:
        cache = {r['name']: r for r in db.rows('SELECT * FROM erp_sales_orders WHERE name IN (%s)' % ','.join(['%s'] * len(names)), names)}
    rows = []
    synced = None
    for o in orders:
        c = cache.get(o['erp_sales_order'])
        row = dict(o)
        if c:
            grand = float(c['grand_total'] or 0)
            allocated = float(c['advance_paid'] or 0)
            cancelled = int(c['docstatus'] or 0) == 2
            outstanding = 0.0 if cancelled else max(round(grand - allocated, 2), 0.0)
            row.update({'grand': grand, 'allocated': allocated, 'outstanding': outstanding, 'status': c['status'] or '—', 'known': True})
            if c['synced_at'] and (synced is None or c['synced_at'] > synced):
                synced = c['synced_at']
        else:
            row.update({'grand': 0.0, 'allocated': 0.0, 'outstanding': 0.0, 'status': 'Not synced yet', 'known': False})
        rows.append(row)
    totals = {'grand': float(agg['g']), 'allocated': float(agg['a']), 'outstanding': float(agg['o'])}
    parties = [r['customer'] for r in db.rows(
        "SELECT DISTINCT o.customer FROM orders o WHERE " + scope + " AND o.erp_sales_order IS NOT NULL AND o.erp_sales_order<>'' AND o.customer IS NOT NULL AND o.customer<>'' ORDER BY o.customer LIMIT 1000")]
    roles = [r['role'] for r in db.rows('SELECT DISTINCT cu.role FROM orders o JOIN users cu ON cu.id=o.salesman_id WHERE o.erp_sales_order IS NOT NULL ORDER BY cu.role')] if privileged(u) else []
    keep = {k: v for k, v in (('from', date_from), ('to', date_to), ('status', f_status), ('search', search), ('role', role), ('party', party), ('limit', limit)) if v not in ('', None, [])}
    return {'so_rows': rows, 'so_totals': totals, 'so_live': live, 'so_synced': synced, 'so_parties': parties, 'so_roles': roles,
            'so_status_options': status_options, 'sf_status': f_status, 'sf_search': search, 'sf_party': party, 'sf_role': role,
            'sf_from': date_from, 'sf_to': date_to, 'sf_limit': limit, 'so_count': count, 'so_page': page_no, 'so_pages': pages, 'so_offset': offset,
            'so_query': urlencode(keep, doseq=True), 'so_role_base': urlencode({k: v for k, v in keep.items() if k != 'role'}, doseq=True)}

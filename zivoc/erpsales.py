import json
import logging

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
    where = '1=1' if privileged(u) else 'o.salesman_id=%d' % int(u['id'])
    orders = db.rows(
        'SELECT o.id,o.customer,o.phone,o.created_at,o.erp_sales_order,su.name salesman FROM orders o LEFT JOIN users su ON su.id=o.salesman_id '
        "WHERE o.erp_sales_order IS NOT NULL AND o.erp_sales_order<>'' AND " + where + ' ORDER BY o.id DESC LIMIT 500')
    names = [o['erp_sales_order'] for o in orders]
    live = sync(names)
    cache = {}
    if names:
        cache = {r['name']: r for r in db.rows('SELECT * FROM erp_sales_orders WHERE name IN (%s)' % ','.join(['%s'] * len(names)), names)}
    rows = []
    totals = {'grand': 0.0, 'allocated': 0.0, 'outstanding': 0.0}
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
            if not cancelled and c['status'] != MISSING:
                totals['grand'] += grand
                totals['allocated'] += allocated
                totals['outstanding'] += outstanding
            if c['synced_at'] and (synced is None or c['synced_at'] > synced):
                synced = c['synced_at']
        else:
            row.update({'grand': 0.0, 'allocated': 0.0, 'outstanding': 0.0, 'status': 'Not synced yet', 'known': False})
        rows.append(row)
    return {'so_rows': rows, 'so_totals': totals, 'so_live': live, 'so_synced': synced}

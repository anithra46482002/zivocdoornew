from . import db
from .core import php_round


def fmt(value):
    return ('%.2f' % float(value)).rstrip('0').rstrip('.') or '0'


def ranges_for(scheme_id):
    return db.rows('SELECT id,min_qty,max_qty,percentage FROM commission_scheme_ranges WHERE scheme_id=%s ORDER BY min_qty,id', [scheme_id])


def default_scheme():
    return db.one('SELECT * FROM commission_schemes WHERE is_default=1 ORDER BY id LIMIT 1')


def effective_scheme(user_id):
    row = db.one('SELECT s.* FROM users u JOIN commission_schemes s ON s.id=u.commission_scheme_id WHERE u.id=%s AND s.active=1 AND u.role IN (%s,%s)', [user_id, 'salesman', 'freelancer'])
    return row or default_scheme()


def rate_for(scheme, quantity):
    if not scheme:
        return 0.0
    if scheme['type'] == 'fixed':
        return float(scheme['percentage'])
    for row in ranges_for(scheme['id']):
        high = row['max_qty']
        if quantity >= int(row['min_qty']) and (high is None or quantity <= int(high)):
            return float(row['percentage'])
    return 0.0


def range_text(row):
    high = row['max_qty']
    low = int(row['min_qty'])
    span = ('%d+' % low) if high is None else ('%d \u2013 %d' % (low, int(high)))
    return '%s items: %s%%' % (span, fmt(row['percentage']))


def describe(scheme):
    if scheme['type'] == 'fixed':
        return fmt(scheme['percentage']) + '% of subtotal', 0
    rows = ranges_for(scheme['id'])
    if not rows:
        return 'No ranges', 0
    return range_text(rows[0]), len(rows) - 1


def calculate(order):
    quote = db.one('SELECT subtotal,discount FROM wf_quotations WHERE order_id=%s', [order['id']])
    if not quote:
        return None
    seller = db.one('SELECT id,role FROM users WHERE id=%s', [order['salesman_id']])
    quantity = int(db.one('SELECT COALESCE(SUM(quantity),0) n FROM order_items WHERE order_id=%s', [order['id']])['n'])
    subtotal = float(quote['subtotal'])
    discount = float(quote['discount'])
    from .erporders import is_franchise_customer
    result = {'quantity': quantity, 'subtotal': subtotal, 'discount': discount, 'eligible': bool(seller and seller['role'] in ('salesman', 'freelancer') and not is_franchise_customer(order['customer'])),
              'rate': 0.0, 'gross': 0.0, 'amount': 0.0, 'scheme': None}
    if result['eligible']:
        scheme = effective_scheme(seller['id'])
        rate = rate_for(scheme, quantity)
        gross = php_round(subtotal * rate / 100, 2)
        result.update({'rate': rate, 'gross': gross, 'amount': max(0.0, php_round(gross - discount, 2)), 'scheme': scheme['name'] if scheme else None})
    return result


def record_pending(order, calc=None):
    calc = calc or calculate(order)
    if not calc or not calc['eligible'] or calc['amount'] <= 0:
        return False
    db.q('INSERT IGNORE INTO commissions(order_id,salesman_id,amount,rate,quantity,subtotal,discount,gross,scheme_name,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
         [order['id'], order['salesman_id'], calc['amount'], calc['rate'], calc['quantity'], calc['subtotal'], calc['discount'], calc['gross'], calc['scheme'], 'pending'])
    return True


def attach_invoice(order, calc, invoice_id):
    row = db.one('SELECT id,status FROM commissions WHERE order_id=%s', [order['id']])
    if not row:
        db.q('INSERT INTO commissions(order_id,salesman_id,amount,invoice_id,rate,quantity,subtotal,discount,gross,scheme_name,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
             [order['id'], order['salesman_id'], calc['amount'], invoice_id, calc['rate'], calc['quantity'], calc['subtotal'], calc['discount'], calc['gross'], calc['scheme'], 'pending'])
    elif row['status'] == 'pending':
        db.q('UPDATE commissions SET amount=%s,invoice_id=%s,rate=%s,quantity=%s,subtotal=%s,discount=%s,gross=%s,scheme_name=%s WHERE id=%s',
             [calc['amount'], invoice_id, calc['rate'], calc['quantity'], calc['subtotal'], calc['discount'], calc['gross'], calc['scheme'], row['id']])
    else:
        db.q('UPDATE commissions SET invoice_id=%s WHERE id=%s', [invoice_id, row['id']])


def sync_rates():
    schemes = {int(s['id']): s for s in db.rows('SELECT id,type,percentage,active,is_default FROM commission_schemes')}
    default = next((s for s in schemes.values() if int(s['is_default'])), None)
    for row in db.rows("SELECT id,commission_scheme_id FROM users WHERE role IN ('salesman','freelancer')"):
        scheme = schemes.get(int(row['commission_scheme_id'] or 0))
        if not scheme or not int(scheme['active']):
            scheme = default
        rate = float(scheme['percentage']) if scheme and scheme['type'] == 'fixed' else 0
        db.q('UPDATE users SET commission_rate=%s WHERE id=%s', [rate, row['id']])
    db.q("UPDATE users SET commission_rate=0,commission_scheme_id=NULL WHERE role NOT IN ('salesman','freelancer')")


def team_schemes():
    rows = db.rows('SELECT id,name,type,percentage,is_default,active FROM commission_schemes ORDER BY name')
    for row in rows:
        row['label'] = describe(row)[0]
    return rows


def page_context(args):
    tab = args.get('tab') if args.get('tab') in ('schemes', 'assign', 'reports') else 'schemes'
    search = (args.get('q') or '').strip()[:80]
    default = default_scheme()
    default_id = int(default['id']) if default else 0
    schemes = {int(s['id']): s for s in db.rows('SELECT * FROM commission_schemes ORDER BY name')}
    salesmen = db.rows("SELECT id,name,username,email,active,commission_scheme_id FROM users WHERE role IN ('salesman','freelancer') ORDER BY name")
    counts = {}
    for man in salesmen:
        own = schemes.get(int(man['commission_scheme_id'] or 0))
        effective = int(own['id']) if own and int(own['active']) else default_id
        man['effective_id'] = effective
        man['effective_name'] = schemes[effective]['name'] if effective in schemes else 'None'
        counts[effective] = counts.get(effective, 0) + 1
    rows = []
    for sid, scheme in schemes.items():
        if search and search.lower() not in scheme['name'].lower():
            continue
        text, more = describe(scheme)
        rows.append(dict(scheme, detail=text, more=more, members=counts.get(sid, 0), label=text))
    per_page = 8
    total = len(rows)
    pages = max(1, (total + per_page - 1) // per_page)
    try:
        page_no = min(max(1, int(args.get('p', 1))), pages)
    except ValueError:
        page_no = 1
    start = (page_no - 1) * per_page
    form = {'id': 0, 'name': '', 'type': 'fixed', 'percentage': '', 'active': 1, 'is_default': 0, 'ranges': [{'min_qty': 1, 'max_qty': '', 'percentage': ''}], 'members': set()}
    try:
        edit_id = int(args.get('edit', 0))
    except ValueError:
        edit_id = 0
    if edit_id in schemes:
        scheme = schemes[edit_id]
        form.update({'id': edit_id, 'name': scheme['name'], 'type': scheme['type'], 'percentage': fmt(scheme['percentage']), 'active': int(scheme['active']),
                     'is_default': int(scheme['is_default'])})
        ranges = [{'min_qty': r['min_qty'], 'max_qty': r['max_qty'] if r['max_qty'] is not None else '', 'percentage': fmt(r['percentage'])} for r in ranges_for(edit_id)]
        if ranges:
            form['ranges'] = ranges
        form['members'] = {int(m['id']) for m in salesmen if int(m['commission_scheme_id'] or 0) == edit_id}
    month = db.one("SELECT COALESCE(SUM(amount),0) n FROM commissions WHERE status='approved' AND created_at>=DATE_FORMAT(NOW(),'%Y-%m-01')")
    stats = {'total': len(schemes), 'active': sum(1 for s in schemes.values() if int(s['active'])), 'members': sum(1 for m in salesmen if int(m['active'])),
             'month': float(month['n'])}
    reports = {'summary': [], 'recent': []}
    if tab == 'reports':
        reports['summary'] = db.rows(
            "SELECT u.id,u.name,COUNT(c.id) orders,COALESCE(SUM(c.amount),0) total,COALESCE(SUM(CASE WHEN c.paid_at IS NULL THEN c.amount ELSE 0 END),0) pending "
            "FROM users u LEFT JOIN commissions c ON c.salesman_id=u.id AND c.status='approved' WHERE u.role IN ('salesman','freelancer') GROUP BY u.id,u.name ORDER BY total DESC,u.name")
        reports['recent'] = db.rows(
            'SELECT c.id,c.amount,c.rate,c.quantity,c.created_at,c.paid_at,i.invoice_no,i.subtotal,i.discount,o.id order_id,o.customer,u.name '
            'FROM commissions c JOIN orders o ON o.id=c.order_id JOIN users u ON u.id=c.salesman_id LEFT JOIN invoices i ON i.id=c.invoice_id '
            'ORDER BY c.id DESC LIMIT 25')
    return {'cm_tab': tab, 'cm_search': search, 'cm_rows': rows[start:start + per_page], 'cm_total': total, 'cm_start': start, 'cm_page': page_no,
            'cm_pages': pages, 'cm_form': form, 'cm_stats': stats, 'cm_salesmen': salesmen, 'cm_options': [s for s in schemes.values() if not int(s['is_default'])],
            'cm_default': default, 'cm_reports': reports}


def settle_order(oid):
    row = db.one("SELECT c.id,o.total FROM commissions c JOIN orders o ON o.id=c.order_id WHERE c.order_id=%s AND c.status='pending' FOR UPDATE", [oid])
    if not row:
        return False
    total = float(row['total'] or 0)
    if total <= 0:
        return False
    got = float(db.one("SELECT COALESCE(SUM(amount),0) s FROM order_receipts WHERE order_id=%s AND status='generated'", [oid])['s'])
    if round(got - total, 2) < 0:
        return False
    db.q("UPDATE commissions SET status='approved',approved_at=NOW() WHERE id=%s", [row['id']])
    return True

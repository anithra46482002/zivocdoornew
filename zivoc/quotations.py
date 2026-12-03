import json
import re
from datetime import datetime, timedelta


from flask import session

from . import catalog as erp
from . import db
from .core import AppError, now, tz
from .helpers import owner, privileged, require_admin, required, salesman, val
from .core import post
from .commission import attach_invoice, calculate, record_pending
from .erpleads import push_lead
from .erporders import push_sales_order
from .leads import LEAD_STAGES, insert_lead
from .workflow import WF_MEASURES, wf_action, wf_can_edit, wf_date, wf_id, wf_invalidate, wf_items, wf_log, wf_measurements, wf_number, wf_quantity, wf_survey, wf_text

CUSTOMER_TYPES = ('new', 'existing', 'franchise')
STATUS_EXPR = "CASE WHEN q.status IN ('draft','sent','revised') AND q.valid_until<CURRENT_DATE THEN 'expired' ELSE q.status END"


def _coalesce(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _json_dict(text):
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    return data if isinstance(data, dict) else {}


def qt_failed_form(action, oid=0):
    saved = session.get('save_form') or {}
    if saved.get('action') == action and (not oid or int(saved.get('order_id') or 0) == oid):
        return saved
    return {}


def qt_survey_schedule():
    day = required('survey_date', 10)
    clock = required('survey_time', 5)
    try:
        moment = datetime.strptime(day + ' ' + clock, '%Y-%m-%d %H:%M').replace(tzinfo=tz())
    except ValueError:
        raise AppError('Enter a valid survey date and time.')
    if moment < now() + timedelta(minutes=5):
        raise AppError('Survey must be scheduled for today or a future date, at least 5 minutes from now.')
    return moment.replace(tzinfo=None)


def qt_template_id(value):
    if value is None or value == '':
        return None
    from .core import filter_int
    template_id = filter_int(value)
    if not template_id or not db.one('SELECT id FROM qt_templates WHERE id=%s AND active=1', [template_id]):
        raise AppError('Choose an available terms template.')
    return template_id


def qt_customer_details(data, order):
    existing = db.one('SELECT customer_details FROM wf_quotations WHERE order_id=%s', [order['id']])
    previous = _json_dict(existing['customer_details'] if existing else None)
    default_type = 'existing' if order['lead_id'] else 'new'
    kind = wf_text(_coalesce(data.get('customer_type'), previous.get('customer_type'), default_type), 15)
    if kind not in CUSTOMER_TYPES:
        raise AppError('Invalid customer type.')
    out = {'customer_type': kind}
    for key in ('address1', 'address2', 'postal_code', 'post_office', 'state', 'district', 'end_customer', 'remark', 'contact_date'):
        fallback = order['address'] if key == 'address1' else ''
        out[key] = wf_text(_coalesce(data.get(key), previous.get(key), fallback), 2000 if key in ('end_customer', 'remark') else 500)
    if out['contact_date'] != '':
        wf_date(out['contact_date'])
    return out


def qt_quote_rows(oid):
    rows = wf_measurements(oid)
    covered = {}
    for row in rows:
        row['quote_key'] = str(row['id'])
        covered[int(row['order_item_id'])] = covered.get(int(row['order_item_id']), 0) + int(row['quantity'])
    for item in wf_items(oid):
        done = covered.get(int(item['id']), 0)
        if done < int(item['quantity']):
            row = {
                'id': 0,
                'order_item_id': item['id'],
                'quote_key': 'item_%s' % item['id'],
                'quantity': int(item['quantity']) - done,
                'unit_price': item['unit_price'],
                'name': item['name'],
                'location': 'Survey pending',
                'direction': '',
                'opening_type': '',
                'site_notes': '',
                'requirements': '',
            }
            for key in WF_MEASURES:
                row[key] = 0
            rows.append(row)
    return rows


def qt_action(action, u):
    if action == 'qt_template':
        require_admin(u)
        from .core import filter_int
        template_id = filter_int(val('template_id')) or 0
        name = required('title', 150)
        terms = required('terms', 5000)
        if template_id:
            if not db.one('SELECT id FROM qt_templates WHERE id=%s', [template_id]):
                raise AppError('Template unavailable.')
            db.q('UPDATE qt_templates SET title=%s,terms=%s,active=%s WHERE id=%s', [name, terms, 0 if val('active') == '0' else 1, template_id])
        else:
            db.q('INSERT INTO qt_templates(title,terms,created_by) VALUES (%s,%s,%s)', [name, terms, u['id']])
        return True
    if action == 'qt_update':
        return _qt_update(u)
    if action == 'qt_schedule':
        return _qt_schedule(u)
    if action == 'qt_convert':
        return _qt_convert(u)
    if action == 'qt_duplicate':
        return _qt_duplicate(u)
    if action == 'qt_approve':
        return _qt_approve(u)
    if action == 'qt_reject':
        return _qt_reject(u)

    if action != 'qt_create':
        return False
    session.pop('quote_created_order', None)
    if not wf_can_edit(u):
        raise AppError('Sales or admin access required.')
    kind = required('customer_type', 15)
    if kind not in CUSTOMER_TYPES:
        raise AppError('Choose a customer type.')
    from .helpers import to_int
    lead_id = to_int(val('lead_id'))
    lead = owner('leads', lead_id, u) if lead_id else None
    if kind == 'existing' and not lead:
        raise AppError('Select an existing lead/customer.')
    sid = int(lead['salesman_id']) if lead else salesman(u)
    name = lead['name'] if lead else required('customer', 150)
    phone = lead['phone'] if lead else required('phone', 30)
    address = (val('address1', 500) + '\n' + val('address2', 500)).strip()
    if address == '':
        address = lead['address'] if lead else ''

    data = post()
    raw = data.get('qt_items', {})
    if not isinstance(raw, dict) or not raw or len(raw) > 100:
        raise AppError('Add 1\u2013100 products to the quotation.')
    catalog = erp.catalog()
    lines = []
    total = 0
    for line in raw.values():
        if not isinstance(line, dict):
            raise AppError('Invalid product row.')
        code = wf_text(line.get('code', ''), 190)
        if code not in catalog:
            raise AppError('A product is no longer available.')
        quantity = wf_quantity(line.get('quantity'))
        price = wf_number(line.get('unit_price', 0))
        product_id = erp.local_product(catalog[code])
        lines.append((product_id, quantity, price))
        total += quantity * price
    if total > 999999999:
        raise AppError('Quotation subtotal exceeds limit.')
    db.begin()
    if not lead:
        lead_id = insert_lead(sid, {
            'name': name, 'phone': phone, 'address': val('address1', 500), 'address2': val('address2', 500), 'postal_code': val('postal_code', 20),
            'post_office': val('post_office', 190), 'state': val('state', 100), 'district': val('district', 100), 'notes': 'Created from quotation',
            'lead_date': wf_date(val('quote_date', 10)), 'customer_type': kind, 'contact_date': val('contact_date', 10), 'stage': 'Quotation',
        })
    else:
        db.q("UPDATE leads SET stage='Quotation' WHERE id=%s AND stage IN ('Lead','Oppurtunity','Oppurtunity 50%%','Oppurtunity 75%%','Oppurtunity 90%%')", [lead_id])
    rate = db.one('SELECT commission_rate FROM users WHERE id=%s', [sid])['commission_rate']
    db.q("INSERT INTO orders(salesman_id,lead_id,customer,phone,address,source,total,commission_rate,stage) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'order')",
         [sid, lead_id, name, phone, address, u['role'], total, rate])
    oid = int(db.insert_id())
    quote_items = {}
    for product_id, quantity, price in lines:
        db.q('INSERT INTO order_items(order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)', [oid, product_id, quantity, price])
        quote_items['item_%s' % db.insert_id()] = {'quantity': quantity, 'unit_price': price}
    db.q('INSERT INTO wf_surveys(order_id,updated_by) VALUES (%s,%s)', [oid, u['id']])
    data['order_id'] = oid
    data['revision'] = 0
    data['quote_items'] = quote_items
    wf_action('wf_quote', u, False, True)
    contact = val('contact_date', 10)
    if contact != '':
        db.q('INSERT INTO reminders(salesman_id,order_id,lead_id,title,due_at) VALUES (%s,%s,%s,%s,%s)',
             [sid, oid, lead_id, 'Quotation follow-up: ' + name, wf_date(contact) + ' 09:00:00'])
    wf_log(oid, u, 'quotation', 'Quotation created from customer and products. Survey/drawing preparation remains available.')
    db.commit()
    if not lead:
        push_lead(lead_id)
    session['quote_created_order'] = oid
    return True


def qt_filter(data, u):
    where = ['1=1' if privileged(u) else 'o.salesman_id=%s']
    params = [] if privileged(u) else [u['id']]
    for key, operator in (('from', '>='), ('to', '<=')):
        if data.get(key) not in (None, '', '0'):
            date = wf_date(wf_text(data.get(key), 10))
            where.append('q.quote_date ' + operator + ' %s')
            params.append(date)
    if data.get('from') not in (None, '', '0') and data.get('to') not in (None, '', '0') and data.get('from') > data.get('to'):
        raise AppError('From date must be before To date.')
    status = wf_text(data.get('status', ''), 20)
    if status != '':
        if status not in ('draft', 'sent', 'approved', 'rejected', 'revised', 'expired', 'converted'):
            raise AppError('Invalid status filter.')
        if status == 'converted':
            where.append("(o.stage='production' OR q.converted_at IS NOT NULL)")
        else:
            where.append(STATUS_EXPR + '=%s')
            params.append(status)
    kind = wf_text(data.get('customer_type', ''), 15)
    if kind != '':
        if kind not in CUSTOMER_TYPES:
            raise AppError('Invalid customer filter.')
        where.append("COALESCE(JSON_UNQUOTE(JSON_EXTRACT(q.customer_details,'$.customer_type')),'existing')=%s")
        params.append(kind)
    customer = wf_text(data.get('customer', ''), 15)
    if customer == 'Individual':
        where.append("COALESCE(JSON_UNQUOTE(JSON_EXTRACT(q.customer_details,'$.customer_type')),'existing') IN ('new','existing')")
    elif customer == 'Franchise':
        where.append("COALESCE(JSON_UNQUOTE(JSON_EXTRACT(q.customer_details,'$.customer_type')),'existing')='franchise'")
    stage = wf_text(data.get('stage', ''), 30)
    if stage == 'Converted':
        where.append("(o.stage='production' OR q.converted_at IS NOT NULL)")
    elif stage in LEAD_STAGES:
        where.append("o.stage<>'production' AND COALESCE(l.stage,'Quotation')=%s")
        params.append(stage)
    surveys = data.getlist('survey') if hasattr(data, 'getlist') else ([data.get('survey')] if data.get('survey') else [])
    surveys = [wf_text(s, 30) for s in surveys if s]
    if surveys:
        where.append("COALESCE((SELECT sv.status FROM wf_surveys sv WHERE sv.order_id=q.order_id),'pending') IN (%s)" % ','.join(['%s'] * len(surveys)))
        params.extend(surveys)
    role = wf_text(data.get('role', ''), 30)
    if role != '' and privileged(u):
        where.append('(SELECT cu.role FROM users cu WHERE cu.id=o.salesman_id)=%s')
        params.append(role)
    search = wf_text(data.get('search', ''), 150)
    if search != '':
        where.append('(o.customer LIKE %s OR o.phone LIKE %s OR CAST(q.id AS CHAR) LIKE %s)')
        like = '%' + search + '%'
        params.extend([like, like, like])
    party = wf_text(data.get('party', ''), 100)
    if party != '':
        where.append('o.customer LIKE %s')
        params.append('%' + party + '%')
    return ' AND '.join(where), params


def qt_listing(data, u):
    where, params = qt_filter(data, u)
    return db.rows(
        'SELECT q.*,o.customer,o.phone,o.stage,o.id order_number,o.created_at entry_at,l.stage lead_stage,l.status_remark lead_status_remark,'
        '(SELECT cu.name FROM users cu WHERE cu.id=o.salesman_id) created_by_name,(SELECT cu.role FROM users cu WHERE cu.id=o.salesman_id) created_by_role,(SELECT COALESCE(SUM(quantity),0) FROM wf_quotation_items qi WHERE qi.quotation_id=q.id) total_quantity,'
        '(SELECT status FROM wf_surveys sv WHERE sv.order_id=q.order_id) survey_status,'
        '(SELECT survey_at FROM wf_surveys sv WHERE sv.order_id=q.order_id) survey_at '
        'FROM wf_quotations q JOIN orders o ON o.id=q.order_id LEFT JOIN leads l ON l.id=o.lead_id WHERE ' + where + ' ORDER BY q.quote_date DESC,q.id DESC LIMIT 1000',
        params,
    )


ITEM_KEY = re.compile(r'^o(\d+)$')


def _qt_load(u, oid):
    order = owner('orders', oid, u)
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [oid])
    if not quote:
        raise AppError('Quotation unavailable.')
    return order, quote


def _qt_locked(order, quote):
    if quote.get('converted_at') or order['stage'] == 'production' or db.one('SELECT id FROM invoices WHERE order_id=%s', [order['id']]):
        raise AppError('This quotation has been converted to an order and is locked.')


def _survey_done(survey):
    return bool(survey) and survey['status'] in ('completed', 'approved')


def qt_edit_data(u, oid):
    order, quote = _qt_load(u, oid)
    survey = wf_survey(oid)
    details = _json_dict(quote['customer_details'])
    prices = {}
    for line in db.rows('SELECT order_item_id,unit_price FROM wf_quotation_items WHERE quotation_id=%s ORDER BY id', [quote['id']]):
        prices.setdefault(int(line['order_item_id']), line['unit_price'])
    codes = {int(r['product_id']): r['item_code'] for r in db.rows('SELECT product_id,item_code FROM erp_products')}
    items = {}
    for item in wf_items(oid):
        items['o%d' % int(item['id'])] = {
            'code': codes.get(int(item['product_id']), ''), 'name': item['name'], 'quantity': int(item['quantity']),
            'unit_price': prices.get(int(item['id']), item['unit_price']),
        }
    address1 = details.get('address1') or order['address'] or ''
    old = {
        'customer_type': details.get('customer_type') or ('existing' if order['lead_id'] else 'new'),
        'lead_id': order['lead_id'] or '', 'quote_date': str(quote['quote_date']), 'customer': order['customer'], 'phone': order['phone'],
        'address1': address1, 'address2': details.get('address2', ''), 'postal_code': details.get('postal_code', ''),
        'post_office': details.get('post_office', ''), 'state': details.get('state') or 'Kerala', 'district': details.get('district', ''),
        'end_customer': details.get('end_customer', ''), 'remark': details.get('remark', ''), 'contact_date': details.get('contact_date', ''),
        'discount': quote['discount'], 'tax_rate': quote['tax_rate'], 'installation': quote['installation'], 'transport': quote['transport'],
        'additional': quote['additional'], 'valid_until': str(quote['valid_until']), 'payment_terms': quote['payment_terms'] or '',
        'delivery': quote['delivery'] or '', 'quote_notes': quote['notes'] or '', 'terms': quote['terms'] or '', 'qt_items': items,
    }
    failed = qt_failed_form('qt_update', oid)
    if failed:
        old.update(failed)
    done = _survey_done(survey)
    if done:
        state = 'completed'
    elif survey and survey.get('survey_at'):
        state = 'scheduled'
    else:
        state = 'pending'
    approver = None
    if order.get('approval_status') == 'approved' and order.get('approved_by'):
        approver = (db.one('SELECT name FROM users WHERE id=%s', [order['approved_by']]) or {}).get('name')
    return {
        'order': order, 'quote': quote, 'survey': survey, 'survey_state': state, 'survey_done': done,
        'approval_status': order.get('approval_status'), 'approver': approver, 'converted': bool(quote.get('converted_at')), 'voucher': 'ZIV-Q-' + str(quote['quote_date'])[:4] + '-' + str(int(quote['id'])).zfill(5),
        'old': old,
        'invoice': db.one('SELECT id,invoice_no,status FROM invoices WHERE order_id=%s', [oid]),
        'commission': calculate(order) if order.get('approval_status') == 'approved' else None,
    }


def _qt_update(u):
    if not wf_can_edit(u):
        raise AppError('Sales or admin access required.')
    oid = wf_id('order_id')
    order, quote = _qt_load(u, oid)
    _qt_locked(order, quote)
    kind = required('customer_type', 15)
    if kind not in CUSTOMER_TYPES:
        raise AppError('Choose a customer type.')
    name = order['customer']
    phone = order['phone']
    address = (val('address1', 500) + '\n' + val('address2', 500)).strip()
    data = post()
    raw = data.get('qt_items', {})
    if not isinstance(raw, dict) or not raw or len(raw) > 100:
        raise AppError('Add 1\u2013100 products to the quotation.')
    catalog = erp.catalog()
    current = {int(i['id']): i for i in wf_items(oid)}
    keep = {}
    fresh = []
    total = 0
    for key, line in raw.items():
        if not isinstance(line, dict):
            raise AppError('Invalid product row.')
        code = wf_text(line.get('code', ''), 190)
        if code not in catalog:
            raise AppError('A product is no longer available.')
        quantity = wf_quantity(line.get('quantity'))
        price = wf_number(line.get('unit_price', 0))
        total += quantity * price
        match = ITEM_KEY.match(str(key))
        if match and int(match.group(1)) in current and int(match.group(1)) not in keep:
            keep[int(match.group(1))] = (erp.local_product(catalog[code]), quantity, price)
        else:
            fresh.append((erp.local_product(catalog[code]), quantity, price))
    if total > 999999999:
        raise AppError('Quotation subtotal exceeds limit.')
    db.begin()
    db.q('UPDATE orders SET customer=%s,phone=%s,address=%s WHERE id=%s', [name, phone, address, oid])
    db.q('DELETE FROM wf_quotation_items WHERE quotation_id=%s', [quote['id']])
    changed = False
    for item_id in [i for i in current if i not in keep]:
        marks = '(SELECT id FROM wf_measurements WHERE order_item_id=%s)'
        db.q('UPDATE wf_attachments SET drawing_id=NULL WHERE drawing_id IN (SELECT id FROM wf_drawings WHERE measurement_id IN ' + marks + ')', [item_id])
        db.q('DELETE FROM wf_drawings WHERE measurement_id IN ' + marks, [item_id])
        db.q('DELETE FROM wf_measurements WHERE order_item_id=%s', [item_id])
        db.q('DELETE FROM order_items WHERE id=%s AND order_id=%s', [item_id, oid])
        changed = True
    prices = {}
    for item_id, (product_id, quantity, price) in keep.items():
        item = current[item_id]
        if int(item['product_id']) != product_id:
            db.q('UPDATE wf_measurements SET active=0 WHERE order_item_id=%s', [item_id])
            changed = True
        elif int(item['quantity']) != quantity:
            active = db.rows('SELECT id FROM wf_measurements WHERE order_item_id=%s AND active=1', [item_id])
            if len(active) == 1:
                db.q('UPDATE wf_measurements SET quantity=%s WHERE id=%s', [quantity, active[0]['id']])
        db.q('UPDATE order_items SET product_id=%s,quantity=%s,unit_price=%s WHERE id=%s AND order_id=%s', [product_id, quantity, price, item_id, oid])
        prices[item_id] = price
    for product_id, quantity, price in fresh:
        db.q('INSERT INTO order_items(order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)', [oid, product_id, quantity, price])
        prices[int(db.insert_id())] = price
        changed = True
    if changed:
        wf_invalidate(oid, False)
    survey = wf_survey(oid)
    covered = {int(r['order_item_id']) for r in db.rows('SELECT order_item_id FROM wf_measurements WHERE order_id=%s AND active=1', [oid])}
    if _survey_done(survey) and any(int(i['id']) not in covered for i in wf_items(oid)):
        db.q("UPDATE wf_surveys SET status='pending',revision=revision+1,updated_by=%s WHERE order_id=%s", [u['id'], oid])
    quote_items = {}
    for row in qt_quote_rows(oid):
        quote_items[row['quote_key']] = {'quantity': row['quantity'], 'unit_price': prices[int(row['order_item_id'])]}
    data['order_id'] = oid
    data['revision'] = int(quote['revision'])
    data['quote_items'] = quote_items
    data['discount_type'] = 'amount'
    wf_action('wf_quote', u, False, True)
    saved = db.one('SELECT grand_total FROM wf_quotations WHERE order_id=%s', [oid])
    db.q('UPDATE orders SET total=%s WHERE id=%s', [saved['grand_total'], oid])
    wf_log(oid, u, 'quotation', 'Quotation updated.')
    db.commit()
    return True


def _qt_schedule(u):
    if not wf_can_edit(u):
        raise AppError('Sales or admin access required.')
    oid = wf_id('order_id')
    order, quote = _qt_load(u, oid)
    _qt_locked(order, quote)
    survey = wf_survey(oid)
    if not survey:
        raise AppError('Survey is not available for this quotation.')
    if _survey_done(survey):
        raise AppError('The survey is already completed.')
    moment = qt_survey_schedule()
    stamp = moment.strftime('%Y-%m-%d %H:%M:%S')
    db.begin()
    db.q('UPDATE wf_surveys SET survey_at=%s,updated_by=%s WHERE order_id=%s', [stamp, u['id'], oid])
    title = ('Door survey \u2013 ' + order['customer'])[:200]
    reminder = db.one("SELECT id FROM reminders WHERE order_id=%s AND title LIKE 'Door survey%%' ORDER BY id DESC LIMIT 1", [oid])
    if reminder:
        db.q('UPDATE reminders SET due_at=%s,done=0,title=%s WHERE id=%s', [stamp, title, reminder['id']])
    else:
        db.q('INSERT INTO reminders(salesman_id,order_id,lead_id,title,due_at) VALUES (%s,%s,%s,%s,%s)',
             [order['salesman_id'], oid, order['lead_id'], title, stamp])
    wf_log(oid, u, 'survey', 'Survey scheduled for ' + moment.strftime('%d-%m-%Y %I:%M %p') + '.')
    db.commit()
    session['quote_to_list'] = 1
    return True


def _qt_convert(u):
    if not wf_can_edit(u):
        raise AppError('Sales or admin access required.')
    oid = wf_id('order_id')
    owner('orders', oid, u)
    db.begin()
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s FOR UPDATE', [oid])
    if not quote:
        raise AppError('Quotation unavailable.')
    _qt_locked(order, quote)
    details = _json_dict(quote['customer_details'])
    if not details.get('state'):
        details['state'] = 'Kerala'
    if not details.get('address1'):
        details['address1'] = (order['address'] or '').split('\n')[0].strip()
    if any(not str(details.get(k) or '').strip() for k in ('address1', 'postal_code', 'post_office', 'state', 'district')):
        raise AppError('Address 1, postal code, post office, state and district are required to convert to an order. Fill them in and save the quotation first.')
    db.q('UPDATE wf_quotations SET customer_details=%s WHERE id=%s', [json.dumps(details), quote['id']])
    if order['lead_id']:
        db.q('UPDATE leads SET address=%s,address2=%s,postal_code=%s,post_office=%s,state=%s,district=%s WHERE id=%s',
             [details.get('address1', ''), details.get('address2', ''), details.get('postal_code', ''), details.get('post_office', ''),
              details.get('state', ''), details.get('district', ''), order['lead_id']])
    survey = wf_survey(oid)
    covered = {int(r['order_item_id']) for r in db.rows('SELECT order_item_id FROM wf_measurements WHERE order_id=%s AND active=1', [oid])}
    if not _survey_done(survey) or any(int(i['id']) not in covered for i in wf_items(oid)):
        raise AppError('Complete the door survey for all items before converting to an order.')
    if order.get('approval_status') in ('awaiting', 'erp_pending', 'approved') or order.get('erp_sales_order'):
        raise AppError('This quotation already has an order conversion request.')
    db.q('UPDATE wf_quotations SET converted_at=NOW() WHERE id=%s', [quote['id']])
    record_pending(order)
    db.q("UPDATE orders SET total=%s,stage='order',approval_status='erp_pending',approved_by=NULL,approved_at=NULL WHERE id=%s", [quote['grand_total'], oid])
    wf_log(oid, u, 'order', 'Quotation ' + 'ZIV-Q-' + str(quote['quote_date'])[:4] + '-' + str(int(quote['id'])).zfill(5) + ' converted to order and submitted for admin approval.')
    db.commit()
    session['go_orders'] = 1
    return True


def _qt_approve(u):
    require_admin(u)
    oid = wf_id('order_id')
    db.begin()
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
    if not order:
        raise AppError('Order unavailable.')
    status = order.get('approval_status')
    if status not in ('awaiting', 'erp_pending'):
        raise AppError('This order is not awaiting approval.')
    if status == 'erp_pending':
        if order.get('erp_sales_order'):
            raise AppError('An ERPNext sales order already exists for this request.')
        sales_user = db.one('SELECT role FROM users WHERE id=%s', [order['salesman_id']]) or {}
        push_sales_order(oid, sales_user.get('role'))
        db.q("UPDATE orders SET approval_status='approved',approved_by=%s,approved_at=NOW() WHERE id=%s AND approval_status='erp_pending'", [u['id'], oid])
        wf_log(oid, u, order['stage'], 'Order approved and created in ERPNext by ' + str(u['name']) + '.')
    else:
        db.q("UPDATE orders SET approval_status='approved',approved_by=%s,approved_at=NOW() WHERE id=%s AND approval_status='awaiting'", [u['id'], oid])
        wf_log(oid, u, order['stage'], 'Order approved by ' + str(u['name']) + '.')
    db.commit()
    return True


def _qt_reject(u):
    require_admin(u)
    oid = wf_id('order_id')
    db.begin()
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
    if not order:
        raise AppError('Order unavailable.')
    if order.get('approval_status') != 'erp_pending':
        raise AppError('This order conversion is not awaiting admin approval.')
    if order.get('erp_sales_order'):
        raise AppError('An ERPNext sales order already exists for this request.')
    db.q("UPDATE orders SET approval_status='rejected',approved_by=%s,approved_at=NOW() WHERE id=%s AND approval_status='erp_pending'", [u['id'], oid])
    wf_log(oid, u, order['stage'], 'Order conversion rejected by ' + str(u['name']) + '.')
    db.commit()
    return True


def _dup_row(table, row, skip, over):
    cols = [c for c in row if c not in skip]
    vals = [over[c] if c in over else row[c] for c in cols]
    db.q('INSERT INTO %s(%s) VALUES (%s)' % (table, ','.join('`%s`' % c for c in cols), ','.join(['%s'] * len(cols))), vals)
    return int(db.insert_id())


def _qt_duplicate(u):
    if not wf_can_edit(u):
        raise AppError('Sales or admin access required.')
    oid = wf_id('order_id')
    owner('orders', oid, u)
    db.begin()
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [oid])
    if not order or not quote:
        raise AppError('Order unavailable.')
    new_id = _dup_row('orders', order, ('id', 'created_at'), {
        'external_ref': None, 'stage': 'order', 'advance': 0, 'approval_status': 'awaiting', 'approved_by': None, 'approved_at': None,
    })
    items = {}
    for row in db.rows('SELECT * FROM order_items WHERE order_id=%s ORDER BY id', [oid]):
        items[int(row['id'])] = _dup_row('order_items', row, ('id',), {'order_id': new_id})
    survey = db.one('SELECT * FROM wf_surveys WHERE order_id=%s', [oid])
    if survey:
        _dup_row('wf_surveys', survey, ('updated_at',), {'order_id': new_id, 'updated_by': u['id']})
    else:
        db.q('INSERT INTO wf_surveys(order_id,updated_by) VALUES (%s,%s)', [new_id, u['id']])
    measures = {}
    for row in db.rows('SELECT * FROM wf_measurements WHERE order_id=%s ORDER BY id', [oid]):
        measures[int(row['id'])] = _dup_row('wf_measurements', row, ('id',), {'order_id': new_id, 'order_item_id': items[int(row['order_item_id'])]})
    drawings = {}
    for row in db.rows('SELECT * FROM wf_drawings WHERE order_id=%s ORDER BY id', [oid]):
        drawings[int(row['id'])] = _dup_row('wf_drawings', row, ('id', 'created_at'), {'order_id': new_id, 'measurement_id': measures[int(row['measurement_id'])]})
    new_quote = _dup_row('wf_quotations', quote, ('id', 'updated_at'), {
        'order_id': new_id, 'updated_by': u['id'], 'converted_at': quote.get('converted_at') or db.one('SELECT NOW() n')['n'],
    })
    for row in db.rows('SELECT * FROM wf_quotation_items WHERE quotation_id=%s ORDER BY id', [quote['id']]):
        over = {'quotation_id': new_quote, 'order_item_id': items[int(row['order_item_id'])]}
        if row.get('measurement_id'):
            over['measurement_id'] = measures.get(int(row['measurement_id']))
        if row.get('drawing_id'):
            over['drawing_id'] = drawings.get(int(row['drawing_id']))
        _dup_row('wf_quotation_items', row, ('id',), over)
    wf_log(new_id, u, 'order', 'Duplicated from order #' + str(int(oid)).zfill(4) + '. Sent for admin approval.')
    db.commit()
    session['go_orders'] = 1
    return True

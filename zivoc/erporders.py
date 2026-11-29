import json
import logging
import re
from datetime import timedelta

import requests

from . import config, db
from .core import AppError, now

log = logging.getLogger(__name__)


def _headers():
    return {'Authorization': 'token ' + config.ERP_TOKEN, 'Accept': 'application/json'}


def _error(response):
    text = ''
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        raw = body.get('_server_messages')
        if raw:
            try:
                parts = []
                for entry in json.loads(raw):
                    item = json.loads(entry) if isinstance(entry, str) else entry
                    parts.append(str(item.get('message', '')))
                text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', ' '.join(parts))).strip()
            except (ValueError, AttributeError, TypeError):
                text = ''
        if not text and body.get('exception'):
            text = str(body['exception'])
    return ('ERPNext rejected the request (HTTP %d). ' % response.status_code + text[:300]).strip()


def _call(method, path, **kwargs):
    try:
        response = requests.request(method, config.ERP_BASE_URL + path, headers=_headers(), timeout=(10, 60), **kwargs)
    except requests.RequestException:
        raise AppError('Could not connect to ERPNext.')
    if response.status_code < 200 or response.status_code >= 300:
        log.error('ERP API error %s %s: %s', response.status_code, path, response.text[:2000])
        raise AppError(_error(response))
    try:
        data = response.json()
    except ValueError:
        raise AppError('ERPNext returned an invalid response.')
    return data if isinstance(data, dict) else {}


def _ensure_group(group):
    path = '/api/resource/Customer Group/' + group
    try:
        response = requests.get(config.ERP_BASE_URL + path, headers=_headers(), timeout=(5, 20))
    except requests.RequestException:
        raise AppError('Could not connect to ERPNext.')
    if response.status_code == 200:
        return
    _call('POST', '/api/resource/Customer Group', json={
        'doctype': 'Customer Group', 'customer_group_name': group, 'parent_customer_group': 'All Customer Groups', 'is_group': 0,
    })


def _customer(name, group=None):
    if group:
        _ensure_group(group)
    found = _call('GET', '/api/resource/Customer', params={
        'filters': json.dumps([['customer_name', '=', name]]),
        'fields': json.dumps(['name', 'customer_group']),
        'limit_page_length': 1,
    }).get('data') or []
    if found and found[0].get('name'):
        if group and found[0].get('customer_group') != group and (found[0].get('customer_group') or '').strip().lower() != FRANCHISE_GROUP:
            _call('PUT', '/api/resource/Customer/' + found[0]['name'], json={'customer_group': group})
        return found[0]['name']
    payload = {'doctype': 'Customer', 'customer_name': name, 'customer_type': 'Individual'}
    if group:
        payload['customer_group'] = group
    created = (_call('POST', '/api/resource/Customer', json=payload).get('data') or {}).get('name')
    if not created:
        raise AppError('ERPNext customer could not be created.')
    return created


GROUP_BY_ROLE = {'freelancer': 'freelancer-customer', 'salesman': 'on customer'}
FRANCHISE_GROUP = 'is franchisy'


def customer_groups(names):
    names = sorted({str(n) for n in names if n})
    if not names or not config.ERP_TOKEN or not config.ERP_BASE_URL:
        return {}
    try:
        data = _call('GET', '/api/resource/Customer', params={
            'filters': json.dumps([['customer_name', 'in', names]]), 'fields': json.dumps(['customer_name', 'customer_group']),
            'limit_page_length': len(names) + 50}).get('data') or []
    except AppError:
        return {}
    return {row['customer_name']: row.get('customer_group') or '' for row in data}


def is_franchise_customer(name):
    return (customer_groups([name]).get(name) or '').strip().lower() == FRANCHISE_GROUP


def sales_order_payload(order, quote, rows, customer):
    start = now().date()
    delivery = str(start + timedelta(days=config.ERP_DELIVERY_DAYS))
    payload = {
        'doctype': 'Sales Order',
        'customer': customer,
        'order_type': 'Sales',
        'transaction_date': str(start),
        'delivery_date': delivery,
        'items': [{
            'item_code': row['item_code'], 'qty': int(row['quantity']), 'rate': float(row['unit_price']), 'delivery_date': delivery,
        } for row in rows],
    }
    if config.ERP_COMPANY:
        payload['company'] = config.ERP_COMPANY
    discount = float(quote['discount'] or 0)
    if discount > 0:
        payload['apply_discount_on'] = 'Net Total'
        payload['discount_amount'] = discount
    taxes = []
    if config.ERP_TAX_ACCOUNT and float(quote['tax_rate'] or 0) > 0:
        taxes.append({'charge_type': 'On Net Total', 'account_head': config.ERP_TAX_ACCOUNT, 'description': 'Tax', 'rate': float(quote['tax_rate'])})
    if config.ERP_CHARGES_ACCOUNT:
        for key, label in (('installation', 'Installation'), ('transport', 'Transport'), ('additional', 'Additional charges')):
            amount = float(quote[key] or 0)
            if amount > 0:
                taxes.append({'charge_type': 'Actual', 'account_head': config.ERP_CHARGES_ACCOUNT, 'description': label, 'tax_amount': amount})
    if taxes:
        payload['taxes'] = taxes
    return payload


def push_sales_order(oid, role=None):
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    order = db.one('SELECT * FROM orders WHERE id=%s', [oid])
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [oid])
    if not order or not quote:
        raise AppError('Quotation unavailable.')
    if order.get('erp_sales_order'):
        return order['erp_sales_order']
    rows = db.rows(
        'SELECT qi.quantity,qi.unit_price,ep.item_code FROM wf_quotation_items qi '
        'JOIN order_items oi ON oi.id=qi.order_item_id LEFT JOIN erp_products ep ON ep.product_id=oi.product_id '
        'WHERE qi.quotation_id=%s ORDER BY qi.id', [quote['id']])
    if not rows or any(not row['item_code'] for row in rows):
        raise AppError('Quotation items are not linked to ERPNext products.')
    payload = sales_order_payload(order, quote, rows, _customer(order['customer'], GROUP_BY_ROLE.get(role)))
    draft = _call('POST', '/api/resource/Sales Order', json=payload).get('data') or {}
    name = draft.get('name')
    if not name:
        raise AppError('ERPNext did not return a sales order.')
    try:
        _call('POST', '/api/method/frappe.client.submit', json={'doc': draft})
    except AppError:
        try:
            requests.delete(config.ERP_BASE_URL + '/api/resource/Sales Order/' + name, headers=_headers(), timeout=(5, 20))
        except requests.RequestException:
            log.exception('Could not remove draft sales order %s', name)
        raise
    db.q('UPDATE orders SET erp_sales_order=%s WHERE id=%s', [name, oid])
    return name


def _mode_account(mode, company, fallback):
    doc = _call('GET', '/api/resource/Mode of Payment/' + mode).get('data') or {}
    for row in doc.get('accounts') or []:
        if row.get('company') == company and row.get('default_account'):
            return row['default_account']
    return fallback


def push_payment_entry(order, requester, method, amount, number):
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    company = config.ERP_COMPANY
    sales_order = {}
    if order.get('erp_sales_order'):
        sales_order = _call('GET', '/api/resource/Sales Order/' + order['erp_sales_order']).get('data') or {}
        company = company or sales_order.get('company')
    if not company:
        raise AppError('ERPNext company could not be determined for this order.')
    info = _call('GET', '/api/resource/Company/' + company).get('data') or {}
    receivable = info.get('default_receivable_account')
    if method == 'Cash':
        account = _mode_account('Cash', company, info.get('default_cash_account'))
        mode = 'Cash'
    else:
        account = config.ERP_BANK_ACCOUNT
        mode = 'Cheque' if method == 'Cheque' else 'Wire Transfer'
    if not receivable or not account:
        raise AppError('ERPNext accounts for this payment are not configured.')
    paid = round(float(amount), 2)
    today = str(now().date())
    payload = {
        'doctype': 'Payment Entry',
        'payment_type': 'Receive',
        'company': company,
        'posting_date': today,
        'party_type': 'Customer',
        'party': _customer(order['customer'], GROUP_BY_ROLE.get(requester['role'])),
        'mode_of_payment': mode,
        'paid_from': receivable,
        'paid_to': account,
        'paid_amount': paid,
        'received_amount': paid,
        'description': 'payment entry from %s for %s posted from dashboard' % (requester['name'], order['customer']),
    }
    if method != 'Cash':
        payload['reference_no'] = number
        payload['reference_date'] = today
    if sales_order.get('name'):
        due = float(sales_order.get('grand_total') or 0) - float(sales_order.get('advance_paid') or 0)
        allocated = round(min(paid, due), 2)
        if allocated > 0:
            payload['references'] = [{
                'reference_doctype': 'Sales Order', 'reference_name': sales_order['name'],
                'total_amount': float(sales_order.get('grand_total') or 0), 'outstanding_amount': due, 'allocated_amount': allocated,
            }]
    draft = _call('POST', '/api/resource/Payment Entry', json=payload).get('data') or {}
    name = draft.get('name')
    if not name:
        raise AppError('ERPNext did not return a payment entry.')
    try:
        _call('POST', '/api/method/frappe.client.submit', json={'doc': draft})
    except AppError:
        try:
            requests.delete(config.ERP_BASE_URL + '/api/resource/Payment Entry/' + name, headers=_headers(), timeout=(5, 20))
        except requests.RequestException:
            log.exception('Could not remove draft payment entry %s', name)
        raise
    return name


def _so_links(sales_order):
    if not sales_order:
        return {}
    try:
        doc = _call('GET', '/api/resource/Sales Order/' + sales_order).get('data') or {}
    except AppError:
        return {}
    links = {}
    for row in doc.get('items') or []:
        links.setdefault(row.get('item_code'), []).append(row.get('name'))
    return links


def invoice_document(name):
    if not name:
        return {}
    return _call('GET', '/api/resource/Sales Invoice/' + requests.utils.quote(str(name), safe='')).get('data') or {}


def existing_invoice_names(names):
    names = [n for n in names if n]
    if not names:
        return set()
    try:
        data = _call('GET', '/api/resource/Sales Invoice', params={
            'filters': json.dumps([['name', 'in', names]]),
            'fields': json.dumps(['name']),
            'limit_page_length': len(names)}).get('data')
    except Exception:
        return None
    if not isinstance(data, list):
        return None
    return {d['name'] for d in data if isinstance(d, dict) and d.get('name')}


def invoice_details(names):
    names = [n for n in names if n]
    if not names:
        return {}
    try:
        data = _call('GET', '/api/resource/Sales Invoice', params={
            'filters': json.dumps([['name', 'in', names]]),
            'fields': json.dumps(['name', 'customer_name', 'status', 'posting_date', 'due_date', 'grand_total']),
            'limit_page_length': len(names)}).get('data') or []
    except AppError:
        return {}
    return {d['name']: d for d in data}


def sales_invoice_payload(order, data, customer, requester_role):
    day = str(data['date'])
    links = _so_links(order.get('erp_sales_order'))
    items = []
    for line in data['lines']:
        if not line.get('item_code'):
            continue
        item = {'item_code': line['item_code'], 'qty': float(line['qty']), 'rate': float(line['rate_exact'])}
        pool = links.get(line['item_code'])
        if pool:
            item['sales_order'] = order['erp_sales_order']
            item['so_detail'] = pool.pop(0)
        items.append(item)
    payload = {
        'doctype': 'Sales Invoice',
        'customer': customer,
        'posting_date': day,
        'set_posting_time': 1,
        'due_date': day,
        'update_stock': 0,
        'items': items,
        'remarks': 'Invoice %s posted from dashboard for order #%04d' % (data['number'], int(order['id'])),
    }
    if config.ERP_COMPANY:
        payload['company'] = config.ERP_COMPANY
    if float(data['discount']) > 0:
        payload['apply_discount_on'] = 'Net Total'
        payload['discount_amount'] = float(data['discount'])
    taxes = []
    for key, label in (('installation', 'Installation'), ('transport', 'Transport'), ('additional', 'Additional charges')):
        amount = float(data['charges'].get(key) or 0)
        if amount > 0:
            if not config.ERP_CHARGES_ACCOUNT:
                raise AppError('ERPNext charges account is not configured.')
            taxes.append({'charge_type': 'Actual', 'account_head': config.ERP_CHARGES_ACCOUNT, 'description': label, 'tax_amount': amount})
    if float(data['cgst']) > 0:
        rate = '%g' % (float(data['tax_rate']) / 2)
        taxes.append({'charge_type': 'Actual', 'account_head': config.ERP_CGST_ACCOUNT, 'description': 'CGST @ ' + rate + '%', 'tax_amount': float(data['cgst'])})
        taxes.append({'charge_type': 'Actual', 'account_head': config.ERP_SGST_ACCOUNT, 'description': 'SGST @ ' + rate + '%', 'tax_amount': float(data['sgst'])})
    if taxes:
        payload['taxes'] = taxes
    return payload


def push_sales_invoice(order, data, requester):
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    if any(not line.get('item_code') for line in data['lines'] if line.get('product')):
        raise AppError('Quotation items are not linked to ERPNext products.')
    customer = _customer(order['customer'], GROUP_BY_ROLE.get((requester or {}).get('role')))
    payload = sales_invoice_payload(order, data, customer, (requester or {}).get('role'))
    if not payload['items']:
        raise AppError('Invoice has no ERPNext items.')
    draft = _call('POST', '/api/resource/Sales Invoice', json=payload).get('data') or {}
    name = draft.get('name')
    if not name:
        raise AppError('ERPNext did not return a sales invoice.')
    try:
        _call('POST', '/api/method/frappe.client.submit', json={'doc': draft})
    except AppError:
        try:
            requests.delete(config.ERP_BASE_URL + '/api/resource/Sales Invoice/' + name, headers=_headers(), timeout=(5, 20))
        except requests.RequestException:
            log.exception('Could not remove draft sales invoice %s', name)
        raise
    return name

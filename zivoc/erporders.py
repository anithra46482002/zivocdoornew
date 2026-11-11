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
    return ('ERPNext rejected the sales order (HTTP %d). ' % response.status_code + text[:300]).strip()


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
        if group and found[0].get('customer_group') != group:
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

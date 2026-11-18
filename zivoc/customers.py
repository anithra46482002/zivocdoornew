import json
from urllib.parse import urlencode

import requests

from . import config, db
from .core import AppError
from .helpers import to_int

PAGE_SIZE = 50
GROUPS = ('freelancer-customer', 'on customer')
FIELDS = ['name', 'customer_name', 'customer_group', 'customer_type', 'mobile_no', 'email_id', 'territory', 'creation']
BASE_FIELDS = ['name', 'customer_name', 'customer_group', 'customer_type', 'territory', 'creation']


def _get(path, params):
    headers = {'Authorization': 'token ' + config.ERP_TOKEN, 'Accept': 'application/json'}
    try:
        response = requests.get(config.ERP_BASE_URL + path, params=params, headers=headers, timeout=(10, 30))
    except requests.RequestException:
        raise AppError('Could not connect to ERPNext.')
    try:
        body = response.json()
    except ValueError:
        body = None
    return response.status_code, body if isinstance(body, dict) else {}


def _filters(search, group, lead_names=None):
    and_filters = []
    if lead_names is not None:
        and_filters.append(['customer_name', 'in', lead_names or ['__none__']])
    if group:
        and_filters.append(['customer_group', '=', group])
    or_filters = []
    if search:
        like = '%' + search + '%'
        or_filters = [['customer_name', 'like', like], ['name', 'like', like]]
    return and_filters, or_filters


def fetch_customers(search, group, page, lead_names=None):
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERPNext is not configured.')
    and_filters, or_filters = _filters(search, group, lead_names)
    params = {'filters': json.dumps(and_filters), 'order_by': 'creation desc', 'limit_start': (page - 1) * PAGE_SIZE, 'limit_page_length': PAGE_SIZE}
    if or_filters:
        params['or_filters'] = json.dumps(or_filters)
    status, body = _get('/api/resource/Customer', dict(params, fields=json.dumps(FIELDS)))
    if status != 200:
        status, body = _get('/api/resource/Customer', dict(params, fields=json.dumps(BASE_FIELDS)))
    if status != 200 or not isinstance(body.get('data'), list):
        raise AppError('Customers could not be loaded from ERP.')
    count_params = {'doctype': 'Customer', 'filters': json.dumps(and_filters)}
    total = None
    if not or_filters:
        status, counted = _get('/api/method/frappe.client.get_count', count_params)
        if status == 200 and isinstance(counted.get('message'), int):
            total = counted['message']
    return body['data'], total


def customer_context(args, salesman_id=None):
    search = args.get('search', '').strip()[:100]
    group = args.get('group', '')
    group = group if group in GROUPS else ''
    page = max(1, to_int(args.get('p', 1), 1))
    rows, total, error = [], None, ''
    try:
        lead_names = None
        if salesman_id is not None:
            found = db.rows("SELECT DISTINCT customer FROM orders WHERE salesman_id=%s AND customer IS NOT NULL AND customer<>''", [int(salesman_id)])
            lead_names = [row['customer'] for row in found]
        rows, total = fetch_customers(search, group, page, lead_names)
    except AppError as exc:
        error = str(exc)
    has_next = len(rows) == PAGE_SIZE and (total is None or page * PAGE_SIZE < total)
    keep = {key: value for key, value in (('search', search), ('group', group)) if value}
    return {
        'c_rows': rows, 'c_error': error, 'c_search': search, 'c_group': group, 'c_page': page, 'c_total': total, 'c_offset': (page - 1) * PAGE_SIZE,
        'c_next': has_next, 'c_query': urlencode(keep), 'C_GROUPS': GROUPS,
    }

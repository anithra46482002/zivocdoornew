import json
import re
import secrets
import threading
import time
from urllib.parse import quote, urlencode

import requests
from flask import current_app

from . import catalog as erp, config, db
from .core import AppError, files, is_numeric
from .helpers import require_admin, required, to_int, val
from .uploads import image_info, read_upload

GROUPS = (('Selling Items', 'Selling Item'), ('Raw Material', 'Raw Material'), ('Services', 'Services'))
IMAGE_TYPES = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp'}
PRICE_RE = re.compile(r'^\d{1,13}(\.\d{1,2})?$')
PAGE_SIZE = 50
SYNC_INTERVAL = 300
FILTER_KEYS = ('q', 'category_id', 'item_group', 'standard_price_min', 'standard_price_max', 'retail_price_min', 'retail_price_max')
_sync = {'at': 0.0}
_lock = threading.Lock()


def _erp_error(response):
    text = ''
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        if body.get('exception'):
            text = str(body['exception'])
        elif body.get('_server_messages'):
            text = str(body['_server_messages'])
            try:
                first = json.loads(json.loads(body['_server_messages'])[0])
                text = str(first.get('message') or text)
            except (ValueError, TypeError, IndexError, AttributeError):
                pass
        elif isinstance(body.get('message'), (str, int, float)):
            text = str(body['message'])
    message = 'ERPNext request failed (HTTP %d).' % response.status_code
    return message + (' ' + text[:500] if text else '')


def _erp(method, path, **kwargs):
    if not config.ERP_TOKEN:
        raise AppError('Product API is not configured.')
    headers = {'Authorization': 'token ' + config.ERP_TOKEN, 'Accept': 'application/json'}
    try:
        response = requests.request(method, config.ERP_BASE_URL + path, headers=headers, timeout=(10, 60), **kwargs)
    except requests.RequestException:
        raise AppError('Could not connect to ERPNext.')
    if response.status_code < 200 or response.status_code >= 300:
        current_app.logger.error('ERP API error %s %s: %s', response.status_code, path, response.text[:2000])
        raise AppError(_erp_error(response))
    try:
        data = response.json()
    except ValueError:
        raise AppError('ERPNext returned an invalid JSON response.')
    if not isinstance(data, dict):
        raise AppError('ERPNext returned an invalid response.')
    return data


def _item_path(name):
    return '/api/resource/Item/' + quote(name, safe='')


def cache_item(row):
    name = str(row.get('name') or '').strip()
    if name == '':
        raise AppError('ERPNext returned an Item without a name.')
    code = str(row.get('item_code') or name).strip()
    label = str(row.get('item_name') or name).strip()
    group = str(row.get('item_group') or '').strip()
    uom = str(row.get('stock_uom') or '').strip()
    image = str(row['image']) if row.get('image') else None
    db.q(
        'INSERT INTO stock_products(erp_name,item_code,item_name,item_group,stock_uom,image,synced_at) VALUES (%s,%s,%s,%s,%s,%s,NOW()) '
        'ON DUPLICATE KEY UPDATE item_code=VALUES(item_code),item_name=VALUES(item_name),item_group=VALUES(item_group),'
        'stock_uom=VALUES(stock_uom),image=VALUES(image),synced_at=NOW()',
        [name[:190], code[:190], label[:190], group[:140], uom[:50], image[:500] if image else None],
    )


def sync_items():
    count = 0
    limit = 100
    while True:
        data = _erp('GET', '/api/resource/Item', params={
            'fields': json.dumps(['name', 'item_name', 'item_group', 'stock_uom', 'image']),
            'order_by': 'name asc', 'limit_start': count, 'limit_page_length': limit,
        })
        batch = data.get('data', [])
        if not isinstance(batch, list):
            raise AppError('Invalid product response received from ERPNext.')
        for row in batch:
            if isinstance(row, dict):
                cache_item(row)
        count += len(batch)
        if len(batch) < limit:
            break
    _sync['at'] = time.time()
    return count


def auto_sync():
    with _lock:
        if time.time() - _sync['at'] < SYNC_INTERVAL:
            return None
        _sync['at'] = time.time()
    try:
        sync_items()
    except AppError as exc:
        return 'Automatic ERPNext sync failed: ' + str(exc)
    except Exception:
        current_app.logger.exception('Automatic stock sync failed')
        return 'Automatic ERPNext sync failed.'
    return None


def _like(text):
    return '%' + text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def context(args):
    sync_error = auto_sync()
    view = 'categories' if args.get('view') == 'categories' else 'products'
    keep = {key: args.get(key, '').strip() for key in FILTER_KEYS if args.get(key, '').strip()}
    where = []
    params = []
    for key in ('category_id', 'item_group'):
        if key in keep:
            where.append('p.%s=%%s' % key)
            params.append(keep[key])
    for key in ('standard_price', 'retail_price'):
        for bound, op in (('min', '>='), ('max', '<=')):
            value = keep.get('%s_%s' % (key, bound))
            if value and is_numeric(value):
                where.append('p.%s %s %%s' % (key, op))
                params.append(value)
    if 'q' in keep:
        where.append('(p.item_name LIKE %s OR p.item_code LIKE %s)')
        params.extend([_like(keep['q'])] * 2)
    clause = (' WHERE ' + ' AND '.join(where)) if where else ''
    total = int(db.one('SELECT COUNT(*) n FROM stock_products p' + clause, params)['n'])
    pages = max(1, -(-total // PAGE_SIZE))
    page_no = min(max(1, to_int(args.get('p', 1), 1)), pages)
    offset = (page_no - 1) * PAGE_SIZE
    rows = db.rows(
        'SELECT p.*,c.name category_name FROM stock_products p LEFT JOIN stock_categories c ON c.id=p.category_id' + clause +
        ' ORDER BY p.item_name,p.id LIMIT %d OFFSET %d' % (PAGE_SIZE, offset), params)
    for row in rows:
        row['image_url'] = erp.product_image_url(row['image'])
    return {
        'stock_view': view, 'stock_product_count': int(db.one('SELECT COUNT(*) n FROM stock_products')['n']), 'stock_rows': rows, 'stock_total': total, 'stock_page': page_no, 'stock_pages': pages, 'stock_offset': offset,
        'stock_filters': keep, 'stock_query': urlencode(keep), 'stock_error': sync_error, 'stock_groups': GROUPS,
        'stock_categories': db.rows('SELECT c.*,(SELECT COUNT(*) FROM stock_products x WHERE x.category_id=c.id) n FROM stock_categories c ORDER BY c.name'),
        'stock_item_groups': [r['item_group'] for r in db.rows("SELECT DISTINCT item_group FROM stock_products WHERE item_group<>'' ORDER BY item_group")],
    }


def _price(key, optional=False):
    text = val(key, 20)
    if optional and text == '':
        return None
    if not PRICE_RE.match(text):
        raise AppError('Prices must be nonnegative with up to 2 decimal places.')
    return text


def _image(name):
    limit = 5 * 1024 * 1024
    data = read_upload(files().get('image'), limit)
    if data is None:
        return
    if not data or len(data) > limit:
        raise AppError('Upload a valid image up to 5 MB.')
    info = image_info(data)
    if not info or info[0] not in IMAGE_TYPES or info[1] > 8000 or info[2] > 8000:
        raise AppError('Use a valid JPEG, PNG or WebP image.')
    filename = 'product-%s.%s' % (secrets.token_hex(8), IMAGE_TYPES[info[0]])
    upload = _erp('POST', '/api/method/upload_file', files={'file': (filename, data, info[0])},
                  data={'is_private': '0', 'doctype': 'Item', 'docname': name})
    message = upload.get('message')
    url = message.get('file_url') if isinstance(message, dict) else ''
    if not url:
        raise AppError('ERPNext uploaded the file but did not return a file URL.')
    _erp('PUT', _item_path(name), json={'image': url})


def _sync_action(u):
    sync_items()


def _category_create(u):
    name = required('name', 150)
    if db.one('SELECT id FROM stock_categories WHERE LOWER(name)=LOWER(%s)', [name]):
        raise AppError('A category with this name already exists.')
    db.q('INSERT INTO stock_categories(name) VALUES (%s)', [name])


def _category_row():
    row = db.one('SELECT id FROM stock_categories WHERE id=%s', [to_int(val('id'))])
    if not row:
        raise AppError('Category not found.')
    return int(row['id'])


def _category_update(u):
    category_id = _category_row()
    name = required('name', 150)
    if db.one('SELECT id FROM stock_categories WHERE LOWER(name)=LOWER(%s) AND id<>%s', [name, category_id]):
        raise AppError('A category with this name already exists.')
    db.q('UPDATE stock_categories SET name=%s WHERE id=%s', [name, category_id])


def _category_delete(u):
    category_id = _category_row()
    db.begin()
    db.q('UPDATE stock_products SET category_id=NULL WHERE category_id=%s', [category_id])
    db.q('DELETE FROM stock_categories WHERE id=%s', [category_id])
    db.commit()


def _save(u):
    product_id = to_int(val('id')) or 0
    standard = _price('standard_price', True)
    retail = _price('retail_price', True)
    category = None
    raw_category = val('category_id')
    if raw_category != '':
        found = db.one('SELECT id FROM stock_categories WHERE id=%s', [to_int(raw_category)])
        if not found:
            raise AppError('Invalid category.')
        category = int(found['id'])
    valid = [value for _, value in GROUPS]
    if product_id:
        product = db.one('SELECT * FROM stock_products WHERE id=%s', [product_id])
        if not product:
            raise AppError('Product not found.')
        name = product['erp_name']
        label = required('item_name', 140)
        group = val('item_group', 140)
        if group not in valid and group != product['item_group']:
            raise AppError('Invalid item group.')
        if label != product['item_name'] or group != product['item_group']:
            _erp('PUT', _item_path(name), json={'item_name': label, 'item_group': group})
            db.q('UPDATE stock_products SET item_name=%s,item_group=%s WHERE id=%s', [label, group, product_id])
    else:
        group = val('item_group', 140)
        if group not in valid:
            raise AppError('Invalid item group.')
        code = required('item_code', 140)
        label = required('item_name', 140)
        uom = required('stock_uom', 140)
        maintain = 0 if group == 'Services' else (1 if val('maintain_stock') else 0)
        created = _erp('POST', '/api/resource/Item', json={
            'item_code': code, 'item_name': label, 'item_group': group, 'stock_uom': uom, 'is_stock_item': maintain,
        }).get('data')
        if not isinstance(created, dict) or not created.get('name'):
            raise AppError('ERPNext created the product but returned an invalid response.')
        name = str(created['name'])
        cache_item(created)
    db.q('UPDATE stock_products SET standard_price=%s,retail_price=%s,category_id=%s WHERE erp_name=%s', [standard, retail, category, name])
    try:
        _image(name)
        fresh = _erp('GET', _item_path(name)).get('data')
        if isinstance(fresh, dict):
            cache_item(fresh)
    except AppError as exc:
        raise AppError('Product and prices saved. Image or refresh failed: %s' % exc)


ACTIONS = {
    'stock_sync': _sync_action,
    'stock_category': _category_create,
    'stock_category_update': _category_update,
    'stock_category_delete': _category_delete,
    'stock_save': _save,
}


def stock_action(action, u):
    handler = ACTIONS.get(action)
    if handler is None:
        return False
    require_admin(u)
    handler(u)
    return True

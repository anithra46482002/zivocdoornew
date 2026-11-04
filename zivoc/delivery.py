import re

from flask import request, session

from . import db
from .core import AppError
from .helpers import owner, require_admin, required, to_int, val
from .vehicles import vehicle_options
from .workflow import wf_date, wf_id, wf_log

VEHICLE_RE = re.compile(r'^[A-Za-z0-9 \-]{4,20}$')


def delivery_current(oid):
    return db.one('SELECT * FROM delivery_schedules WHERE order_id=%s ORDER BY id DESC LIMIT 1', [oid])


def delivery_action(action, u):
    if action != 'delivery_save':
        return False
    require_admin(u)
    oid = wf_id('order_id')
    order = owner('orders', oid, u)
    date = wf_date(required('delivery_date', 10))
    kind = required('vehicle_type', 10)
    vehicle_id = None
    if kind == 'company':
        vehicle_id = to_int(val('vehicle_id'))
        vehicle = db.one('SELECT id,name,vehicle_number FROM vehicles WHERE id=%s', [vehicle_id]) if vehicle_id else None
        if not vehicle:
            raise AppError('Select a company vehicle.')
        number = vehicle['vehicle_number']
        label = 'company vehicle %s (%s)' % (vehicle['name'], number)
    elif kind == 'other':
        number = required('vehicle_number', 20).upper()
        if not VEHICLE_RE.match(number):
            raise AppError('Enter a valid vehicle number.')
        label = 'other vehicle ' + number
    else:
        raise AppError('Choose a vehicle.')
    current = delivery_current(oid)
    if current:
        db.q('UPDATE delivery_schedules SET delivery_date=%s,vehicle_type=%s,vehicle_id=%s,vehicle_number=%s,rescheduled_by=%s,rescheduled_at=NOW() WHERE id=%s',
             [date, kind, vehicle_id, number, u['id'], current['id']])
        wf_log(int(order['id']), u, order['stage'], 'Delivery rescheduled to %s with %s.' % (date, label))
    else:
        db.q('INSERT INTO delivery_schedules(order_id,delivery_date,vehicle_type,vehicle_id,vehicle_number,created_by) VALUES (%s,%s,%s,%s,%s,%s)',
             [order['id'], date, kind, vehicle_id, number, u['id']])
        wf_log(int(order['id']), u, order['stage'], 'Delivery scheduled for %s with %s.' % (date, label))
    session['go_delivery'] = 1
    return True


def delivery_dialog_ctx(u):
    if u['role'] != 'admin':
        return {'dl_current': None, 'dl_vehicles': []}
    oid = to_int(request.args.get('id', 0))
    return {'dl_current': delivery_current(oid) if oid else None, 'dl_vehicles': vehicle_options()}


def ctx_delivery(u, all_access):
    if u['role'] != 'admin':
        return {'deliveries': []}
    rows = db.rows(
        'SELECT d.*,o.customer,o.phone,o.address,v.name vehicle_name,v.brand vehicle_brand,s.name salesman,a.name scheduled_by,r.name rescheduled_by_name '
        'FROM delivery_schedules d JOIN orders o ON o.id=d.order_id JOIN users s ON s.id=o.salesman_id '
        'LEFT JOIN vehicles v ON v.id=d.vehicle_id LEFT JOIN users a ON a.id=d.created_by LEFT JOIN users r ON r.id=d.rescheduled_by '
        'WHERE d.id=(SELECT MAX(x.id) FROM delivery_schedules x WHERE x.order_id=d.order_id) ORDER BY d.delivery_date DESC,d.id DESC LIMIT 500')
    return {'deliveries': rows}

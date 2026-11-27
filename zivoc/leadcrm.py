import json
import re
from datetime import datetime, timedelta

from flask import Response, request

from . import db
from .core import AppError, hash_equals, now
from .helpers import csrf_token, owner, to_int, user, val

OUTCOMES = {
    'connected': 'Connected',
    'busy': 'Busy / Call Back',
    'no_answer': 'No Answer',
    'not_interested': 'Not Interested',
}
TOUCH_KINDS = {'call': 'Call initiated', 'whatsapp': 'WhatsApp opened', 'email': 'Email opened'}
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def ensure():
    db.q('CREATE TABLE IF NOT EXISTS lead_activities (id INT NOT NULL AUTO_INCREMENT PRIMARY KEY, lead_id INT NOT NULL, user_id INT NULL, '
         'kind VARCHAR(20) NOT NULL, title VARCHAR(200) NOT NULL, detail VARCHAR(500) NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, '
         'KEY lead_id (lead_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4')
    if not db.one("SHOW COLUMNS FROM leads LIKE 'email'"):
        db.q('ALTER TABLE leads ADD COLUMN email VARCHAR(190) NULL')
    if not db.one("SHOW COLUMNS FROM leads LIKE 'follow_status'"):
        db.q('ALTER TABLE leads ADD COLUMN follow_status VARCHAR(30) NULL')


def log_activity(lead_id, u, kind, title, detail=''):
    db.q('INSERT INTO lead_activities(lead_id,user_id,kind,title,detail,created_at) VALUES (%s,%s,%s,%s,%s,%s)',
         [int(lead_id), int(u['id']) if u else None, kind, title[:200], (detail or '')[:500], now().strftime('%Y-%m-%d %H:%M:%S')])


def _dt(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.strptime(str(value)[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        try:
            return datetime.strptime(str(value)[:10], '%Y-%m-%d')
        except ValueError:
            return now().replace(tzinfo=None)


def timeline(lead):
    items = []
    seen_created = False
    for row in db.rows('SELECT a.*,u.name actor FROM lead_activities a LEFT JOIN users u ON u.id=a.user_id WHERE a.lead_id=%s ORDER BY a.created_at DESC,a.id DESC LIMIT 200',
                       [int(lead['id'])]):
        seen_created = seen_created or row['kind'] == 'created'
        items.append({'at': _dt(row['created_at']), 'kind': row['kind'], 'title': row['title'], 'detail': row['detail'] or '', 'actor': row['actor'] or ''})
    if not seen_created:
        items.append({'at': _dt(lead.get('created_at') or lead.get('lead_date')), 'kind': 'created', 'title': 'Lead Created', 'detail': '', 'actor': ''})
    for order in db.rows('SELECT id,created_at,stage FROM orders WHERE lead_id=%s ORDER BY id', [int(lead['id'])]):
        items.append({'at': _dt(order['created_at']), 'kind': 'quote', 'title': 'Quotation / Order #%d created' % int(order['id']), 'detail': '', 'actor': ''})
    items.sort(key=lambda item: item['at'], reverse=True)
    for item in items:
        item['date'] = item['at'].strftime('%b %d')
        item['time'] = item['at'].strftime('%I:%M %p')
    return items


def lead_context(u):
    lead = owner('leads', to_int(request.args.get('id')), u)
    from .leads import lead_number
    lead['number'] = lead_number(lead)
    raw = re.sub(r'[\s\-()]', '', str(lead['phone'] or ''))
    digits = re.sub(r'\D', '', raw)
    lead['tel'] = ('+' if raw.startswith('+') else '') + digits
    lead['wa'] = digits if len(digits) > 10 else '91' + digits
    tomorrow = (now() + timedelta(days=1)).strftime('%Y-%m-%d')
    return {'lead': lead, 'timeline': timeline(lead), 'OUTCOMES': OUTCOMES, 'next_default': tomorrow, 'next_time_default': '10:00',
            'salesman_name': (db.one('SELECT name FROM users WHERE id=%s', [lead['salesman_id']]) or {}).get('name', '')}


def _followup(u):
    lead = owner('leads', to_int(val('id')), u)
    outcome = val('outcome', 20)
    if outcome and outcome not in OUTCOMES:
        raise AppError('Choose a valid call outcome.')
    note = val('note', 400)
    day = val('next_date', 10)
    clock = val('next_time', 5)
    due = None
    if day:
        try:
            due = datetime.strptime(day + ' ' + (clock or '10:00'), '%Y-%m-%d %H:%M')
        except ValueError:
            raise AppError('Enter a valid follow-up date and time.')
    if not outcome and not due and not note:
        raise AppError('Select a call outcome or schedule the next action.')
    db.begin()
    if outcome:
        log_activity(lead['id'], u, 'call', 'Call - ' + OUTCOMES[outcome], note)
    elif note:
        log_activity(lead['id'], u, 'note', 'Note added', note)
    if due:
        db.q("UPDATE reminders SET done=1 WHERE lead_id=%s AND order_id IS NULL AND done=0 AND title LIKE 'Lead follow-up:%%'", [lead['id']])
        db.q('INSERT INTO reminders(salesman_id,lead_id,title,due_at) VALUES (%s,%s,%s,%s)',
             [lead['salesman_id'], lead['id'], 'Lead follow-up: ' + lead['name'], due.strftime('%Y-%m-%d %H:%M:%S')])
        db.q('UPDATE leads SET contact_date=%s WHERE id=%s', [due.strftime('%Y-%m-%d'), lead['id']])
        log_activity(lead['id'], u, 'followup', 'Follow-up scheduled', due.strftime('%a, %b %d') + ' · ' + due.strftime('%I:%M %p'))
    db.commit()


def _status(u):
    from .leads import FOLLOW_STATUSES
    lead = owner('leads', to_int(val('id')), u)
    status = val('status', 30)
    if status not in FOLLOW_STATUSES:
        raise AppError('Choose a valid follow up status.')
    db.begin()
    db.q('UPDATE leads SET follow_status=%s WHERE id=%s', [status, lead['id']])
    db.commit()


def _email(u):
    lead = owner('leads', to_int(val('id')), u)
    email = val('email', 190)
    if email and not EMAIL_RE.match(email):
        raise AppError('Enter a valid email address.')
    db.q('UPDATE leads SET email=%s WHERE id=%s', [email or None, lead['id']])


def lead_action(action, u):
    if action == 'lead_followup':
        _followup(u)
        return True
    if action == 'lead_status':
        _status(u)
        return True
    if action == 'lead_email':
        _email(u)
        return True
    return False


def lead_touch():
    u = user()
    if not u or request.method != 'POST' or not hash_equals(csrf_token(), request.form.get('csrf', '')):
        return Response('{}', 403, mimetype='application/json')
    kind = request.form.get('kind', '')
    try:
        lead = owner('leads', to_int(request.form.get('id', 0)), u)
    except AppError:
        return Response('{}', 404, mimetype='application/json')
    if kind not in TOUCH_KINDS:
        return Response('{}', 400, mimetype='application/json')
    log_activity(lead['id'], u, kind, TOUCH_KINDS[kind])
    db.commit()
    return Response(json.dumps({'ok': True}), mimetype='application/json')

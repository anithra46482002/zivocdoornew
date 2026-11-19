import json
import re
import secrets

from flask import Response, request, send_file, session
from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from . import config, db
from .core import AppError, now, php_date
from .erporders import push_payment_entry

from .helpers import owner, positive, privileged, required, to_int, user
from .workflow import wf_id, wf_log

METHODS = ('Cash', 'Bank', 'Cheque')
PAGE_W = 760
PAGE_H = 300
BLUE = colors.HexColor('#2a5c95')


def receipt_for(oid):
    return db.one('SELECT * FROM order_receipts WHERE order_id=%s', [oid])


def receipt_dialog_ctx(u):
    oid = to_int(request.args.get('id', 0))
    rc = receipt_for(oid) if oid else None
    amount = 0
    if oid and u['role'] == 'finance':
        row = db.one('SELECT total,advance FROM orders WHERE id=%s', [oid])
        if row:
            amount = row['advance'] if row['advance'] and float(row['advance']) > 0 else row['total']
        if rc and rc.get('req_amount') is not None:
            amount = rc['req_amount']
    return {'rc': rc, 'rc_amount': amount, 'rc_methods': METHODS}


def _party_lines(order):
    quote = db.one('SELECT customer_details FROM wf_quotations WHERE order_id=%s', [order['id']])
    try:
        details = json.loads(quote['customer_details']) if quote and quote['customer_details'] else {}
    except ValueError:
        details = {}
    if not isinstance(details, dict):
        details = {}
    street = ', '.join(str(p).strip() for p in (details.get('address1') or order.get('address') or '', details.get('address2') or '') if str(p).strip())
    place = ', '.join(str(p).strip() for p in (details.get('post_office'), details.get('district'), details.get('state')) if p and str(p).strip())
    if details.get('postal_code'):
        place = (place + ' ' if place else '') + str(details['postal_code']).strip()
    lines = [order.get('customer') or '', street, place]
    return [re.sub(r'\s*[\r\n]+\s*', ', ', line) for line in lines if line]


def _fit(text, font, size, width):
    text = str(text)
    while text and stringWidth(text, font, size) > width:
        text = text[:-1]
    return text


def build_pdf(path, data):
    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    c.setTitle(data['number'])
    c.setAuthor(config.COMPANY['name'])
    c.setStrokeColor(BLUE)
    c.setLineWidth(1.2)
    c.rect(25, PAGE_H - 272, 717, 246)
    title = 'CASH RECEIPT' if data['method'] == 'Cash' else 'PAYMENT RECEIPT'
    c.setFillColor(BLUE)
    c.rect(134, PAGE_H - 61, 149, 23, stroke=0, fill=1)
    size = 17
    while stringWidth(title, 'Helvetica-Bold', size) > 135:
        size -= 0.5
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', size)
    c.drawCentredString(208.5, PAGE_H - 55.5, title)

    def label(x, top, text, right=False):
        c.setFillColor(BLUE)
        c.setFont('Helvetica-Bold', 11)
        (c.drawRightString if right else c.drawString)(x, PAGE_H - top * 0.528 - 4, text)

    def value(x, top, text, bold=False, right=False, width=300):
        c.setFillColor(colors.black)
        font = 'Helvetica-Bold' if bold else 'Helvetica'
        c.setFont(font, 11)
        text = _fit(text, font, 11, width)
        (c.drawRightString if right else c.drawString)(x, PAGE_H - top * 0.528 - 4, text)

    for top, text, shown, bold in ((90, 'No.', data['number'], True), (145, 'Date', data['date'], True), (195, 'Payment Method', data['method'], False), (250, 'Amount', data['amount'], True)):
        label(612, top, text, True)
        value(731, top, shown, bold, True, 110)
    label(35, 195, 'Received From')
    for top, line in zip((240, 268, 297), data['party']):
        value(35, top, line, False, False, 450)
    label(35, 349, 'For:')
    value(128, 349, data['purpose'], width=450)
    label(35, 414, 'Received By:')
    value(128, 414, data['company'], width=450)
    c.setStrokeColor(colors.black)
    c.setLineWidth(0.8)
    c.line(128, PAGE_H - 378 * 0.528, 586, PAGE_H - 378 * 0.528)
    c.line(128, PAGE_H - 443 * 0.528, 586, PAGE_H - 443 * 0.528)
    c.showPage()
    c.save()


def receipt_action(action, u):
    if action == 'receipt_request':
        if u['role'] not in ('salesman', 'freelancer'):
            raise AppError('Only salesmen and freelancers can request a receipt.')
        oid = wf_id('order_id')
        order = owner('orders', oid, u)
        if order.get('approval_status') != 'approved':
            raise AppError('The order must be approved before requesting a receipt.')
        if receipt_for(oid):
            raise AppError('A receipt has already been requested for this order.')
        method = required('payment_method', 30)
        if method not in METHODS:
            raise AppError('Choose a payment method.')
        amount = positive('amount')
        if float(amount) > float(order['total'] or 0):
            raise AppError('Amount cannot exceed the order total.')
        db.begin()
        db.q('INSERT INTO order_receipts(order_id,requested_by,req_method,req_amount) VALUES (%s,%s,%s,%s)', [oid, u['id'], method, amount])
        wf_log(oid, u, order['stage'], 'Receipt requested by ' + str(u['name']) + ' (' + method + ', Rs. {:,.2f}).'.format(float(amount)))
        db.commit()
        session['back_to_order'] = oid
        return True
    if action == 'receipt_generate':
        if u['role'] != 'finance':
            raise AppError('Finance access required.')
        oid = wf_id('order_id')
        order = owner('orders', oid, u)
        method = required('payment_method', 30)
        if method not in METHODS:
            raise AppError('Choose a payment method.')
        amount = positive('amount')
        purpose = required('received_for', 150)
        db.begin()
        rc = db.one('SELECT * FROM order_receipts WHERE order_id=%s FOR UPDATE', [oid])
        if not rc:
            raise AppError('No receipt has been requested for this order.')
        if rc['status'] == 'generated':
            raise AppError('The receipt has already been generated.')
        number = 'RCT-' + str(int(rc['id'])).zfill(4)
        filename = 'receipt-%d-%s.pdf' % (int(rc['id']), secrets.token_hex(6))
        config.RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
        build_pdf(config.RECEIPT_DIR / filename, {
            'number': number, 'date': php_date('d/m/Y', now()), 'method': method, 'amount': 'Rs. {:,.2f}'.format(float(amount)),
            'party': _party_lines(order), 'purpose': purpose, 'company': config.COMPANY['name']
        })
        entry = rc.get('erp_payment_entry')
        if not entry:
            requester = db.one('SELECT name,role FROM users WHERE id=%s', [rc['requested_by']])
            entry = push_payment_entry(order, requester, method, amount, number)
            db.q('UPDATE order_receipts SET erp_payment_entry=%s WHERE id=%s', [entry, rc['id']])
        db.q('UPDATE order_receipts SET status=%s,receipt_no=%s,payment_method=%s,amount=%s,received_for=%s,generated_by=%s,generated_at=NOW(),pdf_file=%s WHERE id=%s',
             ['generated', number, method, amount, purpose, u['id'], filename, rc['id']])
        wf_log(oid, u, order['stage'], 'Receipt ' + number + ' generated by ' + str(u['name']) + '. ERPNext payment entry ' + str(entry) + '.')
        db.commit()
        session['back_to_order'] = oid
        return True
    return False


def ctx_order_receipts(u, all_access):
    where = '1=1' if privileged(u) else 'o.salesman_id=%d' % int(u['id'])
    rows = db.rows(
        'SELECT r.*,o.customer,o.phone,o.total,ru.name requester,ru.role requester_role,gu.name generator '
        'FROM order_receipts r JOIN orders o ON o.id=r.order_id JOIN users ru ON ru.id=r.requested_by LEFT JOIN users gu ON gu.id=r.generated_by '
        'WHERE ' + where + ' ORDER BY r.id DESC LIMIT 500')
    return {'receipts': rows}


def receipt_file():
    u = user()
    if not u:
        return Response('Sign in required.', 401)
    try:
        oid = to_int(request.args.get('order', 0))
        owner('orders', oid, u)
        rc = receipt_for(oid)
        if not rc or rc['status'] != 'generated' or not rc['pdf_file']:
            raise AppError('Receipt unavailable.')
        path = config.RECEIPT_DIR / re.split(r'[\\/]', rc['pdf_file'])[-1]
        if not path.is_file():
            raise AppError('Receipt unavailable.')
        response = send_file(path, mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'inline; filename="%s.pdf"' % rc['receipt_no']
        return response
    except Exception:
        return Response('Receipt unavailable.', 404)

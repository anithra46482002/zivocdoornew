import json
import re
import secrets

from flask import Response, request, send_file, session
from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from . import config, db
from .core import AppError, now, php_date
from .commission import settle_order
from .erporders import push_payment_entry

from .helpers import finance_access, order_label, owner, positive, privileged, required, to_int, user
from .workflow import wf_id, wf_log

METHODS = ('Cash', 'Bank', 'Cheque')
PAGE_W = 760
PAGE_H = 300
BLUE = colors.HexColor('#2a5c95')


def receipt_pdf_approval_table_exists():
    return bool(db.one("SHOW TABLES LIKE 'order_receipt_pdf_approvals'"))


def receipts_for(oid):
    return db.rows('SELECT * FROM order_receipts WHERE order_id=%s ORDER BY id', [oid])


def _committed(oid, skip=0):
    if receipt_pdf_approval_table_exists():
        row = db.one("SELECT COALESCE(SUM(COALESCE(r.amount,r.req_amount,0)),0) s FROM order_receipts r LEFT JOIN order_receipt_pdf_approvals pa ON pa.receipt_id=r.id WHERE r.order_id=%s AND r.id<>%s AND COALESCE(pa.status,'pending')<>'rejected'", [oid, skip])
    else:
        row = db.one('SELECT COALESCE(SUM(COALESCE(amount,req_amount,0)),0) s FROM order_receipts WHERE order_id=%s AND id<>%s', [oid, skip])
    return float(row['s'] or 0) if row else 0.0


def receipt_dialog_ctx(u):
    oid = to_int(request.args.get('id', 0))
    rows = receipts_for(oid) if oid else []
    total = 0.0
    if oid:
        row = db.one('SELECT total FROM orders WHERE id=%s', [oid])
        total = float(row['total'] or 0) if row else 0.0
    remaining = max(round(total - _committed(oid), 2), 0) if oid else 0
    return {'rc_list': rows, 'rc_pending': sum(1 for r in rows if r['status'] != 'generated'), 'rc_remaining': remaining, 'rc_total': total, 'rc_methods': METHODS}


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


def _issue(rc, order, u, method, amount, purpose):
    if not receipt_pdf_approval_table_exists():
        raise AppError('The Order Receipt PDF approval database migration must be applied before generating receipts.')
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
    wf_log(order['id'], u, order['stage'], 'Receipt ' + number + ' generated by ' + str(u['name']) + ' (' + method + ', Rs. {:,.2f}). ERPNext payment entry '.format(float(amount)) + str(entry) + '.')
    if settle_order(int(order['id'])):
        wf_log(order['id'], u, order['stage'], 'Order fully received. Commission approved.')
    db.q("INSERT INTO order_receipt_pdf_approvals(receipt_id,status) VALUES (%s,'pending')", [rc['id']])
    return number


def _issue_pdf_for_approval(rc, order, u, method, amount, purpose):
    if not receipt_pdf_approval_table_exists():
        raise AppError('The Order Receipt PDF approval database migration must be applied before generating receipts.')
    number = 'RCT-' + str(int(rc['id'])).zfill(4)
    filename = 'receipt-%d-%s.pdf' % (int(rc['id']), secrets.token_hex(6))
    config.RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    build_pdf(config.RECEIPT_DIR / filename, {
        'number': number, 'date': php_date('d/m/Y', now()), 'method': method, 'amount': 'Rs. {:,.2f}'.format(float(amount)),
        'party': _party_lines(order), 'purpose': purpose, 'company': config.COMPANY['name']
    })
    db.q('UPDATE order_receipts SET status=%s,receipt_no=%s,payment_method=%s,amount=%s,received_for=%s,generated_by=%s,generated_at=NOW(),pdf_file=%s WHERE id=%s',
         ['generated', number, method, amount, purpose, u['id'], filename, rc['id']])
    db.q("INSERT INTO order_receipt_pdf_approvals(receipt_id,status) VALUES (%s,'pending')", [rc['id']])
    wf_log(order['id'], u, order['stage'], 'Receipt PDF ' + number + ' generated and sent for Admin/Finance approval.')
    return number


def receipt_action(action, u):
    if action == 'receipt_request':
        if u['role'] not in ('salesman', 'freelancer'):
            raise AppError('Only salesmen and freelancers can generate a receipt.')
        oid = wf_id('order_id')
        order = owner('orders', oid, u)
        method = required('payment_method', 30)
        if method not in METHODS:
            raise AppError('Choose a payment method.')
        amount = positive('amount')
        total = float(order['total'] or 0)
        if float(amount) > total:
            raise AppError('Amount cannot exceed the order total.')
        db.begin()
        order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
        remaining = round(total - _committed(oid), 2)
        if round(float(amount) - remaining, 2) > 0:
            raise AppError('Amount cannot exceed the remaining balance of Rs. {:,.2f}.'.format(max(remaining, 0)))
        db.q('INSERT INTO order_receipts(order_id,requested_by,req_method,req_amount) VALUES (%s,%s,%s,%s)', [oid, u['id'], method, amount])
        rc = db.one('SELECT * FROM order_receipts WHERE id=%s FOR UPDATE', [db.insert_id()])
        _issue_pdf_for_approval(rc, order, u, method, amount, 'Order ' + order_label(oid))
        db.commit()
        session['back_to_order'] = oid
        session['flash'] = 'Receipt PDF generated and sent to Admin and Finance for approval. It will appear in Order Receipts after approval.'
        return True
    if action == 'receipt_generate':
        if not finance_access(u):
            raise AppError('Finance access required.')
        rid = wf_id('receipt_id')
        method = required('payment_method', 30)
        if method not in METHODS:
            raise AppError('Choose a payment method.')
        amount = positive('amount')
        purpose = required('received_for', 150)
        db.begin()
        rc = db.one('SELECT * FROM order_receipts WHERE id=%s FOR UPDATE', [rid])
        if not rc:
            raise AppError('Receipt request not found.')
        if rc['status'] == 'generated':
            raise AppError('The receipt has already been generated.')
        oid = int(rc['order_id'])
        order = owner('orders', oid, u)
        remaining = round(float(order['total'] or 0) - _committed(oid, rid), 2)
        if round(float(amount) - remaining, 2) > 0:
            raise AppError('Amount cannot exceed the remaining balance of Rs. {:,.2f}.'.format(max(remaining, 0)))
        _issue(rc, order, u, method, amount, purpose)
        db.commit()
        session['back_to_order'] = oid
        session['flash'] = 'Receipt PDF generated. Waiting for Admin or Finance approval before it appears in Order Receipts.'
        return True
    return False


def ctx_order_receipts(u, all_access):
    where = ['1=1' if privileged(u) else 'o.salesman_id=%d' % int(u['id'])]
    oid = to_int(request.args.get('order', 0))
    if oid:
        where.append('r.order_id=%d' % oid)
    if not receipt_pdf_approval_table_exists():
        rows = []
    else:
        rows = db.rows(
            'SELECT r.*,o.customer,o.phone,o.total,ru.name requester,ru.role requester_role,gu.name generator,au.name pdf_approver,pa.status pdf_approval_status,pa.approved_role pdf_approved_role,pa.approved_at pdf_approved_at '
            'FROM order_receipts r JOIN orders o ON o.id=r.order_id JOIN users ru ON ru.id=r.requested_by LEFT JOIN users gu ON gu.id=r.generated_by '
            'JOIN order_receipt_pdf_approvals pa ON pa.receipt_id=r.id JOIN users au ON au.id=pa.approved_by '
            "WHERE (" + ' AND '.join(where) + ") AND r.status='generated' AND r.pdf_file IS NOT NULL AND r.pdf_file<>'' "
            "AND pa.status='approved' AND pa.approved_by IS NOT NULL AND pa.approved_role IN ('admin','finance') AND BINARY au.role=BINARY pa.approved_role "
            'ORDER BY r.id DESC LIMIT 500')
    summary = None
    if oid and rows:
        approved = sum(float(r['amount'] or 0) for r in rows)
        total = float(rows[0]['total'] or 0)
        summary = {'order_id': oid, 'total': total, 'approved': approved, 'pending': 0, 'balance': max(round(total - approved, 2), 0)}
    return {'receipts': rows, 'rc_summary': summary, 'rc_methods': METHODS}



def receipt_file():
    u = user()
    if not u:
        return Response('Sign in required.', 401)
    try:
        rid = to_int(request.args.get('receipt', 0))
        if rid:
            rc = db.one('SELECT * FROM order_receipts WHERE id=%s', [rid])
        else:
            rc = db.one("SELECT * FROM order_receipts WHERE order_id=%s AND status='generated' ORDER BY id DESC LIMIT 1", [to_int(request.args.get('order', 0))])
        if not rc:
            raise AppError('Receipt unavailable.')
        owner('orders', rc['order_id'], u)
        if rc['status'] != 'generated' or not rc['pdf_file']:
            raise AppError('Receipt unavailable.')
        approval = db.one("SELECT pa.status,pa.approved_by,pa.approved_role,pa.approved_at,au.role actual_approver_role FROM order_receipt_pdf_approvals pa JOIN users au ON au.id=pa.approved_by WHERE pa.receipt_id=%s", [rc['id']])
        if (not approval or approval['status'] != 'approved' or not approval['approved_by']
                or approval['approved_role'] not in ('admin', 'finance')
                or approval['actual_approver_role'] != approval['approved_role'] or not approval['approved_at']):
            raise AppError('Receipt PDF is awaiting Admin or Finance approval.')
        if not approval or approval['status'] != 'approved':
            raise AppError('Receipt PDF is awaiting Admin or Finance approval.')
        path = config.RECEIPT_DIR / re.split(r'[\\/]', rc['pdf_file'])[-1]
        if not path.is_file():
            raise AppError('Receipt unavailable.')
        response = send_file(path, mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'inline; filename="%s.pdf"' % rc['receipt_no']
        return response
    except Exception:
        return Response('Receipt unavailable.', 404)

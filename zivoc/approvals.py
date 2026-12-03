import json

from flask import Response, request, session

from . import db
from .core import AppError, hash_equals, post
from .helpers import csrf_token, finance_access, order_label, user
from .invoices import invoice_action
from .quotations import qt_action
from .receipts import receipt_action, receipt_pdf_approval_table_exists


def _money(value):
    return 'Rs. {:,.2f}'.format(float(value or 0))


def _stamp(value):
    return str(value)[:16] if value else ''


def approval_items(u):
    if not u or u['role'] not in ('admin', 'finance'):
        return []
    items = []
    for r in db.rows(
            "SELECT i.id,i.invoice_no,i.grand_total,i.created_at,o.id oid,o.customer,cu.name requester FROM invoices i "
            "JOIN orders o ON o.id=i.order_id LEFT JOIN users cu ON cu.id=i.created_by WHERE i.status='requested' ORDER BY i.id DESC LIMIT 100"):
        items.append({'type': 'invoice', 'id': int(r['id']), 'title': 'Sales invoice approval',
                      'subject': str(r['invoice_no']) + ' · ' + str(r['customer'] or '-'),
                      'meta': 'Order ' + order_label(r['oid']) + ' · ' + _money(r['grand_total']),
                      'by': r['requester'] or '', 'at': _stamp(r['created_at']), 'sort': str(r['created_at'] or ''), 'url': '?page=sales_invoice&id=' + str(int(r['id'])),
                      'confirm': 'Approve invoice ' + str(r['invoice_no']) + ' and push it to ERPNext?'})
    if u['role'] == 'admin':
        for r in db.rows(
                "SELECT o.id,o.customer,o.total,o.created_at,su.name requester FROM orders o LEFT JOIN users su ON su.id=o.salesman_id "
                "WHERE o.approval_status IN ('awaiting','erp_pending') ORDER BY o.id DESC LIMIT 100"):
            items.append({'type': 'order', 'id': int(r['id']), 'title': 'Convert to order approval',
                          'subject': order_label(r['id']) + ' · ' + str(r['customer'] or '-'),
                          'meta': _money(r['total']),
                          'by': r['requester'] or '', 'at': _stamp(r['created_at']), 'sort': str(r['created_at'] or ''), 'url': '?page=quotation_create&id=' + str(int(r['id'])) + '&view=order',
                          'confirm': 'Approve order ' + order_label(r['id']) + '?'})
    if finance_access(u):
        for r in db.rows(
                "SELECT r.id,r.order_id,r.req_amount,r.req_method,r.requested_at,o.customer,ru.name requester FROM order_receipts r "
                "JOIN orders o ON o.id=r.order_id LEFT JOIN users ru ON ru.id=r.requested_by WHERE r.status<>'generated' ORDER BY r.id DESC LIMIT 100"):
            items.append({'type': 'receipt', 'id': int(r['id']), 'title': 'Receipt approval',
                          'subject': 'Order ' + order_label(r['order_id']) + ' · ' + str(r['customer'] or '-'),
                          'meta': str(r['req_method'] or '') + ' · ' + _money(r['req_amount']),
                          'by': r['requester'] or '', 'at': _stamp(r['requested_at']), 'sort': str(r['requested_at'] or ''), 'url': '?page=quotation_create&id=' + str(int(r['order_id'])) + '&view=order',
                          'confirm': 'Approve receipt of ' + _money(r['req_amount']) + ' for order ' + order_label(r['order_id']) + '?'})
    if receipt_pdf_approval_table_exists():
        for r in db.rows(
                "SELECT r.id receipt_id,pa.requested_at,r.order_id,r.receipt_no,r.amount,r.payment_method,o.customer,gu.name requester "
                "FROM order_receipts r JOIN order_receipt_pdf_approvals pa ON pa.receipt_id=r.id "
                "JOIN orders o ON o.id=r.order_id LEFT JOIN users gu ON gu.id=r.generated_by "
                "WHERE r.status='generated' AND r.pdf_file IS NOT NULL AND r.pdf_file<>'' AND pa.status='pending' "
                "ORDER BY pa.requested_at DESC LIMIT 100"):
            items.append({'type': 'receipt_pdf', 'id': int(r['receipt_id']), 'order_id': int(r['order_id']), 'title': 'Order receipt PDF approval',
                          'subject': str(r['receipt_no'] or ('Receipt #' + str(r['receipt_id']))) + ' · ' + str(r['customer'] or '-'),
                          'meta': 'Order ' + order_label(r['order_id']) + ' · ' + str(r['payment_method'] or '') + ' · ' + _money(r['amount']),
                          'by': r['requester'] or '', 'at': _stamp(r['requested_at']), 'sort': str(r['requested_at'] or ''),
                          'url': '?page=quotation_create&id=' + str(int(r['order_id'])) + '&view=order',
                          'confirm': 'Approve generated receipt PDF ' + str(r['receipt_no'] or r['receipt_id']) + ' for order ' + order_label(r['order_id']) + '?'})
    items.sort(key=lambda x: x['sort'], reverse=True)
    return items



def approval_count(u):
    return len(approval_items(u))


def _json(body, status=200):
    return Response(json.dumps(body), status, mimetype='application/json')


def approvals_json():
    u = user()
    if not u:
        return _json({'count': 0, 'items': []}, 401)
    items = approval_items(u)
    return _json({'count': len(items), 'items': items})


def approvals_act():
    u = user()
    if not u or request.method != 'POST' or not hash_equals(csrf_token(), request.form.get('csrf', '')):
        return _json({'ok': False, 'error': 'Session expired. Reload and try again.'}, 403)
    kind = request.form.get('type', '')
    try:
        rid = int(request.form.get('id', '0'))
    except ValueError:
        rid = 0
    data = post()
    try:
        if kind == 'invoice':
            data['invoice_id'] = str(rid)
            done = invoice_action('invoice_approve', u)
        elif kind == 'order':
            data['order_id'] = str(rid)
            done = qt_action('qt_approve', u)
        elif kind == 'order_reject':
            data['order_id'] = str(rid)
            done = qt_action('qt_reject', u)
        elif kind == 'receipt_pdf':
            if u['role'] not in ('admin', 'finance'):
                raise AppError('Admin or Finance approval required.')
            decision = request.form.get('decision', 'approve').strip().lower()
            if decision not in ('approve', 'reject'):
                raise AppError('Invalid receipt PDF approval decision.')
            db.begin()
            receipt = db.one("SELECT id FROM order_receipts WHERE id=%s AND status='generated' AND pdf_file IS NOT NULL AND pdf_file<>'' FOR UPDATE", [rid])
            if not receipt:
                raise AppError('Generated receipt PDF not found.')
            approval = db.one('SELECT * FROM order_receipt_pdf_approvals WHERE receipt_id=%s FOR UPDATE', [rid])
            if not approval:
                raise AppError('Receipt PDF approval request does not exist. Legacy receipts without an explicit approval request cannot be approved.')
            if approval['status'] != 'pending':
                raise AppError('Receipt PDF approval has already been decided.')
            if decision == 'approve':
                db.q("UPDATE order_receipt_pdf_approvals SET status='approved',approved_by=%s,approved_role=%s,approved_at=NOW() WHERE receipt_id=%s AND status='pending'",
                     [u['id'], u['role'], rid])
            else:
                db.q("UPDATE order_receipt_pdf_approvals SET status='rejected' WHERE receipt_id=%s AND status='pending'", [rid])
            db.commit()
            done = True
        elif kind == 'receipt':
            rc = db.one('SELECT * FROM order_receipts WHERE id=%s', [rid])
            if not rc:
                raise AppError('Receipt request not found.')
            data.update({'receipt_id': str(rid), 'payment_method': str(rc['req_method'] or ''), 'amount': str(rc['req_amount'] or ''),
                         'received_for': 'Order ' + order_label(rc['order_id'])})
            done = receipt_action('receipt_generate', u)
        else:
            raise AppError('Unknown approval.')
        if not done:
            raise AppError('Could not approve.')
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        session.pop('go_receipts', None)
        message = str(exc) if isinstance(exc, AppError) else 'Approval failed. Check the server log.'
        return _json({'ok': False, 'error': message}, 400)
    session.pop('go_receipts', None)
    session.pop('go_orders', None)
    items = approval_items(u)
    return _json({'ok': True, 'count': len(items), 'items': items})

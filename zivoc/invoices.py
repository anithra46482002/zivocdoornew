import io
import json
import os
import re
from datetime import datetime
from urllib.parse import urlencode

from flask import Response, request, send_file, session
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import config, db
from .commission import attach_invoice, calculate
from .core import AppError, add_days, now, php_date, php_round
from .erporders import existing_invoice_names, invoice_details, invoice_document, push_sales_invoice
from .helpers import owner, privileged, to_int, user, val
from .workflow import wf_date, wf_id, wf_log

ONES = ('', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen',
        'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen')
TENS = ('', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety')
STATUS_LABEL = {'requested': 'Pending Approval', 'approved': 'Approved'}
BLUE = colors.HexColor('#2b3a8f')
GREY = colors.HexColor('#eeeeee')
PAGE_W, PAGE_H = 595.27, 841.89
LEFT, RIGHT = 20, 575
_fonts = {}


def words(number):
    number = int(number)
    if number == 0:
        return 'Zero'
    if number < 20:
        return ONES[number]
    if number < 100:
        return (TENS[number // 10] + ' ' + ONES[number % 10]).strip()
    if number < 1000:
        return (ONES[number // 100] + ' Hundred ' + words(number % 100) if number % 100 else ONES[number // 100] + ' Hundred').strip()
    for size, label in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if number >= size:
            rest = number % size
            return (words(number // size) + ' ' + label + (' ' + words(rest) if rest else '')).strip()
    return ''


def indian(value):
    whole, _, frac = ('%.2f' % float(value)).partition('.')
    sign = '-' if whole.startswith('-') else ''
    whole = whole.lstrip('-')
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ','.join(groups) + ',' + tail
    return sign + whole + '.' + frac


def _fy(day):
    start = day.year if day.month >= 4 else day.year - 1
    return '%02d-%02d' % (start % 100, (start + 1) % 100)


def _next_number(day):
    prefix = _fy(day) + '/B2B/'
    row = db.one("SELECT COALESCE(MAX(CAST(SUBSTRING_INDEX(invoice_no,'/',-1) AS UNSIGNED)),0) n FROM invoices WHERE invoice_no LIKE %s FOR UPDATE", [prefix + '%'])
    return prefix + str(int(row['n']) + 1).zfill(4)


def _json(text):
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def build_data(order, inv, day):
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [order['id']])
    if not quote:
        raise AppError('Quotation unavailable.')
    rows = db.rows(
        'SELECT qi.quantity,qi.unit_price,qi.line_total,p.name,ep.item_code FROM wf_quotation_items qi JOIN order_items oi ON oi.id=qi.order_item_id '
        'JOIN products p ON p.id=oi.product_id LEFT JOIN erp_products ep ON ep.product_id=oi.product_id WHERE qi.quotation_id=%s ORDER BY qi.id', [quote['id']])
    if not rows:
        raise AppError('Quotation items unavailable.')
    subtotal = sum(float(r['line_total']) for r in rows)
    discount = float(quote['discount'] or 0)
    rate = float(quote['tax_rate'] or 0)
    inv_cfg = config.INVOICE
    lines = []
    given = 0.0
    for index, row in enumerate(rows):
        gross = float(row['line_total'])
        if index == len(rows) - 1:
            share = php_round(discount - given, 2)
        else:
            share = php_round(discount * gross / subtotal, 2) if subtotal > 0 else 0.0
        given += share
        taxable = php_round(gross - share, 2)
        qty = int(row['quantity'])
        lines.append({'desc': row['name'], 'hsn': inv_cfg['hsn'], 'qty': qty, 'uom': inv_cfg['uom'], 'rate': php_round(taxable / qty, 2) if qty else 0.0,
                      'rate_exact': float(row['unit_price']), 'taxable': taxable, 'product': True, 'item_code': row['item_code']})
    charges = {}
    for key, label in (('installation', 'Installation charges'), ('transport', 'Transport charges'), ('additional', 'Additional charges')):
        amount = float(quote[key] or 0)
        charges[key] = amount
        if amount > 0:
            lines.append({'desc': label, 'hsn': '', 'qty': 1, 'uom': inv_cfg['uom'], 'rate': amount, 'rate_exact': amount, 'taxable': amount, 'product': False, 'item_code': None})
    for line in lines:
        line['cgst'] = php_round(line['taxable'] * rate / 200, 2)
        line['sgst'] = line['cgst']
        line['total'] = php_round(line['taxable'] + line['cgst'] + line['sgst'], 2)
    taxable_sum = php_round(sum(l['taxable'] for l in lines), 2)
    cgst = php_round(sum(l['cgst'] for l in lines), 2)
    sgst = php_round(sum(l['sgst'] for l in lines), 2)
    grand = php_round(taxable_sum + cgst + sgst, 2)
    rounded = php_round(grand, 0)
    details = _json(quote.get('customer_details'))
    party = [order['customer']] + [str(p).strip() for p in (details.get('address1') or order.get('address') or '', details.get('address2'), details.get('post_office'),
                                                             details.get('district'), details.get('state'), details.get('postal_code')) if p and str(p).strip()] + ['India']
    party = [re.sub(r'\s*[\r\n]+\s*', ', ', p) for p in party]
    place = str(details.get('post_office') or details.get('district') or details.get('state') or '').upper()
    return {
        'number': inv['invoice_no'], 'date': str(day), 'tax_rate': rate, 'discount': discount, 'charges': charges, 'party': party, 'place': place,
        'lines': lines, 'taxable': taxable_sum, 'cgst': cgst, 'sgst': sgst, 'grand': grand, 'rounded': rounded, 'round_off': php_round(rounded - grand, 2),
        'qty': sum(l['qty'] for l in lines if l['product']),
    }


def _pdf_fonts():
    if _fonts:
        return _fonts['r'], _fonts['b'], _fonts['sym']
    regular, bold, symbol = 'Helvetica', 'Helvetica-Bold', 'Rs.'
    for a, b in (('C:/Windows/Fonts/arial.ttf', 'C:/Windows/Fonts/arialbd.ttf'),
                 ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
                 ('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf')):
        if os.path.isfile(a) and os.path.isfile(b):
            try:
                pdfmetrics.registerFont(TTFont('InvR', a))
                pdfmetrics.registerFont(TTFont('InvB', b))
                regular, bold, symbol = 'InvR', 'InvB', '\u20b9'
                break
            except Exception:
                continue
    _fonts.update({'r': regular, 'b': bold, 'sym': symbol})
    return regular, bold, symbol


def build_pdf(data):
    reg, bold, sym = _pdf_fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H))
    c.setTitle('Invoice ' + data['number'])
    c.setAuthor(config.INVOICE['name'])
    c.setLineWidth(0.7)
    cfg = config.INVOICE

    def Y(t):
        return PAGE_H - t

    def text(x, t, s, font=reg, size=7.5, align='l', color=colors.black):
        c.setFillColor(color)
        c.setFont(font, size)
        s = str(s)
        if align == 'r':
            c.drawRightString(x, Y(t), s)
        elif align == 'c':
            c.drawCentredString(x, Y(t), s)
        else:
            c.drawString(x, Y(t), s)

    def hline(t, x1=LEFT, x2=RIGHT):
        c.line(x1, Y(t), x2, Y(t))

    def vline(x, t1, t2):
        c.line(x, Y(t1), x, Y(t2))

    text(PAGE_W / 2, 34, 'Tax Invoice', bold, 11, 'c')
    top = 44
    header_h = 104
    logo = os.path.join(os.path.dirname(__file__), 'assets', 'zi_logo.png')
    if os.path.isfile(logo):
        c.drawImage(ImageReader(logo), LEFT + 8, Y(top + 8) - 86, width=90, height=86, preserveAspectRatio=True, anchor='nw', mask='auto')
    text(LEFT + 112, top + 20, cfg['name'], bold, 12, 'l', BLUE)
    t = top + 34
    for line in cfg['address']:
        text(LEFT + 112, t, line, reg, 7.5)
        t += 10.5
    text(LEFT + 112, t + 2, 'GSTIN : ' + cfg['gstin'], bold, 7.5)
    qr = QrCodeWidget('%s|%s|%s|%s' % (data['number'], data['date'], cfg['gstin'], '%.2f' % data['rounded']))
    x1, y1, x2, y2 = qr.getBounds()
    size = 84
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, c, RIGHT - size - 8, Y(top + 8) - size)
    t = top + header_h
    hline(t)
    row_h = 30
    mid_a, mid_b = LEFT + 250, LEFT + 400
    text(LEFT + 6, t + 12, 'Email: ' + cfg['email'], bold, 7.5)
    text(LEFT + 6, t + 23, 'Web : ' + cfg['web'], bold, 7.5)
    text((mid_a + mid_b) / 2, t + 19, 'TAX INVOICE B2B', bold, 8, 'c')
    text(RIGHT - 6, t + 12, 'Company: Zivoc', bold, 7.5, 'r')
    text(RIGHT - 6, t + 23, 'Currency: INR', bold, 7.5, 'r')
    vline(mid_a, t, t + row_h)
    vline(mid_b, t, t + row_h)
    t += row_h
    hline(t)
    row_h = 48
    day = data['date'][8:10] + '-' + data['date'][5:7] + '-' + data['date'][:4]
    for i, (label, value) in enumerate((('Invoice No :', data['number']), ('Invoice Date:', day), ('Due Date:', day))):
        text(LEFT + 6, t + 13 + i * 13, label, bold, 7.5)
        text(LEFT + 70, t + 13 + i * 13, value, reg, 7.5)
    tx = LEFT + 250 + 8
    text(tx, t + 13, 'Transportation Mode', bold, 7.5)
    c.line(tx, Y(t + 15), tx + 78, Y(t + 15))
    text(tx, t + 26, 'Vehicle Number', reg, 7.5)
    text(tx + 100, t + 26, ': -', reg, 7.5)
    text(tx, t + 39, 'Place Of Supply', reg, 7.5)
    text(tx + 100, t + 39, ': ' + data['place'], reg, 7.5)
    vline(mid_a, t, t + row_h)
    t += row_h
    hline(t)
    party_h = max(96, 24 + 11 * len(data['party']))
    half = LEFT + (RIGHT - LEFT) / 2
    text(LEFT + 6, t + 12, 'Details of Receiver (About Vendor):', bold, 7.5)
    text(half + 6, t + 12, 'Details of Consignee(Ship To):', bold, 7.5)
    hline(t + 17)
    for i, line in enumerate(data['party']):
        text(LEFT + 6, t + 30 + i * 11, line.upper(), reg, 7.5)
        text(half + 6, t + 30 + i * 11, line.upper(), reg, 7.5)
    vline(half, t, t + party_h)
    t += party_h
    hline(t)
    widths = (20, 130, 52, 28, 28, 50, 60, 18, 48, 18, 48, 55)
    xs = [LEFT]
    for w in widths:
        xs.append(xs[-1] + w)
    head_h = 30
    c.setFillColor(GREY)
    c.rect(LEFT, Y(t + head_h), RIGHT - LEFT, head_h, stroke=0, fill=1)
    c.setStrokeColor(colors.black)
    for i, label in enumerate(('Sr', 'Description', 'HSN\nCode', 'Qty', 'UOM', 'Rate', 'Taxable\nValue')):
        parts = label.split('\n')
        base = t + head_h / 2 + 3 - (len(parts) - 1) * 4.5
        for k, part in enumerate(parts):
            text((xs[i] + xs[i + 1]) / 2, base + k * 9, part, bold, 7, 'c')
    text((xs[11] + xs[12]) / 2, t + head_h / 2 + 3, 'Total', bold, 7, 'c')
    for gi, label in ((7, 'CGST'), (9, 'SGST')):
        text((xs[gi] + xs[gi + 2]) / 2, t + 10, label, bold, 7, 'c')
        hline(t + 14, xs[gi], xs[gi + 2])
        text((xs[gi] + xs[gi + 1]) / 2, t + 25, '%', bold, 7, 'c')
        text((xs[gi + 1] + xs[gi + 2]) / 2, t + 25, 'Amt', bold, 7, 'c')
    body_top = t
    t += head_h
    hline(t)
    count = len(data['lines'])
    for index, line in enumerate(data['lines']):
        parts = simpleSplit(line['desc'], reg, 7.5, widths[1] - 8) or ['']
        height = max(16, 5 + 10 * len(parts))
        text((xs[0] + xs[1]) / 2, t + 11, index + 1, reg, 7.5, 'c')
        for k, part in enumerate(parts):
            text(xs[1] + 4, t + 11 + k * 10, part, reg, 7.5)
        text((xs[2] + xs[3]) / 2, t + 11, line['hsn'] or '-', reg, 7.5, 'c')
        text((xs[3] + xs[4]) / 2, t + 11, '%.1f' % line['qty'], reg, 7.5, 'c')
        text((xs[4] + xs[5]) / 2, t + 11, line['uom'], reg, 7.5, 'c')
        text(xs[6] - 4, t + 11, '%.2f' % line['rate'], reg, 7.5, 'r')
        text(xs[7] - 4, t + 11, '%.2f' % line['taxable'], reg, 7.5, 'r')
        text((xs[7] + xs[8]) / 2, t + 11, '%g' % (data['tax_rate'] / 2), reg, 7.5, 'c')
        text(xs[9] - 4, t + 11, '%.2f' % line['cgst'], reg, 7.5, 'r')
        text((xs[9] + xs[10]) / 2, t + 11, '%g' % (data['tax_rate'] / 2), reg, 7.5, 'c')
        text(xs[11] - 4, t + 11, '%.2f' % line['sgst'], reg, 7.5, 'r')
        text(xs[12] - 4, t + 11, '%.2f' % line['total'], reg, 7.5, 'r')
        t += height
    hline(t)
    text(LEFT + 6, t + 11, 'E&OE', bold, 7.5)
    text((xs[3] + xs[4]) / 2, t + 11, '%.1f' % data['qty'], bold, 7.5, 'c')
    text(xs[7] - 4, t + 11, '%.2f' % data['taxable'], bold, 7.5, 'r')
    text(xs[9] - 4, t + 11, '%.2f' % data['cgst'], bold, 7.5, 'r')
    text(xs[11] - 4, t + 11, '%.2f' % data['sgst'], bold, 7.5, 'r')
    text(xs[12] - 4, t + 11, '%.2f' % data['grand'], bold, 7.5, 'r')
    t += 16
    for x in xs:
        if x in (LEFT, RIGHT):
            continue
        if x in (xs[1], xs[2]):
            vline(x, body_top, t - 16)
        elif x in (xs[8], xs[10]):
            vline(x, body_top + 14, t)
        else:
            vline(x, body_top, t)
    hline(t)
    text(LEFT + 6, t + 11, 'Invoice Amount (in Words):', reg, 7.5)
    text(xs[11] - 4, t + 11, 'Round Off', reg, 7.5, 'r')
    text(RIGHT - 4, t + 11, '%.2f' % data['round_off'], bold, 7.5, 'r')
    vline(xs[5], t, t + 34)
    t += 17
    hline(t)
    text(LEFT + 6, t + 12, 'INR %s only.' % words(int(data['rounded'])), bold, 7.5)
    text(xs[11] - 4, t + 12, 'Grand Total', bold, 7.5, 'r')
    text(RIGHT - 4, t + 12, '%s %s' % (sym, indian(data['grand'])), bold, 8, 'r')
    t += 18
    hline(t)
    text(LEFT + 6, t + 11, 'Declaration:', bold, 7)
    text(LEFT + 6 + stringwidth('Declaration: ', bold, 7), t + 11, 'Certified that the Particulars given above are true and correct.', reg, 7)
    t += 17
    hline(t)
    foot_h = 96
    text(LEFT + 14, t + 14, 'BANK DETAILS:', bold, 7)
    for i, line in enumerate(cfg['bank']):
        text(LEFT + 14, t + 28 + i * 10.5, line, reg, 7)
    vline(LEFT + 245, t, t + foot_h)
    vline(LEFT + 375, t, t + foot_h)
    text((LEFT + 375 + RIGHT) / 2, t + 12, cfg['name'], reg, 6.5, 'c')
    text((LEFT + 375 + RIGHT) / 2, t + foot_h - 9, 'Authorised Signatory', reg, 7, 'c')
    t += foot_h
    c.setStrokeColor(colors.black)
    c.rect(LEFT, Y(t), RIGHT - LEFT, t - top, stroke=1, fill=0)
    text(PAGE_W / 2, t + 16, 'This Is A Computer Generated Document', reg, 7, 'c')
    c.showPage()
    c.save()
    return buf.getvalue()


def stringwidth(value, font, size):
    return pdfmetrics.stringWidth(value, font, size)


def invoice_data(inv):
    if inv.get('snapshot'):
        return json.loads(inv['snapshot'])
    order = db.one('SELECT * FROM orders WHERE id=%s', [inv['order_id']])
    if not order:
        raise AppError('Invoice unavailable.')
    return build_data(order, inv, inv.get('invoice_date') or inv['created_at'].date())


def _request(u):
    if u['role'] not in ('admin', 'salesman', 'freelancer'):
        raise AppError('Only the order owner or an admin can request an invoice.')
    oid = wf_id('order_id')
    owner('orders', oid, u)
    db.begin()
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [oid])
    if not order:
        raise AppError('Order unavailable.')
    if order.get('approval_status') != 'approved':
        raise AppError('Approve the order before creating an invoice.')
    if db.one('SELECT id FROM invoices WHERE order_id=%s', [oid]):
        raise AppError('An invoice already exists for this order.')
    calc = calculate(order)
    quote = db.one('SELECT grand_total FROM wf_quotations WHERE order_id=%s', [oid])
    if not calc or not quote:
        raise AppError('Quotation unavailable.')
    number = _next_number(now().date())
    amount = calc['amount'] if calc['eligible'] else 0
    db.q("INSERT INTO invoices(order_id,invoice_no,quantity,subtotal,discount,grand_total,commission_amount,created_by,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'requested')",
         [oid, number, calc['quantity'], calc['subtotal'], calc['discount'], quote['grand_total'], amount, u['id']])
    wf_log(oid, u, order['stage'], 'Invoice ' + number + ' requested by ' + str(u['name']) + '. Waiting for finance approval.')
    db.commit()
    session['back_to_order'] = oid
    return True


def _approve(u):
    if not privileged(u):
        raise AppError('Finance access required.')
    iid = to_int(val('invoice_id'))
    db.begin()
    inv = db.one('SELECT * FROM invoices WHERE id=%s FOR UPDATE', [iid])
    if not inv:
        raise AppError('Invoice unavailable.')
    if inv['status'] == 'approved':
        who = db.one('SELECT name FROM users WHERE id=%s', [inv['approved_by']]) if inv.get('approved_by') else None
        raise AppError('This invoice was already approved' + (' by ' + str(who['name']) if who else '') + '.')
    order = db.one('SELECT * FROM orders WHERE id=%s FOR UPDATE', [inv['order_id']])
    if not order:
        raise AppError('Order unavailable.')
    day = now().date()
    data = build_data(order, inv, day)
    requester = db.one('SELECT id,name,role FROM users WHERE id=%s', [order['salesman_id']])
    erp_name = push_sales_invoice(order, data, requester)
    calc = calculate(order)
    if calc and calc['eligible']:
        attach_invoice(order, calc, inv['id'])
    db.q("UPDATE invoices SET status='approved',approved_by=%s,approved_at=NOW(),invoice_date=%s,erp_sales_invoice=%s,snapshot=%s,grand_total=%s WHERE id=%s",
         [u['id'], str(day), erp_name, json.dumps(data, default=str), data['grand'], inv['id']])
    wf_log(order['id'], u, order['stage'], 'Invoice ' + inv['invoice_no'] + ' approved by ' + str(u['name']) + '. ERPNext sales invoice ' + str(erp_name) + '.')
    db.commit()
    return True


def invoice_action(action, u):
    if action == 'invoice_request':
        return _request(u)
    if action == 'invoice_approve':
        return _approve(u)
    return False


_prune = {'at': 0.0}


def prune_deleted_invoices():
    import time
    if time.time() - _prune['at'] < 60:
        return
    _prune['at'] = time.time()
    rows = db.rows("SELECT id,erp_sales_invoice FROM invoices WHERE erp_sales_invoice IS NOT NULL AND erp_sales_invoice<>'' ORDER BY id DESC LIMIT 500")
    if not rows:
        return
    found = existing_invoice_names([r['erp_sales_invoice'] for r in rows])
    if found is None:
        return
    gone = [int(r['id']) for r in rows if r['erp_sales_invoice'] not in found]
    if not gone:
        return
    marks = ','.join(['%s'] * len(gone))
    db.begin()
    db.q('UPDATE commissions SET invoice_id=NULL WHERE invoice_id IN (' + marks + ')', gone)
    db.q('DELETE FROM invoices WHERE id IN (' + marks + ')', gone)
    db.commit()


def ctx_sales_invoices(u, all_access):
    try:
        prune_deleted_invoices()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    args = request.args
    where = ['1=1'] if privileged(u) else ['(o.salesman_id=%d OR i.created_by=%d)' % (int(u['id']), int(u['id']))]
    params = []
    date_from = date_to = ''
    try:
        date_from = wf_date(args['from']) if args.get('from') else ''
    except AppError:
        date_from = ''
    try:
        date_to = wf_date(args['to']) if args.get('to') else ''
    except AppError:
        date_to = ''
    if date_from:
        where.append('i.created_at>=%s')
        params.append(date_from)
    if date_to:
        where.append('i.created_at<%s')
        params.append(add_days(date_to, 1))
    search = args.get('search', '').strip()[:100]
    if search:
        where.append('(o.customer LIKE %s OR o.phone LIKE %s OR i.invoice_no LIKE %s OR CAST(o.id AS CHAR) LIKE %s OR i.erp_sales_invoice LIKE %s OR cu.name LIKE %s OR su.name LIKE %s)')
        params.extend(['%' + search + '%'] * 7)
    party = args.get('party', '').strip()[:100]
    if party:
        where.append('o.customer LIKE %s')
        params.append('%' + party + '%')
    role = args.get('role', '').strip()[:30] if privileged(u) else ''
    if role:
        where.append('su.role=%s')
        params.append(role)
    f_status = []
    for value in args.getlist('status'):
        if value in STATUS_LABEL and value not in f_status:
            f_status.append(value)
    if f_status:
        where.append('i.status IN (%s)' % ','.join(['%s'] * len(f_status)))
        params.extend(f_status)
    clause = ' AND '.join(where)
    base = ('FROM invoices i JOIN orders o ON o.id=i.order_id LEFT JOIN users su ON su.id=o.salesman_id LEFT JOIN users cu ON cu.id=i.created_by '
            'LEFT JOIN users au ON au.id=i.approved_by WHERE ')
    agg = db.one('SELECT COUNT(*) n,COALESCE(SUM(i.grand_total),0) g,COALESCE(SUM(i.quantity),0) q ' + base + clause, params)
    count = int(agg['n'])
    limit = args.get('limit', '100')
    if limit not in ('100', '250', '500', '1000', 'All'):
        limit = '100'
    size = count if limit == 'All' else int(limit)
    pages = max(1, -(-count // size)) if size else 1
    try:
        page_no = int(args.get('p', 1))
    except ValueError:
        page_no = 1
    page_no = min(max(1, page_no), pages)
    offset = (page_no - 1) * size if limit != 'All' else 0
    tail = '' if limit == 'All' else ' LIMIT %d OFFSET %d' % (size, offset)
    rows = db.rows(
        'SELECT i.*,o.customer,o.phone,su.name salesman,su.role salesman_role,cu.name creator,au.name approver_name ' + base + clause + ' ORDER BY i.id DESC' + tail, params)
    erp = invoice_details([r['erp_sales_invoice'] for r in rows])
    for row in rows:
        row['erp'] = erp.get(row['erp_sales_invoice']) or {}
        row['label'] = STATUS_LABEL.get(row['status'], row['status'])
        row['shown_date'] = row['invoice_date'] or row['created_at']
    scope = '1=1' if privileged(u) else '(o.salesman_id=%d OR i.created_by=%d)' % (int(u['id']), int(u['id']))
    parties = [r['customer'] for r in db.rows(
        'SELECT DISTINCT o.customer FROM invoices i JOIN orders o ON o.id=i.order_id WHERE ' + scope + " AND o.customer IS NOT NULL AND o.customer<>'' ORDER BY o.customer LIMIT 1000")]
    pending = int(db.one("SELECT COUNT(*) n FROM invoices i JOIN orders o ON o.id=i.order_id WHERE " + scope + " AND i.status='requested'")['n'])
    keep = {k: v for k, v in (('from', date_from), ('to', date_to), ('status', f_status), ('search', search), ('role', role), ('party', party), ('limit', limit)) if v not in ('', None, [])}
    return {'si_rows': rows, 'si_amount': float(agg['g']), 'si_qty': float(agg['q']), 'si_parties': parties, 'si_pending': pending,
            'si_status_options': list(STATUS_LABEL.items()), 'sif_status': f_status, 'sif_search': search, 'sif_party': party, 'sif_role': role,
            'sif_from': date_from, 'sif_to': date_to, 'sif_limit': limit, 'si_count': count, 'si_page': page_no, 'si_pages': pages, 'si_offset': offset,
            'si_query': urlencode(keep, doseq=True), 'si_role_base': urlencode({k: v for k, v in keep.items() if k != 'role'}, doseq=True)}


def _fmt_date(value):
    text = str(value or '')[:10]
    try:
        return datetime.strptime(text, '%Y-%m-%d').strftime('%d-%m-%Y')
    except ValueError:
        return text


def _fmt_time(value):
    text = str(value or '')[:8]
    try:
        return datetime.strptime(text, '%H:%M:%S').strftime('%I:%M %p')
    except ValueError:
        return text


def ctx_sales_invoice(u, all_access):
    iid = to_int(request.args.get('id', 0))
    sql = 'SELECT i.id,i.status,i.invoice_no,i.erp_sales_invoice,o.customer FROM invoices i JOIN orders o ON o.id=i.order_id WHERE i.id=%s'
    params = [iid]
    if not privileged(u):
        sql += ' AND (o.salesman_id=%s OR i.created_by=%s)'
        params.extend([int(u['id']), int(u['id'])])
    row = db.one(sql, params)
    if not row:
        return {'sid_row': None, 'sid': None, 'sid_error': 'Invoice unavailable.'}
    if not row['erp_sales_invoice']:
        return {'sid_row': row, 'sid': None, 'sid_error': 'This invoice has not been posted to ERPNext yet.'}
    try:
        doc = invoice_document(row['erp_sales_invoice'])
    except AppError as error:
        return {'sid_row': row, 'sid': None, 'sid_error': str(error)}
    if not doc:
        return {'sid_row': row, 'sid': None, 'sid_error': 'Invoice not found in ERPNext.'}
    doc['posting_date_fmt'] = _fmt_date(doc.get('posting_date'))
    doc['posting_time_fmt'] = _fmt_time(doc.get('posting_time'))
    doc['due_date_fmt'] = _fmt_date(doc.get('due_date'))
    doc['creation_fmt'] = (_fmt_date(doc.get('creation')) + ' ' + _fmt_time(str(doc.get('creation') or '')[11:19])).strip()
    return {'sid_row': row, 'sid': doc, 'sid_error': ''}


def invoice_file():
    u = user()
    if not u:
        return Response('Sign in required.', 401)
    try:
        inv = db.one('SELECT * FROM invoices WHERE id=%s', [to_int(request.args.get('id', 0))])
        if not inv or inv['status'] != 'approved':
            raise AppError('Invoice unavailable.')
        order = db.one('SELECT salesman_id FROM orders WHERE id=%s', [inv['order_id']])
        if not order or (not privileged(u) and int(order['salesman_id']) != int(u['id']) and int(inv['created_by']) != int(u['id'])):
            raise AppError('Invoice unavailable.')
        pdf = build_pdf(invoice_data(inv))
        response = send_file(io.BytesIO(pdf), mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'inline; filename="%s.pdf"' % re.sub(r'[^A-Za-z0-9_-]+', '-', inv['invoice_no'])
        return response
    except Exception:
        return Response('Invoice unavailable.', 404)

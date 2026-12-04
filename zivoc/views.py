import csv
import hmac
import io
import json
import re
import secrets
from urllib.parse import urlencode

from flask import Response, abort, current_app, jsonify, render_template, request, send_file, session

from . import actions, catalog as erp, config, db, schema
from .core import (AppError, Redirect, add_days, add_months, fnum, hash_equals, hash_password, is_numeric, money, now, php_date, php_round, post,
                   random_hex, today, to_dt, verify_password)
from .deletion import log_listing
from .doorhandles import dh_brands
from .drawing import wf_drawing_svg
from .helpers import finance_access, STAGES, order_label, order_no, cm_text, cm_unit, dim_unit, csrf_token, next_stage, owner, privileged, redirect, reset_user_cache, to_int, user
from .hr import hr_advance_total, hr_attendance, hr_employee, hr_month, hr_workdays
from .leads import lead_form_values, lead_listing, party_people, phone_owner
from .avatars import refresh as avatar_refresh
from .stocks import context as stock_context
from .team import ROLE_CHOICES, employee_options, sync_team
from .commission import settle_order, default_scheme, page_context as commission_page_context, team_schemes

from .quotations import qt_edit_data, qt_failed_form, qt_listing, qt_quote_rows
from .delivery import ctx_delivery, delivery_dialog_ctx
from .vehicles import ctx_vehicles
from .receipts import ctx_order_receipts, receipt_dialog_ctx, receipt_file
from .invoices import ctx_sales_invoice, ctx_sales_invoices, invoice_file
from .erpsales import ctx_sales_orders, sync_orders
from .payables import ctx_payables_commission
from .salary import ctx_payables_salary, salary_pdf
from .permissions import ctx_permissions, eligible, sidebar
from .workflow import (WF_MEASURES, wf_can_edit, wf_date, wf_items, wf_label, wf_latest_drawing, wf_measurements, wf_quote_number, wf_quote_status,
                       wf_ready, wf_survey)

ALLOWED_PAGES = ('home', 'leads', 'lead', 'customers', 'lead_create', 'orders', 'order', 'products', 'profile', 'team', 'attendance', 'commissions', 'reminders', 'checkout',
                 'calendar', 'salary', 'quotations', 'quotation_create', 'quote_templates', 'survey', 'survey_all', 'order_forms', 'door_handles', 'commission_schemes', 'payables_salary', 'payables_commission', 'deletion_logs', 'stocks', 'leaderboard', 'delivery', 'vehicles', 'order_receipts', 'sales_orders', 'sales_invoices', 'sales_invoice', 'permission_manager', 'tasks', 'task_create', 'task')
NAV = (('home', 'Overview'), ('leads', 'Leads'), ('orders', 'My Orders'), ('quotations', 'Quotation'),
       ('delivery', 'Delivery'), ('vehicles', 'Vehicle management'), ('products', 'Products'), ('reminders', 'Follow-ups'), ('attendance', 'Attendance'), ('salary', 'Salary & advances'), ('commissions', 'Wallet'))
FREELANCER_HIDDEN = ('attendance', 'calendar')
HR_PAGES = ('team', 'commission_schemes', 'payables_salary', 'payables_commission', 'profile')
HR_BOTTOM_NAV = (('team', 'Team'), ('commission_schemes', 'Commission'), ('payables_salary', 'Salary'), ('profile', 'Profile'))
BOTTOM_NAV = (('home', 'Home'), ('leads', 'Leads'), ('quotation_create', 'Quotation'), ('orders', 'My Orders'), ('commissions', 'Wallet'))


def scope(all_access, u, column='salesman_id'):
    return '1=1' if all_access else '%s=%d' % (column, int(u['id']))


def positive_value(value):
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def has_commission(oid):
    return bool(db.one('SELECT id FROM commissions WHERE order_id=%s AND invoice_id IS NOT NULL', [oid]))


def wf_attachments(oid, kind):
    return db.rows('SELECT * FROM wf_attachments WHERE order_id=%s AND kind=%s ORDER BY id DESC', [oid, kind])


def wf_drawing_options(oid):
    return db.rows('SELECT id,measurement_id,revision FROM wf_drawings WHERE order_id=%s ORDER BY id DESC', [oid])


def json_obj(text):
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    return data if isinstance(data, dict) else {}



def ctx_home(u, all_access, reminders):
    first = php_date('Y-m-01')
    nxt = add_months(first, 1).strftime('%Y-%m-%d')
    where = scope(all_access, u)
    order_scope = '1=1' if all_access else 'o.salesman_id=%d' % int(u['id'])
    exists = ("EXISTS(SELECT 1 FROM order_history h WHERE h.order_id=o.id AND h.stage IN ('verified','production') AND h.created_at>=%s AND h.created_at<%s)")
    approved = float(db.one('SELECT COALESCE(SUM(o.total),0) n FROM orders o JOIN commissions c ON c.order_id=o.id AND c.status=\'approved\' WHERE ' + order_scope + ' AND ' + exists,
                            [first, nxt])['n'])
    earned = float(db.one('SELECT COALESCE(SUM(c.amount),0) n FROM commissions c JOIN orders o ON o.id=c.order_id WHERE c.status=\'approved\' AND ' +
                          ('1=1' if all_access else 'c.salesman_id=%d' % int(u['id'])) + ' AND ' + exists, [first, nxt])['n'])
    if all_access:
        target = float(db.one("SELECT COALESCE(SUM(monthly_target),0) n FROM users WHERE role IN ('salesman','freelancer','fabricator') AND active=1")['n'])
    else:
        target = float(u['monthly_target'])
    pct = int(min(100, php_round(approved / target * 100))) if target > 0 else 0
    punch = db.one('SELECT * FROM attendance WHERE user_id=%s AND day=%s', [u['id'], today()])
    lead_scope = where
    quote_scope = '1=1' if all_access else 'o.salesman_id=%d' % int(u['id'])
    try:
        ov_from = wf_date(request.args['ov_from']) if request.args.get('ov_from') else first
    except AppError:
        ov_from = first
    try:
        ov_to = wf_date(request.args['ov_to']) if request.args.get('ov_to') else today()
    except AppError:
        ov_to = today()
    if ov_from > ov_to:
        ov_from, ov_to = ov_to, ov_from
    ov_end = add_days(ov_to, 1)
    span = [ov_from, ov_end]
    lead_count = int(db.one('SELECT COUNT(*) n FROM leads WHERE ' + lead_scope + ' AND created_at>=%s AND created_at<%s', span)['n'])
    quote_count = int(db.one('SELECT COUNT(*) n FROM wf_quotations q JOIN orders o ON o.id=q.order_id WHERE ' + quote_scope +
                             ' AND q.quote_date>=%s AND q.quote_date<%s', span)['n'])
    order_received = int(db.one('SELECT COUNT(*) n FROM orders WHERE ' + lead_scope + ' AND created_at>=%s AND created_at<%s', span)['n'])
    order_done = int(db.one(
        "SELECT COUNT(*) n FROM (SELECT o.id,MIN(h.created_at) done FROM orders o JOIN order_history h ON h.order_id=o.id AND h.stage='production' "
        "WHERE " + quote_scope + " AND o.stage='production' GROUP BY o.id) t WHERE t.done>=%s AND t.done<%s", span)['n'])
    ov_label = php_date('d M Y', ov_from) + ' – ' + php_date('d M Y', ov_to)
    overview = [
        {'tone': 'leads', 'icon': 'leads', 'value': lead_count, 'label': 'Leads', 'href': '?page=leads', 'sub': ''},
        {'tone': 'quote', 'icon': 'file', 'value': quote_count, 'label': 'Quotation', 'href': '?page=quotations', 'sub': ''},
        {'tone': 'sales', 'icon': 'chart', 'value': order_done, 'label': 'Sales', 'href': '?page=orders&stage=production', 'sub': ''},
        {'tone': 'orders', 'icon': 'cart', 'value': order_received, 'label': 'Orders', 'href': '?page=orders', 'sub': '%d completed' % order_done},
    ]
    schedule_day = request.args.get('schedule_day', today())
    try:
        schedule_day = wf_date(schedule_day)
    except AppError:
        schedule_day = today()
    schedule_end = add_days(schedule_day, 1)
    schedules = db.rows(
        'SELECT r.*,o.customer,l.name lead_name,q.id quotation_id FROM reminders r LEFT JOIN orders o ON o.id=r.order_id '
        'LEFT JOIN leads l ON l.id=r.lead_id LEFT JOIN wf_quotations q ON q.order_id=o.id WHERE ' +
        ('1=1' if all_access else 'r.salesman_id=%d' % int(u['id'])) + ' AND r.due_at>=%s AND r.due_at<%s ORDER BY r.due_at', [schedule_day, schedule_end])
    return {
        'approved': approved, 'earned': earned, 'target': target, 'pct': pct, 'punch': punch, 'overview': overview, 'ov_from': ov_from, 'ov_to': ov_to, 'ov_label': ov_label, 'ov_custom': bool(request.args.get('ov_from') or request.args.get('ov_to')),
        'schedule_day': schedule_day, 'schedules': schedules,
        'new_leads': db.one("SELECT COUNT(*) n FROM leads WHERE " + where + " AND status='new'")['n'],
        'in_review': db.one("SELECT COUNT(*) n FROM orders WHERE " + where + " AND stage='finance'")['n'],
        'order_count': db.one('SELECT COUNT(*) n FROM orders WHERE ' + where)['n'],
    }


def ctx_leads(u, all_access):
    return lead_listing(request.args, u)


def ctx_lead(u, all_access):
    from .leadcrm import lead_context
    return lead_context(u)


def ctx_customers(u, all_access):
    from .customers import customer_context
    return customer_context(request.args, None if all_access else int(u['id']))


def ctx_lead_create(u, all_access):
    lead = None
    if request.args.get('id'):
        lead = owner('leads', to_int(request.args.get('id')), u)
    old = qt_failed_form('lead_update' if lead else 'lead')
    if not old and lead:
        old = lead_form_values(lead)
    return {'lead': lead, 'old': old, 'today': today(), 'people': party_people(u)}


def ctx_orders(u, all_access):
    sync_orders()
    lead_id = None
    if request.args.get('lead_id'):
        try:
            lead_id = int(owner('leads', to_int(request.args.get('lead_id')), u)['id'])
        except AppError:
            lead_id = None
    args = request.args
    admin = u['role'] == 'admin'
    tab = ('my' if args.get('tab') == 'my' else 'team') if admin else ''
    if tab == 'my':
        where = ['o.salesman_id=%d' % int(u['id'])]
    elif tab == 'team':
        where = ['o.salesman_id<>%d' % int(u['id'])]
    else:
        where = ['1=1' if all_access else 'o.salesman_id=%d' % int(u['id'])]
    scope_clause = where[0]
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
        where.append('o.created_at>=%s')
        params.append(date_from)
    if date_to:
        where.append('o.created_at<%s')
        params.append(add_days(date_to, 1))
    op_filters = {'awaiting_approval': 'Awaiting for approval', 'approved': 'Approved'}
    op_filters.update(STAGES)
    stage = []
    for value in args.getlist('stage'):
        if value in op_filters and value not in stage:
            stage.append(value)
    if stage:
        conds = []
        plain = []
        for value in stage:
            if value == 'awaiting_approval':
                conds.append("o.approval_status IN ('awaiting','erp_pending')")
            elif value == 'approved':
                conds.append("(o.approval_status='approved' AND o.stage='order')")
            elif value == 'order':
                conds.append("(o.stage='order' AND o.approval_status IS NULL)")
            else:
                plain.append(value)
        if plain:
            conds.append('o.stage IN (%s)' % ','.join(['%s'] * len(plain)))
            params.extend(plain)
        where.append('(' + ' OR '.join(conds) + ')')
    search = args.get('search', '').strip()[:100]
    if search:
        where.append('(o.customer LIKE %s OR o.phone LIKE %s OR CAST(o.id AS CHAR) LIKE %s OR u.name LIKE %s OR o.erp_sales_order LIKE %s)')
        like = '%' + search + '%'
        params.extend([like] * 5)
    party = args.get('party', '').strip()[:100]
    if party:
        where.append('o.customer LIKE %s')
        params.append('%' + party + '%')
    role = args.get('role', '').strip()[:30] if all_access else ''
    if role:
        where.append('u.role=%s')
        params.append(role)
    where.append('o.id NOT IN (SELECT order_id FROM wf_quotations WHERE converted_at IS NULL)')
    clause = ' AND '.join(where)
    base = 'FROM orders o JOIN users u ON u.id=o.salesman_id LEFT JOIN wf_quotations q ON q.order_id=o.id WHERE ' + clause
    count_row = db.one('SELECT COUNT(*) n,COALESCE(SUM(o.total),0) amount ' + base, params)
    qty_row = db.one('SELECT COALESCE(SUM(i.quantity),0) qty FROM order_items i WHERE i.order_id IN (SELECT o.id ' + base + ')', params)
    limit = to_int(args.get('limit', 50), 50)
    if limit not in (25, 50, 100, 250, 500):
        limit = 50
    count = int(count_row['n'])
    pages = max(1, -(-count // limit))
    page_no = min(max(1, to_int(args.get('p', 1), 1)), pages)
    offset = (page_no - 1) * limit
    orders = db.rows(
        'SELECT o.*,u.name salesman,u.role salesman_role,q.id quotation_id,q.subtotal q_subtotal,q.discount q_discount,q.grand_total q_grand,'
        '(SELECT COALESCE(SUM(quantity),0) FROM order_items WHERE order_id=o.id) qty,'
        '(SELECT note FROM order_history WHERE order_id=o.id ORDER BY id DESC LIMIT 1) remark,'
        '(SELECT MAX(created_at) FROM order_history WHERE order_id=o.id) updated_at ' + base +
        ' ORDER BY o.id DESC LIMIT %d OFFSET %d' % (limit, offset), params)
    roles = [r['role'] for r in db.rows('SELECT DISTINCT cu.role FROM orders o JOIN users cu ON cu.id=o.salesman_id ORDER BY cu.role')] if all_access else []
    parties = [r['customer'] for r in db.rows("SELECT DISTINCT o.customer FROM orders o WHERE " + scope_clause + (" AND o.salesman_id IN (SELECT id FROM users WHERE role=%s)" if role else "") + " AND o.customer IS NOT NULL AND o.customer<>'' AND o.id NOT IN (SELECT order_id FROM wf_quotations WHERE converted_at IS NULL) ORDER BY o.customer LIMIT 1000", [role] if role else [])]
    assignees = db.rows("SELECT id,name,role FROM users WHERE active=1 AND role IN ('salesman','freelancer','fabricator','admin') ORDER BY name") if admin else []
    keys = list(STAGES.keys())
    from .erporders import FRANCHISE_GROUP, customer_groups
    groups = customer_groups([r['customer'] for r in orders])
    for row in orders:
        row['franchise'] = (groups.get(row['customer']) or '').strip().lower() == FRANCHISE_GROUP

        index = keys.index(row['stage']) if row['stage'] in keys else 0
        row['progress'] = int(round((index + 1) * 100 / len(keys)))
        row['verified'] = row['stage'] in ('verified', 'production')
        if row.get('approval_status') in ('awaiting', 'erp_pending'):
            row['operation'] = 'Awaiting for approval'
        elif row.get('approval_status') == 'approved' and row['stage'] == 'order':
            row['operation'] = 'Approved'
        else:
            row['operation'] = STAGES.get(row['stage'], row['stage'])
    keep = {key: value for key, value in (('from', date_from), ('to', date_to), ('stage', stage), ('search', search), ('limit', limit), ('tab', tab), ('role', role), ('party', party)) if value not in ('', None)}
    return {
        'request_lead': lead_id, 'orders': orders, 'o_assignees': assignees, 'f_from': date_from, 'f_to': date_to, 'f_stage': stage, 'f_search': search, 'f_role': role, 'role_base': urlencode({k: v for k, v in keep.items() if k != 'role'}, doseq=True), 'roles': roles, 'f_party': party, 'parties': parties, 'f_limit': limit, 'o_tab': tab,
        'o_count': count, 'o_amount': float(count_row['amount']), 'o_qty': float(qty_row['qty']), 'o_page': page_no, 'o_pages': pages,
        'o_offset': offset, 'o_query': urlencode(keep, doseq=True), 'o_range': bool(date_from or date_to), 'op_filters': op_filters,
    }




LB_TABS = (('employee', 'Employee'), ('freelancer', 'Freelancer'), ('products', 'Top-Selling Products'), ('customers', 'Top Customers'))


def ctx_leaderboard(u):
    tab = request.args.get('tab', 'employee')
    if tab not in dict(LB_TABS):
        tab = 'employee'
    date_from = date_to = ''
    try:
        date_from = wf_date(request.args['from']) if request.args.get('from') else ''
    except AppError:
        date_from = ''
    try:
        date_to = wf_date(request.args['to']) if request.args.get('to') else ''
    except AppError:
        date_to = ''
    where = ['q.converted_at IS NOT NULL']
    params = []
    if date_from:
        where.append('q.converted_at>=%s')
        params.append(date_from)
    if date_to:
        where.append('q.converted_at<%s')
        params.append(add_days(date_to, 1))
    cond = ' AND '.join(where)
    rows = []
    if tab in ('employee', 'freelancer'):
        role_sql = "x.role='freelancer'" if tab == 'freelancer' else "x.role<>'freelancer'"
        data = db.rows(
            'SELECT x.id,x.name,x.role,x.avatar,COUNT(*) orders,COALESCE(SUM(q.subtotal),0) subtotal FROM wf_quotations q '
            'JOIN orders o ON o.id=q.order_id JOIN users x ON x.id=o.salesman_id WHERE ' + cond + ' AND ' + role_sql +
            ' GROUP BY x.id,x.name,x.role,x.avatar ORDER BY subtotal DESC,orders DESC,x.name', params)
        ids = [int(r['id']) for r in data]
        totals = {}
        earned = {}
        if ids:
            marks = ','.join(['%s'] * len(ids))
            for t in db.rows('SELECT o.salesman_id sid,COUNT(*) n FROM orders o WHERE o.salesman_id IN (' + marks + ') AND o.id NOT IN (SELECT order_id FROM wf_quotations WHERE converted_at IS NULL) GROUP BY o.salesman_id', ids):
                totals[int(t['sid'])] = int(t['n'])
            for t in db.rows("SELECT salesman_id sid,COALESCE(SUM(amount),0) s FROM commissions WHERE status='approved' AND salesman_id IN (" + marks + ') GROUP BY salesman_id', ids):
                earned[int(t['sid'])] = float(t['s'])
        for r in data:
            rows.append({'id': r['id'], 'name': r['name'], 'photo': bool(r['avatar']), 'sub': '%s \u00b7 %d order%s' % (str(r['role']).capitalize(), int(r['orders']), '' if int(r['orders']) == 1 else 's'),
                         'amount': float(r['subtotal']), 'orders': int(r['orders']), 'detail': True, 'role': str(r['role']).capitalize(),
                         'total_orders': totals.get(int(r['id']), 0), 'commission': earned.get(int(r['id']), 0.0)})
    elif tab == 'products':
        data = db.rows(
            'SELECT p.id,p.name,MAX(sp.image) image,COALESCE(SUM(qi.quantity),0) qty,COALESCE(SUM(qi.line_total),0) subtotal FROM wf_quotations q '
            'JOIN wf_quotation_items qi ON qi.quotation_id=q.id JOIN order_items oi ON oi.id=qi.order_item_id JOIN products p ON p.id=oi.product_id '
            'LEFT JOIN erp_products ep ON ep.product_id=p.id LEFT JOIN stock_products sp ON sp.erp_name=ep.item_code '
            'WHERE ' + cond + ' GROUP BY p.id,p.name ORDER BY qty DESC,subtotal DESC,p.name', params)
        for r in data:
            image = erp.product_image_url(r['image'])
            rows.append({'id': r['id'], 'name': r['name'], 'photo': False, 'image': image, 'sub': '%d unit%s sold' % (int(r['qty']), '' if int(r['qty']) == 1 else 's'),
                         'amount': float(r['subtotal']), 'orders': int(r['qty'])})
    else:
        data = db.rows(
            'SELECT o.customer name,COUNT(*) orders,COALESCE(SUM(q.subtotal),0) subtotal FROM wf_quotations q JOIN orders o ON o.id=q.order_id '
            'WHERE ' + cond + ' GROUP BY o.customer ORDER BY subtotal DESC,orders DESC,o.customer', params)
        for index, r in enumerate(data):
            rows.append({'id': index + 1, 'name': r['name'], 'photo': False, 'sub': '%d order%s' % (int(r['orders']), '' if int(r['orders']) == 1 else 's'),
                         'amount': float(r['subtotal']), 'orders': int(r['orders'])})
    for index, row in enumerate(rows):
        row['rank'] = index + 1
    return {'lb_rows': rows, 'lb_tab': tab, 'lb_tabs': LB_TABS, 'lb_total': sum(r['amount'] for r in rows), 'lb_orders': sum(r['orders'] for r in rows),
            'f_from': date_from, 'f_to': date_to}


def ctx_order(u, all_access):
    try:
        o = owner('orders', to_int(request.args.get('id', 0)), u)
    except AppError:
        return {'o': None}
    oid = int(o['id'])
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [oid])
    return {
        'o': o, 'quote': quote, 'q_details': json_obj(quote.get('customer_details')) if quote else {},
        'quote_history': db.rows('SELECT revision,created_at FROM wf_quotation_revisions WHERE quotation_id=%s ORDER BY revision DESC', [quote['id']]) if quote else [],
        'quote_status': wf_quote_status(quote) if quote else None,
    }


def ctx_workflow(u, o, wf):
    oid = int(o['id'])
    wf_edit = wf_can_edit(u) and o['stage'] != 'production' and not has_commission(oid)
    items = wf_items(oid)
    measurements = wf_measurements(oid)
    quote = db.one('SELECT * FROM wf_quotations WHERE order_id=%s', [oid])
    approved = 0
    views = []
    for m in measurements:
        latest = wf_latest_drawing(int(m['id']))
        if latest and latest['status'] == 'approved' and int(latest['survey_revision']) == int(wf['revision']):
            approved += 1
        payload = json_obj(latest['payload']) if latest else {}
        svg = ''
        if latest:
            try:
                svg = wf_drawing_svg(payload)
            except Exception:
                svg = ''
        views.append({
            'm': m, 'drawing': latest, 'payload': payload, 'svg': svg,
            'versions': db.rows('SELECT id,revision,status,created_at FROM wf_drawings WHERE measurement_id=%s ORDER BY revision DESC', [m['id']]),
        })
    failed_survey = qt_failed_form('wf_survey', oid).get('measurements')
    if isinstance(failed_survey, dict):
        survey_rows = list(failed_survey.items())
    else:
        survey_rows = list(enumerate(measurements))
    if not survey_rows:
        survey_rows = [(index, {'order_item_id': item['id'], 'quantity': item['quantity']}) for index, item in enumerate(items)]
    saved_lines = {}
    if quote:
        for line in db.rows('SELECT * FROM wf_quotation_items WHERE quotation_id=%s', [quote['id']]):
            saved_lines[str(line['measurement_id']) if line['measurement_id'] else 'item_%s' % line['order_item_id']] = line
    failed_quote = qt_failed_form('wf_quote', oid)
    qform = dict(quote) if quote else {}
    if failed_quote:
        current = quote['revision'] if quote else 0
        qform.update(failed_quote)
        qform['revision'] = current
    quote_rows = []
    for row in qt_quote_rows(oid):
        key = row['quote_key']
        line = (failed_quote.get('quote_items') or {}).get(key) or saved_lines.get(key)
        ref = 'Survey pending'
        if row['id']:
            latest = wf_latest_drawing(int(row['id']))
            ref = latest['id'] if latest else 'Pending'
        quote_rows.append({'row': row, 'line': line, 'ref': ref, 'key': key})
    survey_done = len({int(m['order_item_id']) for m in measurements if m.get('direction') and m.get('inner_detail') and all(m.get(k) not in (None, '') for k in ('side_top', 'side_bottom', 'side_left', 'side_right'))})
    return {
        'edit': wf_edit, 'items': items, 'measurements': measurements, 'quote': quote, 'approved': approved, 'views': views,
        'survey_rows': survey_rows, 'survey_done': survey_done, 'survey_total': len(items), 'qform': qform, 'quote_rows': quote_rows,
        'quote_history': db.rows('SELECT revision,created_at FROM wf_quotation_revisions WHERE quotation_id=%s ORDER BY revision DESC', [quote['id']]) if quote else [],
        'quote_status': wf_quote_status(quote) if quote else None,
        'default_valid': add_days(today(), 30),
        'today': today(),
        'survey_attachments': wf_attachments(oid, 'survey'),
        'drawing_attachments': wf_attachments(oid, 'drawing'),
        'drawing_options': wf_drawing_options(oid),
    }


def ctx_survey(u, all_access):
    try:
        if u['role'] == 'finance':
            raise AppError('Sales or admin access required.')
        o = owner('orders', to_int(request.args.get('id', 0)), u)
        oid = int(o['id'])
        if not wf_survey(oid):
            raise AppError('Survey is not available for this order.')
        if o['stage'] == 'production':
            raise AppError('Released orders are locked.')
        saved = {}
        for m in wf_measurements(oid):
            saved.setdefault(int(m['order_item_id']), []).append(m)
        def side(m, key, fallback):
            if not m:
                return ''
            raw = m.get(key)
            if raw not in (None, ''):
                return str(raw)
            value = float(m[fallback] or 0)
            return ('%g' % value) if value > 0 else ''
        items = []
        for item in wf_items(oid):
            rows = saved.get(int(item['id']), [])
            qty = max(1, int(item['quantity']))
            for n in range(qty):
                m = rows[n] if n < len(rows) else None
                items.append({
                    'id': int(item['id']), 'key': '%d-%d' % (int(item['id']), n + 1), 'unit_no': n + 1, 'units': qty,
                    'name': item['name'], 'quantity': qty,
                    'top': side(m, 'side_top', 'opening_width'), 'bottom': side(m, 'side_bottom', 'opening_width'),
                    'left': side(m, 'side_left', 'opening_height'), 'right': side(m, 'side_right', 'opening_height'),
                    'inner': (m.get('inner_detail') or '') if m else '',
                    'room': ('' if (m.get('location') or '').startswith('Survey ') else (m.get('location') or '')) if m else '',
                    'hinge': m['direction'] if m else '',
                    'brand_id': int(m['handle_brand_id']) if m and m.get('handle_brand_id') else '',
                    'brand': (m.get('handle_brand') or '') if m else '',
                    'frame': (m.get('frame_mode') or 'frame') if m else 'frame', 'unit': (m.get('display_unit') or 'cm') if m else 'cm',
                })
        start = 0
        wanted = to_int(request.args.get('item', 0))
        for index, item in enumerate(items):
            if item['id'] == wanted:
                start = index
                break
        brands = [{'id': int(b['id']), 'name': b['name'], 'company': b['company'] or '', 'details': b['details'] or '', 'image': ('/brand-image?id=%d' % int(b['id'])) if b.get('image') else ''} for b in dh_brands(True)]
        return {'error': None, 'o': o, 'survey_items': items, 'survey_start': start, 'handle_brands': brands, 'survey_status': wf_survey(oid)['status']}
    except Exception as exc:
        return {'error': str(exc), 'o': None, 'survey_items': [], 'survey_start': 0, 'handle_brands': [], 'survey_status': ''}

def ctx_survey_all(u, all_access):
    try:
        if u['role'] == 'finance':
            raise AppError('Sales or admin access required.')
        o = owner('orders', to_int(request.args.get('id', 0)), u)
        oid = int(o['id'])
        saved = {}
        for m in wf_measurements(oid):
            saved.setdefault(int(m['order_item_id']), m)
        def side(m, key, fallback, unit):
            if not m:
                return ''
            raw = m.get(key)
            if raw in (None, ''):
                value = float(m[fallback] or 0)
                raw = ('%g' % value) if value > 0 else ''
            try:
                return '%g' % round(float(raw) / (25.4 if unit == 'in' else 10), 3)
            except (TypeError, ValueError):
                return str(raw)
        def valid(text):
            try:
                return 0.1 <= float(text) <= 20000
            except (TypeError, ValueError):
                return False
        rows = []
        for item in wf_items(oid):
            m = saved.get(int(item['id']))
            unit = ((m.get('display_unit') or 'cm') if m else 'cm')
            unit = 'in' if unit == 'in' else 'cm'
            row = {
                'name': item['name'], 'quantity': int(item['quantity']), 'surveyed': bool(m), 'unit': unit,
                'frame': 'noframe' if m and m.get('frame_mode') == 'noframe' else 'frame',
                'top': side(m, 'side_top', 'opening_width', unit), 'bottom': side(m, 'side_bottom', 'opening_width', unit),
                'left': side(m, 'side_left', 'opening_height', unit), 'right': side(m, 'side_right', 'opening_height', unit),
                'inner': (m.get('inner_detail') or '') if m else '',
                'room': ('' if (m.get('location') or '').startswith('Survey ') else (m.get('location') or '')) if m else '',
                'hinge': (m.get('direction') or '') if m else '',
                'brand': (m.get('handle_brand') or '') if m else '',
            }
            row['complete'] = all(valid(row[k]) for k in ('top', 'bottom', 'left', 'right')) and bool(row['inner'].strip()) and row['hinge'] in ('Left', 'Right')
            rows.append(row)
        return {'error': None, 'o': o, 'survey_rows_all': rows}
    except Exception as exc:
        return {'error': str(exc), 'o': None, 'survey_rows_all': []}



def ctx_products(u):

    out = {'catalog_error': None, 'catalog': {}}
    if u['role'] != 'finance':
        try:
            out['catalog'] = erp.catalog()
        except Exception as exc:
            out['catalog_error'] = str(exc)
    return out


def ctx_checkout(u, all_access):
    out = {'error': None}
    try:
        if u['role'] == 'finance':
            raise AppError('Sales or admin access required.')
        codes = request.args.getlist('products')
        if not codes or len(codes) > 100:
            raise AppError('Select between 1 and 100 products first.')
        catalog = erp.catalog()
        selected = {}
        for code in codes:
            if code not in catalog:
                raise AppError('A selected product is unavailable. Please select products again.')
            selected[code] = catalog[code]
        lead = None
        if request.args.get('lead_id'):
            lead = owner('leads', to_int(request.args.get('lead_id')), u)
        out.update({
            'selected': list(selected.values()), 'lead': lead, 'today': today(),
            'leads': db.rows('SELECT * FROM leads WHERE ' + ('1=1' if all_access else 'salesman_id=%d' % int(u['id'])) + ' ORDER BY name'),
        })
    except Exception as exc:
        out['error'] = str(exc)
    return out


def _fu_icon(title):
    text = str(title or '').lower()
    if text.startswith('door survey'):
        return 'survey'
    if text.startswith('call'):
        return 'leads'
    if 'quotation' in text:
        return 'quote'
    return 'phone'


def ctx_reminders(u):
    lead = None
    if request.args.get('lead_id'):
        try:
            lead = owner('leads', to_int(request.args.get('lead_id')), u)
        except AppError:
            lead = None
    scope = '1=1' if privileged(u) else 'r.salesman_id=%d' % int(u['id'])
    base = 'SELECT r.*,u.name FROM reminders r JOIN users u ON u.id=r.salesman_id WHERE '
    open_rows = db.rows(base + 'r.done=0 AND ' + scope + ' ORDER BY r.due_at LIMIT 100')
    hist_rows = db.rows(base + scope + ' ORDER BY r.due_at DESC LIMIT 200')
    ids = sorted({int(r['id']) for r in list(open_rows) + list(hist_rows)})
    events = {}
    if ids:
        for event in db.rows('SELECT * FROM reminder_events WHERE reminder_id IN (%s) ORDER BY created_at,id' % ','.join(str(i) for i in ids)):
            events.setdefault(int(event['reminder_id']), []).append(event)
    stamp = now().strftime('%Y-%m-%d %H:%M:%S')

    def status(row):
        if int(row['done'] or 0):
            return 'done'
        if str(row['due_at']) <= stamp:
            return 'overdue'
        if any(e['kind'] == 'rescheduled' for e in events.get(int(row['id']), [])):
            return 'rescheduled'
        return 'pending'

    def decorate(rows):
        out = []
        for row in rows:
            item = dict(row)
            item['status'] = status(row)
            item['icon'] = _fu_icon(row['title'])
            out.append(item)
        return out
    return {'lead': lead, 'fu_open': decorate(open_rows), 'fu_hist': decorate(hist_rows), 'fu_events': events}


COMMISSION_SELECT = ('SELECT c.*,o.customer,o.total order_total,u.name,i.invoice_no,q.id quote_id,q.quote_date FROM commissions c JOIN orders o ON o.id=c.order_id '
                     'JOIN users u ON u.id=c.salesman_id LEFT JOIN invoices i ON i.id=c.invoice_id LEFT JOIN wf_quotations q ON q.order_id=c.order_id WHERE ')


def _commission_rows(where, params, order):
    rows = db.rows(COMMISSION_SELECT + where + ' ORDER BY ' + order + ' LIMIT 300', params)
    for row in rows:
        row['voucher'] = ('ZIV-Q-' + str(row['quote_date'])[:4] + '-' + str(int(row['quote_id'])).zfill(5)) if row.get('quote_id') else ''
    return rows


def ctx_commissions(u, all_access):
    scope_sql = '1=1' if all_access else 'c.salesman_id=%d' % int(u['id'])
    for row in db.rows("SELECT c.order_id FROM commissions c WHERE c.status='pending' AND " + scope_sql):
        settle_order(int(row['order_id']))
    upcoming = _commission_rows(scope_sql + " AND c.status='pending'", [], 'c.id DESC')
    history = _commission_rows(scope_sql + " AND c.status='approved' AND c.erp_journal_entry IS NULL", [], 'COALESCE(c.approved_at,c.created_at) DESC,c.id DESC')
    released = _commission_rows(scope_sql + " AND c.status='approved' AND c.erp_journal_entry IS NOT NULL", [], 'c.released_at DESC,c.id DESC')
    for row in history:
        row['release'] = False
        row['audit'] = db.rows('SELECT previous_amount,new_amount,reason,updated_at,updated_by FROM commission_amount_audit WHERE commission_id=%s ORDER BY id DESC', [row['id']])
    for row in released:
        row['release'] = True
    received = {}
    ids = [int(r['order_id']) for r in upcoming]
    if ids:
        for row in db.rows("SELECT order_id,COALESCE(SUM(amount),0) s FROM order_receipts WHERE status='generated' AND order_id IN (%s) GROUP BY order_id" % ','.join(str(i) for i in ids)):
            received[int(row['order_id'])] = float(row['s'])
    for row in upcoming:
        total = float(row['order_total'] or 0)
        got = min(received.get(int(row['order_id']), 0.0), total)
        row['order_total'] = total
        row['received'] = got
        row['remaining'] = max(round(total - got, 2), 0)
        row['pct'] = int(min(100, php_round(got / total * 100))) if total > 0 else 0
    chart = [{'d': str(r['d'])[:10], 'a': float(r['a']), 'customer': r['customer'] or '', 'user_id': int(r['user_id'])} for r in db.rows(
        "SELECT COALESCE(c.approved_at,c.created_at) d,c.amount a,o.customer,c.salesman_id user_id FROM commissions c JOIN orders o ON o.id=c.order_id WHERE c.status='approved' AND " + scope_sql + ' ORDER BY d,c.id')]
    user_scope = "u.role IN ('salesman','freelancer') AND u.active=1"
    user_params = []
    if not all_access:
        user_scope += ' AND u.id=%s'
        user_params.append(int(u['id']))
    customer_wallets = db.rows(
        "SELECT u.id,u.name,u.role,COALESCE(SUM(CASE WHEN c.status='approved' THEN c.amount ELSE 0 END) - "
        "SUM(CASE WHEN c.status='approved' AND c.erp_journal_entry IS NOT NULL THEN c.amount ELSE 0 END),0) wallet "
        "FROM users u LEFT JOIN commissions c ON c.salesman_id=u.id "
        "WHERE " + user_scope + " GROUP BY u.id,u.name,u.role ORDER BY u.name ASC", user_params)
    customers = [{'id': int(r['id']), 'name': r['name'], 'role': r['role'], 'wallet': float(r['wallet'] or 0)} for r in customer_wallets]
    pending_rows = [{'d': str(r['created_at'])[:10] if r['created_at'] else '', 'a': float(r['amount']), 'customer': r['customer'] or '', 'user_id': int(r['salesman_id'])} for r in upcoming]
    can_edit_commission = u['role'] == 'admin' or bool(u.get('is_super'))
    can_release_commission = u['role'] in ('admin', 'salesman', 'freelancer') or bool(u.get('is_super'))
    return {'upcoming': upcoming, 'history': history, 'released': released, 'commission_can_edit': can_edit_commission,
            'commission_can_release': can_release_commission, 'wl_chart': chart, 'wl_balance': round(sum(c['wallet'] for c in customers), 2),
            'wl_pending': round(sum(float(r['amount']) for r in upcoming), 2), 'wl_today': today(), 'wl_customers': customers,
            'wl_pending_rows': pending_rows}

def ctx_team(u=None):
    sync = sync_team(force=False) if u and u['role'] in ('admin', 'hr') else None
    return {'sync': sync, 'team': db.rows('SELECT id,name,username,email,role,monthly_target,commission_rate,commission_scheme_id,active,avatar,basic_pay,pan_number,bank_name,bank_account,bank_ifsc FROM users WHERE role IN (%s,%s,%s,%s,%s,%s,%s) ORDER BY id DESC', ['salesman', 'freelancer', 'admin', 'superadmin', 'fabricator', 'finance', 'hr']),
            'schemes': team_schemes(), 'default_scheme': default_scheme(), 'role_choices': ROLE_CHOICES, 'erp_options': employee_options(), 'today': today()}



def _activity_ctx(edit):
    oid = int(edit['order']['id'])
    quote = edit['quote']

    def stamp(value):
        return value.strftime('%d-%m-%Y') if hasattr(value, 'strftime') else (str(value)[:10] if value else '')

    events = []
    created = quote.get('created_at') or quote.get('quote_date')
    events.append(('doc', stamp(created), 'Quotation Created', created, ''))
    order_row = edit.get('order') or {}
    if order_row.get('approval_status') == 'approved' and order_row.get('approved_at'):
        approver = (db.one('SELECT name FROM users WHERE id=%s', [order_row.get('approved_by')]) or {}).get('name') or ''
        events.append(('ok', stamp(order_row['approved_at']), 'Order Approved', order_row['approved_at'], approver))
    receipts = db.rows("SELECT r.generated_at,r.amount,gu.name approver FROM order_receipts r LEFT JOIN users gu ON gu.id=r.generated_by WHERE r.order_id=%s AND r.status='generated' ORDER BY r.generated_at,r.id", [oid])
    for r in receipts:
        events.append(('cash', stamp(r['generated_at']), 'Cash Receipt Generated', r['generated_at'], r['approver'] or ''))
    if quote.get('converted_at'):
        events.append(('cart', stamp(quote['converted_at']), 'Converted to Order', quote['converted_at'], ''))
    com = db.one('SELECT created_at FROM commissions WHERE order_id=%s ORDER BY id LIMIT 1', [oid])
    if com:
        events.append(('coin', stamp(com['created_at']), 'Commission Generated', com['created_at'], ''))
    events.sort(key=lambda e: str(e[3] or ''))
    total = float(quote.get('grand_total') or 0)
    received = round(sum(float(r['amount'] or 0) for r in receipts), 2)
    balance = max(0.0, round(total - received, 2))
    pct = round(received * 100 / total, 2) if total > 0 else 0
    return {'activity': [{'kind': e[0], 'date': e[1], 'label': e[2], 'by': e[4]} for e in events],
            'pay_status': {'total': total, 'received': received, 'balance': balance, 'pct': min(100, pct)}}


def ctx_quotation_create(u, all_access):
    catalog_error = None
    catalog = {}
    try:
        catalog = erp.catalog()
    except Exception as exc:
        catalog_error = str(exc)
    ctx = {
        'old': qt_failed_form('qt_create'), 'catalog': catalog, 'catalog_error': catalog_error, 'today': today(), 'default_valid': add_days(today(), 30),
        'people': party_people(u), 'edit': None, 'edit_error': None, 'now_local': now().strftime('%Y-%m-%dT%H:%M'),
        'templates': db.rows('SELECT * FROM qt_templates WHERE active=1 ORDER BY title'),
    }
    ctx['order_view'] = False
    edit_id = to_int(request.args.get('id', 0))
    if edit_id:
        try:
            edit = qt_edit_data(u, edit_id)
            ctx['edit'] = edit
            ctx['old'] = edit['old']
            ctx['order_view'] = request.args.get('view') == 'order'
            ctx.update(_activity_ctx(edit))
        except AppError as exc:
            ctx['edit_error'] = str(exc)
    elif request.args.get('lead_id') and not ctx['old']:
        try:
            lead = owner('leads', to_int(request.args.get('lead_id')), u)
            values = lead_form_values(lead)
            ctx['old'] = {
                'customer_type': 'franchise' if lead['customer_type'] == 'franchise' else 'existing', 'lead_id': str(lead['id']),
                'customer': values['name'], 'phone': values['phone'], 'address1': values['address1'], 'address2': values['address2'],
                'postal_code': values['postal_code'], 'post_office': values['post_office'], 'state': values['state'],
                'district': values['district'], 'contact_date': values['contact_date'],
            }
            ctx['prefill'] = True
        except AppError:
            pass
    return ctx


def ctx_quotations(u):
    sync_orders()
    try:
        listing = qt_listing(request.args, u)
        error = None
    except AppError as exc:
        listing = []
        error = str(exc)
    for row in listing:
        row['details'] = json_obj(row.get('customer_details'))
        row['effective'] = wf_quote_status(row)
        row['display_status'] = 'Converted' if (row['stage'] == 'production' or row.get('converted_at')) else ('Revised' if row['effective'] == 'revised' else (row.get('lead_stage') or 'Quotation'))
    keep = {key: request.args[key] for key in ('from', 'to', 'customer', 'stage', 'status', 'search', 'customer_type', 'role', 'party') if request.args.get(key)}
    surveys = []
    for value in request.args.getlist('survey'):
        if value and value not in surveys:
            surveys.append(value)
    if surveys:
        keep['survey'] = surveys
    survey_opts = ['pending'] + [r['s'] for r in db.rows("SELECT DISTINCT sv.status s FROM wf_quotations q JOIN wf_surveys sv ON sv.order_id=q.order_id WHERE sv.status IS NOT NULL AND sv.status<>'pending' ORDER BY sv.status")]
    roles = [r['role'] for r in db.rows('SELECT DISTINCT cu.role FROM wf_quotations q JOIN orders o ON o.id=q.order_id JOIN users cu ON cu.id=o.salesman_id ORDER BY cu.role')] if privileged(u) else []
    party_sql = "SELECT DISTINCT o.customer FROM wf_quotations q JOIN orders o ON o.id=q.order_id WHERE o.customer IS NOT NULL AND o.customer<>''"
    party_args = []
    if not privileged(u):
        party_sql += ' AND o.salesman_id=%s'
        party_args.append(u['id'])
    elif keep.get('role'):
        party_sql += ' AND o.salesman_id IN (SELECT id FROM users WHERE role=%s)'
        party_args.append(keep['role'])
    parties = [r['customer'] for r in db.rows(party_sql + ' ORDER BY o.customer LIMIT 1000', party_args)]
    limit = request.args.get('limit', '100')
    if limit not in ('100', '250', '500', '1000', 'All'):
        limit = '100'
    size = 1000 if limit == 'All' else int(limit)
    count = len(listing)
    pages = max(1, -(-count // size))
    page_no = min(max(1, to_int(request.args.get('p', 1), 1)), pages)
    offset = (page_no - 1) * size
    return {
        'listing': listing[offset:offset + size], 'listing_error': error, 'export_query': urlencode(keep, doseq=True), 'q_count': count, 'q_page': page_no,
        'q_pages': pages, 'q_offset': offset, 'q_limit': limit, 'q_keep': keep, 'q_query': urlencode(dict(keep, limit=limit), doseq=True), 'survey_opts': survey_opts, 'f_survey': surveys,
        'q_amount': sum(float(row['grand_total']) for row in listing), 'q_qty': sum(float(row['total_quantity']) for row in listing),
        'q_range': bool(keep.get('from') or keep.get('to')), 'roles': roles, 'f_role': keep.get('role', ''), 'role_base': urlencode({k: v for k, v in keep.items() if k != 'role'}, doseq=True), 'parties': parties,
    }


def ctx_quote_templates(u):
    return {'all_templates': db.rows('SELECT * FROM qt_templates ORDER BY title') if u['role'] == 'admin' else []}


def ctx_hr(u, page):
    out = {'hr_error': None}
    try:
        month = hr_month(request.args.get('month', php_date('Y-m')))
        employee_args = request.args.get('employee_id')
        if page == 'salary' and u['role'] == 'admin' and employee_args is None:
            first = db.one("SELECT id FROM users WHERE role='salesman' ORDER BY active DESC,name LIMIT 1")
            if first:
                employee_args = str(first['id'])
        employee = hr_employee(u, employee_args)
        uid = int(employee['id'])
        year = int(month[:4])
        out.update({'month': month, 'employee': employee, 'uid': uid, 'year': year, 'month_label': php_date('F Y', month + '-01'), 'today': today()})
        if u['role'] == 'admin':
            if page == 'salary':
                queue = db.rows("SELECT a.user_id,a.amount,a.deduction_month,a.status,u.name FROM salary_advances a JOIN users u ON u.id=a.user_id "
                                "WHERE a.status IN ('pending','approved') ORDER BY a.created_at LIMIT 50")
            else:
                queue = db.rows("SELECT l.user_id,l.start_date,l.end_date,u.name FROM leave_requests l JOIN users u ON u.id=l.user_id "
                                "WHERE l.status='pending' ORDER BY l.created_at LIMIT 50")
            out['queue'] = queue
            out['people'] = db.rows('SELECT id,name,role,active FROM users' + (" WHERE role='salesman'" if page == 'salary' else '') + ' ORDER BY name')
        if page != 'salary':
            calendar = hr_attendance(month, uid)
            first = to_dt(month + '-01')
            prev_month = add_months(first, -1).strftime('%Y-%m')
            next_month = add_months(first, 1).strftime('%Y-%m')
            cells = [None] * calendar['offset'] + calendar['days']
            while len(cells) % 7:
                cells.append(None)
            out.update({
                'calendar': calendar, 'prev_month': prev_month, 'next_month': next_month, 'this_month': php_date('Y-m'),
                'weeks': [cells[i:i + 7] for i in range(0, len(cells), 7)],
                'punch': db.one('SELECT * FROM attendance WHERE user_id=%s AND day=%s', [u['id'], today()]),
                'attendance_list': db.rows('SELECT a.*,u.name FROM attendance a JOIN users u ON u.id=a.user_id WHERE ' +
                                           ('1=1' if privileged(u) else 'a.user_id=%d' % int(u['id'])) + ' ORDER BY a.id DESC LIMIT 100'),
                'leaves': db.rows('SELECT l.*,u.name FROM leave_requests l JOIN users u ON u.id=l.user_id WHERE l.user_id=%s AND l.start_date<=%s AND l.end_date>=%s '
                                  'ORDER BY l.created_at DESC', [uid, php_date('Y-m-t', month + '-01'), month + '-01']),
                'workdays': hr_workdays(),
                'weekdays': (('1', 'Monday'), ('2', 'Tuesday'), ('3', 'Wednesday'), ('4', 'Thursday'), ('5', 'Friday'), ('6', 'Saturday'), ('7', 'Sunday')),
            })
        elif employee['role'] == 'salesman':
            profile = db.one('SELECT * FROM employee_salary WHERE user_id=%s', [uid])
            report = db.one('SELECT * FROM salary_reports WHERE user_id=%s AND salary_month=%s', [uid, month])
            annual = {}
            for row in db.rows('SELECT * FROM salary_reports WHERE user_id=%s AND salary_month BETWEEN %s AND %s ORDER BY salary_month', [uid, '%04d-01' % year, '%04d-12' % year]):
                annual[row['salary_month']] = row
            annual_total = sum(float(row['net_salary']) for row in annual.values())
            annual_paid = sum(float(row['net_salary']) for row in annual.values() if row['paid_at'])
            out.update({
                'profile': profile, 'report': report, 'advances': hr_advance_total(uid, month), 'annual_total': annual_total, 'annual_paid': annual_paid,
                'annual_rows': [('%04d-%02d' % (year, n), annual.get('%04d-%02d' % (year, n))) for n in range(1, 13)],
                'requests': db.rows('SELECT * FROM salary_advances WHERE user_id=%s ORDER BY id DESC', [uid]),
                'current_month': php_date('Y-m'),
            })
    except db.MySQLError as exc:
        current_app.logger.error('HR view failed: %r', exc)
        out['hr_error'] = 'Unable to load the report. Please try again.'
    except AppError as exc:
        out['hr_error'] = str(exc)
    return out


def reminders_unread(u):
    seen = db.one('SELECT reminders_seen_at FROM users WHERE id=%s', [u['id']])
    seen = str(seen['reminders_seen_at']) if seen and seen['reminders_seen_at'] else ''
    stamp = now().strftime('%Y-%m-%d %H:%M:%S')
    rows = db.rows('SELECT created_at,due_at FROM reminders WHERE done=0 AND ' + ('1=1' if privileged(u) else 'salesman_id=%d' % int(u['id'])))
    count = 0
    for row in rows:
        due = str(row['due_at'])
        if due <= stamp and due > seen:
            count += 1
    return count


def reminders_unread_json():
    u = user()
    if not u:
        return Response('{"count":0}', 401, mimetype='application/json')
    return Response(json.dumps({'count': reminders_unread(u)}), mimetype='application/json')


def build_context(u, page):
    all_access = privileged(u)
    reminders = db.rows('SELECT r.*,u.name FROM reminders r JOIN users u ON u.id=r.salesman_id WHERE r.done=0 AND ' +
                        ('1=1' if all_access else 'r.salesman_id=%d' % int(u['id'])) + ' ORDER BY r.due_at LIMIT 100')
    stamp = now().strftime('%Y-%m-%d %H:%M:%S')
    due = len([r for r in reminders if str(r['due_at']) <= stamp])
    from .approvals import approval_count
    unread = approval_count(u)
    ctx = {'u': u, 'page': page, 'all_access': all_access, 'reminders': reminders, 'due': due, 'unread': unread}
    if page == 'home':
        ctx.update(ctx_home(u, all_access, reminders))
    elif page == 'leads':
        ctx.update(ctx_leads(u, all_access))
    elif page == 'lead':
        ctx.update(ctx_lead(u, all_access))
    elif page == 'customers':
        ctx.update(ctx_customers(u, all_access))
    elif page == 'lead_create':
        ctx.update(ctx_lead_create(u, all_access))
    elif page == 'orders':
        ctx.update(ctx_orders(u, all_access))
    elif page == 'order':
        ctx.update(ctx_order(u, all_access))
    elif page == 'survey':
        ctx.update(ctx_survey(u, all_access))
    elif page == 'survey_all':
        ctx.update(ctx_survey_all(u, all_access))
    elif page == 'delivery':
        ctx.update(ctx_delivery(u, all_access))
    elif page == 'vehicles':
        ctx.update(ctx_vehicles(u))
    elif page == 'products':
        ctx.update(ctx_products(u))
    elif page == 'checkout':
        ctx.update(ctx_checkout(u, all_access))
    elif page == 'reminders':
        ctx.update(ctx_reminders(u))
    elif page == 'commissions':
        ctx.update(ctx_commissions(u, all_access))
    elif page == 'payables_salary':
        ctx.update(ctx_payables_salary(u))
    elif page == 'payables_commission':
        ctx.update(ctx_payables_commission(u))
    elif page == 'commission_schemes':
        ctx.update(commission_page_context(request.args))
    elif page == 'leaderboard':
        ctx.update(ctx_leaderboard(u))
    elif page == 'team':
        ctx.update(ctx_team(u))
    elif page in ('tasks', 'task_create', 'task'):
        from .tasks import context as task_context
        ctx.update(task_context(page, u))
    elif page == 'quotation_create':
        ctx.update(ctx_quotation_create(u, all_access))
        ctx.update(delivery_dialog_ctx(u))
        ctx.update(receipt_dialog_ctx(u))
    elif page == 'order_receipts':
        ctx.update(ctx_order_receipts(u, all_access))
    elif page == 'sales_orders':
        ctx.update(ctx_sales_orders(u, all_access))
    elif page == 'sales_invoices':
        ctx.update(ctx_sales_invoices(u, all_access))
    elif page == 'sales_invoice':
        ctx.update(ctx_sales_invoice(u, all_access))
    elif page == 'permission_manager':
        ctx.update(ctx_permissions(u))
    elif page in ('quotations', 'order_forms'):
        ctx.update(ctx_quotations(u))
    elif page == 'quote_templates':
        ctx.update(ctx_quote_templates(u))
    elif page == 'deletion_logs':
        ctx.update(log_listing(request.args))
    elif page == 'stocks':
        ctx.update(stock_context(request.args))
    elif page == 'door_handles':
        ctx.update({'brands': dh_brands() if u['role'] == 'admin' else []})
    elif page in ('attendance', 'salary', 'calendar'):
        ctx.update(ctx_hr(u, page))
    return ctx


def index():
    u = user()
    if u:
        try:
            schema.ensure_all()
        except Exception:
            current_app.logger.exception('Schema setup failed')
            return Response('Database setup could not finish. Check the database user permissions (CREATE and ALTER) and the server log. '
                            'Existing data has not been removed.', 503)
    if request.method == 'POST':
        return actions.handle_post()
    page = request.args.get('page', 'home')
    if u and u.get('employee_id') and avatar_refresh(u):
        reset_user_cache()
        u = user()
    if page not in ALLOWED_PAGES:
        page = 'home'
    if page in ('team', 'commission_schemes') and (not u or u['role'] not in ('admin', 'hr')):
        page = 'home'
    task_manager = bool(u) and (u.get('role') == 'admin' or bool(u.get('is_super')))
    if page == 'task_create' and not task_manager:
        page = 'home'
    if page in ('tasks', 'task') and (not u or (u['role'] not in ('admin', 'salesman', 'freelancer') and not u.get('is_super'))):
        page = 'home'
    if page in ('deletion_logs', 'stocks', 'leaderboard', 'delivery', 'vehicles', 'permission_manager') and (not u or u['role'] != 'admin'):
        page = 'home'
    if page in ('payables_salary', 'payables_commission') and (not u or u['role'] != 'hr' and not finance_access(u)):
        page = 'home'
    if page == 'order_receipts' and (not u or not eligible(u['role'], 'order_receipts')):
        page = 'home'
    if page == 'sales_orders' and (not u or not eligible(u['role'], 'sales_orders')):
        page = 'home'
    if page in ('sales_invoices', 'sales_invoice') and (not u or not eligible(u['role'], 'sales_invoices')):
        page = 'home'
    notices = []
    for key in ('flash', 'error'):
        if key in session:
            notices.append((key, session.pop(key)))
    if not u:
        return render_template('login.html', notices=notices)
    if u['role'] == 'freelancer' and page in FREELANCER_HIDDEN:
        page = 'home'
    if u['role'] == 'hr' and page not in HR_PAGES:
        page = 'team'
    if u.get('must_change_password'):
        page = 'profile'
        if not any(k == 'error' for k, _ in notices):
            notices.append(('error', 'Set a new password to continue.'))
    ctx = build_context(u, page)
    ctx['notices'] = notices
    ctx['nav'] = sidebar(u)
    ctx['bottom_nav'] = HR_BOTTOM_NAV if u['role'] == 'hr' else BOTTOM_NAV
    return render_template('index.html', **ctx)


def reminders_json():
    u = user()
    if not u:
        return Response('[]', 401, mimetype='application/json')
    rows = db.rows('SELECT id,title,due_at FROM reminders WHERE done=0 AND due_at<=%s AND ' + ('1=1' if privileged(u) else 'salesman_id=%d' % int(u['id'])) +
                   ' ORDER BY due_at LIMIT 100', [now().strftime('%Y-%m-%d %H:%M:%S')])
    return Response(json.dumps(rows, default=str), mimetype='application/json')


def lead_phone_check():
    u = user()
    if not u:
        return Response('{}', 401, mimetype='application/json')
    found = phone_owner(request.args.get('phone', ''), to_int(request.args.get('exclude', 0)) or None)
    body = {'exists': bool(found), 'name': found['name'] if found else ''}
    return Response(json.dumps(body), mimetype='application/json')


def selfie():
    u = user()
    if not u:
        abort(401)
    record = db.one('SELECT * FROM attendance WHERE id=%s', [to_int(request.args.get('id', 0))])
    if not record or (not privileged(u) and int(record['user_id']) != int(u['id'])):
        abort(404)
    path = config.SELFIE_DIR / re.split(r'[\\/]', record['selfie'])[-1]
    if not path.is_file():
        abort(404)
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}.get(path.suffix.lstrip('.').lower(), 'application/octet-stream')
    response = send_file(path, mimetype=mime)
    response.headers['Content-Disposition'] = 'inline'
    return response


def avatar():
    u = user()
    if not u:
        abort(401)
    record = db.one('SELECT avatar FROM users WHERE id=%s', [to_int(request.args.get('id', 0))])
    if not record or not record['avatar']:
        abort(404)
    path = config.AVATAR_DIR / re.split(r'[\\/]', record['avatar'])[-1]
    if not path.is_file():
        abort(404)
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}.get(path.suffix.lstrip('.').lower(), 'application/octet-stream')
    response = send_file(path, mimetype=mime)
    response.headers['Content-Disposition'] = 'inline'
    response.headers['Cache-Control'] = 'private, max-age=86400'
    return response


def brand_image():
    u = user()
    if not u:
        abort(401)
    record = db.one('SELECT image FROM door_handle_brands WHERE id=%s', [to_int(request.args.get('id', 0))])
    if not record or not record['image']:
        abort(404)
    path = config.BRAND_DIR / re.split(r'[\\/]', record['image'])[-1]
    if not path.is_file():
        abort(404)
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}.get(path.suffix.lstrip('.').lower(), 'application/octet-stream')
    response = send_file(path, mimetype=mime)
    response.headers['Content-Disposition'] = 'inline'
    return response


def vehicle_image():
    u = user()
    if not u or u['role'] != 'admin':
        abort(401)
    record = db.one('SELECT image FROM vehicles WHERE id=%s', [to_int(request.args.get('id', 0))])
    if not record or not record['image']:
        abort(404)
    path = config.VEHICLE_DIR / re.split(r'[\\/]', record['image'])[-1]
    if not path.is_file():
        abort(404)
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}.get(path.suffix.lstrip('.').lower(), 'application/octet-stream')
    response = send_file(path, mimetype=mime)
    response.headers['Content-Disposition'] = 'inline'
    response.headers['Cache-Control'] = 'private, max-age=86400'
    return response


def wf_item_codes(item_ids):
    ids = sorted({to_int(i) for i in item_ids if to_int(i)})
    if not ids:
        return {}
    marks = ','.join(['%s'] * len(ids))
    try:
        found = db.rows('SELECT i.id,e.item_code,i.product_id FROM order_items i LEFT JOIN erp_products e ON e.product_id=i.product_id WHERE i.id IN (' + marks + ')', ids)
    except Exception:
        found = db.rows('SELECT id,NULL item_code,product_id FROM order_items WHERE id IN (' + marks + ')', ids)
    return {int(row['id']): row['item_code'] or 'ITM-%04d' % int(row['product_id']) for row in found}


def workflow_file():
    u = user()
    if not u:
        return Response('Sign in required.', 401)
    try:
        if 'attachment' in request.args:
            record = db.one('SELECT * FROM wf_attachments WHERE id=%s', [to_int(request.args.get('attachment'))])
            if not record:
                raise AppError('Attachment unavailable.')
            owner('orders', int(record['order_id']), u)
            path = config.WORKFLOW_DIR / re.split(r'[\\/]', record['filename'])[-1]
            if not path.is_file():
                raise AppError('Attachment unavailable.')
            preview = 'preview' in request.args and record['mime'] in ('image/jpeg', 'image/png', 'application/pdf')
            response = send_file(path, mimetype=record['mime'] if preview else 'application/octet-stream')
            from urllib.parse import quote as urlquote
            response.headers['Content-Security-Policy'] = "sandbox; default-src 'none'"
            response.headers['Content-Disposition'] = '%s; filename="attachment-%d.%s"; filename*=UTF-8\'\'%s' % (
                'inline' if preview else 'attachment', int(record['id']), path.suffix.lstrip('.'), urlquote(record['original_name'], safe=''))
            return response
        if 'drawing' in request.args:
            drawing = db.one('SELECT * FROM wf_drawings WHERE id=%s', [to_int(request.args.get('drawing'))])
            if not drawing:
                raise AppError('Drawing unavailable.')
            order = owner('orders', int(drawing['order_id']), u)
            payload = json.loads(drawing['payload'])
            svg = wf_drawing_svg(payload)
            if 'download' in request.args:
                return Response(svg, mimetype='image/svg+xml', headers={'Content-Disposition': 'attachment; filename="order-%s-drawing-%s-r%s.svg"' % (
                    order['id'], drawing['id'], drawing['revision'])})
            return render_template('document.html', kind='drawing', drawing=drawing, payload=payload, svg=svg, order=order,
                                   title='Drawing #%s \u00b7 Revision %s' % (drawing['id'], drawing['revision']))
        if 'quotation' in request.args:
            quote = db.one('SELECT * FROM wf_quotations WHERE id=%s', [to_int(request.args.get('quotation'))])
            if not quote:
                raise AppError('Quotation unavailable.')
            order = owner('orders', int(quote['order_id']), u)
            customer = order
            historical = False
            if 'revision' in request.args:
                snapshot = db.one('SELECT * FROM wf_quotation_revisions WHERE quotation_id=%s AND revision=%s', [quote['id'], to_int(request.args.get('revision'))])
                if not snapshot:
                    raise AppError('Revision unavailable.')
                saved = json.loads(snapshot['payload'])
                quote = saved['quote']
                lines = saved['items']
                customer = saved['customer']
                historical = True
            else:
                lines = db.rows('SELECT * FROM wf_quotation_items WHERE quotation_id=%s ORDER BY id', [quote['id']])
            for line in lines:
                line['m'] = json_obj(line.get('snapshot'))
                if not historical and line.get('measurement_id'):
                    live = db.one('SELECT frame_mode,display_unit FROM wf_measurements WHERE id=%s', [line['measurement_id']])
                    if live:
                        line['m'].update(live)
            company = json_obj(quote['company_snapshot'])
            order_form = 'order_form' in request.args
            seller = db.one('SELECT name FROM users WHERE id=%s', [order['salesman_id']])
            salesman_name = seller['name'] if seller else ''
            codes = wf_item_codes(line.get('order_item_id') for line in lines) if order_form else {}
            for line in lines:
                line['code'] = codes.get(to_int(line.get('order_item_id')), '')
            label = 'Order Form' if order_form else 'Quotation'
            return render_template('document.html', kind='quotation', quote=quote, lines=lines, customer=customer, customer_meta=json_obj(quote.get('customer_details')),
                                   company=company, historical=historical, order=order, quote_number=wf_quote_number(quote), order_form=order_form, salesman_name=salesman_name,
                                   title='%s %s \u00b7 r%s' % (label, wf_quote_number(quote), quote['revision']))
        raise AppError('Document unavailable.')
    except Redirect:
        raise
    except Exception:
        return Response('Document unavailable.', 404)


def quotations_export():
    u = user()
    if not u:
        return Response('Sign in required.', 401)
    try:
        listing = qt_listing(request.args, u)
    except AppError:
        return Response('Invalid quotation filters.', 422)
    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(['Voucher', 'Customer', 'Created By', 'Role', 'Phone', 'Status', 'Contact Date', 'Quantity', 'Subtotal', 'Discount', 'Grand Total', 'Date', 'Updated'])
    for q in listing:
        meta = json_obj(q.get('customer_details'))
        row = [wf_quote_number(q), q['customer'], q['created_by_name'] or '', q['created_by_role'] or '', q['phone'], wf_quote_status(q), meta.get('contact_date', ''), q['total_quantity'], q['subtotal'],
               q['discount'], q['grand_total'], q['quote_date'], q['updated_at']]
        row = [("'" + str(cell)) if re.match(r'^[=+@\-\t\r\n]', str(cell)) else cell for cell in row]
        writer.writerow(row)
    return Response(buffer.getvalue(), mimetype='text/csv; charset=UTF-8',
                    headers={'Content-Disposition': 'attachment; filename="quotations-%s.csv"' % today()})


def api_import():
    def reply(status, body):
        return Response(json.dumps(body), status, mimetype='application/json')

    if request.method != 'POST':
        return reply(405, {'error': 'POST required'})
    token = config.IMPORT_TOKEN or ''
    auth = request.headers.get('Authorization', '')
    if len(token) < 32 or not hash_equals('Bearer ' + token, auth):
        return reply(401, {'error': 'Unauthorized'})
    raw = request.get_data(cache=False)[:65537]
    if len(raw) > 65536:
        return reply(413, {'error': 'Payload too large'})
    data = {}
    try:
        data = json.loads(raw.decode('utf-8'))
        if not isinstance(data, dict):
            raise AppError('JSON object required')
        for key in ('external_ref', 'customer', 'phone', 'address'):
            value = data.get(key)
            limit = 3000 if key == 'address' else (30 if key == 'phone' else 150)
            if not isinstance(value, str) or value.strip() == '' or len(value.encode('utf-8')) > limit:
                raise AppError('Invalid ' + key)
        from .core import filter_int
        sid = filter_int(data.get('salesman_id'))
        sales = db.one("SELECT * FROM users WHERE id=%s AND role IN ('salesman','freelancer','fabricator') AND active=1", [sid or 0])
        if not sales:
            raise AppError('Active salesman or freelancer required')
        items = data.get('items')
        if not isinstance(items, list) or not items or len(items) > 100:
            raise AppError('1\u2013100 items required')
        checked = []
        total = 0
        for item in items:
            item = item if isinstance(item, dict) else {}
            qty = filter_int(item.get('quantity'))
            pid = filter_int(item.get('product_id'))
            product = db.one('SELECT * FROM products WHERE id=%s AND active=1', [pid or 0])
            if not product or not qty or qty < 1 or qty > 10000:
                raise AppError('Invalid product or quantity')
            checked.append((product, qty))
            total += float(product['price']) * qty
        if total > 999999999:
            raise AppError('Order total exceeds limit')
        db.begin()
        db.q("INSERT INTO orders(salesman_id,customer,phone,address,source,external_ref,total,commission_rate,stage) VALUES (%s,%s,%s,%s,'ecommerce',%s,%s,%s,'finance')",
             [sid, data['customer'].strip(), data['phone'].strip(), data['address'].strip(), data['external_ref'], total, sales['commission_rate']])
        oid = db.insert_id()
        for product, qty in checked:
            db.q('INSERT INTO order_items(order_id,product_id,quantity,unit_price) VALUES (%s,%s,%s,%s)', [oid, product['id'], qty, product['price']])
        db.q("INSERT INTO order_history(order_id,actor_id,stage,note) VALUES (%s,%s,'finance','Imported from ecommerce for finance review')", [oid, sid])
        db.commit()
        return reply(201, {'order_id': oid})
    except Exception as exc:
        db.rollback()
        if isinstance(exc, db.MySQLError):
            if exc.args and exc.args[0] == 1062:
                existing = db.one('SELECT id FROM orders WHERE external_ref=%s', [data.get('external_ref', '') if isinstance(data, dict) else ''])
                return reply(200, {'order_id': existing['id'] if existing else None, 'duplicate': True})
            current_app.logger.error('Import failed: %r', exc)
            return reply(500, {'error': 'Import failed'})
        if isinstance(exc, (AppError, ValueError)):
            return reply(422, {'error': str(exc)})
        current_app.logger.exception('Import failed')
        return reply(500, {'error': 'Import failed'})


def install():
    enabled = config.INSTALL_ENABLED
    key = config.INSTALL_KEY or ''
    if not enabled or len(key) < 32 or key.startswith('REPLACE_'):
        return Response('Installer disabled. Set ZIVOC_INSTALL_ENABLED=1 and a private ZIVOC_INSTALL_KEY of at least 32 characters in .env.', 403)
    lock = config.STORAGE_DIR / 'installed.lock'
    complete = lock.is_file()
    error = ''
    reset_done = False
    admin_password = ''
    if request.method == 'POST':
        try:
            if not hash_equals(csrf_token(), request.form.get('csrf', '')):
                raise AppError('Session expired. Reload and try again.')
            if not hash_equals(key, request.form.get('install_key', '')):
                raise AppError('Incorrect installer key. Copy the key from your .env file.')
            if 'reset_admin' in request.form:
                if not db.one("SHOW COLUMNS FROM users LIKE 'username'"):
                    db.q('ALTER TABLE users ADD COLUMN username VARCHAR(80) NULL UNIQUE AFTER name')
                admin_password = secrets.token_urlsafe(12)
                schema.pwd_ensure()
                hashed = hash_password(admin_password)
                admin = db.one("SELECT id FROM users WHERE username='admin' LIMIT 1")
                if admin:
                    db.q("UPDATE users SET password=%s, role=IF(role='superadmin','superadmin','admin'), active=1, must_change_password=1 WHERE id=%s", [hashed, admin['id']])
                else:
                    email = 'admin@zivoc.invalid'
                    if db.one('SELECT id FROM users WHERE email=%s', [email]):
                        email = 'admin-' + secrets.token_hex(8) + '@zivoc.invalid'
                    db.q("INSERT INTO users(name,username,email,password,role,active,must_change_password) VALUES ('Administrator','admin',%s,%s,'admin',1,1)", [email, hashed])
                db.q('DELETE FROM login_attempts WHERE ip=%s', [actions.client_ip()])
                reset_done = True
            elif not complete:
                config.STORAGE_DIR.mkdir(parents=True, exist_ok=True)
                config.SELFIE_DIR.mkdir(parents=True, exist_ok=True)
                config.WORKFLOW_DIR.mkdir(parents=True, exist_ok=True)
                config.SESSION_DIR.mkdir(parents=True, exist_ok=True)
                schema.apply_schema()
                schema.ensure_role_schema()
                schema.pwd_ensure()
                if not db.one("SHOW COLUMNS FROM users LIKE 'username'"):
                    db.q('ALTER TABLE users ADD COLUMN username VARCHAR(80) NULL UNIQUE AFTER name')
                existing = db.one('SELECT id,role FROM users WHERE username=%s', ['admin'])
                if existing and existing['role'] not in ('admin', 'superadmin'):
                    raise AppError('Username admin is already used by a non-admin account. Resolve this conflict before continuing.')
                if not existing:
                    email = 'admin@zivoc.invalid'
                    if db.one('SELECT id FROM users WHERE email=%s', [email]):
                        email = 'admin-' + secrets.token_hex(8) + '@zivoc.invalid'
                    admin_password = secrets.token_urlsafe(12)
                    db.q("INSERT INTO users(name,username,email,password,role,must_change_password) VALUES ('Administrator','admin',%s,%s,'admin',1)", [email, hash_password(admin_password)])
                lock.write_text(now().isoformat())
                complete = True
        except AppError as exc:
            error = str(exc)
        except db.MySQLError as exc:
            current_app.logger.error('Install failed: %r', exc)
            error = 'Database setup failed. Verify the selected database, permissions and server error log. Existing records have not been deleted; you can retry after fixing the cause.'
    return render_template('install.html', complete=complete, error=error, reset_done=reset_done, admin_password=admin_password)


def pos_sync():
    token = config.IMPORT_TOKEN or ''
    bearer = request.headers.get('Authorization', '')
    u = user()
    by_token = len(token) >= 32 and hash_equals('Bearer ' + token, bearer)
    by_admin = bool(u) and u['role'] == 'admin' and request.method == 'POST' and hash_equals(csrf_token(), request.form.get('csrf', ''))
    if not (by_token or by_admin):
        return Response(json.dumps({'success': False, 'message': 'Unauthorized'}), 401, mimetype='application/json')
    from .pos import sync_employees
    body, status = sync_employees()
    return Response(json.dumps(body, indent=4, default=str), status, mimetype='application/json')


def pwa_manifest():
    data = {
        'name': 'Zivoc', 'short_name': 'Zivoc', 'description': 'Zivoc sales workspace', 'id': '/', 'start_url': '/', 'scope': '/',
        'display': 'standalone', 'orientation': 'portrait', 'background_color': '#f0edfc', 'theme_color': '#f0edfc',
        'icons': [
            {'src': '/assets/pwa-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/assets/pwa-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/assets/pwa-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
            {'src': '/assets/pwa-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    return Response(json.dumps(data), mimetype='application/manifest+json')


def pwa_sw():
    response = send_file(config.BASE_DIR / 'zivoc' / 'assets' / 'sw.js', mimetype='application/javascript', max_age=0)
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache'
    return response


def register(app):
    from . import ui
    ui.register(app)
    from .estimate import qe_money, rupees_in_words
    app.jinja_env.filters.update(cm=cm_text, cmu=cm_unit, dimu=dim_unit, qe_money=qe_money, rupees_in_words=rupees_in_words)
    app.jinja_env.globals.update(
        wf_label=wf_label, wf_quote_number=wf_quote_number, wf_quote_status=wf_quote_status, wf_can_edit=wf_can_edit, eligible=eligible, wf_latest_drawing=wf_latest_drawing,
        positive_value=positive_value, privileged=privileged, WF_MEASURES=WF_MEASURES, STAGES=STAGES, csrf_token=csrf_token, to_int=to_int,
        asset_version=asset_version, fnum=fnum, order_no=order_no, order_label=order_label, now_year=lambda: php_date('Y'),
    )
    app.add_url_rule('/', 'index', index, methods=['GET', 'POST'])
    app.add_url_rule('/index.php', 'index_php', index, methods=['GET', 'POST'])
    app.add_url_rule('/api', 'api_import', api_import, methods=['GET', 'POST'])
    app.add_url_rule('/api.php', 'api_import_php', api_import, methods=['GET', 'POST'])
    app.add_url_rule('/reminders', 'reminders_json', reminders_json)
    app.add_url_rule('/reminders-unread', 'reminders_unread_json', reminders_unread_json)
    from .approvals import approvals_act, approvals_json
    app.add_url_rule('/approvals', 'approvals_json', approvals_json)
    app.add_url_rule('/approvals-act', 'approvals_act', approvals_act, methods=['POST'])
    app.add_url_rule('/lead-phone-check', 'lead_phone_check', lead_phone_check)
    from .leadcrm import lead_touch
    app.add_url_rule('/lead-touch', 'lead_touch', lead_touch, methods=['POST'])
    app.add_url_rule('/selfie', 'selfie', selfie)
    app.add_url_rule('/brand-image', 'brand_image', brand_image)
    app.add_url_rule('/vehicle-image', 'vehicle_image', vehicle_image)
    app.add_url_rule('/avatar', 'avatar', avatar)
    app.add_url_rule('/workflow-file', 'workflow_file', workflow_file)
    app.add_url_rule('/receipt-file', 'receipt_file', receipt_file)
    app.add_url_rule('/invoice-file', 'invoice_file', invoice_file)
    app.add_url_rule('/salary-pdf', 'salary_pdf', salary_pdf)
    app.add_url_rule('/quotations-export', 'quotations_export', quotations_export)
    app.add_url_rule('/install', 'install', install, methods=['GET', 'POST'])
    app.add_url_rule('/pos-sync', 'pos_sync', pos_sync, methods=['GET', 'POST'])
    app.add_url_rule('/manifest.webmanifest', 'pwa_manifest', pwa_manifest)
    app.add_url_rule('/sw.js', 'pwa_sw', pwa_sw)


def asset_version(name):
    try:
        return int((config.BASE_DIR / 'zivoc' / 'assets' / name).stat().st_mtime)
    except OSError:
        return 0

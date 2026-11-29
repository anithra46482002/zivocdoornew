from datetime import timedelta
from urllib.parse import urlencode

from markupsafe import Markup, escape


from . import db
from .core import money, now, php_date, wf_money
from .helpers import csrf_token, privileged

ICON_PATHS = {
    'home': 'M3 10 12 3l9 7v11h-6v-7H9v7H3Z',
    'leads': 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 3a4 4 0 0 1 0 8M22 21v-2a4 4 0 0 0-3-3.87M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    'orders': 'M6 3h12v18H6ZM9 7h6M9 11h6M9 15h4',
    'products': 'M3 5h18v4H3ZM5 9v12h14V9M9 13h6',
    'stocks': 'M21 8l-9-5-9 5v8l9 5 9-5ZM3 8l9 5 9-5M12 13v8',
    'profile': 'M20 21a8 8 0 0 0-16 0M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    'plus': 'M12 5v14M5 12h14',
    'edit': 'M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z',
    'delivery': 'M3 6h11v10H3ZM14 9h4l3 3v4h-7M7 18h.01M17 18h.01',
    'vehicles': 'M5 17H3v-5l2-5h11l3 4h2v6h-2M7 17h8M5 17a2 2 0 1 0 4 0M15 17a2 2 0 1 0 4 0',
    'menu': 'M4 6h16M4 12h16M4 18h16',
    'bell': 'M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4',
    'phone': 'M5 3h4l2 5-3 2a16 16 0 0 0 6 6l2-3 5 2v4c-9 4-22-9-16-16Z',
    'chart': 'M5 20v-7M12 20V4M19 20v-11',
    'arrow': 'M9 5l7 7-7 7',
    'check': 'm5 12 4 4L19 6',
    'pin': 'M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    'calendar': 'M3 6h18v15H3ZM3 10h18M8 3v5M16 3v5',
    'file': 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8ZM14 3v5h5M9 13h6M9 17h4',
    'cart': 'M3 4h2l2.4 11h10.2L20 7H6M9 20h.01M17 20h.01',
    'survey': 'M9 4h6v3H9ZM7 5H6a1 1 0 0 0-1 1v15a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-1M9 12h6M9 16h4',
    'wallet': 'M3 5h17v16H3ZM3 5V3h14M15 11h6v5h-6Z',
    'leaderboard': 'M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0ZM7 6H4v1a3 3 0 0 0 3 3M17 6h3v1a3 3 0 0 1-3 3',
    'team': 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 3a4 4 0 0 1 0 8M22 21v-2a4 4 0 0 0-3-3.87M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    'salary': 'M3 5h17v16H3ZM3 5V3h14M15 11h6v5h-6Z',
    'quote': 'M10 7H6.5A1.5 1.5 0 0 0 5 8.5V12a1.5 1.5 0 0 0 1.5 1.5H10ZM10 13.5V16a2.5 2.5 0 0 1-2.5 2.5M19 7h-3.5A1.5 1.5 0 0 0 14 8.5V12a1.5 1.5 0 0 0 1.5 1.5H19ZM19 13.5V16a2.5 2.5 0 0 1-2.5 2.5',
}


def icon(name):
    path = ICON_PATHS.get(name, ICON_PATHS['orders'])
    return Markup('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
                  'stroke-linejoin="round" aria-hidden="true"><path d="%s"/></svg>') % path


def start_form(action, css='', multipart=False):
    return Markup('<form method="post" class="%s"%s><input type="hidden" name="csrf" value="%s"><input type="hidden" name="action" value="%s">') % (
        css, Markup(' enctype="multipart/form-data"' if multipart else ''), csrf_token(), action)


def field(label, name, kind='text', value='', required=True):
    extra = ''
    if kind == 'number':
        extra += ' min="0" step="0.01"'
    if kind == 'password':
        extra += ' minlength="12"'
    return Markup('<label>%s<input name="%s" type="%s" value="%s" %s%s></label>') % (
        label, name, kind, '' if value is None else value, 'required' if required else '', Markup(extra))


def area(label, name, value=''):
    return Markup('<label>%s<textarea name="%s" required>%s</textarea></label>') % (label, name, '' if value is None else value)


def assignment(u, optional=False):
    if not privileged(u):
        return Markup('')
    options = Markup('').join(
        Markup('<option value="%s">%s</option>') % (row['id'], '%s \u00b7 %s' % (row['name'], str(row['role']).capitalize()))
        for row in db.rows("SELECT id,name,role FROM users WHERE role IN ('salesman','freelancer','fabricator') AND active=1 ORDER BY name")
    )
    if optional and u['role'] == 'admin':
        return Markup('<label>Assign salesman / freelancer<select name="salesman_id"><option value="">Myself (no assignment)</option>%s</select></label>') % options
    return Markup('<label>Assign salesman / freelancer<select name="salesman_id" required><option value="">Select salesman or freelancer</option>%s</select></label>') % options


def submit(label='Save'):
    return Markup('<button type="submit">%s</button></form>') % label


def empty_state(text):
    return Markup('<div class="empty">%s<p>%s</p></div>') % (icon('orders'), text)


def task_icon(title):
    text = str(title or '').lower()
    if text.startswith('door survey'):
        return 'survey'
    if text.startswith('quotation'):
        return 'file'
    return 'phone'


def tasks(items):
    if not items:
        return empty_state('You\u2019re all caught up. Add a follow-up to stay on track.')
    out = []
    for task in items:
        link = Markup('<a href="?page=order&id=%d">Order #%d</a>') % (int(task['order_id']), int(task['order_id'])) if task['order_id'] else Markup('')
        out.append(
            Markup('<article class="task"><span class="task-mark">%s</span><div><strong>%s</strong><small>%s \u00b7 %s</small>%s</div>%s'
                   '<input type="hidden" name="id" value="%d"><button class="icon-button" aria-label="Complete reminder">%s</button></form></article>') % (
                icon(task_icon(task['title'])), task['title'], php_date('d M, h:i a', task['due_at']), task['name'], link, start_form('done'), int(task['id']), icon('check')))
    return Markup('').join(out)


def date_pills(page, keep, f_from, f_to, cal_only=False):
    day = now().date()
    today = day.isoformat()
    monday = day - timedelta(days=day.weekday())
    ranges = (('All', '', ''), ('Today', today, today), ('This week', monday.isoformat(), (monday + timedelta(days=6)).isoformat()),
              ('Last 7 days', (day - timedelta(days=6)).isoformat(), today))
    base = {key: value for key, value in (keep or {}).items() if value not in (None, '', []) and key not in ('from', 'to', 'page', 'offset', 'p')}

    def href(start, end):
        query = {'page': page}
        query.update(base)
        if start:
            query['from'] = start
            query['to'] = end
        return '?' + urlencode(query, doseq=True)

    current = (f_from or '', f_to or '')
    out = []
    matched = False
    for label, start, end in ranges:
        active = current == (start, end)
        matched = matched or active
        out.append(Markup('<a class="dp-pill%s" href="%s">%s</a>') % (' active' if active else '', href(start, end), label))
    custom = not matched and current[0] != ''
    hidden = Markup('').join(Markup('<input type="hidden" name="%s" value="%s">') % (key, item) for key, value in [('page', page)] + list(base.items()) for item in (value if isinstance(value, (list, tuple)) else [value]))
    out.append(Markup('<details class="ov-cal dp-range"><summary class="round%s" aria-label="Select date range">%s</summary>'
                      '<form method="get" class="ov-pop rp-pop">%s<div class="rp" data-rp data-rp-need><input type="hidden" name="from" value="%s" data-rp-from><input type="hidden" name="to" value="%s" data-rp-to>'
                      '<div class="rp-sum" data-rp-sum></div><div class="rp-cal" data-rp-cal></div></div><button class="button" type="submit" data-rp-apply>Apply</button>'
                      '<a href="%s">Clear</a></form></details>') % (
        ' dp-on' if custom else '', icon('calendar'), hidden, current[0], current[1], href('', '')))
    if cal_only:
        return out[-1]
    return Markup('<div class="dp-bar" role="group" aria-label="Date filter">%s</div>') % Markup('').join(out)


def party_filter(page, keep, f_from, f_to, selected, options):
    base = {key: value for key, value in (keep or {}).items() if value not in (None, '', []) and key not in ('from', 'to', 'page', 'offset', 'p', 'party')}
    if f_from:
        base['from'] = f_from
        base['to'] = f_to
    hidden = Markup('').join(Markup('<input type="hidden" name="%s" value="%s">') % (key, item) for key, value in [('page', page)] + list(base.items()) for item in (value if isinstance(value, (list, tuple)) else [value]))
    items = Markup('').join(Markup('<li><button type="button" class="pf-item%s" data-pf-v="%s">%s</button></li>') % (' on' if name == selected else '', name, name) for name in (options or []))
    clear = Markup('<a class="pf-clear" href="%s">Clear</a>') % ('?' + urlencode(dict(base, page=page), doseq=True)) if selected else Markup('')
    label = {'salesman': 'Salesman', 'freelancer': 'Freelancer'}.get((keep or {}).get('role') or '', 'All Parties')
    return Markup(
        '<div class="pf" data-pf><button type="button" class="pf-btn%s" data-pf-toggle aria-haspopup="listbox" aria-expanded="false" title="Filter by party">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21a8 8 0 0 0-16 0"/><circle cx="12" cy="7" r="4"/></svg>'
        '<span class="pf-label">%s</span><svg class="pf-caret" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>'
        '<form method="get" class="pf-pop" data-pf-form hidden>%s'
        '<label class="pf-search"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>'
        '<input type="text" name="party" value="%s" placeholder="Search party" maxlength="100" autocomplete="off" data-pf-input></label>'
        '<ul class="pf-list" role="listbox" data-pf-list>%s</ul><p class="pf-empty" data-pf-empty hidden>No matching party. Press Enter to search.</p>%s</form></div>'
    ) % (' on' if selected else '', selected or label, hidden, selected or '', items, clear)


def register(app):
    app.jinja_env.globals.update(
        party_filter=party_filter,
        icon=icon,
        start_form=start_form,
        field=field,
        area=area,
        assignment=assignment,
        submit=submit,
        empty_state=empty_state,
        tasks=tasks,
        money=money,
        wf_money=wf_money,
        php_date=php_date,
        date_pills=date_pills,

    )

from . import db
from .core import post
from .helpers import require_admin

ROLES = (('salesman', 'Salesman'), ('freelancer', 'Freelancer'), ('fabricator', 'Fabricator'), ('finance', 'Finance'), ('hr', 'HR'), ('admin', 'Admin'))
EVERYONE = ('salesman', 'freelancer', 'fabricator', 'finance', 'admin')
ADMIN = ('admin',)
FINANCE = ('finance',)
FINANCE_HR = ('finance', 'hr')
ADMIN_HR = ('admin', 'hr')
OPTIONS = (
    ('home', 'Overview', 'home', EVERYONE),
    ('leads', 'Leads', 'leads', EVERYONE),
    ('customers', 'Customers', 'profile', EVERYONE),
    ('quotations', 'Quotation', 'quotations', EVERYONE),
    ('tasks', 'Tasks', 'orders', ('admin', 'salesman', 'freelancer')),
    ('orders', 'My Orders', 'orders', EVERYONE),
    ('order_receipts', 'Order receipts', 'file', ('salesman', 'freelancer', 'finance', 'admin')),
    # ('sales_orders', 'Sales Order', 'orders', ('salesman', 'freelancer', 'finance', 'admin')),
    ('sales_invoices', 'Sales Invoices', 'file', ('salesman', 'freelancer', 'finance', 'admin')),
    ('leaderboard', 'Leaderboard', 'leaderboard', ADMIN),
    ('delivery', 'Delivery', 'delivery', ADMIN),
    ('vehicles', 'Vehicle management', 'vehicles', ADMIN),
    ('products', 'Products', 'products', EVERYONE),
    ('reminders', 'Follow-ups', 'bell', EVERYONE),
    ('attendance', 'Attendance', 'pin', ('salesman', 'fabricator', 'finance', 'admin')),
    ('salary', 'Salary & advances', 'salary', EVERYONE),
    ('commissions', 'Wallet', 'wallet', EVERYONE),
    ('commission_schemes', 'Commission management', 'wallet', ADMIN_HR),
    ('team', 'Team management', 'leads', ADMIN_HR),
    ('payables_salary', 'Salary', 'salary', FINANCE_HR),
    ('payables_commission', 'Commission', 'wallet', FINANCE_HR),
    ('door_handles', 'Door handle list', 'products', ADMIN),
    ('deletion_logs', 'Deletion logs', 'orders', ADMIN),
    ('stocks', 'Stocks', 'stocks', ADMIN),
    ('permission_manager', 'Permission manager', 'profile', ADMIN),
)
LOCKED = {('admin', 'permission_manager'), ('admin', 'home')}


def eligible(role, key):
    for option in OPTIONS:
        if option[0] == key:
            return role in option[3]
    return False


def saved(role):
    return {r['nav_key']: int(r['visible']) for r in db.rows('SELECT nav_key,visible FROM role_permissions WHERE role=%s', [role])}


def sidebar(u):
    role = u['role']
    stored = saved(role)
    items = []
    for key, label, icon, roles in OPTIONS:
        if role not in roles and not (u.get('is_super') and 'finance' in roles):
            continue
        if (role, key) not in LOCKED and stored.get(key, 1) == 0:
            continue
        items.append((key, label, icon))
    return tuple(items)


def hidden_for(role):
    return {key for key, flag in saved(role).items() if flag == 0 and (role, key) not in LOCKED}


def ctx_permissions(u):
    if u['role'] != 'admin':
        return {'pm_roles': (), 'pm_options': (), 'pm_state': {}, 'pm_locked': LOCKED}
    state = {role: saved(role) for role, _ in ROLES}
    return {'pm_roles': ROLES, 'pm_options': OPTIONS, 'pm_state': state, 'pm_locked': LOCKED, 'pm_eligible': eligible}


def permission_action(action, u):
    if action != 'permissions_save':
        return False
    require_admin(u)
    data = post().get('perm', {})
    if not isinstance(data, dict):
        data = {}
    db.begin()
    for role, _ in ROLES:
        checked = data.get(role, {})
        if not isinstance(checked, dict):
            checked = {}
        for key, _label, _icon, roles in OPTIONS:
            if role not in roles:
                continue
            visible = 1 if (role, key) in LOCKED or checked.get(key) == '1' else 0
            db.q('INSERT INTO role_permissions(role,nav_key,visible) VALUES (%s,%s,%s) ON DUPLICATE KEY UPDATE visible=VALUES(visible)', [role, key, visible])
    db.commit()
    return True

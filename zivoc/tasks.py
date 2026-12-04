from datetime import datetime

from flask import abort, request

from . import db
from .core import AppError, Redirect, today

TASK_ROLES = ('salesman', 'freelancer')
TASK_PRIORITIES = ('High', 'Medium', 'Low')
TASK_STATUS_LABELS = {'Pending': 'Pending', 'In Progress': 'Hold', 'Completed': 'Complete'}
TASK_STATUS_VALUES = {'Pending': 'Pending', 'Hold': 'In Progress', 'Complete': 'Completed'}


def ensure():
    db.q("CREATE TABLE IF NOT EXISTS tasks (id INT AUTO_INCREMENT PRIMARY KEY, title VARCHAR(200) NOT NULL, priority ENUM('High','Medium','Low') NOT NULL DEFAULT 'Medium', status ENUM('Pending','In Progress','Completed') NOT NULL DEFAULT 'Pending', due_date DATE NOT NULL, description TEXT NULL, created_by INT NOT NULL, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, KEY tasks_created (created_at), KEY tasks_due (due_date), CONSTRAINT tasks_creator_fk FOREIGN KEY (created_by) REFERENCES users(id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    db.q("CREATE TABLE IF NOT EXISTS task_assignees (task_id INT NOT NULL, user_id INT NOT NULL, PRIMARY KEY(task_id,user_id), KEY task_assignee_user (user_id), CONSTRAINT task_assignee_task_fk FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE, CONSTRAINT task_assignee_user_fk FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
    db.q("CREATE TABLE IF NOT EXISTS task_customers (task_id INT NOT NULL, customer_id VARCHAR(140) NOT NULL, customer_name VARCHAR(190) NOT NULL, PRIMARY KEY(task_id,customer_id), KEY task_customer_name (customer_name), CONSTRAINT task_customer_task_fk FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")


def is_manager(u):
    # helpers.user() normalizes stored superadmin accounts to admin and sets is_super.
    return bool(u) and (u.get('role') == 'admin' or bool(u.get('is_super')))


def _visible_sql(u):
    return '1=1' if is_manager(u) else 'EXISTS (SELECT 1 FROM task_assignees ta WHERE ta.task_id=t.id AND ta.user_id=%s)'


def _task(task_id, u):
    if not task_id:
        return None
    sql = 'SELECT t.*,cu.name creator_name FROM tasks t JOIN users cu ON cu.id=t.created_by WHERE t.id=%s AND ' + _visible_sql(u)
    params = [task_id] if is_manager(u) else [task_id, u['id']]
    return db.one(sql, params)


def _task_id():
    try:
        return int(request.form.get('task_id') or request.args.get('id') or 0)
    except (TypeError, ValueError):
        return 0


def _task_fields(allow_past=False):
    title = (request.form.get('title') or '').strip()
    priority = (request.form.get('priority') or 'Medium').strip()
    due = (request.form.get('due_date') or '').strip()
    description = (request.form.get('description') or '').strip()
    if len(description) > 5000:
        raise AppError('Task description must be 5000 characters or fewer.')
    if not title or len(title) > 200:
        raise AppError('Enter a task title (maximum 200 characters).')
    if priority not in TASK_PRIORITIES:
        raise AppError('Choose a valid priority.')
    try:
        due_value = datetime.strptime(due, '%Y-%m-%d').date()
    except ValueError:
        raise AppError('Choose a valid due date.')
    if not allow_past and due_value < datetime.strptime(today(), '%Y-%m-%d').date():
        raise AppError('Due date cannot be in the past.')
    return title, priority, due, description

def context(page, u):
    manager = is_manager(u)
    if page == 'tasks':
        role = request.args.get('role', '').lower() if manager else ''
        if role not in ('',) + TASK_ROLES:
            role = ''
        task_filter = request.args.get('filter', 'assigned').lower() if not manager else ''
        if task_filter not in ('assigned', 'pending', 'hold', 'complete'):
            task_filter = 'assigned'
        where = _visible_sql(u)
        params = [] if manager else [u['id']]
        if manager and role:
            where += ' AND EXISTS (SELECT 1 FROM task_assignees tr JOIN users ur ON ur.id=tr.user_id WHERE tr.task_id=t.id AND ur.role=%s)'
            params.append(role)
        if not manager and task_filter == 'pending':
            where += " AND t.status='Pending'"
        elif not manager and task_filter == 'hold':
            where += " AND t.status='In Progress'"
        elif not manager and task_filter == 'complete':
            where += " AND t.status='Completed'"
        rows = db.rows('SELECT t.* FROM tasks t WHERE ' + where + ' ORDER BY t.created_at DESC,t.id DESC LIMIT 500', params)
        for row in rows:
            row['task_number'] = 'TSK-%06d' % int(row['id'])
            row['status_label'] = TASK_STATUS_LABELS.get(row['status'], row['status'])
            row['assignees'] = db.rows('SELECT u.id,u.name,u.role FROM task_assignees a JOIN users u ON u.id=a.user_id WHERE a.task_id=%s ORDER BY u.name', [row['id']])
        return {'tasks': rows, 'task_role': role, 'task_filter': task_filter, 'task_manager': manager}
    if page == 'task_create':
        if not manager:
            raise AppError('Administrator access required to assign tasks.')
        from .customers import fetch_customers
        people = db.rows("SELECT id,name,role FROM users WHERE active=1 AND role IN ('salesman','freelancer') ORDER BY name")
        customers = []
        for page_no in range(1, 21):
            batch, _total = fetch_customers('', '', page_no)
            customers.extend(batch)
            if len(batch) < 50:
                break
        return {'task_people': people, 'task_customers': customers, 'task_today': today()}
    task_id = _task_id()
    task = _task(task_id, u)
    if not task:
        abort(404)
    task['task_number'] = 'TSK-%06d' % int(task['id'])
    task['status_label'] = TASK_STATUS_LABELS.get(task['status'], task['status'])
    task['assignees'] = db.rows('SELECT u.id,u.name,u.role FROM task_assignees a JOIN users u ON u.id=a.user_id WHERE a.task_id=%s ORDER BY u.name', [task['id']])
    task['customers'] = db.rows('SELECT customer_id,customer_name FROM task_customers WHERE task_id=%s ORDER BY customer_name', [task['id']])
    task['is_assigned'] = bool(db.one('SELECT task_id FROM task_assignees WHERE task_id=%s AND user_id=%s', [task['id'], u['id']]))
    return {'task': task, 'task_manager': manager, 'task_today': today(), 'task_priorities': TASK_PRIORITIES}


def action(action_name, u):
    if action_name not in ('task_create', 'task_update', 'task_delete', 'task_status'):
        return False
    manager = is_manager(u)
    if action_name in ('task_create', 'task_update', 'task_delete') and not manager:
        raise AppError('Administrator access required to manage tasks.')
    if action_name == 'task_create':
        title, priority, due, description = _task_fields()
        user_ids = sorted({int(x) for x in request.form.getlist('assignee_ids') if str(x).isdigit()})
        customer_ids = list(dict.fromkeys(str(x).strip()[:140] for x in request.form.getlist('customer_ids') if str(x).strip()))
        if not user_ids:
            raise AppError('Select at least one Salesman or Freelancer.')
        if not customer_ids:
            raise AppError('Select at least one customer.')
        if len(user_ids) > 100 or len(customer_ids) > 100:
            raise AppError('Select no more than 100 users and 100 customers.')
        placeholders = ','.join(['%s'] * len(user_ids))
        valid_users = db.rows("SELECT id,name,role FROM users WHERE active=1 AND role IN ('salesman','freelancer') AND id IN (" + placeholders + ')', user_ids)
        if len(valid_users) != len(user_ids):
            raise AppError('One or more selected users are invalid or inactive.')
        from .customers import fetch_customers
        available = {}
        for page_no in range(1, 21):
            batch, _total = fetch_customers('', '', page_no)
            for customer in batch:
                available[str(customer.get('name') or '')] = str(customer.get('customer_name') or customer.get('name') or '')
            if len(batch) < 50:
                break
        if any(cid not in available for cid in customer_ids):
            raise AppError('One or more selected customers are no longer available. Reload the form.')
        db.begin()
        try:
            db.q('INSERT INTO tasks(title,priority,due_date,description,created_by) VALUES (%s,%s,%s,%s,%s)', [title, priority, due, description or None, u['id']])
            task_id = int(db.insert_id())
            for person in valid_users:
                db.q('INSERT INTO task_assignees(task_id,user_id) VALUES (%s,%s)', [task_id, person['id']])
            for cid in customer_ids:
                db.q('INSERT INTO task_customers(task_id,customer_id,customer_name) VALUES (%s,%s,%s)', [task_id, cid, available[cid]])
            db.commit()
        except Exception:
            db.rollback()
            raise
        raise Redirect('/?page=task&id=%d' % task_id)
    task_id = _task_id()
    task = _task(task_id, u)
    if not task:
        raise AppError('Task not found or access denied.')
    if action_name == 'task_update':
        title, priority, due, description = _task_fields(allow_past=True)
        status_label = (request.form.get('status') or TASK_STATUS_LABELS.get(task['status'], 'Pending')).strip()
        if status_label not in TASK_STATUS_VALUES:
            raise AppError('Choose Pending, Hold or Complete.')
        db.q('UPDATE tasks SET title=%s,priority=%s,due_date=%s,description=%s,status=%s WHERE id=%s', [title, priority, due, description or None, TASK_STATUS_VALUES[status_label], task_id])
        raise Redirect('/?page=task&id=%d' % task_id)
    if action_name == 'task_delete':
        db.begin()
        try:
            # Foreign keys cascade only task_assignees/task_customers; users and CRM customers remain untouched.
            db.q('DELETE FROM tasks WHERE id=%s', [task_id])
            db.commit()
        except Exception:
            db.rollback()
            raise
        raise Redirect('/?page=tasks')
    if action_name == 'task_status':
        if manager or not db.one('SELECT task_id FROM task_assignees WHERE task_id=%s AND user_id=%s', [task_id, u['id']]):
            raise AppError('Only an assigned user can update this task status.')
        status_label = (request.form.get('status') or '').strip()
        if status_label not in TASK_STATUS_VALUES:
            raise AppError('Choose Pending, Hold or Complete.')
        db.q('UPDATE tasks SET status=%s WHERE id=%s', [TASK_STATUS_VALUES[status_label], task_id])
        raise Redirect('/?page=task&id=%d' % task_id)
    return False

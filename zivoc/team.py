import json
import re
import threading
import time
from urllib.parse import quote

import requests

from . import config, db
from . import avatars
from .core import AppError, hash_password


DEFAULT_PASSWORD = 'Apple@123'
ROLE_MAP = {'salesman': 'salesman', 'freelancer': 'freelancer', 'fabricator': 'fabricator', 'dsh-finance': 'finance', 'dsh-hr': 'hr', 'dsh-admin': 'admin'}
EMPLOYMENT_TYPE_BY_ROLE = {'salesman': 'Salesman', 'freelancer': 'Freelancer', 'fabricator': 'Fabricator', 'finance': 'DSH-Finance', 'hr': 'DSH-HR', 'admin': 'DSH-Admin'}
ROLE_CHOICES = [('salesman', 'Salesman'), ('freelancer', 'Freelancer'), ('fabricator', 'Fabricator'), ('finance', 'Finance'), ('hr', 'HR'), ('admin', 'Admin')]
DEFAULT_GENDERS = ['Male', 'Female', 'Other']
_state = {'last': 0.0}
_options = {'at': 0.0, 'data': None}
_lock = threading.Lock()


def _clean_email(*values):
    for value in values:
        text = str(value or '').strip().lower()
        if re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', text):
            return text[:190]
    return ''


def _fetch():
    token = config.ERP_TOKEN
    if not token:
        return None, 'ERP token is not configured.'
    fields = ['name', 'employee_name', 'employment_type', 'status', 'company_email', 'personal_email', 'prefered_email', 'cell_number', 'image']
    try:
        response = requests.get(config.ERP_BASE_URL + '/api/resource/Employee', params={'fields': json.dumps(fields), 'limit_page_length': 5000},
                                headers={'Authorization': 'token ' + token, 'Accept': 'application/json'}, timeout=(10, 30))
        data = response.json()
    except (requests.RequestException, ValueError):
        return None, 'Employees could not be loaded from ERP.'
    if response.status_code != 200 or not isinstance(data, dict) or not isinstance(data.get('data'), list):
        return None, 'Employees could not be loaded from ERP.'
    return data['data'], ''


def _sync_avatar(code, item):
    try:
        record = db.one('SELECT * FROM users WHERE employee_id=%s', [code])
        if record:
            avatars.pull(record, item.get('image'))
    except Exception:
        pass


def sync_team(force=True):
    with _lock:
        if not force and time.time() - _state['last'] < 60:
            return {'added': 0, 'updated': 0, 'error': ''}
        _state['last'] = time.time()
        employees, error = _fetch()
        if employees is None:
            return {'added': 0, 'updated': 0, 'error': error}
        added = updated = 0
        seen = {str(item.get('name') or '').strip()[:60] for item in employees}
        default_hash = None
        for item in employees:
            role = ROLE_MAP.get(str(item.get('employment_type') or '').strip().lower())
            code = str(item.get('name') or '').strip()[:60]
            if not role or not code:
                continue
            name = (str(item.get('employee_name') or '').strip() or code)[:120]
            mobile = re.sub(r'[^0-9]', '', str(item.get('cell_number') or ''))[:30]
            username = (mobile or code.lower().replace(' ', '-'))[:80]
            active = 1 if str(item.get('status') or '').strip().lower() == 'active' else 0
            email = _clean_email(item.get('company_email'), item.get('personal_email'), item.get('prefered_email'))
            record = db.one('SELECT * FROM users WHERE employee_id=%s', [code]) or db.one('SELECT * FROM users WHERE username=%s', [username])
            if email:
                taken = db.one('SELECT id FROM users WHERE email=%s', [email])
                if taken and (not record or int(taken['id']) != int(record['id'])):
                    email = ''
            if not email:
                email = username + '@employee.zivoc.invalid'
            if record:
                db.q("UPDATE users SET employee_id=%s,name=%s,role=IF(role='superadmin','superadmin',%s)" + (',active=0' if not active else '') + ' WHERE id=%s', [code, name, role, record['id']])
                updated += 1
                _sync_avatar(code, item)
            else:
                if default_hash is None:
                    default_hash = hash_password(DEFAULT_PASSWORD)
                db.q('INSERT INTO users(name,username,email,password,role,monthly_target,commission_rate,active,employee_id) VALUES (%s,%s,%s,%s,%s,0,0,%s,%s)',
                     [name, username, email, default_hash, role, active, code])
                added += 1
                _sync_avatar(code, item)
        if seen:
            marks = ','.join(['%s'] * len(seen))
            db.q("UPDATE users SET active=0 WHERE employee_id IS NOT NULL AND employee_id<>'' AND employee_id NOT IN (" + marks + ")", list(seen))
        return {'added': added, 'updated': updated, 'error': ''}
def _headers():
    return {'Authorization': 'token ' + config.ERP_TOKEN, 'Accept': 'application/json'}


def _names(doctype):
    try:
        response = requests.get(config.ERP_BASE_URL + '/api/resource/' + quote(doctype), params={'limit_page_length': 100}, headers=_headers(), timeout=(5, 15))
        data = response.json()
        if response.status_code == 200 and isinstance(data, dict) and isinstance(data.get('data'), list):
            return [str(item.get('name')) for item in data['data'] if item.get('name')]
    except (requests.RequestException, ValueError):
        pass
    return []


def employee_options():
    if not config.ERP_TOKEN:
        return {'genders': DEFAULT_GENDERS, 'companies': []}
    if _options['data'] is None or time.time() - _options['at'] > 300:
        companies = _names('Company')
        data = {'genders': _names('Gender') or DEFAULT_GENDERS, 'companies': companies}
        if not companies:
            return data
        _options['data'] = data
        _options['at'] = time.time()
    return _options['data']


def _erp_error(response):
    try:
        data = response.json()
    except ValueError:
        data = {}
    raw = data.get('_server_messages') if isinstance(data, dict) else None
    if raw:
        try:
            parts = []
            for entry in json.loads(raw):
                item = json.loads(entry) if isinstance(entry, str) else entry
                parts.append(str(item.get('message', '')))
            text = re.sub(r'<[^>]+>', ' ', ' '.join(parts))
            text = re.sub(r'\s+', ' ', text).strip()
            if text:
                return text[:300]
        except (ValueError, AttributeError, TypeError):
            pass
    return 'ERP rejected the employee (HTTP %d).' % response.status_code


def _ensure_employment_type(name):
    base = config.ERP_BASE_URL + '/api/resource/Employment Type'
    if requests.get(base + '/' + quote(name), headers=_headers(), timeout=(5, 15)).status_code == 200:
        return
    response = requests.post(base, json={'employee_type_name': name}, headers=_headers(), timeout=(5, 15))
    if response.status_code not in (200, 201):
        raise AppError(_erp_error(response))


def create_employee(name, phone, email, role, gender, birth, joining, company):
    if not config.ERP_TOKEN or not config.ERP_BASE_URL:
        raise AppError('ERP is not configured.')
    employment_type = EMPLOYMENT_TYPE_BY_ROLE[role]
    payload = {'doctype': 'Employee', 'naming_series': 'HR-EMP-', 'first_name': name, 'gender': gender, 'date_of_birth': birth,
               'date_of_joining': joining, 'company': company, 'status': 'Active', 'employment_type': employment_type,
               'cell_number': phone, 'personal_email': email}
    try:
        _ensure_employment_type(employment_type)
        response = requests.post(config.ERP_BASE_URL + '/api/resource/Employee', json=payload, headers=_headers(), timeout=(5, 30))
    except requests.RequestException:
        raise AppError('Could not reach ERP. Please try again.')
    if response.status_code not in (200, 201):
        raise AppError(_erp_error(response))
    try:
        code = str((response.json().get('data') or {}).get('name') or '')
    except ValueError:
        code = ''
    return code, sync_team(force=True)


def delete_erp_employee(code):
    if not code or not config.ERP_TOKEN or not config.ERP_BASE_URL:
        return
    try:
        response = requests.delete(config.ERP_BASE_URL + '/api/resource/Employee/' + quote(code), headers=_headers(), timeout=(5, 30))
    except requests.RequestException:
        raise AppError('Could not reach ERP. Please try again.')
    if response.status_code not in (200, 202, 204, 404):
        raise AppError(_erp_error(response) + ' Disable the account instead if it cannot be deleted.')

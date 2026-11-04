import re
import secrets

from . import config, db
from .core import AppError, files, now
from .helpers import require_admin, required, to_int, val
from .uploads import image_info, read_upload
from .workflow import wf_date

IMAGE_TYPES = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp'}
NUMBER_RE = re.compile(r'^[A-Z0-9 \-]{4,20}$')


def vehicle_options():
    return db.rows('SELECT id,name,brand,vehicle_number FROM vehicles ORDER BY name,vehicle_number')


def _image():
    limit = 3 * 1024 * 1024
    data = read_upload(files().get('image'), limit)
    if data is None:
        return None
    if not data or len(data) > limit:
        raise AppError('Vehicle image must be below 3 MB.')
    info = image_info(data)
    if not info or info[0] not in IMAGE_TYPES or info[1] > 6000 or info[2] > 6000:
        raise AppError('Use a valid JPG, PNG or WebP image.')
    name = secrets.token_hex(24) + '.' + IMAGE_TYPES[info[0]]
    config.VEHICLE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with open(config.VEHICLE_DIR / name, 'wb') as handle:
            handle.write(data)
    except OSError:
        raise AppError('Unable to save vehicle image.')
    return name


def _remove_image(name):
    if not name:
        return
    try:
        (config.VEHICLE_DIR / name).unlink()
    except OSError:
        pass


def vehicle_action(action, u):
    if action != 'vehicle_save':
        return False
    require_admin(u)
    vehicle_id = to_int(val('vehicle_id')) or 0
    existing = None
    if vehicle_id:
        existing = db.one('SELECT id,image FROM vehicles WHERE id=%s', [vehicle_id])
        if not existing:
            raise AppError('Vehicle unavailable.')
    name = required('name', 150)
    brand = required('brand', 100)
    year = to_int(val('mfg_year'))
    if year < 1980 or year > now().year + 1:
        raise AppError('Enter a valid manufacturing year.')
    fitness = wf_date(required('fitness_expiry', 10))
    ins_from = wf_date(required('insurance_date', 10))
    ins_to = wf_date(required('insurance_expiry', 10))
    if ins_to < ins_from:
        raise AppError('Insurance expiry must be after the insurance date.')
    number = required('vehicle_number', 20).upper()
    if not NUMBER_RE.match(number):
        raise AppError('Enter a valid vehicle number.')
    clash = db.one('SELECT id FROM vehicles WHERE vehicle_number=%s AND id<>%s', [number, vehicle_id])
    if clash:
        raise AppError('A vehicle with this number already exists.')
    image = _image()
    if existing:
        if image:
            db.q('UPDATE vehicles SET name=%s,brand=%s,mfg_year=%s,fitness_expiry=%s,insurance_date=%s,insurance_expiry=%s,vehicle_number=%s,image=%s,updated_by=%s,updated_at=NOW() WHERE id=%s',
                 [name, brand, year, fitness, ins_from, ins_to, number, image, u['id'], vehicle_id])
            _remove_image(existing['image'])
        else:
            db.q('UPDATE vehicles SET name=%s,brand=%s,mfg_year=%s,fitness_expiry=%s,insurance_date=%s,insurance_expiry=%s,vehicle_number=%s,updated_by=%s,updated_at=NOW() WHERE id=%s',
                 [name, brand, year, fitness, ins_from, ins_to, number, u['id'], vehicle_id])
        db.q("UPDATE delivery_schedules SET vehicle_number=%s WHERE vehicle_id=%s", [number, vehicle_id])
    else:
        db.q('INSERT INTO vehicles(name,brand,image,mfg_year,fitness_expiry,insurance_date,insurance_expiry,vehicle_number,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
             [name, brand, image, year, fitness, ins_from, ins_to, number, u['id']])
    return True


def ctx_vehicles(u):
    if u['role'] != 'admin':
        return {'vehicles': []}
    rows = db.rows('SELECT v.*,c.name creator,m.name editor FROM vehicles v LEFT JOIN users c ON c.id=v.created_by LEFT JOIN users m ON m.id=v.updated_by ORDER BY v.id DESC')
    now_day = now().date().toordinal()
    soon = now_day + 30
    for row in rows:
        for key in ('fitness_expiry', 'insurance_expiry'):
            day = row[key].toordinal() if hasattr(row[key], 'toordinal') else now_day
            row[key + '_state'] = 'bad' if day < now_day else ('warn' if day <= soon else '')
    return {'vehicles': rows}

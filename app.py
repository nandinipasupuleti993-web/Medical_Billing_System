import os, sqlite3, secrets
from datetime import datetime
from functools import wraps
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, g
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.environ.get('DATABASE_PATH', os.path.join(BASE_DIR, 'instance', 'medibill.db'))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get('SECRET_KEY', 'change-this-development-secret-before-deployment'), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')

SCHEMA = '''
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','staff')),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','disabled')),
 phone TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patients (
 id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, phone TEXT NOT NULL,
 age INTEGER, gender TEXT, address TEXT, notes TEXT, created_by INTEGER REFERENCES users(id),
 account_password_hash TEXT, account_status TEXT NOT NULL DEFAULT 'not_requested'
 CHECK(account_status IN ('not_requested','pending','approved','rejected','disabled')),
 account_requested_at TEXT, account_approved_at TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patients_phone ON patients(phone);
CREATE TABLE IF NOT EXISTS services (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, category TEXT,
 description TEXT, price REAL NOT NULL CHECK(price>=0), active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
 id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_no TEXT NOT NULL UNIQUE,
 patient_id INTEGER NOT NULL REFERENCES patients(id), staff_id INTEGER NOT NULL REFERENCES users(id),
 subtotal REAL NOT NULL, discount_type TEXT NOT NULL DEFAULT 'none', discount_value REAL NOT NULL DEFAULT 0,
 discount_amount REAL NOT NULL DEFAULT 0, total REAL NOT NULL, paid REAL NOT NULL DEFAULT 0,
 status TEXT NOT NULL DEFAULT 'unpaid', notes TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoice_items (
 id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
 service_id INTEGER REFERENCES services(id), service_name TEXT NOT NULL, quantity INTEGER NOT NULL,
 unit_price REAL NOT NULL, line_total REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
 id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 staff_id INTEGER NOT NULL REFERENCES users(id), amount REAL NOT NULL CHECK(amount>0),
 method TEXT NOT NULL, reference TEXT, notes TEXT, paid_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_patient ON invoices(patient_id);
CREATE INDEX IF NOT EXISTS idx_invoices_staff ON invoices(staff_id);
CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_id);
'''

def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db

@app.teardown_appcontext
def close_db(_error=None):
    conn = g.pop('db', None)
    if conn is not None: conn.close()

def now(): return datetime.now().strftime('%Y-%m-%d %H:%M:%S')
def money(value): return float(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    if not conn.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
        conn.execute('INSERT INTO users(full_name,username,password_hash,role,status,created_at) VALUES(?,?,?,?,?,?)',
                     ('System Administrator','admin',generate_password_hash(os.environ.get('ADMIN_PASSWORD','admin123')),'admin','approved',now()))
    if conn.execute('SELECT COUNT(*) FROM services').fetchone()[0] == 0:
        samples=[('General Consultation','Consultation','General physician consultation',500),('Complete Blood Count','Laboratory','CBC blood test',450),('Blood Sugar Test','Laboratory','Fasting or random blood sugar',150),('X-Ray','Imaging','Basic X-ray service',800),('ECG','Diagnostic','Electrocardiogram',350)]
        conn.executemany('INSERT INTO services(name,category,description,price,created_at) VALUES(?,?,?,?,?)',[(a,b,c,d,now()) for a,b,c,d in samples])
    conn.commit(); conn.close()

with app.app_context(): init_db()

def current_user():
    if 'user_id' in session: return db().execute('SELECT * FROM users WHERE id=?',(session['user_id'],)).fetchone()
    return None

def current_patient():
    if 'patient_id' in session: return db().execute('SELECT * FROM patients WHERE id=?',(session['patient_id'],)).fetchone()
    return None

def user_required(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        u=current_user()
        if not u: flash('Please log in first.','warning'); return redirect(url_for('login'))
        if u['status']!='approved': session.clear(); flash('Your staff access is not active.','danger'); return redirect(url_for('login'))
        return fn(*a,**kw)
    return wrapped

def role_required(role):
    def deco(fn):
        @wraps(fn)
        def wrapped(*a,**kw):
            u=current_user()
            if not u: flash('Please log in first.','warning'); return redirect(url_for('login'))
            if u['status']!='approved' or u['role']!=role: abort(403)
            return fn(*a,**kw)
        return wrapped
    return deco

def patient_required(fn):
    @wraps(fn)
    def wrapped(*a,**kw):
        p=current_patient()
        if not p: flash('Please log in to view your billing report.','warning'); return redirect(url_for('patient_login'))
        if p['account_status']!='approved': session.pop('patient_id',None); flash('Patient access is not active.','danger'); return redirect(url_for('patient_login'))
        return fn(*a,**kw)
    return wrapped

def parse_decimal(value, field, minimum=0):
    try: n=Decimal(str(value).strip())
    except (InvalidOperation,ValueError): raise ValueError(f'Enter a valid {field}.')
    if not n.is_finite() or n < Decimal(str(minimum)): raise ValueError(f'{field.title()} must be at least {minimum}.')
    return money(n)

def invoice_status(total,paid):
    if paid >= total - 0.005: return 'paid'
    if paid > 0: return 'partial'
    return 'unpaid'

@app.context_processor
def inject_globals(): return {'logged_user':current_user(),'logged_patient':current_patient(),'currency':'₹'}

@app.route('/')
def home():
    if current_user(): return redirect(url_for('admin_dashboard' if current_user()['role']=='admin' else 'staff_dashboard'))
    if current_patient(): return redirect(url_for('patient_dashboard'))
    return render_template('home.html')

@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        username=request.form.get('username','').strip().lower(); password=request.form.get('password','')
        u=db().execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
        if not u or not check_password_hash(u['password_hash'],password): flash('Invalid username or password.','danger')
        elif u['status']=='pending': flash('Your staff registration is awaiting administrator approval.','warning')
        elif u['status']!='approved': flash('This staff account is not active. Contact the administrator.','danger')
        else:
            session.clear(); session['user_id']=u['id']; flash(f'Welcome, {u["full_name"]}.','success')
            return redirect(url_for('admin_dashboard' if u['role']=='admin' else 'staff_dashboard'))
    return render_template('login.html')

@app.route('/register/staff',methods=['GET','POST'])
def staff_register():
    if request.method=='POST':
        name=request.form.get('full_name','').strip(); username=request.form.get('username','').strip().lower(); phone=request.form.get('phone','').strip(); password=request.form.get('password','')
        if not name or not username or len(password)<8: flash('Enter your name, username and a password of at least 8 characters.','danger')
        else:
            try:
                db().execute('INSERT INTO users(full_name,username,password_hash,role,status,phone,created_at) VALUES(?,?,?,?,?,?,?)',(name,username,generate_password_hash(password),'staff','pending',phone,now())); db().commit(); flash('Staff request submitted. You can log in after admin approval.','success'); return redirect(url_for('login'))
            except sqlite3.IntegrityError: flash('That username is already registered.','danger')
    return render_template('staff_register.html')

@app.route('/patient/login',methods=['GET','POST'])
def patient_login():
    if request.method=='POST':
        name=request.form.get('full_name','').strip(); phone=request.form.get('phone','').strip(); password=request.form.get('password','')
        rows=db().execute('SELECT * FROM patients WHERE phone=? AND lower(full_name)=lower(?) AND account_password_hash IS NOT NULL ORDER BY id',(phone,name)).fetchall()
        p=next((x for x in rows if check_password_hash(x['account_password_hash'],password)),None)
        if p and p['account_status']=='approved': session.clear(); session['patient_id']=p['id']; flash('Welcome to your private billing portal.','success'); return redirect(url_for('patient_dashboard'))
        if p and p['account_status']=='pending': flash('Your access request is pending staff approval.','warning')
        elif p and p['account_status']!='approved': flash('Your patient access is not active. Contact the clinic.','danger')
        else: flash('Details not found or password is incorrect. Register for access after your bill is created.','danger')
    return render_template('patient_login.html')

@app.route('/patient/request',methods=['GET','POST'])
def patient_request():
    if request.method=='POST':
        name=request.form.get('full_name','').strip(); phone=request.form.get('phone','').strip(); bill_no=request.form.get('bill_no','').strip(); password=request.form.get('password','')
        if not name or not phone or len(password)<8 or not bill_no: flash('Complete all fields. Password must contain at least 8 characters.','danger')
        else:
            p=db().execute('''SELECT p.* FROM patients p JOIN invoices i ON i.patient_id=p.id WHERE p.phone=? AND lower(p.full_name)=lower(?) AND i.invoice_no=?''',(phone,name,bill_no)).fetchone()
            if not p: flash('We could not match these details to an issued bill. Please contact billing staff.','danger')
            elif p['account_status']=='approved': flash('Patient portal is already approved. Please log in.','info')
            elif p['account_status']=='pending': flash('Your access request is already waiting for staff approval.','warning')
            else:
                db().execute("UPDATE patients SET account_password_hash=?,account_status='pending',account_requested_at=? WHERE id=?",(generate_password_hash(password),now(),p['id'])); db().commit(); flash('Access request sent. You cannot view bills until staff approves your request.','success'); return redirect(url_for('patient_login'))
    return render_template('patient_request.html')

@app.route('/logout')
def logout(): session.clear(); flash('You have been logged out.','success'); return redirect(url_for('home'))

# Admin portal
@app.route('/admin')
@role_required('admin')
def admin_dashboard():
    c=db(); stats={
      'staff':c.execute("SELECT COUNT(*) FROM users WHERE role='staff'").fetchone()[0],
      'pending_staff':c.execute("SELECT COUNT(*) FROM users WHERE role='staff' AND status='pending'").fetchone()[0],
      'patients':c.execute('SELECT COUNT(*) FROM patients').fetchone()[0],
      'pending_patients':c.execute("SELECT COUNT(*) FROM patients WHERE account_status='pending'").fetchone()[0],
      'invoices':c.execute('SELECT COUNT(*) FROM invoices').fetchone()[0],
      'revenue':c.execute('SELECT COALESCE(SUM(paid),0) FROM invoices').fetchone()[0],
      'outstanding':c.execute('SELECT COALESCE(SUM(total-paid),0) FROM invoices').fetchone()[0]}
    recent=c.execute('''SELECT i.*,p.full_name patient_name,u.full_name staff_name FROM invoices i JOIN patients p ON p.id=i.patient_id JOIN users u ON u.id=i.staff_id ORDER BY i.id DESC LIMIT 8''').fetchall()
    return render_template('admin_dashboard.html',stats=stats,recent=recent)

@app.route('/admin/staff')
@role_required('admin')
def admin_staff(): return render_template('admin_staff.html',staff=db().execute("SELECT * FROM users WHERE role='staff' ORDER BY created_at DESC").fetchall())

@app.route('/admin/staff/<int:user_id>/status',methods=['POST'])
@role_required('admin')
def staff_status(user_id):
    status=request.form.get('status')
    if status not in ('approved','rejected','disabled'): abort(400)
    db().execute("UPDATE users SET status=? WHERE id=? AND role='staff'",(status,user_id)); db().commit(); flash('Staff account status updated.','success'); return redirect(url_for('admin_staff'))

@app.route('/admin/patient-requests')
@role_required('admin')
def patient_requests(): return render_template('patient_requests.html',patients=db().execute("SELECT * FROM patients WHERE account_status IN ('pending','rejected','disabled') ORDER BY account_requested_at DESC").fetchall())

@app.route('/admin/patients/<int:patient_id>/status',methods=['POST'])
@role_required('admin')
def patient_status(patient_id):
    status=request.form.get('status')
    if status not in ('approved','rejected','disabled'): abort(400)
    db().execute('UPDATE patients SET account_status=?,account_approved_at=? WHERE id=?',(status,now() if status=='approved' else None,patient_id)); db().commit(); flash('Patient portal access updated.','success'); return redirect(url_for('patient_requests'))

@app.route('/admin/services',methods=['GET','POST'])
@role_required('admin')
def services():
    if request.method=='POST':
        name=request.form.get('name','').strip(); category=request.form.get('category','').strip(); desc=request.form.get('description','').strip()
        try: price=parse_decimal(request.form.get('price',''),'service price')
        except ValueError as e: flash(str(e),'danger'); return redirect(url_for('services'))
        if not name: flash('Service name is required.','danger')
        else:
            try: db().execute('INSERT INTO services(name,category,description,price,created_at) VALUES(?,?,?,?,?)',(name,category,desc,price,now())); db().commit(); flash('Service added.','success')
            except sqlite3.IntegrityError: flash('A service with that name already exists.','danger')
        return redirect(url_for('services'))
    return render_template('services.html',services=db().execute('SELECT * FROM services ORDER BY active DESC,name').fetchall())

@app.route('/admin/services/<int:service_id>/edit',methods=['POST'])
@role_required('admin')
def edit_service(service_id):
    name=request.form.get('name','').strip(); category=request.form.get('category','').strip(); description=request.form.get('description','').strip()
    try: price=parse_decimal(request.form.get('price',''),'service price',0)
    except ValueError as e: flash(str(e),'danger'); return redirect(url_for('services'))
    if not name: flash('Service name is required.','danger')
    else:
        try: db().execute('UPDATE services SET name=?,category=?,description=?,price=? WHERE id=?',(name,category,description,price,service_id)); db().commit(); flash('Service updated.','success')
        except sqlite3.IntegrityError: flash('Another service already uses that name.','danger')
    return redirect(url_for('services'))

@app.route('/admin/services/<int:service_id>/toggle',methods=['POST'])
@role_required('admin')
def toggle_service(service_id):
    db().execute('UPDATE services SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?',(service_id,)); db().commit(); flash('Service availability updated.','success'); return redirect(url_for('services'))

@app.route('/admin/invoices')
@role_required('admin')
def admin_invoices():
    rows=db().execute('''SELECT i.*,p.full_name patient_name,p.phone patient_phone,u.full_name staff_name FROM invoices i JOIN patients p ON p.id=i.patient_id JOIN users u ON u.id=i.staff_id ORDER BY i.id DESC''').fetchall()
    return render_template('invoices.html',invoices=rows,admin_view=True)

@app.route('/admin/patients')
@role_required('admin')
def admin_patients(): return render_template('admin_patients.html',patients=db().execute('''SELECT p.*,u.full_name staff_name FROM patients p LEFT JOIN users u ON u.id=p.created_by ORDER BY p.id DESC''').fetchall())

@app.route('/staff/patient-requests')
@role_required('staff')
def staff_patient_requests():
    u=current_user()
    rows=db().execute("SELECT * FROM patients WHERE created_by=? AND account_status IN ('pending','rejected','disabled') ORDER BY account_requested_at DESC",(u['id'],)).fetchall()
    return render_template('staff_patient_requests.html',patients=rows)

@app.route('/staff/patients/<int:patient_id>/portal-status',methods=['POST'])
@role_required('staff')
def staff_patient_status(patient_id):
    u=current_user(); status=request.form.get('status')
    if status not in ('approved','rejected','disabled'): abort(400)
    cur=db().execute('UPDATE patients SET account_status=?,account_approved_at=? WHERE id=? AND created_by=?',(status,now() if status=='approved' else None,patient_id,u['id']))
    if cur.rowcount==0: abort(404)
    db().commit(); flash('Patient portal request updated.','success'); return redirect(url_for('staff_patient_requests'))

# Staff portal
@app.route('/staff')
@role_required('staff')
def staff_dashboard():
    u=current_user(); c=db(); stats={'patients':c.execute('SELECT COUNT(*) FROM patients WHERE created_by=?',(u['id'],)).fetchone()[0], 'invoices':c.execute('SELECT COUNT(*) FROM invoices WHERE staff_id=?',(u['id'],)).fetchone()[0], 'paid':c.execute('SELECT COALESCE(SUM(paid),0) FROM invoices WHERE staff_id=?',(u['id'],)).fetchone()[0], 'due':c.execute('SELECT COALESCE(SUM(total-paid),0) FROM invoices WHERE staff_id=?',(u['id'],)).fetchone()[0]}
    recent=c.execute('''SELECT i.*,p.full_name patient_name FROM invoices i JOIN patients p ON p.id=i.patient_id WHERE i.staff_id=? ORDER BY i.id DESC LIMIT 8''',(u['id'],)).fetchall()
    return render_template('staff_dashboard.html',stats=stats,recent=recent)

@app.route('/staff/patients',methods=['GET','POST'])
@role_required('staff')
def staff_patients():
    u=current_user()
    if request.method=='POST':
        name=request.form.get('full_name','').strip(); phone=request.form.get('phone','').strip(); age=request.form.get('age') or None; gender=request.form.get('gender',''); address=request.form.get('address','').strip(); notes=request.form.get('notes','').strip()
        if not name or not phone: flash('Patient name and phone are required.','danger')
        elif db().execute('SELECT 1 FROM patients WHERE phone=? LIMIT 1',(phone,)).fetchone(): flash('A patient with this phone number already exists. Ask the administrator to review the existing record before creating a duplicate.','warning')
        else:
            try:
                age_num=int(age) if age else None
                if age_num is not None and not 0<=age_num<=120: raise ValueError()
                db().execute('INSERT INTO patients(full_name,phone,age,gender,address,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)',(name,phone,age_num,gender,address,notes,u['id'],now())); db().commit(); flash('Patient record added.','success')
            except (ValueError,sqlite3.IntegrityError): flash('Please enter a valid patient age.','danger')
        return redirect(url_for('staff_patients'))
    patients=db().execute('SELECT * FROM patients WHERE created_by=? ORDER BY id DESC',(u['id'],)).fetchall()
    return render_template('staff_patients.html',patients=patients)

@app.route('/staff/patients/<int:patient_id>/edit',methods=['POST'])
@role_required('staff')
def edit_patient(patient_id):
    u=current_user(); p=db().execute('SELECT * FROM patients WHERE id=? AND created_by=?',(patient_id,u['id'])).fetchone()
    if not p: abort(404)
    name=request.form.get('full_name','').strip(); phone=request.form.get('phone','').strip(); address=request.form.get('address','').strip(); notes=request.form.get('notes','').strip()
    if not name or not phone: flash('Name and phone are required.','danger')
    else: db().execute('UPDATE patients SET full_name=?,phone=?,address=?,notes=? WHERE id=?',(name,phone,address,notes,patient_id)); db().commit(); flash('Patient updated.','success')
    return redirect(url_for('staff_patients'))

@app.route('/staff/invoices/new',methods=['GET','POST'])
@role_required('staff')
def new_invoice():
    u=current_user(); c=db(); patients=c.execute('SELECT * FROM patients WHERE created_by=? ORDER BY full_name',(u['id'],)).fetchall(); service_rows=c.execute('SELECT * FROM services WHERE active=1 ORDER BY name').fetchall()
    if request.method=='POST':
        patient_id=request.form.get('patient_id',type=int); selected=request.form.getlist('service_id'); quantities=request.form.getlist('quantity'); discount_type=request.form.get('discount_type','none'); notes=request.form.get('notes','').strip()
        patient=c.execute('SELECT * FROM patients WHERE id=? AND created_by=?',(patient_id,u['id'])).fetchone()
        if not patient: flash('Select a patient assigned to your account.','danger'); return redirect(url_for('new_invoice'))
        if not selected: flash('Select at least one service.','danger'); return redirect(url_for('new_invoice'))
        items=[]; subtotal=0
        try:
            for sid in selected:
                service=c.execute('SELECT * FROM services WHERE id=? AND active=1',(int(sid),)).fetchone(); q=int(request.form.get(f'quantity_{sid}','1'))
                if not service or not 1<=q<=100: raise ValueError('Invalid service or quantity.')
                line=money(service['price']*q); subtotal=money(subtotal+line); items.append((service['id'],service['name'],q,service['price'],line))
            discount_value=parse_decimal(request.form.get('discount_value','0'),'discount',0)
            if discount_type=='percent':
                if discount_value>100: raise ValueError('Percentage discount cannot exceed 100%.')
                discount=money(subtotal*discount_value/100)
            elif discount_type=='fixed':
                if discount_value>subtotal: raise ValueError('Discount cannot exceed subtotal.')
                discount=discount_value
            else: discount_value=0; discount=0
            total=money(subtotal-discount); initial=parse_decimal(request.form.get('initial_payment','0'),'initial payment',0)
            if initial>total: raise ValueError('Initial payment cannot exceed the final bill amount.')
            invoice_no='MB-'+datetime.now().strftime('%y%m%d')+'-'+secrets.token_hex(3).upper()
            cur=c.execute('''INSERT INTO invoices(invoice_no,patient_id,staff_id,subtotal,discount_type,discount_value,discount_amount,total,paid,status,notes,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(invoice_no,patient_id,u['id'],subtotal,discount_type,discount_value,discount,total,initial,invoice_status(total,initial),notes,now()))
            iid=cur.lastrowid
            c.executemany('INSERT INTO invoice_items(invoice_id,service_id,service_name,quantity,unit_price,line_total) VALUES(?,?,?,?,?,?)',[(iid,*x) for x in items])
            if initial>0: c.execute('INSERT INTO payments(invoice_id,staff_id,amount,method,reference,notes,paid_at) VALUES(?,?,?,?,?,?,?)',(iid,u['id'],initial,request.form.get('payment_method','Cash'),request.form.get('reference','').strip(),'Initial payment',now()))
            c.commit(); flash(f'Invoice {invoice_no} created successfully.','success'); return redirect(url_for('invoice_detail',invoice_id=iid))
        except (ValueError,InvalidOperation,sqlite3.Error) as e: c.rollback(); flash(str(e) or 'Unable to create invoice.','danger')
    return render_template('new_invoice.html',patients=patients,services=service_rows)

@app.route('/staff/invoices')
@role_required('staff')
def staff_invoices():
    rows=db().execute('''SELECT i.*,p.full_name patient_name,p.phone patient_phone FROM invoices i JOIN patients p ON p.id=i.patient_id WHERE i.staff_id=? ORDER BY i.id DESC''',(current_user()['id'],)).fetchall()
    return render_template('invoices.html',invoices=rows,admin_view=False)

@app.route('/invoices/<int:invoice_id>')
@user_required
def invoice_detail(invoice_id):
    u=current_user(); c=db(); sql='''SELECT i.*,p.full_name patient_name,p.phone patient_phone,p.age,p.gender,u.full_name staff_name FROM invoices i JOIN patients p ON p.id=i.patient_id JOIN users u ON u.id=i.staff_id WHERE i.id=?'''; inv=c.execute(sql,(invoice_id,)).fetchone()
    if not inv: abort(404)
    if u['role']=='staff' and inv['staff_id']!=u['id']: abort(403)
    items=c.execute('SELECT * FROM invoice_items WHERE invoice_id=?',(invoice_id,)).fetchall(); payments=c.execute('''SELECT pay.*,u.full_name staff_name FROM payments pay JOIN users u ON u.id=pay.staff_id WHERE pay.invoice_id=? ORDER BY pay.id''',(invoice_id,)).fetchall()
    return render_template('invoice_detail.html',invoice=inv,items=items,payments=payments,can_pay=(u['role']=='staff' and inv['staff_id']==u['id']),admin_view=(u['role']=='admin'))

@app.route('/staff/invoices/<int:invoice_id>/payment',methods=['POST'])
@role_required('staff')
def record_payment(invoice_id):
    c=db(); u=current_user(); inv=c.execute('SELECT * FROM invoices WHERE id=? AND staff_id=?',(invoice_id,u['id'])).fetchone()
    if not inv: abort(404)
    try:
        amount=parse_decimal(request.form.get('amount',''),'payment amount',0.01); due=money(inv['total']-inv['paid'])
        if amount>due: raise ValueError(f'Payment cannot exceed outstanding balance of ₹{due:.2f}.')
        method=request.form.get('method','Cash')
        if method not in ('Cash','UPI','Card','Bank Transfer'): raise ValueError('Select a valid payment method.')
        c.execute('INSERT INTO payments(invoice_id,staff_id,amount,method,reference,notes,paid_at) VALUES(?,?,?,?,?,?,?)',(invoice_id,u['id'],amount,method,request.form.get('reference','').strip(),request.form.get('notes','').strip(),now()))
        paid=money(inv['paid']+amount); c.execute('UPDATE invoices SET paid=?,status=? WHERE id=?',(paid,invoice_status(inv['total'],paid),invoice_id)); c.commit(); flash('Payment recorded and balance updated.','success')
    except (ValueError,sqlite3.Error) as e: c.rollback(); flash(str(e),'danger')
    return redirect(url_for('invoice_detail',invoice_id=invoice_id))

# Patient portal - approved patients only
@app.route('/patient/dashboard')
@patient_required
def patient_dashboard():
    p=current_patient(); c=db(); invoices=c.execute('SELECT * FROM invoices WHERE patient_id=? ORDER BY id DESC',(p['id'],)).fetchall()
    totals=c.execute('SELECT COALESCE(SUM(total),0) total,COALESCE(SUM(paid),0) paid FROM invoices WHERE patient_id=?',(p['id'],)).fetchone()
    return render_template('patient_dashboard.html',patient=p,invoices=invoices,totals=totals)

@app.route('/patient/invoices/<int:invoice_id>')
@patient_required
def patient_invoice(invoice_id):
    p=current_patient(); c=db(); inv=c.execute('''SELECT i.*,p.full_name patient_name,p.phone patient_phone,u.full_name staff_name FROM invoices i JOIN patients p ON p.id=i.patient_id JOIN users u ON u.id=i.staff_id WHERE i.id=? AND i.patient_id=?''',(invoice_id,p['id'])).fetchone()
    if not inv: abort(404)
    items=c.execute('SELECT * FROM invoice_items WHERE invoice_id=?',(invoice_id,)).fetchall(); payments=c.execute('SELECT amount,method,reference,paid_at FROM payments WHERE invoice_id=? ORDER BY id',(invoice_id,)).fetchall()
    return render_template('patient_invoice.html',invoice=inv,items=items,payments=payments)

@app.errorhandler(403)
def forbidden(_): return render_template('error.html',code=403,message='You do not have permission to access this page.'),403
@app.errorhandler(404)
def not_found(_): return render_template('error.html',code=404,message='The requested record or page was not found.'),404

if __name__=='__main__':
    app.run(host='127.0.0.1',port=int(os.environ.get('PORT',5000)),debug=os.environ.get('FLASK_DEBUG')=='1')

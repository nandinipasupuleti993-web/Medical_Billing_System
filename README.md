# MediBill — Medical Billing System

A Flask + SQLite medical billing application based on the supplied Medical Billing System project report, expanded with approval-controlled staff and patient portals.

## Included modules

### Admin
- Admin login and dashboard with clinic-wide billing totals.
- Review, approve, reject, disable and re-enable staff registrations.
- Review patient portal access requests (and approve/reject/disable access).
- Add services and prices; activate/deactivate services.
- View all patient records, all invoices, issuing staff, discounts, payment totals and outstanding balances.

### Staff
- Staff registration; accounts remain pending until admin approval.
- Patient creation and maintenance (staff sees patients assigned to their own account).
- Select an existing patient and active services to create an itemized invoice.
- Percentage or fixed discount, initial payment, and receipt generation.
- Record multiple later instalments using Cash, UPI, Card or Bank Transfer.
- View only invoices issued by the signed-in staff member.
- Approve/reject/disable portal access requests for patients assigned to that staff account.

### Patient
- Request portal access using the name, phone number, issued invoice number and a password.
- A patient cannot log in or view bills until the assigned staff member (or admin) approves access.
- Login requires full name, phone number and password.
- View only the invoices linked to the approved patient record, with itemized services, discounts, payment history and outstanding balances.
- Print personal billing reports.

## Run in VS Code (Windows PowerShell)

1. Extract the ZIP and open the `MediBill_Complete` folder in VS Code.
2. Open Terminal in that folder.
3. Run:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

4. Open `http://127.0.0.1:5000`.

## Demo admin credentials

- Username: `admin`
- Password: `admin123`

Change the default admin password before any shared/public deployment. Set `SECRET_KEY` and `ADMIN_PASSWORD` environment variables before first database initialization for a safer deployment. The admin account is seeded only when no admin exists.

## Typical demonstration sequence

1. Sign in as admin and approve staff registrations.
2. Sign in as approved staff; add a patient.
3. Create an invoice by selecting services, choosing a discount and entering an initial payment.
4. Open the invoice and record one or more later instalments.
5. Patient requests portal access using their exact name, phone number and invoice number.
6. Staff opens Patient approvals and approves that request.
7. Patient signs in and views only their own billing report.
8. Admin reviews all invoices, services, patient records and staff accounts.

## Database

SQLite database is created automatically at `instance/medibill.db`. Tables: `users`, `patients`, `services`, `invoices`, `invoice_items`, and `payments`. Foreign-key enforcement is enabled. Passwords are stored as Werkzeug password hashes.

## Important deployment and privacy notes

- SQLite is suitable for a local student demonstration. For a public multi-user deployment, use a persistent disk or managed database and configure backups; ephemeral hosting filesystems can lose SQLite data on restart/redeploy.
- Use HTTPS, a strong secret key, a changed admin password, secure backups, and a privacy review before storing real patient data. This academic demo is not a certified clinical or hospital information system.
- Patient request matching uses the existing patient name, phone number and invoice number as a basic demonstration check. Real clinics should add stronger identity verification and audit logging.
- The app uses server-side role and ownership checks; hiding a navigation link is not the only access-control mechanism.

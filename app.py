# server/app.py
import os
import secrets
import sqlite3
import json
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, request, jsonify, render_template_string, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename

app = Flask(__name__)
CORS(app)

# --- Configuration ---
SECRET_KEY = secrets.token_hex(32)
app.secret_key = SECRET_KEY
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = ":K}mN<$J577^|ub["  # CHANGE THIS!
DATABASE = os.path.join(os.path.dirname(__file__), 'licenses.db')
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER


def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with app.app_context():
        db = get_db()
        db.execute('''
            CREATE TABLE IF NOT EXISTS licenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT UNIQUE NOT NULL,
                email TEXT,
                status TEXT DEFAULT 'pending',
                hwid TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                activated_at TIMESTAMP,
                expires_at TIMESTAMP,
                notes TEXT
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS activation_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                license_key TEXT,
                email TEXT,
                hwid TEXT,
                receipt_filename TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'pending'
            )
        ''')
        db.commit()
    print("Database initialized.")


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth = request.authorization
        if not auth or auth.username != ADMIN_USERNAME or auth.password != ADMIN_PASSWORD:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


# ---------- PUBLIC API ----------
@app.route('/api/activate', methods=['POST'])
def activate_license():
    """Receive activation request – always sets status to pending."""
    license_key = request.form.get('license_key')
    email = request.form.get('email')
    hwid = request.form.get('hwid')
    receipt_file = request.files.get('receipt')

    if not license_key or not email or not hwid:
        return jsonify({"success": False, "message": "Missing required fields"}), 400

    receipt_filename = None
    if receipt_file:
        filename = secure_filename(f"{license_key}_{email}_{receipt_file.filename}")
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        receipt_file.save(filepath)
        receipt_filename = filename

    db = get_db()
    lic = db.execute('SELECT * FROM licenses WHERE key = ?', (license_key,)).fetchone()
    if not lic:
        # Auto‑create license entry if it doesn't exist (you should pre‑generate keys)
        db.execute('INSERT INTO licenses (key, email, status) VALUES (?, ?, ?)',
                   (license_key, email, 'pending'))
    else:
        db.execute('UPDATE licenses SET email = ?, status = ? WHERE key = ?',
                   (email, 'pending', license_key))

    db.execute('''
        INSERT INTO activation_requests (license_key, email, hwid, receipt_filename, status)
        VALUES (?, ?, ?, ?, 'pending')
    ''', (license_key, email, hwid, receipt_filename))
    db.commit()

    return jsonify({
        "success": True,
        "message": "Activation request received. You will be notified when approved."
    })


@app.route('/api/check_license', methods=['POST'])
def check_license():
    """Check if a license is valid (active and matching HWID)."""
    data = request.json
    license_key = data.get('license_key')
    hwid = data.get('hwid')
    db = get_db()
    lic = db.execute('SELECT * FROM licenses WHERE key = ?', (license_key,)).fetchone()
    if not lic:
        return jsonify({"valid": False, "reason": "not_found"})
    if lic['status'] == 'revoked':
        return jsonify({"valid": False, "reason": "revoked"})
    if lic['status'] == 'active' and lic['hwid'] != hwid:
        return jsonify({"valid": False, "reason": "hwid_mismatch"})
    if lic['expires_at'] and datetime.fromisoformat(lic['expires_at']) < datetime.now():
        return jsonify({"valid": False, "reason": "expired"})
    return jsonify({"valid": True})


# ---------- ADMIN PANEL (HTML) ----------
ADMIN_HTML = '''
<!DOCTYPE html>
<html>
<head>
    <title>PDF Notes Maker - License Admin</title>
    <style>
        body { font-family: 'Segoe UI', sans-serif; max-width: 1200px; margin: 0 auto; padding: 20px; background: #f5f5f5; }
        h1 { color: #333; }
        .section { background: white; margin: 20px 0; padding: 20px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
        table { width: 100%; border-collapse: collapse; margin-top: 15px; }
        th, td { padding: 10px; text-align: left; border-bottom: 1px solid #ddd; }
        th { background: #f0f0f0; }
        .btn { padding: 6px 12px; margin: 2px; border: none; border-radius: 4px; cursor: pointer; font-weight: bold; }
        .btn-primary { background: #0d6efd; color: white; }
        .btn-danger { background: #dc3545; color: white; }
        .btn-success { background: #198754; color: white; }
        .status-active { color: green; font-weight: bold; }
        .status-revoked { color: red; font-weight: bold; }
        .status-pending { color: orange; font-weight: bold; }
        code { background: #eee; padding: 2px 6px; border-radius: 4px; }
        input { padding: 8px; margin: 5px; border: 1px solid #ccc; border-radius: 4px; }
    </style>
</head>
<body>
    <h1>📄 PDF Notes Maker - License Administration</h1>

    <div class="section">
        <h2>Generate New License</h2>
        <form id="generateForm">
            <input type="email" id="email" placeholder="Customer Email (optional)" style="width: 250px;">
            <input type="number" id="duration" placeholder="Days" value="365" style="width: 100px;">
            <button type="submit" class="btn btn-primary">Generate Key</button>
        </form>
        <div id="generatedKey" style="margin-top: 15px; font-size: 18px;"></div>
    </div>

    <div class="section">
        <h2>Pending Activation Requests</h2>
        <table>
            <thead>
                <tr>
                    <th>ID</th>
                    <th>License Key</th>
                    <th>Email</th>
                    <th>HWID</th>
                    <th>Receipt</th>
                    <th>Created</th>
                    <th>Actions</th>
                </tr>
            </thead>
            <tbody id="requestsBody"></tbody>
        </table>
    </div>

    <div class="section">
        <h2>Manage Licenses</h2>
        <table>
            <thead>
                <tr>
                    <th>ID</th>
                    <th>License Key</th>
                    <th>Email</th>
                    <th>Status</th>
                    <th>HWID</th>
                    <th>Created</th>
                    <th>Expires</th>
                    <th>Actions</th>
                </tr>
            </thead>
            <tbody id="licensesBody"></tbody>
        </table>
    </div>

    <script>
        const ADMIN_AUTH = btoa('{{ admin_user }}:{{ admin_pass }}');

        async function loadRequests() {
            const resp = await fetch('/admin/requests', {
                headers: { 'Authorization': 'Basic ' + ADMIN_AUTH }
            });
            const requests = await resp.json();
            document.getElementById('requestsBody').innerHTML = requests.map(r => `
                <tr>
                    <td>${r.id}</td>
                    <td><code>${r.license_key}</code></td>
                    <td>${r.email}</td>
                    <td>${r.hwid}</td>
                    <td>${r.receipt_filename ? `<a href="/admin/receipt/${r.receipt_filename}" target="_blank">View</a>` : 'None'}</td>
                    <td>${r.created_at}</td>
                    <td>
                        <button class="btn btn-success" onclick="approveRequest(${r.id}, '${r.license_key}')">Approve</button>
                        <button class="btn btn-danger" onclick="rejectRequest(${r.id})">Reject</button>
                    </td>
                </tr>
            `).join('');
        }

        async function loadLicenses() {
            const resp = await fetch('/admin/licenses', {
                headers: { 'Authorization': 'Basic ' + ADMIN_AUTH }
            });
            const licenses = await resp.json();
            document.getElementById('licensesBody').innerHTML = licenses.map(l => `
                <tr>
                    <td>${l.id}</td>
                    <td><code>${l.key}</code></td>
                    <td>${l.email || '-'}</td>
                    <td class="status-${l.status}">${l.status}</td>
                    <td>${l.hwid || '-'}</td>
                    <td>${l.created_at?.split('T')[0] || '-'}</td>
                    <td>${l.expires_at?.split('T')[0] || 'Never'}</td>
                    <td>
                        ${l.status !== 'revoked' ? `<button class="btn btn-danger" onclick="revokeLicense('${l.key}')">Revoke</button>` : ''}
                    </td>
                </tr>
            `).join('');
        }

        async function approveRequest(requestId, licenseKey) {
            await fetch('/admin/approve_request', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': 'Basic ' + ADMIN_AUTH
                },
                body: JSON.stringify({ request_id: requestId, license_key: licenseKey })
            });
            loadRequests();
            loadLicenses();
        }

        async function rejectRequest(requestId) {
            await fetch('/admin/reject_request', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': 'Basic ' + ADMIN_AUTH
                },
                body: JSON.stringify({ request_id: requestId })
            });
            loadRequests();
        }

        async function revokeLicense(key) {
            if(confirm('Revoke this license?')) {
                await fetch('/admin/revoke', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': 'Basic ' + ADMIN_AUTH
                    },
                    body: JSON.stringify({ license_key: key })
                });
                loadLicenses();
            }
        }

        document.getElementById('generateForm').onsubmit = async (e) => {
            e.preventDefault();
            const email = document.getElementById('email').value;
            const duration = document.getElementById('duration').value;
            const resp = await fetch('/admin/generate', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': 'Basic ' + ADMIN_AUTH
                },
                body: JSON.stringify({ email, duration_days: parseInt(duration) })
            });
            const data = await resp.json();
            if(data.success) {
                document.getElementById('generatedKey').innerHTML = 
                    `<strong>New Key:</strong> <code style="font-size:16px;">${data.license_key}</code>
                     <button onclick="navigator.clipboard.writeText('${data.license_key}')">Copy</button>`;
                loadLicenses();
            }
        };

        loadRequests();
        loadLicenses();
    </script>
</body>
</html>
'''.replace('{{ admin_user }}', ADMIN_USERNAME).replace('{{ admin_pass }}', ADMIN_PASSWORD)


@app.route('/admin')
def admin_panel():
    return render_template_string(ADMIN_HTML)


@app.route('/admin/licenses')
@admin_required
def get_licenses():
    db = get_db()
    licenses = db.execute('SELECT * FROM licenses ORDER BY created_at DESC').fetchall()
    return jsonify([dict(row) for row in licenses])


@app.route('/admin/requests')
@admin_required
def get_requests():
    db = get_db()
    reqs = db.execute('SELECT * FROM activation_requests WHERE status = ? ORDER BY created_at DESC', ('pending',)).fetchall()
    return jsonify([dict(r) for r in reqs])


@app.route('/admin/receipt/<filename>')
@admin_required
def serve_receipt(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


@app.route('/admin/generate', methods=['POST'])
@admin_required
def generate_license():
    data = request.json or {}
    email = data.get('email', '')
    duration_days = data.get('duration_days', 365)
    key_parts = [secrets.token_hex(2).upper() for _ in range(4)]
    license_key = '-'.join(key_parts)
    expires_at = None
    if duration_days > 0:
        expires_at = (datetime.now() + timedelta(days=duration_days)).isoformat()
    db = get_db()
    db.execute('INSERT INTO licenses (key, email, status, expires_at) VALUES (?, ?, ?, ?)',
               (license_key, email, 'pending', expires_at))
    db.commit()
    return jsonify({"success": True, "license_key": license_key})


@app.route('/admin/approve_request', methods=['POST'])
@admin_required
def approve_request():
    data = request.json
    request_id = data.get('request_id')
    license_key = data.get('license_key')
    db = get_db()
    req = db.execute('SELECT hwid FROM activation_requests WHERE id = ?', (request_id,)).fetchone()
    if req:
        db.execute('UPDATE licenses SET status = ?, hwid = ?, activated_at = ? WHERE key = ?',
                   ('active', req['hwid'], datetime.now().isoformat(), license_key))
        db.execute('UPDATE activation_requests SET status = ? WHERE id = ?', ('approved', request_id))
        db.commit()
    return jsonify({"success": True})


@app.route('/admin/reject_request', methods=['POST'])
@admin_required
def reject_request():
    data = request.json
    request_id = data.get('request_id')
    db = get_db()
    db.execute('UPDATE activation_requests SET status = ? WHERE id = ?', ('rejected', request_id))
    db.commit()
    return jsonify({"success": True})


@app.route('/admin/revoke', methods=['POST'])
@admin_required
def revoke_license():
    data = request.json
    license_key = data.get('license_key')
    db = get_db()
    db.execute('UPDATE licenses SET status = ? WHERE key = ?', ('revoked', license_key))
    db.commit()
    return jsonify({"success": True})


if __name__ == '__main__':
    init_db()
    app.run(host='0.0.0.0', port=5000, debug=False)
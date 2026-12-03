from flask import Flask, render_template, request, redirect, url_for, send_file, session
from werkzeug.utils import secure_filename
import sqlite3
import os
import socket
import time
import qrcode
import io
import base64
from PIL import Image, ImageOps
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.lib import colors
import smtplib
from email.message import EmailMessage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'supersecretkey')

UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

DATABASE = os.path.join(BASE_DIR, 'buspass.db')


def connect_db():
    return sqlite3.connect(DATABASE)


def init_db():
    """Ensure the passes table exists without altering existing data."""
    conn = connect_db()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS passes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            idproof TEXT NOT NULL,
            email TEXT NOT NULL,
            passtype TEXT NOT NULL,
            photo TEXT NOT NULL,
            status TEXT DEFAULT 'Pending'
        )
    ''')
    conn.commit()
    conn.close()


init_db()


def _get_local_ip():
    """Return the machine's active LAN IPv4 address, falling back to 127.0.0.1."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('8.8.8.8', 80))
            return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'


def _get_verify_url(pass_id):
    """Build a phone-reachable verification URL for QR codes."""
    public_base = os.environ.get('PUBLIC_BASE_URL', '').strip().rstrip('/')
    if public_base:
        return f"{public_base}{url_for('verify_pass', id=pass_id)}"

    host_only = request.host.split(':')[0]
    if host_only in ('127.0.0.1', 'localhost'):
        port = request.host.split(':')[1] if ':' in request.host else '5000'
        lan_ip = _get_local_ip()
        return f"{request.scheme}://{lan_ip}:{port}{url_for('verify_pass', id=pass_id)}"

    return url_for('verify_pass', id=pass_id, _external=True)


def _fit_photo_reader(img_path, target_size=(318, 396)):
    """Load and center-crop a passenger photo into an RGB ImageReader."""
    with Image.open(img_path) as img:
        fitted = ImageOps.fit(img.convert('RGB'), target_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        fitted.save(buf, format='JPEG', quality=92)
        buf.seek(0)
        return ImageReader(buf)


def _draw_wrapped_line(c, text, x, y, max_chars=26):
    """Draw text cleanly, truncating with ellipsis if it exceeds max_chars."""
    display = text if len(text) <= max_chars else text[: max_chars - 1] + '…'
    c.drawString(x, y, display)


def _build_pass_pdf(p):
    """Build an executive, smart-card style A4 PDF bus pass in memory."""
    buffer = io.BytesIO()
    width, height = A4  # 595.27 x 841.89
    c = canvas.Canvas(buffer, pagesize=A4)
    c.setTitle(f"Bus Pass #BP-{p[0]:04d} - {p[1]}")

    pass_code = f"#BP-{p[0]:04d}"

    # --- Top Document Header ---
    c.setFillColor(colors.HexColor('#0B132B'))
    c.rect(0, height - 74, width, 74, fill=1, stroke=0)
    c.setFillColor(colors.HexColor('#38BDF8'))
    c.rect(0, height - 77, width, 3, fill=1, stroke=0)

    logo_path = os.path.join(BASE_DIR, 'static', 'images', 'logo.png')
    if os.path.exists(logo_path):
        try:
            c.drawImage(ImageReader(logo_path), 44, height - 56, width=36, height=36, mask='auto')
        except Exception:
            pass

    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 15)
    c.drawString(90, height - 37, 'METRO TRANSIT AUTHORITY')
    c.setFillColor(colors.HexColor('#93C5FD'))
    c.setFont('Helvetica', 9)
    c.drawString(90, height - 51, 'OFFICIAL DIGITAL BUS PASS DOCUMENT')

    c.setFillColor(colors.HexColor('#E0F2FE'))
    c.setFont('Helvetica-Bold', 12)
    c.drawRightString(width - 44, height - 38, pass_code)
    c.setFillColor(colors.HexColor('#6EE7B7'))
    c.setFont('Helvetica-Bold', 8.5)
    c.drawRightString(width - 44, height - 52, 'STATUS: VERIFIED & APPROVED')

    # --- Smart Transit Card (Front) ---
    card_x, card_y = 48, 456
    card_w, card_h = 499, 280

    # Soft Drop Shadow
    c.saveState()
    c.setFillColor(colors.HexColor('#0F172A'))
    c.setFillAlpha(0.16)
    c.roundRect(card_x + 4, card_y - 6, card_w, card_h, 18, fill=1, stroke=0)
    c.restoreState()

    # Main Card Base
    c.setFillColor(colors.HexColor('#0F172A'))
    c.setStrokeColor(colors.HexColor('#38BDF8'))
    c.setLineWidth(1.4)
    c.roundRect(card_x, card_y, card_w, card_h, 18, fill=1, stroke=1)

    # Glossy Layered Geometric Highlights (clipped to card)
    c.saveState()
    clip_path = c.beginPath()
    clip_path.roundRect(card_x, card_y, card_w, card_h, 18)
    c.clipPath(clip_path, stroke=0)

    c.setFillColor(colors.HexColor('#1E1B4B'))
    c.setFillAlpha(0.85)
    p1 = c.beginPath()
    p1.moveTo(card_x + 170, card_y)
    p1.lineTo(card_x + card_w, card_y)
    p1.lineTo(card_x + card_w, card_y + card_h)
    p1.lineTo(card_x + 290, card_y + card_h)
    p1.close()
    c.drawPath(p1, fill=1, stroke=0)

    c.setFillColor(colors.HexColor('#38BDF8'))
    c.setFillAlpha(0.14)
    c.circle(card_x + card_w - 40, card_y + card_h - 30, 120, fill=1, stroke=0)

    c.setFillColor(colors.HexColor('#A855F7'))
    c.setFillAlpha(0.14)
    c.circle(card_x + 55, card_y + 25, 110, fill=1, stroke=0)

    # Diagonal Gloss Sheen Streak
    c.setFillColor(colors.white)
    c.setFillAlpha(0.06)
    sheen = c.beginPath()
    sheen.moveTo(card_x - 20, card_y + card_h)
    sheen.lineTo(card_x + 185, card_y + card_h)
    sheen.lineTo(card_x + 95, card_y)
    sheen.lineTo(card_x - 70, card_y)
    sheen.close()
    c.drawPath(sheen, fill=1, stroke=0)
    c.restoreState()

    # Card Header Divider
    c.setStrokeColor(colors.HexColor('#334155'))
    c.setLineWidth(0.8)
    c.line(card_x + 20, card_y + card_h - 48, card_x + card_w - 20, card_y + card_h - 48)

    c.setFillColor(colors.HexColor('#7DD3FC'))
    c.setFont('Helvetica-Bold', 8)
    c.drawString(card_x + 22, card_y + card_h - 22, 'SMART TRANSIT IDENTITY')
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 13)
    c.drawString(card_x + 22, card_y + card_h - 38, f'BUS PASS  {pass_code}')

    # Approved Pill on Card
    pill_w, pill_h = 88, 22
    pill_x = card_x + card_w - pill_w - 22
    pill_y = card_y + card_h - 37
    c.setFillColor(colors.HexColor('#065F46'))
    c.setStrokeColor(colors.HexColor('#10B981'))
    c.setLineWidth(1)
    c.roundRect(pill_x, pill_y, pill_w, pill_h, 11, fill=1, stroke=1)
    c.setFillColor(colors.HexColor('#A7F3D0'))
    c.setFont('Helvetica-Bold', 8.5)
    c.drawCentredString(pill_x + pill_w / 2, pill_y + 7.5, 'APPROVED')

    # Passenger Photo Frame
    photo_x, photo_y = card_x + 22, card_y + 42
    photo_w, photo_h = 108, 136
    c.setFillColor(colors.HexColor('#1E293B'))
    c.setStrokeColor(colors.HexColor('#38BDF8'))
    c.setLineWidth(1.5)
    c.roundRect(photo_x - 2, photo_y - 2, photo_w + 4, photo_h + 4, 8, fill=1, stroke=1)

    img_path = os.path.join(UPLOAD_FOLDER, p[5])
    if os.path.exists(img_path):
        try:
            c.drawImage(_fit_photo_reader(img_path), photo_x, photo_y, width=photo_w, height=photo_h)
        except Exception:
            c.setFillColor(colors.HexColor('#94A3B8'))
            c.setFont('Helvetica', 9)
            c.drawCentredString(photo_x + photo_w / 2, photo_y + photo_h / 2, 'PHOTO')
    else:
        c.setFillColor(colors.HexColor('#94A3B8'))
        c.setFont('Helvetica', 9)
        c.drawCentredString(photo_x + photo_w / 2, photo_y + photo_h / 2, 'NO PHOTO')

    # Passenger Details
    det_x = photo_x + photo_w + 22
    c.setFillColor(colors.HexColor('#94A3B8'))
    c.setFont('Helvetica-Bold', 7.5)
    c.drawString(det_x, card_y + 170, 'PASSENGER NAME')
    c.setFillColor(colors.white)
    c.setFont('Helvetica-Bold', 14.5)
    _draw_wrapped_line(c, str(p[1]), det_x, card_y + 152, max_chars=22)

    c.setFillColor(colors.HexColor('#94A3B8'))
    c.setFont('Helvetica-Bold', 7.5)
    c.drawString(det_x, card_y + 128, 'ID PROOF NUMBER')
    c.setFillColor(colors.HexColor('#E2E8F0'))
    c.setFont('Helvetica-Bold', 11)
    _draw_wrapped_line(c, str(p[2]), det_x, card_y + 112, max_chars=24)

    # Category & Validity Side-by-Side
    c.setFillColor(colors.HexColor('#94A3B8'))
    c.setFont('Helvetica-Bold', 7.5)
    c.drawString(det_x, card_y + 86, 'PASS CATEGORY')
    c.drawString(det_x + 110, card_y + 86, 'VALIDITY')

    c.setFillColor(colors.HexColor('#312E81'))
    c.setStrokeColor(colors.HexColor('#818CF8'))
    c.setLineWidth(0.8)
    c.roundRect(det_x, card_y + 62, 92, 19, 6, fill=1, stroke=1)
    c.setFillColor(colors.HexColor('#E0E7FF'))
    c.setFont('Helvetica-Bold', 9.5)
    c.drawCentredString(det_x + 46, card_y + 68, str(p[4]).upper())

    c.setFillColor(colors.HexColor('#38BDF8'))
    c.setFont('Helvetica-Bold', 11.5)
    c.drawString(det_x + 110, card_y + 67, '5 Years')

    c.setFillColor(colors.HexColor('#94A3B8'))
    c.setFont('Helvetica-Bold', 7.5)
    c.drawString(det_x, card_y + 42, 'REGISTERED EMAIL')
    c.setFillColor(colors.HexColor('#CBD5E1'))
    c.setFont('Helvetica', 9.5)
    _draw_wrapped_line(c, str(p[3]), det_x, card_y + 28, max_chars=30)

    # QR Code Container (In-Memory)
    qr_box_x = card_x + card_w - 130
    qr_box_y = card_y + 44
    qr_box_w, qr_box_h = 108, 128
    c.setFillColor(colors.white)
    c.setStrokeColor(colors.HexColor('#BAE6FD'))
    c.setLineWidth(1.2)
    c.roundRect(qr_box_x, qr_box_y, qr_box_w, qr_box_h, 12, fill=1, stroke=1)

    qr_url = _get_verify_url(p[0])
    qr_img = qrcode.make(qr_url)
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format='PNG')
    qr_buf.seek(0)
    c.drawImage(ImageReader(qr_buf), qr_box_x + 9, qr_box_y + 26, width=90, height=90)

    c.setFillColor(colors.HexColor('#0F172A'))
    c.setFont('Helvetica-Bold', 7.2)
    c.drawCentredString(qr_box_x + qr_box_w / 2, qr_box_y + 11, 'SCAN TO VERIFY')

    # --- Cut / Fold Guide Line ---
    c.saveState()
    c.setStrokeColor(colors.HexColor('#94A3B8'))
    c.setDash(4, 4)
    c.setLineWidth(0.9)
    c.line(48, 422, width - 48, 422)
    c.restoreState()

    c.setFillColor(colors.white)
    c.rect(width / 2 - 135, 415, 270, 14, fill=1, stroke=0)
    c.setFillColor(colors.HexColor('#64748B'))
    c.setFont('Helvetica-Bold', 7.5)
    c.drawCentredString(width / 2, 419, 'FOLD OR CUT ALONG DASHED LINE FOR WALLET CARD')

    # --- Lower Official Summary & Terms Panel ---
    box_x, box_y, box_w, box_h = 48, 105, 499, 285
    c.setFillColor(colors.HexColor('#F8FAFC'))
    c.setStrokeColor(colors.HexColor('#CBD5E1'))
    c.setLineWidth(1)
    c.roundRect(box_x, box_y, box_w, box_h, 14, fill=1, stroke=1)

    # Left Accent Bar
    c.setFillColor(colors.HexColor('#0EA5E9'))
    c.roundRect(box_x, box_y, 6, box_h, 3, fill=1, stroke=0)

    c.setFillColor(colors.HexColor('#0F172A'))
    c.setFont('Helvetica-Bold', 12.5)
    c.drawString(box_x + 24, box_y + box_h - 32, 'Official Pass Verification & Guidelines')
    c.setStrokeColor(colors.HexColor('#E2E8F0'))
    c.line(box_x + 24, box_y + box_h - 44, box_x + box_w - 24, box_y + box_h - 44)

    summary_items = [
        ('Pass Reference', pass_code),
        ('Passenger Name', str(p[1])),
        ('ID Proof Number', str(p[2])),
        ('Pass Category', str(p[4])),
        ('Verification Status', str(p[6])),
        ('Validity Period', '5 Years'),
    ]

    row_y = box_y + box_h - 70
    for idx, (label, val) in enumerate(summary_items):
        col_x = box_x + 24 if idx % 2 == 0 else box_x + 265
        if idx > 0 and idx % 2 == 0:
            row_y -= 36
        c.setFillColor(colors.HexColor('#64748B'))
        c.setFont('Helvetica-Bold', 8)
        c.drawString(col_x, row_y + 12, label.upper())
        c.setFillColor(colors.HexColor('#0F172A'))
        c.setFont('Helvetica-Bold', 10.5)
        _draw_wrapped_line(c, val, col_x, row_y - 2, max_chars=26)

    # Terms Section
    terms_y = box_y + 92
    c.setStrokeColor(colors.HexColor('#E2E8F0'))
    c.line(box_x + 24, terms_y + 18, box_x + box_w - 24, terms_y + 18)
    c.setFillColor(colors.HexColor('#0F172A'))
    c.setFont('Helvetica-Bold', 9.5)
    c.drawString(box_x + 24, terms_y, 'Terms of Use')

    terms = [
        '1. This pass is strictly personal and non-transferable.',
        '2. Present this digital/printed pass along with your matching ID proof upon inspection.',
        '3. Transit inspectors validate authenticity via the embedded QR code above.',
        '4. For support or corrections, contact support@buspassportal.com or +91-9876543210.',
    ]
    c.setFillColor(colors.HexColor('#475569'))
    c.setFont('Helvetica', 8.8)
    ty = terms_y - 18
    for line in terms:
        c.drawString(box_x + 24, ty, line)
        ty -= 16

    # Footer
    c.setFillColor(colors.HexColor('#64748B'))
    c.setFont('Helvetica', 8.5)
    c.drawCentredString(width / 2, 58, 'Bus Pass Management System • Secure QR-Verified Transit Pass')

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer


@app.route('/')
def home():
    return render_template('home.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        idproof = request.form['idproof']
        email = request.form['email']
        passtype = request.form['passtype']
        photo = request.files['photo']

        raw_name = secure_filename(photo.filename) or 'photo.jpg'
        photo_filename = f"{int(time.time())}_{raw_name}"
        photo.save(os.path.join(UPLOAD_FOLDER, photo_filename))

        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO passes (name, idproof, email, passtype, photo, status) VALUES (?, ?, ?, ?, ?, ?)",
            (name, idproof, email, passtype, photo_filename, 'Pending')
        )
        conn.commit()
        conn.close()

        return render_template('success.html')
    return render_template('register.html')


@app.route('/check', methods=['GET', 'POST'])
def check():
    if request.method == 'POST':
        name = request.form['name']
        idproof = request.form['idproof']
        conn = connect_db()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM passes WHERE name=? AND idproof=?", (name, idproof))
        p = cursor.fetchone()
        conn.close()

        if p:
            if p[6] != 'Approved':
                return render_template('status_check.html', error="Your application is still pending approval.")
            qr_url = _get_verify_url(p[0])
            qr_img = qrcode.make(qr_url)
            buffered = io.BytesIO()
            qr_img.save(buffered, format="PNG")
            qr_b64 = base64.b64encode(buffered.getvalue()).decode()
            return render_template('pass_card.html', p={
                'id': p[0], 'name': p[1], 'idproof': p[2], 'email': p[3],
                'passtype': p[4], 'photo': p[5], 'status': p[6]
            }, qr_b64=qr_b64, validity='5 Years')
        else:
            return render_template('status_check.html', error="Record not found.")
    return render_template('status_check.html')


@app.route('/verify/<int:id>')
def verify_pass(id):
    conn = connect_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, idproof, email, passtype, photo, status FROM passes WHERE id=?",
        (id,)
    )
    p = cursor.fetchone()
    conn.close()

    if not p:
        return render_template('verify_pass.html', p=None), 404

    resp = app.make_response(render_template('verify_pass.html', p={
        'id': p[0], 'name': p[1], 'idproof': p[2], 'email': p[3],
        'passtype': p[4], 'photo': p[5], 'status': p[6]
    }, validity='5 Years'))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/download/<int:id>')
def download(id):
    conn = connect_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM passes WHERE id=?", (id,))
    p = cursor.fetchone()
    conn.close()

    if not p:
        return "Pass not found.", 404
    if p[6] != 'Approved':
        return "Pass not yet approved.", 403

    buffer = _build_pass_pdf(p)
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f'bus_pass_BP-{p[0]:04d}.pdf',
        mimetype='application/pdf'
    )


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        uname = request.form['username']
        pwd = request.form['password']
        if uname == "Sais@2005" and pwd == "123@2005":
            session['admin'] = True
            return redirect(url_for('admin'))
        else:
            return render_template('login.html', error="Invalid Credentials")
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.pop('admin', None)
    return redirect(url_for('home'))


@app.route('/admin')
def admin():
    if 'admin' not in session:
        return redirect(url_for('login'))
    conn = connect_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM passes")
    applicants = cursor.fetchall()
    conn.close()
    return render_template("admin.html", applicants=applicants)


@app.route('/approve/<int:id>')
def approve(id):
    if 'admin' not in session:
        return redirect(url_for('login'))
    conn = connect_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE passes SET status='Approved' WHERE id=?", (id,))
    cursor.execute("SELECT email FROM passes WHERE id=?", (id,))
    row = cursor.fetchone()
    conn.commit()
    conn.close()
    if row:
        send_confirmation_email(row[0])
    return redirect(url_for('admin'))


def send_confirmation_email(to_email):
    smtp_email = os.environ.get('SMTP_EMAIL', 'saisarvesh201@gmail.com')
    smtp_password = os.environ.get('SMTP_PASSWORD', '')
    if not smtp_password:
        return

    msg = EmailMessage()
    msg['Subject'] = "Bus Pass Approved"
    msg['From'] = smtp_email
    msg['To'] = to_email
    msg.set_content("🎉 Your bus pass application has been approved!\nYou can now download your pass from the Check Status page.")

    try:
        server = smtplib.SMTP_SSL('smtp.gmail.com', 465)
        server.login(smtp_email, smtp_password)
        server.send_message(msg)
        server.quit()
    except Exception as e:
        print("Email error:", e)


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug_mode = os.environ.get('FLASK_DEBUG', 'true').lower() == 'true'
    app.run(host='0.0.0.0', port=port, debug=debug_mode)

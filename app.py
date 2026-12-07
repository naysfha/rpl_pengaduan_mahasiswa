import hmac
import os
import secrets
import sqlite3
import threading
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request, session,
                   url_for)

import logic

WITA = timezone(timedelta(hours=8))  # Palu / Sulawesi Tengah
DEFAULT_ADMIN_PASSWORD = "admin123"

SCHEMA_PENGADUAN = """CREATE TABLE IF NOT EXISTS pengaduan (
  id TEXT PRIMARY KEY, nama TEXT, nim TEXT, kategori TEXT,
  isi TEXT, status TEXT, tanggal TEXT, kode TEXT, tanggapan TEXT, diperbarui TEXT,
  no INTEGER)"""
SCHEMA_RIWAYAT = """CREATE TABLE IF NOT EXISTS riwayat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pengaduan_id TEXT NOT NULL REFERENCES pengaduan(id) ON DELETE CASCADE,
  status TEXT NOT NULL, catatan TEXT, waktu TEXT NOT NULL)"""
SCHEMA_COUNTER = ("CREATE TABLE IF NOT EXISTS counter "
                  "(nama TEXT PRIMARY KEY, nilai INTEGER NOT NULL)")
KOLOM_TAMBAHAN = {"kode": "TEXT", "tanggapan": "TEXT", "diperbarui": "TEXT", "no": "INTEGER"}


def now():
    return datetime.now(WITA).strftime(logic.FMT_WAKTU)


@contextmanager
def transaksi(conn):
    """Transaksi dengan kunci tulis: pengecekan + penyimpanan jadi satu langkah utuh."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def init_db(conn):
    """Buat tabel + migrasi database lama (kolom baru, nomor tiket, riwayat awal)."""
    conn.execute(SCHEMA_PENGADUAN)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(pengaduan)")}
    for nama, tipe in KOLOM_TAMBAHAN.items():
        if nama not in cols:
            conn.execute(f"ALTER TABLE pengaduan ADD COLUMN {nama} {tipe}")
    conn.execute(SCHEMA_RIWAYAT)
    conn.execute(SCHEMA_COUNTER)
    with transaksi(conn):
        for r in conn.execute("SELECT id, kode FROM pengaduan WHERE no IS NULL "
                              "AND kode IS NOT NULL").fetchall():
            n = logic.nomor_kode(r["kode"])
            if n:
                conn.execute("UPDATE pengaduan SET no=? WHERE id=?", (n, r["id"]))
        row = conn.execute("SELECT nilai FROM counter WHERE nama='kode'").fetchone()
        if row is None:
            maks = conn.execute("SELECT COALESCE(MAX(no), 0) m FROM pengaduan").fetchone()["m"]
            conn.execute("INSERT INTO counter VALUES ('kode', ?)", (maks,))
        # tiket lama yang belum punya kode/nomor diberi nomor sesuai urutan masuk
        for r in conn.execute("SELECT id FROM pengaduan WHERE kode IS NULL OR no IS NULL "
                              "ORDER BY tanggal, rowid").fetchall():
            conn.execute("UPDATE counter SET nilai = nilai + 1 WHERE nama='kode'")
            n = conn.execute("SELECT nilai FROM counter WHERE nama='kode'").fetchone()["nilai"]
            conn.execute("UPDATE pengaduan SET kode=?, no=? WHERE id=?",
                         (logic.format_kode(n), n, r["id"]))
        # riwayat awal untuk tiket lama
        conn.execute("INSERT INTO riwayat (pengaduan_id, status, catatan, waktu) "
                     "SELECT id, 'Baru', NULL, tanggal FROM pengaduan p "
                     "WHERE NOT EXISTS (SELECT 1 FROM riwayat r WHERE r.pengaduan_id = p.id)")
        conn.execute("INSERT INTO riwayat (pengaduan_id, status, catatan, waktu) "
                     "SELECT id, status, tanggapan, COALESCE(diperbarui, tanggal) FROM pengaduan p "
                     "WHERE status IN ('Diproses', 'Selesai') AND "
                     "(SELECT COUNT(*) FROM riwayat r WHERE r.pengaduan_id = p.id) = 1")
    try:
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_pengaduan_kode ON pengaduan(kode)")
    except sqlite3.IntegrityError:  # data lama yang bentrok; jangan matikan aplikasi
        pass
    
def create_app(db_path=None, admin_password=None, csrf=True):
    env = os.environ
    app = Flask(__name__)
    produksi = env.get("APP_ENV") == "production"
    secret = env.get("SECRET_KEY")
    password = admin_password or env.get("ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD
    if produksi and (not secret or password == DEFAULT_ADMIN_PASSWORD):
        raise RuntimeError("Mode produksi: SECRET_KEY dan ADMIN_PASSWORD wajib diisi "
                           "(jangan pakai password bawaan).")
    app.config.update(
        SECRET_KEY=secret or "dev-only",
        DB=db_path or env.get("DB_PATH", "pengaduan.db"),
        ADMIN_PASSWORD=password,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=env.get("COOKIE_SECURE") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    )
    if env.get("TRUST_PROXY") == "1":  # di belakang Render/Railway/nginx
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    login_limiter = logic.RateLimiter(maks=5, jendela=300)    # 5 salah / 5 menit
    lacak_limiter = logic.RateLimiter(maks=10, jendela=600)   # 10 salah / 10 menit
    siap = {"ok": False, "lock": threading.Lock()}

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB"], isolation_level=None)  # autocommit
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
            if not siap["ok"]:
                with siap["lock"]:
                    if not siap["ok"]:
                        init_db(g.db)
                        siap["ok"] = True
        return g.db

    def admin_required(f):
        @wraps(f)
        def wrapper(*a, **kw):
            if not session.get("admin"):
                return redirect(url_for("login"))
            return f(*a, **kw)
        return wrapper

    # ---------- Keamanan umum ----------
    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    app.jinja_env.globals.update(csrf_token=csrf_token, transisi=logic.TRANSISI)

    @app.before_request
    def cek_csrf():
        if csrf and request.method == "POST":
            sent, asli = request.form.get("csrf_token", ""), session.get("csrf", "")
            if not asli or not hmac.compare_digest(sent.encode(), asli.encode()):
                abort(400, "Sesi formulir kedaluwarsa. Muat ulang halaman lalu coba lagi.")

    @app.after_request
    def header_aman(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    @app.teardown_appcontext
    def close_db(_):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.get("/healthz")
    def healthz():
        n = db().execute("SELECT COUNT(*) n FROM pengaduan").fetchone()["n"]
        return {"status": "ok", "lingkungan": "produksi" if produksi else "pengembangan",
                "waktu": now() + " WITA", "tiket": n}
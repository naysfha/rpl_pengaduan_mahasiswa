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
        
# ---------- Halaman mahasiswa ----------
    def ringkasan():
        """Angka + papan antrean langsung dari SQL (tanpa memuat isi pengaduan)."""
        conn = db()
        counts = {s: 0 for s in logic.STATUS}
        for r in conn.execute("SELECT status, COUNT(*) n FROM pengaduan GROUP BY status"):
            if r["status"] in counts:
                counts[r["status"]] = r["n"]
        antrean = {}
        for s in logic.STATUS:
            # antrean: yang terlama paling depan; Selesai: yang terbaru paling depan
            urut = "DESC" if s == "Selesai" else "ASC"
            rows = conn.execute("SELECT kode FROM pengaduan WHERE status=? ORDER BY no " + urut +
                                " LIMIT 8", (s,))
            antrean[s] = [r["kode"] for r in rows]
        nilai = conn.execute("SELECT nilai FROM counter WHERE nama='kode'").fetchone()["nilai"]
        rata = conn.execute(
            "SELECT AVG(julianday(r.w) - julianday(p.tanggal)) d FROM pengaduan p "
            "JOIN (SELECT pengaduan_id, MAX(waktu) w FROM riwayat WHERE status='Selesai' "
            "GROUP BY pengaduan_id) r ON r.pengaduan_id = p.id "
            "WHERE p.status='Selesai'").fetchone()
        kinerja = {"selesai": logic.format_durasi(rata["d"])}
        return sum(counts.values()), counts, antrean, logic.format_kode(nilai + 1), kinerja

    def render_index(form=None, item=None, kode="", nim=""):
        total, counts, antrean, next_kode, kinerja = ringkasan()
        return render_template("index.html", items=[item] if item else [], kode=kode, nim=nim,
                               kinerja=kinerja, total=total, counts=counts, kategori=logic.KATEGORI,
                               antrean=antrean, next_kode=next_kode, form=form or {},
                               maks_aktif=logic.MAX_AKTIF_PER_NIM, maks_isi=logic.MAKS_ISI)

    def cari_tiket(kode, nim):
        """Tiket milik mahasiswa (kode + NIM cocok) dengan batas tebakan salah; None jika gagal."""
        ip = request.remote_addr
        if lacak_limiter.diblokir(ip):
            flash("Terlalu banyak percobaan yang salah. Coba lagi beberapa menit lagi.", "err")
            return None
        row = db().execute("SELECT * FROM pengaduan WHERE kode=? AND nim=?",
                           (kode.strip().upper(), nim.strip().upper())).fetchone()
        if row is None:
            lacak_limiter.catat_gagal(ip)
        return row

    def detail_tiket(row):
        """Data lengkap satu tiket untuk halaman mahasiswa."""
        conn, item = db(), dict(row)
        riwayat = conn.execute("SELECT status, waktu FROM riwayat WHERE pengaduan_id=? "
                               "ORDER BY id", (row["id"],)).fetchall()
        item["timeline"] = logic.timeline([dict(r) for r in riwayat])
        item["posisi"] = item["menunggu"] = None
        if row["status"] == "Baru":  # nomor antrean di depan petugas
            item["menunggu"] = conn.execute("SELECT COUNT(*) FROM pengaduan WHERE status='Baru'"
                                            ).fetchone()[0]
            item["posisi"] = conn.execute("SELECT COUNT(*) FROM pengaduan WHERE status='Baru' "
                                          "AND no < ?", (row["no"],)).fetchone()[0] + 1
        return item

    @app.get("/")
    def index():
        kode = request.args.get("kode", "").strip().upper()
        nim = request.args.get("nim", "").strip().upper()
        item = None
        if kode and nim:  # kode tiket + NIM harus cocok
            row = cari_tiket(kode, nim)
            item = detail_tiket(row) if row else None
        return render_index(item=item, kode=kode, nim=nim)

    @app.post("/tambah")
    def tambah():
        d = {k: request.form.get(k, "") for k in ("nama", "nim", "kategori", "isi")}
        errors = logic.validate(d)
        kode = nim = None
        if not errors:
            nim = d["nim"].strip().upper()
            d = {**d, "nim": nim, "nama": logic.rapikan(d["nama"]), "isi": d["isi"].strip()}
            conn = db()
            with transaksi(conn):  # cek aturan + ambil nomor + simpan = satu langkah utuh
                tersimpan = conn.execute("SELECT nim, isi, status FROM pengaduan WHERE nim=?",
                                         (nim,)).fetchall()
                errors = logic.check_aturan([dict(r) for r in tersimpan], d)
                if not errors:
                    conn.execute("UPDATE counter SET nilai = nilai + 1 WHERE nama='kode'")
                    n = conn.execute("SELECT nilai FROM counter "
                                     "WHERE nama='kode'").fetchone()["nilai"]
                    kode, waktu, pid = logic.format_kode(n), now(), uuid.uuid4().hex
                    conn.execute(
                        "INSERT INTO pengaduan (id,kode,no,nama,nim,kategori,isi,status,tanggal,"
                        "diperbarui) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (pid, kode, n, d["nama"], nim, d["kategori"], d["isi"], "Baru",
                         waktu, waktu))
                    conn.execute("INSERT INTO riwayat (pengaduan_id,status,waktu) VALUES (?,?,?)",
                                 (pid, "Baru", waktu))
        if errors:  # tampilkan ulang form beserta isiannya, jangan suruh mengetik dari nol
            for e in errors:
                flash(e, "err")
            return render_index(form=request.form), 422
        flash(f"Pengaduan terkirim! Simpan kode tiketmu: {kode}", "ok")
        return redirect(url_for("index", kode=kode, nim=nim, _anchor="lacak"))
    
    # ---------- Admin ----------
    @app.route("/admin/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            ip = request.remote_addr
            if login_limiter.diblokir(ip):
                flash("Terlalu banyak percobaan masuk. Coba lagi 5 menit lagi.", "err")
                return render_template("login.html"), 429
            pw = request.form.get("password", "").encode()
            if hmac.compare_digest(pw, app.config["ADMIN_PASSWORD"].encode()):
                login_limiter.reset(ip)
                session.clear()  # sesi baru setelah login
                session["admin"] = True
                session.permanent = True
                return redirect(url_for("admin"))
            login_limiter.catat_gagal(ip)
            flash("Password salah", "err")
            return render_template("login.html"), 401
        if session.get("admin"):
            return redirect(url_for("admin"))
        return render_template("login.html")

    @app.post("/admin/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    def kembali_admin(kode=None):
        """Kembali ke halaman admin yang sama (filter terjaga) dan melompat ke tiket terkait."""
        tujuan = request.form.get("next", "")
        if not tujuan.startswith("/admin") or tujuan.startswith("//"):
            tujuan = url_for("admin")
        tujuan = tujuan.rstrip("?")
        return redirect(tujuan + (f"#t-{kode}" if kode else ""))

    @app.get("/admin")
    @admin_required
    def admin():
        q = request.args.get("q", "").strip()
        st = request.args.get("status", "")
        st = st if st in logic.STATUS else ""
        kat_f = request.args.get("kategori", "")
        kat_f = kat_f if kat_f in logic.KATEGORI else ""
        hanya_telat = request.args.get("telat") == "1"
        conn, sekarang = db(), now()
        semua = [dict(r) for r in conn.execute("SELECT * FROM pengaduan")]
        selesai_map = {r["pengaduan_id"]: r["w"] for r in conn.execute(
            "SELECT pengaduan_id, MAX(waktu) w FROM riwayat WHERE status='Selesai' "
            "GROUP BY pengaduan_id")}
        stat = logic.statistik(semua, selesai_map, sekarang)
        items = logic.urutkan_admin(logic.filter_items(semua, q, st, kat_f))
        for x in items:
            x["sla"] = logic.lewat_sla(x, sekarang)
        if hanya_telat:
            items = [x for x in items if x["sla"]]
        riwayat = defaultdict(list)
        for r in conn.execute("SELECT * FROM riwayat ORDER BY id"):
            riwayat[r["pengaduan_id"]].append(dict(r))
        for x in items:
            x["riwayat"] = riwayat[x["id"]]
        kat = stat["kategori"]
        return render_template("admin.html", items=items, q=q, st=st, kat_f=kat_f,
                               hanya_telat=hanya_telat, stat=stat, total=stat["total"],
                               counts=stat["counts"], status=logic.STATUS, kat=kat,
                               kategori=logic.KATEGORI, telat=stat["terlambat"],
                               durasi=logic.format_durasi(stat["rata_selesai"]),
                               maxk=max(kat.values()) if kat else 0,
                               maks_tanggapan=logic.MAKS_TANGGAPAN)

    @app.post("/status/<pid>")
    @admin_required
    def ubah_status(pid):
        baru = request.form.get("status", "")
        tg = request.form.get("tanggapan", "").strip()
        conn = db()
        with transaksi(conn):
            row = conn.execute("SELECT kode, status FROM pengaduan WHERE id=?", (pid,)).fetchone()
            if row is None:
                abort(404)
            errors = logic.validate_update(row["status"], baru, tg)
            if not errors:
                waktu = now()
                conn.execute("UPDATE pengaduan SET status=?, tanggapan=?, diperbarui=? WHERE id=?",
                             (baru, tg, waktu, pid))
                if baru != row["status"]:  # catat di riwayat hanya jika status berubah
                    conn.execute("INSERT INTO riwayat (pengaduan_id,status,catatan,waktu) "
                                 "VALUES (?,?,?,?)", (pid, baru, tg, waktu))
        if errors:
            flash(errors[0], "err")
        else:
            flash(f"{row['kode']} diperbarui: {baru}", "ok")
        return kembali_admin(row["kode"])

    @app.post("/hapus/<pid>")
    @admin_required
    def hapus(pid):
        conn = db()
        row = conn.execute("SELECT kode FROM pengaduan WHERE id=?", (pid,)).fetchone()
        if row is None:
            abort(404)
        conn.execute("DELETE FROM pengaduan WHERE id=?", (pid,))  # riwayat ikut terhapus
        flash(f"Tiket {row['kode']} dihapus", "ok")
        return kembali_admin()

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
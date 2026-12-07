import re
import sqlite3
from contextlib import closing

import pytest
from app import create_app

DATA = {"nama": "Budi", "nim": "A2011010001", "kategori": "Akademik",
        "isi": "Jadwal kuliah bentrok"}


@pytest.fixture
def client(tmp_path):
    return create_app(str(tmp_path / "t.db"), admin_password="rahasia", csrf=False).test_client()


@pytest.fixture
def admin(client):
    client.post("/admin/login", data={"password": "rahasia"})
    return client


def pid_pertama(c):
    return re.search(rb"/status/(\w+)", c.get("/admin").data).group(1).decode()


def hapus_terakhir(c):
    return re.findall(rb"/hapus/(\w+)", c.get("/admin").data)[-1].decode()


def ubah(c, pid, status, tanggapan=""):
    return c.post(f"/status/{pid}", data={"status": status, "tanggapan": tanggapan})


# ---------- sisi mahasiswa ----------
def test_mahasiswa_tidak_melihat_semua_data(client):
    client.post("/tambah", data=DATA)
    assert b"Jadwal kuliah bentrok" not in client.get("/").data


def test_lacak_dengan_kode_dan_nim(client):
    client.post("/tambah", data=DATA)
    assert b"Jadwal kuliah bentrok" in client.get("/?kode=pgd-0001&nim=a2011010001").data


def test_lacak_nim_salah_ditolak(client):
    client.post("/tambah", data=DATA)
    assert b"Jadwal kuliah bentrok" not in client.get("/?kode=PGD-0001&nim=B2011010009").data
    assert b"Jadwal kuliah bentrok" not in client.get("/?nim=A2011010001").data


def test_lacak_dibatasi_setelah_banyak_tebakan_salah(client):
    client.post("/tambah", data=DATA)
    for i in range(10):
        client.get(f"/?kode=PGD-0001&nim=B20110100{i:02d}")
    # tebakan benar pun ditahan sementara saat sedang diblokir
    assert b"Jadwal kuliah bentrok" not in client.get("/?kode=PGD-0001&nim=A2011010001").data


def test_data_kosong_tidak_tersimpan(admin):
    r = admin.post("/tambah", data={**DATA, "nama": ""})
    assert r.status_code == 422
    assert b"Belum ada pengaduan" in admin.get("/admin").data


def test_form_error_mempertahankan_isian(client):
    r = client.post("/tambah", data={**DATA, "nim": "123", "isi": "Wifi asrama mati total"})
    assert r.status_code == 422
    assert b"Wifi asrama mati total" in r.data and b'value="Budi"' in r.data


def test_nim_tanpa_huruf_ditolak(admin):
    admin.post("/tambah", data={**DATA, "nim": "2011010001"})
    assert b"Belum ada pengaduan" in admin.get("/admin").data


def test_duplikat_tidak_tersimpan(admin):
    admin.post("/tambah", data=DATA)
    admin.post("/tambah", data=DATA)
    assert admin.get("/admin").data.count(b"Jadwal kuliah bentrok") == 1


def test_duplikat_boleh_lagi_setelah_selesai(admin):
    admin.post("/tambah", data=DATA)
    pid = pid_pertama(admin)
    ubah(admin, pid, "Diproses")
    ubah(admin, pid, "Selesai", "Sudah diperbaiki")
    admin.post("/tambah", data=DATA)
    assert admin.get("/admin").data.count(b"Jadwal kuliah bentrok") == 2


def test_batas_tiket_aktif_per_nim(admin):
    for i in range(5):
        admin.post("/tambah", data={**DATA, "isi": f"Masalah nomor {i} di kampus"})
    page = admin.get("/admin").data
    assert page.count(b"/status/") == 3


def test_kode_tiket_bertambah(admin):
    admin.post("/tambah", data=DATA)
    admin.post("/tambah", data={**DATA, "isi": "Wifi kampus sering putus"})
    page = admin.get("/admin").data
    assert b"PGD-0001" in page and b"PGD-0002" in page


def test_kode_tiket_tidak_dipakai_ulang_setelah_dihapus(admin):
    admin.post("/tambah", data=DATA)
    admin.post("/tambah", data={**DATA, "isi": "Wifi kampus sering putus"})
    admin.post(f"/hapus/{hapus_terakhir(admin)}")
    admin.post("/tambah", data={**DATA, "isi": "Toilet lantai dua rusak"})
    assert b"PGD-0003" in admin.get("/admin").data


def test_papan_antrean_terlama_di_depan(client):
    for i in range(3):
        client.post("/tambah", data={**DATA, "isi": f"Masalah nomor {i} di kampus"})
    page = client.get("/").data.decode()
    assert page.index("PGD-0001") < page.index("PGD-0002") < page.index("PGD-0003")


# ---------- sisi admin ----------
def test_admin_wajib_login(client):
    assert client.get("/admin").status_code == 302


def test_login_salah_ditolak(client):
    assert client.post("/admin/login", data={"password": "salah"}).status_code == 401
    assert client.get("/admin").status_code == 302


def test_login_diblokir_setelah_5_kali_salah(client):
    for _ in range(5):
        client.post("/admin/login", data={"password": "salah"})
    assert client.post("/admin/login", data={"password": "rahasia"}).status_code == 429
    assert client.get("/admin").status_code == 302


def test_alur_status_lengkap_dan_riwayat(admin):
    admin.post("/tambah", data=DATA)
    pid = pid_pertama(admin)
    ubah(admin, pid, "Diproses", "Sedang dicek bagian akademik")
    ubah(admin, pid, "Selesai", "Jadwal sudah diperbaiki")
    page = admin.get("/?kode=PGD-0001&nim=A2011010001").data
    assert page.count(b"WITA</small>") == 3  # dikirim, diproses, selesai
    assert b"Jadwal sudah diperbaiki" in page and b"Selesai ditangani" in page
    assert b"badge b-Selesai" in admin.get("/admin").data


def test_status_tidak_boleh_loncat(admin):
    admin.post("/tambah", data=DATA)
    ubah(admin, pid_pertama(admin), "Selesai", "Langsung selesai saja")
    assert b"badge b-Selesai" not in admin.get("/admin").data


def test_selesai_tanpa_tanggapan_ditolak(admin):
    admin.post("/tambah", data=DATA)
    pid = pid_pertama(admin)
    ubah(admin, pid, "Diproses")
    ubah(admin, pid, "Selesai", "")
    assert b"badge b-Selesai" not in admin.get("/admin").data


def test_edit_tanggapan_tidak_menambah_riwayat(admin, tmp_path):
    admin.post("/tambah", data=DATA)
    pid = pid_pertama(admin)
    ubah(admin, pid, "Diproses", "Catatan pertama")
    ubah(admin, pid, "Diproses", "Catatan diperbarui")
    ubah(admin, pid, "Selesai", "Beres sudah")
    with closing(sqlite3.connect(str(tmp_path / "t.db"))) as db:
        status = [r[0] for r in db.execute("SELECT status FROM riwayat ORDER BY id")]
    assert status == ["Baru", "Diproses", "Selesai"]


def test_mahasiswa_melihat_tanggapan(admin):
    admin.post("/tambah", data=DATA)
    ubah(admin, pid_pertama(admin), "Diproses", "Sedang dicek bagian akademik")
    page = admin.get("/?kode=PGD-0001&nim=A2011010001").data
    assert b"Sedang dicek bagian akademik" in page


def test_ubah_status_tiket_tidak_ada_404(admin):
    assert ubah(admin, "tidak-ada", "Diproses").status_code == 404
    assert admin.post("/hapus/tidak-ada").status_code == 404


def test_hapus_menghapus_riwayat(admin, tmp_path):
    admin.post("/tambah", data=DATA)
    admin.post(f"/hapus/{pid_pertama(admin)}")
    assert b"Belum ada pengaduan" in admin.get("/admin").data
    with closing(sqlite3.connect(str(tmp_path / "t.db"))) as db:
        assert db.execute("SELECT COUNT(*) FROM riwayat").fetchone()[0] == 0


def test_non_admin_tidak_bisa_hapus(client):
    client.post("/tambah", data=DATA)
    assert client.post("/admin/login", data={"password": "rahasia"}).status_code == 302
    pid = pid_pertama(client)
    client.post("/admin/logout")
    assert client.post(f"/hapus/{pid}").status_code == 302
    assert ubah(client, pid, "Diproses").status_code == 302
    client.post("/admin/login", data={"password": "rahasia"})
    assert b"Jadwal kuliah bentrok" in client.get("/admin").data
    assert b"badge b-Baru" in client.get("/admin").data


def test_xss_di_escape(admin):
    admin.post("/tambah", data={**DATA, "isi": "<script>alert(1)</script>"})
    assert b"<script>alert(1)" not in admin.get("/admin").data


def test_filter_admin_status_ngawur_diabaikan(admin):
    admin.post("/tambah", data=DATA)
    assert b"Jadwal kuliah bentrok" in admin.get("/admin?status=ngawur").data


# ---------- keamanan & operasional ----------
def test_csrf_menolak_post_tanpa_token(tmp_path):
    c = create_app(str(tmp_path / "c.db"), admin_password="rahasia").test_client()
    assert c.post("/tambah", data=DATA).status_code == 400
    token = re.search(rb'name="csrf_token" value="(\w+)"', c.get("/").data).group(1).decode()
    assert c.post("/tambah", data={**DATA, "csrf_token": token}).status_code == 302


def test_healthz(client):
    data = client.get("/healthz").json
    assert data["status"] == "ok" and data["tiket"] == 0 and data["lingkungan"] == "pengembangan"


def test_header_keamanan(client):
    assert client.get("/").headers["X-Frame-Options"] == "DENY"


def test_produksi_menolak_password_bawaan(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app(str(tmp_path / "p.db"))
    monkeypatch.setenv("SECRET_KEY", "kunci-rahasia")
    with pytest.raises(RuntimeError):  # SECRET_KEY ada, password masih bawaan
        create_app(str(tmp_path / "p.db"))
    assert create_app(str(tmp_path / "p.db"), admin_password="kuat-sekali")


def test_migrasi_database_lama(tmp_path):
    path = str(tmp_path / "lama.db")
    with closing(sqlite3.connect(path)) as db:
        _isi_db_lama(db)
    c = create_app(path, admin_password="rahasia", csrf=False).test_client()
    assert b"PGD-0001" in c.get("/?kode=PGD-0001&nim=A2011010002").data
    assert b"AC ruang kelas mati" in c.get("/?kode=PGD-0001&nim=A2011010002").data
    c.post("/tambah", data={**DATA, "isi": "Toilet lantai dua rusak"})
    assert b"PGD-0003" in c.get("/?kode=PGD-0003&nim=A2011010001").data


def _isi_db_lama(db):
    db.execute("""CREATE TABLE pengaduan (id TEXT PRIMARY KEY, nama TEXT, nim TEXT,
                  kategori TEXT, isi TEXT, status TEXT, tanggal TEXT)""")
    db.execute("INSERT INTO pengaduan VALUES ('a','Ani','A2011010002','Fasilitas',"
               "'AC ruang kelas mati','Diproses','2026-01-01 08:00:00')")
    db.execute("INSERT INTO pengaduan VALUES ('b','Budi','A2011010001','Akademik',"
               "'Jadwal kuliah bentrok','Baru','2026-01-02 08:00:00')")
    db.commit()


# ---------- percakapan, penilaian, buka kembali ----------
LACAK = {"kode": "PGD-0001", "nim": "A2011010001"}


def selesaikan(admin, tanggapan="Sudah diperbaiki"):
    admin.post("/tambah", data=DATA)
    pid = pid_pertama(admin)
    ubah(admin, pid, "Diproses")
    ubah(admin, pid, "Selesai", tanggapan)
    return pid


def lihat(c):
    return c.get("/?kode=PGD-0001&nim=A2011010001").data


def test_posisi_antrean_ditampilkan(client):
    for i in range(3):
        data = {**DATA, "nim": f"A20110100{i:02d}", "isi": f"Masalah nomor {i}"}
        client.post("/tambah", data=data)
    assert b"Antrean ke-2</b> dari 3" in client.get("/?kode=PGD-0002&nim=A2011010001").data


def test_aksi_mahasiswa_butuh_csrf(tmp_path):
    c = create_app(str(tmp_path / "c.db"), admin_password="rahasia").test_client()
    assert c.post("/tiket/balas", data={**LACAK, "isi": "Tanpa token csrf"}).status_code == 400


# ---------- dashboard & fitur admin ----------
def test_dashboard_admin_menampilkan_statistik(admin):
    selesaikan(admin)
    page = admin.get("/admin").data
    assert b"Tiket masuk 7 hari terakhir" in page and b"Kinerja layanan" in page
    assert b"100%" in page


def test_filter_kategori_admin(admin):
    admin.post("/tambah", data=DATA)
    admin.post("/tambah", data={**DATA, "kategori": "Fasilitas", "isi": "AC ruang kelas mati"})
    page = admin.get("/admin?kategori=Fasilitas").data
    assert b"AC ruang kelas mati" in page and b"Jadwal kuliah bentrok" not in page


def test_filter_terlambat_admin(admin, tmp_path):
    admin.post("/tambah", data=DATA)
    assert b"Jadwal kuliah bentrok" not in admin.get("/admin?telat=1").data
    with closing(sqlite3.connect(str(tmp_path / "t.db"))) as db:
        db.execute("UPDATE pengaduan SET tanggal='2020-01-01 08:00:00'")
        db.commit()
    page = admin.get("/admin?telat=1").data
    assert b"Jadwal kuliah bentrok" in page and b"Belum ditanggapi" in page


def test_admin_kembali_ke_filter_yang_sama(admin):
    admin.post("/tambah", data=DATA)
    r = admin.post(f"/status/{pid_pertama(admin)}",
                   data={"status": "Diproses", "tanggapan": "", "next": "/admin?kategori=Akademik"})
    assert r.headers["Location"] == "/admin?kategori=Akademik#t-PGD-0001"
    r = admin.post(f"/status/{pid_pertama(admin)}",
                   data={"status": "Diproses", "tanggapan": "x", "next": "https://evil.example"})
    assert r.headers["Location"].startswith("/admin#")


def test_healthz_dan_halaman_proyek_tidak_ada(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json()["status"] == "ok"
    assert client.get("/proyek").status_code == 404


def test_papan_menampilkan_kinerja_publik(admin):
    selesaikan(admin)
    page = admin.get("/").data
    assert b"rata-rata sampai selesai" in page


def test_seed_demo_mengisi_data_yang_konsisten(tmp_path, monkeypatch):
    import seed_demo
    path = str(tmp_path / "demo.db")
    monkeypatch.setenv("DB_PATH", path)
    monkeypatch.setattr("sys.argv", ["seed_demo.py"])
    seed_demo.main()
    c = create_app(path, admin_password="rahasia", csrf=False).test_client()
    c.post("/admin/login", data={"password": "rahasia"})
    page = c.get("/admin").data
    assert page.count(b'class="row3"') == len(seed_demo.DATA)
    assert b"AC ruang kuliah B2.3" in c.get("/?kode=PGD-0001&nim=F5212510001").data
    with pytest.raises(SystemExit):  # tidak menimpa data yang sudah ada
        seed_demo.main()

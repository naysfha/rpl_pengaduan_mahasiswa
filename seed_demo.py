import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta

import logic
from app import WITA, create_app, init_db

# (kategori, nama, nim, isi, jam_lalu_masuk, [(status, jam_setelah_masuk, tanggapan)])
DATA = [
    ('Fasilitas', 'Rina Maharani', 'F5212510001',
     'AC ruang kuliah B2.3 tidak dingin sejak dua minggu. Kuliah siang jadi sulit fokus karena panas.',
     220, [('Diproses', 20, 'Sudah kami teruskan ke bagian sarana.'), ('Selesai', 70, 'Freon AC sudah diisi ulang dan unit dibersihkan.')]),
    ('Akademik', 'Dimas Prakoso', 'F5212510002',
     'Jadwal praktikum Algoritma bentrok dengan kuliah GIS setiap Kamis pukul 10.00.',
     190, [('Diproses', 8, 'Sedang dikoordinasikan dengan dosen pengampu.'), ('Selesai', 50, 'Jadwal praktikum dipindah ke Kamis pukul 13.00. Mohon cek SIAKAD.')]),
    ('Administrasi', 'Sari Wulandari', 'F5212510003',
     'Surat keterangan aktif kuliah belum keluar padahal sudah diajukan 5 hari kerja.',
     150, [('Diproses', 30, 'Berkas ditemukan, menunggu tanda tangan dekan.'), ('Selesai', 90, 'Surat sudah terbit dan bisa diambil di ruang TU fakultas.')]),
    ('Fasilitas', 'Fajar Nugraha', 'F5212510004',
     'Wifi di gedung perpustakaan sering putus saat sore hari sehingga susah mengerjakan tugas daring.',
     120, [('Diproses', 26, 'Tim jaringan sedang mengecek access point lantai 2.'), ('Selesai', 48, 'Access point diganti. Silakan dicoba lagi.')]),
    ('Akademik', 'Nur Aisyah', 'F5212510005',
     'Nilai UTS Basis Data belum muncul di SIAKAD padahal teman sekelas sudah.',
     100, [('Diproses', 12, 'Dikonfirmasi ke dosen pengampu.'), ('Selesai', 40, 'Nilai sudah diinput ulang oleh dosen.')]),
    ('Fasilitas', 'Andi Saputra', 'F5212510006',
     'Toilet lantai 2 gedung FMIPA tidak ada air sejak Senin.',
     70, [('Diproses', 6, 'Sudah dilaporkan ke bagian umum untuk pengecekan pompa.')]),
    ('Administrasi', 'Putri Anggraini', 'F5212510007',
     'Pembayaran UKT sudah ditransfer tetapi status di portal masih belum lunas.',
     55, [('Diproses', 5, 'Bukti transfer sedang dicocokkan dengan bagian keuangan.')]),
    ('Akademik', 'Rizky Ramadhan', 'F5212510008',
     'Dosen mata kuliah Rekayasa Perangkat Lunak tidak hadir tiga pertemuan berturut-turut tanpa pengganti.',
     30, [('Diproses', 4, 'Ditindaklanjuti ke ketua program studi.')]),
    ('Fasilitas', 'Melati Kusuma', 'F5212510009',
     'Proyektor di ruang B1.2 tidak menyala sehingga presentasi kelompok tertunda.',
     26, []),
    ('Lainnya', 'Bagas Pratama', 'F5212510010',
     'Parkiran motor dekat gerbang timur sering penuh dan banyak motor parkir menutup jalur keluar.',
     12, []),
    ('Administrasi', 'Dewi Lestari', 'F5212510011',
     'Formulir cuti akademik belum bisa diunduh di laman fakultas, linknya mengarah ke halaman error.',
     6, []),
    ('Akademik', 'Yusuf Hidayat', 'F5212510012',
     'Mata kuliah pilihan Kecerdasan Artifisial kuotanya penuh padahal saya butuh untuk syarat skripsi.',
     3, []),
]


def isi(conn, sekarang):
    for kat, nama, nim, teks, jam_lalu, jalur in DATA:
        pid, masuk = uuid.uuid4().hex, sekarang - timedelta(hours=jam_lalu)

        def waktu(jam):
            return (masuk + timedelta(hours=jam)).strftime(logic.FMT_WAKTU)
        conn.execute("UPDATE counter SET nilai = nilai + 1 WHERE nama='kode'")
        n = conn.execute("SELECT nilai FROM counter WHERE nama='kode'").fetchone()["nilai"]
        status, tanggapan, diperbarui = "Baru", None, waktu(0)
        riwayat = [("Baru", None, waktu(0))]
        for st, jam, tg in jalur:
            status, tanggapan, diperbarui = st, tg, waktu(jam)
            riwayat.append((st, tg, waktu(jam)))
        conn.execute(
            "INSERT INTO pengaduan (id,kode,no,nama,nim,kategori,isi,status,tanggal,tanggapan,"
            "diperbarui) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, logic.format_kode(n), n, nama, nim, kat, teks, status, waktu(0), tanggapan,
             diperbarui))
        for st, tg, w in riwayat:
            conn.execute("INSERT INTO riwayat (pengaduan_id,status,catatan,waktu) VALUES (?,?,?,?)",
                         (pid, st, tg, w))


def main():
    path = os.environ.get("DB_PATH", "pengaduan.db")
    if "--reset" in sys.argv and os.path.exists(path):
        os.remove(path)
    create_app(path)  # memastikan skema ada lewat koneksi pertama di bawah
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    if conn.execute("SELECT COUNT(*) FROM pengaduan").fetchone()[0]:
        sys.exit("Database sudah berisi data. Pakai --reset untuk mengisi ulang dari nol.")
    conn.execute("BEGIN IMMEDIATE")
    isi(conn, datetime.now(WITA).replace(tzinfo=None))
    conn.execute("COMMIT")
    conn.close()
    print(f"Selesai: {len(DATA)} tiket contoh ditambahkan ke {path}")


if __name__ == "__main__":
    main()

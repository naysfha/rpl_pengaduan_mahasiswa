import re
import threading
import time
from datetime import datetime, timedelta

KATEGORI = ["Akademik", "Fasilitas", "Administrasi", "Lainnya"]
STATUS = ["Baru", "Diproses", "Selesai"]

# status sekarang -> status berikutnya yang diizinkan (status sama = hanya edit tanggapan)
TRANSISI = {"Baru": ("Diproses",), "Diproses": ("Selesai",), "Selesai": ()}

MAX_AKTIF_PER_NIM = 3
MAKS_NAMA, MAKS_ISI, MAKS_TANGGAPAN = 100, 1000, 1000
BATAS_SLA_HARI = {"Baru": 3, "Diproses": 7}
HARI = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
PREFIX_KODE = "PGD-"
FMT_WAKTU = "%Y-%m-%d %H:%M:%S"


def rapikan(teks):
    """Hapus spasi/enter berlebih: '  a   b\\n c ' -> 'a b c'."""
    return " ".join((teks or "").split())


# ---------- Validasi pengaduan baru ----------
def validate(d):
    """Mengembalikan daftar pesan error; kosong jika data valid."""
    e = []
    nama = rapikan(d.get("nama"))
    if len(re.findall(r"[^\W\d_]", nama)) < 2:
        e.append("Nama wajib diisi (minimal 2 huruf)")
    elif len(nama) > MAKS_NAMA:
        e.append(f"Nama maksimal {MAKS_NAMA} karakter")
    if not re.fullmatch(r"[A-Za-z]\d{7,11}", (d.get("nim") or "").strip()):
        e.append("NIM harus 1 huruf diikuti 7-11 angka (mis. A2011010001)")
    if d.get("kategori") not in KATEGORI:
        e.append("Kategori tidak valid")
    isi = (d.get("isi") or "").strip()
    if len(rapikan(isi)) < 10:
        e.append("Isi pengaduan minimal 10 karakter")
    elif len(isi) > MAKS_ISI:
        e.append(f"Isi pengaduan maksimal {MAKS_ISI} karakter")
    return e


def _punya_nim(items, nim):
    return [x for x in items if (x["nim"] or "").upper() == nim]


def is_duplicate(items, d):
    """Duplikat = NIM sama + isi sama (abaikan huruf besar/spasi) pada tiket yang belum Selesai.
    Tiket Selesai boleh diajukan lagi karena masalahnya bisa muncul kembali."""
    nim, isi = d["nim"].strip().upper(), rapikan(d["isi"]).lower()
    return any(rapikan(x["isi"]).lower() == isi and x["status"] != "Selesai"
               for x in _punya_nim(items, nim))


def jumlah_aktif(items, nim):
    return sum(1 for x in _punya_nim(items, nim.strip().upper()) if x["status"] != "Selesai")


def check_aturan(items, d):
    """Aturan yang butuh data tersimpan: duplikat dan batas tiket aktif."""
    if is_duplicate(items, d):
        return ["Pengaduan yang sama masih dalam proses. Cek tiketmu lewat nomor tiket + NIM."]
    n = jumlah_aktif(items, d["nim"])
    if n >= MAX_AKTIF_PER_NIM:
        return [f"Kamu masih punya {n} tiket aktif (maksimal {MAX_AKTIF_PER_NIM}). "
                "Tunggu sampai ada yang selesai."]
    return []


def check_new(items, d):
    """Validasi bentuk data + aturan duplikat/batas. Mengembalikan daftar error."""
    return validate(d) or check_aturan(items, d)


# ---------- Kode tiket ----------
def format_kode(n):
    return f"{PREFIX_KODE}{n:04d}"


def nomor_kode(kode):
    """'PGD-0007' -> 7; None jika bukan kode yang valid."""
    kode = kode or ""
    if kode.startswith(PREFIX_KODE) and kode[len(PREFIX_KODE):].isdigit():
        return int(kode[len(PREFIX_KODE):])
    return None

# ---------- Aturan admin ----------
def validate_update(lama, baru, tanggapan):
    """Aturan perubahan status oleh petugas. Mengembalikan daftar error."""
    tg = (tanggapan or "").strip()
    if baru not in STATUS or lama not in STATUS:
        return ["Status tidak valid"]
    if len(tg) > MAKS_TANGGAPAN:
        return [f"Tanggapan maksimal {MAKS_TANGGAPAN} karakter"]
    if baru != lama and baru not in TRANSISI[lama]:
        return [f"Status tidak bisa langsung dari {lama} ke {baru}. "
                f"Urutannya: Baru, Diproses, Selesai."]
    if baru == "Selesai" and len(tg) < 5:
        return ["Isi tanggapan (min. 5 karakter) sebelum menandai Selesai"]
    return []


def filter_items(items, q="", status="", kategori=""):
    q = (q or "").lower()
    return [x for x in items
            if (not status or x["status"] == status)
            and (not kategori or x["kategori"] == kategori)
            and (not q or q in " ".join(
                [x.get("kode") or "", x["nama"], x["nim"], x["isi"]]).lower())]


def urutkan_admin(items):
    """Antrean kerja petugas: tiket aktif dulu (Baru lalu Diproses, yang terlama paling atas),
    tiket Selesai di bawah (yang terbaru paling atas)."""
    prioritas = {"Baru": 0, "Diproses": 1}
    aktif = sorted((x for x in items if x["status"] != "Selesai"),
                   key=lambda x: (prioritas.get(x["status"], 9), x["tanggal"], x.get("no") or 0))
    selesai = sorted((x for x in items if x["status"] == "Selesai"),
                     key=lambda x: x.get("diperbarui") or x["tanggal"], reverse=True)
    return aktif + selesai


def lewat_sla(item, sekarang):
    """Teks peringatan jika tiket terlalu lama tanpa tindak lanjut, selain itu None."""
    batas = BATAS_SLA_HARI.get(item["status"])
    if batas is None:
        return None
    sejak = item["tanggal"]
    if item["status"] != "Baru":
        sejak = item.get("diperbarui") or sejak
    hari = (datetime.strptime(sekarang, FMT_WAKTU) - datetime.strptime(sejak, FMT_WAKTU)).days
    if hari < batas:
        return None
    return (f"Belum ditanggapi {hari} hari" if item["status"] == "Baru"
            else f"Tanpa pembaruan {hari} hari")
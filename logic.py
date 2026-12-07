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

# ---------- Statistik dashboard ----------


def format_durasi(hari):
    if hari is None:
        return "-"
    if hari < 1:
        return f"{max(1, round(hari * 24))} jam"
    return f"{hari:.1f}".replace(".", ",") + " hari"


def statistik(items, selesai_map, sekarang, hari=7):
    """Ringkasan untuk dashboard petugas. selesai_map: id tiket -> waktu terakhir Selesai."""
    counts = {s: 0 for s in STATUS}
    kategori = {k: 0 for k in KATEGORI}
    per_hari, durasi = {}, []
    for x in items:
        counts[x["status"]] = counts.get(x["status"], 0) + 1
        if x["kategori"] in kategori:
            kategori[x["kategori"]] += 1
        per_hari[x["tanggal"][:10]] = per_hari.get(x["tanggal"][:10], 0) + 1
        if x["status"] == "Selesai" and selesai_map.get(x["id"]):
            selisih = (datetime.strptime(selesai_map[x["id"]], FMT_WAKTU)
                       - datetime.strptime(x["tanggal"], FMT_WAKTU))
            durasi.append(selisih.total_seconds() / 86400)
    hari_ini = datetime.strptime(sekarang, FMT_WAKTU)
    tren = []
    for i in range(hari - 1, -1, -1):
        d = (hari_ini - timedelta(days=i)).date()
        tren.append({"label": HARI[d.weekday()], "tgl": d.strftime("%d/%m"),
                     "n": per_hari.get(d.isoformat(), 0)})
    puncak = max(t["n"] for t in tren)
    for t in tren:
        t["persen"] = round(t["n"] / puncak * 100) if puncak else 0
    total = len(items)
    return {
        "total": total, "counts": counts, "kategori": kategori, "tren": tren,
        "rata_selesai": sum(durasi) / len(durasi) if durasi else None,
        "persen_selesai": round(counts["Selesai"] / total * 100) if total else 0,
        "terlambat": sum(1 for x in items if lewat_sla(x, sekarang)),
    }


# ---------- Tampilan untuk mahasiswa ----------
_LABEL = {"Baru": "Pengaduan dikirim", "Diproses": "Sedang diproses petugas",
          "Selesai": "Selesai ditangani"}


def timeline(riwayat):
    """Ubah riwayat status (urut waktu) menjadi langkah-langkah timeline.
    Langkah yang sudah terjadi 'on'; langkah ke depan ditampilkan abu-abu."""
    langkah, sebelumnya = [], None
    for r in riwayat:
        langkah.append({"label": _LABEL[r["status"]], "waktu": r["waktu"], "on": True,
                        "link": False})
        sebelumnya = r["status"]
    if not riwayat:
        return langkah
    for a, b in zip(langkah, langkah[1:]):
        a["link"] = b["on"]
    for s in STATUS[STATUS.index(sebelumnya) + 1:]:
        langkah.append({"label": _LABEL[s], "waktu": None, "on": False, "link": False})
    if len(langkah) > len(riwayat):
        langkah[len(riwayat) - 1]["link"] = False
    return langkah

# ---------- Pembatas percobaan (anti brute-force) ----------


class RateLimiter:
    """Blokir kunci (mis. alamat IP) setelah `maks` kegagalan dalam `jendela` detik."""

    def __init__(self, maks, jendela, waktu=time.monotonic):
        self.maks, self.jendela, self.waktu = maks, jendela, waktu
        self._gagal, self._lock = {}, threading.Lock()

    def _terbaru(self, kunci):
        batas = self.waktu() - self.jendela
        recent = [t for t in self._gagal.get(kunci, []) if t > batas]
        if recent:
            self._gagal[kunci] = recent
        else:
            self._gagal.pop(kunci, None)
        return recent

    def diblokir(self, kunci):
        with self._lock:
            return len(self._terbaru(kunci)) >= self.maks

    def catat_gagal(self, kunci):
        with self._lock:
            self._gagal[kunci] = self._terbaru(kunci) + [self.waktu()]

    def reset(self, kunci):
        with self._lock:
            self._gagal.pop(kunci, None)

import pytest
import logic

OK = {"nama": "Budi", "nim": "A2011010001", "kategori": "Akademik",
      "isi": "Jadwal kuliah bentrok"}


def tiket(**kw):
    return {**OK, "status": "Baru", **kw}


# ---------- validasi ----------
def test_data_kosong_ditolak():
    assert len(logic.validate({})) >= 3


def test_nim_tanpa_huruf_ditolak():
    assert logic.validate({**OK, "nim": "2011010001"})


def test_nim_dua_huruf_ditolak():
    assert logic.validate({**OK, "nim": "AB11010001"})


def test_nim_huruf_kecil_diterima():
    assert logic.validate({**OK, "nim": "a2011010001"}) == []


def test_data_valid():
    assert logic.validate(OK) == []


def test_nama_hanya_angka_atau_simbol_ditolak():
    assert logic.validate({**OK, "nama": "12345"})
    assert logic.validate({**OK, "nama": "  !!  "})


def test_isi_hanya_spasi_ditolak():
    assert logic.validate({**OK, "isi": "a" + " " * 30 + "b"})


@pytest.mark.parametrize("field,batas", [("nama", logic.MAKS_NAMA), ("isi", logic.MAKS_ISI)])
def test_batas_panjang(field, batas):
    assert logic.validate({**OK, field: "a" * batas}) == []
    assert logic.validate({**OK, field: "a" * (batas + 1)})


# ---------- duplikat & batas tiket aktif ----------
def test_duplikat_ditolak():
    assert logic.check_new([tiket()], OK) and "sama" in logic.check_new([tiket()], OK)[0]


def test_duplikat_abaikan_huruf_besar_dan_spasi():
    d = {**OK, "isi": "  JADWAL   kuliah\nbentrok "}
    assert logic.is_duplicate([tiket()], d)


def test_duplikat_nim_lain_boleh():
    assert not logic.is_duplicate([tiket(nim="B2011010002")], OK)


def test_tiket_selesai_boleh_diajukan_lagi():
    assert logic.check_new([tiket(status="Selesai")], OK) == []


def test_batas_tiket_aktif_per_nim():
    aktif = [tiket(isi=f"Masalah nomor {i} di kampus") for i in range(logic.MAX_AKTIF_PER_NIM)]
    assert "tiket aktif" in logic.check_aturan(aktif, OK)[0]
    aktif[0]["status"] = "Selesai"  # satu selesai -> slot kosong lagi
    assert logic.check_aturan(aktif, OK) == []


# ---------- kode tiket ----------
def test_format_dan_nomor_kode():
    assert logic.format_kode(7) == "PGD-0007"
    assert logic.nomor_kode("PGD-0007") == 7
    assert logic.nomor_kode("PGD-xx") is None and logic.nomor_kode(None) is None


# ---------- alur status ----------
@pytest.mark.parametrize("lama,baru,tg", [
    ("Baru", "Diproses", ""), ("Diproses", "Selesai", "Sudah diperbaiki"),
    ("Diproses", "Diproses", "Catatan"),
])
def test_transisi_valid(lama, baru, tg):
    assert logic.validate_update(lama, baru, tg) == []


@pytest.mark.parametrize("lama,baru", [("Baru", "Selesai"), ("Diproses", "Baru"),
                                       ("Selesai", "Baru"), ("Selesai", "Diproses")])
def test_transisi_tidak_boleh_loncat_atau_mundur(lama, baru):
    assert logic.validate_update(lama, baru, "Tanggapan cukup panjang")


def test_selesai_wajib_tanggapan():
    assert logic.validate_update("Diproses", "Selesai", "")
    assert logic.validate_update("Diproses", "Selesai", "ok")  # < 5 karakter


def test_status_ngawur_ditolak():
    assert logic.validate_update("Baru", "Ngawur", "x")
    assert logic.validate_update("Ngawur", "Baru", "x")


def test_tanggapan_terlalu_panjang():
    assert logic.validate_update("Baru", "Diproses", "a" * (logic.MAKS_TANGGAPAN + 1))


# ---------- tampilan admin ----------
def test_filter_cari_dan_status():
    items = [tiket()]
    assert len(logic.filter_items(items, "jadwal", "")) == 1
    assert logic.filter_items(items, "", "Selesai") == []


def test_urutan_admin_aktif_terlama_dulu_selesai_di_bawah():
    a = tiket(kode="A", tanggal="2026-01-02 08:00:00", no=2)
    b = tiket(kode="B", tanggal="2026-01-01 08:00:00", no=1)
    c = tiket(kode="C", status="Diproses", tanggal="2026-01-01 07:00:00", no=0)
    d = tiket(kode="D", status="Selesai", tanggal="2026-01-01 06:00:00", diperbarui="2026-01-09")
    e = tiket(kode="E", status="Selesai", tanggal="2026-01-01 05:00:00", diperbarui="2026-01-10")
    assert [x["kode"] for x in logic.urutkan_admin([d, a, e, c, b])] == ["B", "A", "C", "E", "D"]


def test_sla_tiket_terlambat():
    sekarang = "2026-01-10 08:00:00"
    baru = tiket(tanggal="2026-01-05 08:00:00")
    assert "5 hari" in logic.lewat_sla(baru, sekarang)
    assert logic.lewat_sla(tiket(tanggal="2026-01-09 08:00:00"), sekarang) is None
    proses = tiket(status="Diproses", tanggal="2026-01-01 08:00:00",
                   diperbarui="2026-01-02 08:00:00")
    assert "Tanpa pembaruan 8 hari" == logic.lewat_sla(proses, sekarang)
    assert logic.lewat_sla(tiket(status="Selesai", tanggal="2025-01-01 08:00:00"),
                           sekarang) is None


# ---------- timeline ----------
def _r(*status):
    return [{"status": s, "waktu": f"2026-01-0{i + 1} 08:00:00"} for i, s in enumerate(status)]


def test_timeline_tiket_baru():
    t = logic.timeline(_r("Baru"))
    assert [x["on"] for x in t] == [True, False, False]
    assert not any(x["link"] for x in t)


def test_timeline_diproses_dan_selesai():
    t = logic.timeline(_r("Baru", "Diproses"))
    assert [x["on"] for x in t] == [True, True, False]
    assert [x["link"] for x in t] == [True, False, False]
    t = logic.timeline(_r("Baru", "Diproses", "Selesai"))
    assert all(x["on"] for x in t) and len(t) == 3


# ---------- rate limiter ----------
def test_rate_limiter_blokir_dan_pulih():
    jam = [0.0]
    rl = logic.RateLimiter(maks=3, jendela=60, waktu=lambda: jam[0])
    for _ in range(3):
        assert not rl.diblokir("ip")
        rl.catat_gagal("ip")
    assert rl.diblokir("ip") and not rl.diblokir("ip-lain")
    jam[0] = 61  # jendela lewat -> boleh lagi
    assert not rl.diblokir("ip")


def test_rate_limiter_reset():
    rl = logic.RateLimiter(maks=1, jendela=60)
    rl.catat_gagal("ip")
    assert rl.diblokir("ip")
    rl.reset("ip")
    assert not rl.diblokir("ip")


def selesai(**kw):
    return tiket(status="Selesai", tanggal="2026-01-01 08:00:00", **kw)


def test_format_durasi():
    assert logic.format_durasi(None) == "-"
    assert logic.format_durasi(0.5) == "12 jam"
    assert logic.format_durasi(0.001) == "1 jam"
    assert logic.format_durasi(2.46) == "2,5 hari"


SEKARANG = "2026-01-10 08:00:00"


def test_statistik_lengkap():
    a = tiket(id="a", tanggal="2026-01-10 07:00:00")
    b = selesai(id="b", kategori="Fasilitas")
    c = selesai(id="c")
    st = logic.statistik([a, b, c], {"b": "2026-01-03 08:00:00", "c": "2026-01-05 08:00:00"},
                         SEKARANG)
    assert st["total"] == 3 and st["counts"] == {"Baru": 1, "Diproses": 0, "Selesai": 2}
    assert st["rata_selesai"] == pytest.approx(3.0)
    assert st["persen_selesai"] == 67 and st["kategori"]["Fasilitas"] == 1
    assert len(st["tren"]) == 7 and st["tren"][-1]["n"] == 1 and st["tren"][-1]["persen"] == 100
    assert st["tren"][0]["n"] == 0


def test_statistik_kosong():
    st = logic.statistik([], {}, SEKARANG)
    assert st["total"] == 0 and st["rata_selesai"] is None
    assert st["persen_selesai"] == 0 and all(t["persen"] == 0 for t in st["tren"])


def test_filter_kategori():
    items = [tiket(), tiket(kategori="Fasilitas")]
    assert len(logic.filter_items(items, "", "", "Fasilitas")) == 1

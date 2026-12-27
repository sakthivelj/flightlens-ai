import io
import time

import pytest
from fastapi.testclient import TestClient
from make_log import make

from app import main, series, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    main._recent.clear()
    with TestClient(main.app) as c:
        yield c


def send(client, path, name="flight.bin"):
    return client.post("/api/flights", files={"file": (name, path.read_bytes())})


def wait(client, id):
    for _ in range(300):
        f = client.get(f"/api/flights/{id}").json()
        if f["status"] in ("done", "failed"):
            return f
        time.sleep(0.1)
    raise AssertionError("analysis did not finish")


def test_whole_journey(client, tmp_path):
    make(tmp_path / "a.bin", "gps_loss")
    r = send(client, tmp_path / "a.bin", "../../evil<b>.bin")
    assert r.status_code == 202
    id = r.json()["id"]
    f = wait(client, id)
    assert f["status"] == "done", f["error"]
    assert f["filename"] == "evil<b>.bin"
    assert not (store.folder(id) / "upload").exists()  # the raw log is not kept

    s = client.get(f"/api/flights/{id}/series", params={"names": "alt,gps_speed,nope", "points": 100}).json()
    assert set(s) == {"alt", "gps_speed"}
    assert max(s["alt"]["v"]) == pytest.approx(20, abs=0.1)  # peaks survive reduction
    assert None in s["gps_speed"]["v"]  # the outage is a gap, not a line
    zoom = client.get(f"/api/flights/{id}/series", params={"names": "alt", "t0": 10, "t1": 12}).json()
    assert 10 <= zoom["alt"]["t"][0] and zoom["alt"]["t"][-1] <= 12

    pdf = client.get(f"/api/flights/{id}/report.pdf")
    assert pdf.content[:5] == b"%PDF-"
    assert "149.0" not in client.get(f"/api/flights/{id}/export.json").text
    assert "149.0" in client.get(f"/api/flights/{id}/export.json?coords=1").text
    assert client.get(f"/api/flights/{id}/export.csv?names=alt").text.startswith("channel,time_s,value\nalt,")

    assert client.delete(f"/api/flights/{id}").status_code == 204
    assert client.get(f"/api/flights/{id}").status_code == 404
    assert not store.folder(id).exists()


def test_refuses_other_files(client):
    r = client.post("/api/flights", files={"file": ("a.bin", b"MZ not a log")})
    assert r.status_code == 400 and "not an ArduPilot" in r.json()["detail"]


def test_unreadable_log_reports_why(client):
    r = client.post("/api/flights", files={"file": ("a.bin", b"\xa3\x95\x80" + b"\0" * 300)})
    f = wait(client, r.json()["id"])
    assert f["status"] == "failed" and f["error"]
    assert client.get(f"/api/flights/{f['id']}/report.pdf").status_code == 409


def test_size_and_rate_limits(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_MB", 0)
    assert client.post("/api/flights", files={"file": ("a.bin", io.BytesIO(b"x" * 100_000))}).status_code == 413
    monkeypatch.setattr(main, "UPLOADS_PER_HOUR", 1)
    assert client.post("/api/flights", files={"file": ("a.bin", b"x")}).status_code == 400
    assert client.post("/api/flights", files={"file": ("a.bin", b"x")}).status_code == 429


def test_expired_flights_are_removed(client, monkeypatch):
    monkeypatch.setattr(store, "RETENTION_DAYS", 1e-9)
    id = store.create("old.bin", 1)
    time.sleep(1.1)
    assert client.get(f"/api/flights/{id}").status_code == 404
    store.purge()
    assert not store.folder(id).exists()


def test_unknown_and_hostile_ids(client):
    for id in ("nope", "..%2f..%2fapp", "%2e%2e"):
        assert client.get(f"/api/flights/{id}").status_code == 404


def test_reduce_keeps_extremes_and_gaps():
    import numpy as np
    t = np.concatenate([np.arange(0, 100, 0.01), np.arange(200, 300, 0.01)])
    v = np.sin(t)
    v[5000], v[15000] = 50, -50
    tt, vv = series.reduce(t, v, 200)
    assert 50 in vv and -50 in vv and vv.count(None) == 1 and len(tt) < 300
    assert tt == sorted(tt)


# --- hostile input ----------------------------------------------------------------------------


def text_log(*lines):
    return "\n".join(["FMT, 128, 89, FMT, BBnNZ, Type,Length,Name,Format,Columns", "FMT, 130, 75, MSG, QZ, TimeUS,Message",
                      "FMT, 133, 14, MODE, QZ, TimeUS,Mode", "FMT, 135, 14, BAT, Qf, TimeUS,Volt",
                      "FMT, 134, 28, GPS, QBffff, TimeUS,Status,Lat,Lng,Spd,HDop", "FMT, 129, 28, PARM, QNf, TimeUS,Name,Value", *lines])


def analyse_bytes(client, data):
    r = client.post("/api/flights", files={"file": ("a.log", data)})
    assert r.status_code == 202, r.text
    return wait(client, r.json()["id"])


def test_zero_length_record_type_is_refused(client, tmp_path):
    make(tmp_path / "a.bin", seconds=20)
    bad = b"\xa3\x95\x80" + bytes([200, 0]) + b"ZZZ\0".ljust(84, b"\0") + b"\xa3\x95" + bytes([200]) + b"\0" * 20
    f = analyse_bytes(client, (tmp_path / "a.bin").read_bytes() + bad)
    assert f["status"] == "failed" and "record length" in f["error"]


def test_padding_does_not_flood_the_server(tmp_path):
    import subprocess
    import sys
    make(tmp_path / "upload", seconds=20)
    with open(tmp_path / "upload", "ab") as f:
        f.write(b"\xff" * 300_000)
    p = subprocess.run([sys.executable, "-m", "app.worker", str(tmp_path)], capture_output=True, timeout=60)
    assert p.returncode == 0 and len(p.stderr) < 5000


def test_long_texts_and_extreme_numbers_still_give_a_report(client):
    f = analyse_bytes(client, text_log(
        "MSG, 1000000, ArduCopter V4.5.7", "MSG, 1000000, Frame: " + "x" * 200_000,
        *(f"MODE, {1000000 + i}, name{i}{'y' * 500}" for i in range(1500)),
        *(f"BAT, {2000000 + i * 100000}, {v}" for i, v in enumerate((1e308, -1.7e308, 5, 12, 12))),
        *(f"GPS, {2000000 + i * 100000}, 3, 10, {v}, 1, 1" for i, v in enumerate((1.7e308, "inf", 20)))))
    assert f["status"] == "done", f["error"]
    assert client.get(f"/api/flights/{f['id']}/report.pdf").content[:5] == b"%PDF-"


def test_too_many_arm_events_are_refused(tmp_path):
    from make_log import record

    from app.analysis import analyse
    from app.parsers import LogError, parse
    make(tmp_path / "a", seconds=20)
    events = b"".join(record("EV", 1_000_000 + i * 1000, (10, 28, 18, 11)[i % 4]) for i in range(20_000))
    (tmp_path / "a").write_bytes((tmp_path / "a").read_bytes() + events)
    with pytest.raises(LogError, match="more often"):
        analyse(parse(tmp_path / "a"))


def test_exports_hide_positions_in_any_text(client):
    f = analyse_bytes(client, text_log("PARM, 1000000, BCN_LATITUDE, 51.123456", "PARM, 1000000, BCN_LONGITUDE, 4.567891",
                                       "MSG, 1000000, Frame: x 51.123456", "MSG, 2000000, at 51.123456"))
    text = client.get(f"/api/flights/{f['id']}/export.json").text
    assert "51.12" not in text and "4.567" not in text


def test_only_one_file_and_no_text_fields(client):
    r = client.post("/api/flights", files={"file": ("a.bin", b"x")}, data={"note": "y"})
    assert r.status_code == 400 and "Too many fields" in r.json()["detail"]
    assert client.post("/api/flights", files={"other": ("a.bin", b"x")}).status_code == 400


def test_ipv6_visitors_are_counted_by_network(client, monkeypatch):
    monkeypatch.setattr(main, "PROXY_HOPS", 1)
    monkeypatch.setattr(main, "UPLOADS_PER_HOUR", 2)
    codes = [client.post("/api/flights", files={"file": ("a", b"x")}, headers={"x-forwarded-for": f"2001:db8:1:2::{i}"}).status_code
             for i in range(1, 4)]
    assert codes == [400, 400, 429]


def test_full_queue_is_refused(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_QUEUE", 1)
    store.create("waiting.bin", 1)
    assert client.post("/api/flights", files={"file": ("a.bin", b"x")}).status_code == 503


def test_purge_keeps_an_upload_that_starts_meanwhile(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    store.init()
    original, new = store._run, []

    def run(sql, *args):
        rows = original(sql, *args)
        if sql == "SELECT id FROM flights" and not new:
            new.append(None)
            new[0] = store.create("new.bin", 1)
        return rows
    monkeypatch.setattr(store, "_run", run)
    store.purge()
    assert store.folder(new[0]).exists()

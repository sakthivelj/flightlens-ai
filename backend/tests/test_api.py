import base64
import io
import json
import re
import time
import zlib

import polars as pl
import pytest
from fastapi.testclient import TestClient
from make_log import make

from app import main, privacy, report, series, store
from app.analysis import analyse
from app.parsers import parse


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


# --- second review ----------------------------------------------------------------------------


def pdf_text(content):
    """The text of our own PDFs, which use the built-in fonts and one string per piece of a line."""
    pages = [zlib.decompress(base64.a85decode(s.strip().removesuffix(b"~>")))
             for s in re.findall(rb"/ASCII85Decode /FlateDecode.*?stream\r?\n(.*?)endstream", content, re.S)]
    parts = re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", b"\n".join(pages))
    text = " ".join(re.sub(rb"\\([()\\])", rb"\1", p).decode("cp1252") for p in parts)
    return re.sub(r"\s+", " ", text)


@pytest.fixture
def result(tmp_path):
    """(analysis, folder with no series) of a flight, to change and print."""
    make(tmp_path / "a", "crash")
    pl.DataFrame(schema={"channel": pl.String, "t": pl.Float64, "v": pl.Float64}).write_parquet(tmp_path / "series.parquet")
    return analyse(parse(tmp_path / "a"))[0], tmp_path


def printed(a, folder, coords=False):
    return pdf_text(report.build({"filename": "a.bin"}, a, folder, coords))


def test_results_of_version_01_say_what_was_not_checked(client, tmp_path):
    make(tmp_path / "a.bin")
    id = send(client, tmp_path / "a.bin").json()["id"]
    a = wait(client, id)["analysis"]
    assert "outdated" not in a and "No incident was detected" in pdf_text(client.get(f"/api/flights/{id}/report.pdf").content)
    for key in ("ekf", "motors", "spectrum", "incidents"):
        del a[key]
    del a["track"]["waypoints"]
    (store.folder(id) / "analysis.json").write_text(json.dumps(a | {"engine_version": "0.1.0"}), "utf-8")
    for coords in (0, 1):
        r = client.get(f"/api/flights/{id}/report.pdf?coords={coords}")
        text = pdf_text(r.content)
        assert r.status_code == 200 and text.count("An earlier version of FlightLens AI made this analysis") == 3
        assert "No incident was detected" not in text and "no estimator records" not in text
        got = client.get(f"/api/flights/{id}/export.json?coords={coords}").json()["analysis"]
        assert got["outdated"] == store.OUTDATED and not {"incidents", "ekf", "motors", "spectrum"} & set(got)
        assert "waypoints_local" not in got["track"]
    assert "incidents" not in client.get(f"/api/flights/{id}").json()["analysis"]  # this is how the web app knows


def test_pdf_keeps_the_whole_chain_of_events(result):
    a, folder = result
    x = a["incidents"][0]
    x["before"] = [{"t": i, "text": f"earlier{i}.", "source": "ERR", "confirmed": True} for i in range(20)]
    x["evidence"] = [{"t": i, "text": f"fact{i}.", "source": "ERR"} for i in range(12)]
    text = printed(a, folder)
    assert all(f"earlier{i}." in text for i in range(20)) and all(f"fact{i}." in text for i in range(12))


def test_pdf_draws_every_motor():
    n = 14
    spec = {"title": "Motor outputs", "unit": "%", "kind": "time", "lines": [], "channels": [f"m{i}" for i in range(n)]}
    data = {f"m{i}": ([0, 1, 2], [i, i, i + 1]) for i in range(n)}
    block = report._chart(spec, data, {k: {"label": f"Motor {k}"} for k in data}, 2)
    legend, drawing = block._content[0].text, block._content[1]
    assert all(f"Motor m{i}<" in legend + "<" or f"Motor m{i}&" in legend for i in range(n))
    assert sum(type(s).__name__ == "PolyLine" for s in drawing.contents) == n


def test_simulation_is_not_called_the_ardupilot_simulator(result):
    a, folder = result
    a["source"]["format"] = "PX4 ULog"
    text = printed(a, folder)
    assert "recorded in a simulation" in text and "SITL" not in text and "ArduPilot simulator" not in text


def test_export_leaves_out_distant_missions_and_position_parameters(result):
    a, _ = result
    a["track"]["home"] = {"lat": 47.3977418, "lon": 179.9999}
    a["track"]["waypoints"] = [{"seq": i, "name": "Waypoint", "lat": lat, "lon": lon, "alt": None}
                               for i, (lat, lon) in enumerate(((47.3977418, -179.9999), (0.0, 179.9), (40.0, 170.0)))]
    a["parameters"] = {"SIH_LOC_LAT0": 47.39, "SIH_LOC_LON0": 8.54, "BCN_LATITUDE": 1.0, "PLATFORM": 3.0}
    out = privacy.anonymise(a)
    assert [w["seq"] for w in out["track"]["waypoints_local"]] == [0]
    assert out["track"]["waypoints_local"][0]["east_m"] == pytest.approx(15, abs=1)  # across the date line
    assert "2 mission items were left out" in out["track"]["note"]
    assert out["parameters"] == {"PLATFORM": 3.0}


@pytest.mark.parametrize("text", [
    "home 47.397 8.545", "home 47.397N, 8.545E", "47\u00b023'51.9\"N 8\u00b032'44.1\"E", "47\u00b0 23.865' N", "47 23 51.9 N",
    "47,3977418 8,5455939", "lon 5455939", "LAT=5455939", "lat: 47.397", "lng_e7=5455939", "4723.8654,N", "at 473977418"])
def test_positions_in_any_notation_are_removed(result, text):
    a, _ = result
    a["events"][0]["title"] = a["findings"][0]["evidence"][0]["text"] = a["modes"][0]["name"] = text
    a["findings"][0]["evidence"][0]["source"] = "STATUSTEXT"
    out = privacy.anonymise(a)
    for got in (out["events"][0]["title"], out["findings"][0]["evidence"][0]["text"], out["modes"][0]["name"]):
        assert "[position]" in got and not re.search(r"\d", got)


@pytest.mark.parametrize("text", ["Battery 1: lowest 14.25 V at 12.5 %", "Roll 45\u00b0, limit 30\u00b0", "1,234,567 bytes",
                                  "V4.5.7 (abcdef12)", "Flat 5 m, plateau 7", "Motor 3 at 1200 rpm for 10 30 20 s"])
def test_other_numbers_stay(text):
    assert privacy.scrub(text) == text


def test_scrubbing_a_hostile_text_is_quick():
    start = time.perf_counter()
    for text in ("1 " * 50_000, "lat " * 25_000, "1\u00b0" * 50_000, "9" * 100_000, "lat" + " " * 100_000, "1.234 " * 17_000):
        privacy.scrub(text)
    assert time.perf_counter() - start < 2

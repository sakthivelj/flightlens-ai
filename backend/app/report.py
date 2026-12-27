"""The PDF report. Uses the same stored results as the screens, so the two cannot disagree."""
import io
import math
from datetime import UTC, datetime
from itertools import cycle
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import series
from .analysis import clock
from .privacy import local_track, scrub_name, scrub_texts

NAVY, CYAN, GREY, RULE = (colors.HexColor(c) for c in ("#0b1b33", "#0e7490", "#55627a", "#d5dbe5"))
STATUS = {"normal": ("NORMAL", "#15803d"), "information": ("INFORMATION", "#1d4ed8"), "warning": ("WARNING", "#b45309"),
          "critical": ("CRITICAL", "#b91c1c"), "insufficient_data": ("NOT ENOUGH DATA", "#64748b"),
          "unsupported": ("NOT SUPPORTED", "#64748b")}
LINES = ["#0e7490", "#c2410c", "#6d28d9", "#15803d", "#be185d", "#a16207", "#1d4ed8", "#dc2626",
         "#0f172a", "#7f9c1d", "#a78bfa", "#94a3b8"]
WIDTH = A4[0] - 36 * mm - 12  # page margins and frame padding
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12.5, textColor=NAVY)
SMALL = ParagraphStyle("small", BODY, fontSize=7.5, leading=10, textColor=GREY)
H1 = ParagraphStyle("h1", BODY, fontName="Helvetica-Bold", fontSize=18, leading=22)
H2 = ParagraphStyle("h2", BODY, fontName="Helvetica-Bold", fontSize=12, leading=15, spaceBefore=12, spaceAfter=5, textColor=CYAN, keepWithNext=1)
H3 = ParagraphStyle("h3", BODY, fontName="Helvetica-Bold", fontSize=9.5, leading=13)
CHARTS = ["altitude", "speed", "battery_voltage", "battery_current", "vibration", "clipping", "gps_sats", "gps_hdop",
          "board_voltage", "throttle", "px4_vibration", "px4_battery", "ekf_ratios", "motor_outputs"]


def P(text, style=BODY):
    """Paragraph from untrusted text: log messages must not be read as markup, and must fit the built-in fonts."""
    text = str(text)
    text = (text if len(text) <= 1500 else text[:1500] + "...").replace("\u03a9", "ohm").replace("\u2212", "-")
    return Paragraph(escape(text).encode("cp1252", "replace").decode("cp1252"), style)


def _show(m):
    if m["value"] is None:
        return "Not available"
    return f"{m['value']:,g} {m['unit']}".strip() if not isinstance(m["value"], str) else m["value"]


def _table(rows, widths, header=True):
    t = Table(rows, widths, repeatRows=1 if header else 0)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 0)]
    if header:
        style.append(("LINEBELOW", (0, 0), (-1, 0), 0.9, NAVY))
    t.setStyle(TableStyle(style))
    return t


def _metrics(items):
    return _table([[P(m["label"]), P(_show(m), H3), P(m["note"], SMALL)] for m in items],
                  [WIDTH * 0.3, WIDTH * 0.22, WIDTH * 0.48], header=False)


def _badge(status):
    text, col = STATUS[status]
    return Paragraph(f'<font color="{col}"><b>{text}</b></font>', SMALL)


def _nice(lo, hi, n=4):
    """Round tick positions covering lo to hi."""
    raw = (hi - lo) / n or 1
    mag = 10 ** math.floor(math.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    first = math.ceil(lo / step - 1e-9) * step
    return [first + i * step for i in range(int((hi - first) / step + 1e-9) + 1)]


def _chart(spec, data, channels, duration):
    shown = [(n, data[n]) for n in spec["channels"] if n in data and len(data[n][0])]
    if not shown or spec["kind"] != "time":
        return None
    w, h, left, bottom, top = WIDTH, 118, 38, 18, 8
    values = [v for _, (_, vs) in shown for v in vs if v is not None]
    lo, hi = min(values), max(values)
    # Draw a limit only when the data comes near it, or it would flatten the curve.
    limits = [x for x in spec["lines"] if lo - (hi - lo) <= x["value"] <= hi + (hi - lo)]
    lo, hi = min([lo, *(x["value"] for x in limits)]), max([hi, *(x["value"] for x in limits)])
    pad = (hi - lo) * 0.06 or max(abs(hi) * 0.05, 0.5)
    lo, hi = lo - pad, hi + pad
    sx = lambda t: left + t / max(duration, 1e-9) * (w - left - 4)
    sy = lambda v: bottom + (v - lo) / (hi - lo) * (h - bottom - top)
    d = Drawing(w, h)
    for y in _nice(lo, hi):
        d.add(Line(left, sy(y), w - 4, sy(y), strokeColor=RULE, strokeWidth=0.4))
        d.add(String(left - 4, sy(y) - 2.5, f"{y:g}", fontSize=6.5, fillColor=GREY, textAnchor="end"))
    for x in _nice(0, duration, 6):
        d.add(String(sx(x), bottom - 10, clock(x)[:-2], fontSize=6.5, fillColor=GREY, textAnchor="middle"))
    for x in limits:
        col = colors.HexColor(STATUS[x["status"]][1])
        d.add(Line(left, sy(x["value"]), w - 4, sy(x["value"]), strokeColor=col, strokeWidth=0.7, strokeDashArray=[3, 2]))
        d.add(String(w - 6, sy(x["value"]) + 2, x["label"], fontSize=6, fillColor=col, textAnchor="end"))
    legend = []
    for (n, (ts, vs)), col in zip(shown, cycle(LINES)):
        run = []
        for t, v in zip(ts + [0], vs + [None]):  # None ends a run: gaps stay open
            if v is None:
                if len(run) >= 4:
                    d.add(PolyLine(run, strokeColor=colors.HexColor(col), strokeWidth=0.8))
                run = []
            else:
                run += [sx(t), sy(v)]
        legend.append(f'<font color="{col}">\u2022</font> {escape(channels[n]["label"])}')
    title = f"<b>{escape(spec['title'])}</b>" + (f" ({spec['unit']})" if spec["unit"] else "") + "&nbsp;&nbsp;&nbsp;"
    return KeepTogether([Paragraph(title + "&nbsp;&nbsp;".join(legend), SMALL), d, Spacer(1, 4)])


def _path(track):
    segs = [s for s in local_track(track) if s]
    if not segs:
        return P("No GPS path was recorded.")
    xs, ys = [p["east_m"] for s in segs for p in s] + [0], [p["north_m"] for s in segs for p in s] + [0]
    size, h = WIDTH, 220
    scale = min((size - 20) / max(max(xs) - min(xs), 5), (h - 34) / max(max(ys) - min(ys), 5))
    ox, oy = size / 2 - (max(xs) + min(xs)) / 2 * scale, h / 2 + 8 - (max(ys) + min(ys)) / 2 * scale
    d = Drawing(size, h)
    d.add(Rect(0, 0, size, h, fillColor=colors.HexColor("#f7f9fc"), strokeColor=RULE))
    for s in segs:
        pts = [c for p in s for c in (ox + p["east_m"] * scale, oy + p["north_m"] * scale)]
        if len(s) > 1:
            d.add(PolyLine(pts, strokeColor=CYAN, strokeWidth=1.1))
    if track["home"]:
        d.add(Circle(ox, oy, 3.5, fillColor=colors.HexColor("#15803d"), strokeColor=colors.white))
        d.add(String(ox + 6, oy - 2, "Home", fontSize=7, fillColor=NAVY))
    bar = _nice(0, 90 / scale, 2)[-1] or 1
    d.add(Line(10, 10, 10 + bar * scale, 10, strokeColor=NAVY, strokeWidth=1.2))
    d.add(String(10, 14, f"{bar:g} m", fontSize=7, fillColor=NAVY))
    d.add(String(size - 8, 8, "North is up", fontSize=7, fillColor=GREY, textAnchor="end"))
    return d


def _incidents(a):
    """What happened, what came before it and what may explain it. Recorded and possible stay apart."""
    out = [P("Incidents", H2)]
    if "outdated" in a:
        return out + [P(a["outdated"])]
    items = a["incidents"]
    if not items:
        return out + [P("No incident was detected. This does not prove that nothing happened.")]
    order = ("critical", "warning", "information")
    shown = sorted(sorted(items, key=lambda i: order.index(i["status"]))[:12], key=lambda i: i["t"])
    line = lambda e: f"{clock(e['t']) + ': ' if e['t'] is not None else ''}{e['text']} [{e['source']}]"
    for x in shown:
        out.append(KeepTogether([
            _badge(x["status"]), P(f"{x['title']} at {clock(x['t'])}", H3), P(x["summary"]),
            P(("Recorded by the autopilot" if x["confirmed"] else "Found by analysis, not recorded by the autopilot")
              + f". Confidence that it happened: {x['confidence']}.", SMALL)]))
        out += [P(f"Evidence: {line(e)}", SMALL) for e in x["evidence"]]
        if x["before"]:
            out += [P("Before it", H3), *[P(line(e) + ("" if e["confirmed"] else " (found by analysis)"), SMALL) for e in x["before"]]]
        if x["factors"]:
            out += [P("Possible contributing factors (not proven)", H3)]
            for c in x["factors"]:
                out.append(P(f"{c['text']} Confidence: {c['confidence']}.", SMALL))
                out += [P(f"Evidence: {line(e)}", SMALL) for e in c["evidence"]]
        for label, texts in (("Other explanations", x["alternatives"]), ("Data that would help", x["missing"]),
                             ("Inspect", x["inspection"])):
            if texts:
                out.append(P(f"{label}: " + " ".join(t.rstrip(".") + "." for t in texts), SMALL))
        out.append(Spacer(1, 8))
    if len(shown) < len(items):
        out.append(P(f"{len(shown)} of {len(items)} incidents shown, the most serious ones. The full list is in the JSON export.", SMALL))
    return out


def _motors(m):
    out = [P(m["note"])]
    if m["motors"]:
        cell = lambda v, unit: "-" if v is None else f"{v:,g}{unit}"
        out.append(_table([[P(h, SMALL) for h in ("Motor", "Output", "Mean", "Highest", "At limit", "Speed", "ESC temp.", "Current")]]
                          + [[P(x["number"]), P(x["output"], SMALL), P(cell(x["mean_pct"], " %")), P(cell(x["max_pct"], " %")),
                              P(cell(x["saturated_pct"], " %")), P(cell(x["rpm"], " rpm")), P(cell(x["temp_max"], " \u00b0C")),
                              P(cell(x["current"], " A"))] for x in m["motors"][:32]], [WIDTH / 8] * 8))
    return out + ([_metrics(m["metrics"])] if m["metrics"] else [])


def _mission(m):
    out = [P(m["note"])] if m["note"] else []
    if m["metrics"]:
        out.append(_metrics(m["metrics"]))
    if m["items"]:
        alt = lambda x: "-" if x["alt"] is None else f"{x['alt']:,g} m {x['alt_ref']}".strip()
        near = lambda c: "-" if c is None else f"{c['m']:,g} m at {clock(c['t'])}"
        out.append(_table([[P(h, SMALL) for h in ("Item", "Command", "Altitude", "From the item before", "Started", "Closest pass")]]
                          + [[P(x["seq"]), P(x["name"] + (f": {x['detail']}" if x["detail"] else "")), P(alt(x)),
                              P("-" if x["leg_m"] is None else f"{x['leg_m']:,g} m"), P(", ".join(map(clock, x["started"][:5])) or "-"),
                              P(near(x["closest"]))] for x in m["items"][:60]],
                          [WIDTH * w for w in (0.07, 0.27, 0.2, 0.17, 0.12, 0.17)]))
        if len(m["items"]) > 60:
            out.append(P(f"60 of {len(m['items'])} items shown. The full list is in the JSON export.", SMALL))
    return out


def _spectrum(s):
    out = [P(s["note"])]
    for x in s["sources"]:
        peaks = ", ".join(f"{p['hz']:g} Hz ({p['axis'].upper()})" + (f", {p['note']}" if p["note"] else "") for p in x["peaks"][:5])
        out.append(P(f"{x['label']} at {x['sample_hz']:g} samples per second: "
                     + (f"strongest peaks {peaks}" if peaks else "no clear peak") + ".", SMALL))
    return out


def build(flight: dict, a: dict, folder: Path, coords: bool) -> bytes:
    if not coords:
        a, flight = scrub_texts(a), flight | {"filename": scrub_name(flight["filename"])}
    src, score, cov = a["source"], a["score"], a["coverage"]
    story = [Paragraph('<font color="#0e7490">FlightLens AI</font>', H3), P("Flight analysis report", H1), P(flight["filename"]), Spacer(1, 6)]
    if src["simulated"]:
        t = Table([[Paragraph("<b>SIMULATED FLIGHT.</b> This log was recorded in a simulation, not on a real aircraft.", BODY)]], [WIDTH])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#b45309")), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef3c7"))]))
        story += [t, Spacer(1, 6)]
    fw = " ".join(filter(None, (src["firmware"], src["firmware_version"], src["firmware_hash"] and f"({src['firmware_hash']})")))
    story.append(_table([[P(k, SMALL), P(v or "Not recorded")] for k, v in (
        ("Vehicle", " ".join(filter(None, (src["vehicle_type"], src["frame"] and f"({src['frame']})")))), ("Firmware", fw),
        ("Flight controller", src["board"]), ("Log started (UTC)", src["started_at"] and src["started_at"][:19].replace("T", " ")),
        ("Sensors", ", ".join(f"{s['name']} ({s['detail']})" for s in src["sensors"])), ("Log format", src["format"]))],
        [WIDTH * 0.22, WIDTH * 0.78], header=False))
    for w in ([a["outdated"]] if "outdated" in a else []) + src["warnings"]:
        story.append(P(f"Note: {w}", SMALL))

    story += [P("Diagnostic score and data coverage", H2),
              P(f"Score: {score['value']} out of 100" if score["value"] is not None else "Score: not available", H3), P(score["explanation"])]
    story += [P(f"\u2212{d['points']}: {d['name']} ({STATUS[d['status']][0].lower()})") for d in score["deductions"]]
    story += [P(f"Data coverage: {cov['percent']}%", H3)]
    gaps = [f"{i['label']}: {i['detail']}" for i in cov["items"] if i["status"] != "available"]
    story += [P("Missing or partial: " + "; ".join(gaps) if gaps else "Every kind of data this version looks for was recorded."),
              P(score["disclaimer"], SMALL)]

    story += [P("Flight summary", H2), _metrics(a["overview"])]

    story += _incidents(a)

    story.append(P("Findings", H2))
    for x in a["findings"]:
        if x["status"] in ("normal", "unsupported", "insufficient_data"):
            continue
        block = [_badge(x["status"]), P(f"{x['name']} [{x['rule_id']} v{x['rule_version']}]", H3), P(x["simple"]), P(x["technical"], SMALL)]
        block += [P(f"Evidence{' at ' + clock(e['t']) if e['t'] is not None else ''}: {e['text']} [{e['source']}]", SMALL) for e in x["evidence"]]
        block += [P(f"Limit: {t['label']} {t['value']:g} {t['unit']} ({t['source']})", SMALL) for t in x["thresholds"]]
        if x["confidence"]:
            block.append(P(f"Confidence: {x['confidence']}", SMALL))
        story += [KeepTogether(block), Spacer(1, 7)]
    rows = [[P("Other checks", H3), P("Result", H3), P("Detail", H3)]]
    rows += [[P(x["name"]), _badge(x["status"]), P(x["simple"], SMALL)] for x in a["findings"]
             if x["status"] in ("normal", "unsupported", "insufficient_data")]
    if len(rows) > 1:
        story.append(_table(rows, [WIDTH * 0.3, WIDTH * 0.18, WIDTH * 0.52]))

    story += [P("Flight path", H2), _path(a["track"])]
    home = a["track"]["home"]
    story.append(P(f"Home: {home['lat']:.6f}, {home['lon']:.6f}. This report contains real coordinates." if coords and home else
                   "Shown in metres from home. Real coordinates are left out of this report.", SMALL))
    if a["track"]["outages"]:
        story.append(P("The path is broken where no GPS position was recorded: " + ", ".join(
            f"{clock(p)} to {clock(q)}" for p, q in a["track"]["outages"][:12])
            + (f" and {more} more" if (more := len(a["track"]["outages"]) - 12) > 0 else "") + ".", SMALL))

    specs = [c for c in a["charts"] if c["id"] in CHARTS]
    raw = series.read(folder, [n for c in specs for n in c["channels"]])
    data = {n: series.reduce(t, v, 900) for n, (t, v) in raw.items()}
    drawn = [c for c in (_chart(s, data, a["channels"], a["duration_s"]) for s in specs) if c]
    if drawn:
        story += [P("Graphs", H2), *drawn]
    if "mission" in a:  # not in the results of version 0.2 and older
        story += [P("Mission", H2), *_mission(a["mission"])]
    story += [P("Battery", H2), _metrics(a["battery"]), P("Vibration", H2), _metrics(a["vibration"])]
    if "mission" in a:
        story += [P("GPS", H2), _metrics(a["gps"]), P("Control tracking", H2), _metrics(a["control"]),
                  P("Differences between recorded targets and recorded movement. Overshoot, settling time and oscillation are not measured.", SMALL)]
    else:
        story += [P("Mission, GPS and control", H2), P("An earlier version made this analysis, without these sections. Upload the log again to get them.")]
    if "outdated" in a:
        story += [P("Motors, position estimator (EKF) and frequency analysis", H2), P(a["outdated"])]
    else:
        story += [P("Motors and ESCs", H2), *_motors(a["motors"]), P("Position estimator (EKF)", H2)]
        story.append(_metrics(a["ekf"]) if a["ekf"] else P("This log has no estimator records."))
        story += [P("Frequency analysis", H2), *_spectrum(a["spectrum"])]

    story.append(P("Timeline", H2))
    events = [e for e in a["events"] if e["kind"] != "message" or e["status"] != "information"]
    important = [e for e in events if e["status"] != "information"]
    shown = events if len(events) <= 80 else sorted((important + [e for e in events if e["status"] == "information"])[:80], key=lambda e: e["t"])
    rows = [[P(h, H3) for h in ("Time", "Event", "Basis")]]
    rows += [[P(clock(e["t"])), P(e["title"] + (f": {e['detail']}" if e["detail"] else "")),
              P("Recorded" if e["confirmed"] else "Found by analysis", SMALL)] for e in shown]
    story.append(_table(rows, [WIDTH * 0.12, WIDTH * 0.68, WIDTH * 0.2]))
    if len(shown) < len(events):
        story.append(P(f"{len(shown)} of {len(events)} events shown, warnings first. The full list is in the JSON export.", SMALL))

    todo = list(dict.fromkeys(i for x in a["findings"] if x["status"] in ("critical", "warning", "information") for i in x["inspection"]))
    if todo:
        story += [P("Inspection checklist", H2), *[P(f"[  ]  {i}") for i in todo]]
    story += [P("Limits of this analysis", H2), *[P(f"- {x}", SMALL) for x in a["limitations"]],
              P(f"Analysis engine {a['engine_version']}. Report created {datetime.now(UTC):%Y-%m-%d %H:%M} UTC.", SMALL)]

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(GREY)
        canvas.drawString(18 * mm, 10 * mm, "FlightLens AI" + (" - SIMULATED FLIGHT" if src["simulated"] else "") + " - not an airworthiness certification")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                      title="Flight analysis report", author="FlightLens AI").build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()

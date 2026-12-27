"""ArduPilot's own numbering, copied from its source.

libraries/AP_Logger/AP_Logger.h, libraries/AP_Vehicle/ModeReason.h and each vehicle's mode.h.
"""

EVENTS = {
    10: "Armed", 11: "Disarmed", 15: "Auto armed", 17: "Landing possibly complete", 18: "Landing complete",
    19: "GPS lost", 21: "Flip started", 22: "Flip ended", 25: "Home position set", 26: "Simple mode on",
    27: "Simple mode off", 28: "Took off", 29: "Super simple mode on", 30: "Autotune started", 31: "Autotune off",
    32: "Autotune restarted", 33: "Autotune succeeded", 34: "Autotune failed", 35: "Autotune reached a limit",
    36: "Autotune pilot testing", 37: "Autotune gains saved", 38: "Trim saved", 39: "Waypoint added",
    41: "Fence enabled", 42: "Fence disabled", 43: "Acro trainer off", 44: "Acro trainer levelling",
    45: "Acro trainer limited", 46: "Gripper closed", 47: "Gripper released", 49: "Parachute disabled",
    50: "Parachute enabled", 51: "Parachute released", 52: "Landing gear deployed", 53: "Landing gear retracted",
    54: "Motors emergency stopped", 55: "Motor emergency stop cleared", 56: "Motor interlock disabled",
    57: "Motor interlock enabled", 58: "Rotor run-up complete", 59: "Rotor speed below critical",
    60: "EKF altitude reset", 61: "Landing cancelled by pilot", 62: "EKF yaw reset", 63: "ADS-B avoidance on",
    64: "ADS-B avoidance off", 65: "Proximity avoidance on", 66: "Proximity avoidance off",
    67: "Primary GPS changed", 71: "ZigZag point A stored", 72: "ZigZag point B stored",
    73: "Landing repositioning", 74: "Standby on", 75: "Standby off", 76: "Maximum altitude fence on",
    77: "Maximum altitude fence off", 78: "Circle fence on", 79: "Circle fence off", 80: "Minimum altitude fence on",
    81: "Minimum altitude fence off", 82: "Polygon fence on", 83: "Polygon fence off",
    85: "EKF sources: primary set", 86: "EKF sources: secondary set", 87: "EKF sources: tertiary set",
    90: "Primary airspeed sensor changed", 163: "Surfaced", 164: "Not surfaced", 165: "Bottomed",
    166: "Not bottomed", 167: "EKF compass offsets saved",
}
EVENT_WARNINGS = {19, 34, 51, 54, 59}

SUBSYSTEMS = {
    1: "Main", 2: "Radio", 3: "Compass", 4: "Optical flow", 5: "Radio failsafe", 6: "Battery failsafe",
    7: "GPS failsafe", 8: "Ground station failsafe", 9: "Fence breach", 10: "Flight mode change refused",
    11: "GPS", 12: "Crash check", 13: "Flip", 14: "Autotune", 15: "Parachute", 16: "EKF check",
    17: "EKF failsafe", 18: "Barometer", 19: "CPU load", 20: "ADS-B failsafe", 21: "Terrain data",
    22: "Navigation", 23: "Terrain failsafe", 24: "EKF primary changed", 25: "Thrust loss check",
    26: "Sensor failsafe", 27: "Leak failsafe", 28: "Pilot input failsafe", 29: "Vibration failsafe",
    30: "Internal error", 31: "Dead reckoning failsafe",
}
FAILSAFES = {5, 6, 7, 8, 9, 17, 20, 23, 26, 27, 28, 29, 31}
SEVERE = {6, 12, 16, 17, 25, 26, 27, 29, 31}  # the autopilot itself treats these as threats to control
ERROR_CODES = {
    (1, 1): "initialisation delay", (2, 2): "late frame: no radio update for two seconds",
    (12, 1): "crash detected", (12, 2): "loss of control detected", (13, 2): "flip abandoned",
    (15, 2): "not deployed, too low", (15, 3): "not deployed, landed", (16, 2): "bad variance",
    (18, 2): "glitch", (18, 3): "bad depth", (11, 2): "position glitch", (21, 2): "missing terrain data",
    (22, 2): "failed to set destination", (22, 3): "RTL restarted", (22, 4): "circle failed to start",
    (22, 5): "destination outside fence", (22, 6): "RTL rangefinder missing", (30, 1): "internal errors detected",
}
GENERAL_CODES = {1: "failed to initialise", 4: "unhealthy"}

REASONS = {
    1: "pilot switch", 2: "ground station command", 3: "radio failsafe", 4: "battery failsafe",
    5: "ground station failsafe", 6: "EKF failsafe", 7: "GPS glitch", 8: "mission end",
    9: "throttle land escape", 10: "fence breach", 11: "terrain failsafe", 12: "brake timeout",
    13: "flip complete", 14: "avoidance", 15: "avoidance recovery", 16: "throw complete", 17: "termination",
    18: "toy mode", 19: "crash failsafe", 20: "soaring: motor running", 21: "thermal detected",
    22: "thermal estimate deteriorated", 23: "VTOL transition failed", 24: "VTOL takeoff failed", 25: "failsafe",
    26: "initialised", 27: "surface complete", 28: "bad depth", 29: "leak failsafe", 30: "servo test",
    31: "startup", 32: "script", 33: "mode unavailable", 34: "autorotation start", 35: "autorotation bailout",
    36: "soaring: too high", 37: "soaring: too low", 38: "soaring: drift exceeded",
    39: "RTL complete, VTOL landing", 40: "RTL complete, fixed-wing landing", 41: "mission command",
    42: "FrSky command", 43: "fence: return to previous mode", 44: "QRTL instead of RTL", 45: "Auto RTL exit",
    46: "loiter altitude reached, QLand", 47: "loiter altitude in VTOL", 48: "radio failsafe recovery",
    49: "QLand instead of RTL", 50: "dead reckoning failsafe", 51: "takeoff mode failsafe", 52: "DDS command",
    53: "auxiliary function", 54: "fixed-wing autoland", 55: "fence re-enabled",
}
FAILSAFE_REASONS = {3, 4, 5, 6, 10, 11, 19, 25, 29, 50, 51}

MODES = {
    "ArduCopter": {
        0: "Stabilize", 1: "Acro", 2: "AltHold", 3: "Auto", 4: "Guided", 5: "Loiter", 6: "RTL", 7: "Circle",
        8: "Position", 9: "Land", 10: "OF Loiter", 11: "Drift", 13: "Sport", 14: "Flip", 15: "AutoTune", 16: "PosHold", 17: "Brake", 18: "Throw",
        19: "Avoid ADS-B", 20: "Guided NoGPS", 21: "Smart RTL", 22: "FlowHold", 23: "Follow", 24: "ZigZag",
        25: "SystemID", 26: "Autorotate", 27: "Auto RTL", 28: "Turtle"},
    "ArduPlane": {
        0: "Manual", 1: "Circle", 2: "Stabilize", 3: "Training", 4: "Acro", 5: "FBWA", 6: "FBWB", 7: "Cruise",
        8: "AutoTune", 10: "Auto", 11: "RTL", 12: "Loiter", 13: "Takeoff", 14: "Avoid ADS-B", 15: "Guided",
        16: "Initialising", 17: "QStabilize", 18: "QHover", 19: "QLoiter", 20: "QLand", 21: "QRTL",
        22: "QAutoTune", 23: "QAcro", 24: "Thermal", 25: "Loiter to QLand", 26: "Autoland", 27: "Glide"},
    "Rover": {
        0: "Manual", 1: "Acro", 3: "Steering", 4: "Hold", 5: "Loiter", 6: "Follow", 7: "Simple", 8: "Dock",
        9: "Circle", 10: "Auto", 11: "RTL", 12: "Smart RTL", 15: "Guided", 16: "Initialising"},
    "ArduSub": {
        0: "Stabilize", 1: "Acro", 2: "Depth Hold", 3: "Auto", 4: "Guided", 7: "Circle", 9: "Surface",
        16: "PosHold", 19: "Manual", 20: "Motor Detect", 21: "Surface Tracking"},
}


def resolved(subsystem: int, code: int) -> bool:
    return code == 0 and subsystem not in (10, 24)  # there the code is a mode or EKF core number


def error_text(subsystem: int, code: int) -> str:
    if resolved(subsystem, code):
        return "resolved"
    if (subsystem, code) in ERROR_CODES:
        return ERROR_CODES[subsystem, code]
    if subsystem in FAILSAFES:
        return "triggered"
    if subsystem in (10, 24):  # the code is a mode number or EKF core number
        return f"{'mode' if subsystem == 10 else 'core'} {code}"
    return GENERAL_CODES.get(code, f"code {code}")

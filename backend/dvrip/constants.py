"""DVRIP (Xiongmai / JFTech Sofia) protocol constants and command mappings."""

from __future__ import annotations

DVRIP_HEAD = 0xFF
DVRIP_VERSION = 0x00
DVRIP_HEADER_SIZE = 20

# Core DVRIP Message IDs (TCP port 34567 & UDP port 34569)
class MsgID:
    LOGIN_REQ = 1000
    LOGIN_RSP = 1001
    LOGOUT_REQ = 1002
    LOGOUT_RSP = 1003
    FORCELOGOUT_REQ = 1004
    FORCELOGOUT_RSP = 1005
    KEEPALIVE_REQ = 1006
    KEEPALIVE_RSP = 1007

    SYSINFO_REQ = 1020
    SYSINFO_RSP = 1021

    CONFIG_SET = 1040
    CONFIG_SET_RSP = 1041
    CONFIG_GET = 1042
    CONFIG_GET_RSP = 1043
    DEFAULT_CONFIG_GET = 1044
    DEFAULT_CONFIG_GET_RSP = 1045
    CONFIG_CHANNELTILE_SET = 1046
    CONFIG_CHANNELTILE_SET_RSP = 1047
    CONFIG_CHANNELTILE_GET = 1048
    CONFIG_CHANNELTILE_GET_RSP = 1049

    ABILITY_GET = 1360
    ABILITY_GET_RSP = 1361

    PTZ_REQ = 1400
    PTZ_RSP = 1401

    MONITOR_REQ = 1410
    MONITOR_RSP = 1411
    MONITOR_DATA = 1412
    MONITOR_CLAIM = 1413
    MONITOR_CLAIM_RSP = 1414

    PLAY_REQ = 1420
    PLAY_RSP = 1421
    PLAY_DATA = 1422
    PLAY_EOF = 1423
    PLAY_CLAIM = 1424
    PLAY_CLAIM_RSP = 1425

    TALK_REQ = 1430
    TALK_RSP = 1431
    TALK_CU_PU_DATA = 1432
    TALK_PU_CU_DATA = 1433
    TALK_CLAIM = 1434
    TALK_CLAIM_RSP = 1435

    FILESEARCH_REQ = 1440
    FILESEARCH_RSP = 1441
    LOGSEARCH_REQ = 1442
    LOGSEARCH_RSP = 1443
    FILESEARCH_BYTIME_REQ = 1444
    FILESEARCH_BYTIME_RSP = 1445

    SYSMANAGER_REQ = 1450
    SYSMANAGER_RSP = 1451
    TIMEQUERY_REQ = 1452
    TIMEQUERY_RSP = 1453
    DISKMANAGER_REQ = 1454
    DISKMANAGER_RSP = 1455

    FULLAUTHORITYLIST_GET = 1470
    FULLAUTHORITYLIST_GET_RSP = 1471
    USERS_GET = 1472
    USERS_GET_RSP = 1473
    GROUPS_GET = 1474
    GROUPS_GET_RSP = 1475
    ADDGROUP_REQ = 1476
    ADDGROUP_RSP = 1477
    MODIFYGROUP_REQ = 1478
    MODIFYGROUP_RSP = 1479
    DELETEGROUP_REQ = 1480
    DELETEGROUP_RSP = 1481
    ADDUSER_REQ = 1482
    ADDUSER_RSP = 1483
    MODIFYUSER_REQ = 1484
    MODIFYUSER_RSP = 1485
    DELETEUSER_REQ = 1486
    DELETEUSER_RSP = 1487
    MODIFYPASSWORD_REQ = 1488
    MODIFYPASSWORD_RSP = 1489

    GUARD_REQ = 1500
    GUARD_RSP = 1501
    UNGUARD_REQ = 1502
    UNGUARD_RSP = 1503
    ALARM_REQ = 1504

    IPSEARCH_REQ = 1530
    IPSEARCH_RSP = 1531


# Xiongmai proprietary media wrapper start codes (reverse-engineered from H264Play.dll / StreamReader.dll)
MEDIA_MAGIC_IFRAME = b"\x00\x00\x01\xfc"
MEDIA_MAGIC_PFRAME = b"\x00\x00\x01\xfd"
MEDIA_MAGIC_JPEG = b"\x00\x00\x01\xfe"
MEDIA_MAGIC_AUDIO = b"\x00\x00\x01\xfa"
MEDIA_MAGIC_INFO = b"\x00\x00\x01\xf9"

# Standard PTZ commands accepted by OPPTZControl
PTZ_COMMANDS: dict[str, str] = {
    "up": "DirectionUp",
    "down": "DirectionDown",
    "left": "DirectionLeft",
    "right": "DirectionRight",
    "left_up": "DirectionLeftUp",
    "left_down": "DirectionLeftDown",
    "right_up": "DirectionRightUp",
    "right_down": "DirectionRightDown",
    "zoom_in": "ZoomTile",
    "zoom_out": "ZoomWide",
    "focus_near": "FocusNear",
    "focus_far": "FocusFar",
    "iris_large": "IrisLarge",
    "iris_small": "IrisSmall",
    "set_preset": "SetPreset",
    "goto_preset": "GotoPreset",
    "clear_preset": "ClearPreset",
    "auto_pan_on": "AutoPanOn",
    "auto_pan_off": "AutoPanOff",
    "start_tour": "StartTour",
    "stop_tour": "StopTour",
    "reset": "Reset",
}

# Common DVRIP Return Codes (verified against extracted Web/plugin/language.js & SimpChinese.xml)
RET_CODES: dict[int, str] = {
    100: "Success",
    101: "Unknown error",
    102: "Unsupported version / info",
    103: "Request not permitted",
    104: "User already logged in",
    105: "User not logged in",
    106: "Invalid username or password",
    107: "No permission",
    109: "File not found",
    112: "Object already exists",
    113: "Object not found",
    117: "JSON format error",
    124: "Encryption error",
    136: "CGI format error",
    150: "Success (reboot required)",
    203: "Invalid username or password",
    205: "User does not exist",
    206: "User account is locked on camera (wait or reboot camera)",
    207: "Client IP address is blacklisted on camera",
    208: "User reuse / multi-login disabled on camera",
    511: "Starting upgrade",
    602: "No recording files found",
    603: "Success (config saved)",
    609: "Configuration section does not exist",
}

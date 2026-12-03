# Copyright 2026 Jose Rodriguez Arroyo
# SPDX-License-Identifier: Apache-2.0
"""Minimal ONVIF client (no zeep): device info, media profiles, stream/snapshot URIs.

Uses WS-Security UsernameToken with PasswordDigest and compensates for the
camera clock offset (many cheap cameras reject tokens if clocks differ).
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import os
import re
import socket
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

NS = {
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "tds": "http://www.onvif.org/ver10/device/wsdl",
    "trt": "http://www.onvif.org/ver10/media/wsdl",
    "tt": "http://www.onvif.org/ver10/schema",
}


class OnvifError(Exception):
    pass


@dataclass
class Profile:
    token: str
    name: str
    encoding: str = ""
    width: int = 0
    height: int = 0
    fps: int = 0
    stream_uri: str = ""
    snapshot_uri: str = ""

    def label(self) -> str:
        res = f"{self.width}x{self.height}" if self.width else "?"
        enc = self.encoding or "video"
        fps = f" @{self.fps}fps" if self.fps else ""
        return f"{self.name} — {enc} {res}{fps}"


@dataclass
class DeviceInfo:
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    hardware: str = ""
    profiles: list[Profile] = field(default_factory=list)


def _text(el, path):
    if el is None:
        return ""
    f = el.find(path, NS)
    return (f.text or "").strip() if f is not None and f.text else ""


class OnvifClient:
    def __init__(self, host: str, port: int = 8899, user: str = "", password: str = "", timeout: float = 6.0):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.timeout = timeout
        self.device_url = f"http://{host}:{port}/onvif/device_service"
        self.media_url = f"http://{host}:{port}/onvif/media_service"
        self._offset = _dt.timedelta(0)

    # ---------------------------------------------------------------- SOAP
    def _security_header(self) -> str:
        if not self.user:
            return ""
        nonce = os.urandom(16)
        created = (_dt.datetime.now(_dt.timezone.utc) + self._offset).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + self.password.encode()).digest()).decode()
        return (
            '<s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken>'
            f"<Username>{_xml_escape(self.user)}</Username>"
            '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0'
            f'#PasswordDigest">{digest}</Password>'
            '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0'
            f'#Base64Binary">{base64.b64encode(nonce).decode()}</Nonce>'
            '<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
            f"{created}</Created></UsernameToken></Security></s:Header>"
        )

    def _call(self, url: str, body: str, auth: bool = True) -> ET.Element:
        env = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<s:Envelope xmlns:s="{NS["s"]}">{self._security_header() if auth else ""}'
            f"<s:Body>{body}</s:Body></s:Envelope>"
        ).encode()
        req = urllib.request.Request(url, data=env, headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read()
        except urllib.error.HTTPError as e:  # SOAP faults come back as 400/500
            data = e.read()
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            raise OnvifError(f"Cannot reach ONVIF service at {url}: {e}") from e
        try:
            root = ET.fromstring(data)
        except ET.ParseError as e:
            raise OnvifError(f"Invalid ONVIF response from {url}") from e
        fault = root.find(".//s:Fault", NS)
        if fault is not None:
            reason = _text(fault, ".//s:Reason/s:Text") or "SOAP fault"
            if "authoriz" in reason.lower():
                raise OnvifError("ONVIF login failed: wrong user or password")
            raise OnvifError(f"ONVIF error: {reason}")
        return root.find("s:Body", NS)

    # ---------------------------------------------------------------- API
    def sync_time(self) -> None:
        """Measure camera clock offset so digest 'Created' matches the camera."""
        try:
            body = self._call(self.device_url, '<GetSystemDateAndTime xmlns="http://www.onvif.org/ver10/device/wsdl"/>', auth=False)
            utc = body.find(".//tt:UTCDateTime", NS)
            if utc is None:
                return
            d, t = utc.find("tt:Date", NS), utc.find("tt:Time", NS)
            cam = _dt.datetime(
                int(_text(d, "tt:Year")), int(_text(d, "tt:Month")), int(_text(d, "tt:Day")),
                int(_text(t, "tt:Hour")), int(_text(t, "tt:Minute")), int(_text(t, "tt:Second")),
                tzinfo=_dt.timezone.utc,
            )
            self._offset = cam - _dt.datetime.now(_dt.timezone.utc)
        except (OnvifError, ValueError, TypeError):
            self._offset = _dt.timedelta(0)

    def _discover_media_url(self) -> None:
        try:
            body = self._call(self.device_url, '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl"><Category>Media</Category></GetCapabilities>')
            x = _text(body, ".//tt:Media/tt:XAddr")
            if x:
                # Some cameras report an internal IP; keep the host the user typed.
                self.media_url = re.sub(r"^http://[^/]+", f"http://{self.host}:{self.port}", x)
        except OnvifError:
            pass

    def device_information(self, info: DeviceInfo) -> None:
        body = self._call(self.device_url, '<GetDeviceInformation xmlns="http://www.onvif.org/ver10/device/wsdl"/>')
        r = body.find("tds:GetDeviceInformationResponse", NS)
        info.manufacturer = _text(r, "tds:Manufacturer")
        info.model = _text(r, "tds:Model")
        info.firmware = _text(r, "tds:FirmwareVersion")
        info.serial = _text(r, "tds:SerialNumber")
        info.hardware = _text(r, "tds:HardwareId")

    def profiles(self) -> list[Profile]:
        body = self._call(self.media_url, '<GetProfiles xmlns="http://www.onvif.org/ver10/media/wsdl"/>')
        out = []
        for p in body.findall(".//trt:Profiles", NS):
            prof = Profile(token=p.get("token", ""), name=_text(p, "tt:Name") or p.get("token", ""))
            vec = p.find("tt:VideoEncoderConfiguration", NS)
            if vec is not None:
                prof.encoding = _text(vec, "tt:Encoding")
                try:
                    prof.width = int(_text(vec, "tt:Resolution/tt:Width") or 0)
                    prof.height = int(_text(vec, "tt:Resolution/tt:Height") or 0)
                    prof.fps = int(_text(vec, "tt:RateControl/tt:FrameRateLimit") or 0)
                except ValueError:
                    pass
            out.append(prof)
        return out

    def stream_uri(self, token: str) -> str:
        body = self._call(
            self.media_url,
            '<GetStreamUri xmlns="http://www.onvif.org/ver10/media/wsdl"><StreamSetup>'
            '<Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>'
            '<Transport xmlns="http://www.onvif.org/ver10/schema"><Protocol>RTSP</Protocol></Transport>'
            f"</StreamSetup><ProfileToken>{_xml_escape(token)}</ProfileToken></GetStreamUri>",
        )
        return _text(body, ".//tt:Uri")

    def snapshot_uri(self, token: str) -> str:
        try:
            body = self._call(self.media_url, f'<GetSnapshotUri xmlns="http://www.onvif.org/ver10/media/wsdl"><ProfileToken>{_xml_escape(token)}</ProfileToken></GetSnapshotUri>')
            return _text(body, ".//tt:Uri")
        except OnvifError:
            return ""

    def probe(self) -> DeviceInfo:
        """Full discovery: time sync, device info, profiles with stream URIs."""
        self.sync_time()
        info = DeviceInfo()
        self.device_information(info)  # also validates credentials
        self._discover_media_url()
        for prof in self.profiles():
            try:
                prof.stream_uri = fix_host(self.stream_uri(prof.token), self.host)
            except OnvifError:
                continue
            prof.snapshot_uri = self.snapshot_uri(prof.token)
            info.profiles.append(prof)
        return info


def fix_host(uri: str, host: str) -> str:
    """Replace the host in a camera-reported URI with the host we can reach."""
    return re.sub(r"^(rtsp://)(?:[^@/]*@)?([^/:]+)", lambda m: m.group(1) + host, uri) if uri else uri


def with_credentials(uri: str, user: str, password: str) -> str:
    """Embed credentials into an rtsp:// URL (URL-encoded) unless already present."""
    from urllib.parse import quote

    if not uri.startswith("rtsp://") or not user or "@" in uri.split("/", 3)[2]:
        return uri
    return f"rtsp://{quote(user, safe='')}:{quote(password, safe='')}@{uri[7:]}"


def mask_credentials(uri: str) -> str:
    return re.sub(r"(rtsp://[^:/@]+:)[^@]*@", r"\1****@", uri)


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# ------------------------------------------------------------- events
class PullPoint:
    """ONVIF PullPoint subscription (motion alarms etc.)."""

    def __init__(self, client: OnvifClient):
        self.c = client
        self.addr = ""
        self.event_url = f"http://{client.host}:{client.port}/onvif/event_service"

    def create(self) -> None:
        body = self.c._call(self.event_url,
                            '<CreatePullPointSubscription xmlns="http://www.onvif.org/ver10/events/wsdl">'
                            '<InitialTerminationTime>PT120S</InitialTerminationTime></CreatePullPointSubscription>')
        s = ET.tostring(body, encoding="unicode")
        m = re.search(r"Address>([^<]+)<", s)
        if not m:
            raise OnvifError("Camera did not return a PullPoint address")
        self.addr = re.sub(r"^http://[^/]+", f"http://{self.c.host}:{self.c.port}", m.group(1).strip())

    def renew(self) -> None:
        self.c._call(self.addr, '<Renew xmlns="http://docs.oasis-open.org/wsn/b-2">'
                                '<TerminationTime>PT120S</TerminationTime></Renew>')

    def pull(self, wait_s: int = 5) -> list[tuple[str, dict]]:
        """Return [(topic, {name: value})] for messages received within wait_s."""
        old = self.c.timeout
        self.c.timeout = wait_s + 6
        try:
            body = self.c._call(self.addr, '<PullMessages xmlns="http://www.onvif.org/ver10/events/wsdl">'
                                           f'<Timeout>PT{wait_s}S</Timeout><MessageLimit>20</MessageLimit></PullMessages>')
        finally:
            self.c.timeout = old
        out = []
        for msg in body.iter():
            if not msg.tag.endswith("}NotificationMessage"):
                continue
            topic = ""
            items: dict[str, str] = {}
            for el in msg.iter():
                if el.tag.endswith("}Topic"):
                    topic = (el.text or "").strip()
                elif el.tag.endswith("}SimpleItem") and el.get("Name"):
                    items[el.get("Name")] = el.get("Value", "")
            out.append((topic, items))
        return out

    def unsubscribe(self) -> None:
        if self.addr:
            try:
                self.c._call(self.addr, '<Unsubscribe xmlns="http://docs.oasis-open.org/wsn/b-2"/>')
            except OnvifError:
                pass


def motion_state(topic: str, items: dict) -> bool | None:
    """Interpret an ONVIF event as motion on/off, or None if unrelated."""
    t = topic.lower()
    if "motion" not in t and "celldetector" not in t:
        return None
    for key in ("IsMotion", "State", "Motion", "Value"):
        if key in items:
            return items[key].lower() in ("true", "1", "on", "active")
    return None


# ------------------------------------------------------------- WS-Discovery
def discover(timeout: float = 3.0) -> list[tuple[str, str]]:
    """Find ONVIF cameras on the LAN. Returns [(ip, xaddr)]."""
    msg = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header>'
        f"<w:MessageID>uuid:{uuid.uuid4()}</w:MessageID>"
        "<w:To e:mustUnderstand=\"true\">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
        "<w:Action e:mustUnderstand=\"true\">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>"
        "</e:Header><e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>"
    ).encode()
    found: dict[str, str] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(0.5)
        sock.sendto(msg, ("239.255.255.250", 3702))
        end = _dt.datetime.now() + _dt.timedelta(seconds=timeout)
        while _dt.datetime.now() < end:
            try:
                data, (ip, _) = sock.recvfrom(65535)
            except socket.timeout:
                continue
            m = re.search(rb"<[^>]*XAddrs>([^<]+)<", data)
            xaddr = m.group(1).decode(errors="ignore").split()[0] if m else ""
            found.setdefault(ip, xaddr)
    finally:
        sock.close()
    return sorted(found.items())

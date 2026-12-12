# SPDX-License-Identifier: GPL-3.0-only
"""Private Motorola TMS over the local MMDVM Homebrew UDP link.

Python port of the transmit path in KN4OQW/waypoint internal/dmrdata
(6358a67a919f6b0f83c00219983bea6ea49a0c9c, GPL-3.0).
Waypoint's burst coding draws on Jonathan Naylor's g4klx/MMDVM-Host.
"""

from binascii import crc_hqx
import logging
from secrets import randbits
from struct import iter_unpack, pack, pack_into
import socket
import threading
import time

ROW_PARITY = (
    (0, 1, 2, 3, 5, 7, 8), (1, 2, 3, 4, 6, 8, 9),
    (2, 3, 4, 5, 7, 9, 10), (0, 1, 2, 4, 6, 7, 10),
)
COLUMN_PARITY = (
    (0, 1, 3, 5, 6), (0, 1, 2, 4, 6, 7), (0, 1, 2, 3, 5, 7, 8),
    (0, 2, 4, 5, 8),
)
DATA_POSITIONS = tuple(range(4, 12)) + tuple(
    index for row in range(1, 9) for index in range(row * 15 + 1, row * 15 + 12)
)
GOLAY_BASIS = (0xB08E, 0xE093, 0x70A9, 0x60DC, 0x7036, 0xD06C, 0x90D9, 0xA03D)
MAX_TEXT_UNITS = 123
CSBK, DATA_HEADER, RATE_HALF = 3, 6, 7
_LOGGER = logging.getLogger(__name__)


def internet_checksum(data):
    """Fold 16-bit words and return the one's complement."""
    if len(data) % 2:
        data += b"\x00"
    total = sum(word[0] for word in iter_unpack(">H", data))
    while total > 0xFFFF:
        total = (total & 0xFFFF) + (total >> 16)
    return total ^ 0xFFFF


def body_crc(data):
    """Compute DMR's non-reflected CRC-32 over little-endian pairs."""
    swapped = bytearray(len(data))
    swapped[0::2], swapped[1::2] = data[1::2], data[0::2]
    crc = 0
    for byte in swapped:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc


def tms_datagram(src, dst, text, seq):
    """Build the IPv4/UDP/TMS datagram and pad to 12-octet blocks."""
    utf16 = text.encode("utf-16-le")
    if len(utf16) > 2 * MAX_TEXT_UNITS:
        raise ValueError(f"DMR M-SMS supports at most {MAX_TEXT_UNITS} UTF-16 code units")
    tms = bytes((0, len(utf16) + 8, 0xA0, 0, 0x80 | (seq & 0x7F), 4))
    payload = tms + b"\x0d\x00\x0a\x00" + utf16
    udp_len = 8 + len(payload)
    addresses = b"\x0c" + src + b"\x0c" + dst
    ip = bytearray(pack(">BBHHHBBH", 0x45, 0, 20 + udp_len, seq, 0, 64, 17, 0) + addresses)
    pack_into(">H", ip, 10, internet_checksum(ip))
    udp = bytearray(pack(">HHHH", 4007, 4007, udp_len, 0) + payload)
    pseudo = addresses + pack(">BBH", 0, 17, udp_len)
    pack_into(">H", udp, 6, internet_checksum(pseudo + udp) or 0xFFFF)
    padded = ip + udp
    pad = (-(len(padded) + 4)) % 12
    padded.extend(bytes(pad))
    return padded + pack("<I", body_crc(padded)), pad


def protect_pdu(pdu, mask):
    """Append the masked CCITT CRC to a header."""
    return pdu + pack(">H", crc_hqx(pdu, 0) ^ 0xFFFF ^ mask)


def encode_burst(pdu, kind, color_code):
    """Encode the 33-byte, base-station-source DMR data burst."""
    matrix = [0] * 196
    for bit, position in enumerate(DATA_POSITIONS):
        matrix[position] = (pdu[bit // 8] >> (7 - bit % 8)) & 1
    for row in range(9):
        start = 1 + row * 15
        for index, sources in enumerate(ROW_PARITY, start=11):
            matrix[start + index] = sum(matrix[start + source] for source in sources) & 1
    for column in range(15):
        start = 1 + column
        for index, sources in enumerate(COLUMN_PARITY, start=9):
            matrix[start + index * 15] = (
                sum(matrix[start + source * 15] for source in sources) & 1
            )

    raw = [0] * 196
    for index, bit in enumerate(matrix):
        raw[index * 181 % 196] = bit
    data = bytes(sum(raw[i + bit] << (7 - bit) for bit in range(8))
                 for i in (*range(0, 96, 8), *range(100, 196, 8)))
    slot_type = (color_code << 4) | kind
    parity = 0
    for index, mask in enumerate(GOLAY_BASIS):
        if slot_type & (1 << index):
            parity ^= mask
    lo, hi = parity & 0xFF, parity >> 8
    middle = bytearray.fromhex("000dff57d75df5d000")
    middle[0] = (raw[96] << 7) | (raw[97] << 6) | (slot_type >> 2)
    middle[1] |= ((slot_type << 6) & 0xC0) | ((lo >> 2) & 0x30)
    middle[7] |= (lo >> 2) & 0x0F
    middle[8] = ((lo << 6) & 0xC0) | ((hi >> 2) & 0x3C) | (raw[98] << 1) | raw[99]
    return data[:12] + middle + data[12:]


def sms_bursts(src_id, dst_id, message, seq, color_code):
    """Build preambles, a data header and all rate-half data blocks."""
    src, dst = src_id.to_bytes(3, "big"), dst_id.to_bytes(3, "big")
    body, pad = tms_datagram(src, dst, message, seq)
    blocks = len(body) // 12
    for remaining in range(blocks + 10, blocks + 1, -1):
        pdu = protect_pdu(bytes((0xBD, 0, 0x80, remaining)) + dst + src, 0xA5A5)
        yield CSBK, encode_burst(pdu, CSBK, color_code)
    header = protect_pdu(bytes((2, 0x40 | pad)) + dst + src
                         + bytes((0x80 | blocks, 0)), 0xCCCC)
    yield DATA_HEADER, encode_burst(header, DATA_HEADER, color_code)
    for offset in range(0, len(body), 12):
        yield RATE_HALF, encode_burst(body[offset:offset + 12], RATE_HALF, color_code)


def homebrew_frame(src, dst, slot, kind, payload, sequence, stream):
    """Wrap one burst in a 55-byte Homebrew DMRD datagram."""
    flags = 0x60 | kind | (0x80 if slot == 2 else 0)
    return (b"DMRD" + bytes((sequence,)) + src.to_bytes(3, "big") + dst.to_bytes(3, "big")
            + pack(">IBI", src, flags, stream) + payload + b"\x00\x00")


class Relay:
    """Bidirectional loopback relay with paced DMR injection toward MMDVMHost."""

    def __init__(self, host_port, gateway_port, host_bind, gateway_bind, source, color_code):
        self.host = ("127.0.0.1", host_port)
        self.gateway = ("127.0.0.1", gateway_port)
        self.source = source
        self.color_code = color_code
        self._stop = threading.Event()
        self._traffic = threading.Condition()
        self._last_frame = [0.0, 0.0]
        self._last_host_packet = None
        self._sockets = []
        self._workers = []
        try:
            for port in (host_bind, gateway_bind):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sockets.append(sock)
                sock.bind(("127.0.0.1", port))
                sock.settimeout(0.25)
        except OSError:
            self.close()
            raise
        host_sock, gateway_sock = self._sockets
        self._workers = [
            threading.Thread(target=self._pump, args=args, daemon=True)
            for args in ((host_sock, gateway_sock, self.host, self.gateway),
                         (gateway_sock, host_sock, self.gateway, self.host))
        ]
        for worker in self._workers:
            worker.start()

    def _pump(self, incoming, outgoing, peer, destination):
        while not self._stop.is_set():
            try:
                data, address = incoming.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                raise
            if address != peer:
                continue
            with self._traffic:
                now = time.monotonic()
                if peer == self.host:
                    self._last_host_packet = now
                if len(data) >= 53 and data.startswith(b"DMRD"):
                    self._last_frame[bool(data[15] & 0x80)] = now
                self._traffic.notify_all()
            try:
                outgoing.sendto(data, destination)
            except OSError as err:
                _LOGGER.warning("DMR loopback forward failed: %s", err)

    def send(self, destination, slot, message):
        """Wait for a quiet slot and submit RF-only M-SMS datagrams."""
        bursts = list(sms_bursts(self.source, destination, message,
                                randbits(16), self.color_code))
        stream = randbits(32) or 1
        deadline = time.monotonic() + 4
        with self._traffic:
            if self._stop.is_set() or not all(worker.is_alive() for worker in self._workers):
                raise RuntimeError("The DMR loopback relay is unavailable")
            while True:
                now = time.monotonic()
                if self._last_host_packet is None or now - self._last_host_packet > 90:
                    raise RuntimeError("No recent packet from MMDVMHost on the configured loopback")
                if now - self._last_frame[slot - 1] >= 0.4:
                    break
                if now >= deadline:
                    raise RuntimeError(f"DMR timeslot {slot} is busy")
                self._traffic.wait(min(0.4, deadline - now))
            first_frame = time.monotonic()
        for sequence, (kind, payload) in enumerate(bursts):
            if sequence:
                time.sleep(0.060)
            with self._traffic:
                if self._last_frame[slot - 1] >= first_frame:
                    raise RuntimeError("DMR slot became busy; the message may be incomplete")
                packet = homebrew_frame(self.source, destination, slot, kind,
                                        payload, sequence, stream)
                self._sockets[0].sendto(packet, self.host)

    def close(self):
        """Stop the relay and release its loopback sockets."""
        self._stop.set()
        for worker in self._workers:
            worker.join()
        for sock in self._sockets:
            sock.close()


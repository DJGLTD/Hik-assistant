"""Exercise encrypted RTP reassembly with real, locally generated video."""

import re
import shutil
import subprocess

import pytest
from aiohikvision.services.crypto import cipher_key
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from custom_components.hik_assistant.live_relay import H264Decryptor, H265Decryptor, LiveRejected


def ffmpeg_binary():
    binary = shutil.which("ffmpeg")
    if binary:
        return binary
    imageio = pytest.importorskip("imageio_ffmpeg")
    return imageio.get_ffmpeg_exe()


def interleaved(payload, sequence, encrypted=False):
    extension = b"\x40\x00\x00\x01abcd" if encrypted else b""
    packet = (bytes([0x90 if encrypted else 0x80, 96]) + sequence.to_bytes(2, "big")
              + b"12345678" + extension + payload)
    return b"$\x00" + len(packet).to_bytes(2, "big") + packet


def rtp_payload(frame):
    packet = frame[4:]
    offset = 12 + (packet[0] & 15) * 4
    if packet[0] & 16:
        offset += 4 + int.from_bytes(packet[offset + 2:offset + 4], "big") * 4
    return packet[offset:]


def test_hevc_vps_rejects_incorrect_verification_code():
    body = b"\x0c\x01\xff\xff" + bytes(range(28))
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()  # noqa: S305
    wrapped = b"\x40\x01" + cipher.update(body) + cipher.finalize()
    assert H265Decryptor("ABCDEF").nal(wrapped) == b"\x40\x01" + body
    with pytest.raises(LiveRejected, match="verification code"):
        H265Decryptor("WRONG1").nal(wrapped)


def test_h264_wrapper_removal_preserves_short_final_fragment():
    plain = b"\x65" + bytes(range(1, 32))
    cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()  # noqa: S305
    wrapped = cipher.update(plain) + cipher.finalize()
    decoder = H264Decryptor("ABCDEF")
    frames = []
    for index, piece in enumerate((wrapped[:16], wrapped[16:31], wrapped[31:])):
        flags = 5 | (128 if index == 0 else 0) | (64 if index == 2 else 0)
        frames.extend(decoder.feed(interleaved(b"\x7c" + bytes([flags]) + piece,
                                                index, encrypted=index == 0)))
    payloads = [rtp_payload(frame) for frame in frames]
    assert len(payloads) == 3
    assert all(len(payload) > 2 for payload in payloads)
    assert plain[:1] + b"".join(payload[2:] for payload in payloads) == plain


@pytest.mark.parametrize(("decoder_type", "header", "kind"), [
    (H264Decryptor, b"\x7c", 5),
    (H265Decryptor, b"\x62\x01", 19),
])
def test_clear_fragments_are_forwarded_without_waiting_for_the_nal_end(decoder_type, header, kind):
    decoder = decoder_type("ABCDEF")
    first = interleaved(header + bytes([kind | 128]) + b"first", 65535)
    middle = interleaved(header + bytes([kind]) + b"middle", 0)
    last = interleaved(header + bytes([kind | 64]) + b"last", 1)
    assert decoder.feed(first) == [first]
    assert decoder.feed(middle) == [middle]
    assert decoder.feed(last) == [last]
    assert decoder.feed(first) == [first]
    assert decoder.feed(last) == []  # A missing packet invalidates this unit.
    assert decoder.feed(middle) == []
    assert decoder.feed(first) == [first]


@pytest.mark.parametrize(("decoder_type", "header", "kind"), [
    (H264Decryptor, b"\x7c", 5),
    (H265Decryptor, b"\x62\x01", 19),
])
def test_clear_fragment_rejects_unexpected_encryption_marker(decoder_type, header, kind):
    decoder = decoder_type("ABCDEF")
    first = interleaved(header + bytes([kind | 128]) + b"first", 1)
    marked = interleaved(header + bytes([kind | 64]) + b"last", 2, encrypted=True)
    assert decoder.feed(first) == [first]
    assert decoder.feed(marked) == []


@pytest.mark.parametrize("codec,encoder,decryptor", [
    ("h264", "libx264", H264Decryptor), ("hevc", "libx265", H265Decryptor),
])
@pytest.mark.parametrize("encrypted", [False, True])
def test_fragmented_video_decodes(codec, encoder, decryptor, encrypted):
    ffmpeg = ffmpeg_binary()
    encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, check=True)
    if encoder.encode() not in encoders.stdout:
        pytest.skip(f"{encoder} encoder unavailable")
    command = [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=2",
               "-frames:v", "3", "-c:v", encoder, "-threads", "1"]
    if codec == "hevc":
        command += ["-x265-params", "pools=1:frame-threads=1:log-level=error"]
    encoded = subprocess.run(command + ["-f", codec, "pipe:1"], capture_output=True,
                             check=True, timeout=30).stdout
    nals = [nal for nal in re.split(b"\x00\x00\x00?\x01", encoded) if nal]
    decoder = decryptor("ABCDEF")
    output = bytearray()
    sequence = 0
    encrypted_count = 0
    for nal in nals:
        header_size = 1 if codec == "h264" else 2
        if len(nal) < header_size + 16:
            output += b"\x00\x00\x00\x01" + nal
            continue
        if encrypted:
            plain = nal if codec == "h264" else nal[2:]
            count = min(4096, len(plain) // 16 * 16)
            cipher = Cipher(algorithms.AES(cipher_key("ABCDEF")), modes.ECB()).encryptor()  # noqa: S305
            wrapped = (nal[:header_size] + cipher.update(plain[:count]) + cipher.finalize() + plain[count:])
            encrypted_count += 1
        else:
            wrapped = nal
        if codec == "h264":
            fu_header = bytes([(nal[0] & 0xe0) | 28])
            kind = nal[0] & 31
        else:
            fu_header = bytes([(nal[0] & 0x81) | (49 << 1), nal[1]])
            kind = (nal[0] >> 1) & 63
        body = wrapped[header_size:]
        pieces = [body[i:i + 37] for i in range(0, len(body), 37)]
        frames = []
        for index, piece in enumerate(pieces):
            sequence = (sequence + 1) % 65536
            flags = kind | (128 if index == 0 else 0) | (64 if index == len(pieces) - 1 else 0)
            frames.extend(decoder.feed(interleaved(fu_header + bytes([flags]) + piece,
                                                   sequence, encrypted=encrypted and index == 0)))
        restored = nal[:header_size] + b"".join(rtp_payload(frame)[header_size + 1:] for frame in frames)
        assert restored == nal
        output += b"\x00\x00\x00\x01" + restored
    assert not encrypted or encrypted_count > 0
    def decode(data):
        return subprocess.run([ffmpeg, "-v", "error", "-f", codec, "-i", "pipe:0",
                               "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"],
                              input=data, capture_output=True, check=True, timeout=30).stdout
    assert decode(output) == decode(encoded)
    assert len(decode(output)) == 96 * 64 * 3 // 2 * 3

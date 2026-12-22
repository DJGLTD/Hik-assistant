"""Read-only RTSP track diagnostics. Read connection settings as JSON from stdin.

Prints codec names and packet counts only. No media or credentials are saved.
Run from the repository root with python -m scripts.probe_stream_audio.
"""

import asyncio
import json
import re
import shutil
import sys

from aiohikvision.auth.digest import build_signer, parse_challenges, pick

from custom_components.hik_assistant.live_relay import LiveRelay, Message, encrypted_rtp, read_message


async def probe(config):
    host = config["host"]
    port = int(config.get("port", 554))
    authority = f"[{host}]" if ":" in host else host
    url = f"rtsp://{authority}:{port}/Streaming/Channels/{int(config['stream_id'])}"
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 5)
    sequence, signer, session = 0, None, ""
    try:
        async def request(method, target, headers=()):
            nonlocal sequence, signer
            for attempt in range(2):
                sequence += 1
                fields = [("CSeq", str(sequence)), *headers]
                if session:
                    fields.append(("Session", session))
                if signer:
                    fields.append(("Authorization", signer.authorization(method, target)))
                writer.write(Message(f"{method} {target} RTSP/1.0", fields).encode())
                await writer.drain()
                while True:
                    response = await read_message(reader, idle_seconds=8)
                    if isinstance(response, Message) and response.get("CSeq") == str(sequence):
                        break
                status = response.line.split()[1]
                if status == "200":
                    return response
                if status != "401" or signer or attempt:
                    break
                challenge = pick(parse_challenges([v for k, v in response.headers if k.lower() == "www-authenticate"]))
                if not challenge or challenge.scheme != "digest":
                    break
                signer = build_signer(config["username"], config["password"], challenge)
            raise ValueError("RTSP request rejected")

        description = await request("DESCRIBE", url, [("Accept", "application/sdp")])
        tracks = []
        for section in description.body.decode().split("m=")[1:]:
            media = section.split()[0]
            control = re.search(r"(?m)^a=control:([^\r\n]+)", section)
            codec = re.search(r"(?m)^a=rtpmap:\d+ ([^\r\n/]+)", section)
            if media in ("video", "audio") and control and control[1] != "*":
                # Keep every request on the configured recorder, even if SDP advertises another host.
                path = re.sub(r"^rtsp://[^/]+", "", control[1]).lstrip("/")
                target = (f"rtsp://{authority}:{port}/" + path if control[1].startswith("rtsp://")
                          else url + "/" + path)
                tracks.append((media, target, codec[1] if codec else "static"))
        channels = {}
        for index, (media, target, codec) in enumerate(tracks):
            response = await request("SETUP", target, [("Transport", f"RTP/AVP/TCP;unicast;interleaved={index*2}-{index*2+1}")])
            session = response.get("Session").split(";", 1)[0] or session
            channel = re.search(r"interleaved=(\d+)-", response.get("Transport"))
            if channel:
                channels[int(channel[1])] = {"media": media, "codec": codec, "packets": 0, "encrypted_packets": 0}
        await request("PLAY", url)
        try:
            async with asyncio.timeout(6):
                while True:
                    frame = await read_message(reader, idle_seconds=6)
                    if isinstance(frame, bytes) and frame[1] in channels:
                        track = channels[frame[1]]
                        track["packets"] += 1
                        track["encrypted_packets"] += int(encrypted_rtp(frame))
        except TimeoutError:
            pass
        return list(channels.values())
    finally:
        writer.close()
        await writer.wait_closed()


async def decode_audio(config):
    """Verify that the relay and FFmpeg can decode audio without retaining samples."""
    binary = shutil.which("ffmpeg")
    if not binary:
        import imageio_ffmpeg
        binary = imageio_ffmpeg.get_ffmpeg_exe()
    relay = LiveRelay(config["host"], int(config.get("port", 554)), str(config["stream_id"]),
                      config["username"], config["password"], config.get("code"))
    process = None
    try:
        source = await relay.start()
        process = await asyncio.create_subprocess_exec(
            binary, "-nostdin", "-hide_banner", "-loglevel", "info", "-rtsp_transport", "tcp", "-i", source,
            "-map", "0:a:0", "-t", "3", "-af", "volumedetect", "-f", "null", "-",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        async with asyncio.timeout(40):
            _, errors = await process.communicate()
        log = errors.decode(errors="replace")
        mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", log)
        peak = re.search(r"max_volume:\s*(-?[\d.]+) dB", log)
        return {"decoded": process.returncode == 0 and bool(mean),
                "mean_db": float(mean[1]) if mean else None, "peak_db": float(peak[1]) if peak else None}
    finally:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        await relay.close()


async def run(config):
    result = {"tracks": await probe(config)}
    if config.get("decode"):
        result["audio_decode"] = await decode_audio(config)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(asyncio.run(run(json.loads(sys.stdin.readline())))))
    except Exception as error:
        print(json.dumps({"error": type(error).__name__}))
        sys.exit(1)

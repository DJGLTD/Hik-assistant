#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
python="${HA_PYTHON:-python3}"
config="$(mktemp -d /tmp/hik-assist-ui.XXXXXX)"
mkdir -p "$config/custom_components" "$config/media"
cp -R "$repo/tests/ui/ha_fixture/custom_components/hik_ui_fixture" "$config/custom_components/"
ln -s "$repo/custom_components/hik_assistant/frontend" "$config/frontend"
cp "$repo/tests/ui/generated/scene.jpg" "$config/media/scene.jpg"
ffmpeg="$("$python" -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')"
"$ffmpeg" -hide_banner -loglevel error -loop 1 -i "$config/media/scene.jpg" \
  -vf "zoompan=z='1.0+0.00005*on':d=1:s=960x540:fps=15" -t 30 -c:v libx264 \
  -preset ultrafast -pix_fmt yuv420p -g 30 -sc_threshold 0 -f hls -hls_time 2 \
  -hls_list_size 0 -hls_segment_filename "$config/media/segment%03d.ts" "$config/media/live.m3u8"
cp "$config/media/live.m3u8" "$config/media/play.m3u8"
"$ffmpeg" -hide_banner -loglevel error -loop 1 -i "$config/media/scene.jpg" \
  -vf "zoompan=z='1.0+0.00005*on':d=1:s=1920x1080:fps=15" -t 6 -c:v libx264 \
  -preset ultrafast -pix_fmt yuv420p -g 15 -sc_threshold 0 -f hls -hls_time 1 \
  -hls_list_size 0 -hls_segment_filename "$config/media/hd%03d.ts" "$config/media/hd.m3u8"
"$ffmpeg" -hide_banner -loglevel error -loop 1 -i "$config/media/scene.jpg" \
  -vf "zoompan=z='1.0+0.0005*on':d=1:s=640x360:fps=15" -t 3 \
  -c:v libx264 -preset ultrafast -pix_fmt yuv420p -movflags +faststart "$config/media/clip.mp4"
"$ffmpeg" -y -hide_banner -loglevel error -i "$config/media/clip.mp4" -c copy \
  -movflags +frag_keyframe+empty_moov+default_base_moof "$repo/tests/ui/generated/parts.mp4"
cat > "$config/configuration.yaml" <<'YAML'
frontend:
recorder:
  purge_keep_days: 1
http:
  server_host: 127.0.0.1
  server_port: 8124
hik_ui_fixture:
YAML
echo "Isolated UI fixture config: $config"
cd "$config"
exec "$python" -m homeassistant --config "$config" --skip-pip

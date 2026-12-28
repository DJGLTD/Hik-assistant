// Share one HLS library load across the panel and all camera cards.
let loading;

export function loadHls() {
  if (window.Hls) return Promise.resolve(window.Hls);
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/hik-assistant-static/hls.light.min.js";
      script.onload = () => {
        if (window.Hls) resolve(window.Hls);
        else { script.remove(); reject(new Error("HLS unavailable")); }
      };
      script.onerror = () => { script.remove(); reject(new Error("HLS unavailable")); };
      document.head.append(script);
    }).catch(error => { loading = null; throw error; });
  }
  return loading;
}

// The estimated playlist edge can drift behind actual buffered frames.
export function liveDelay(hls, video) {
  const ranges = video.buffered;
  const ahead = ranges?.length ? ranges.end(ranges.length - 1) - video.currentTime : 0;
  return Math.max(0, ahead, hls.latency);
}

// One controller per live player. No polling, extra playlist requests or playback seeks.
export function followLiveEdge(hls, video, onStall) {
  let part = 0, extra = 0, reduceAfter = 0, correctedAt = -Infinity;
  const tune = () => {
    const target = Math.max(.30, 1.65 * part) + extra;
    if (hls.config.liveSyncDuration !== target) hls.targetLatency = target;
  };
  hls.on(window.Hls.Events.LEVEL_LOADED, (_, {details}) => {
    if (!details.live) return;
    part = details.partTarget || 0;
    if (!part) {
      const target = Math.max(3, 1.5 * details.targetduration);
      if (Number.isFinite(target) && hls.config.liveSyncDuration !== target) hls.targetLatency = target;
      return;
    }
    if (extra && performance.now() >= reduceAfter && !video.paused && !document.hidden && video.readyState >= 3) {
      extra = Math.max(0, extra - .15);
      reduceAfter = performance.now() + 5000;
    }
    tune();
  });
  video.onwaiting = () => {
    if (video.paused || video.seeking || !video.currentTime || document.hidden) return;
    onStall?.();
    if (!part) return;
    extra = Math.min(1.5, extra + Math.max(.25, part));
    reduceAfter = performance.now() + 10000;
    tune();
  };
  hls.on(window.Hls.Events.BUFFER_APPENDED, () => {
    if (!part || document.hidden || video.paused || video.seeking || video.readyState < 3) return;
    const gap = liveDelay(hls, video) - hls.targetLatency;
    const now = performance.now();
    // Let hls.js correct small drift with playback speed. Skip only into buffered media.
    if (!Number.isFinite(gap) || gap < .12 || now - correctedAt < 3000) return;
    const ranges = video.buffered, last = ranges.length - 1;
    if (last < 0) return;
    const position = Math.min(video.currentTime + gap, ranges.end(last) - Math.max(.22, 1.2 * part));
    if (position < ranges.start(last) || position - video.currentTime < .11) return;
    correctedAt = now;
    video.currentTime = position;
  });
}

// Consume the recorder's fMP4 parts in order without waiting for the next keyframe.
// The regular HLS player can take over the same authorised session on incompatibility.
export function playParts(hass, video, url, offset, fallback, live = false, continuous = false) {
  const controller = new AbortController();
  const {signal} = controller;
  const Source = window.MediaSource || window.ManagedMediaSource;
  const source = new Source();
  const remote = video.disableRemotePlayback;
  if (Source === window.ManagedMediaSource) video.disableRemotePlayback = true;
  const objectUrl = URL.createObjectURL(source);
  let started = false, timer;
  // Bound forward buffering even if the user pauses or the NVR sends faster than real time.
  const space = () => new Promise(resolve => {
    const check = () => {
      const ranges = video.buffered;
      if (!signal.aborted && ranges.length && ranges.end(ranges.length-1) - video.currentTime > 20) return;
      video.removeEventListener("timeupdate", check);
      signal.removeEventListener("abort", check);
      resolve();
    };
    video.addEventListener("timeupdate", check);
    signal.addEventListener("abort", check, {once:true});
    check();
  });
  const fail = () => {
    if (!signal.aborted) fallback(started ? video.currentTime : offset);
  };
  const read = async path => {
    clearTimeout(timer);
    // A cold recorder can take a full keyframe interval to send init.
    // Switching to the master playlist then waits for yet another keyframe.
    timer = setTimeout(fail, started ? 5000 : live ? 7500 : continuous ? 6500 : 2300);
    const response = await hass.fetchWithAuth(path, {signal});
    if (!response.ok) throw new Error("Recording part unavailable");
    return response;
  };
  const open = async () => {
    const base = new URL(url, location.href);
    if (base.origin !== location.origin || !/^\/api\/hik_assistant\/stream\/[\w-]+\/master_playlist\.m3u8$/.test(base.pathname))
      throw new Error("Unexpected recording URL");
    const root = new URL(".", base).pathname;
    const init = await read(root + (continuous ? "live.mp4" : "init.mp4"));
    const reader = continuous ? init.body.getReader() : null;
    const mime = init.headers.get("Content-Type");
    if (!mime?.includes("codecs=") || !Source.isTypeSupported(mime)) throw new Error("Unsupported recording");
    const buffer = source.addSourceBuffer(mime);
    const update = operation => new Promise((resolve,reject) => {
      const done = () => {
        buffer.removeEventListener("error", reject);
        resolve();
      };
      buffer.addEventListener("updateend", done, {once:true});
      buffer.addEventListener("error", reject, {once:true});
      operation();
    });
    // A late join starts at the latest sync sample. Append the entire catch-up
    // group before seeking so an older frame cannot flash or pass a timing check.
    let joinBytes = live && reader ? Number(init.headers.get("X-Hik-Join-Bytes")) : 0;
    if (joinBytes && (!Number.isSafeInteger(joinBytes) || joinBytes < 0 || joinBytes > 9*1024*1024))
      throw new Error("Invalid video startup size");
    let response = init;
    while (!signal.aborted) {
      if (reader && started) timer = setTimeout(fail, 5000);
      let bytes = reader ? (await reader.read()).value : await response.arrayBuffer();
      if (joinBytes && bytes) {
        if (bytes.length < joinBytes) {
          const chunks = [bytes];
          let length = bytes.length;
          while (length < joinBytes) {
            const next = await reader.read();
            if (next.done) throw new Error("Incomplete video startup");
            chunks.push(next.value);
            length += next.value.length;
          }
          bytes = new Uint8Array(length);
          let pos = 0;
          for (const chunk of chunks) { bytes.set(chunk,pos); pos += chunk.length; }
        }
        joinBytes = 0;
      }
      if (!bytes && started && !live && reader && !signal.aborted) {
        clearTimeout(timer);
        if (source.readyState === "open") source.endOfStream();
        return;
      }
      if (!bytes) throw new Error("Live stream ended");
      if (signal.aborted) return;
      await update(() => buffer.appendBuffer(bytes));
      if (signal.aborted) return;
      if (!started && buffer.buffered.length && buffer.buffered.end(0) > offset) {
        started = true;
        const last = live ? buffer.buffered.length - 1 : 0;
        video.currentTime = live ? Math.max(buffer.buffered.start(last), buffer.buffered.end(last) - .12)
          : Math.max(offset, buffer.buffered.start(0));
        video.play().catch(() => {});
      }
      if (live && started && !video.paused && !video.seeking && video.buffered.length) {
        const edge = video.buffered.end(video.buffered.length - 1);
        const gap = edge - video.currentTime;
        // Keep enough headroom for a fragment and network jitter. Skip a
        // backlog only into the newest buffered range, never across playback.
        if (gap > .34) video.currentTime = Math.max(video.buffered.start(video.buffered.length - 1), edge - .12);
        const rate = gap > .22 && gap <= .34 ? 1.08 : 1;
        if (video.playbackRate !== rate) video.playbackRate = rate;
      }
      if (started && buffer.buffered.length && video.currentTime - buffer.buffered.start(0) > 40)
        await update(() => buffer.remove(0, video.currentTime - 30));
      if (signal.aborted) return;
      if (!reader || started) clearTimeout(timer);
      if (video.buffered.length && video.buffered.end(video.buffered.length-1) - video.currentTime > 30) await space();
      if (signal.aborted) return;
      if (reader) continue;
      const link = /^<(?:segment\/)?(\d+\.\d+\.m4s)>; rel="next"$/.exec(response.headers.get("Link"));
      if (!link) throw new Error("Missing next recording part");
      response = await read(root + "segment/" + link[1]);
    }
  };
  source.addEventListener("sourceopen", () => open().catch(fail), {once:true, signal});
  video.addEventListener("error", fail, {signal});
  timer = setTimeout(fail, 3000);
  video.src = objectUrl;
  return {destroy() {
    controller.abort();
    if (live) video.playbackRate = 1;
    clearTimeout(timer);
    video.removeAttribute("src");
    video.load();
    if (Source === window.ManagedMediaSource) video.disableRemotePlayback = remote;
    URL.revokeObjectURL(objectUrl);
  }};
}

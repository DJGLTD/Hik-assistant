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
    const target = Math.max(.45, 1.5 * part) + extra;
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
    if (!Number.isFinite(gap) || gap < .2 || now - correctedAt < 3000) return;
    const ranges = video.buffered, last = ranges.length - 1;
    if (last < 0) return;
    const position = Math.min(video.currentTime + gap, ranges.end(last) - Math.max(.3, part));
    if (position < ranges.start(last) || position - video.currentTime < .18) return;
    correctedAt = now;
    video.currentTime = position;
  });
}

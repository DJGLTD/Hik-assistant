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

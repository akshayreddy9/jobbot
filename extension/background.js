// JobBot Helper - background worker.
// Pages can't talk to JobBot on your laptop directly (browser security), so the page asks this worker,
// and the worker asks JobBot at http://127.0.0.1:<port>. Nothing is sent anywhere else.

async function jobbotPort() {
  const { port } = await chrome.storage.local.get("port");
  return port || 8765;
}

async function callJobBot(method, path, body, asFile) {
  const port = await jobbotPort();
  const opts = { method, headers: { "X-JobBot": "1" } };           // JobBot only accepts actions with this header
  if (body) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(`http://127.0.0.1:${port}${path}`, opts);
  } catch (e) {
    return { error: "JobBot isn't running on this computer. Start it (start_windows.bat) and try again." };
  }
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}));
    return { error: data.error || `JobBot said: ${resp.status}` };
  }
  if (asFile) {
    // Files are sent to the page as base64 text (messages can't carry binary data)
    const buf = new Uint8Array(await resp.arrayBuffer());
    let bin = "";
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    const name = (resp.headers.get("content-disposition") || "").match(/filename="?([^";]+)"?/);
    return { base64: btoa(bin), type: resp.headers.get("content-type") || "application/octet-stream",
             name: name ? decodeURIComponent(name[1]) : "resume.pdf" };
  }
  return resp.json();
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "jobbot-api") {
    callJobBot(msg.method || "GET", msg.path, msg.body, msg.asFile).then(sendResponse);
    return true;                                                    // answer asynchronously
  }
  return false;
});

// JobBot Helper - the toolbar popup: connection status + "Fill this application" on ANY site.
const $ = (s) => document.querySelector(s);

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function status() {
  const { port } = await chrome.storage.local.get("port");
  $("#port").value = port || 8765;
  chrome.runtime.sendMessage({ type: "jobbot-api", method: "GET", path: "/api/extension/ping" }, (r) => {
    $("#state").className = r && r.ok ? "ok" : "bad";
    $("#state").textContent = r && r.ok ? "✅ Connected to JobBot on this computer." : (r && r.error) || "JobBot isn't running.";
  });
}

// Load the helper into the current page (job boards get it automatically; other sites when you click here)
async function sendToPage(type) {
  const tab = await activeTab();
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ["content.js"] });
  } catch (e) {
    $("#state").className = "bad";
    $("#state").textContent = "This page can't be filled (browser pages and the Chrome Web Store are protected).";
    return;
  }
  chrome.tabs.sendMessage(tab.id, { type }, () => void chrome.runtime.lastError);
  window.close();
}

$("#fill").addEventListener("click", () => sendToPage("jobbot-fill"));
$("#applied").addEventListener("click", () => sendToPage("jobbot-applied"));
$("#save-port").addEventListener("click", async (e) => {
  e.preventDefault();
  await chrome.storage.local.set({ port: Number($("#port").value) || 8765 });
  status();
});
status();

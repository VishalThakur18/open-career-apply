import { googleClientId } from "./config.js";

const el = id => document.getElementById(id);
const scope = "https://www.googleapis.com/auth/gmail.send";
const emailPattern = /^[A-Z0-9._+%-]+@[A-Z0-9.-]+\.[A-Z]{2,}$/i;
const limit = 5;
let jobs = [];
let contacts = new Map();
let session;
let busy = false;
const selected = new Set();
const status = message => { el("status").textContent = message; };

function encode(bytes) {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return btoa(binary);
}
const text64 = text => encode(new TextEncoder().encode(text));
const wrap = text => text.match(/.{1,76}/g).join("\r\n");

function rawEmail(job, from, name, pdf) {
  const boundary = "career-" + crypto.randomUUID();
  const subject = "Application for " + job.title.replace(/[\r\n]/g, " ").slice(0, 145);
  const focus = job.skills.length ? "I was particularly interested in the role’s focus on " + job.skills.join(", ") + ". " : "";
  const body = "Hello,\n\nI’m applying for the " + job.title + " position at " + job.company + ". " + focus +
    "I’ve attached my résumé for your consideration.\n\nJob posting: " + job.url + "\n\nThank you,\n" + name;
  const mime = [
    "From: " + from, "To: " + job.contact, "Subject: =?UTF-8?B?" + text64(subject) + "?=",
    "MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="' + boundary + '"', "", "--" + boundary,
    "Content-Type: text/plain; charset=UTF-8", "Content-Transfer-Encoding: base64", "", wrap(text64(body)),
    "--" + boundary, "Content-Type: application/pdf", 'Content-Disposition: attachment; filename="Resume.pdf"',
    "Content-Transfer-Encoding: base64", "", wrap(encode(pdf)), "--" + boundary + "--", "",
  ].join("\r\n");
  return text64(mime).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

function chooseAccount() {
  if (!googleClientId) return status("Set the Google OAuth web client ID in docs/config.js first.");
  if (!globalThis.google?.accounts?.oauth2) return status("Google sign-in is still loading. Try again.");
  const client = google.accounts.oauth2.initTokenClient({
    client_id: googleClientId,
    scope: "openid email " + scope,
    include_granted_scopes: false,
    callback: async response => {
      if (response.error || !response.scope?.split(" ").includes(scope)) return status("Google did not grant Gmail send access.");
      try {
        const profileResponse = await fetch("https://openidconnect.googleapis.com/v1/userinfo", {
          headers: { Authorization: "Bearer " + response.access_token },
        });
        const profile = await profileResponse.json();
        if (!profileResponse.ok || !profile.email_verified || !emailPattern.test(profile.email || "")) throw Error("Could not verify the selected sender.");
        session = { token: response.access_token, email: profile.email, expires: Date.now() + Number(response.expires_in) * 1000 };
        el("sender").textContent = session.email;
        el("disconnect").hidden = false;
        status("Gmail sender is ready.");
        render();
      } catch (error) {
        status(error.message);
      }
    },
    error_callback: () => status("Google sign-in was closed or could not open."),
  });
  client.requestAccessToken({ prompt: "select_account consent" });
}

const visible = job => (!el("city").value || job.city.startsWith(el("city").value)) && (!el("track").value || job.track === el("track").value);
const keyFor = (email, job) => "career-apply:" + email.toLowerCase() + ":" + job.id;
const record = job => session && localStorage.getItem(keyFor(session.email, job));
function contactFor(job) {
  if (job.city.startsWith("Remote ·")) return "";
  return job.contact || contacts.get(job.companyDomain)?.email || "";
}
const eligible = job => emailPattern.test(contactFor(job)) && !record(job);
el("contacts").onchange = async () => {
  const file = el("contacts").files[0];
  if (!file) return;
  try {
    if (file.size > 1000000) throw Error("Contact file must be 1 MB or smaller.");
    const rows = JSON.parse(await file.text());
    if (!Array.isArray(rows)) throw Error("Contact file must contain a JSON array.");
    const next = new Map();
    for (const row of rows) {
      if (!row || typeof row.domain !== "string" || typeof row.email !== "string") throw Error("Each contact needs a domain, email and source.");
      const domain = row.domain.trim().toLowerCase(), email = row.email.trim().toLowerCase();
      const source = new URL(row.source);
      if (!emailPattern.test(email) || email.split("@")[1] !== domain ||
          source.protocol !== "https:" || !(source.hostname === domain || source.hostname.endsWith("." + domain))) {
        throw Error("Each contact needs a corporate email and an HTTPS source on that company’s domain.");
      }
      if (next.has(domain)) throw Error("Use one verified recruiting contact per company domain.");
      next.set(domain, {email, source: source.href});
    }
    contacts = next;
    selected.clear();
    render();
    status(contacts.size + " contacts loaded in this browser session.");
  } catch (error) {
    status(error.message);
  }
};
function node(tag, text) {
  const result = document.createElement(tag);
  if (text) result.textContent = text;
  return result;
}

function render() {
  const list = el("jobs");
  list.replaceChildren();
  let count = 0;
  for (const job of jobs.filter(visible)) {
    count++;
    const article = node("article");
    const href = new URL(job.url);
    const title = node("a", job.title);
    if (href.protocol === "https:") title.href = href.href;
    title.target = "_blank";
    title.rel = "noopener noreferrer";
    const heading = node("h2"); heading.append(title);
    article.append(heading, node("p", job.company + " · " + job.city + " · " + job.track + (job.source ? " · " + job.source : "")), node("p", job.experience));
    const sent = record(job);
    if (eligible(job)) {
      const checkbox = node("input");
      checkbox.type = "checkbox";
      checkbox.checked = selected.has(job.id);
      checkbox.disabled = busy;
      checkbox.onchange = () => {
        if (checkbox.checked) selected.add(job.id);
        else selected.delete(job.id);
        updateApply();
      };
      const label = node("label");
      label.append(checkbox, document.createTextNode(" Apply via " + contactFor(job)));
      article.append(label);
      const source = node("a", "Contact source");
      source.href = job.contact ? job.url : contacts.get(job.companyDomain).source;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      article.append(source);
    } else {
      article.append(node("small", sent === "pending" ? "Send unconfirmed. Check Gmail Sent before retrying." :
        sent ? "Sent from this browser" : "Apply through the official posting."));
    }
    const applyLink = node("a", "Open application");
    if (href.protocol === "https:") applyLink.href = href.href;
    applyLink.target = "_blank";
    applyLink.rel = "noopener noreferrer";
    const application = node("p");
    application.append(applyLink);
    article.append(application);
    list.append(article);
  }
  if (!count) list.append(node("p", "No matching jobs in the current feeds."));
  updateApply();
}

function batch() {
  return jobs.filter(job => selected.has(job.id) && visible(job) && eligible(job));
}
function updateApply() {
  const count = batch().length;
  el("apply").disabled = busy || !session || !count || count > limit;
  el("apply").textContent = "Apply to selected jobs (" + count + ")";
}

async function apply() {
  if (busy || !session) return;
  const queue = batch().map(job => ({...job, contact: contactFor(job)}));
  if (!queue.length || queue.length > limit) return;
  if (new Set(queue.map(job => job.contact)).size !== queue.length) return status("Select one job per recruiter in this batch.");
  const sender = session;
  if (sender.expires < Date.now() + 60000) return status("Choose your Gmail account again to renew access.");
  const file = el("resume").files[0];
  const name = el("name").value.trim();
  if (!name || !file || file.size > 4000000) return status("Enter your name and choose a PDF under 4 MB.");
  const pdf = new Uint8Array(await file.arrayBuffer());
  if (new TextDecoder().decode(pdf.slice(0, 5)) !== "%PDF-") return status("Choose a valid PDF résumé.");
  if (busy || sender !== session) return;
  const recipients = queue.map(job => job.title + " → " + job.contact).join("\n");
  if (!confirm("Send " + queue.length + " email(s) from " + sender.email + " with " + file.name + "?\n\n" + recipients)) return;
  busy = true;
  el("connect").disabled = el("disconnect").disabled = el("select").disabled = true;
  render();
  let successes = 0;
  try {
    await navigator.locks.request("career-apply:" + sender.email.toLowerCase(), async () => {
      for (const job of queue) {
        const key = keyFor(sender.email, job);
        if (localStorage.getItem(key)) continue;
        if (sender.expires <= Date.now()) throw Error("Google access expired. Choose the sender again.");
        const raw = rawEmail(job, sender.email, name, pdf);
        localStorage.setItem(key, "pending");
        const response = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", {
          method: "POST",
          headers: { Authorization: "Bearer " + sender.token, "Content-Type": "application/json" },
          body: JSON.stringify({ raw }),
          signal: AbortSignal.timeout(20000),
        });
        if (!response.ok) {
          if ([400, 401, 403, 404, 429].includes(response.status)) localStorage.removeItem(key);
          throw Error("Gmail returned HTTP " + response.status + ". Check Sent for unconfirmed messages.");
        }
        const sent = await response.json();
        if (!sent.id) throw Error("Gmail did not return a message ID. Check Sent before retrying.");
        localStorage.setItem(key, sent.id);
        selected.delete(job.id);
        successes++;
      }
    });
    status(successes + " email(s) sent. Check Gmail Sent.");
  } catch (error) {
    status(successes + " email(s) confirmed. " + error.message);
  } finally {
    busy = false;
    el("connect").disabled = el("disconnect").disabled = el("select").disabled = false;
    render();
  }
}

el("connect").onclick = chooseAccount;
el("disconnect").onclick = () => {
  if (busy || !session) return;
  const { token } = session;
  session = undefined;
  el("sender").textContent = "No sender connected";
  el("disconnect").hidden = true;
  google.accounts.oauth2.revoke(token, () => {});
  render();
};
el("select").onclick = () => {
  selected.clear();
  const seen = new Set();
  for (const job of jobs.filter(visible).filter(eligible)) {
    if (seen.has(contactFor(job))) continue;
    selected.add(job.id);
    seen.add(contactFor(job));
    if (selected.size === limit) break;
  }
  render();
};
el("apply").onclick = apply;

const portalSearch = node("p");
portalSearch.setAttribute("aria-label", "Search external job portals");
el("freshness").after(portalSearch);
function updatePortalSearch() {
  const roles = {Cloud: "Cloud Engineer", DevOps: "DevOps Engineer", "Applied AI": "Applied AI Engineer"};
  const role = roles[el("track").value] || "Cloud DevOps AI Engineer";
  const city = el("city").value || "India";
  const remote = city === "Remote";
  const linkedin = new URL("https://www.linkedin.com/jobs/search/");
  linkedin.search = new URLSearchParams({keywords: role, location: remote ? "India" : city, f_E: "2"});
  if (remote) linkedin.searchParams.set("f_WT", "2");
  const indeed = new URL("https://in.indeed.com/jobs");
  indeed.search = new URLSearchParams({q: role, l: city});
  const slug = value => value.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-");
  const naukri = "https://www.naukri.com/" + slug(role) + "-jobs" + (city === "India" ? "" : "-in-" + slug(city));
  portalSearch.replaceChildren(document.createTextNode("Search more jobs: "));
  for (const [label, href] of [["LinkedIn", linkedin.href], ["Naukri", naukri], ["Indeed", indeed.href]]) {
    const link = node("a", label);
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    portalSearch.append(link, document.createTextNode("  "));
  }
}
updatePortalSearch();
el("city").onchange = el("track").onchange = () => {render();updatePortalSearch();};
try {
  const response = await fetch("./jobs.json", { cache: "no-store" });
  if (!response.ok) throw Error("Job feed unavailable.");
  const snapshot = await response.json();
  jobs = snapshot.jobs;
  el("freshness").textContent = snapshot.updated ? "Last scan " + new Date(snapshot.updated).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST" : "The first job scan has not run yet.";
  for (const source of snapshot.sources) el("sources").append(node("li", source.company + " · " + (source.error || source.matches + " matches")));
  render();
} catch (error) {
  status(error.message);
}

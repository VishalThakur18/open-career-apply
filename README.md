# Open Career Apply

Public, credential-free job search and on-demand Gmail outreach for Cloud, Applied AI, and DevOps roles. Defaults target Noida, Gurugram (Gurgaon), Bangalore (Bengaluru), and India-compatible remote roles. The scanner requires explicit experience evidence and excludes ranges above two years, open-ended requirements, and senior titles. Remote listings without an explicit region are shown for review and have email sending disabled.

## Run locally

Requires Python 3.10 or newer and a modern browser.

```sh
python3 scripts/scan.py
python3 -m http.server 8000 --directory docs
```

Open [localhost:8000](http://localhost:8000). Feed search and browsing work immediately. Edit `sources.json` to add the public Greenhouse or Lever board identifier and official company domain. Neither feed reads nor the scanner require an account. The job list can be empty if no posting meets every filter.

## Publish on GitHub Pages

1. Create a GitHub repository, copy this project into it, and push to `main`.
2. Under **Settings → Pages → Build and deployment**, choose **GitHub Actions**.
3. Open **Actions → Refresh jobs and publish → Run workflow**. The workflow scans sources and uploads only the `docs/` directory. The Pages deployment shows the public URL. The workflow is scheduled daily at 09:00 IST. GitHub may delay scheduled runs.
4. Keep the repository active and the Actions workflow enabled. The Pages site remains available between runs. Gmail sends occur when you click Apply in the browser. The scheduled workflow only refreshes public jobs.

## Enable Gmail sending

1. In a Google Cloud project, enable **Gmail API** and configure the OAuth consent screen.
2. Create an OAuth **Web application** client. Add the exact Pages origin under **Authorized JavaScript origins**, such as `https://YOUR-USERNAME.github.io`. Do not include the repository path. Add `http://localhost:8000` for local use if needed.
3. If the consent screen is in testing mode, add each Gmail sender as a test user. Publishing Gmail access for other people can require Google's verification process.
4. Paste the public **client ID** into `docs/config.js` and redeploy. The browser token flow uses no client secret and no redirect URI registration. Never commit passwords, tokens, mail lists, or résumés.
5. Click **Choose Gmail account**, select the sender, and approve Gmail send access. The portal displays the email Google verified. Choose another account to switch. Enter your name, choose your latest PDF, select jobs, and confirm **Apply**. Gmail sends each application from the selected account and records it in that account's Sent mailbox.

## Recruiting contacts

The scanner extracts a single email in application or recruiting context from each public JD and checks it against the company's configured domain. Postings without a contact link to the original application page.

The [Company-wise HR Contacts in India repository](https://github.com/pushpank-dhruw/hr-contact-directory) can be used as a research lead. Its entries may be stale or personal and the repository does not establish that its contacts are responsible for particular jobs. Verify any candidate address on an official recruiting page first. The project ships no third-party roster.

To supply verified contacts, copy `contacts.example.json`, replace the examples with up-to-date recruiting addresses and official HTTPS source URLs, then load the file in the portal. The mapping is exact by employer domain, stays in browser memory, and is never uploaded or published. The application always displays each recipient and source before you send.

## Send behaviour

A batch supports up to five selected jobs and one job per recipient. Gmail access and the PDF stay in the current browser session. A local ledger records successful message IDs by sender and job. A timeout leaves that job marked unconfirmed to avoid immediate duplicate sends. Check Gmail Sent from any other device before resending. Browser-only OAuth does not provide unattended follow-ups. See `LICENSE` for source licensing.

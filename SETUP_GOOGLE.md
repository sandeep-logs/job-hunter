# Google Sheets setup

This takes about 10 minutes, once. The scraper writes into a Sheet **you** own. It does not create the Sheet, because Google service accounts have no storage quota of their own and cannot own Drive files.

---

## 1. Create a Google Cloud project

1. Go to <https://console.cloud.google.com/>.
2. Top-left project picker → **New project**.
3. Name it `jobscraper` → **Create**, then make sure it is selected.

## 2. Enable the API

1. Go to **APIs & Services → Library**.
2. Search for **Google Sheets API** → open it → **Enable**.
3. (Optional but harmless) Enable **Google Drive API** too, in case you later want the bot to list or create files.

You do **not** need OAuth consent screens or billing.

## 3. Create a service account

1. Go to **APIs & Services → Credentials**.
2. **Create credentials → Service account**.
3. Name: `jobscraper-bot` → **Create and continue** → skip the optional role steps → **Done**.
4. Click the new service account → **Keys** tab → **Add key → Create new key → JSON → Create**.
5. A `.json` file downloads. Rename it to `service_account.json` and move it into:

   ```
   <project-root>\credentials\service_account.json
   ```

## 4. Copy the bot's email

On the service account's **Details** tab, copy the email. It looks like:

```
your-bot@your-project-id.iam.gserviceaccount.com
```

## 5. Create and share the Sheet

1. In Google Drive, create a blank Google Sheet named **Job Search** (or any name you like).
2. Click **Share**.
3. Paste the service-account email, set role to **Editor**, and send. Ignore the "outside your organisation" warning.
4. Copy the Sheet ID from the URL:

   ```
   https://docs.google.com/spreadsheets/d/  THIS_LONG_ID  /edit
   ```

## 6. Tell the scraper about it

Open `config.yaml` and set:

```yaml
google_sheets:
  enabled: true
  credentials_file: "credentials/service_account.json"
  spreadsheet_id: "PASTE_THE_ID_HERE"
```

The scraper creates the tabs **All Jobs**, **New Today**, **Applied** and **Run Log** automatically on first run. It does not touch other tabs.

## 7. Test

From the project folder:

```bat
run.bat --dry-run
```

This writes only `data\jobs_latest.xlsx`. When that looks right:

```bat
run.bat
```

---

## Common errors

**`The caller does not have permission`**
The Sheet was not shared with the service-account email, or the email was mistyped. Share again as **Editor** and check the exact address.

**`API has not been used in project ... before or it is disabled`**
Step 2 was skipped, or you enabled it in a different Google Cloud project than the one the key belongs to.

**`Service Accounts do not have storage quota`**
You asked the bot to create a file. It cannot. Create the Sheet yourself and share it, as in step 5.

**`invalid_grant` / `Could not deserialize key data`**
The JSON key is corrupt or was copied from chat. Download it again from the service account's **Keys** tab.

**Sheet fills but links are not clickable**
Google Sheets linkifies plain `https://` URLs automatically. If your locale/dataset setting blocks it, select the Apply Link column → **Insert → Link**, or use the local `.xlsx` backup, where links are real hyperlinks.

---

## Security notes

- Treat `credentials/service_account.json` like a password. It is already in `.gitignore`.
- The bot can edit only files shared with its email. It cannot browse your Drive.
- To revoke access, delete the key in Google Cloud and remove the email from the Sheet's share list.

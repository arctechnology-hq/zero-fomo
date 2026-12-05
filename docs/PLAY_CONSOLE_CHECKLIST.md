# Google Play — Console Checklist for 0 FOMO

Everything below that says **you** needs the account holder in a browser: Google
verifies identity and takes payment, and neither can be delegated. Everything that
says **CI** or **done** is automated or already in the repo.

## 0. Values to enter (copy exactly)

| Field | Value |
|---|---|
| Developer name (public) | `ARC Technology` |
| Account type | Organisation |
| Legal business name | `A.R.C Technology` (business-name registration; licensee Cappucienne McEva Richardson) |
| Business Licence | Annual No. 20118619, TIN 131-446-276 (Business Licence Act 2023), issued 2026-08-26 |
| NIB employer registration | 100548900 |
| Address | #22 Denice Cay, Nassau, New Providence, The Bahamas |
| Website | `https://arctechnologyhq.com` |
| Contact email (public) | `info@arctechnologyhq.com` |
| Phone | +1 242 427 7745 (company number changed 2026-11-30; Play Console developer profile, store listing contact and the D&B record still carry +1 242 804 9467 until changed there - Play needs a code sent to the new number) |
| App name | `0 FOMO: Local Events` |
| Package | `com.arctechnology.zerofomo` |
| Category | Events |
| Privacy policy URL | `https://0fomo.app/privacy.html` |

## 1. D-U-N-S number — ISSUED: **815233241** (confirmed 2026-10-30)

Requested through **Dunsguide** (CIAL Dun & Bradstreet, the D&B partner for
Central America and the Caribbean) — the D&B US "Google developer" flow is
US-only (requires a US ZIP). Account holder: Cappucienne Richardson
(rhan.richardson@arctechnologyhq.com). Workflow:
https://www.dunsguide.com/workflows/2ab8a361-c1a9-4630-a440-acf313c7965b/success

Submitted: legal name A.R.C Technology (trade name ARC Technology), Bahamas,
TIN 131446276, founded 2025, industry "Computer related consulting services",
+1 242 804 9467, arctechnologyhq.com, 2 employees, annual sales USD 10,000
(estimate), owner Cappucienne McEva Richardson associated since 2025-04-01,
address #22 Denice Cay, Venice Bay, Nassau, New Providence; TIN certificate
(Form 18A) uploaded as tax registration; CIAL Business Information Report
workbook completed and uploaded (copy in the FIE secrets folder next to the
keystore). Plan: "Access" (free). Expect the number by email within 30 business
days; D&B may phone +1 242 804 9467 to validate.
**Status 2026-09-16:** Dunsguide My Account shows reference **210745**,
"Delivery in progress", estimated delivery **2026-10-26** (39 days). A paid
plan promises 2 business days if the Play submission can't wait. Check at
https://www.dunsguide.com/my-account (CIAL login as rhan.richardson@arctechnologyhq.com).

**Status 2026-10-13:** not received yet (13 days before the 26 Oct ETA). The
only CIAL mail in the Workspace inbox is a Sep 11 account-invite (Trash) and a
Sep 17 sales follow-up from Kavin Hewitt, CIAL business consultant (landed in
**Spam** — it is a consultation pitch, not the number, but the delivery email
could be filtered the same way: watch Spam for `cialdnb.com` / dunsguide until
the number lands). Dunsguide My Account needs the owner's login to re-check.

**Status 2026-10-30 — ISSUED.** Dunsguide → company Home (A.R.C Technology)
shows **D-U-N-S® Number 815233241**, service *Active*, plan "D-U-N-S® Access"
(free), registered to "Cappucienne McEva Richardson", trade name A.R.C
Technology, TIN 131446276, 22 Denice Cay. No delivery email was seen (check
Spam if one is needed for records). Use this number in §2 step 2 and for the
Apple Developer Program. If Play Console says the number is not found, wait
and retry: Google's lookup can lag D&B by up to ~30 days for new numbers — do
not file a second request. `PLAY_SUPPORT_NOTE.md` is no longer needed.

## 2. Play Console account (you, ~20 min + verification)

0. **2-step verification first.** Checked 2026-10-30: the signup page stops at
   "Turn on 2-step verification" for rhan.richardson@arctechnologyhq.com. Enable
   it at https://myaccount.google.com/signinoptions/two-step-verification (owner
   only), then continue.
1. Sign in at https://play.google.com/console/signup with
   `rhan.richardson@arctechnologyhq.com` (Workspace account, not Gmail).
2. Choose **Organisation**. Enter the D-U-N-S number **815233241** when prompted; if it is not
   found yet (lookup lag), the form lets you save and return.
3. Pay the one-time **USD 25** registration.
4. Verification: Google may ask for the Business Licence and an ID for the
   licensee; upload the PDFs from Drive → Registrations & Filings.
5. Developer page: name `ARC Technology`, email `info@arctechnologyhq.com`,
   website. Contact email must be verified by link.

**Status 2026-11-03 — ACCOUNT CREATED.** Organisation account "ARC Technology",
developer account ID **5442638523707333487**, owner rhan.richardson@arctechnologyhq.com,
USD 25 paid. Steps 0-5 above are done. What it took, for the record:

- The existing "ARC Technology" payments profile (Workspace + Cloud billing) could
  NOT take D-U-N-S 815233241: Google compares the payments-profile legal name with
  the D&B record ("Cappucienne McEva Richardson") and refused the link on the
  second try ("entered for a different organization", limited tries). Fix: a
  **new payments profile** created from the D&B record (legal name Cappucienne
  McEva Richardson, Denice Cay 22, Venice Bay, Nassau). Workspace/Cloud invoices
  stay under ARC Technology. Play shows the D&B legal name + address publicly as
  the organisation details, with "ARC Technology" as the developer name.
- Public profile: +1 242 804 9467, info@arctechnologyhq.com (verified by code).
  Contact for Google: Rhan Richardson, info@arctechnologyhq.com, +1 242 804 9467,
  English (US). Organisation size 1-10, website https://arctechnologyhq.com.
- Apps: 1 app planned, earns money via paid apps + in-app purchases, no
  sensitive categories. "Other Google accounts used with Play Console": No.
- Website ownership verified 2026-11-03 via the existing Search Console domain
  property (sc-domain:arctechnologyhq.com, same account) — instant.
- Gotchas: the Google Payments dialog is an iframe that freezes Chrome
  screenshots for the Claude extension (drive by refs, or let the owner click);
  the signup page lets the personal Gmail (/u/0) create an account — always use
  /u/1 (Workspace); consent checkboxes and Terms are owner clicks.

**Open before "Create app" unlocks (Home → "Complete account verifications"):**
1. Organisation document — upload the Business Licence PDF
   (Drive: `2026-08-26_Business-Licence-Certificate_Annual-20118619.pdf`,
   licensee Cappucienne McEva Richardson, must match the D&B name/address).
2. Authorised representative — Rhan's government ID (Google ID check).
3. Phone verification — unlocks after 1-2 are approved; the Aliv eSIM does not
   receive forwarded SMS, choose the voice-call option.
Google quotes "a few days" for document review. **Submitted 2026-11-03** (Rhan): Business Licence PDF as the organisation document (TIN certificate downloaded alongside as a backup) + representative ID; copies in `%USERPROFILE%\Downloads\PlayConsole_Verification\`.
## 3. API access for CI (you, 10 min, once the account is verified)

1. Play Console → Settings → API access → link the GCP project `zerofomo-prod`
   (create it in https://console.cloud.google.com under the ARC organisation if it
   does not exist).
2. Create a service account `play-publisher@zerofomo-prod.iam.gserviceaccount.com`,
   grant it **Release manager** in Play Console → Users and permissions, download
   its JSON key.
3. GitHub → arctechnology-hq/zero-fomo → Settings → Secrets → Actions: add
   `PLAY_SERVICE_ACCOUNT_JSON` (the file contents). The four signing secrets are
   set by `Set-ZeroFomoSecrets.ps1` (see Signing below).

## 4. Signing (done; secrets set 2026-09-11)

- Upload keystore generated 2026-09-11:
  `%LOCALAPPDATA%\FIE\secrets\zerofomo\zerofomo-upload.jks`, alias
  `zerofomo-upload`, RSA 4096, valid 27 years. Passwords sit next to it in
  `zerofomo-upload.dpapi` (Windows DPAPI, this user on RR-002 only).
- Vault it: `pwsh ./_FIE/FIE_KeyVault.ps1 -Encrypt` after adding the two files to
  the vault manifest, then `-SyncToCloud`.
- GitHub secrets `ZEROFOMO_UPLOAD_KEYSTORE_B64`, `ZEROFOMO_KEYSTORE_PASSWORD`,
  `ZEROFOMO_KEY_ALIAS`, `ZEROFOMO_KEY_PASSWORD` are set (re-run
  `Set-ZeroFomoSecrets.ps1` to rotate). Environment `play-internal` requires
  approval from the org owner and only accepts `v*` tags.
- Until `PLAY_SERVICE_ACCOUNT_JSON` exists, the release job still builds and
  signs the AAB and attaches it to a GitHub Release; upload that file in Play
  Console by hand for the first release (this is also where Play App Signing is
  enrolled).
- On first upload choose **Play App Signing** (Google-managed signing key). Then
  copy the *app signing* SHA-256 from Console → Setup → App signing into
  `site/assetlinks.json` and commit.

## 5. Create the app (you, 10 min)

Console → Create app: name `0 FOMO: Local Events`, default language English (US),
App, **Paid** (owner decision 2026-11-03: **US$1.99**; free→paid is irreversible on
Play, paid→free is allowed any time). Declarations: no ads; not designed for
children; no government app.

**Paid-app prerequisites (before the price can be set):** the payments profile
linked to the developer account (Cappucienne McEva Richardson, D-U-N-S 815233241)
needs merchant setup in Play Console → Setup → Payments profile: bank account for
payouts + tax info (Bahamas: merchant registration supported, USD) — owner data.
Then Monetise → Products → App pricing: US$1.99 base price, let Play convert the
other countries. Service fee 15 % on the first US$1M/yr once enrolled in the
15 % tier (Settings → Developer account → Service fee tiers). IARC "no purchases"
stays correct (an up-front price is not an in-app purchase); Data safety unchanged.

## 6. Store listing (you paste; assets in repo)

| Asset | File |
|---|---|
| App icon 512×512 | `store/graphics/icon-512.png` |
| Feature graphic 1024×500 | `store/graphics/feature-graphic-1024x500.png` |
| Phone screenshots (4) | `store/graphics/screenshots/phone/` (Galaxy S24+, 1080×2340; retaken 2026-11-03 on v0.10.1: Nassau feed, regatta detail, weekend filter, Saved) |
| Title | `store/listing/en-US/title.txt` |
| Short description | `store/listing/en-US/short_description.txt` |
| Full description | `store/listing/en-US/full_description.txt` |

## 7. Policy forms (you, answers below)

**App content → Privacy policy:** URL from section 0.
**App access:** All functionality is available without special access.
**Ads:** No, the app does not contain ads.
**Content rating (IARC):** category Utility/Productivity/Communication/Other →
no violence, no sexual content, no profanity, no controlled substances (event
listings may link to venues that serve alcohol, but the app does not depict or
promote it), no purchases, no sharing of location. **User interaction:** the
"Send to 0 FOMO" share target lets users forward posts; forwarded content is
extracted and reviewed (auto-approved only above 0.85 confidence, otherwise by
a person) before it can appear as a listing, and users never see each other's
raw submissions. Answer the "users can share content" questions accordingly
(content is moderated before publication). Expected rating: Everyone / PEGI 3.
**Target audience:** 18 and over. Not appealing to children.
**News app:** No. **COVID-19 tracing:** No.

**Data safety** (what the app actually does as of v0.9.x; policy text at
`site/privacy.html` matches this table; verify against the code before the
first submission if anything shipped since):

| Question | Answer |
|---|---|
| Does your app collect or share any of the required user data types? | **Yes** (only via "Send to 0 FOMO") |
| Is all of the user data collected by your app encrypted in transit? | Yes (HTTPS, inbox.0fomo.app) |
| Do you provide a way for users to request that their data is deleted? | Yes (email request; no accounts exist) |
| Account creation / account deletion | Not applicable (no accounts) |

Data types to declare (leave every other type unchecked):

| Data type | Collected | Shared | Optional? | Ephemeral | Purpose | Notes |
|---|---|---|---|---|---|---|
| Location → Approximate location | **No** | No | — | — | — | Coarse fix is matched to the bundled gazetteer on-device; only the city name is kept and nothing is transmitted. Under Play's definition (transmitted off-device) this is not collected. Keep the `ACCESS_COARSE_LOCATION` permission declared in the permissions section only. |
| Photos and videos → Photos | **Yes** | No | Optional (user-initiated) | No (kept ≤ 90 days) | App functionality | Flyer image the user forwards. Processed by Google Gemini API / DeepSeek API as service providers (not "sharing" under Play's definition). |
| App activity → Other user-generated content | **Yes** | No | Optional (user-initiated) | No (kept ≤ 90 days) | App functionality | Forwarded text / link + optional note. |
| Device or other IDs | **Yes** | No | Required for the forward feature only | No | Fraud prevention, security and compliance | Random per-install ID sent only with forwarded posts, for hourly rate limiting. Not the advertising ID, not a hardware ID. |
| Personal info, Financial, Health, Messages, Contacts, Calendar, Files, Audio, Installed apps, Browsing, Crash logs, Diagnostics | No | No | — | — | — | Not collected. Crash reporting is planned before the 50 % rollout; add "Crash logs" + "Diagnostics" (collected, not shared, analytics) when Crashlytics lands and update the privacy page first. |

**Advertising ID:** the app does not use it (declare "No").

**Government apps:** No. **Financial features:** None. **Health:** None.
**Advertising ID:** the app does not use it (declare "No").

## 8. Release (CI + you)

1. **Use 0.10.1 (versionCode 14)**, tagged 2026-11-03:
   https://github.com/arctechnology-hq/zero-fomo/releases/tag/v0.10.1 (0.10.0 / code 13 was the 2026-10-30 candidate; 0.10.1 fixes the detail-page layout gap found while retaking the store screenshots).
   (History: 0.8.1 / versionCode 10 was the first CI-signed AAB.) CI built the signed AAB and attached it
   to https://github.com/arctechnology-hq/zero-fomo/releases/tag/v0.8.1 .
   Upload that `app-release.aab` in Play Console for the first internal-testing
   release (enrol in Play App Signing when prompted). Later tags upload
   automatically once `PLAY_SERVICE_ACCOUNT_JSON` is set.
2. Console → Testing → Internal → add testers (up to 100 emails) → copy the
   opt-in link → install on a phone → run the on-device checklist in
   `docs/RELEASE_PLAYBOOK.md` A4.
3. Read the **Pre-launch report** (Console → Testing → Pre-launch report).
4. Promote the same release to **Closed testing** for a week, then
   **Production**, countries: Bahamas + United States to start, staged rollout
   20 % → 50 % → 100 %.

## 9. Blockers cleared in this repo

- [x] Target API 36 (AGP 8.11.2, Gradle 8.13, Kotlin 2.1.21).
- [x] Privacy policy page served from the Pages site at https://0fomo.app/privacy.html (DNS: 4 apex A records + www CNAME, DNS-only, added 2026-09-11).
- [x] Store icon + feature graphic rendered from the mark.
- [x] Listing copy (refreshed 2026-10-30 for v0.10.0: 46 markets across the
      Bahamas, Caribbean, Florida/Atlanta, Mexico and Central America; six
      languages; adaptive scope).
- [x] v0.10.1 (versionCode 14) tagged 2026-11-03 -> CI signed AAB on the GitHub
      Release (first upload is by hand; see §8). Supersedes v0.10.0.
- [x] Phone screenshots (4, Galaxy S24+, 1080×2340) retaken 2026-11-03 on
      v0.10.1 with the Bahamas country theme (Nassau feed, regatta detail,
      weekend filter, Saved with three hearted events); status bar strip flattened.
- [x] Privacy page + Data safety answers cover "Send to 0 FOMO" (2026-09-16).
- [ ] Crash reporting (Crashlytics) — not required for submission; planned before
      the 50 % rollout step.

**Status 2026-11-05 — APP CREATED, INTERNAL TRACK LIVE.** Trader status declared and both
phone numbers verified by Rhan (personal number for now; swap to the ARC line later).
App created by Rhan: `0 FOMO: Local Events`, Paid, en-US, app id 4972942514018512539.
Play App Signing enrolled with a Google-generated key; its SHA-256 is in
`site/assetlinks.json` (commit f967d24). Internal testing releases: 14 (0.10.1) and
15 (0.10.2, the production candidate), both "Available to internal testers", not reviewed.
Compliance review: `docs/PLAY_COMPLIANCE_REVIEW_2026-11-05.md` (three fixes shipped in
v0.10.2). Known gap: the internal **tester email list would not save** from the Chrome
extension (dialog accepts the two addresses, Save changes never closes) — add it by hand:
Internal testing → Testers → Create email list → rhan.richardson@arctechnologyhq.com,
rhanrichardson@gmail.com → Save. Bundle upload from the extension works only from a file
under the AI_Workspaces working directory (temporary `.scratch_play_upload/`, deleted after).
Chrome window at 2560×1140 / DPR 0.75 makes Console screenshots time out; drive by refs/JS.

**Still to do before production:** store listing (paste `store/listing/en-US/*`, upload
icon/feature graphic/4 screenshots), App content forms (privacy URL, ads = no, data safety
per §7, content rating, target audience 18+, government app = no, financial features = none,
health = none, news = no), merchant setup + US$1.99 pricing (Rhan), countries/regions, then
Production → Create release → Add from library 15 (0.10.2) → submit for review.

**Status 2026-11-05 (later) — LISTING + MOST APP CONTENT DONE.** Done from the extension:
Store settings (category Events; contact info@arctechnologyhq.com, +1 242 804 9467,
https://0fomo.app — published); default store listing saved (title, short + full description
from `store/listing/en-US/*`, icon, feature graphic, 4 phone screenshots in order 01-04,
AI asset declaration = "Don't label assets" — the mark is hand-drawn vector work, not
generative AI); App content: Privacy policy URL, Ads = no, Sign in details = not restricted,
Advertising ID = no, Government app = no, Health = none, Target audience = 18 and over,
Data safety (collects Photos + Other user-generated content + Device or other IDs, each
collected-not-shared, not ephemeral, user-optional; purposes App functionality / App
functionality / Fraud prevention; encrypted in transit; no accounts; deletion request link
https://0fomo.app/privacy.html). Console gotchas: listing asset "Add assets" creates its
file input on click (find it after clicking, then file_upload; screenshots land in arrival
order — drag to reorder); Data safety has an onboarding carousel that must be clicked
through before Next works; dialogs stack, so verify saves by reloading.

**Owner-only (Rhan), left undone:** (1) Content ratings → Start questionnaire (starting it
accepts IARC's ToS). Answers: email info@arctechnologyhq.com; category Utility /
Productivity / Communication / Other; no violence, sexual content, profanity, drugs,
gambling, purchases; users CAN share content but it is moderated before publication
(review queue), no location sharing, no personal-info sharing; expected Everyone / PEGI 3.
(2) Financial features → tick "My app doesn't provide any financial features" → Next → Save
(the extension's classifier blocks that checkbox). (3) App-level trader status → confirm the
account trader status applies to this app; no separate ToS URL. (4) Internal tester list
(see above). (5) Merchant setup + US$1.99 price. Then: countries/regions → Production →
Create release → Add from library 15 (0.10.2) → send for review.

**Status 2026-11-12 — PRODUCTION DRAFT STAGED.** Dashboard still 9 of 14; nothing owner-only
moved since 5 Nov. Done from the extension: Production → Countries / regions = Bahamas +
United States (saved; queued in Publishing overview as "Add 2 countries / regions");
Production release 1 saved as a DRAFT with bundle 15 (0.10.2), release name `15 (0.10.2)`,
en-US notes from `store/whatsnew/whatsnew-en-US` (draft URL
`.../tracks/4697545320841507200/releases/1/prepare`). Not sent for review — "Send app for
review" stays locked until the dashboard tasks are complete. App-level trader status: the
"Yes, my trader status applies to this app" option is pre-selected and Save is enabled, but
the declaration is the owner's (the extension's classifier refuses it). No pre-launch report
exists (internal-track uploads do not generate one).

**Owner-only (Rhan), in order:** (1) Trader status → Save; (2) Financial features → tick
"My app doesn't provide any financial features" → Next → Save; (3) Content rating → Start
questionnaire (answers above); (4) Create a merchant account (bank + tax); (5) Set the price
US$1.99. Then Production → release 1 draft → Next → Save → Publishing overview → Send app
for review.

**Status 2026-11-12.** Tester list "First Testers" saved (3 users). App-level trader
status, Financial features (none) and Content rating (Everyone, "Users Interact")
submitted with Rhan clicking the declarations; App content has no open declarations.
Production countries: Bahamas + United States; Production release 1 drafted from
bundle 15 (0.10.2).

**Status 2026-11-30 — SENT FOR REVIEW.** Merchant payments profile created on the
existing organisation profile (statement name ARC TECHNOLOGY); payout bank added by
Rhan under Payments profile -> How you get paid (wire transfer; Google pays in USD).
App pricing US$1.99 saved for all countries. Production release 1 (bundle 15, 0.10.2,
full rollout, Bahamas + United States) and ten other changes submitted; Managed
publishing off.

**Status 2026-12-04 — LIVE.** Console: "Last published on December 3, 2026". Listing:
https://play.google.com/store/apps/details?id=com.arctechnology.zerofomo (US$1.99).
Open after launch: the 15 % service fee enrolment (account group + terms, owner),
confirmation that the payout account accepts USD wires, the contact phone number in
Play Console and D&B (still the old number), `PLAY_SERVICE_ACCOUNT_JSON` for automatic
uploads (§3), Crashlytics.

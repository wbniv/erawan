# Google sign-in for Erawan: own client or built-in client

Investigated 13 November 2026, after Will created an own Google API client by following the steps `erawan drive configure` prints. The walk-through took about two hours, including pauses while the printed steps were corrected, and needed a public home page, a privacy policy and a domain. Will's judgment afterwards: the own-client route "is nowhere near easy enough for normals", and a sign-in built into Erawan "sounds like a terrible idea". This report sets the two against each other, with the smaller options between them.

**Conclusion: do not ship a built-in client. Keep the own client as the only Drive route and spend the effort on making it shorter.** The deciding fact is Google's per-project billing threshold, found during this investigation: every user of a built-in client would draw on one daily allowance, and the bill for going over it would go to whoever owns the client. That is the position rclone is leaving.

This reverses what Claude suggested in the session earlier the same day (a built-in client for Drive as a destination). That suggestion was made before the billing threshold was read and does not survive it; see [Destination-only built-in client](#destination-only-built-in-client).

## What each option means

| Option | Who creates the Google API client | What the user does once |
| --- | --- | --- |
| **Own client** (today) | Each user, in their own Google Cloud project | Seven console steps, then one sign-in |
| **Built-in client** | The Erawan project, shipped inside the program | Clicks "Allow" on one Google screen |
| **Destination-only built-in client** | The Erawan project, for the `drive.file` scope only | "Allow" for a Drive destination; own client for a Drive source |
| **Shared own client** | One person, for a household or team | Receives the client JSON file from that person, then one sign-in |
| **No API at all** | Nobody | Installs Google's own sync program and backs up the synced folder |

## Facts this rests on

Each row was read from the linked page on 13 November 2026 unless marked otherwise.

| Fact | Source | Bearing |
| --- | --- | --- |
| rclone's built-in client will be disabled and then removed, because Google will charge for its requests and rclone is far over the free allowance | [rclone's announcement](https://forum.rclone.org/t/google-drive-and-google-photos-users-action-required/54005/), read 12 November 2026 | A built-in client is the thing that just failed for a much larger project |
| A Google Cloud project may download 1&nbsp;TB per day "before charges apply" | [Drive API usage limits](https://developers.google.com/workspace/drive/api/guides/limits) | The allowance is per project, so per client, not per user |
| A project may use 400,000,000 quota units per day before charges apply, and "you cannot request an increase on this daily threshold limit" | Same page | Same; and there is no way to buy headroom in advance |
| "Full billing details will be shared later in 2026 with at least 90&nbsp;days' notice" | Same page | The price of going over is not yet published |
| `drive` and `drive.readonly` are **restricted** scopes; `drive.file` is **non-sensitive** | [Drive API scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) | A Drive source needs a restricted scope; a destination can use `drive.file` |
| A public app using a restricted scope must pass restricted-scope verification; brand verification comes first and "typically takes 2‑3 business days"; the whole process "can potentially take several weeks" | [Restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification) | The cost of a built-in client for a Drive source |
| An annual third-party security assessment applies to apps that access restricted data "from or through a third-party server" | Same page | Erawan runs only on the user's computer, so this probably does not apply; Google decides, not us |
| "Personal use" is an exception to verification | Same page | Why an own client works unverified |
| "Desktop apps are public clients and cannot keep secrets confidential" | [OAuth for desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app) | A shipped client secret is public by design |
| An unverified app is capped at 100 users over the project's lifetime | Google Cloud console, Audience page of project `erawan-backup`, seen live | Limits the shared own client to a small group |
| An app left in "Testing" loses its grants after a week | [rclone's Drive guide](https://rclone.org/drive/#making-your-own-client-id), read 12 November 2026 | Why the own-client steps include publishing |
| The console refuses to publish until the Branding page has a home page and a privacy policy on an authorized domain | Console, seen live | The hardest own-client step for someone with no website |

## Own client (today)

**For**

- **Each user has their own allowance.** 1&nbsp;TB of download a day and 400,000,000 quota units belong to that user alone. Nobody else's backup can exhaust them.
- **Nobody is in the middle.** The user's Google account trusts a client the user owns. There is no Erawan-run service, account, or key that could be revoked, sold, compromised or billed.
- **Nothing for the project to maintain.** No verification to pass, no annual re-verification, no Google contact to answer, no quota to watch.
- **It cannot be withdrawn.** rclone's users are being moved off a client they did not control. An own client has no such owner.
- **Read-only is enforceable.** The user grants `drive.readonly` to a client that only they hold.
- **It is the route rclone itself now requires**, so its guide and community cover it.

**Against**

- **It is long.** Seven steps across six console pages. Will's run on 13 November 2026 found nine places where the printed steps did not match the console or left something out, all now corrected.
- **It needs a website.** Publishing requires a home page and a privacy policy on a domain the user adds as authorized. A person with no domain is stuck at step 5, or leaves the app in "Testing" and signs in again every 7&nbsp;days.
- **It is frightening.** The console shows "Your app requires verification" and the sign-in shows "Google hasn't verified this app". Both are expected and both read as errors.
- **It asks for a Google Cloud project**, which may show a billing account and an organization. The Drive API's own charges, when published, will be billed to that project if a user exceeds the daily threshold (for example by downloading more than 1&nbsp;TB in a day).
- **A secret to keep.** The user must store the client JSON file, since Google shows the secret once.

## Built-in client

**For**

- **One click.** The user sees a Google consent screen naming Erawan and presses "Allow". No console, no project, no website.
- **No warnings**, once verified.
- **Consistent support.** Every user is on the same client, so sign-in problems look the same.

**Against**

- **One allowance for everyone.** The 1&nbsp;TB daily download allowance and the quota-unit threshold are per project. A single user restoring or content-verifying a large Drive could use the whole day's allowance. Past it, "charges apply", and they apply to the owner of the client: the Erawan project, in practice Will.
- **The price is unknown and the limit cannot be raised.** Google has not published the rate, and says the threshold cannot be increased. An open-ended bill for strangers' usage is the risk.
- **It is the model that just failed.** rclone is withdrawing its built-in client for exactly this reason. Erawan would be adopting it as rclone abandons it.
- **Verification, repeatedly.** A Drive source needs restricted-scope verification: brand review, a demonstration video, a justification for the scope, and re-verification at least every 12&nbsp;months. Google may also require the security assessment if it does not accept that Erawan is local-only.
- **Google can refuse or revoke.** Then every user's Drive backups stop on the same day, and each must build an own client anyway. The own-client route has to exist regardless.
- **The secret is public.** Erawan is open source, so the client ID and secret are readable by anyone. Another program can present itself to a user as "Erawan" on Google's consent screen and receive read access to their Drive. Google accepts this for desktop apps; it is still a reputational risk carried by the name.
- **A standing obligation.** A privacy policy, a support contact and a responsible owner must exist for as long as anyone uses the client. That is an operating commitment, not a feature.
- **It contradicts the privacy statement's spirit.** [Erawan's privacy policy](https://indri.studio/apps/erawan/privacy/) says there is no Erawan service between the user and their storage. A built-in client makes the project a party to every sign-in, even though no data passes through it.

## Destination-only built-in client

A Drive destination needs only `drive.file` (files Erawan itself created), which is non-sensitive and needs basic verification only. That removes the restricted-scope work.

It does not remove the deciding problem. The billing threshold is per project whatever the scope, and Erawan's default content verification reads every uploaded file back, which is download. One client would still carry every user's verification traffic. The public-secret and standing-obligation points apply unchanged.

**Not recommended**, for the same reason as the full built-in client.

## Shared own client

One person creates the client and gives the JSON file to a few others, who run `erawan drive configure --client-file PATH`.

- **For:** the others skip the console entirely; the allowance is shared by people who know each other; nothing new to build (the `--client-file` option exists as of 13 November 2026).
- **Against:** 100 users at most, for the life of the project; everyone sees the unverified-app warning; the person who made the client is the one billed past the threshold; whoever holds the file can sign in as that app.

**Reasonable for a household or a small team.** It is already possible and needs only a paragraph in the user guide.

## No API at all

Google's own sync program keeps a Drive folder on the computer, and Erawan can back up a local folder today with no Google sign-in of its own.

- **For:** the easiest route by far for a non-technical user; no client, no console, no allowance to share.
- **Against:** Google publishes its sync program for Windows and macOS, not Linux; files set to "online only" are placeholders, not content; Google Docs, Sheets and Slides are shortcut files, not documents; the folder binding and duplicate-name handling built for a Drive source do not apply.

**Not investigated beyond this.** None of these points was tested; they are stated from general knowledge and need checking before the route is documented.

## Comparison

| | Own client | Built-in | Destination-only built-in | Shared own client | No API |
| --- | --- | --- | --- | --- | --- |
| Setup for the user | About 2&nbsp;hours on Will's run; not timed with corrected steps | One click | One click (destination only) | One file, one sign-in | Install Google's program |
| Needs a website and domain | Yes, to publish | Project's only | Project's only | Creator's only | No |
| Daily allowance | Per user | Shared by all users | Shared by all users | Shared by the group | None |
| Who is billed past it | The user | The Erawan project | The Erawan project | The creator | Nobody |
| Google verification | None | Restricted scope, yearly | Basic | None | None |
| Can be withdrawn from users | No | Yes | Yes | By the creator | No |
| Work for the project | Keep the steps current | Verification, monitoring, support, budget | The same, less the restricted review | A paragraph of documentation | Testing and documentation |
| Works on Linux | Yes | Yes | Yes | Yes | Unverified |

## Recommendation

1. **Keep the own client as the only Drive sign-in Erawan implements.** Do not ship a client ID with the program, for a source or a destination.
2. **Shorten the own-client route**, because its length is the real complaint:
    - Say at the start what will be needed (a Google account, and a website with a privacy policy, or else a sign-in every 7&nbsp;days), so nobody discovers the website requirement at step 5.
    - Offer the "Testing" route openly as the short path for people with no website, with its weekly sign-in stated, instead of treating publishing as mandatory.
    - Find out whether part of the console work can be scripted. This was not investigated.
3. **Document the shared own client** for households and teams.
4. **Check the no-API route** on Windows and macOS before recommending it to non-technical users.
5. **Tell users about the daily threshold** in the user guide: a Drive source larger than 1&nbsp;TB should be spread over days, or verified by hash, once Google publishes its charges.

## Acted on

Recommendations 1, 2 (first two points), 3 and 5 were applied on 13 November 2026: `erawan drive configure` now opens its steps with what is needed before starting and offers the "Testing" short path, the user guide documents the shared client and the daily allowance, and both Drive plans record the decision. Scripting the console and the no-API route remain open.

## Not established

- **What Google will charge** past the daily threshold. Google says details come later in 2026.
- **Whether uploads count** toward the 1&nbsp;TB figure. The page read describes it as egress.
- **How many quota units a backup uses.** Not measured, so the 400,000,000 figure cannot yet be turned into a number of files.
- **Whether Google would treat Erawan as local-only** and waive the security assessment.
- **Whether a user can publish with a home page on a domain they do not own**, such as a public profile page. Will's run used a domain he controls.
- **Whether the console steps can be scripted.**

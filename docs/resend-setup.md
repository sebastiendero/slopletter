# Slop Letter on Resend and Vercel in 3 minutes

Allow extra time for DNS verification. Keep the 06:00 job in dry-run mode until verification succeeds.

1. **Add the domain.** Create a [free Resend account](https://resend.com/signup) and choose **Domains → Add Domain → slopletter.com**. The [free API allowance](https://resend.com/agents) is 3,000 emails per month, capped at 100 per day. Include confirmation and welcome messages in that budget.

2. **Verify sending in Vercel DNS.** Open [Vercel → Domains](https://vercel.com/domains) → **slopletter.com → DNS Records**. Copy the exact names, values and MX priority shown by Resend. Enter each host relative to `slopletter.com` only once.

   | Purpose | Type | Typical name |
   | --- | --- | --- |
   | DKIM | TXT | `resend._domainkey` |
   | SPF | TXT | `send` |
   | [Return path](https://resend.com/changelog/custom-return-path) | MX | `send` |
   | DMARC | TXT | `_dmarc` |

   Keep existing root MX records. If DMARC already exists, preserve that policy. Otherwise add `v=DMARC1; p=none;` to start monitoring. Click **Verify** in Resend.

3. **Create one audience.** In Resend → **Contacts → Segments**, create **Slop Letter Subscribers**. Copy its ID as `RESEND_AUDIENCE_ID`. Resend [renamed Audiences to Segments](https://resend.com/blog/new-contacts-experience).

4. **Save the same four secrets in both places.** Use **Vercel → Project → Settings → Environment Variables → Production** and **GitHub → Repository → Settings → Secrets and variables → Actions → New repository secret**.

   | Name | Value |
   | --- | --- |
   | `RESEND_API_KEY` | Create a full-access key in Resend → API Keys for contact management and sending. |
   | `RESEND_AUDIENCE_ID` | ID from step 3. |
   | `EMAIL_SIGNING_SECRET` | Run `openssl rand -hex 32` once. Copy that same value to both environments so the site can verify email links. |
   | `EMAIL_WEBHOOK_SECRET` | Copy the endpoint signing secret from step 5. |

5. **Connect bounces and complaints.** In Resend → **Webhooks → Add Webhook**, enter `https://slopletter.com/webhooks/email`. Select `email.bounced` and `email.complained`. Save, copy the signing secret into both settings above, then redeploy Vercel.

Run `python broadcast_resend.py --dry-run` with the secrets available to the job. Check the edition date and recipient count. A `skipped` result means the API key is missing. Use `--send` only for the single daily broadcast. Rerunning it can send duplicates.

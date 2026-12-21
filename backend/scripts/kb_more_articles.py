"""Extra knowledge articles for the Acme Cloud demo tenant (used by seed_kb_more.py).

Numbers match the 30 articles in seed_demo.py: 30-day return window, 14-day trial,
Starter $19 / Business $49 per seat, 20% annual discount, 3 payment retries over 7 days.
Demo content only: the policies below are invented for the demo tenant.
"""

from __future__ import annotations

from typing import TypedDict


class Article(TypedDict):
    title: str
    product: str
    content: str


ARTICLES: list[Article] = [
    # ------------------------------------------------------------------ billing
    {
        "title": "Duplicate or Double Charges",
        "product": "triagedesk",
        "content": """# Duplicate or Double Charges

If you see the same charge twice, it is usually one of two things.

## Pending Authorization vs Real Charge
A card authorization hold can show next to the final charge for 3-5 business days and then drops off on its own. A hold is not a second charge, and no refund is needed.

## A Real Duplicate Charge
A real duplicate is refunded in full. To request it:
1. Send the invoice number or the last 4 digits of the card and the two charge dates
2. We verify both charges against our payment records
3. The extra charge is refunded to the original payment method within 5 business days
4. A confirmation email is sent

## Do Not File a Chargeback First
Please contact support before disputing with your bank. A chargeback freezes the account while the bank investigates, and the refund through support is faster.
""",
    },
    {
        "title": "Failed Payment and Declined Card",
        "product": "triagedesk",
        "content": """# Failed Payment and Declined Card

## Why a Payment Fails
- Insufficient funds or the card has expired
- The bank blocked the charge as unusual, common for international cards
- The billing address does not match the card
- 3-D Secure verification was not completed

## What We Do
We retry a failed payment 3 times over 7 days and email you each time. After the third failure the subscription is paused, not deleted, and your data stays safe.

## How to Fix It
1. Go to Settings > Billing > Payment Methods
2. Add a new card or update the expired one and set it as default
3. Click "Retry payment" on the unpaid invoice

The subscription resumes as soon as the payment goes through. If your bank keeps declining, ask the bank to allow charges from TriageDesk, or pay by ACH or PayPal.
""",
    },
    {
        "title": "Upgrading and Downgrading Your Plan",
        "product": "triagedesk",
        "content": """# Upgrading and Downgrading Your Plan

## Upgrading
Go to Settings > Billing > Change plan. An upgrade takes effect immediately. You pay a prorated amount for the rest of the current billing period, and new features unlock at once.

## Downgrading
A downgrade takes effect at the start of the next billing period. You keep your current features until then and are not refunded for the unused part of the period.

## Before You Downgrade
- Business to Starter: Starter allows up to 10 seats and 1 GB of storage, so remove extra seats first
- SSO, audit logs and custom roles are Business features and are switched off on Starter
- API quota drops from 100,000 to 10,000 requests per month

## Changing the Number of Seats
Add or remove seats in Settings > Billing > Seats. Added seats are prorated. Removed seats stop billing at the next renewal.
""",
    },
    {
        "title": "Annual Billing and Switching from Monthly",
        "product": "triagedesk",
        "content": """# Annual Billing and Switching from Monthly

Annual billing gives a 20% discount compared with paying monthly.

## Switching to Annual
1. Settings > Billing > Billing cycle
2. Choose Annual and confirm
3. We credit the unused part of your current month against the annual invoice

## Annual Invoices
The full year is invoiced upfront. Bank transfer (ACH) is available for annual plans over $1,000, and purchase orders for Enterprise.

## Switching Back to Monthly
You can switch back at the end of the annual term. Annual plans are not refunded for unused months, except where the 30-day refund window below applies.

## 30-Day Window on a New Annual Plan
If you cancel within 30 days of your first annual payment, contact support for a full refund.
""",
    },
    {
        "title": "Taxes, VAT and GST",
        "product": "triagedesk",
        "content": """# Taxes, VAT and GST

## How Tax Is Applied
Tax is added at checkout based on your billing country. It appears as a separate line on every invoice.

## Tax-Exempt and VAT-Registered Businesses
Add your VAT, GST or tax ID in Settings > Billing > Tax information. If the ID validates and the rules allow it, tax is removed from future invoices (reverse charge).

## Tax on Past Invoices
We can re-issue a past invoice with a tax ID, up to 12 months back. Email billing@triagedesk.com with the invoice number and the tax ID. Taxes already paid are refunded as a credit once the invoice is re-issued.

## Currency
Prices are shown in USD. Your bank may convert at its own rate and add a foreign transaction fee that we do not control.
""",
    },
    {
        "title": "Disputing or Correcting an Invoice",
        "product": "triagedesk",
        "content": """# Disputing or Correcting an Invoice

## Common Corrections
- Wrong company name or address: edit it in Settings > Billing > Billing details, then ask support to re-issue the invoice
- Missing purchase order number: send it to billing@triagedesk.com and we add it
- Unexpected line item: check Analytics > API Usage first, because overage charges appear as their own line

## Raising a Dispute
Reply to the invoice email within 30 days, or open a ticket with the invoice number and what looks wrong. We review within 3 business days and either correct the invoice or explain the charge.

## While a Dispute Is Open
We do not suspend the subscription for the disputed amount while it is under review.
""",
    },
    {
        "title": "Changing the Billing Contact and Billing Email",
        "product": "triagedesk",
        "content": """# Changing the Billing Contact and Billing Email

Invoices and payment notices go to the billing email, which can differ from the account owner's login email.

## How to Change It
1. Settings > Billing > Billing details
2. Edit the billing email
3. Confirm using the link sent to the new address

You can add up to 5 extra recipients who receive a copy of every invoice.

## If You Lost Access to the Old Billing Email
Ask an account owner to change it. If nobody with access is left, contact support and we will verify the company before changing it.
""",
    },
    {
        "title": "Pausing a Subscription",
        "product": "triagedesk",
        "content": """# Pausing a Subscription

Business plans can be paused for 1 to 3 months from Settings > Billing > Pause subscription.

## During a Pause
- No charges are made
- Data is kept and the workspace is read-only
- Integrations and API access are switched off

## Resuming
The subscription resumes automatically on the date you chose, or earlier if you click Resume. Billing restarts on the resume date.

## Not Available For
Starter plans cannot be paused. You can cancel and reactivate within 90 days instead, see Subscription Cancellation.
""",
    },
    # ------------------------------------------------------------------ account
    {
        "title": "Locked Out of Your Account",
        "product": "triagedesk",
        "content": """# Locked Out of Your Account

## Too Many Failed Logins
After 5 wrong passwords the account is locked for 15 minutes. Wait, then try again or reset your password.

## Forgot the Password
Use "Forgot password" on the login page. The reset link is valid for 1 hour and works once.

## Lost the 2FA Device
Use one of your saved backup codes. If you have none, contact support. We verify your identity before turning 2FA off, which can take up to 2 business days.

## SSO Accounts
If your company uses SSO, the password reset does not apply. Sign in through your company identity provider, or ask your admin.

## Still Stuck
Send us the email on the account and the time of your last successful login. Never send your password.
""",
    },
    {
        "title": "Changing Your Email Address",
        "product": "triagedesk",
        "content": """# Changing Your Email Address

1. Go to Settings > Profile
2. Enter the new email address
3. Click the confirmation link we send to the new address within 24 hours
4. We also send a notice to the old address so you can stop an unauthorized change

## Notes
- The change is not applied until the new address is confirmed
- An email that already belongs to another account cannot be used
- SSO users change their email in the company identity provider, not here
- API keys and integrations keep working after the change
""",
    },
    {
        "title": "Inviting Users and Setting Roles",
        "product": "triagedesk",
        "content": """# Inviting Users and Setting Roles

## Inviting
Settings > Team > Invite. Enter the email and pick a role. The invitation link expires in 7 days and can be re-sent.

## Roles
- Owner: full control, billing and security settings
- Admin: manages people and settings, not billing
- Agent: works with tickets and the knowledge base
- Viewer: read-only access

Business plans can create custom roles under Settings > Roles.

## Removing a User
Settings > Team > Remove. Their tickets stay in the workspace and can be reassigned. A removed user frees a seat at the next renewal.

## Transferring Ownership
An owner can make another member the owner from Settings > Team. There must always be at least one owner.
""",
    },
    {
        "title": "Troubleshooting SSO Login Problems",
        "product": "triagedesk",
        "content": """# Troubleshooting SSO Login Problems

SSO (SAML or OIDC) is available on Business and Enterprise plans.

## Common Errors
| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| "Invalid assertion" | Clock skew between your IdP and us | Sync the IdP server clock, tolerance is 5 minutes |
| "User not found" | Email in the assertion differs from the account email | Match the NameID to the account email |
| Redirect loop | Wrong ACS URL or entity ID in the IdP | Copy both again from Settings > Security > SSO |
| "Certificate expired" | IdP signing certificate rotated | Upload the new certificate in SSO settings |

## Emergency Access
An owner can sign in with email and password while SSO is being fixed, if "Allow owner password login" is enabled in SSO settings. Keep it on.
""",
    },
    {
        "title": "Data Retention and Backups",
        "product": "triagedesk",
        "content": """# Data Retention and Backups

## How Long Data Is Kept
- Active workspaces: data is kept for as long as the subscription is active
- After cancellation: 90 days, then it may be permanently deleted
- Deleted tickets: recoverable for 30 days from the trash
- Audit logs: 13 months

## Backups
Databases are backed up continuously with point-in-time recovery for 7 days. Backups are encrypted and kept in a separate region.

## Restoring Data
We can restore a deleted workspace or ticket within the recovery window. Open a ticket with the workspace name and the time the data was last seen.
""",
    },
    {
        "title": "Privacy, GDPR and Data Processing Agreement",
        "product": "triagedesk",
        "content": """# Privacy, GDPR and Data Processing Agreement

## Your Rights
You can ask for access to your data, correction, export, or deletion. Requests are answered within 30 days. Account deletion has its own process, see Account Deletion.

## Data Processing Agreement (DPA)
A DPA with standard contractual clauses is available to every customer. Request it by email, or an owner can accept it in Settings > Security > Legal.

## Where Data Lives
Data is stored in the region chosen at sign-up (US or EU). Enterprise customers can pin the region contractually.

## Sub-processors
The list of sub-processors is on our trust page. We email owners 30 days before adding a new one.
""",
    },
    # ---------------------------------------------------------------- technical
    {
        "title": "401 Unauthorized and Invalid API Key",
        "product": "triagedesk",
        "content": """# 401 Unauthorized and Invalid API Key

A 401 means the request was not authenticated.

## Checklist
1. Send the key as `Authorization: Bearer <key>`. A key in a query string is rejected
2. Copy the key again. A trailing space or newline is the most common cause
3. Check it has not been revoked in Settings > API keys
4. Use the right key type: a read-only key returns 403, not 401, on write calls
5. Confirm you call the right environment: test keys start with `tk_test_` and live keys with `tk_live_`

## Rotating a Key
Create a new key, deploy it, then revoke the old one. Both work in parallel until you revoke.

## Still 401
Send us the `X-Request-ID` from the response. Never send the key itself.
""",
    },
    {
        "title": "429 Too Many Requests and Retry Strategy",
        "product": "triagedesk",
        "content": """# 429 Too Many Requests and Retry Strategy

A 429 response means you exceeded your plan's per-minute limit (Starter 60, Business 200, Enterprise 1,000).

## Retry Correctly
1. Read the `X-RateLimit-Reset` header
2. Wait until that time, then retry
3. Use exponential backoff with jitter: 1 s, 2 s, 4 s, 8 s, plus a random 0-500 ms
4. Stop after 5 attempts and surface the error

## Reduce Calls
- Batch writes with the bulk endpoints
- Cache read-only lookups for a few minutes
- Use webhooks instead of polling

## Need a Higher Limit
Upgrade the plan, or ask sales for a custom limit on Enterprise.
""",
    },
    {
        "title": "500 and 503 Server Errors",
        "product": "triagedesk",
        "content": """# 500 and 503 Server Errors

## 503 Service Unavailable
Usually temporary, during a deployment or an incident. Check the status page first. Retry with backoff. A 503 does not count against your rate limit.

## 500 Internal Server Error
Our bug. Please report it with:
- The `X-Request-ID` header from the response
- The endpoint and the time (with time zone)
- The request body with any secrets removed

We reply within 1 business day on Business plans and 4 hours on Enterprise.

## Safe Retries
GET requests are safe to retry. For POST, send an `Idempotency-Key` header so a retry cannot create a duplicate ticket.
""",
    },
    {
        "title": "Webhook Retries and Signature Verification",
        "product": "triagedesk",
        "content": """# Webhook Retries and Signature Verification

## Delivery
We send an HTTPS POST for each event. Your endpoint must answer with a 2xx within 10 seconds.

## Retries
A failed delivery is retried 6 times over about 24 hours with growing delays. After that the event is marked failed, and you can replay it from Settings > Webhooks > Deliveries.

## Verify the Signature
Each request has an `X-TriageDesk-Signature` header, an HMAC-SHA256 of the raw body using your signing secret. Compute it on the raw bytes, not on re-serialized JSON, and compare in constant time. Reject requests older than 5 minutes.

## Order and Duplicates
Events can arrive out of order or more than once. Use the event `id` to de-duplicate.
""",
    },
    {
        "title": "Slack and Email Integrations",
        "product": "triagedesk",
        "content": """# Slack and Email Integrations

## Slack
Settings > Integrations > Slack > Connect. Choose a channel for new-ticket and escalation alerts. A user can reply to a ticket from Slack with the `/triagedesk reply` command.

## Email
Forward your support address to the inbound address shown in Settings > Channels. Each email becomes a ticket, and replies thread by the reference in the subject line.

## If Nothing Arrives
- Check the forwarding rule is active and not in spam
- Make sure the sender is not on the blocked list
- Emails over 25 MB or with executable attachments are rejected
""",
    },
    {
        "title": "Service Status, Uptime and SLA",
        "product": "triagedesk",
        "content": """# Service Status, Uptime and SLA

## Status Page
Live status and past incidents are on the status page. Subscribe by email or RSS to be told about incidents.

## Uptime Targets
- Starter and Business: 99.9% monthly
- Enterprise: 99.95% monthly with a contractual SLA

## Service Credits
If monthly uptime falls below the target on an Enterprise contract, you can claim a credit within 30 days. Starter and Business plans do not include credits.

## Support Response Times
- Starter: email, within 2 business days
- Business: email and chat, within 1 business day
- Enterprise: 24/7 phone, first response within 1 hour for urgent issues
""",
    },
    {
        "title": "Security and Compliance Overview",
        "product": "triagedesk",
        "content": """# Security and Compliance Overview

## Encryption
Data is encrypted in transit with TLS 1.2 or higher and at rest with AES-256.

## Access
Staff access to customer data is limited, logged, and reviewed. Business and Enterprise plans have audit logs for your own admin actions.

## Certifications
We hold SOC 2 Type II and ISO 27001. Reports are available under NDA from sales.

## Reporting a Vulnerability
Email security@triagedesk.com. We acknowledge within 2 business days and do not take action against good-faith reports.

## Customer Controls
Enforce 2FA for all users, restrict sign-in by IP range (Enterprise), set session length, and require SSO.
""",
    },
    {
        "title": "CSV Import and Bulk Ticket Upload",
        "product": "triagedesk",
        "content": """# CSV Import and Bulk Ticket Upload

## Import Steps
1. Settings > Data > Import
2. Upload a UTF-8 CSV, up to 50 MB or 100,000 rows
3. Map the columns: subject and body are required, status, priority, requester email and created date are optional
4. Review the preview and start the import

## Common Errors
- "Invalid date": use ISO format, for example 2026-01-31T09:30:00Z
- "Unknown requester": a new requester is created from the email, so check the column mapping
- Garbled characters: re-save the file as UTF-8

## After Import
Imported tickets are marked with the source "import" and do not trigger customer notifications.
""",
    },
    # ----------------------------------------------------------------- shipping
    {
        "title": "Changing or Cancelling an Order",
        "product": "triagedesk",
        "content": """# Changing or Cancelling an Order

## Cancelling
An order can be cancelled for a full refund until it ships. Go to Orders > Select order > Cancel. After the shipping label is created, use the return process once it is delivered, see Returns and Exchanges.

## Changing the Address
An address can be changed within 1 hour of ordering from Orders > Edit address. After that, contact support. We try to redirect with the carrier but cannot guarantee it.

## Adding or Removing Items
Items cannot be edited on an existing order. Cancel the order and place a new one.

## Refund Timing
A cancelled order is refunded to the original payment method within 5 business days.
""",
    },
    {
        "title": "Delayed or Stuck Shipment",
        "product": "triagedesk",
        "content": """# Delayed or Stuck Shipment

## Check First
Tracking sometimes does not update for 2-3 days at a hub. If the status says "in transit", wait before contacting us.

## When to Contact Us
- No tracking update for 5 business days
- The expected delivery date passed by more than 3 business days
- Tracking says delivered but you did not receive it

## What We Do
We open a trace with the carrier, which takes up to 5 business days. If the package is not found we ship a replacement or refund in full, your choice.

## Delivered but Missing
Check with neighbours and the building reception, and check the delivery photo in your tracking page. Report it within 14 days of the delivery date.
""",
    },
    {
        "title": "Customs, Duties and International Orders",
        "product": "triagedesk",
        "content": """# Customs, Duties and International Orders

## Who Pays
International orders ship duty unpaid. Import duties, VAT and customs fees are charged by the carrier or customs office on delivery, and they are not part of our price.

## Customs Delays
Customs clearance can add 3-7 business days. We cannot speed this up, but we can provide the commercial invoice.

## Refused Packages
If you refuse a package because of duties, it is returned to us. We refund the item price minus the original and return shipping cost.

## Restricted Items
Some items cannot be shipped to every country. This is shown at checkout.
""",
    },
    {
        "title": "Damaged on Arrival and Warranty Claims",
        "product": "triagedesk",
        "content": """# Damaged on Arrival and Warranty Claims

## Damaged on Arrival
Report it within 7 days of delivery with photos of the box and the item. We then ship a replacement at no cost, or refund in full. You do not need to return a low-value item.

## Warranty
Products have a 12-month limited warranty against manufacturing defects. It does not cover accidental damage, water damage or wear and tear.

## How to Claim
1. Open a ticket with the order number
2. Describe the fault and attach photos or a short video
3. We approve the claim within 2 business days and send a prepaid return label if the item must come back

## Remedies
Replacement, repair or refund, at our choice, unless local law gives you more.
""",
    },
    {
        "title": "Return Label and Refund Timing",
        "product": "triagedesk",
        "content": """# Return Label and Refund Timing

## Return Label
Request a return in Orders > Select order > Request return. The prepaid label is emailed within 1 hour. If it does not arrive, check spam, then ask support to re-send.

## Refund Timing
1. Carrier scans the package at our warehouse
2. We inspect it, usually within 2 business days
3. Refund is issued within 5 business days of receipt
4. Your bank may take 3-10 more days to show it

## Partial Refunds
Items returned used, missing parts or without packaging may get a partial refund. We email you before refunding.

## Return Shipping Cost
Free for defective or wrong items. For change-of-mind returns, a $6.99 label fee is deducted from the refund.
""",
    },
    # -------------------------------------------------------------------- sales
    {
        "title": "Booking a Demo",
        "product": "triagedesk",
        "content": """# Booking a Demo

## How to Book
Use "Book a demo" on the website or email sales@triagedesk.com. We confirm within 1 business day.

## What the Demo Covers
A 30-minute walkthrough tailored to your team: routing, the knowledge base, AI drafts and analytics. Bring one real example of a ticket you struggle with.

## Who Should Join
Someone who runs support, and an admin or IT contact if you want to discuss SSO and security.

## After the Demo
You get a summary, a recommended plan, and a free 14-day trial if you do not have one yet.
""",
    },
    {
        "title": "Volume, Nonprofit and Education Discounts",
        "product": "triagedesk",
        "content": """# Volume, Nonprofit and Education Discounts

## Annual Discount
20% off on any plan billed annually.

## Volume Pricing
Above 100 seats the Enterprise plan applies, with tiered per-seat pricing. Ask sales for a quote.

## Nonprofit and Education
Verified nonprofits and educational institutions receive 30% off Business plans. Send proof of status, such as a registration number or an institutional email domain, to sales@triagedesk.com.

## Startups
Companies under 2 years old and under $2M in funding can ask for the startup program, 50% off for the first year.

## Stacking
Discounts do not stack. The largest one applies.
""",
    },
    {
        "title": "Onboarding and Implementation Support",
        "product": "triagedesk",
        "content": """# Onboarding and Implementation Support

## Self-serve (Starter and Business)
A setup checklist guides you through teams, channels, and the knowledge base. A typical team is live in a day.

## Guided Onboarding (Business)
One 60-minute kickoff call, plus a review of your routing rules after 2 weeks.

## Enterprise Implementation
A dedicated customer success manager, a migration plan, SSO set-up, and training sessions. Typical timeline is 2-4 weeks.

## Migrating From Another Tool
We import tickets from CSV and from popular help desks. See Migration from Competitors.
""",
    },
    {
        "title": "Security Questionnaires and Procurement",
        "product": "triagedesk",
        "content": """# Security Questionnaires and Procurement

## Documents Available
SOC 2 Type II report and ISO 27001 certificate (under NDA), the DPA, the sub-processor list, a penetration test summary, and a completed standard security questionnaire (SIG Lite and CAIQ).

## How to Request
Email sales@triagedesk.com with your company name and the documents you need. NDA documents are sent within 2 business days.

## Custom Questionnaires
We answer custom questionnaires for Enterprise opportunities, usually within 10 business days.

## Purchase Orders and Vendor Onboarding
Purchase orders are accepted for Enterprise plans. We supply W-9 and bank details through the procurement portal on request.
""",
    },
]

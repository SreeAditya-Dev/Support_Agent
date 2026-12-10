#!/usr/bin/env python
"""Generate additional synthetic tickets for the golden dataset."""

from __future__ import annotations

import json
import random
from pathlib import Path

# Templates for generating more tickets
BILLING_TEMPLATES = [
    ("Invoice {num} shows incorrect amount", "Invoice {num} shows ${amount} but my plan is ${correct_amount}. Please correct this.", "billing_issue"),
    ("Charge for {feature} I didn't use", "I was charged for {feature} but I never used it this month. Can you remove this charge?", "billing_issue"),
    ("Payment method update needed", "My credit card expired. I updated it but the old one was still charged. Please refund and recharge new card.", "billing_issue"),
    ("Annual vs monthly billing confusion", "I thought I was on annual billing but got charged monthly. Can you switch me and refund the difference?", "billing_issue"),
    ("Prorated charge question", "I upgraded mid-month but the prorated charge seems wrong. Can you explain the calculation?", "billing_issue"),
    ("Refund status inquiry", "I requested a refund {days} days ago. What's the status? Reference: REF-{ref}", "billing_issue"),
    ("Invoice missing from portal", "Invoice INV-{num} from {month} is missing from my billing portal. Can you resend?", "billing_issue"),
    ("Tax exemption certificate", "We are tax exempt. I uploaded our certificate but tax is still being charged. Please fix.", "billing_issue"),
    ("Credit balance not applying", "I have a ${credit} credit balance but it's not applying to new invoices. Why?", "billing_issue"),
    ("Duplicate subscription charge", "I see two active subscriptions for the same plan. Please cancel one and refund.", "billing_issue"),
]

ACCOUNT_TEMPLATES = [
    ("Password reset not working", "Reset emails not arriving. Tried {count} times. Email is {email}.", "account_access"),
    ("2FA backup codes lost", "Lost my 2FA device and backup codes. How do I recover access?", "account_access"),
    ("Account locked incorrectly", "Account locked after {count} failed attempts but I used correct password. Please unlock.", "account_access"),
    ("Email change verification failed", "Changed email but verification link gives 404. Old: {old}, New: {new}", "account_access"),
    ("SSO login not working", "SSO redirects to wrong domain after our company rebrand. Metadata updated on our end.", "account_access"),
    ("Profile data not saving", "Changes to my profile (name, phone, timezone) don't save. Click save, page reloads, old data.", "account_access"),
    ("Delete account request", "Please delete my account and all data per GDPR. Email: {email}", "account_access"),
    ("Merge duplicate accounts", "Created two accounts by mistake. Primary: {primary}, Secondary: {secondary}. Merge please.", "account_access"),
    ("Role/permission issue", "I'm an admin but can't access admin panel. Shows 'insufficient permissions'.", "account_access"),
    ("Session keeps expiring", "Logged out every {minutes} minutes even with 'remember me'. Very disruptive.", "account_access"),
]

TECHNICAL_TEMPLATES = [
    ("API rate limit too low", "Rate limit of {limit}/min is too low for our use case. Can it be increased?", "bug"),
    ("SDK version conflict", "Your Python SDK v{version} conflicts with {dependency} v{dep_version}. Dependency resolution fails.", "bug"),
    ("Webhook signature verification failing", "Webhook signatures started failing {days} ago. No code changes on our end.", "bug"),
    ("Database connection timeout", "Getting connection timeouts to your managed DB. Our app logs show 'connection pool exhausted'.", "bug"),
    ("GraphQL query complexity error", "Valid query rejected with 'complexity exceeds limit'. Worked last week.", "bug"),
    ("File upload fails at {size}MB", "Uploads over {size}MB fail with 500. Smaller files work fine.", "bug"),
    ("Search returning stale data", "Search API returns data from {hours} hours ago. Cache not invalidating properly.", "bug"),
    ("Real-time updates not working", "WebSocket connection drops after {minutes} minutes. No reconnection logic.", "bug"),
    ("Export CSV encoding issue", "CSV export has garbled characters for non-ASCII text. UTF-8 not respected.", "bug"),
    ("Mobile push notifications delayed", "Push notifications arrive {minutes} minutes late. Critical for our workflow.", "bug"),
]

SHIPPING_TEMPLATES = [
    ("Package damaged in transit", "Received order #{order} with crushed box and damaged items. Photos attached.", "complaint"),
    ("Delivery attempted but no one home", "Carrier left 'attempted delivery' notice but we were home. No knock/ring.", "complaint"),
    ("Wrong carrier assigned", "Order #{order} shipped via {carrier} but we requested {preferred}. Can you intercept?", "how_to"),
    ("International shipping cost", "Shipping to {country} shows ${cost}. Seems high. Any cheaper options?", "how_to"),
    ("Bulk order split shipment", "Order #{order} for {qty} items split into {splits} shipments. Want single shipment.", "how_to"),
    ("Return pickup not scheduled", "Requested return pickup {days} days ago. No carrier came. Order #{order}.", "complaint"),
    ("Customs fees not disclosed", "Charged ${fees} customs fees on delivery. Not shown at checkout. Order #{order}.", "complaint"),
    ("Shipping address validation error", "Valid address rejected as 'undeliverable'. It's a standard residential address.", "bug"),
    ("Gift wrapping not included", "Paid for gift wrapping but items arrived unwrapped. Order #{order}.", "complaint"),
    ("Subscription box late", "Monthly box usually arrives 1st-3rd. Today is {day} and no tracking update.", "complaint"),
]

SALES_TEMPLATES = [
    ("Non-profit discount inquiry", "We're a 501(c)(3) non-profit. Do you offer discounts for {seats} seats?", "feature_request"),
    ("Educational license request", "University department needs {seats} licenses for research. Academic pricing?", "feature_request"),
    ("Contract renewal negotiation", "Renewal quote is {percent}% higher. Can we lock in current rate for {years} years?", "feature_request"),
    ("Feature comparison with competitor", "Comparing you with {competitor}. What's your advantage for {use_case}?", "feature_request"),
    ("Pilot program request", "Want to run 3-month pilot with {seats} users before committing. Possible?", "feature_request"),
    ("Custom integration quote", "Need custom integration with {system}. What's the cost and timeline?", "feature_request"),
    ("Volume discount threshold", "At what seat count does volume pricing kick in? We're at {seats} now.", "feature_request"),
    ("White-label / OEM inquiry", "Want to resell your platform under our brand. OEM terms available?", "feature_request"),
    ("Migration assistance", "Moving from {competitor}. Do you offer migration support for {data_type}?", "feature_request"),
    ("ROI calculator request", "Need ROI numbers for board presentation. Can you provide calculator for {seats} seats?", "feature_request"),
]

LANGUAGES = ["en", "hi", "es"]
LANG_WEIGHTS = [0.7, 0.15, 0.15]

def generate_ticket(template, tid, language="en"):
    """Generate a ticket from a template with random values."""
    subject_template, body_template, intent = template
    
    # Random values
    replacements = {
        "num": random.randint(1000, 9999),
        "amount": random.randint(50, 500),
        "correct_amount": random.randint(20, 100),
        "feature": random.choice(["premium support", "advanced analytics", "API access", "extra storage", "priority queue"]),
        "days": random.randint(1, 30),
        "ref": random.randint(10000, 99999),
        "month": random.choice(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]),
        "credit": random.randint(10, 200),
        "count": random.randint(3, 10),
        "email": f"user{random.randint(100,999)}@example.com",
        "old": f"old{random.randint(100,999)}@example.com",
        "new": f"new{random.randint(100,999)}@example.com",
        "primary": f"primary{random.randint(100,999)}@example.com",
        "secondary": f"secondary{random.randint(100,999)}@example.com",
        "minutes": random.randint(5, 60),
        "limit": random.choice([60, 100, 200, 500, 1000]),
        "version": random.choice(["2.1", "2.2", "2.3", "3.0", "3.1"]),
        "dependency": random.choice(["requests", "httpx", "aiohttp", "pydantic", "numpy"]),
        "dep_version": random.choice(["1.0", "2.0", "2.1", "3.0"]),
        "size": random.choice([10, 25, 50, 100]),
        "hours": random.randint(1, 48),
        "order": random.randint(10000, 99999),
        "carrier": random.choice(["FedEx", "UPS", "DHL", "USPS"]),
        "preferred": random.choice(["FedEx", "UPS", "DHL", "USPS"]),
        "country": random.choice(["Canada", "UK", "Germany", "Australia", "Japan", "Brazil"]),
        "cost": random.randint(50, 300),
        "qty": random.randint(10, 100),
        "splits": random.randint(2, 5),
        "fees": random.randint(20, 150),
        "day": random.randint(5, 28),
        "seats": random.randint(5, 500),
        "percent": random.randint(10, 50),
        "years": random.randint(1, 3),
        "competitor": random.choice(["Zendesk", "Intercom", "Freshdesk", "Help Scout", "Salesforce Service Cloud"]),
        "use_case": random.choice(["high-volume support", "multi-language", "complex workflows", "enterprise compliance"]),
        "system": random.choice(["Salesforce", "HubSpot", "Jira", "Slack", "Teams", "Workday"]),
        "data_type": random.choice(["tickets", "customers", "knowledge base", "analytics"]),
    }
    
    subject = subject_template.format(**replacements)
    body = body_template.format(**replacements)
    
    # Translate for non-English
    if language == "hi":
        subject = translate_to_hinglish(subject)
        body = translate_to_hinglish(body)
    elif language == "es":
        subject = translate_to_spanish(subject)
        body = translate_to_spanish(body)
    
    return {
        "id": f"t-{tid:03d}",
        "subject": subject,
        "body": body,
        "language": language,
        "gold_team": get_team_for_intent(intent),
        "gold_intent": intent,
        "gold_severity": random.randint(1, 3),
        "resolvable": True,
        "gold_chunks": [f"kb-{get_team_for_intent(intent)}-{intent}#{random.randint(1,5)}"],
        "reference_answer": f"[Generated answer for {intent} in {language}]",
        "must_not_say": []
    }

def get_team_for_intent(intent):
    mapping = {
        "billing_issue": "billing",
        "account_access": "account",
        "bug": "technical",
        "how_to": "shipping_ops",
        "feature_request": "sales",
        "complaint": "shipping_ops",
    }
    return mapping.get(intent, "other")

def translate_to_hinglish(text):
    """Simple Hinglish translation for common phrases."""
    replacements = {
        "Invoice": "इनवॉइस",
        "charge": "चार्ज",
        "refund": "रिफंड",
        "payment": "पेमेंट",
        "account": "अकाउंट",
        "password": "पासवर्ड",
        "login": "लॉगिन",
        "reset": "रीसेट",
        "email": "ईमेल",
        "please": "प्लीज़",
        "help": "मदद",
        "order": "ऑर्डर",
        "delivery": "डिलीवरी",
        "tracking": "ट्रैकिंग",
        "shipping": "शिपिंग",
        "return": "रिटर्न",
        "cancel": "कैंसल",
        "subscription": "सब्सक्रिप्शन",
        "invoice": "इनवॉइस",
        "billing": "बिलिंग",
        "technical": "टेक्निकल",
        "support": "सपोर्ट",
        "issue": "इश्यू",
        "problem": "प्रॉब्लम",
        "error": "एरर",
        "bug": "बग",
        "fix": "फिक्स",
        "update": "अपडेट",
        "change": "चेंज",
        "new": "नया",
        "old": "पुराना",
        "wrong": "गलत",
        "correct": "सही",
        "need": "चाहिए",
        "want": "चाहते हैं",
        "can": "कर सकते हैं",
        "will": "होगा",
        "is": "है",
        "not": "नहीं",
        "working": "काम कर रहा",
        "failed": "फेल",
        "success": "सक्सेस",
    }
    for eng, hin in replacements.items():
        text = text.replace(eng, hin)
        text = text.replace(eng.capitalize(), hin.capitalize())
        text = text.replace(eng.upper(), hin.upper())
    return text

def translate_to_spanish(text):
    """Simple Spanish translation for common phrases."""
    replacements = {
        "Invoice": "Factura",
        "charge": "cargo",
        "refund": "reembolso",
        "payment": "pago",
        "account": "cuenta",
        "password": "contraseña",
        "login": "inicio de sesión",
        "reset": "restablecer",
        "email": "correo",
        "please": "por favor",
        "help": "ayuda",
        "order": "pedido",
        "delivery": "entrega",
        "tracking": "rastreo",
        "shipping": "envío",
        "return": "devolución",
        "cancel": "cancelar",
        "subscription": "suscripción",
        "invoice": "factura",
        "billing": "facturación",
        "technical": "técnico",
        "support": "soporte",
        "issue": "problema",
        "problem": "problema",
        "error": "error",
        "bug": "error",
        "fix": "arreglar",
        "update": "actualizar",
        "change": "cambiar",
        "new": "nuevo",
        "old": "viejo",
        "wrong": "incorrecto",
        "correct": "correcto",
        "need": "necesito",
        "want": "quiero",
        "can": "puedo",
        "will": "será",
        "is": "está",
        "not": "no",
        "working": "funcionando",
        "failed": "falló",
        "success": "éxito",
    }
    for eng, spa in replacements.items():
        text = text.replace(eng, spa)
        text = text.replace(eng.capitalize(), spa.capitalize())
        text = text.replace(eng.upper(), spa.upper())
    return text

def main():
    # Load existing tickets
    existing_path = Path(__file__).parent.parent / "evals" / "datasets" / "golden.jsonl"
    existing = []
    if existing_path.exists():
        with open(existing_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    existing.append(json.loads(line))
    
    print(f"Loaded {len(existing)} existing tickets")
    
    # Generate more tickets to reach ~300
    all_templates = (
        [("billing", t) for t in BILLING_TEMPLATES] +
        [("account", t) for t in ACCOUNT_TEMPLATES] +
        [("technical", t) for t in TECHNICAL_TEMPLATES] +
        [("shipping_ops", t) for t in SHIPPING_TEMPLATES] +
        [("sales", t) for t in SALES_TEMPLATES]
    )
    
    target_total = 300
    needed = target_total - len(existing)
    
    new_tickets = []
    tid = len(existing) + 1
    
    for i in range(needed):
        team, template = random.choice(all_templates)
        language = random.choices(LANGUAGES, weights=LANG_WEIGHTS)[0]
        ticket = generate_ticket(template, tid, language)
        new_tickets.append(ticket)
        tid += 1
    
    # Combine and save
    all_tickets = existing + new_tickets
    
    with open(existing_path, "w", encoding="utf-8") as f:
        for ticket in all_tickets:
            f.write(json.dumps(ticket, ensure_ascii=False) + "\n")
    
    print(f"Generated {len(new_tickets)} new tickets")
    print(f"Total: {len(all_tickets)} tickets")
    
    # Print distribution
    teams = {}
    intents = {}
    langs = {}
    for t in all_tickets:
        teams[t["gold_team"]] = teams.get(t["gold_team"], 0) + 1
        intents[t["gold_intent"]] = intents.get(t["gold_intent"], 0) + 1
        langs[t["language"]] = langs.get(t["language"], 0) + 1
    
    print("\nTeam distribution:")
    for k, v in sorted(teams.items()):
        print(f"  {k}: {v}")
    
    print("\nIntent distribution:")
    for k, v in sorted(intents.items()):
        print(f"  {k}: {v}")
    
    print("\nLanguage distribution:")
    for k, v in sorted(langs.items()):
        print(f"  {k}: {v}")

if __name__ == "__main__":
    main()
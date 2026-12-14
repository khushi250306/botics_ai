"""AI helpers. Optional: the app still works if AI_PROVIDER is not set.
Set AI_PROVIDER=anthropic (needs ANTHROPIC_API_KEY) or AI_PROVIDER=ollama."""
import os, json, re
import pandas as pd

PROVIDER = os.getenv("AI_PROVIDER", "none").lower()
MODEL = os.getenv("AI_MODEL", "")


def ai_available():
    return PROVIDER in ("anthropic", "ollama")


def _ask(prompt):
    if PROVIDER == "anthropic":
        import anthropic
        client = anthropic.Anthropic()
        r = client.messages.create(model=MODEL or "claude-sonnet-5-5", max_tokens=1200,
                                   messages=[{"role": "user", "content": prompt}])
        return r.content[0].text
    if PROVIDER == "ollama":
        import requests
        r = requests.post("http://localhost:11434/api/chat", timeout=180, json={
            "model": MODEL or "qwen2.5:7b", "stream": False,
            "messages": [{"role": "user", "content": prompt}]})
        return r.json()["message"]["content"]
    return None


def draft_rfq(shortage_df):
    short = shortage_df[shortage_df["shortage"] > 0]
    lines = "\n".join(f"- {r.component_name}: {int(r.shortage)} Nos." for r in short.itertuples())
    template = f"""Dear Sir/Madam,

Greetings from Botics Edutech Private Limited.

Please provide your best quotation for the following components:
{lines}

Kindly include: unit price and GST, available stock, minimum order quantity,
delivery lead time, shipping charges, payment terms, quotation validity and
the manufacturer part number.

Regards,
Purchase Department
Botics Edutech Private Limited"""
    if not ai_available():
        return template
    out = _ask("Write a polite, concise supplier enquiry email (RFQ) for Botics Edutech "
               "Private Limited, India. Use exactly these quantities, do not change them:\n"
               f"{lines}\nAsk for price+GST, stock, MOQ, lead time, shipping, payment terms, "
               "validity and part number. Sign as Purchase Department.")
    return out or template


def extract_quotes(text, quantity):
    """Turn pasted supplier emails into a quotes table. Returns None if no AI."""
    if not ai_available():
        return None
    out = _ask("Extract supplier quotations from the text below. Reply with ONLY a JSON list, "
               "no other text. Each item keys: supplier, unit_price (number), shipping (number, "
               "0 if free), delivery_days (number), payment_terms (string), quality_pct "
               "(number, 90 if not stated). Never invent values.\n\nTEXT:\n" + text)
    m = re.search(r"\[.*\]", out or "", re.S)
    if not m:
        return None
    df = pd.DataFrame(json.loads(m.group(0)))
    df["quantity"] = quantity
    return df


def extract_minutes(raw):
    """Turn rough meeting notes into the structured minutes format. Returns None without an AI model."""
    if not ai_available():
        return None
    return _ask("Convert these meeting notes into EXACTLY this plain-text format and nothing else. Never invent facts, owners or dates; "
                "leave a field empty if unknown.\nTitle: ...\nDate: YYYY-MM-DD\nObjective: ...\nDecisions:\n- ...\nAction items:\n"
                "- task | owner | deadline\nNext review: YYYY-MM-DD\n\nNOTES:\n" + raw)

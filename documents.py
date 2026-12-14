"""Invoice / receipt reading and checking. Plain Python, no AI needed.
Works on text-based PDFs (not scans). Layout rules are tuned for the Robu.in
invoice format; other formats may need the AI fallback or new rules."""
import io, re, hashlib, datetime as dt
from pypdf import PdfReader

NUM = r"([\d,]+\.\d+)"
LINE = re.compile(
    r"(?<!\d)(\d{6,8})\s*₹\s*" + NUM + r"\s+([\d.]+)\s+₹\s*" + NUM + r"\s+₹\s*" + NUM +
    r"\s+₹\s*" + NUM + r"\s*\(\s*([\d.]+)\s*%\s*\)\s+₹\s*" + NUM +
    r"\s*\(\s*[\d.]+\s*%\s*\)\s+(?:[\d.]+\s+)?₹\s*" + NUM)
GSTIN = r"([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z])"
# keyword -> expected HSN prefix (simple sanity rule, to be confirmed by a CA)
HSN_RULES = {"capacitor": "8532", "resistor": "8533", "motor": "8501"}


def _n(s):
    return float(s.replace(",", ""))


def _text(data):
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)


def _company(raw, skip="botics"):
    for line in raw.splitlines():
        line = line.strip()
        if re.fullmatch(r"[A-Za-z&. ]+ (?:Private Limited|LIMITED|Limited|Pvt Ltd|PVT LTD)", line) and skip not in line.lower() and not line.upper().startswith(("PRIVATE", "PVT")):
            return line
    return ""


def parse_pdf(data, filename=""):
    raw = _text(data)
    flat = re.sub(r"\s+", " ", raw)
    doc = {"file": filename, "sha": hashlib.md5(data).hexdigest()[:8], "type": "unknown", "lines": []}
    if "TAX INVOICE" in flat.upper():
        doc["type"] = "invoice"
    elif "PAYMENT RECEIPT" in flat.upper():
        doc["type"] = "receipt"
    gst = list(dict.fromkeys(re.findall(r"GSTIN:?\s*" + GSTIN, flat)))
    b = re.search(r"GSTIN:?\s*" + GSTIN + r"\s*Place of Supply", flat)
    doc["buyer_gstin"] = b.group(1) if b else next((g for g in gst if g.startswith("27AALCM6265")), "")
    doc["supplier_gstin"] = next((g for g in gst if g != doc["buyer_gstin"]), "")
    doc["supplier"] = _company(raw)

    if doc["type"] == "receipt":
        a = re.search(r"Amount Received\s*₹\s*" + NUM, flat)
        d = re.search(r"(\d{2}-\d{2}-\d{4})", flat)
        r = re.search(r"(pay_[A-Za-z0-9]{14})", flat)
        doc.update(total=_n(a.group(1)) if a else None,
                   date=dt.datetime.strptime(d.group(1), "%d-%m-%Y").date() if d else None,
                   number=r.group(1) if r else "")
        return doc

    n = re.search(r"Invoice#\s*([A-Za-z0-9/\-]+)", flat)
    d = re.search(r"Invoice Date:\s*(\d{2}/\d{2}/\d{4})", flat)
    doc["number"] = n.group(1) if n else ""
    doc["date"] = dt.datetime.strptime(d.group(1), "%d/%m/%Y").date() if d else None
    for key, pat in (("subtotal", r"Subtotal\s*₹\s*"), ("taxes", r"Taxes\s*₹\s*"),
                     ("total", r"(?<![\w:])Total\s*₹\s*")):
        m = re.search(pat + NUM, flat)
        doc[key] = _n(m.group(1)) if m else None
    pos = 0
    for m in LINE.finditer(flat):
        gap, k = flat[pos:m.start()], len(doc["lines"]) + 1
        idx = [x.end() for x in re.finditer(rf"(?<!\S){k}(?=\s+[\[A-Za-z])", gap)]
        desc = (gap[idx[-1]:] if idx else gap).strip()
        desc = re.sub(r"(?<=\w)- (?=\w)", "-", desc)
        sku = re.search(r"\[([^\]]+)\]", desc)
        doc["lines"].append({
            "sku": sku.group(1) if sku else "", "description": re.sub(r"\[[^\]]+\]\s*", "", desc),
            "hsn": m.group(1), "rate": _n(m.group(2)), "qty": _n(m.group(3)), "amount": _n(m.group(5)),
            "tax_pct": float(m.group(7)) * 2, "cgst": _n(m.group(6)), "sgst": _n(m.group(8)),
            "line_total": _n(m.group(9))})
        pos = m.end()
    return doc


def check_invoice(doc, company_gstin=""):
    """Return a list of (level, message). level: ok / warn / error."""
    out, L, tol = [], doc["lines"], 0.06
    if doc["type"] == "receipt":
        return [("warn", "This is a payment receipt, not a tax invoice. Ask the vendor for the tax invoice "
                         "(needed for GST input credit and to see what was bought).")]
    if not L:
        return [("error", "No line items could be read. Format may be unsupported or the PDF is a scan.")]
    s = sum(x["amount"] for x in L)
    out.append(("ok" if abs(s - doc["subtotal"]) <= tol else "error",
                f"Line amounts add up to ₹{s:,.2f}; invoice subtotal is ₹{doc['subtotal']:,.2f}"))
    t = sum(x["cgst"] + x["sgst"] for x in L)
    out.append(("ok" if abs(t - doc["taxes"]) <= tol else "error",
                f"Line taxes add up to ₹{t:,.2f}; invoice taxes are ₹{doc['taxes']:,.2f}"))
    out.append(("ok" if abs(doc["subtotal"] + doc["taxes"] - doc["total"]) <= tol else "error",
                f"Subtotal + taxes = ₹{doc['subtotal'] + doc['taxes']:,.2f}; invoice total is ₹{doc['total']:,.2f}"))
    out.append(("ok" if abs(sum(x["line_total"] for x in L) - doc["total"]) <= tol else "warn",
                "Line totals add up to the invoice total"))
    bad = [x["sku"] or x["description"][:20] for x in L if abs(x["amount"] * x["tax_pct"] / 200 - x["cgst"]) > 0.02]
    out.append(("ok" if not bad else "error", "Tax on each line matches its stated rate" if not bad else f"Tax mismatch on: {bad}"))
    for g, who in ((doc["supplier_gstin"], "Supplier"), (doc["buyer_gstin"], "Buyer")):
        out.append(("ok" if re.fullmatch(GSTIN, g or "") else "error", f"{who} GSTIN {g or 'missing'} format is valid"))
    if company_gstin:
        out.append(("ok" if doc["buyer_gstin"] == company_gstin else "error",
                    "Invoice is addressed to Botics' GSTIN" if doc["buyer_gstin"] == company_gstin
                    else f"Buyer GSTIN {doc['buyer_gstin']} is not Botics' GSTIN"))
    if doc["supplier_gstin"][:2] == doc["buyer_gstin"][:2]:
        out.append(("ok", "Same state: CGST + SGST applied, as expected"))
    for x in L:
        for kw, pre in HSN_RULES.items():
            if kw in x["description"].lower() and not x["hsn"].startswith(pre):
                out.append(("warn", f"HSN {x['hsn']} on '{x['description'][:38]}…' looks unusual for a {kw} "
                                    f"(usually {pre}…). Confirm with the supplier or your CA."))
    return out


def find_duplicates(docs):
    """Same supplier GSTIN + invoice number = duplicate, even if the files differ."""
    seen, dup = {}, {}
    for d in docs:
        if d["type"] != "invoice":
            continue
        key = (d["supplier_gstin"], d["number"])
        if key in seen:
            dup[d["file"]] = seen[key]
        else:
            seen[key] = d["file"]
    return dup


def filing_info(doc):
    """Suggested file name and folder, following the blueprint's convention."""
    d = doc.get("date")
    if not d:
        return "", ""
    short = re.sub(r"\b(Private|Pvt|Limited|Ltd)\b", "", doc["supplier"], flags=re.I).split()
    short = (short[0] if short else "Supplier").title()
    num = doc["number"].replace("/", "-")
    name = f"{d:%Y-%m-%d}_{short}_{num}_{round(doc['total'] or 0)}.pdf"
    fy = d.year if d.month >= 4 else d.year - 1
    folder = f"FY {fy}-{(fy + 1) % 100:02d} / Purchase Invoices / {d:%B} / {short}"
    return name, folder
